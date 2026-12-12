from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from applog import LogLevel, parse_log_level, setup_logging
from config import SHUTDOWN_TIMEOUT, load_config


def _add_common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir", type=Path, default=None, help="runtime data directory"
    )
    parser.add_argument("--host", default=None, help="bind host (default 127.0.0.1)")
    parser.add_argument(
        "--port", type=int, default=None, help="bind port (default 8765)"
    )
    parser.add_argument("--config", type=Path, default=None, help="agent.toml path")
    parser.add_argument(
        "--log-level",
        type=parse_log_level,
        choices=list(LogLevel),
        default=None,
        help="logging level",
    )


def _config_from_args(args: argparse.Namespace):
    cfg = load_config(
        data_dir=args.data_dir,
        host=getattr(args, "host", None),
        port=getattr(args, "port", None),
        config_file=args.config,
    )
    if args.log_level:
        cfg.log_level = args.log_level
    setup_logging(cfg.log_level)
    return cfg


def _open_quota(cfg):
    from core.db import CentralDB
    from core.quota import QuotaService

    db = CentralDB(cfg.central_db_path)
    return db, QuotaService(db)


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from app import build_default_runtime, create_app

    cfg = _config_from_args(args)
    runtime = build_default_runtime(cfg)
    for spec in args.plugin:
        # Register the spec string so the plugin stays reloadable at runtime.
        runtime.add_plugin(spec)
    app = create_app(runtime)
    uvicorn.run(
        app,
        host=cfg.host,
        port=cfg.port,
        log_level=cfg.log_level.lower(),
        timeout_graceful_shutdown=SHUTDOWN_TIMEOUT,
    )
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from app import build_default_runtime

    cfg = _config_from_args(args)
    runtime = build_default_runtime(cfg)
    runtime.start()
    try:
        print("plugin order:")
        for index, plugin_id in enumerate(runtime.plugins.order, start=1):
            print(f"  {index:2d}. {plugin_id}")
        print("loaded:", ", ".join(runtime.plugins.loaded))
        print("services:", ", ".join(runtime.services.names()) or "(none)")
        print("data_dir:", cfg.data_dir)
        print("ok")
    finally:
        runtime.stop()
    return 0


def cmd_users(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    db, _quota = _open_quota(cfg)
    try:
        if args.users_action == "list":
            users = db.list_users()
            print(json.dumps({"users": users}, ensure_ascii=False, indent=2))
            return 0
        if args.users_action == "set-admin":
            user = db.find_user(args.user)
            if user is None:
                print(f"error: user {args.user!r} not found", file=sys.stderr)
                return 1
            updated = db.set_admin(user["id"], bool(args.admin))
            print(json.dumps({"ok": True, "user": updated}, ensure_ascii=False, indent=2))
            return 0
        return 1
    finally:
        db.close()


def cmd_quota(args: argparse.Namespace) -> int:
    cfg = _config_from_args(args)
    db, quota = _open_quota(cfg)
    try:
        user = db.find_user(args.user)
        if user is None:
            print(f"error: user {args.user!r} not found", file=sys.stderr)
            return 1
        uid = user["id"]
        if args.quota_action == "get":
            balances = quota.get_balances(uid)
            print(
                json.dumps(
                    {"user_id": uid, "credits": balances},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.quota_action == "grant":
            balances = quota.grant(
                uid, args.bucket, int(args.delta), reason=args.reason
            )
            print(
                json.dumps(
                    {"ok": True, "user_id": uid, "credits": balances},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.quota_action == "set":
            balances = quota.set_balance(
                uid, args.bucket, int(args.balance), reason=args.reason
            )
            print(
                json.dumps(
                    {"ok": True, "user_id": uid, "credits": balances},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        if args.quota_action == "ledger":
            entries = quota.list_ledger(
                uid, bucket=args.bucket, limit=int(args.limit)
            )
            print(
                json.dumps(
                    {"user_id": uid, "ledger": entries},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0
        return 1
    finally:
        db.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="sjtu-skipper", description="课堂总 Agent")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="start the web UI with all plugins")
    _add_common(serve)
    serve.add_argument(
        "--plugin", action="append", default=[], help="extra plugin module:Class"
    )
    serve.set_defaults(func=cmd_serve)

    check = sub.add_parser("check", help="load plugins and print the topological order")
    _add_common(check)
    check.set_defaults(func=cmd_check)

    users = sub.add_parser("users", help="inspect and administer user accounts")
    _add_common(users)
    users_sub = users.add_subparsers(dest="users_action", required=True)
    users_list = users_sub.add_parser("list", help="list all users and credit balances")
    users_list.set_defaults(func=cmd_users)
    users_admin = users_sub.add_parser("set-admin", help="grant or revoke admin privilege")
    users_admin.add_argument("user", help="user_id, canvas_user_id, or login_id")
    users_admin.add_argument(
        "--admin",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="enable or disable admin role",
    )
    users_admin.set_defaults(func=cmd_users)

    quota = sub.add_parser("quota", help="manage two-bucket (stt, llm) user credits")
    _add_common(quota)
    quota_sub = quota.add_subparsers(dest="quota_action", required=True)

    q_get = quota_sub.add_parser("get", help="get current stt and llm balances")
    q_get.add_argument("user", help="user_id, canvas_user_id, or login_id")
    q_get.set_defaults(func=cmd_quota)

    q_grant = quota_sub.add_parser("grant", help="add or deduct integer credits")
    q_grant.add_argument("user", help="user_id, canvas_user_id, or login_id")
    q_grant.add_argument("bucket", choices=["stt", "llm"])
    q_grant.add_argument("delta", type=int, help="positive or negative delta")
    q_grant.add_argument("--reason", default="cli_grant", help="audit reason")
    q_grant.set_defaults(func=cmd_quota)

    q_set = quota_sub.add_parser("set", help="set exact bucket balance")
    q_set.add_argument("user", help="user_id, canvas_user_id, or login_id")
    q_set.add_argument("bucket", choices=["stt", "llm"])
    q_set.add_argument("balance", type=int, help="non-negative target balance")
    q_set.add_argument("--reason", default="cli_set", help="audit reason")
    q_set.set_defaults(func=cmd_quota)

    q_ledger = quota_sub.add_parser("ledger", help="list append-only credit ledger")
    q_ledger.add_argument("user", help="user_id, canvas_user_id, or login_id")
    q_ledger.add_argument("--bucket", choices=["stt", "llm"], default=None)
    q_ledger.add_argument("--limit", type=int, default=50)
    q_ledger.set_defaults(func=cmd_quota)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging(args.log_level or LogLevel.INFO)
    try:
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        logging.getLogger("lecture_agent.cli").exception("command failed")
        print(f"error: {exc}", file=sys.stderr)
        return 1

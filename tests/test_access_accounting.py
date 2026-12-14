from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from api.server import create_app
from config import AppConfig
from core.auth import CanvasIdentity
from core.db import CentralDB
from core.quota import QuotaExceededError, QuotaService
from core.runtime import build_runtime
from tests.support import seed_authenticated_client


def test_denied_login_preserves_profile(tmp_path):
    cfg = AppConfig(data_dir=tmp_path, cookie_secure=False)
    runtime = build_runtime(
        cfg,
        plugins=[],
        canvas_verifier=lambda token, url: CanvasIdentity("10001", "alice", "Alice"),
    )
    with TestClient(create_app(runtime)) as client:
        uid = seed_authenticated_client(runtime, client, roles=set())
        before = runtime.central_db.get_user(uid)
        response = client.post("/api/auth/login", json={"canvas_token": "replacement"})
        assert response.status_code == 403
        assert runtime.central_db.get_user(uid) == before
        assert client.get("/api/auth/me").status_code == 403


def test_concurrent_settlement_returns_actual_debits(tmp_path):
    with closing(CentralDB(tmp_path / "central.sqlite3")) as db:
        quota = QuotaService(db)
        uid = db.upsert_email_user("alice@sjtu.edu.cn", initial_stt=5)["id"]
        ready = Barrier(2)

        def settle(index):
            ready.wait(timeout=5)
            return quota.charge_stt_seconds(4, user_id=uid, ref_key=str(index))

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(settle, range(2))) == [1, 4]
        assert quota.get_balance("stt", uid) == 0
        entries = db.list_ledger(uid, bucket="stt")
        assert [item["delta"] for item in entries] == [-1, -4, 5]


def test_platform_usage_requires_an_account(tmp_path):
    with closing(CentralDB(tmp_path / "central.sqlite3")) as db:
        quota = QuotaService(db)
        assert not quota.check_stt_available(user_id="missing")
        with pytest.raises(QuotaExceededError):
            quota.precheck_llm(user_id="missing")
        assert quota.check_stt_available(is_byok=True)
        assert quota.charge_llm_usage(total_tokens=5, is_byok=True) == 0

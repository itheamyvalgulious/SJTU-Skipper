"""BYOK LLM provider namespace helpers and cross-user isolation guards."""

from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from core.context import validate_user_id

PROVIDER_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")
NAMESPACED_PROVIDER_RE = re.compile(r"^u([A-Za-z0-9-]+)_([A-Za-z0-9._-]+)$")
THINKING_LEVELS = frozenset(
    {"off", "minimal", "low", "medium", "high", "xhigh", "max", "auto", "inherit"}
)


USE_PERSONAL_LLM = "llm.use_personal"


def namespace_provider_id(uid: str, provider_id: str) -> str:
    clean_uid = validate_user_id(uid)
    clean_pid = assert_provider_id_allowed(clean_uid, provider_id)
    return f"u{clean_uid}_{clean_pid}"


def parse_namespaced_provider(raw_id: str) -> tuple[str, str] | None:
    match = NAMESPACED_PROVIDER_RE.match(str(raw_id or ""))
    if not match:
        return None
    return match.group(1), match.group(2)


def assert_provider_id_allowed(uid: str, provider_id: str) -> str:
    """Validate provider name syntax and intercept cross-user `u<other>_*` access."""
    raw = str(provider_id or "").strip()
    if not raw or "/" in raw or "\\" in raw or not PROVIDER_ID_RE.match(raw):
        raise ValueError(f"非法的模型提供方名称: {provider_id!r}")
    parsed = parse_namespaced_provider(raw)
    if parsed is not None:
        owner_uid, unprefixed = parsed
        if owner_uid != uid:
            raise PermissionError(
                f"越权拦截：无权访问其他用户的 BYOK 模型提供方 {raw!r}"
            )
        return unprefixed
    if raw.startswith("u") and "_" in raw:
        prefix_uid = raw[1:].split("_", 1)[0]
        if prefix_uid and prefix_uid != uid:
            raise PermissionError(
                f"越权拦截：无权访问其他用户的 BYOK 模型提供方 {raw!r}"
            )
    return raw


def split_selector_thinking(branch: str) -> tuple[str, str]:
    text = branch.strip()
    target, sep, level = text.rpartition(":")
    if sep and level in THINKING_LEVELS:
        return target.strip(), level
    return text, ""


def assert_selector_allowed(uid: str, selector: str) -> None:
    """Ensure a role selector string does not reference another user's `u<other>_*` namespace."""
    raw = str(selector or "").strip()
    if not raw:
        raise ValueError("角色模型选择器不能为空")
    for part in raw.split(","):
        branch = part.strip()
        if not branch:
            raise ValueError(f"非法的角色选择器: {selector!r}")
        base, _level = split_selector_thinking(branch)
        if base == "*" or base.startswith(("@", "pi/")):
            continue
        if "/" in base:
            prov, _model = base.split("/", 1)
            assert_provider_id_allowed(uid, prov)
        else:
            parsed = parse_namespaced_provider(base)
            if parsed is not None and parsed[0] != uid:
                raise PermissionError(
                    f"越权拦截：角色选择器不得引用其他用户的提供方 {base!r}"
                )


def validate_byok_provider_definition(
    uid: str,
    provider_id: str,
    definition: Mapping[str, Any],
    *,
    platform_oauth_providers: set[str] | None = None,
    require_models: bool = True,
) -> str:
    clean_id = assert_provider_id_allowed(uid, provider_id)
    auth_mode = str(definition.get("auth") or "apiKey")
    if auth_mode not in ("apiKey", "none", "oauth"):
        raise ValueError("Invalid provider authentication mode")
    if definition.get("apiKey"):
        raise ValueError("Save personal API keys with the credentials service")
    if auth_mode == "oauth" and clean_id not in (platform_oauth_providers or set()):
        raise ValueError(
            "BYOK 提供方仅支持 API Key 或无鉴权模式，不支持 OAuth（OpenCode OAuth 为平台共享）"
        )
    if require_models:
        models = definition.get("models")
        if not isinstance(models, list) or len(models) == 0:
            raise ValueError(
                "BYOK 提供方已禁用远程模型自动发现，请显式配置至少一个模型"
            )
    return clean_id


def rewrite_selector_to_namespaced(
    uid: str,
    selector: str,
    *,
    namespaced_providers: set[str],
) -> str:
    """Rewrite `<prov>/<model>[:level]` to `u<uid>_<prov>/<model>[:level]` when `u<uid>_<prov>` exists."""
    assert_selector_allowed(uid, selector)
    uid = validate_user_id(uid)
    parts_out: list[str] = []
    for part in selector.split(","):
        branch = part.strip()
        base, level = split_selector_thinking(branch)
        suffix = f":{level}" if level else ""
        if base == "*" or base.startswith(("@", "pi/")):
            parts_out.append(f"{base}{suffix}")
            continue
        if "/" in base:
            prov, model_id = base.split("/", 1)
            clean_prov = assert_provider_id_allowed(uid, prov)
            ns_prov = namespace_provider_id(uid, clean_prov)
            if ns_prov in namespaced_providers:
                parts_out.append(f"{ns_prov}/{model_id}{suffix}")
            else:
                parts_out.append(f"{clean_prov}/{model_id}{suffix}")
        else:
            parts_out.append(branch)
    return ",".join(parts_out)


def resolve_user_role_selector(
    uid: str,
    role: str,
    user_selectors: Mapping[str, str],
    registered_roles: list[dict[str, Any]],
    available_providers: Mapping[str, Mapping[str, Any]],
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve a user's unprefixed role selector against their visible providers.

    Returns ``(resolved_dict, error_str)``.
    """
    role_map = {r["id"]: r for r in registered_roles}
    role_def = role_map.get(role)
    if role_def is None:
        return None, f"Unknown role: {role}"
    if not available_providers:
        return None, "No providers configured. Add a provider in LLM settings."

    def expand(cur_role: str, seen: set[str]) -> tuple[str, str]:
        if cur_role in seen:
            raise ValueError(
                f"Invalid role alias cycle: {' -> '.join([*seen, cur_role])}"
            )
        raw_sel = str(user_selectors.get(cur_role, "@default")).strip()
        assert_selector_allowed(uid, raw_sel)
        first_branch = raw_sel.split(",", 1)[0].strip()
        base, level = split_selector_thinking(first_branch)
        if base == "*":
            target_role = "default"
        elif base.startswith("@"):
            target_role = base[1:]
        elif base.startswith("pi/"):
            target_role = base[3:]
        else:
            return base, level
        if target_role not in role_map:
            raise ValueError(f"Invalid role alias for {cur_role}: {first_branch}")
        resolved_base, inherited_level = expand(target_role, seen | {cur_role})
        return resolved_base, (level or inherited_level)

    try:
        target_base, thinking = expand(role, set())
    except ValueError as exc:
        return None, str(exc)

    if "/" not in target_base:
        return None, f"Invalid model selector: {target_base}"
    prov_id, model_id = target_base.split("/", 1)
    prov_id = assert_provider_id_allowed(uid, prov_id)
    prov_def = available_providers.get(prov_id)
    if prov_def is None:
        return None, f"No configured model matches {target_base}"
    model_def = next(
        (
            m
            for m in (prov_def.get("models") or ())
            if isinstance(m, Mapping) and str(m.get("id") or "") == model_id
        ),
        None,
    )
    if model_def is None:
        return None, f"No configured model matches {target_base}"
    model_inputs = list(model_def.get("input") or ["text"])
    for req_input in role_def.get("input") or ["text"]:
        if req_input not in model_inputs:
            return (
                None,
                f"Model {prov_id}/{model_id} does not support {req_input} input.",
            )
    resolved: dict[str, Any] = {"provider": prov_id, "model": model_id}
    if thinking:
        resolved["thinkingLevel"] = thinking
    return resolved, None


def namespace_models_dict(uid: str, models_cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of *models_cfg* with every provider prefixed as `u<uid>_<prov>`."""
    out = deepcopy(dict(models_cfg))
    raw_providers = out.get("providers")
    if not isinstance(raw_providers, Mapping):
        raise TypeError("models.providers must be a mapping")
    ns_providers: dict[str, Any] = {}
    for pid, pdef in raw_providers.items():
        if not isinstance(pdef, Mapping):
            raise TypeError(f"Invalid provider definition for {pid!r}")
        clean_id = validate_byok_provider_definition(
            uid, str(pid), pdef, require_models=True
        )
        ns_providers[namespace_provider_id(uid, clean_id)] = deepcopy(dict(pdef))
    out["providers"] = ns_providers
    return out

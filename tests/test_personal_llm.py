from unittest.mock import Mock

import pytest

from config import AppConfig
from core.agent_types import IPCMethod, RuntimeFrameType
from core.context import user_context
from core.quota.service import QuotaExceededError
from core.runtime import build_runtime
from plugins.llm_core.plugin import LLMPlugin
from plugins.settings import SettingsPlugin


@user_context("alice")
def test_personal_selection_and_billing(tmp_path, monkeypatch):
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path), plugins=[SettingsPlugin(), LLMPlugin()]
    )
    runtime.start()
    try:
        settings = runtime.services.require("settings")
        llm = runtime.services.require("llm")
        client = llm._runtime()
        quota = Mock()
        monkeypatch.setattr(llm._plugin, "_quota", lambda: quota)
        sent = []

        def dispatch(method, **params):
            result = {}
            if method == IPCMethod.CATALOG:
                result = {"providers": [{"id": "ualice_local", "configured": True}]}
            elif method == IPCMethod.GENERATE:
                sent.append(params["selector"])
                result = {"usage": {"totalTokens": 7}}
            yield {"type": RuntimeFrameType.RESULT, "result": result}

        monkeypatch.setattr(client, "_raw_stream", dispatch)
        platform = llm.call(IPCMethod.CATALOG)["selectors"]["default"]
        models = {"providers": {"local": {"auth": "none", "models": [{"id": "test"}]}}}
        roles = {"default": "local/test"}
        llm.configure(models, roles)
        assert settings.get("llm.use_personal") is False
        assert llm.catalog()["definitions"] == {"models": models, "roles": roles}
        assert llm.call(IPCMethod.CATALOG)["selectors"]["default"] == platform
        messages = [{"role": "user", "content": "test"}]
        quota.precheck_llm.side_effect = QuotaExceededError("llm")
        with pytest.raises(QuotaExceededError):
            llm.call(IPCMethod.GENERATE, messages=messages)
        assert not sent
        quota.charge_llm_usage.assert_not_called()
        quota.precheck_llm.side_effect = None
        for enabled, selector in ((True, "ualice_local/test"), (False, platform)):
            settings.set("llm.use_personal", enabled)
            llm.call(IPCMethod.GENERATE, messages=messages)
            assert sent[-1] == selector
            assert quota.precheck_llm.call_args.kwargs["is_byok"] is enabled
            charge = quota.charge_llm_usage.call_args.kwargs
            assert charge["is_byok"] is enabled
            assert charge["total_tokens"] == 7
        assert settings.get("llm.models") == models
        assert settings.get("llm.roles") == roles
    finally:
        runtime.stop()

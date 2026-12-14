from unittest.mock import Mock

from core.context import user_context
from core.scheduler import StepWorkspace
from plugins.stt.plugin import STTPlugin
from tests.support import FakeSettings, plugin_context
from tests.test_stt_streaming import context


@user_context("u-alice")
def test_live_credit_grant_excludes_settled_audio(tmp_path, monkeypatch):
    quota = Mock()
    quota.check_stt_available.return_value = True
    # The first debit consumes the balance. A grant funds the next window.
    quota.charge_stt_seconds.side_effect = [1, 2, 1]
    provider = Mock(supports_stream=False, max_window=2)
    provider.metadata.return_value = {}
    provider.transcribe.side_effect = [
        {"duration_ms": ms, "segments": []} for ms in (2000, 2000, 250)
    ]
    monkeypatch.setattr(
        "plugins.stt.plugin.providers.create_provider", Mock(return_value=provider)
    )
    plugin = STTPlugin()
    plugin.setup(
        plugin_context(
            tmp_path,
            "stt",
            services={"settings": FakeSettings(), "quota": quota},
        )
    )
    try:
        with StepWorkspace(tmp_path, "lecture", "prepare", "stt_0000") as workspace:
            ctx = context(workspace)
            channel = ctx.channel.channel("audio")
            channel.put({"pcm": bytes(136000)})
            channel.close()
            plugin.run_stt_live(ctx)
        charges = quota.charge_stt_seconds.call_args_list
        assert [call.args[0] for call in charges] == [2, 2, 0.25]
        assert all(call.kwargs["user_id"] == "u-alice" for call in charges)
    finally:
        plugin.teardown()

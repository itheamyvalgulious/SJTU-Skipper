from __future__ import annotations

from typing import TYPE_CHECKING

from config import AppConfig

if TYPE_CHECKING:  # pragma: no cover
    from core.plugin import Plugin


def builtin_plugins(config: AppConfig) -> list[Plugin]:
    """Instantiate the default plugin graph for a runtime.

    Imports are intentionally local so a partially installed development tree
    can still run isolated plugin tests.
    """

    from integrations.manim.web import ManimVideoPlugin

    from .agent.plugin import AgentPlugin
    from .ask.plugin import AskPlugin
    from .document_stc import DocumentSTCPlugin
    from .input.plugin import InputPlugin
    from .learning.plugin import LearningPlugin
    from .llm_core.plugin import LLMPlugin
    from .notes import NotesPlugin
    from .preference.plugin import PreferencePlugin
    from .prepare import PreparePlugin
    from .reader.plugin import ReaderPlugin
    from .semester import SemesterPlugin
    from .settings.plugin import SettingsPlugin
    from .stt import STTPlugin
    from .telemetry import TelemetryPlugin
    from .vlm.plugin import VLMPlugin

    plugins: list[Plugin] = [
        SettingsPlugin(),
        TelemetryPlugin(),
        LLMPlugin(),
        AgentPlugin(),
        ReaderPlugin(),
        AskPlugin(),
        ManimVideoPlugin(),
    ]
    if config.enable_input:
        plugins.extend((InputPlugin(), PreparePlugin()))
    if config.enable_stt:
        plugins.append(STTPlugin())
    if config.enable_vlm:
        plugins.append(VLMPlugin())
    if config.enable_notes:
        plugins.append(NotesPlugin())
        plugins.append(SemesterPlugin())
    plugins.append(PreferencePlugin())
    plugins.append(LearningPlugin())
    plugins.append(DocumentSTCPlugin())
    return plugins

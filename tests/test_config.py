from __future__ import annotations

from pathlib import Path

import pytest

import config
from config import load_config


@pytest.fixture(autouse=True)
def isolate_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)


def test_load_config_defaults_and_dirs(tmp_path: Path) -> None:
    cfg = load_config(data_dir=tmp_path / "agent")
    assert cfg.data_dir == (tmp_path / "agent").resolve()
    assert cfg.settings_path == cfg.data_dir / "users" / "default" / "settings.json"
    assert cfg.server_settings_path == cfg.data_dir / "server_settings.json"
    assert cfg.users_dir.exists()
    assert cfg.runtime_dir.exists()
    assert cfg.cache_dir.exists()


def test_load_config_yaml(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "\n".join(
            [
                "server:",
                f'  data_dir: "{tmp_path / "from-yaml"}"',
                '  host: "0.0.0.0"',
                "  port: 9999",
                "  enable_stt: false",
                "admin:",
                '  username: "ops"',
                '  password: "secret-admin-password"',
                "platform_llm:",
                '  provider_id: "platform"',
                '  base_url: "https://models.sjtu.edu.cn/api/v1"',
                '  api_key: "sk-test"',
                "server_settings:",
                "  pool.llm: 12",
                "user_defaults:",
                "  notes.chunk_seconds: 900",
            ]
        ),
        encoding="utf-8",
    )
    cfg = load_config(config_file=config_file)
    assert cfg.data_dir == (tmp_path / "from-yaml").resolve()
    assert cfg.host == "0.0.0.0"
    assert cfg.port == 9999
    assert cfg.enable_stt is False
    assert cfg.admin_username == "ops"
    assert cfg.admin_password == "secret-admin-password"
    assert cfg.platform_llm["base_url"] == "https://models.sjtu.edu.cn/api/v1"
    assert cfg.server_settings == {"pool.llm": 12}
    assert cfg.user_defaults == {"notes.chunk_seconds": 900}


def test_cli_args_override_yaml(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        f"server:\n  data_dir: '{tmp_path / 'yaml-dir'}'\n  port: 9999\n",
        encoding="utf-8",
    )
    cfg = load_config(
        config_file=config_file,
        data_dir=tmp_path / "explicit",
        host="127.0.0.2",
        port=8123,
    )
    assert cfg.data_dir == (tmp_path / "explicit").resolve()
    assert cfg.host == "127.0.0.2"
    assert cfg.port == 8123


def test_log_level_accepts_lowercase(tmp_path: Path) -> None:
    from applog import LogLevel

    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "\n".join(
            [
                "server:",
                f'  data_dir: "{tmp_path / "yaml-levels"}"',
                '  log_level: "warning"',
            ]
        ),
        encoding="utf-8",
    )
    assert load_config(config_file=config_file).log_level is LogLevel.WARNING


def test_log_level_rejects_unknown_value(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "server:\n  log_level: chatty\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError):
        load_config(config_file=config_file)

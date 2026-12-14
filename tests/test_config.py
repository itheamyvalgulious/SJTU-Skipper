from __future__ import annotations

from pathlib import Path

import pytest

import config
from config import load_config
from core.config_store import ConfigConflict
from core.permissions import Decision


@pytest.fixture(autouse=True)
def isolate_config(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(config, "PROJECT_ROOT", tmp_path)


def test_load_config_defaults_and_dirs(tmp_path: Path) -> None:
    cfg = load_config(data_dir=tmp_path / "agent")
    assert cfg.data_dir == (tmp_path / "agent").resolve()
    with pytest.raises(PermissionError):
        _ = cfg.settings_path
    with pytest.raises(PermissionError):
        _ = cfg.classes_dir
    path = tmp_path / "config.yaml"
    assert cfg.store.path == path
    assert path.stat().st_mode & 0o777 == 0o600
    assert cfg.roles == {"user": {}, "root": {}, "disable": {}}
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


@pytest.mark.parametrize(
    "source", ["", "# retained\nplatform_llm:\n  roles: {default: m}"]
)
def test_initialize_once(tmp_path, source):
    path = tmp_path / "custom.yaml"
    path.write_text(source)
    path.chmod(0o640)
    cfg = load_config(config_file=path, data_dir=tmp_path)
    assert path.read_text().startswith(source)
    assert path.stat().st_mode & 0o777 == 0o640
    inode = path.stat().st_ino
    assert load_config(config_file=path, data_dir=tmp_path).roles == cfg.roles
    assert path.stat().st_ino == inode


@pytest.mark.parametrize(
    "roles",
    [
        "null",
        "[]",
        "{root: {}, user: {}}",
        "{user: {}, root: {}, disable: {}, root: {}}",
        "{user: {}, root: {}, disable: {}, '': {}}",
        "{user: {}, root: {}, disable: {account.login: true}}",
        "{user: {}, root: {}, disable: {account.login: deny, account.login: allow}}",
    ],
)
def test_invalid_roles_not_replaced(tmp_path, roles):
    path = tmp_path / "config.yaml"
    source = f"roles: {roles}\n"
    path.write_text(source)
    with pytest.raises(ValueError):
        load_config(data_dir=tmp_path)
    assert path.read_text() == source


def test_shared_source_and_external_change(tmp_path):
    path = tmp_path / "config.yaml"
    suffix = "# retained\ntelemetry: {enabled: false}\n"
    path.write_text(
        "roles:\n  user: {}\n  disable: {}\n  root: {offline.read: inherit}\n" + suffix
    )
    cfg = load_config(data_dir=tmp_path)
    roles = {**cfg.roles, "课程助教-A": {"notes.Generate-fast": Decision.ALLOW}}
    cfg.save_roles(roles)
    assert cfg.roles == roles
    assert path.read_text().endswith(suffix)
    cfg.save_section("telemetry", {"enabled": True})
    cfg.save_roles(roles)
    fresh = load_config(data_dir=tmp_path)
    assert fresh.telemetry == {"enabled": True}
    assert fresh.roles["root"]["offline.read"] is Decision.INHERIT
    assert fresh.roles == roles
    external = path.read_text() + "# external\n"
    path.write_text(external)
    with pytest.raises(ConfigConflict):
        cfg.save_section("telemetry", {"enabled": False})
    assert cfg.telemetry == {"enabled": True}
    assert path.read_text() == external

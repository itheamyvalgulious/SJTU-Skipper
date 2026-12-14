from __future__ import annotations

import json
import stat
from pathlib import Path

import pytest

from config import load_config
from core.context import user_context
from core.runtime import build_runtime
from core.settings_spec import SettingsSpec, SettingType
from plugins.settings import SettingsPlugin, SettingsService, SettingsStore


def make_service(tmp_path: Path, specs=()) -> SettingsService:
    store = SettingsStore(tmp_path / "settings.json")
    service = SettingsService(store)
    for spec in specs:
        service.register(spec)
    return service


def make_runtime(tmp_path: Path):
    cfg = load_config(data_dir=tmp_path, config_file=tmp_path / "config.yaml")
    runtime = build_runtime(cfg, plugins=[SettingsPlugin()])
    runtime.start()
    return runtime


def test_rejects_unsupported_setting_type() -> None:
    with pytest.raises(TypeError):
        SettingsSpec(key="k", label="K", type="secret")


def test_get_declared_default(tmp_path: Path) -> None:
    service = make_service(tmp_path)
    spec = SettingsSpec(key="llm.model", label="模型", default="deepseek-flash")
    service.register(spec)
    assert service.get("llm.model") == "deepseek-flash"
    assert service.get("unknown.key") is None
    assert not (tmp_path / "settings.json").exists()


def test_set_persists_atomically_and_reloads(tmp_path: Path) -> None:
    service = make_service(
        tmp_path, [SettingsSpec(key="a.b", label="B", type=SettingType.INT, default=1)]
    )
    service.set("a.b", 7)
    path = tmp_path / "settings.json"
    assert json.loads(path.read_text(encoding="utf-8")) == {"a.b": 7}
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert list(tmp_path.glob(".settings.json.*")) == []

    reloaded = SettingsService(SettingsStore(path))
    assert reloaded.get("a.b") == 7
    assert reloaded.get("missing") is None


def test_set_many_atomic_rollback(tmp_path: Path) -> None:
    service = make_service(
        tmp_path,
        [
            SettingsSpec(key="x.n", label="N", type=SettingType.INT, default=0),
            SettingsSpec(key="x.m", label="M", type=SettingType.INT, default=0),
        ],
    )
    with pytest.raises(ValueError):
        service.set_many({"x.n": "3", "x.m": "not-a-number"})
    assert service.get("x.n") == 0
    assert not (tmp_path / "settings.json").exists()

    assert service.set_many({"x.n": "3", "x.m": "4"}) == {"x.n": 3, "x.m": 4}
    assert service.all() == {"x.n": 3, "x.m": 4}


@pytest.mark.parametrize("method", ["set", "set_many", "update_values"])
def test_default_removal(tmp_path: Path, method: str) -> None:
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.update({"n": 7, "other": "retained", "unknown": {"flag": True}})
    events = []
    service = SettingsService(
        store, emit=lambda *args, **payload: events.append(payload)
    )
    service.register(SettingsSpec(key="n", label="N", type=SettingType.INT, default=2))
    if method == "set":
        assert service.set("n", "2") == 2
    else:
        assert getattr(service, method)({"n": "2"}) == {"n": 2}
    assert store.to_dict() == {"other": "retained", "unknown": {"flag": True}}
    assert service.get("n") == 2
    assert events == [{"key": "n", "old": 7, "new": 2}]
    service.set("n", "2")
    assert len(events) == 1
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_stored_default_has_no_change_event(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.set("n", 2)
    events = []
    service = SettingsService(
        store, emit=lambda *args, **payload: events.append(payload)
    )
    service.register(SettingsSpec(key="n", label="N", type=SettingType.INT, default=2))
    service.set("n", "2")
    assert not store.has("n")
    assert events == []


def test_mixed_defaults_write_failure(tmp_path: Path, monkeypatch) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"n": 7, "m": 8})
    service = SettingsService(store)
    for key in ("n", "m"):
        service.register(
            SettingsSpec(key=key, label=key, type=SettingType.INT, default=0)
        )
    before = store.path.read_bytes()

    def fail(values):
        raise OSError

    monkeypatch.setattr(store, "_write", fail)
    with pytest.raises(OSError):
        service.set_many({"n": 0, "m": 9})
    assert store.to_dict() == {"n": 7, "m": 8}
    assert store.path.read_bytes() == before


def test_mixed_defaults_atomic(tmp_path: Path, monkeypatch) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.update({"n": 7, "m": 8, "unknown": False})
    events = []
    service = SettingsService(
        store, emit=lambda *args, **payload: events.append(payload)
    )
    for key in ("n", "m"):
        service.register(
            SettingsSpec(key=key, label=key, type=SettingType.INT, default=0)
        )
    before = store.path.read_bytes()
    with pytest.raises(ValueError):
        service.set_many({"n": "0", "m": "invalid"})
    assert store.path.read_bytes() == before
    assert events == []
    write = store._write
    writes = []

    def record(values):
        writes.append(dict(values))
        write(values)

    monkeypatch.setattr(store, "_write", record)
    assert service.set_many({"n": "0", "m": "9"}) == {"n": 0, "m": 9}
    assert writes == [{"m": 9, "unknown": False}]
    assert store.to_dict() == writes[0]
    assert events == [
        {"key": "n", "old": 7, "new": 0},
        {"key": "m", "old": 8, "new": 9},
    ]


@pytest.mark.parametrize(
    ("value", "is_default"),
    [
        ('{"items": [{"n": 1.0, "flag": true}], "name": "x"}', True),
        ({"name": "x", "items": [{"flag": 1, "n": 1}]}, False),
        ({"name": "x", "items": [{"flag": True, "n": 1, "extra": 0}]}, False),
        ({"name": "x", "items": [{"flag": True, "n": 2}]}, False),
    ],
)
def test_nested_default_equality(tmp_path: Path, value, is_default: bool) -> None:
    default = {"name": "x", "items": [{"flag": True, "n": 1}]}
    service = make_service(
        tmp_path,
        [
            SettingsSpec(key="j", label="J", type=SettingType.JSON, default=default),
        ],
    )
    service.set("j", {"old": True})
    result = service.set("j", value)
    stored = SettingsStore(tmp_path / "settings.json")
    assert stored.has("j") is not is_default
    assert service.get("j") == result
    if not is_default:
        assert stored.get("j") == result


def test_boolean_number_change(tmp_path: Path) -> None:
    store = SettingsStore(tmp_path / "settings.json")
    store.set("unknown", {"flag": True})
    service = SettingsService(store)
    service.set("unknown", {"flag": 1})
    assert type(SettingsStore(store.path).get("unknown")["flag"]) is int


def test_environment_default_not_persisted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("TEST_SETTING_NUMBER", "2")
    service = make_service(
        tmp_path,
        [
            SettingsSpec(
                key="n",
                label="N",
                type=SettingType.INT,
                default=2,
                env=("TEST_SETTING_NUMBER",),
            ),
        ],
    )
    assert service.get("n") == 2
    assert not (tmp_path / "settings.json").exists()


@pytest.mark.parametrize(
    ("spec_type", "default", "raw", "expected"),
    [
        (SettingType.STRING, "", 12, "12"),
        (SettingType.TEXT, "", None, ""),
        (SettingType.INT, 0, "42", 42),
        (SettingType.INT, 0, 7.0, 7),
        (SettingType.INT, 0, 7.9, ValueError),
        (SettingType.INT, 0, "abc", ValueError),
        (SettingType.FLOAT, 0.0, "1.5", 1.5),
        (SettingType.FLOAT, 0.0, 2, 2.0),
        (SettingType.FLOAT, 0.0, "nan", ValueError),
        (SettingType.BOOL, False, "true", True),
        (SettingType.BOOL, False, 0, False),
        (SettingType.JSON, None, '{"a": [1, 2]}', {"a": [1, 2]}),
        (SettingType.JSON, None, "", None),
        (SettingType.JSON, None, "{bad", ValueError),
    ],
)
def test_type_conversion(tmp_path: Path, spec_type, default, raw, expected) -> None:
    service = make_service(
        tmp_path,
        [SettingsSpec(key="k", label="K", type=spec_type, default=default)],
    )
    if expected is ValueError:
        with pytest.raises(ValueError):
            service.set("k", raw)
        assert service.get("k") == default
    else:
        assert service.set("k", raw) == expected
        assert service.get("k") == expected
        path = tmp_path / "settings.json"
        if expected == default:
            assert not path.exists()
        else:
            assert json.loads(path.read_text(encoding="utf-8")) == {"k": expected}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("yes", True),
        ("ON", True),
        ("1", True),
        ("off", False),
        ("FALSE", False),
        ("0", False),
        ("", False),
        (2, True),
        (True, True),
    ],
)
def test_bool_strings(tmp_path: Path, raw, expected) -> None:
    service = make_service(
        tmp_path,
        [SettingsSpec(key="b", label="B", type=SettingType.BOOL, default=False)],
    )
    assert service.set("b", raw) is expected


def test_select_options_and_invalid_value(tmp_path: Path) -> None:
    service = make_service(
        tmp_path,
        [
            SettingsSpec(
                key="s",
                label="S",
                type=SettingType.SELECT,
                default="a",
                options=("a", "b"),
            ),
            SettingsSpec(
                key="n",
                label="N",
                type=SettingType.SELECT,
                default=1,
                options=(1, 2),
            ),
        ],
    )
    assert service.set("s", "b") == "b"
    assert service.set("n", "2") == 2
    with pytest.raises(ValueError):
        service.set("s", "z")
    with pytest.raises(ValueError):
        service.set_many({"s": "c"})
    assert service.get("s") == "b"


def test_corrupt_json_backup(tmp_path: Path) -> None:
    path = tmp_path / "settings.json"
    path.write_text("{not json at all", encoding="utf-8")

    store = SettingsStore(path)
    assert store.to_dict() == {}
    backups = list(tmp_path.glob("settings.json.corrupt-*.bak"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{not json at all"

    service = SettingsService(store)
    service.register(SettingsSpec(key="k", label="K", default="v"))
    assert service.get("k") == "v"
    service.set("k", "written")
    assert json.loads(path.read_text(encoding="utf-8")) == {"k": "written"}


def test_settings_changed_event_payload(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    try:
        service = runtime.services.require("settings")
        with pytest.raises(PermissionError):
            service.store_for()
        assert not (tmp_path / "users" / "default").exists()
        with user_context("u-alice"):
            service.register(
                SettingsSpec(key="x.n", label="N", type=SettingType.INT, default=1)
            )
            events: list[dict] = []
            runtime.bus.on(
                "settings.changed", lambda event: events.append(dict(event.payload))
            )

            service.set("x.n", "5")
            assert runtime.bus.flush(2.0)
            assert events == [{"user_id": "u-alice", "key": "x.n", "old": 1, "new": 5}]

            service.set("x.n", 5)
            assert runtime.bus.flush(2.0)
            assert len(events) == 1
            service.reset("x.n")
            assert runtime.bus.flush(2.0)
            assert events[-1] == {
                "user_id": "u-alice",
                "key": "x.n",
                "old": 5,
                "new": 1,
            }
    finally:
        runtime.stop()


def test_setting_persists_across_runtime_restart(tmp_path: Path) -> None:
    runtime = make_runtime(tmp_path)
    try:
        service = runtime.services.require("settings")
        with pytest.raises(PermissionError):
            service.store_for()
        assert not (tmp_path / "users" / "default").exists()
        with user_context("u-alice"):
            service.register(
                SettingsSpec(key="llm.model", label="模型", default="deepseek-flash")
            )
            service.set("llm.model", "qwen")
    finally:
        runtime.stop()

    runtime = make_runtime(tmp_path)
    try:
        service = runtime.services.require("settings")
        with pytest.raises(PermissionError):
            service.store_for()
        assert not (tmp_path / "users" / "default").exists()
        with user_context("u-alice"):
            service.register(
                SettingsSpec(key="llm.model", label="模型", default="deepseek-flash")
            )
            assert service.get("llm.model") == "qwen"
            assert (
                stat.S_IMODE(
                    (tmp_path / "users" / "u-alice" / "settings.json").stat().st_mode
                )
                == 0o600
            )
    finally:
        runtime.stop()


def test_unregister_by_plugin_id(tmp_path):
    service = make_service(tmp_path)
    service.register(SettingsSpec(key="demo.limit", label="Limit"))
    service.register(SettingsSpec(key="shared.mode", label="Mode"), plugin_id="demo")
    retained = SettingsSpec(key="demo.other", label="Other")
    service.register(retained, plugin_id="other")

    assert service.unregister(plugin_id="demo") == ["demo.limit", "shared.mode"]
    assert service.specs() == [retained]


def test_string_credentials_are_visible_and_can_be_cleared(tmp_path):
    service = make_service(tmp_path, [SettingsSpec(key="api.key", label="API key")])
    service.update_values({"api.key": "token"})
    assert service.all()["api.key"] == "token"
    assert (
        next(item for item in service.describe() if item["key"] == "api.key")["value"]
        == "token"
    )
    service.update_values({"api.key": ""})
    assert SettingsStore(tmp_path / "settings.json").get("api.key") == ""


def test_schema_orders_fields_without_sorting_labels(tmp_path):
    service = make_service(
        tmp_path,
        [
            SettingsSpec(key="z", label="A", group="module", section="setup", order=10),
            SettingsSpec(key="a", label="Z", group="module", section="setup", order=0),
            SettingsSpec(
                key="b",
                label="B",
                group="module",
                section="limits",
                order=20,
                visible_when=("a", ("active",)),
            ),
            SettingsSpec(key="first", label="C", group="A"),
        ],
    )
    schema = service.schema()
    assert [item["key"] for item in schema] == ["first", "a", "z", "b"]
    assert [item["section"] for item in schema] == ["", "setup", "setup", "limits"]
    assert schema[-1]["visible_when"] == {"key": "a", "values": ["active"]}

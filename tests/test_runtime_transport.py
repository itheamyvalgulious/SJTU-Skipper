import queue
import subprocess
import sys
import threading

import pytest

from agent_runtime.client import RuntimeClient
from core.agent_types import IPCMethod
from core.context import user_context, user_settings_path
from plugins.settings.store import SettingsStore

TRANSPORT_SCRIPT = """
import json
import sys

pending = {}
for line in sys.stdin:
    request = json.loads(line)
    if "callback_id" in request:
        response = {"id": pending.pop(request["callback_id"])}
        if "error" in request:
            response.update(type="error", error=request["error"])
        else:
            response.update(type="result", result=request["result"])
    elif request["method"] == "roles_sync":
        selectors = request["params"]["selectors"]
        print(json.dumps({"type": "persistence", "settings": {"roles": selectors}}), flush=True)
        response = dict(id=request["id"], type="result", result=request["params"])
    elif request["params"].get("callback"):
        callback_id = request["id"] + "-callback"
        pending[callback_id] = request["id"]
        response = dict(type="callback", id=callback_id, session_id="session",
                        role="ask_research", kind="tool", name="custom",
                        arguments={"parameters": {"value": 7}, "workspace": {}})
    else:
        response = dict(id=request["id"], type="result", result={"nested": True})
    print(json.dumps(response), flush=True)
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    runtime = RuntimeClient(tmp_path)
    process = subprocess.Popen(
        [sys.executable, "-u", "-c", TRANSPORT_SCRIPT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    runtime._process = process
    runtime._reader = threading.Thread(
        target=runtime._read, args=(process,), daemon=True
    )
    monkeypatch.setattr(runtime, "_start", lambda: None)
    runtime._reader.start()
    try:
        yield runtime
    finally:
        runtime.close()
        process.stdout.close()
        process.stderr.close()


def call_callback(client):
    result = queue.Queue()

    def call():
        try:
            result.put(client._raw_call(IPCMethod.INFO, callback=True))
        except RuntimeError as exc:
            result.put(exc)

    thread = threading.Thread(target=call, daemon=True)
    thread.start()
    return thread, result


def test_callback_can_call_runtime(client):
    requests = []

    def callback(request):
        assert threading.current_thread() is not client._reader
        requests.append(request)
        return client._raw_call(IPCMethod.INFO)

    client.set_callback_handler(callback)
    thread, result = call_callback(client)
    assert result.get(timeout=3) == {"nested": True}
    thread.join(3)
    assert not thread.is_alive()
    assert requests == [
        {
            "session_id": "session",
            "role": "ask_research",
            "kind": "tool",
            "name": "custom",
            "arguments": {"parameters": {"value": 7}, "workspace": {}},
        }
    ]


@pytest.mark.parametrize("handler", [None, "raises", "invalid_result"])
def test_callback_errors_preserve_reader(client, handler):
    if handler == "raises":

        def callback(request):
            raise ValueError("Extension failed")
    elif handler == "invalid_result":

        def callback(request):
            return object()
    else:
        callback = None
    client.set_callback_handler(callback)
    thread, result = call_callback(client)
    error = result.get(timeout=3)
    assert isinstance(error, RuntimeError)
    thread.join(3)
    assert not thread.is_alive()
    assert client._raw_call(IPCMethod.INFO) == {"nested": True}


def test_close_unblocks_pending_callback(client):
    started = threading.Event()
    release = threading.Event()
    workers = []

    def callback(request):
        workers.append(threading.current_thread())
        started.set()
        assert release.wait(3)
        return {"late": True}

    client.set_callback_handler(callback)
    thread, result = call_callback(client)
    try:
        assert started.wait(3)
        client.close()
        assert isinstance(result.get(timeout=3), RuntimeError)
        thread.join(3)
        assert not thread.is_alive()
    finally:
        release.set()
        for worker in workers:
            worker.join(3)
            assert not worker.is_alive()


def test_role_default_without_settings(tmp_path):
    runtime = RuntimeClient(tmp_path)
    runtime.register_role("notes", "note_writer", "Writer")
    runtime.register_role(
        "notes", "note_assistant", "Assistant", default_selector="@note_writer"
    )
    bootstrap = runtime._bootstrap()
    assert bootstrap["roles"]["note_assistant"] == "@note_writer"
    definitions = {role["id"]: role for role in bootstrap["registered_roles"]}
    assert "default_selector" not in definitions["note_writer"]
    assert definitions["note_assistant"]["default_selector"] == "@note_writer"


@pytest.mark.parametrize("selector", [None, "@default", "lecture/other"])
def test_role_default_with_settings(tmp_path, selector):
    saved = {"default": "lecture/model", "note_writer": "lecture/proof:high"}
    if selector is not None:
        saved["note_assistant"] = selector
    SettingsStore(user_settings_path(tmp_path, "alice")).update({"llm.roles": saved})
    runtime = RuntimeClient(tmp_path)
    runtime.register_role("notes", "note_writer", "Writer")
    runtime.register_role(
        "notes", "note_assistant", "Assistant", default_selector="@note_writer"
    )
    with user_context("alice"):
        assert runtime._bootstrap()["roles"]["note_assistant"] == "@note_writer"
        assert runtime._effective_user_definitions("alice", {})[1][
            "note_assistant"
        ] == (selector or "@note_writer")


@pytest.mark.parametrize("override", [None, "@default", "lecture/other"])
def test_user_group_selectors(tmp_path, monkeypatch, override):
    runtime = RuntimeClient(tmp_path)
    runtime.register_role("notes", "note_writer", "Writer")
    runtime.register_role(
        "notes", "note_assistant", "Assistant", default_selector="@note_writer"
    )
    runtime.register_role("notes", "note_review", "Review")
    roles = {
        "default": "lecture/model",
        "note_writer": "lecture/proof:high",
        "note_review": "lecture/other",
    }
    if override is not None:
        roles["note_assistant"] = override
    models = {
        "providers": {
            "lecture": {
                "models": [{"id": name} for name in ("model", "proof", "other")]
            }
        }
    }
    catalog = {"providers": [{"id": "ualice_lecture"}, {"id": "ubob_lecture"}]}
    monkeypatch.setattr(runtime, "_raw_call", lambda method, **params: catalog)
    with user_context("alice"):
        from plugins.settings.store import SettingsStore

        SettingsStore(user_settings_path(tmp_path, "alice")).set(
            "llm.use_personal", True
        )
        result = runtime.call(
            IPCMethod.CONFIGURE, user_id="alice", models=models, roles=roles
        )
        expected = {None: "proof", "@default": "model", "lecture/other": "other"}[
            override
        ]
        assert result["roles"]["note_assistant"]["model"] == expected
        assert runtime.call(IPCMethod.CATALOG, user_id="alice")["selectors"][
            "note_assistant"
        ] == (override or "@note_writer")

    session = {"role": "note_writer"}
    runtime._route_execution("alice", IPCMethod.CREATE_SESSION, session)
    assert session["selector"] == "ualice_lecture/proof:high"
    assert session["role_selectors"] == {
        "default": "ualice_lecture/model",
        "compaction": "@default",
        "note_writer": "ualice_lecture/proof:high",
        "note_assistant": "ualice_lecture/other"
        if override == "lecture/other"
        else override or "@note_writer",
        "note_review": "ualice_lecture/other",
    }
    generation = {"role": "note_assistant"}
    runtime._route_execution("alice", IPCMethod.GENERATE, generation)
    suffix = ":high" if override is None else ""
    assert generation["selector"] == f"ualice_lecture/{expected}{suffix}"


def test_bootstrap_defers_missing_writer(tmp_path):
    runtime = RuntimeClient(tmp_path)
    runtime.register_role(
        "notes", "note_assistant", "Assistant", default_selector="@note_writer"
    )
    roles = runtime._bootstrap()["roles"]
    assert roles["note_assistant"] == "@default"
    runtime._persist({"settings": {"roles": roles}})
    runtime.register_role("notes", "note_writer", "Writer")
    assert runtime._bootstrap()["roles"]["note_assistant"] == "@note_writer"


def test_role_default_restored_after_late_registration(client):

    client.register_role(
        "notes", "note_assistant", "Assistant", default_selector="@note_writer"
    )
    assert client._bootstrap()["roles"]["note_assistant"] == "@default"
    client.register_role("notes", "note_writer", "Writer")
    assert client._bootstrap()["roles"]["note_assistant"] == "@note_writer"


def test_role_bootstrap_preserves_saved_selectors(tmp_path):
    store = SettingsStore(user_settings_path(tmp_path, "alice"))
    saved = {
        "default": "lecture/model",
        "first": "lecture/first",
        "second": "lecture/second",
        "obsolete": 7,
    }
    store.update({"llm.roles": saved})
    runtime = RuntimeClient(tmp_path)
    runtime.register_role("one", "first", "First")
    bootstrap = runtime._bootstrap()
    assert [role["id"] for role in bootstrap["registered_roles"]] == [
        "default",
        "compaction",
        "first",
    ]
    assert bootstrap["roles"]["first"] == "@default"
    normalized = {
        role: bootstrap["roles"][role] for role in ("default", "compaction", "first")
    }
    runtime._persist({"settings": {"roles": normalized}})
    runtime.register_role("two", "second", "Second", input=("text", "image"))
    assert runtime._bootstrap()["roles"]["second"] == "@default"
    assert store.get("llm.roles") == saved


def test_role_sync_without_deadlock(client):
    result = queue.Queue()

    def register():
        try:
            client.register_role("plugin", "custom", "Custom")
            result.put(True)
        except RuntimeError as exc:
            result.put(exc)

    worker = threading.Thread(target=register, daemon=True)
    worker.start()
    assert result.get(timeout=3) is True
    worker.join(3)
    assert not worker.is_alive()
    assert client._bootstrap()["roles"]["custom"] == "@default"
    client.unregister_roles("plugin")
    assert "custom" not in client._bootstrap()["roles"]
    assert not (client.data_dir / "users").exists()


def test_role_sync_restores_later_registration(client):
    client._save_platform_llm(
        client._load_platform_llm()[0],
        {
            "default": "lecture/model",
            "first": "@second",
            "second": "lecture/second",
        },
    )

    client.register_role("one", "first", "First")
    assert client._bootstrap()["roles"]["first"] == "@default"
    client.register_role("two", "second", "Second")
    persisted = client._bootstrap()["roles"]

    assert persisted["first"] == "@second"
    assert persisted["second"] == "lecture/second"
    client._persist({"settings": {"roles": {**persisted, "first": "lecture/updated"}}})
    client.register_role("three", "third", "Third")
    assert client._bootstrap()["roles"]["first"] == "@second"


def test_deferred_default_no_cycle(tmp_path):
    runtime = RuntimeClient(tmp_path)
    runtime._save_platform_llm(
        runtime._load_platform_llm()[0],
        {
            "default": "@later:high",
            "later": "lecture/model:off",
            "compaction": "@default",
        },
    )

    assert runtime._bootstrap()["roles"]["default"] == "lecture/model:high"
    runtime._persist({"settings": {"roles": runtime._bootstrap()["roles"]}})
    runtime.register_role("plugin", "later", "Later")
    assert runtime._bootstrap()["roles"]["default"] == "@later:high"
    runtime.unregister_roles("plugin")
    assert runtime._bootstrap()["roles"]["default"] == "lecture/model:high"
    runtime.register_role("plugin", "later", "Later")
    assert runtime._bootstrap()["roles"]["later"] == "lecture/model:off"


@pytest.mark.parametrize(
    "owner,role,title,formats",
    [
        ("", "custom", "Custom", ("text",)),
        ("plugin", "", "Custom", ("text",)),
        ("plugin", "custom", "", ("text",)),
        ("plugin", "custom", "Custom", ()),
        ("plugin", "custom", "Custom", ("audio",)),
        ("plugin", "custom", "Custom", ("text", "text")),
    ],
)
def test_invalid_role_registration(tmp_path, owner, role, title, formats):
    runtime = RuntimeClient(tmp_path)
    with pytest.raises(ValueError):
        runtime.register_role(owner, role, title, input=formats)
    assert [role["id"] for role in runtime.list_roles()] == ["default", "compaction"]


def test_role_ownership_and_descriptor_copies(tmp_path):
    runtime = RuntimeClient(tmp_path)
    runtime.register_role("one", "custom", "Custom")
    for owner, role in (
        ("one", "custom"),
        ("two", "custom"),
        ("one", "default"),
        ("one", "compaction"),
    ):
        with pytest.raises(ValueError):
            runtime.register_role(owner, role, "Collision")
    descriptors = runtime.list_roles()
    descriptors[-1]["input"].append("image")
    assert runtime.list_roles()[-1]["input"] == ["text"]
    runtime.unregister_roles("two")
    assert runtime.list_roles()[-1]["id"] == "custom"
    runtime.unregister_roles("one")
    assert [role["id"] for role in runtime.list_roles()] == ["default", "compaction"]


def test_unload_removes_owned_roles(tmp_path):
    from config import AppConfig
    from core.plugin import Plugin
    from core.runtime import build_runtime

    class RolePlugin(Plugin):
        id = "custom_plugin"

        def setup(self, ctx):
            ctx.llm.register_role(self.id, "custom", "Custom")

    backend = RuntimeClient(tmp_path)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path), plugins=[RolePlugin()], llm=backend
    )
    runtime.start()
    try:
        assert runtime.llm.list_roles()[-1]["id"] == "custom"
        runtime.unload_plugin("custom_plugin")
        assert [role["id"] for role in runtime.llm.list_roles()] == [
            "default",
            "compaction",
        ]
    finally:
        runtime.stop()


def test_personal_update_survives_service_sync(client):
    client.register_role("one", "first", "First")
    path = user_settings_path(client.data_dir, "alice")
    saved = {"first": "lecture/updated"}
    SettingsStore(path).update({"llm.roles": saved})
    with user_context("alice"):
        client._persist({"settings": {"roles": {"first": "@default"}}})
        client.register_role("two", "second", "Second")
    assert SettingsStore(path).get("llm.roles") == saved
    assert client._bootstrap()["roles"]["first"] == "@default"


def test_personal_catalog_requires_owner(tmp_path):
    runtime = RuntimeClient(tmp_path)
    with pytest.raises(PermissionError):
        runtime.call(IPCMethod.CATALOG, user_id="alice")
    with user_context("bob"), pytest.raises(PermissionError):
        runtime.call(IPCMethod.CATALOG, user_id="alice")


def test_unload_clears_transitive_default_aliases(tmp_path):
    runtime = RuntimeClient(tmp_path)
    runtime._save_platform_llm(
        runtime._load_platform_llm()[0],
        {
            "default": "@middle",
            "middle": "@last",
            "last": "lecture/model",
        },
    )

    runtime.register_role("middle_plugin", "middle", "Middle")
    runtime.register_role("last_plugin", "last", "Last")
    runtime.unregister_roles("last_plugin")
    assert runtime._bootstrap()["roles"] == {
        "default": "lecture/model",
        "compaction": "@default",
        "middle": "@default",
    }

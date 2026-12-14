import json
from urllib.parse import parse_qs, urlencode, urlsplit

from config import AppConfig
from core.runtime import build_runtime
from plugins.llm_core import plugin as llm_plugin
from plugins.settings import SettingsPlugin
from tests.test_llm_catalog import ConfigurationRuntime
from tests.test_note_graph_ui import (
    _login_runtime,
    _page_url,
    _serve,
)

pytest_plugins = ("tests.test_note_graph_ui",)


def test_workspace_restore(reader_page, tmp_path):
    page = reader_page
    valid = {
        "id": "personal-settings",
        "kind": "personal-settings",
        "title": "s",
        "props": {},
    }
    pages = [
        None,
        {**valid, "props": []},
        {**valid, "id": 12},
        {**valid, "props": {"sessionId": "other", "style": "display:none"}},
        {**valid, "kind": "scheduler"},
        {**valid, "kind": "unknown", "id": "missing"},
    ]
    with _serve(_login_runtime(tmp_path), page) as url:
        query = urlencode({"pages": json.dumps(pages), "page": "missing", "x": "a+b"})
        page.goto(f"{url}?{query}#section")
        page.locator('.page-tab.active[data-page-id="personal-settings"]').wait_for()
        assert page.locator(".page-tab").count() == 1
        address = urlsplit(page.url)
        params = parse_qs(address.query)
        assert json.loads(params["pages"][0]) == [valid]
        assert params["page"] == ["personal-settings"]
        assert params["x"] == ["a+b"]
        assert address.fragment == "section"


def test_personal_llm_access(reader_page, tmp_path, monkeypatch):
    page = reader_page
    monkeypatch.setattr(llm_plugin, "RuntimeClient", ConfigurationRuntime)
    runtime = build_runtime(
        AppConfig(data_dir=tmp_path, cookie_secure=False),
        plugins=[SettingsPlugin(), llm_plugin.LLMPlugin()],
    )
    with _serve(runtime, page) as url:
        page.goto(_page_url(url, "personal-settings"))
        section = page.locator('[data-category="section:llm"]')
        section.click()
        checkbox = page.locator("#llm-use-personal")
        page.locator("#llm-use-personal:enabled").wait_for()
        assert not checkbox.is_checked()
        checkbox.click()
        assert checkbox.is_checked()
        with page.expect_response(
            lambda res: (
                res.url.endswith("/api/settings") and res.request.method == "PUT"
            )
        ) as saved:
            page.locator("[data-settings-save]").click()
        assert saved.value.ok
        assert saved.value.request.post_data_json == {
            "values": {"llm.use_personal": True}
        }
        page.locator("#llm-use-personal:checked").wait_for()

        def read_only(route):
            response = route.fetch()
            data = response.json()
            data["permissions"].remove("llm.configuration.write")
            route.fulfill(response=response, json=data)

        page.route("**/api/bootstrap", read_only)
        page.reload()
        section.click()
        page.locator("#llm-use-personal:checked:disabled").wait_for()

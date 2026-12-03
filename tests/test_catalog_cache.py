from __future__ import annotations

from plugins.input.catalog import Catalog

from support import FakeSettings


def test_catalog_reset_fetches_updated_courses(monkeypatch) -> None:
    courses = [{"id": "1", "name": "Original course"}]
    calls = 0

    class Upstream:
        def __init__(self, *, token, base_url):
            pass

        def list_courses(self):
            nonlocal calls
            calls += 1
            return courses

        def close(self):
            pass

    monkeypatch.setattr("plugins.input.catalog.SJTUCatalog", Upstream)
    catalog = Catalog(settings=FakeSettings())
    try:
        assert catalog.list_courses() == courses
        courses = [{"id": "1", "name": "Updated course"}]
        assert catalog.list_courses() == [{"id": "1", "name": "Original course"}]
        assert calls == 1

        catalog.reset()
        assert catalog.list_courses() == courses
        assert calls == 2
    finally:
        catalog.close()

from __future__ import annotations

from unittest import mock

import pytest

from plugins.input.ffmpeg import build_audio_cmd, build_reconnect_args, build_video_cmd
from plugins.input.tree import next_boundary


class TestBuildCommands:
    @pytest.mark.parametrize("sample_rate", [8000, 16000])
    def test_audio_decoder_format(self, sample_rate):
        cmd = build_audio_cmd("lesson.mp4", sample_rate=sample_rate)
        assert cmd[cmd.index("-acodec") + 1] == "pcm_s16le"
        assert cmd[cmd.index("-ar") + 1] == str(sample_rate)
        assert cmd[cmd.index("-ac") + 1] == "1"
        assert cmd[-3:] == ["-f", "s16le", "pipe:1"]

    def test_video_cmd_basic(self):
        cmd = build_video_cmd("http://example.com/stream.flv")
        assert cmd[cmd.index("-c:v") + 1] == "pgm"
        assert cmd[-3:] == ["-f", "image2pipe", "pipe:1"]

    def test_video_cmd_live(self):
        cmd = build_video_cmd("http://example.com/live.flv", live=True)
        assert "nobuffer" in cmd
        assert "low_delay" in cmd

    def test_video_cmd_custom_fps_width(self):
        cmd = build_video_cmd("test.mp4", fps=2.0, width=640)
        assert any("fps=2.0" in s for s in cmd)
        assert any("scale=640:-1" in s for s in cmd)

    def test_headers_passed(self):
        cmd = build_audio_cmd(
            "url",
            headers={"Referer": "https://v.sjtu.edu.cn/", "User-Agent": "test/1.0"},
        )
        assert "-headers" in cmd
        # Multiple headers are joined into "-headers <k1>: <v1>\\r\\n<k2>: <v2>\\r\\n"
        header_arg = cmd[cmd.index("-headers") + 1]
        assert "Referer: https://v.sjtu.edu.cn/" in header_arg
        assert "User-Agent: test/1.0" in header_arg
        assert "-user_agent" in cmd

    def test_reconnect_args(self):
        args = build_reconnect_args(max_retries=5)
        assert args[args.index("-reconnect") + 1] == "1"
        assert args[args.index("-reconnect_streamed") + 1] == "1"
        assert args[args.index("-reconnect_delay_max") + 1] == "5"


class TestCatalog:
    def test_no_token_message(self):
        from integrations.sjtu_canvas import InputError, SJTUCatalog

        cat = SJTUCatalog(token="", base_url="https://oc.sjtu.edu.cn")
        with pytest.raises(InputError):
            cat.list_courses()

    def test_has_token_ignores_env(self, monkeypatch):
        from plugins.input.catalog import Catalog

        monkeypatch.setenv("CANVAS_TOKEN", "env-token-123")
        token = ""
        cat = Catalog(lambda: ("https://canvas.test", token) if token else None)
        assert not cat.has_token()

        token = "account-token"
        assert cat.has_token()

    def test_ttl_cache_expires(self):
        from plugins.input.catalog import Catalog

        counter = [0]

        class FakeSJTUCatalog:
            def list_courses(self):
                counter[0] += 1
                return [{"id": str(counter[0])}]

            def close(self):
                pass

        cat = Catalog(lambda: ("https://canvas.test", "fake"))
        cat._sjt_cat = FakeSJTUCatalog()

        cat.list_courses()
        assert counter[0] == 1
        cat.list_courses()
        assert counter[0] == 1

        cat._cache[("courses",)] = (0.0, [])
        cat.list_courses()
        assert counter[0] == 2

    def test_reset_clears_cache(self):
        from plugins.input.catalog import Catalog

        counter = [0]

        class FakeSJTUCatalog:
            def list_courses(self):
                counter[0] += 1
                return [{"id": str(counter[0])}]

            def close(self):
                pass

        cat = Catalog(lambda: ("https://canvas.test", "fake"))
        cat._sjt_cat = FakeSJTUCatalog()

        cat.list_courses()
        assert counter[0] == 1
        cat.list_courses()
        assert counter[0] == 1

        cat.reset()
        assert cat._sjt_cat is None
        assert len(cat._cache) == 0

        cat._sjt_cat = FakeSJTUCatalog()
        cat.list_courses()
        assert counter[0] == 2

    def test_recordings_cache_per_course(self):
        from plugins.input.catalog import Catalog

        calls = []

        class FakeSJTUCatalog:
            def list_recordings(self, course_id, limit=50):
                calls.append(("list_recordings", course_id, limit))
                return [{"video_id": f"{course_id}-1"}]

            def close(self):
                pass

        cat = Catalog(lambda: ("https://canvas.test", "fake"))
        cat._sjt_cat = FakeSJTUCatalog()

        r1a = cat.list_recordings("42")
        cat.list_recordings("42")
        r2 = cat.list_recordings("99")
        assert len(calls) == 2
        assert r1a[0]["video_id"] == "42-1"
        assert r2[0]["video_id"] == "99-1"


class TestSJTUCatalog:
    def test_rejects_after_close(self):
        from integrations.sjtu_canvas import InputError, SJTUCatalog

        with SJTUCatalog(token="test", base_url="https://canvas.test") as catalog:
            pass
        with pytest.raises(InputError):
            catalog.list_courses()

    def test_list_lives_needs_token(self):
        from integrations.sjtu_canvas import InputError, SJTUCatalog

        cat = SJTUCatalog(token="", base_url="http://localhost")
        with pytest.raises(InputError):
            cat.list_lives("2024-01-01 00:00:00", "2024-01-01 23:59:59")

    def test_live_devices_reports_timeout(self, monkeypatch):
        import httpx2

        from integrations.sjtu_canvas import InputError, SJTUCatalog

        calls = []

        def timeout(*_args, **_kwargs):
            calls.append(True)
            raise httpx2.ReadTimeout("no response")

        monkeypatch.setattr(httpx2.Client, "get", timeout)
        with SJTUCatalog(token="test", base_url="https://canvas.test") as catalog:
            monkeypatch.setattr(
                catalog, "_ensure_live_token", lambda: ("video-token", {})
            )
            with pytest.raises(InputError):
                catalog.get_live_devices("live123")
            assert calls == [True]

    def test_live_name_fallback(self):
        """name field maps subjName > courName > name (real API uses subjName)."""
        from integrations.sjtu_canvas import SJTUCatalog

        fake_records = [
            {
                "id": 200951,
                "subjName": "初等数论",
                "courName": None,
                "clroName": "东下院115",
                "courBeginTime": "2024-12-15 08:00:00",
                "courEndTime": "2024-12-15 09:40:00",
                "status": "0",
            },
            {
                "id": 200952,
                "subjName": None,
                "courName": "Fallback Name",
                "clroName": "东上院201",
                "courBeginTime": "2024-12-15 10:00:00",
                "courEndTime": "2024-12-15 11:40:00",
            },
        ]

        with (
            mock.patch.object(
                SJTUCatalog, "_ensure_live_token", return_value=("fake-jwt", {})
            ),
            mock.patch("httpx2.Client.get") as mock_get,
        ):
            mock_get.return_value.status_code = 200
            mock_get.return_value.json.return_value = {
                "code": 0,
                "data": {"records": fake_records},
            }
            mock_get.return_value.raise_for_status = lambda: None

            cat = SJTUCatalog(token="test", base_url="http://localhost")
            lives = cat.list_lives("2024-12-15 00:00:00", "2024-12-15 23:59:59")
            assert len(lives) == 2
            assert lives[0]["name"] == "初等数论"
            assert lives[1]["name"] == "Fallback Name"
            cat.close()


def test_next_boundary_nearest_future() -> None:
    from datetime import datetime

    now = datetime(2026, 11, 12, 10, 0, 0)
    lives = [
        {"begin": "2026-11-12 09:00:00", "end": "2026-11-12 10:20:00"},
        {"begin": "2026-11-12 10:30:00", "end": "2026-11-12 12:00:00"},
    ]
    assert next_boundary(lives, now=now) == datetime(2026, 11, 12, 10, 20).timestamp()


def test_next_boundary_ignores_past_windows() -> None:
    from datetime import datetime

    now = datetime(2026, 11, 12, 13, 0, 0)
    lives = [{"begin": "2026-11-12 08:00:00", "end": "2026-11-12 09:40:00"}]
    assert next_boundary(lives, now=now) == 0.0

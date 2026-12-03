"""Reader heading anchors and directory links."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup
from test_agent import StubLLMPlugin

from agent_runtime.client import RuntimeClient
from config import load_config
from core import note_document as qa
from core.navigation import Navigation, navigation_scope
from core.runtime import build_runtime
from core.ui import BlockType, render_markdown, render_toc
from plugins.agent import AgentPlugin
from plugins.notes import NotesPlugin
from plugins.reader import ReaderPlugin
from plugins.settings import SettingsPlugin


def test_headings_get_stable_ids() -> None:
    html = render_markdown("# 标题一\n\n## 小节 A\n")
    assert 'id="标题一"' in html
    assert 'id="小节-a"' in html


def test_directory_preserves_heading_text_and_fragments() -> None:
    source = (
        "# 一\n\n"
        "**Energy** $x_1 < x_2$ and `<tag>`\n"
        "---\n\n"
        "### Three\n\n"
        "#### Four\n\n"
        "<h2 id='part%20&amp;two'>Raw &amp; <em>formatted</em></h2>\n"
    )
    document = BeautifulSoup(render_markdown(source), "html.parser")
    directory = BeautifulSoup(render_toc(source), "html.parser")
    links = directory.select(".doc-toc-link")
    assert [link.get_text() for link in links] == [
        "一",
        "Energy $x_1 < x_2$ and <tag>",
        "Three",
        "Raw & formatted",
    ]
    assert [unquote(link["href"][1:]) for link in links] == [
        heading["id"] for heading in document.select("h1[id], h2[id], h3[id]")
    ]


def test_reader_directory_links_past_qa_headings(tmp_path: Path) -> None:
    path = tmp_path / "note.md"
    question = qa.build_block(
        "qa-1",
        "2026-01-01T00:00:00",
        status=qa.QaStatus.DONE,
        question="Why?",
        answer="## Repeated\n\n## Answer only\n\n[Back](#repeated)",
    )
    path.write_text(
        "Intro.\n\n" + question + "\n## Repeated\n\nMore.\n\n## Repeated\n",
        encoding="utf-8",
    )
    runtime = build_runtime(load_config(data_dir=tmp_path), plugins=[ReaderPlugin()])
    runtime.start()
    try:
        reader = runtime.services.require("reader")
        page = reader.show(
            title="Note", docs=[{"key": "note", "label": "Note", "path": str(path)}]
        )
        state = runtime.ui.state()
    finally:
        runtime.stop()

    tab = next(tab for tab in state["right_tabs"] if tab["id"] == "reader-toc")
    directory = BeautifulSoup(tab["toolbox"][0]["blocks"][0]["html"], "html.parser")
    blocks = state["page_content"][page][0]["tabs"][0]["blocks"]
    note = BeautifulSoup(
        "".join(
            block["html"] for block in blocks if block["type"] == BlockType.MARKDOWN
        ),
        "html.parser",
    )
    answer = BeautifulSoup(
        next(block["answer_html"] for block in blocks if block["type"] == BlockType.QA),
        "html.parser",
    )
    heading_ids = [heading["id"] for heading in note.find_all("h2")]
    assert heading_ids == ["repeated", "repeated-1"]
    assert [link["href"] for link in directory.select(".doc-toc-link")] == [
        f"#{anchor}" for anchor in heading_ids
    ]
    answer_ids = {heading["id"] for heading in answer.find_all("h2")}
    assert answer_ids.isdisjoint(heading_ids)
    assert unquote(answer.a["href"][1:]) == answer.h2["id"]


def test_class_contents_before_opening_notes(tmp_path: Path) -> None:
    for sid, name, body in (
        ("one", "note_knowledge.md", "# 知识\n\n## 定义\n"),
        ("one", "note_notice.md", "# 通知\n\n## 日期\n"),
        ("one", "chunk_note_knowledge.md", "# 分段笔记\n\n## 已合并\n"),
        ("two", "chunk_note_knowledge.md", "# 分段笔记\n\n## 例题\n"),
    ):
        path = tmp_path / "sessions" / sid / "notes" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
    runtime = build_runtime(
        load_config(data_dir=tmp_path),
        llm=RuntimeClient(tmp_path),
        plugins=[
            SettingsPlugin(),
            StubLLMPlugin(),
            AgentPlugin(),
            ReaderPlugin(),
            NotesPlugin(),
        ],
    )
    runtime.start()
    try:
        for sid, expected in (
            (
                "one",
                [
                    ("notes", "knowledge", "知识"),
                    ("notes", "knowledge", "定义"),
                    ("notes", "notice", "通知"),
                    ("notes", "notice", "日期"),
                ],
            ),
            (
                "two",
                [
                    ("chunk-notes", "knowledge", "分段笔记"),
                    ("chunk-notes", "knowledge", "例题"),
                ],
            ),
            ("empty", []),
        ):
            with navigation_scope(Navigation(class_id=sid)):
                state = runtime.ui.state()
            assert state["open_pages"] == []
            toc = next(tab for tab in state["right_tabs"] if tab["id"] == "reader-toc")
            links = BeautifulSoup(
                "".join(block["html"] for block in toc["toolbox"][0]["blocks"]),
                "html.parser",
            ).select(".doc-toc-link")
            targets = []
            for link in links:
                url = urlsplit(link["href"])
                query = parse_qs(url.query)
                targets.append(
                    (query["page"][0], query["doc"][0], unquote(url.fragment))
                )
            assert targets == [
                (f"reader:notes:{sid}:{kind}", doc, fragment)
                for kind, doc, fragment in expected
            ]
    finally:
        runtime.stop()

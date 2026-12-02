"""Reader heading anchors and directory links."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup

from config import load_config
from core import note_document as qa
from core.runtime import build_runtime
from core.ui import BlockType, render_markdown, render_toc
from plugins.reader import ReaderPlugin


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

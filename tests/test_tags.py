from pathlib import Path

import numpy as np

from bookshelf.chunk import Chunk
from bookshelf.ingest import tags_for
from bookshelf.store import Store


def test_tags_from_inbox_subfolders():
    inbox = Path("/x/inbox")
    assert tags_for(inbox / "a.epub", inbox) == []
    assert tags_for(inbox / "ai" / "a.epub", inbox) == ["ai"]
    assert tags_for(inbox / "Hobbies" / "Home Cooking" / "a.epub", inbox) == ["hobbies", "home-cooking"]
    assert tags_for(Path("/elsewhere/a.epub"), inbox) == []


def add(store, title, tags):
    c = Chunk(0, 1, "Ch 1", "", "text", f"{title} retries and fallbacks")
    store.add_book(title, "A", title, "f", [], [c], np.ones((1, 384), np.float32) / np.sqrt(384), tags)


def test_tag_filtering(tmp_path):
    s = Store(tmp_path / "t.db")
    add(s, "Agents", ["ai"])
    add(s, "Tracing", ["ai", "observability"])
    add(s, "Cooking", ["hobbies"])
    assert {r["slug"] for r in s.books(["observability"])} == {"tracing"}
    assert {h.book for h in s.search("retries", tags=["ai"], mode="keyword")} == {"agents", "tracing"}
    assert s.search("retries", tags=["nope"], mode="keyword") == []
    s.tag("cooking", add=["AI"], remove=["hobbies"])
    assert s.books(["ai"])[0]["slug"] == "agents" and len(s.books(["ai"])) == 3
    assert s.books(["hobbies"]) == []


def test_watermarked_titles_and_slugs():
    from bookshelf.epub import clean_title
    from bookshelf.store import slugify

    assert clean_title("Post-Training AI (for Some Reader)") == "Post-Training AI"
    assert clean_title("Building Applications with AI Agents (for True Epub)") == "Building Applications with AI Agents"
    assert clean_title("Design (2nd ed.)") == "Design (2nd ed.)"
    assert not slugify("Databricks Certified Generative AI Engineer Associate Study Guide").endswith("-")

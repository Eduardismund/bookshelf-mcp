import numpy as np
import pytest

from bookshelf import store as store_mod
from bookshelf.chunk import Chunk
from bookshelf.store import ModelMismatch, Store

DIM = 8


def unit(i):
    v = np.zeros(DIM, np.float32)
    v[i] = 1.0
    return v


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(store_mod, "embed", lambda texts: np.stack([unit(0)] * len(texts)))
    return tmp_path / "index" / "bookshelf.db"


def add(s, title, axis, file=None):
    chunks = [Chunk(0, 1, "One", "", "text", f"{title} passage")]
    return s.add_book(title, "A", title, file, [], chunks, np.stack([unit(axis)]))


def titles(hits):
    return [h.title for h in hits]


def test_server_sees_books_ingested_by_another_process(db):
    server, cli = Store(db), Store(db)
    add(cli, "first", 1)
    assert titles(server.search("x", mode="vector")) == ["first"]
    add(cli, "second", 0)
    assert titles(server.search("x", mode="vector"))[0] == "second"


def test_server_survives_book_removed_by_another_process(db):
    server, cli = Store(db), Store(db)
    add(cli, "gone", 0)
    add(cli, "kept", 1)
    assert len(server.search("x", mode="vector")) == 2
    cli.remove_book("gone")
    assert titles(server.search("x", mode="vector")) == ["kept"]


def test_stale_ids_are_skipped(db):
    s = Store(db)
    add(s, "only", 0)
    s._load_matrix()
    s.db.execute("DELETE FROM books")
    assert s.search("x", mode="vector") == []


def test_model_mismatch_is_refused(db):
    add(Store(db, model="model-a"), "book", 0)
    other = Store(db, model="model-b")
    with pytest.raises(ModelMismatch, match="model-a"):
        other.search("x", mode="vector")
    with pytest.raises(ModelMismatch):
        add(other, "another", 1)
    assert titles(other.search("book", mode="keyword")) == ["book"]


def test_remove_deletes_library_file_only(db, tmp_path):
    lib = tmp_path / "library"
    lib.mkdir()
    inside, outside = lib / "in.epub", tmp_path / "out.epub"
    inside.write_text("x")
    outside.write_text("x")
    s = Store(db)
    add(s, "in", 0, str(inside))
    add(s, "out", 1, str(outside))
    assert s.remove_book("in") and s.remove_book("out")
    assert not inside.exists() and outside.exists()
    assert not s.remove_book("in")


def test_chunking_mismatch_is_refused(db):
    add(Store(db, chunks="a"), "book", 0)
    with pytest.raises(store_mod.ChunkingMismatch):
        add(Store(db, chunks="b"), "another", 1)


def test_replace_chunks_swaps_text_and_vectors(db):
    s = Store(db)
    book_id = add(s, "book", 1)
    s.search("x", mode="vector")
    s.replace_chunks(book_id, [Chunk(0, 1, "One", "", "text", "fresh text")], np.stack([unit(0)]))
    assert [h.text for h in s.search("x", mode="vector")] == ["fresh text"]
    assert [h.text for h in s.search("fresh", mode="keyword")] == ["fresh text"]


def two_books(s):
    s.add_book("A", "x", "a", None, [], [Chunk(0, 1, "One", "", "text", "alpha alpha alpha")], np.stack([unit(1)]))
    s.add_book("B", "x", "b", None, [], [Chunk(0, 1, "One", "", "text", "alpha beta gamma delta epsilon zeta")], np.stack([unit(0)]))


def test_fusion_weights_decide_between_retrievers(db):
    s = Store(db)
    two_books(s)
    assert titles(s.search("alpha", mode="keyword"))[0] == "A"
    assert titles(s.search("alpha", mode="vector"))[0] == "B"
    assert titles(s.search("alpha", weights=(2.0, 1.0)))[0] == "A"
    assert titles(s.search("alpha", weights=(1.0, 2.0)))[0] == "B"


def test_stopwords_do_not_match(db):
    s = Store(db)
    two_books(s)
    s.add_book("C", "x", "c", None, [], [Chunk(0, 1, "One", "", "text", "how is the weather")], np.stack([unit(2)]))
    assert s.search("how is the", mode="keyword") == []
    assert titles(s.search("how is the", mode="keyword", stopwords=False)) == ["C"]
    assert titles(s.search("the alpha", mode="keyword"))[0] == "A"


def test_reranker_reorders_candidates(db, monkeypatch):
    class Fake:
        def rerank(self, query, docs, batch_size=16):
            return [float("beta" in d) for d in docs]

    monkeypatch.setattr(store_mod, "reranker", lambda name: Fake())
    s = Store(db)
    two_books(s)
    assert titles(s.search("alpha", weights=(2.0, 1.0)))[0] == "A"
    assert titles(s.search("alpha", weights=(2.0, 1.0), rerank="fake"))[0] == "B"


def test_multiple_queries_and_hyde_are_fused(db, monkeypatch):
    s = Store(db)
    two_books(s)
    assert titles(s.search(["gamma"], mode="keyword")) == ["B"]
    assert set(titles(s.search(["gamma", "alpha alpha"], mode="keyword"))) == {"A", "B"}
    seen = []
    monkeypatch.setattr(store_mod, "embed", lambda texts: seen.extend(texts) or np.stack([unit(1)] * len(texts)))
    assert titles(s.search("zzz", mode="vector", hyde="a passage about alpha"))[0] == "A"
    assert "a passage about alpha" in seen and any(t.startswith(store_mod.QUERY_PREFIX) for t in seen)


def test_concurrent_tool_calls_share_one_store(db):
    from concurrent.futures import ThreadPoolExecutor

    s = Store(db)
    for i in range(6):
        add(s, f"book{i}", i % DIM)
    first = s.books(None)[0]["slug"]
    pid = s.search("passage", mode="keyword")[0].id

    def call(i):
        for _ in range(40):
            match i % 4:
                case 0: s.search("passage", k=3)
                case 1: s.around(pid, 2, 2)
                case 2: s.books(None)
                case 3: s.chapters(first)
        return True

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(call, range(16)))

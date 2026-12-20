from bookshelf import chunk as chunk_mod
from bookshelf.chunk import approx_tokens, chunk_book
from bookshelf.epub import Block, Book, Document


def book(*blocks):
    return Book("T", "A", [Document("c1.xhtml", [Block("heading", "Chapter 1. Intro", 1), *blocks])], [])


def para(i, words=60):
    return Block("text", " ".join(f"w{i}x{j}." for j in range(words)))


def test_no_chunk_exceeds_max_even_for_huge_paragraphs_and_code():
    huge = Block("text", " ".join(f"word{j}." for j in range(3000)))
    code = Block("code", "\n".join(f"line_{j} = compute({j})" for j in range(800)))
    chunks = chunk_book(book(huge, code))
    assert len(chunks) > 5
    assert all(approx_tokens(c.text) <= chunk_mod.MAX_TOKENS for c in chunks)
    assert sum(c.kind == "code" for c in chunks) > 1


def test_overlap_repeats_tail_without_duplicate_only_chunks(monkeypatch):
    monkeypatch.setattr(chunk_mod, "OVERLAP_TOKENS", 100)
    chunks = chunk_book(book(*[para(i) for i in range(12)]))
    assert len(chunks) > 2
    for a, b in zip(chunks, chunks[1:]):
        assert a.text.split("\n\n")[-1] == b.text.split("\n\n")[0]
        assert b.text != a.text.split("\n\n")[-1]


def test_no_overlap_by_default():
    chunks = chunk_book(book(*[para(i) for i in range(12)]))
    texts = [p for c in chunks for p in c.text.split("\n\n")]
    assert len(texts) == len(set(texts)) == 12

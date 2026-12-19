import hashlib
import json
import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .chunk import Chunk, embed_text

HOME = Path(os.environ.get("BOOKSHELF_HOME", Path.home() / "data" / "books"))
DB_PATH = HOME / "index" / "bookshelf.db"
MODEL = os.environ.get("BOOKSHELF_MODEL", "BAAI/bge-small-en-v1.5")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
RRF_K = 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    author TEXT,
    sha256 TEXT UNIQUE NOT NULL,
    file TEXT,
    ingested_at REAL,
    warnings TEXT
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    ord INTEGER NOT NULL,
    chapter_no INTEGER,
    chapter TEXT,
    section TEXT,
    kind TEXT,
    text TEXT NOT NULL,
    flags TEXT,
    vec BLOB
);
CREATE INDEX IF NOT EXISTS chunks_book ON chunks(book_id, ord);
CREATE TABLE IF NOT EXISTS book_tags (
    book_id INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    tag TEXT NOT NULL,
    PRIMARY KEY (book_id, tag)
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, chapter, section, content='chunks', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid, text, chapter, section) VALUES (new.id, new.text, new.chapter, new.section);
END;
CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts, rowid, text, chapter, section) VALUES ('delete', old.id, old.text, old.chapter, old.section);
END;
"""


def slugify(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower())[:60].strip("-")


def normalize_tag(t: str) -> str:
    return slugify(t)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


_embedder = None


def embedder():
    global _embedder
    if _embedder is None:
        from fastembed import TextEmbedding

        _embedder = TextEmbedding(MODEL, cache_dir=str(Path.home() / ".cache" / "fastembed"))
    return _embedder


def embed(texts: list[str]) -> np.ndarray:
    vecs = np.array(list(embedder().embed(texts, batch_size=32)), dtype=np.float32)
    return vecs / np.linalg.norm(vecs, axis=1, keepdims=True)


@dataclass
class Hit:
    id: int
    book: str
    title: str
    author: str
    chapter_no: int
    chapter: str
    section: str
    kind: str
    text: str
    flags: str
    score: float


class Store:
    def __init__(self, path: Path = DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self._matrix = None

    def find_book(self, digest: str, slug: str | None = None):
        if slug is None:
            return self.db.execute("SELECT * FROM books WHERE sha256 = ?", (digest,)).fetchone()
        return self.db.execute("SELECT * FROM books WHERE sha256 = ? OR slug = ?", (digest, slug)).fetchone()

    def unique_slug(self, slug: str) -> str:
        candidate, n = slug, 2
        while self.db.execute("SELECT 1 FROM books WHERE slug = ?", (candidate,)).fetchone():
            candidate, n = f"{slug}-{n}", n + 1
        return candidate

    def add_book(self, title, author, digest, file, warnings, chunks: list[Chunk], vecs: np.ndarray, tags=(), slug=None) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO books (slug, title, author, sha256, file, ingested_at, warnings) VALUES (?,?,?,?,?,?,?)",
                (slug or slugify(title), title, author, digest, file, time.time(), json.dumps(warnings)),
            )
            book_id = cur.lastrowid
            self.db.executemany("INSERT OR IGNORE INTO book_tags VALUES (?,?)", [(book_id, t) for t in tags])
            self.db.executemany(
                "INSERT INTO chunks (book_id, ord, chapter_no, chapter, section, kind, text, flags, vec) VALUES (?,?,?,?,?,?,?,?,?)",
                [
                    (book_id, c.ord, c.chapter_no, c.chapter, c.section, c.kind, c.text, c.flags, v.tobytes())
                    for c, v in zip(chunks, vecs)
                ],
            )
        self._matrix = None
        return book_id

    def remove_book(self, slug: str) -> bool:
        with self.db:
            n = self.db.execute("DELETE FROM books WHERE slug = ?", (slug,)).rowcount
        self._matrix = None
        return n > 0

    def tag(self, slug: str, add=(), remove=()) -> bool:
        row = self.db.execute("SELECT id FROM books WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            return False
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO book_tags VALUES (?,?)", [(row["id"], normalize_tag(t)) for t in add])
            self.db.executemany("DELETE FROM book_tags WHERE book_id = ? AND tag = ?", [(row["id"], normalize_tag(t)) for t in remove])
        return True

    def slugs_with_tags(self, tags: list[str]) -> list[str]:
        tags = [normalize_tag(t) for t in tags]
        return [
            r[0]
            for r in self.db.execute(
                f"""SELECT b.slug FROM books b JOIN book_tags t ON t.book_id = b.id
                    WHERE t.tag IN ({','.join('?' * len(tags))}) GROUP BY b.id""",
                tags,
            )
        ]

    def books(self, tags: list[str] | None = None):
        rows = self.db.execute(
            """SELECT b.slug, b.title, b.author, b.warnings,
                      (SELECT GROUP_CONCAT(tag, ', ') FROM (SELECT tag FROM book_tags WHERE book_id = b.id ORDER BY tag)) AS tags,
                      COUNT(c.id) AS chunks, MAX(c.chapter_no) AS chapters, SUM(c.flags != '') AS flagged
               FROM books b LEFT JOIN chunks c ON c.book_id = b.id GROUP BY b.id ORDER BY b.title"""
        ).fetchall()
        if tags:
            keep = set(self.slugs_with_tags(tags))
            rows = [r for r in rows if r["slug"] in keep]
        return rows

    def chapters(self, slug: str):
        return self.db.execute(
            """SELECT c.chapter_no, c.chapter, COUNT(*) AS chunks, GROUP_CONCAT(DISTINCT c.section) AS sections
               FROM chunks c JOIN books b ON b.id = c.book_id WHERE b.slug = ?
               GROUP BY c.chapter_no ORDER BY c.chapter_no""",
            (slug,),
        ).fetchall()

    def _load_matrix(self):
        if self._matrix is None:
            rows = self.db.execute("SELECT c.id, b.slug, c.vec FROM chunks c JOIN books b ON b.id = c.book_id").fetchall()
            ids = np.array([r["id"] for r in rows], dtype=np.int64)
            slugs = np.array([r["slug"] for r in rows])
            mat = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32).reshape(len(rows), -1) if rows else np.zeros((0, 384), np.float32)
            self._matrix = (ids, slugs, mat)
        return self._matrix

    def _fts(self, query: str, books: list[str] | None, n: int) -> list[int]:
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1]
        if not terms:
            return []
        match = " OR ".join(f'"{t}"' for t in terms)
        sql = """SELECT f.rowid FROM chunks_fts f JOIN chunks c ON c.id = f.rowid JOIN books b ON b.id = c.book_id
                 WHERE chunks_fts MATCH ?"""
        args: list = [match]
        if books:
            sql += f" AND b.slug IN ({','.join('?' * len(books))})"
            args += books
        sql += " ORDER BY bm25(chunks_fts, 1.0, 2.0, 2.0) LIMIT ?"
        return [r[0] for r in self.db.execute(sql, args + [n])]

    def _vector(self, query: str, books: list[str] | None, n: int) -> list[int]:
        ids, slugs, mat = self._load_matrix()
        if not len(ids):
            return []
        q = embed([QUERY_PREFIX + query])[0]
        scores = mat @ q
        if books:
            scores = np.where(np.isin(slugs, books), scores, -np.inf)
        top = np.argsort(-scores)[:n]
        return [int(ids[i]) for i in top if np.isfinite(scores[i])]

    def search(self, query: str, books: list[str] | None = None, k: int = 8, mode: str = "hybrid", tags: list[str] | None = None) -> list[Hit]:
        if tags:
            tagged = self.slugs_with_tags(tags)
            books = [b for b in books if b in tagged] if books else tagged
            if not books:
                return []
        pool = max(50, k * 5)
        ranked = {}
        if mode in ("hybrid", "keyword"):
            for r, cid in enumerate(self._fts(query, books, pool)):
                ranked[cid] = ranked.get(cid, 0.0) + 1.0 / (RRF_K + r + 1)
        if mode in ("hybrid", "vector"):
            for r, cid in enumerate(self._vector(query, books, pool)):
                ranked[cid] = ranked.get(cid, 0.0) + 1.0 / (RRF_K + r + 1)
        best = sorted(ranked.items(), key=lambda x: -x[1])[:k]
        return [self.get(cid, score) for cid, score in best]

    def get(self, cid: int, score: float = 0.0) -> Hit:
        r = self.db.execute(
            """SELECT c.*, b.slug, b.title, b.author FROM chunks c JOIN books b ON b.id = c.book_id WHERE c.id = ?""",
            (cid,),
        ).fetchone()
        return Hit(r["id"], r["slug"], r["title"], r["author"], r["chapter_no"], r["chapter"], r["section"], r["kind"], r["text"], r["flags"] or "", score)

    def around(self, cid: int, before: int, after: int) -> list[Hit]:
        r = self.db.execute("SELECT book_id, ord FROM chunks WHERE id = ?", (cid,)).fetchone()
        if r is None:
            return []
        rows = self.db.execute(
            "SELECT id FROM chunks WHERE book_id = ? AND ord BETWEEN ? AND ? ORDER BY ord",
            (r["book_id"], r["ord"] - before, r["ord"] + after),
        ).fetchall()
        return [self.get(x["id"]) for x in rows]

    def chapter(self, slug: str, chapter_no: int, offset: int, limit: int) -> tuple[list[Hit], int]:
        rows = self.db.execute(
            """SELECT c.id FROM chunks c JOIN books b ON b.id = c.book_id
               WHERE b.slug = ? AND c.chapter_no = ? ORDER BY c.ord""",
            (slug, chapter_no),
        ).fetchall()
        return [self.get(x["id"]) for x in rows[offset : offset + limit]], len(rows)

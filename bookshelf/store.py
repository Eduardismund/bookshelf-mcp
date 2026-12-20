import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import wraps
from itertools import islice
from pathlib import Path

import numpy as np

from .chunk import Chunk, chunking, embed_text

HOME = Path(os.environ.get("BOOKSHELF_HOME", Path.home() / "data" / "books"))
DB_PATH = HOME / "index" / "bookshelf.db"
MODEL = os.environ.get("BOOKSHELF_MODEL", "BAAI/bge-small-en-v1.5")
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
RRF_K = 60
KEYWORD_WEIGHT = float(os.environ.get("BOOKSHELF_KEYWORD_WEIGHT", 1.0))
VECTOR_WEIGHT = float(os.environ.get("BOOKSHELF_VECTOR_WEIGHT", 1.0))
RERANKER = os.environ.get("BOOKSHELF_RERANKER", "")
RERANK_POOL = 30
STOPWORDS = frozenset(
    "a an and are as at be but by can do does for from how i if in into is it its me my of on or should so that the "
    "their them then there these they this to was we what when where which who why will with you your".split()
)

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
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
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


_counter = None
MAX_MODEL_TOKENS = 512


def token_counter():
    global _counter
    if _counter is None:
        from tokenizers import Tokenizer

        tok = Tokenizer.from_str(embedder().model.tokenizer.to_str())
        tok.no_truncation()
        tok.no_padding()
        _counter = lambda s: len(tok.encode(s).ids)
    return _counter


_rerankers = {}


def reranker(name: str):
    if name not in _rerankers:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        _rerankers[name] = TextCrossEncoder(name, cache_dir=str(Path.home() / ".cache" / "fastembed"))
    return _rerankers[name]


def embed(texts: list[str]) -> np.ndarray:
    vecs = np.array(list(embedder().embed(texts, batch_size=64)), dtype=np.float32)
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


class ModelMismatch(RuntimeError):
    pass


class ChunkingMismatch(RuntimeError):
    pass


def _locked(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return call


class Store:
    def __init__(self, path: Path = DB_PATH, model: str | None = None, chunks: str | None = None):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.library = path.parent.parent / "library"
        self.model = model or MODEL
        self.chunking = chunks or chunking()
        self._lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.executescript(SCHEMA)
        self._matrix = None
        self._version = None

    @_locked
    def meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    @_locked
    def set_meta(self, key: str, value: str):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    @_locked
    def check_model(self):
        built = self.meta("model")
        if built is None:
            self.set_meta("model", self.model)
        elif built != self.model:
            raise ModelMismatch(
                f"index was built with {built} but BOOKSHELF_MODEL is {self.model}; "
                "use the original model, or rebuild the index with the new one"
            )

    @_locked
    def check_chunking(self):
        built = self.meta("chunking")
        if built is None:
            self.set_meta("chunking", self.chunking)
        elif built != self.chunking:
            raise ChunkingMismatch(
                f"index was chunked with {built} but the current settings are {self.chunking}; "
                "restore the settings, or run `bookshelf reindex` to rechunk every book"
            )

    @_locked
    def find_book(self, digest: str, slug: str | None = None):
        if slug is None:
            return self.db.execute("SELECT * FROM books WHERE sha256 = ?", (digest,)).fetchone()
        return self.db.execute("SELECT * FROM books WHERE sha256 = ? OR slug = ?", (digest, slug)).fetchone()

    @_locked
    def unique_slug(self, slug: str) -> str:
        candidate, n = slug, 2
        while self.db.execute("SELECT 1 FROM books WHERE slug = ?", (candidate,)).fetchone():
            candidate, n = f"{slug}-{n}", n + 1
        return candidate

    @_locked
    def add_book(self, title, author, digest, file, warnings, chunks: list[Chunk], vecs: np.ndarray, tags=(), slug=None) -> int:
        self.check_model()
        self.check_chunking()
        with self.db:
            cur = self.db.execute(
                "INSERT INTO books (slug, title, author, sha256, file, ingested_at, warnings) VALUES (?,?,?,?,?,?,?)",
                (slug or slugify(title), title, author, digest, file, time.time(), json.dumps(warnings)),
            )
            book_id = cur.lastrowid
            self.db.executemany("INSERT OR IGNORE INTO book_tags VALUES (?,?)", [(book_id, t) for t in tags])
            self._insert_chunks(book_id, chunks, vecs)
        self._matrix = None
        return book_id

    def _insert_chunks(self, book_id: int, chunks: list[Chunk], vecs: np.ndarray):
        self.db.executemany(
            "INSERT INTO chunks (book_id, ord, chapter_no, chapter, section, kind, text, flags, vec) VALUES (?,?,?,?,?,?,?,?,?)",
            [(book_id, c.ord, c.chapter_no, c.chapter, c.section, c.kind, c.text, c.flags, v.tobytes()) for c, v in zip(chunks, vecs)],
        )

    @_locked
    def replace_chunks(self, book_id: int, chunks: list[Chunk], vecs: np.ndarray):
        self.check_model()
        with self.db:
            self.db.execute("DELETE FROM chunks WHERE book_id = ?", (book_id,))
            self._insert_chunks(book_id, chunks, vecs)
        self._matrix = None

    @_locked
    def remove_book(self, slug: str) -> bool:
        row = self.db.execute("SELECT file FROM books WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            return False
        with self.db:
            self.db.execute("DELETE FROM books WHERE slug = ?", (slug,))
        self._matrix = None
        if row["file"]:
            f = Path(row["file"])
            if f.resolve().is_relative_to(self.library.resolve()):
                f.unlink(missing_ok=True)
        return True

    @_locked
    def tag(self, slug: str, add=(), remove=()) -> bool:
        row = self.db.execute("SELECT id FROM books WHERE slug = ?", (slug,)).fetchone()
        if row is None:
            return False
        with self.db:
            self.db.executemany("INSERT OR IGNORE INTO book_tags VALUES (?,?)", [(row["id"], normalize_tag(t)) for t in add])
            self.db.executemany("DELETE FROM book_tags WHERE book_id = ? AND tag = ?", [(row["id"], normalize_tag(t)) for t in remove])
        return True

    @_locked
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

    @_locked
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

    @_locked
    def chapters(self, slug: str):
        return self.db.execute(
            """SELECT c.chapter_no, c.chapter, COUNT(*) AS chunks, GROUP_CONCAT(DISTINCT c.section) AS sections
               FROM chunks c JOIN books b ON b.id = c.book_id WHERE b.slug = ?
               GROUP BY c.chapter_no ORDER BY c.chapter_no""",
            (slug,),
        ).fetchall()

    def _load_matrix(self):
        version = self.db.execute("PRAGMA data_version").fetchone()[0]
        if version != self._version:
            self._matrix, self._version = None, version
        if self._matrix is None:
            rows = self.db.execute("SELECT c.id, b.slug, c.vec FROM chunks c JOIN books b ON b.id = c.book_id").fetchall()
            ids = np.array([r["id"] for r in rows], dtype=np.int64)
            slugs = np.array([r["slug"] for r in rows])
            mat = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32).reshape(len(rows), -1) if rows else np.zeros((0, 384), np.float32)
            self._matrix = (ids, slugs, mat)
        return self._matrix

    def _fts(self, query: str, books: list[str] | None, n: int, stopwords: bool = True) -> list[int]:
        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 1 and not (stopwords and t in STOPWORDS)]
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

    def _vector(self, query: str, books: list[str] | None, n: int, as_passage: bool = False) -> list[int]:
        ids, slugs, mat = self._load_matrix()
        if not len(ids):
            return []
        self.check_model()
        q = embed([query if as_passage else QUERY_PREFIX + query])[0]
        scores = mat @ q
        if books:
            scores = np.where(np.isin(slugs, books), scores, -np.inf)
        top = np.argsort(-scores)[:n]
        return [int(ids[i]) for i in top if np.isfinite(scores[i])]

    @_locked
    def search(
        self,
        query: str | list[str],
        books: list[str] | None = None,
        k: int = 8,
        mode: str = "hybrid",
        tags: list[str] | None = None,
        weights: tuple[float, float] | None = None,
        rerank: str | None = None,
        stopwords: bool = True,
        hyde: str | None = None,
    ) -> list[Hit]:
        if tags:
            tagged = self.slugs_with_tags(tags)
            books = [b for b in books if b in tagged] if books else tagged
            if not books:
                return []
        kw_weight, vec_weight = weights or (KEYWORD_WEIGHT, VECTOR_WEIGHT)
        rerank = RERANKER if rerank is None else rerank
        pool = max(50, k * 5)
        queries = [query] if isinstance(query, str) else [q for q in query if q.strip()]
        lists = []
        for q in queries:
            if mode in ("hybrid", "keyword"):
                lists.append((kw_weight, self._fts(q, books, pool, stopwords)))
            if mode in ("hybrid", "vector"):
                lists.append((vec_weight, self._vector(q, books, pool)))
        if hyde and mode in ("hybrid", "vector"):
            lists.append((vec_weight, self._vector(hyde, books, pool, as_passage=True)))
        ranked = {}
        for weight, ids in lists:
            for r, cid in enumerate(ids):
                ranked[cid] = ranked.get(cid, 0.0) + weight / (RRF_K + r + 1)
        query = queries[0] if queries else ""
        hits = (self.get(cid, score) for cid, score in sorted(ranked.items(), key=lambda x: -x[1]))
        hits = (h for h in hits if h is not None)
        if not rerank:
            return list(islice(hits, k))
        candidates = list(islice(hits, max(k, RERANK_POOL)))
        docs = [" > ".join(x for x in (h.chapter, h.section) if x) + "\n\n" + h.text for h in candidates]
        scores = list(reranker(rerank).rerank(query, docs, batch_size=16))
        for h, sc in zip(candidates, scores):
            h.score = float(sc)
        return sorted(candidates, key=lambda h: -h.score)[:k]

    @_locked
    def get(self, cid: int, score: float = 0.0) -> Hit | None:
        r = self.db.execute(
            """SELECT c.*, b.slug, b.title, b.author FROM chunks c JOIN books b ON b.id = c.book_id WHERE c.id = ?""",
            (cid,),
        ).fetchone()
        if r is None:
            return None
        return Hit(r["id"], r["slug"], r["title"], r["author"], r["chapter_no"], r["chapter"], r["section"], r["kind"], r["text"], r["flags"] or "", score)

    @_locked
    def around(self, cid: int, before: int, after: int) -> list[Hit]:
        r = self.db.execute("SELECT book_id, ord FROM chunks WHERE id = ?", (cid,)).fetchone()
        if r is None:
            return []
        rows = self.db.execute(
            "SELECT id FROM chunks WHERE book_id = ? AND ord BETWEEN ? AND ? ORDER BY ord",
            (r["book_id"], r["ord"] - before, r["ord"] + after),
        ).fetchall()
        return [self.get(x["id"]) for x in rows]

    @_locked
    def chapter(self, slug: str, chapter_no: int, offset: int, limit: int) -> tuple[list[Hit], int]:
        rows = self.db.execute(
            """SELECT c.id FROM chunks c JOIN books b ON b.id = c.book_id
               WHERE b.slug = ? AND c.chapter_no = ? ORDER BY c.ord""",
            (slug, chapter_no),
        ).fetchall()
        return [self.get(x["id"]) for x in rows[offset : offset + limit]], len(rows)

import shutil
import time
from pathlib import Path

from .chunk import approx_tokens, chunk_book, chunking, embed_text
from .epub import UnsafeEpub, read_epub
from .markdown import SUFFIXES as MD_SUFFIXES
from .markdown import read_markdown
from .store import HOME, MAX_MODEL_TOKENS, Store, embed, normalize_tag, sha256, slugify, token_counter

INBOX = HOME / "inbox"
LIBRARY = HOME / "library"
REJECTED = HOME / "rejected"
READERS = {".epub": read_epub, **{s: read_markdown for s in MD_SUFFIXES}}


def read_book(path: Path):
    reader = READERS.get(path.suffix.lower())
    if reader is None:
        raise ValueError(f"unsupported format {path.suffix or '(none)'}; supported: {', '.join(sorted(READERS))}")
    return reader(path)


def tags_for(path: Path, inbox: Path = INBOX) -> list[str]:
    try:
        parts = path.parent.relative_to(inbox).parts
    except ValueError:
        return []
    return [t for t in (normalize_tag(p) for p in parts) if t]


def ingest_file(store: Store, path: Path, log=print) -> str:
    tags = tags_for(path)
    digest = sha256(path)
    try:
        book = read_book(path)
    except (UnsafeEpub, KeyError, AttributeError, OSError, ValueError) as e:
        REJECTED.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), REJECTED / path.name)
        return f"REJECTED {path.name}: {e}"
    slug = slugify(book.title)
    same_title_is_duplicate = path.suffix.lower() == ".epub"
    if (existing := store.find_book(digest, slug if same_title_is_duplicate else None)) is not None:
        path.unlink()
        if tags:
            store.tag(existing["slug"], add=tags)
        return f"SKIP duplicate of '{existing['title']}'" + (f" (tags merged: {', '.join(tags)})" if tags else "")
    slug = store.unique_slug(slug)
    store.check_chunking()
    t = time.time()
    chunks, vecs, too_long = chunk_and_embed(book, book.title, log)
    if not chunks:
        return f"REJECTED {path.name}: no text extracted"
    LIBRARY.mkdir(parents=True, exist_ok=True)
    dest = LIBRARY / f"{slug}{path.suffix.lower()}"
    shutil.move(str(path), dest)
    store.add_book(book.title, book.author, digest, str(dest), book.warnings, chunks, vecs, tags, slug)
    flagged = sum(1 for c in chunks if c.flags)
    msg = f"OK {slug} [{', '.join(tags) or 'untagged'}]: {len(chunks)} chunks, {max(c.chapter_no for c in chunks)} chapters, {time.time() - t:.0f}s"
    if flagged:
        msg += f", {flagged} chunks with instruction-like text (review with `bookshelf flagged {slug}`)"
    if too_long:
        msg += f"\n  warning: {too_long} chunks exceed the embedding model's {MAX_MODEL_TOKENS} tokens and are truncated"
    for w in book.warnings:
        msg += f"\n  warning: {w}"
    return msg


def chunk_and_embed(book, title: str, log=print):
    count = token_counter()
    chunks = chunk_book(book, count)
    if not chunks:
        return [], None, 0
    texts = [embed_text(title, c) for c in chunks]
    too_long = sum(count(t) > MAX_MODEL_TOKENS for t in texts)
    log(f"  embedding {len(chunks)} chunks of '{title}'...")
    return chunks, embed(texts), too_long


def reindex(slugs: list[str] | None = None, log=print):
    store = Store()
    built = store.meta("chunking")
    if slugs and built not in (None, store.chunking):
        raise SystemExit(f"index was chunked with {built}; rechunking only some books would mix settings, run `bookshelf reindex` without books")
    rows = store.db.execute("SELECT id, slug, title, file FROM books ORDER BY title").fetchall()
    rows = [r for r in rows if not slugs or r["slug"] in slugs]
    log(f"rechunking {len(rows)} books with {store.chunking}")
    for r in rows:
        t = time.time()
        path = Path(r["file"] or "")
        if not path.is_file():
            log(f"SKIP {r['slug']}: file missing ({path})")
            continue
        chunks, vecs, too_long = chunk_and_embed(read_book(path), r["title"], log=lambda m: None)
        if not chunks:
            log(f"SKIP {r['slug']}: no text extracted")
            continue
        store.replace_chunks(r["id"], chunks, vecs)
        log(f"OK {r['slug']}: {len(chunks)} chunks, {too_long} truncated, {time.time() - t:.0f}s")
    store.set_meta("chunking", store.chunking)


def ingest(paths: list[Path] | None = None, log=print):
    store = Store()
    files = paths or sorted(p for p in INBOX.rglob("*") if p.is_file() and p.suffix.lower() in READERS)
    if not files:
        log(f"nothing to ingest in {INBOX}")
    for p in files:
        log(f"{p.relative_to(INBOX) if p.is_relative_to(INBOX) else p.name}")
        log("  " + ingest_file(store, p, log))

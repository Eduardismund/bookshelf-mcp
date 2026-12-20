import os
import re
from dataclasses import dataclass

from .epub import Book

SKIP_DOCS = re.compile(r"^(praise for|dedication$|index$|colophon$|copyright|(brief )?table of contents|contents$|about this e?book)", re.I)

BARE_NUMBER = re.compile(r"(chapter\s+)?\d+[.:]?", re.I)

TARGET_TOKENS = int(os.environ.get("BOOKSHELF_CHUNK_TARGET", 400))
MAX_TOKENS = int(os.environ.get("BOOKSHELF_CHUNK_MAX", 480))
OVERLAP_TOKENS = int(os.environ.get("BOOKSHELF_CHUNK_OVERLAP", 0))
SENTENCE = re.compile(r"(?<=[.!?])\s+")


def chunking() -> str:
    return f"tokens target={TARGET_TOKENS} max={MAX_TOKENS} overlap={OVERLAP_TOKENS}"

SUSPICIOUS = re.compile(
    r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|prompts?)"
    r"|disregard (all |the )?(previous|prior|above)"
    r"|you are now (a|an|in) "
    r"|new instructions?:"
    r"|<\|?(im_start|im_end|system|endoftext)\|?>"
    r"|\[/?INST\]"
    r"|(assistant|claude|ai)\s*[:,]\s*(please )?(run|execute|call|fetch|send|delete|curl)",
    re.I,
)


@dataclass
class Chunk:
    ord: int
    chapter_no: int
    chapter: str
    section: str
    kind: str
    text: str
    flags: str = ""


def approx_tokens(s: str) -> int:
    return int(len(s.split()) * 1.4) + s.count("\n")


def _pack(units: list[str], sep: str, count, limit: int) -> list[str]:
    out, cur = [], []
    for u in units:
        if count(u) > limit:
            words = u.split(" ")
            if len(words) > 1:
                mid = len(words) // 2
                halves = [" ".join(words[:mid]), " ".join(words[mid:])]
            else:
                mid = max(1, len(u) // 2)
                halves = [u[:mid], u[mid:]]
            if cur:
                out.append(sep.join(cur))
                cur = []
            out += _pack(halves, " ", count, limit)
            continue
        if cur and count(sep.join(cur + [u])) > limit:
            out.append(sep.join(cur))
            cur = []
        cur.append(u)
    if cur:
        out.append(sep.join(cur))
    return out


def _split(text: str, kind: str, count, limit: int) -> list[str]:
    if count(text) <= limit:
        return [text]
    if kind == "code":
        return _pack(text.splitlines(), "\n", count, limit)
    return _pack(SENTENCE.split(text), " ", count, limit)


def chunk_book(book: Book, count=approx_tokens) -> list[Chunk]:
    chunks: list[Chunk] = []
    chapter_no = 0
    for doc in book.docs:
        first_heading = next((b for b in doc.blocks if b.kind == "heading"), None)
        if first_heading is None and not chunks:
            continue
        if first_heading is not None and (
            SKIP_DOCS.match(first_heading.text) or first_heading.text.strip().lower() == book.title.strip().lower()
        ):
            continue
        if first_heading is not None:
            chapter_no += 1
        chapter = first_heading.text if first_heading else (chunks[-1].chapter if chunks else "")
        top = first_heading.level if first_heading else 1
        title_heading = None
        if first_heading is not None and BARE_NUMBER.fullmatch(first_heading.text.strip()):
            title_heading = next((b for b in doc.blocks if b.kind == "heading" and b is not first_heading), None)
            if title_heading is not None:
                chapter = f"{first_heading.text.strip().rstrip('.:')}. {title_heading.text}"
                top = min(top, title_heading.level)
        section = ""
        buf: list[str] = []
        has_code = False
        carried = 0

        def size(parts):
            return count("\n\n".join(parts))

        def flush(carry=False):
            nonlocal buf, has_code, carried
            text = "\n\n".join(buf).strip()
            if text and len(buf) > carried:
                chunks.append(Chunk(len(chunks), chapter_no, chapter, section, "code" if has_code else "text", text))
            tail = []
            if carry and OVERLAP_TOKENS and not has_code and len(buf) > carried:
                for part in reversed(buf[1:]):
                    if size([part] + tail) > OVERLAP_TOKENS:
                        break
                    tail.insert(0, part)
            buf, has_code, carried = tail, False, len(tail)

        for b in doc.blocks:
            if b is first_heading or b is title_heading:
                continue
            if b.kind == "heading":
                if b.level <= top + 1:
                    flush()
                    section = b.text
                else:
                    buf.append(f"### {b.text}")
                continue
            fence = 8 if b.kind == "code" else 0
            for p in _split(b.text, b.kind, count, MAX_TOKENS - fence):
                p = f"```\n{p}\n```" if b.kind == "code" else p
                if buf and size(buf + [p]) > MAX_TOKENS:
                    flush(carry=True)
                buf.append(p)
                has_code = has_code or b.kind == "code"
                if size(buf) >= TARGET_TOKENS and b.kind != "code":
                    flush(carry=True)
        flush()
    for c in chunks:
        if SUSPICIOUS.search(c.text):
            c.flags = "instruction-like-text"
    return chunks


def embed_text(book_title: str, c: Chunk) -> str:
    head = " > ".join(x for x in (book_title, c.chapter, c.section) if x)
    return f"{head[:200]}\n\n{c.text}"

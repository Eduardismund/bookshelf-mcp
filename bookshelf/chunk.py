import re
from dataclasses import dataclass

from .epub import Book

SKIP_DOCS = re.compile(r"^(praise for|dedication$|index$|colophon$|copyright|(brief )?table of contents|contents$|about this e?book)", re.I)

BARE_NUMBER = re.compile(r"(chapter\s+)?\d+[.:]?", re.I)

TARGET_WORDS = 350
MAX_WORDS = 600
MAX_CODE_WORDS = 900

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


def _words(s: str) -> int:
    return len(s.split())


def _split_code(text: str) -> list[str]:
    out, cur = [], []
    for line in text.splitlines():
        cur.append(line)
        if _words("\n".join(cur)) >= MAX_CODE_WORDS:
            out.append("\n".join(cur))
            cur = []
    if cur:
        out.append("\n".join(cur))
    return out


def chunk_book(book: Book) -> list[Chunk]:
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

        def flush():
            nonlocal buf, has_code
            text = "\n\n".join(buf).strip()
            if text:
                chunks.append(Chunk(len(chunks), chapter_no, chapter, section, "code" if has_code else "text", text))
            buf, has_code = [], False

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
            pieces = _split_code(b.text) if b.kind == "code" else [b.text]
            for p in pieces:
                p = f"```\n{p}\n```" if b.kind == "code" else p
                if buf and _words("\n".join(buf)) + _words(p) > MAX_WORDS:
                    flush()
                buf.append(p)
                has_code = has_code or b.kind == "code"
                if _words("\n".join(buf)) >= TARGET_WORDS and b.kind != "code":
                    flush()
        flush()
    for c in chunks:
        if SUSPICIOUS.search(c.text):
            c.flags = "instruction-like-text"
    return chunks


def embed_text(book_title: str, c: Chunk) -> str:
    head = " > ".join(x for x in (book_title, c.chapter, c.section) if x)
    return f"{head}\n\n{c.text}"

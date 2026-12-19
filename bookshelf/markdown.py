import re
from pathlib import Path

from lxml import html

from .epub import MAX_MEMBER_BYTES, Block, Book, Document, UnsafeEpub, _inline_text, _parser_html, clean_text, clean_title

HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE = re.compile(r"^\s*(```|~~~)")
FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
COMMENT = re.compile(r"<!--.*?-->", re.S)
HAS_HTML = re.compile(r"</?[a-zA-Z][^>]*>")
CODE_SPAN = re.compile(r"(`+)(.+?)\1", re.S)
SUFFIXES = {".md", ".markdown"}


def _frontmatter(text: str) -> tuple[dict, str]:
    m = FRONTMATTER.match(text)
    if not m:
        return {}, text
    meta = {}
    for line in m.group(1).splitlines():
        k, sep, v = line.partition(":")
        if sep:
            meta[k.strip().lower()] = v.strip().strip("\"'")
    return meta, text[m.end():]


def _sanitize(para: str, warnings: list[str]) -> str:
    spans: list[str] = []

    def keep(m):
        spans.append(m.group(0))
        return f"\ue000{len(spans) - 1}\ue001"

    masked = CODE_SPAN.sub(keep, para)
    if not HAS_HTML.search(masked):
        return para
    frag = html.fragment_fromstring(masked, create_parent="div", parser=_parser_html())
    if "inline HTML sanitized" not in warnings:
        warnings.append("inline HTML sanitized")
    return re.sub(r"\ue000(\d+)\ue001", lambda m: spans[int(m.group(1))], _inline_text(frag))


def parse_blocks(text: str, warnings: list[str]) -> list[Block]:
    text, n = COMMENT.subn("", text)
    if n:
        warnings.append(f"{n} HTML comments dropped")
    text, hidden = clean_text(text)
    if hidden:
        warnings.append(f"{hidden} invisible/bidi control characters stripped")
    blocks: list[Block] = []
    para: list[str] = []
    code: list[str] | None = None

    def flush():
        if para:
            t = re.sub(r"\s+", " ", _sanitize("\n".join(para), warnings)).strip()
            if t:
                blocks.append(Block("text", t))
            para.clear()

    for line in text.splitlines():
        if code is not None:
            if FENCE.match(line):
                blocks.append(Block("code", "\n".join(code)))
                code = None
            else:
                code.append(line)
            continue
        if FENCE.match(line):
            flush()
            code = []
        elif m := HEADING.match(line):
            flush()
            blocks.append(Block("heading", m.group(2), len(m.group(1))))
        elif not line.strip():
            flush()
        elif re.match(r"^\s*([-*+]|\d+[.)])\s+", line) and para:
            flush()
            para.append(line)
        else:
            para.append(line)
    flush()
    if code:
        blocks.append(Block("code", "\n".join(code)))
    return blocks


def read_markdown(path: Path) -> Book:
    if path.stat().st_size > MAX_MEMBER_BYTES:
        raise UnsafeEpub("file too large")
    raw = path.read_bytes().decode("utf-8")
    meta, body = _frontmatter(raw)
    warnings: list[str] = []
    blocks = parse_blocks(body, warnings)
    headings = [b for b in blocks if b.kind == "heading"]
    h1 = [b for b in headings if b.level == 1]
    title = meta.get("title") or (h1[0].text if h1 else path.stem.replace("-", " ").replace("_", " "))
    if len(h1) == 1 and headings[0] is h1[0]:
        blocks.remove(h1[0])
        for b in blocks:
            if b.kind == "heading":
                b.level -= 1
    chapter_level = min((b.level for b in blocks if b.kind == "heading"), default=1)
    docs: list[Document] = []
    cur: list[Block] = []
    for b in blocks:
        if b.kind == "heading" and b.level == chapter_level and cur:
            docs.append(Document(path.name, cur))
            cur = []
        cur.append(b)
    if cur:
        docs.append(Document(path.name, cur))
    if docs and docs[0].blocks[0].kind != "heading":
        docs[0].blocks.insert(0, Block("heading", "Introduction", chapter_level))
    return Book(title=clean_title(clean_text(title)[0]), author=meta.get("author", ""), docs=docs, warnings=warnings)

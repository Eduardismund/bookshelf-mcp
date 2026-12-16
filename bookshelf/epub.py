import posixpath
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree, html

MAX_MEMBERS = 5000
MAX_MEMBER_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 400 * 1024 * 1024
MAX_RATIO = 200

NS = {
    "c": "urn:oasis:names:tc:opendocument:xmlns:container",
    "opf": "http://www.idpf.org/2007/opf",
    "dc": "http://purl.org/dc/elements/1.1/",
}

DROP_TAGS = {"script", "style", "head", "noscript", "iframe", "object", "embed", "svg", "math", "img", "audio", "video"}
HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 4, "h6": 4}
BLOCKS = {"p", "li", "blockquote", "dt", "dd", "figcaption", "caption", "td", "th", "aside"}
HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d])|opacity\s*:\s*0(?![.\d])", re.I)
INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿\U000e0000-\U000e007f]")


FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}
FONT_EXT = (".otf", ".ttf", ".woff", ".woff2")


class UnsafeEpub(Exception):
    pass


class DrmProtected(UnsafeEpub):
    pass


@dataclass
class Block:
    kind: str
    text: str
    level: int = 0


@dataclass
class Document:
    href: str
    blocks: list[Block]


@dataclass
class Book:
    title: str
    author: str
    docs: list[Document]
    warnings: list[str] = field(default_factory=list)


def _parser_xml():
    return etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False, recover=True)


def _parser_html():
    return html.HTMLParser(no_network=True, remove_comments=True, remove_pis=True)


class SafeZip:
    def __init__(self, path: Path):
        self.zf = zipfile.ZipFile(path)
        infos = self.zf.infolist()
        if len(infos) > MAX_MEMBERS:
            raise UnsafeEpub(f"too many members: {len(infos)}")
        total = 0
        for i in infos:
            if i.filename.startswith("/") or ".." in i.filename.split("/"):
                raise UnsafeEpub(f"path traversal in member name: {i.filename!r}")
            if i.file_size > MAX_MEMBER_BYTES:
                raise UnsafeEpub(f"member too large: {i.filename}")
            if i.compress_size and i.file_size / i.compress_size > MAX_RATIO:
                raise UnsafeEpub(f"suspicious compression ratio: {i.filename}")
            total += i.file_size
        if total > MAX_TOTAL_BYTES:
            raise UnsafeEpub("uncompressed size too large")
        self.names = {i.filename for i in infos}

    def read(self, name: str) -> bytes:
        if name not in self.names:
            raise KeyError(name)
        with self.zf.open(name) as f:
            data = f.read(MAX_MEMBER_BYTES + 1)
        if len(data) > MAX_MEMBER_BYTES:
            raise UnsafeEpub(f"member larger than declared: {name}")
        return data


def clean_text(s: str) -> tuple[str, int]:
    s = unicodedata.normalize("NFKC", s)
    s, n = INVISIBLE.subn("", s)
    return s, n


def clean_title(t: str) -> str:
    return re.sub(r"\s*\(for [^)]*\)\s*$", "", t).strip()


def _is_hidden(el) -> bool:
    if el.get("hidden") is not None or el.get("aria-hidden") == "true":
        return True
    style = el.get("style")
    return bool(style and HIDDEN_STYLE.search(style))


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1].lower()


def _inline_text(el) -> str:
    parts = []

    def walk(e):
        tag = _local(e.tag)
        if tag in DROP_TAGS or _is_hidden(e):
            if e.tail:
                parts.append(e.tail)
            return
        if tag == "br":
            parts.append("\n")
        if e.text:
            parts.append(e.text)
        for c in e:
            walk(c)
        if e.tail and e is not el:
            parts.append(e.tail)

    walk(el)
    return "".join(parts)


def extract_blocks(root, warnings: list[str]) -> list[Block]:
    blocks: list[Block] = []
    hidden_chars = 0

    def emit(kind, text, level=0):
        nonlocal hidden_chars
        text, n = clean_text(text)
        hidden_chars += n
        text = text if kind == "code" else re.sub(r"\s+", " ", text).strip()
        text = text.strip("\n") if kind == "code" else text
        if text.strip():
            blocks.append(Block(kind, text, level))

    hidden_text = []

    def walk(el):
        tag = _local(el.tag)
        if tag in DROP_TAGS:
            return
        if _is_hidden(el):
            t = re.sub(r"\s+", " ", "".join(el.itertext())).strip()
            if t:
                hidden_text.append(t[:120])
            return
        if tag in HEADINGS:
            emit("heading", _inline_text(el), HEADINGS[tag])
            return
        if tag == "pre":
            emit("code", "".join(el.itertext()))
            return
        if tag in BLOCKS and not any(_local(c.tag) in BLOCKS | {"pre", "ul", "ol", "table"} | set(HEADINGS) for c in el.iterdescendants()):
            emit("text", _inline_text(el))
            return
        if el.text and el.text.strip() and tag not in {"html", "body", "ul", "ol", "table", "tr", "tbody", "thead"}:
            emit("text", el.text)
        for c in el:
            walk(c)
            if c.tail and c.tail.strip():
                emit("text", c.tail)

    body = next((e for e in root.iter() if _local(e.tag) == "body"), root)
    walk(body)
    if hidden_text:
        warnings.append(f"hidden text dropped: {hidden_text[:3]}")
    if hidden_chars:
        warnings.append(f"{hidden_chars} invisible/bidi control characters stripped")
    return blocks


def _parse_doc(data: bytes):
    try:
        root = etree.fromstring(data, _parser_xml())
        if root is not None:
            return root
    except etree.XMLSyntaxError:
        pass
    return html.fromstring(data, parser=_parser_html())


def check_drm(z: SafeZip):
    if "META-INF/rights.xml" in z.names:
        raise DrmProtected("Adobe DRM (rights.xml present)")
    if "META-INF/encryption.xml" not in z.names:
        return
    enc = etree.fromstring(z.read("META-INF/encryption.xml"), _parser_xml())
    for data in enc.iter("{*}EncryptedData"):
        method = data.find("{*}EncryptionMethod")
        ref = data.find(".//{*}CipherReference")
        algo = method.get("Algorithm", "") if method is not None else ""
        uri = ref.get("URI", "") if ref is not None else ""
        if algo in FONT_OBFUSCATION or uri.lower().endswith(FONT_EXT):
            continue
        raise DrmProtected(f"encrypted content ({uri or 'unknown'}); use a DRM-free copy")


def read_epub(path: Path) -> Book:
    z = SafeZip(path)
    check_drm(z)
    container = etree.fromstring(z.read("META-INF/container.xml"), _parser_xml())
    opf_path = container.find(".//c:rootfile", NS).get("full-path")
    opf = etree.fromstring(z.read(opf_path), _parser_xml())
    base = posixpath.dirname(opf_path)

    def meta(tag):
        el = opf.find(f".//dc:{tag}", NS)
        return clean_text(el.text.strip())[0] if el is not None and el.text else ""

    manifest = {
        i.get("id"): (i.get("href"), i.get("media-type", ""))
        for i in opf.iterfind(".//opf:manifest/opf:item", NS)
    }
    warnings: list[str] = []
    docs = []
    for ref in opf.iterfind(".//opf:spine/opf:itemref", NS):
        href, mtype = manifest.get(ref.get("idref"), (None, ""))
        if not href or "html" not in mtype:
            continue
        name = posixpath.normpath(posixpath.join(base, href.split("#")[0]))
        try:
            data = z.read(name)
        except KeyError:
            warnings.append(f"missing spine item {name}")
            continue
        blocks = extract_blocks(_parse_doc(data), warnings)
        if blocks:
            docs.append(Document(name, blocks))
    title = clean_title(meta("title") or path.stem)
    return Book(title=title, author=meta("creator"), docs=docs, warnings=warnings)

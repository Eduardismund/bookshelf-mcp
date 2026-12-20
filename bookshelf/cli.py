import argparse
import json
from pathlib import Path

from .ingest import ingest, reindex
from .render import passages
from .store import Store


def main():
    p = argparse.ArgumentParser(prog="bookshelf")
    sub = p.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("ingest", help="index epubs (default: everything in the inbox)")
    i.add_argument("paths", nargs="*", type=Path)
    rx = sub.add_parser("reindex", help="rechunk and re-embed books from their library files")
    rx.add_argument("books", nargs="*")
    ls = sub.add_parser("list")
    ls.add_argument("-t", "--tag", action="append")
    for name in ("tag", "untag"):
        t = sub.add_parser(name)
        t.add_argument("book")
        t.add_argument("tags", nargs="+")
    c = sub.add_parser("chapters")
    c.add_argument("book")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("-b", "--book", action="append")
    s.add_argument("-t", "--tag", action="append")
    s.add_argument("-k", type=int, default=5)
    s.add_argument("-m", "--mode", choices=["hybrid", "keyword", "vector"], default="hybrid")
    f = sub.add_parser("flagged")
    f.add_argument("book")
    r = sub.add_parser("remove")
    r.add_argument("book")
    a = p.parse_args()

    if a.cmd == "ingest":
        ingest(a.paths or None)
        return
    if a.cmd == "reindex":
        reindex(a.books or None)
        return
    store = Store()
    if a.cmd == "list":
        for b in store.books(a.tag):
            warn = f"  [{len(json.loads(b['warnings'] or '[]'))} warnings]" if b["warnings"] not in (None, "[]") else ""
            print(f"{b['slug']:50} {b['chapters']:>3} ch {b['chunks']:>5} chunks  {b['flagged'] or 0:>3} flagged  {b['tags'] or '-':28} {b['author']}{warn}")
    elif a.cmd in ("tag", "untag"):
        ok = store.tag(a.book, add=a.tags) if a.cmd == "tag" else store.tag(a.book, remove=a.tags)
        print("ok" if ok else "no such book")
    elif a.cmd == "chapters":
        for r in store.chapters(a.book):
            print(f"{r['chapter_no']:>3}. {r['chapter']}  ({r['chunks']} chunks)")
    elif a.cmd == "search":
        print(passages(store.search(a.query, a.book, a.k, a.mode, tags=a.tag)))
    elif a.cmd == "flagged":
        rows = store.db.execute(
            "SELECT c.id FROM chunks c JOIN books b ON b.id = c.book_id WHERE b.slug = ? AND c.flags != ''", (a.book,)
        ).fetchall()
        print(passages([store.get(r["id"]) for r in rows]))
    elif a.cmd == "remove":
        print("removed" if store.remove_book(a.book) else "no such book")


if __name__ == "__main__":
    main()

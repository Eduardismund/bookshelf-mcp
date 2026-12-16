import json
import sys
from pathlib import Path

from bookshelf.store import Store

K = 5


def relevant(hit, case) -> bool:
    accept = case.get("accept") or [[case["book"], case["chapter"]]]
    return any(hit.book == book and chapter.lower() in hit.chapter.lower() for book, chapter in accept)


def main(path: Path = Path(__file__).with_name("questions.jsonl")):
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    store = Store()
    print(f"{len(cases)} questions, k={K}\n")
    print(f"{'mode':8} {'recall@1':>9} {'recall@5':>9} {'MRR':>6}")
    misses = {}
    for mode in ("keyword", "vector", "hybrid"):
        r1 = r5 = mrr = 0.0
        for c in cases:
            hits = store.search(c["q"], k=K, mode=mode)
            rank = next((i + 1 for i, h in enumerate(hits) if relevant(h, c)), None)
            if rank:
                r5 += 1
                r1 += rank == 1
                mrr += 1 / rank
            else:
                misses.setdefault(mode, []).append(c["q"])
        n = len(cases)
        print(f"{mode:8} {r1 / n:9.2f} {r5 / n:9.2f} {mrr / n:6.2f}")
    for q in misses.get("hybrid", []):
        print(f"\nhybrid miss: {q}")


if __name__ == "__main__":
    main(*(Path(a) for a in sys.argv[1:]))

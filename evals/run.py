import argparse
import json
from pathlib import Path

import numpy as np

from bookshelf.store import Store

K = 5
QUESTIONS = Path(__file__).with_name("questions.jsonl")


def load(path: Path = QUESTIONS, split: str = "all") -> list[dict]:
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [c for c in cases if split == "all" or c.get("split") == split]


def relevant(hit, case) -> bool:
    accept = case.get("accept") or [[case["book"], case["chapter"]]]
    return any(hit.book == book and chapter.lower() in hit.chapter.lower() for book, chapter in accept)


def first_relevant(store: Store, case: dict, **search) -> int | None:
    hits = store.search(case["q"], k=K, **search)
    return next((i + 1 for i, h in enumerate(hits) if relevant(h, case)), None)


def score(ranks: list[int | None]) -> dict:
    n = len(ranks) or 1
    return {
        "hit@1": sum(r == 1 for r in ranks) / n,
        "hit@5": sum(r is not None for r in ranks) / n,
        "mrr": sum(1 / r for r in ranks if r) / n,
    }


def evaluate(store: Store, cases: list[dict], **search) -> tuple[dict, list[dict]]:
    ranks = ranks_for(store, cases, **search)
    return score(ranks), [c for c, r in zip(cases, ranks) if r is None]


def ranks_for(store: Store, cases: list[dict], **search) -> list[int | None]:
    return [first_relevant(store, c, **search) for c in cases]


def per_question(ranks: list[int | None], metric: str) -> np.ndarray:
    if metric == "hit@1":
        return np.array([r == 1 for r in ranks], float)
    if metric == "hit@5":
        return np.array([r is not None for r in ranks], float)
    return np.array([1 / r if r else 0.0 for r in ranks], float)


def paired_bootstrap(base: list[int | None], other: list[int | None], metric: str = "mrr", n: int = 10_000, seed: int = 0):
    diff = per_question(other, metric) - per_question(base, metric)
    idx = np.random.default_rng(seed).integers(0, len(diff), (n, len(diff)))
    means = diff[idx].mean(axis=1)
    return float(diff.mean()), float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))


def verdict(lo: float, hi: float) -> str:
    return "better" if lo > 0 else "worse" if hi < 0 else "tie"


def main():
    p = argparse.ArgumentParser(description="retrieval evals: hit rate@1/@5 and MRR at chapter level")
    p.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    p.add_argument("--questions", type=Path, default=QUESTIONS)
    a = p.parse_args()
    cases = load(a.questions, a.split)
    store = Store()
    print(f"{len(cases)} questions ({a.split}), k={K}\n")
    print(f"{'mode':8} {'style':9} {'hit@1':>6} {'hit@5':>6} {'MRR':>6}")
    misses = []
    for mode in ("keyword", "vector", "hybrid"):
        for style in ("all", "textbook", "problem"):
            subset = [c for c in cases if style == "all" or c.get("style") == style]
            if not subset:
                continue
            s, missed = evaluate(store, subset, mode=mode)
            print(f"{mode:8} {style:9} {s['hit@1']:6.2f} {s['hit@5']:6.2f} {s['mrr']:6.2f}")
            if mode == "hybrid" and style == "all":
                misses = missed
        print()
    for c in misses:
        print(f"hybrid miss: {c['q']}")


if __name__ == "__main__":
    main()

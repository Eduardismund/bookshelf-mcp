import argparse
import time

from bookshelf.store import Store

from .run import load, paired_bootstrap, ranks_for, score, verdict

WEIGHTS = [(1.0, 1.0), (0.7, 1.0), (0.5, 1.0), (0.3, 1.0), (1.0, 0.7), (1.0, 0.5)]
RERANKERS = ["Xenova/ms-marco-MiniLM-L-6-v2", "Xenova/ms-marco-MiniLM-L-12-v2", "jinaai/jina-reranker-v1-tiny-en"]


BASE = {}


def row(name: str, store: Store, cases: list[dict], **search):
    t = time.time()
    ranks = ranks_for(store, cases, **search)
    ms = (time.time() - t) / len(cases) * 1000
    s = score(ranks)
    ci = ""
    if "ranks" in BASE:
        d, lo, hi = paired_bootstrap(BASE["ranks"], ranks)
        ci = f"  {d:+.2f} [{lo:+.2f}, {hi:+.2f}] {verdict(lo, hi)}"
    else:
        BASE["ranks"] = ranks
    print(f"{name:52} {s['hit@1']:6.2f} {s['hit@5']:6.2f} {s['mrr']:6.2f} {ms:7.0f}ms{ci}")


def main():
    p = argparse.ArgumentParser(description="compare fusion weights and rerankers; tune on dev, confirm once on test")
    p.add_argument("--split", choices=["dev", "test"], default="dev")
    p.add_argument("--rerank", action="store_true", help="also try the rerankers on the best weights")
    p.add_argument("--weights", type=float, nargs=2, help="only evaluate these keyword/vector weights")
    a = p.parse_args()
    cases = load(split=a.split)
    store = Store()
    print(f"{len(cases)} questions ({a.split})\n")
    print(f"{'config':52} {'hit@1':>6} {'hit@5':>6} {'MRR':>6} {'per q':>9}")
    row("keyword only", store, cases, mode="keyword", rerank="")
    row("vector only", store, cases, mode="vector", rerank="")
    grid = [tuple(a.weights)] if a.weights else WEIGHTS
    for w in grid:
        row(f"hybrid kw={w[0]} vec={w[1]}", store, cases, weights=w, rerank="")
    if not a.weights:
        row("hybrid kw=1.0 vec=1.0, stopwords kept", store, cases, weights=(1.0, 1.0), rerank="", stopwords=False)
    if a.rerank:
        for name in RERANKERS:
            for w in grid[:1] if a.weights else [(1.0, 1.0)]:
                row(f"hybrid kw={w[0]} vec={w[1]} + {name.split('/')[-1]}", store, cases, weights=w, rerank=name)


if __name__ == "__main__":
    main()

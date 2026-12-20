import argparse
import json
from pathlib import Path

from bookshelf.store import Store

from .run import K, load, paired_bootstrap, relevant, score, verdict

REWRITES = Path(__file__).with_name("rewrites.jsonl")


def search_args(case: dict, r: dict, variant: str) -> dict:
    q = case["q"]
    return {
        "raw": {"query": q},
        "rewrite": {"query": r["rewrite"]},
        "raw+rewrite": {"query": [q, r["rewrite"]]},
        "hyde": {"query": q, "hyde": r["hyde"]},
        "variants": {"query": [q, *r["variants"]]},
        "all": {"query": [q, r["rewrite"], *r["variants"]], "hyde": r["hyde"]},
    }[variant]


def main():
    p = argparse.ArgumentParser(description="retrieval with LLM-written query rewrites, HyDE passages and variants")
    p.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    p.add_argument("--rewrites", type=Path, default=REWRITES)
    p.add_argument("--modes", nargs="+", default=["keyword", "vector", "hybrid"])
    a = p.parse_args()
    rewrites = {r["q"]: r for r in map(json.loads, a.rewrites.read_text().splitlines())}
    cases = load(split=a.split)
    missing = [c["q"] for c in cases if c["q"] not in rewrites]
    if missing:
        raise SystemExit(f"no rewrite for: {missing}")
    store = Store()
    print(f"{len(cases)} questions ({a.split}), k={K}\n")
    print(f"{'mode':8} {'queries':12} {'style':9} {'hit@1':>6} {'hit@5':>6} {'MRR':>6}   MRR vs raw, 95% CI")
    for mode in a.modes:
        base = None
        for variant in ("raw", "rewrite", "raw+rewrite", "hyde", "variants", "all"):
            ranks = {}
            for c in cases:
                hits = store.search(k=K, mode=mode, **search_args(c, rewrites[c["q"]], variant))
                ranks[c["q"]] = next((i + 1 for i, h in enumerate(hits) if relevant(h, c)), None)
            ordered = [ranks[c["q"]] for c in cases]
            base = base or ordered
            for style in ("all", "textbook", "problem"):
                sub = [ranks[c["q"]] for c in cases if style == "all" or c.get("style") == style]
                s = score(sub)
                ci = ""
                if style == "all" and variant != "raw":
                    d, lo, hi = paired_bootstrap(base, ordered)
                    ci = f"   {d:+.2f} [{lo:+.2f}, {hi:+.2f}] {verdict(lo, hi)}"
                print(f"{mode:8} {variant:12} {style:9} {s['hit@1']:6.2f} {s['hit@5']:6.2f} {s['mrr']:6.2f}{ci}")
        print()


if __name__ == "__main__":
    main()

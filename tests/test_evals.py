from evals.run import paired_bootstrap, score, verdict


def test_identical_runs_are_a_tie():
    ranks = [1, 2, None, 1, 3] * 6
    d, lo, hi = paired_bootstrap(ranks, ranks)
    assert d == lo == hi == 0 and verdict(lo, hi) == "tie"


def test_consistent_improvement_is_detected():
    base = [3, None, 2, 4, None] * 8
    better = [1] * 40
    d, lo, hi = paired_bootstrap(base, better)
    assert d > 0 and lo > 0 and verdict(lo, hi) == "better"


def test_one_question_difference_is_not_significant():
    base = [1] * 30
    other = [None] + [1] * 29
    assert verdict(*paired_bootstrap(base, other)[1:]) == "tie"


def test_score_metrics():
    s = score([1, 2, None, 4])
    assert s == {"hit@1": 0.25, "hit@5": 0.75, "mrr": (1 + 0.5 + 0.25) / 4}

from __future__ import annotations

import math

from app.ops.eval_rag import compute_metrics


def test_compute_metrics_rank1() -> None:
    m = compute_metrics(["g"], ["g"])
    assert m["hit@1"] == 1.0
    assert m["hit@3"] == 1.0
    assert m["hit@5"] == 1.0
    assert m["mrr@5"] == 1.0
    assert m["ndcg@5"] == 1.0


def test_compute_metrics_rank2() -> None:
    m = compute_metrics(["a", "g", "b"], ["g"])
    assert m["hit@1"] == 0.0
    assert m["hit@3"] == 1.0
    assert abs(m["mrr@5"] - 0.5) < 1e-9
    assert abs(m["ndcg@5"] - 1.0 / math.log2(3)) < 1e-9


def test_compute_metrics_miss() -> None:
    m = compute_metrics(["x", "y"], ["g"])
    assert m["hit@1"] == 0.0
    assert m["hit@3"] == 0.0
    assert m["hit@5"] == 0.0
    assert m["mrr@5"] == 0.0
    assert m["ndcg@5"] == 0.0

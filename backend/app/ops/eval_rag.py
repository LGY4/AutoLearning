"""RAG retrieval evaluation — reproducible IR metrics (Hit@K, MRR@K, nDCG@K).

A lightweight, dependency-free counterpart of RAGAS-style evaluation that runs
against this project's own hybrid retriever (Chroma vector + BM25 + reranker).

Run from the backend directory:
    HF_HUB_OFFLINE=1 python -m app.ops.eval_rag
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Dict, List

EVAL_SET: List[Dict] = [
    {"query": "快速排序的原理和分区过程", "gold": ["ds_sort_002"]},
    {"query": "归并排序求逆序对", "gold": ["ds_sort_003"]},
    {"query": "栈如何实现括号匹配", "gold": ["ds_stack_004"]},
    {"query": "循环队列的实现", "gold": ["ds_queue_002"]},
    {"query": "二叉树有哪些遍历方式", "gold": ["ds_tree_001"]},
    {"query": "Dijkstra 最短路径算法", "gold": ["ds_graph_003"]},
    {"query": "拓扑排序", "gold": ["ds_graph_005"]},
    {"query": "数据库事务的 ACID 特性", "gold": ["db_transaction_001"]},
    {"query": "数据库索引原理", "gold": ["db_index_001"]},
    {"query": "TCP/IP 协议", "gold": ["net_tcp_001"]},
    {"query": "HTTP 协议基础", "gold": ["net_http_001"]},
    {"query": "进程和线程的区别", "gold": ["os_process_001"]},
    {"query": "虚拟内存与页面置换", "gold": ["os_memory_002"]},
    {"query": "并发与死锁", "gold": ["os_concurrent_001"]},
    {"query": "React 核心概念", "gold": ["fe_react_001"]},
    {"query": "Docker 容器化", "gold": ["se_docker_001"]},
    {"query": "Redis 基础", "gold": ["db_redis_001"]},
    {"query": "大语言模型 LLM 技术", "gold": ["ml_llm_001"]},
    # harder paraphrased queries (less lexical overlap with titles)
    {"query": "怎么把数组按基准分成左右两部分", "gold": ["ds_sort_002"]},
    {"query": "为什么数据库索引用B+树而不是二叉树", "gold": ["db_index_001"]},
    {"query": "多个线程争抢同一资源导致互相等待", "gold": ["os_concurrent_001"]},
    {"query": "如何判断链表是否有环", "gold": ["ds_linkedlist_002"]},
    {"query": "如何避免频繁建立数据库连接的开销", "gold": ["db_sql_002"]},
    {"query": "服务网关如何防止被大量请求打垮", "gold": ["sd_rate_001"]},
    {"query": "什么是脏读、幻读和不可重复读", "gold": ["db_transaction_001"]},
]


def compute_metrics(ranked: List[str], gold: List[str], ks=(1, 3, 5)) -> Dict[str, float]:
    gold_set = set(gold)
    metrics: Dict[str, float] = {}
    for k in ks:
        topk = ranked[:k]
        metrics[f"hit@{k}"] = 1.0 if any(cid in gold_set for cid in topk) else 0.0

    mrr = 0.0
    for i, cid in enumerate(ranked[:5], start=1):
        if cid in gold_set:
            mrr = 1.0 / i
            break
    metrics["mrr@5"] = mrr

    dcg = 0.0
    for i, cid in enumerate(ranked[:5], start=1):
        if cid in gold_set:
            dcg += 1.0 / math.log2(i + 1)
    idcg = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(gold_set), 5) + 1))
    metrics["ndcg@5"] = dcg / idcg if idcg > 0 else 0.0

    # Recall@5 / Precision@5 / MAP@5
    top5 = ranked[:5]
    hits = [1 if cid in gold_set else 0 for cid in top5]
    hit_count = sum(hits)
    metrics["recall@5"] = hit_count / len(gold_set) if gold_set else 0.0
    metrics["precision@5"] = hit_count / 5.0
    ap = 0.0
    running = 0
    for i, is_hit in enumerate(hits, start=1):
        if is_hit:
            running += 1
            ap += running / i
    metrics["map@5"] = ap / min(len(gold_set), 5) if gold_set else 0.0
    return metrics


def evaluate() -> Dict:
    from app.services import rag_service

    keys = ["hit@1", "hit@3", "hit@5", "mrr@5", "ndcg@5", "recall@5", "precision@5", "map@5"]
    totals = {k: 0.0 for k in keys}
    details = []
    n = len(EVAL_SET)
    for item in EVAL_SET:
        results = rag_service.search_knowledge(item["query"], None, 5)
        ranked = [str(r.get("chunk_id", "")) for r in results]
        m = compute_metrics(ranked, item["gold"])
        for k in keys:
            totals[k] += m[k]
        gold_set = set(item["gold"])
        rank = next((i + 1 for i, cid in enumerate(ranked) if cid in gold_set), None)
        status = "HIT " if rank else "MISS"
        print(f"{status} rank={rank} q={item['query']} gold={item['gold']} top1={ranked[0] if ranked else None}")
        details.append({"query": item["query"], "gold": item["gold"], "rank": rank, "top1": ranked[0] if ranked else None, **m})

    aggregate = {k: round(v / n, 3) for k, v in totals.items()}
    print(f"\n=== Aggregate (n={n}) ===")
    print(json.dumps(aggregate, ensure_ascii=False, indent=2))
    return {"aggregate": aggregate, "details": details}


def _compare(baseline: Dict, candidate: Dict) -> None:
    base = baseline.get("aggregate", {})
    cand = candidate.get("aggregate", {})
    print("\n=== Baseline vs Candidate ===")
    for key in sorted(set(base) | set(cand)):
        b = base.get(key)
        c = cand.get(key)
        delta = f"({c - b:+.3f})" if isinstance(b, (int, float)) and isinstance(c, (int, float)) else ""
        print(f"  {key}: {b} -> {c} {delta}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Evaluate RAG retrieval quality.")
    parser.add_argument("--save", default="", help="Save candidate report JSON to this path.")
    parser.add_argument("--baseline", default="", help="Baseline report JSON to compare against.")
    args = parser.parse_args()

    report = evaluate()
    if args.save:
        Path(args.save).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Saved report to {args.save}")
    if args.baseline:
        try:
            baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
            _compare(baseline, report)
        except Exception as exc:
            print(f"Failed to load baseline: {exc}")

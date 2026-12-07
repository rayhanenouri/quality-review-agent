"""Page-level retrieval evaluation on the 40 in-scope questions of aviation-rag.

A question is a hit when a chunk from the expected file and page is in the top 5.
Writes results/retrieval.json.
"""

import json
import time
from pathlib import Path
from statistics import median

from src.qra.retrieval import TOP_K, Retriever

ROOT = Path(__file__).resolve().parent


def rank_of_expected(nodes, expected_file, expected_page):
    for rank, n in enumerate(nodes[:TOP_K], 1):
        meta = n.node.metadata
        if meta["source_file"] == expected_file and meta["page"] == expected_page:
            return rank
    return None


def main():
    questions = [
        q for q in json.loads((ROOT / "data/eval_dataset.json").read_text()) if q["in_scope"]
    ]
    retriever = Retriever()
    setups = {
        "dense": retriever.dense,
        "hybrid": retriever.hybrid,
        "hybrid + rerank": retriever.hybrid_rerank,
    }
    results = {}
    for name, retrieve in setups.items():
        retrieve(questions[0]["question"])  # warm-up, model loading is not latency
        ranks, latencies = [], []
        for q in questions:
            start = time.perf_counter()
            nodes = retrieve(q["question"])
            latencies.append((time.perf_counter() - start) * 1000)
            ranks.append(rank_of_expected(nodes, q["expected_file"], q["expected_page"]))
        hits = sum(r is not None for r in ranks)
        results[name] = {
            "hit@5": round(hits / len(questions), 3),
            "hit@5_count": f"{hits}/{len(questions)}",
            "mrr": round(sum(1 / r for r in ranks if r) / len(questions), 3),
            "median_ms": round(median(latencies), 1),
        }
        print(
            f"{name:<16} Hit@5 {hits}/{len(questions)}  MRR {results[name]['mrr']:.2f}  "
            f"{results[name]['median_ms']:.0f} ms"
        )

    out = ROOT / "results" / "retrieval.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()

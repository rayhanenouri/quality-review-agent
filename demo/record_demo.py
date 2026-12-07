"""Record real runs from a running API into demo/demo-data.json for the GitHub Pages demo.

The Pages site serves the same frontend in demo mode: it shows these recorded runs and
replays them for the example questions, without calling any model.

Usage: python demo/record_demo.py [--api http://localhost:8010] [--skip RUN_ID ...]
"""

import argparse
import json
from pathlib import Path

import httpx

OUT = Path(__file__).resolve().parent / "demo-data.json"
KEEP = (
    "run_id",
    "created_at",
    "question",
    "status",
    "top_score",
    "retrieval_ms",
    "llm_ms",
    "draft",
    "flags",
    "passages",
    "final_answer",
    "comment",
    "reviewed_at",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", default="http://localhost:8010")
    parser.add_argument("--skip", nargs="*", default=[], help="run ids to leave out (quick tests)")
    args = parser.parse_args()
    api = args.api

    runs = [
        {k: r.get(k) for k in KEEP}
        for r in httpx.get(f"{api}/reviews", params={"status": "all"}).json()
        if r["run_id"] not in args.skip
    ]
    if not runs:
        raise SystemExit("no runs recorded yet")

    # replays: the newest run of each question, as it was before review
    replays = {}
    for run in sorted(runs, key=lambda r: r["created_at"]):
        replay = dict(run)
        if replay["status"] != "refused":
            replay.update(
                status="pending_review", final_answer=None, comment=None, reviewed_at=None
            )
        replays[run["question"].lower()] = replay

    OUT.write_text(
        json.dumps({"runs": runs, "replays": list(replays.values())}, indent=1, ensure_ascii=False)
        + "\n"
    )
    print(f"{len(runs)} runs, {len(replays)} replayable questions -> {OUT}")


if __name__ == "__main__":
    main()

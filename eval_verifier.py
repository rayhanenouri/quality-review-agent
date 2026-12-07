"""How well does the verifier catch a wrong fact, and how often does it cry wolf?

1. For each in-scope question, retrieve passages and let the analyst write a draft.
2. Change one source-supported fact in the draft (AD number, date or number).
3. Run the verifier on the original and on the changed draft.

Detection rate = changed drafts flagged. False alarm rate = original drafts flagged.
The rule check looks for exactly this kind of error, so its detection rate is high
by design; the LLM claim check and the false alarm rates are the informative numbers.

LLM outputs are cached in results/verifier_cache.jsonl, so a rerun after a quota
error continues where it stopped. Writes results/verifier.json.
"""

import json
from pathlib import Path

from dotenv import load_dotenv
from langchain_groq import ChatGroq

from src.qra.agents import (
    ANALYST_MODEL,
    ANALYST_PROMPT,
    REFUSAL_THRESHOLD,
    VERIFIER_MODEL,
    format_passages,
    llm_claim_flags,
    rule_flags,
)
from src.qra.perturb import normalize, perturb_answer
from src.qra.retrieval import Retriever

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "results" / "verifier_cache.jsonl"
load_dotenv(ROOT / ".env")


def load_cache():
    if not CACHE.exists():
        return {}
    return {r["key"]: r["value"] for r in map(json.loads, CACHE.read_text().splitlines())}


def cached(cache, key, compute):
    if key not in cache:
        cache[key] = compute()
        with open(CACHE, "a") as f:
            f.write(json.dumps({"key": key, "value": cache[key]}, ensure_ascii=False) + "\n")
    return cache[key]


def rate(part, whole):
    return {"rate": round(part / whole, 3) if whole else None, "count": f"{part}/{whole}"}


def main():
    CACHE.parent.mkdir(exist_ok=True)
    cache = load_cache()
    analyst = ChatGroq(model=ANALYST_MODEL, temperature=0.1, max_retries=10)
    verifier = ChatGroq(model=VERIFIER_MODEL, temperature=0, max_retries=10)
    retriever = Retriever()
    questions = [
        q for q in json.loads((ROOT / "data/eval_dataset.json").read_text()) if q["in_scope"]
    ]

    rows, skipped = [], {"refused": 0, "no_fact_to_change": 0}
    for i, q in enumerate(questions):
        passages = retriever.search(q["question"])
        if passages[0]["score"] < REFUSAL_THRESHOLD:
            skipped["refused"] += 1
            continue
        prompt = ANALYST_PROMPT.format(passages=format_passages(passages), question=q["question"])
        draft = cached(
            cache, f"draft:{i}", lambda prompt=prompt: analyst.invoke(prompt).content.strip()
        )
        draft = normalize(draft.replace("【", "[").replace("】", "]"))
        changed = perturb_answer(draft, " ".join(p["text"] for p in passages))
        if changed is None:
            skipped["no_fact_to_change"] += 1
            continue
        wrong, edit = changed

        row = {"question": q["question"], "edit": edit}
        for label, text in (("original", draft), ("changed", wrong)):
            claims_flags = cached(
                cache,
                f"verify:{label}:{i}",
                lambda text=text, passages=passages: llm_claim_flags(verifier, text, passages)[1],
            )
            row[label] = {"rules": rule_flags(text, passages, q["question"]), "llm": claims_flags}
        rows.append(row)
        print(
            f"{len(rows):>2} {edit['kind']:<9} rules {bool(row['changed']['rules'])!s:<5} "
            f"llm {bool(row['changed']['llm'])!s:<5} | false alarm rules "
            f"{bool(row['original']['rules'])!s:<5} llm {bool(row['original']['llm'])}"
        )

    n = len(rows)

    def count(label, check):
        return sum(bool(check(r[label])) for r in rows)

    results = {
        "pairs": n,
        "skipped": skipped,
        "detection": {
            "rules": rate(count("changed", lambda v: v["rules"]), n),
            "llm_claim_check": rate(count("changed", lambda v: v["llm"]), n),
            "combined": rate(count("changed", lambda v: v["rules"] or v["llm"]), n),
        },
        "false_alarm_on_correct_drafts": {
            "rules": rate(count("original", lambda v: v["rules"]), n),
            "llm_claim_check": rate(count("original", lambda v: v["llm"]), n),
            "combined": rate(count("original", lambda v: v["rules"] or v["llm"]), n),
        },
        "models": {"analyst": ANALYST_MODEL, "verifier": VERIFIER_MODEL},
        "rows": rows,
    }
    (ROOT / "results" / "verifier.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    )
    print(
        json.dumps(
            {
                k: results[k]
                for k in ("pairs", "skipped", "detection", "false_alarm_on_correct_drafts")
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()

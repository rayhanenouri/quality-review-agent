"""Multi-agent review workflow with LangGraph.

retrieve -> analyst -> verifier -> human_review (pause) -> finalize

The graph stops at human_review until an engineer approves, edits or rejects the
draft. State is checkpointed in SQLite, so a review can happen hours later or
after a restart.
"""

import json
import re
import time
from typing import TypedDict

from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

ANALYST_MODEL = "openai/gpt-oss-120b"
VERIFIER_MODEL = "openai/gpt-oss-20b"  # smaller model from another size class checks the bigger one

# Cross-encoder score of the best passage. On the 46 eval questions, off-topic ones
# scored at most -1.45 and in-scope ones at least +1.61, so 0 sits between them.
REFUSAL_THRESHOLD = 0.0

ANALYST_PROMPT = """You support an aircraft maintenance quality engineer.
Answer the question using ONLY the passages below. After every fact, cite its source
as [file p.N]. If the passages do not contain the answer, say "Not found in the documents."
Be short: at most 5 sentences.

Passages:
{passages}

Question: {question}"""

VERIFIER_PROMPT = """You check a draft answer against its source passages.
Split the draft into factual claims. For each claim, say if the passages support it.
Return only JSON: {{"claims": [{{"claim": "...", "supported": true, "reason": "..."}}]}}

Passages:
{passages}

Draft:
{draft}"""


class ReviewState(TypedDict, total=False):
    question: str
    passages: list
    top_score: float
    refused: bool
    draft: str
    flags: list  # problems found by the verifier, shown to the engineer
    claims: list
    retrieval_ms: float
    llm_ms: float
    decision: str  # approved | edited | rejected | refused
    final_answer: str | None
    comment: str


def format_passages(passages):
    return "\n\n".join(f"[{p['source_file']} p.{p['page']}]\n{p['text']}" for p in passages)


IDENTIFIER = re.compile(r"\b\d{4}-\d{4}(?:R\d)?\b|\b\d{1,2} [A-Z][a-z]{2} \d{4}\b|\b\d[\d,.]*\b")


DATE = re.compile(
    r"\b0?(\d{1,2}) (Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? (\d{4})\b"
)


def normalize(text):
    # the generator writes non-breaking hyphens and spaces, the PDFs plain ones
    text = re.sub(r"[\u200b\u200c\u200d\ufeff]", "", text)
    text = re.sub(r"[‐-―]", "-", text).replace(" ", " ").replace(" ", " ")
    # "06 March 2026" and "6 Mar 2026" are the same date: compare one form
    return DATE.sub(r"\1 \2 \3", text)


def unsupported_identifiers(draft, passages, question=""):
    """AD numbers, dates and numbers in the draft that appear in none of the passages."""
    # identifiers the engineer typed in the question are not claims made by the model
    source = normalize(" ".join([question] + [p["text"] for p in passages]))
    cited = re.sub(r"\[[^\]]*\]", " ", normalize(draft))  # citations are not claims
    return sorted({m for m in IDENTIFIER.findall(cited) if not appears(m, source)})


def appears(value, text):
    """Whole-value match: "16" must not be found inside "2026-0161" or "160"."""
    return re.search(rf"(?<!\d){re.escape(value)}(?!\d)", text) is not None


def bad_citations(draft, passages):
    """Citations that point to a file and page the agent was never given."""
    given = {(p["source_file"], p["page"]) for p in passages}
    cited = re.findall(r"\[\s*([^\]\s]+\.pdf) p\.(\d+)\s*\]", normalize(draft))
    return sorted({f"{f} p.{n}" for f, n in cited if (f, int(n)) not in given})


def rule_flags(draft, passages, question=""):
    """Deterministic checks: identifiers and citations must match the retrieved passages."""
    flags = [f"Not in sources: {x}" for x in unsupported_identifiers(draft, passages, question)]
    flags += [f"Citation to a passage not retrieved: {c}" for c in bad_citations(draft, passages)]
    if "[" not in draft:
        flags.append("No citation in the answer")
    return flags


def llm_claim_flags(verifier, draft, passages):
    """Claim-by-claim support check by the verifier model. Returns (claims, flags)."""
    raw = verifier.invoke(
        VERIFIER_PROMPT.format(passages=format_passages(passages), draft=draft)
    ).content
    try:
        claims = json.loads(raw[raw.index("{") : raw.rindex("}") + 1])["claims"]
    except (ValueError, KeyError):
        return [], ["Verifier output could not be read, check the claims manually"]
    return claims, [f"Unsupported claim: {c['claim']}" for c in claims if not c.get("supported")]


def build_graph(retriever, checkpointer, analyst=None, verifier=None):
    """analyst and verifier can be replaced by fakes in tests (anything with .invoke)."""
    analyst = analyst or ChatGroq(model=ANALYST_MODEL, temperature=0.1)
    verifier = verifier or ChatGroq(model=VERIFIER_MODEL, temperature=0)

    def retrieve(state):
        start = time.perf_counter()
        passages = retriever.search(state["question"])
        top = passages[0]["score"] if passages else float("-inf")
        return {
            "passages": passages,
            "top_score": top,
            "refused": top < REFUSAL_THRESHOLD,
            "retrieval_ms": (time.perf_counter() - start) * 1000,
        }

    def analyst_agent(state):
        start = time.perf_counter()
        prompt = ANALYST_PROMPT.format(
            passages=format_passages(state["passages"]), question=state["question"]
        )
        # gpt-oss sometimes writes citations as 【file p.N】, the verifier and the UI expect [file p.N]
        draft = analyst.invoke(prompt).content.strip().replace("【", "[").replace("】", "]")
        return {"draft": draft, "llm_ms": (time.perf_counter() - start) * 1000}

    def verifier_agent(state):
        start = time.perf_counter()
        flags = rule_flags(state["draft"], state["passages"], state["question"])
        claims, claim_flags = llm_claim_flags(verifier, state["draft"], state["passages"])
        return {
            "flags": flags + claim_flags,
            "claims": claims,
            "llm_ms": state["llm_ms"] + (time.perf_counter() - start) * 1000,
        }

    def human_review(state):
        # pauses the graph; resumed by Command(resume={"decision", "answer", "comment"})
        review = interrupt(
            {"question": state["question"], "draft": state["draft"], "flags": state["flags"]}
        )
        decision = review["decision"]
        if decision not in ("approved", "edited", "rejected"):
            raise ValueError(f"unknown decision: {decision}")
        final = {"approved": state["draft"], "edited": review.get("answer"), "rejected": None}[
            decision
        ]
        return {"decision": decision, "final_answer": final, "comment": review.get("comment", "")}

    def refuse(state):
        return {
            "decision": "refused",
            "draft": "Not found in the documents: no passage is relevant enough to answer.",
            "flags": [],
            "final_answer": None,
            "llm_ms": 0.0,
        }

    graph = StateGraph(ReviewState)
    graph.add_node("retrieve", retrieve)
    graph.add_node("analyst", analyst_agent)
    graph.add_node("verifier", verifier_agent)
    graph.add_node("human_review", human_review)
    graph.add_node("refuse", refuse)
    graph.add_edge(START, "retrieve")
    # refusing before the LLM call saves tokens and never shows a guess to the engineer
    graph.add_conditional_edges("retrieve", lambda s: "refuse" if s["refused"] else "analyst")
    graph.add_edge("analyst", "verifier")
    graph.add_edge("verifier", "human_review")
    graph.add_edge("human_review", END)
    graph.add_edge("refuse", END)
    return graph.compile(checkpointer=checkpointer)

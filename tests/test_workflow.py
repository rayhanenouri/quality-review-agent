"""Workflow, verifier and API tests with fake retriever and LLMs (no network, no models)."""

import json

import pytest
from fastapi.testclient import TestClient

from src.qra.agents import bad_citations, unsupported_identifiers
from src.qra.api import create_app

PASSAGES = [
    {
        "source_file": "easa_ad_a320.pdf",
        "page": 1,
        "text": "EASA AD No.: 2024-0038 Issued: 05 February 2024 Effective Date: 19 February 2024.",
        "score": 6.2,
    }
]
GOOD = "AD 2024‑0038 was issued on 5 February 2024 [easa_ad_a320.pdf p.1]."
WRONG = "AD 2024-0038 became effective on 26 February 2024 [easa_ad_a320.pdf p.4]."


class FakeRetriever:
    def search(self, question):
        if "weather" in question:
            return [dict(PASSAGES[0], score=-11.0)]
        return PASSAGES


class FakeLLM:
    def __init__(self, text):
        self.text, self.calls = text, 0

    def invoke(self, prompt):
        self.calls += 1
        return type("Msg", (), {"content": self.text})()


SUPPORTED = json.dumps({"claims": [{"claim": "issued 5 Feb", "supported": True, "reason": "p.1"}]})


@pytest.fixture
def make_client(tmp_path):
    def make(draft=GOOD, verdict=SUPPORTED):
        analyst = FakeLLM(draft)
        app = create_app(FakeRetriever(), analyst, FakeLLM(verdict), data_dir=tmp_path)
        client = TestClient(app)
        client.__enter__()  # runs the lifespan startup
        client.analyst = analyst
        return client

    return make


def ask(client, question="When was EASA AD 2024-0038 issued?"):
    return client.post("/questions", json={"question": question}).json()


# R4: the verifier must catch values that are not in the sources
def test_verifier_accepts_supported_identifiers_with_generator_hyphens():
    assert unsupported_identifiers(GOOD, PASSAGES) == []


def test_verifier_flags_a_date_that_is_not_in_the_sources():
    assert unsupported_identifiers(WRONG, PASSAGES) == ["26 Feb 2024"]


def test_same_date_written_differently_is_not_flagged():
    source = [dict(PASSAGES[0], text="SB original issue dated 06 March 2026.")]
    assert unsupported_identifiers("Issued 06 Mar 2026 and 6 March 2026.", source) == []
    assert unsupported_identifiers("Issued 07 Mar 2026.", source) == ["7 Mar 2026"]


def test_number_hidden_inside_a_longer_number_is_still_flagged():
    source = [dict(PASSAGES[0], text="AD 2026-0161: revise the AMP within 12 months.")]
    assert unsupported_identifiers("Revise the AMP within 16 months.", source) == ["16"]
    assert unsupported_identifiers("Revise the AMP within 12 months.", source) == []


def test_identifier_taken_from_the_question_is_not_flagged():
    # the passages may not repeat the AD number the engineer asked about
    draft = "AD 2026-0161 is effective 19 February 2024 [easa_ad_a320.pdf p.1]."
    assert unsupported_identifiers(draft, PASSAGES) == ["2026-0161"]
    assert unsupported_identifiers(draft, PASSAGES, "What does AD 2026-0161 require?") == []


def test_citation_with_spaces_or_invisible_characters_is_still_checked():
    assert bad_citations("Issued 2024 [\u200b easa_ad_a320.pdf p.4 ].", PASSAGES) == [
        "easa_ad_a320.pdf p.4"
    ]
    assert bad_citations("Issued 2024 [\u200beasa_ad_a320.pdf p.1].", PASSAGES) == []


# R1: a citation must point to a passage the agent was actually given
def test_citation_to_a_page_never_retrieved_is_flagged():
    assert bad_citations(WRONG, PASSAGES) == ["easa_ad_a320.pdf p.4"]


# R2: weak retrieval is refused before any LLM call
def test_off_topic_question_is_refused_without_calling_the_llm(make_client):
    client = make_client()
    run = ask(client, "What is the weather in Hamburg tomorrow?")
    assert run["status"] == "refused"
    assert client.analyst.calls == 0


# R3: nothing is final before an engineer decides
def test_answer_waits_for_review_and_approval_finalizes_it(make_client):
    client = make_client()
    run = ask(client)
    assert run["status"] == "pending_review" and run["final_answer"] is None
    assert [r["run_id"] for r in client.get("/reviews").json()] == [run["run_id"]]

    done = client.post(f"/reviews/{run['run_id']}", json={"decision": "approved"}).json()
    assert done["status"] == "approved" and done["final_answer"] == GOOD
    assert client.get("/reviews").json() == []


def test_a_run_cannot_be_reviewed_twice(make_client):
    client = make_client()
    run_id = ask(client)["run_id"]
    client.post(f"/reviews/{run_id}", json={"decision": "rejected", "comment": "wrong AD"})
    again = client.post(f"/reviews/{run_id}", json={"decision": "approved"})
    assert again.status_code == 409


def test_edit_needs_the_corrected_answer(make_client):
    client = make_client()
    run_id = ask(client)["run_id"]
    assert client.post(f"/reviews/{run_id}", json={"decision": "edited"}).status_code == 422


# R4 + R6: flags reach the engineer, and a correction becomes an evaluation case
def test_flags_are_shown_and_the_correction_is_saved_as_eval_case(
    make_client, tmp_path, monkeypatch
):
    feedback = tmp_path / "feedback.jsonl"
    monkeypatch.setattr("src.qra.store.FEEDBACK_FILE", feedback)
    verdict = json.dumps(
        {"claims": [{"claim": "effective 26 Feb", "supported": False, "reason": "p.1 says 19"}]}
    )
    client = make_client(draft=WRONG, verdict=verdict)

    run = ask(client)
    assert "Not in sources: 26 Feb 2024" in run["flags"]
    assert "Citation to a passage not retrieved: easa_ad_a320.pdf p.4" in run["flags"]
    assert "Unsupported claim: effective 26 Feb" in run["flags"]

    fixed = "Effective 19 February 2024 [easa_ad_a320.pdf p.1]."
    client.post(f"/reviews/{run['run_id']}", json={"decision": "edited", "answer": fixed})
    case = json.loads(feedback.read_text().splitlines()[0])
    assert case["expert_answer"] == fixed and case["rejected_answer"] == WRONG


def test_fullwidth_citation_brackets_are_normalized(make_client):
    run = ask(make_client(draft="Issued 5 February 2024 【easa_ad_a320.pdf p.1】."))
    assert run["draft"].endswith("[easa_ad_a320.pdf p.1].") and run["flags"] == []


def test_unreadable_verifier_output_is_flagged_not_hidden(make_client):
    client = make_client(verdict="sorry, I cannot do that")
    assert "Verifier output could not be read, check the claims manually" in ask(client)["flags"]


def test_parallel_requests_share_the_database_safely(make_client):
    # the monitoring page loads metrics and the run list at the same time
    from concurrent.futures import ThreadPoolExecutor

    client = make_client()
    ask(client)
    with ThreadPoolExecutor(8) as pool:
        codes = list(
            pool.map(
                lambda i: client.get("/metrics" if i % 2 else "/reviews?status=all").status_code,
                range(80),
            )
        )
    assert set(codes) == {200}


# R5: monitoring numbers come from the audit log
def test_metrics(make_client):
    client = make_client()
    ask(client, "What is the weather in Hamburg tomorrow?")
    run_id = ask(client)["run_id"]
    client.post(f"/reviews/{run_id}", json={"decision": "approved"})
    m = client.get("/metrics").json()
    assert m["runs"] == 2 and m["refusal_rate"] == 0.5 and m["approval_rate"] == 1.0
    assert m["pending_review"] == 0

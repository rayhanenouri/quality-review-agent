# Requirements

During my internship at Tunisair Technics (EASA Part-145), I saw engineers search
airworthiness directives and AMM/CMM documents by hand, and review non-quality
records. These requirements come from what that engineer needs before trusting an
AI answer. Each one is checked by a test or a measurement.

| ID | Requirement (from the engineer's point of view) | Why | How it is checked |
|---|---|---|---|
| R1 | Every fact in an answer cites its document and page, and the cited page was really retrieved | I must be able to open the page and check | `test_citation_to_a_page_never_retrieved_is_flagged`; verifier flag "No citation" |
| R2 | When the documents do not cover the question, the system says so instead of guessing | A wrong AD number or date is worse than no answer | `test_off_topic_question_is_refused_without_calling_the_llm`; threshold calibrated on 46 questions |
| R3 | No AI answer becomes final until an engineer approves, edits or rejects it | Responsibility for airworthiness stays with a person | `test_answer_waits_for_review_and_approval_finalizes_it`, `test_a_run_cannot_be_reviewed_twice` |
| R4 | Numbers, dates and AD references not found in the sources are highlighted before I read the answer | These are the facts that cause findings | `test_verifier_flags_a_date_that_is_not_in_the_sources`, `test_flags_are_shown_and_the_correction_is_saved_as_eval_case` |
| R5 | Every question, source, flag, decision and comment is logged with a timestamp | Audit trail, and monitoring of how often the AI is wrong | `test_metrics`; `/metrics` endpoint and monitoring page |
| R6 | When I correct or reject an answer, my correction is kept to test the next version | The system must improve from expert feedback | `test_flags_are_shown_and_the_correction_is_saved_as_eval_case` |
| R7 | Retrieval quality is measured on a fixed question set before any change | Changes must be compared on the same questions | `eval_retrieval.py` (40 questions, page-level Hit@5) |
| R8 | The workflow can be triggered from other tools (mail, forms, tickets) | Engineers should not need a new tool for every request | n8n workflow in `n8n/` calling the REST API |

## Out of scope for this prototype

- Real company data, users and access control.
- Production monitoring (alerting, tracing). Monitoring here is a log and a dashboard.
- Validation of the refusal threshold on questions it was not tuned on.

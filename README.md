# Quality Review Agent

Multi-agent assistant that prepares answers about EASA airworthiness directives
for an aircraft maintenance quality engineer, and **waits for the engineer to
approve, edit or reject each answer** before it becomes final. Every run is
logged, monitored, and engineer corrections become new evaluation cases.

Built after my internship at Tunisair Technics (EASA Part-145), where engineers
check directives and non-quality records by hand. Prototype on public EASA
documents; the requirements are in [REQUIREMENTS.md](REQUIREMENTS.md).

```
question ──► n8n webhook ──► REST API (FastAPI)
                                │
                     LangGraph workflow
   Retriever ──► Analyst ──► Verifier ──► ⏸ human review ──► final answer
 (LlamaIndex +   (gpt-oss-120b,  (rule check +        (Streamlit       + audit log
  Qdrant, BM25,   cites file      gpt-oss-20b          review queue)    + feedback case
  rerank)         and page)       claim check)
        │
        └── best passage below threshold ──► refused, no LLM call
```

## What each part does

| Part | Tools | What it does |
|---|---|---|
| Retriever | LlamaIndex, Qdrant, BM25, Cross-Encoder | Hybrid search (dense + BM25, reciprocal rank fusion), reranks 20 candidates, keeps 5 |
| Refusal | Cross-Encoder score | Refuses before any LLM call when the best passage scores below 0 |
| Analyst agent | Groq `gpt-oss-120b` | Short answer, every fact cited as `[file p.N]` |
| Verifier agent | rules + Groq `gpt-oss-20b` | Flags AD numbers, dates and numbers absent from the sources, citations to pages never retrieved, and claims the smaller model finds unsupported |
| Human review | LangGraph `interrupt`, SQLite checkpoints | The graph pauses until an engineer decides; a review can happen after a restart |
| Audit and monitoring | SQLite, Streamlit | Refusal, flag, approval, edit and rejection rates, latencies, full audit log |
| Feedback loop | JSONL export | Edited and rejected answers are saved with the expert answer as new eval cases |
| Orchestration | n8n | Webhook workflow that sends a question to the API and routes the result |

## Results

**Retrieval**, 40 in-scope questions from my [aviation-rag](https://github.com/rayhanenouri/aviation-rag)
project, hit = a chunk from the expected file and page in the top 5 (`make eval`):

| Setup | Hit@5 | MRR | Median latency (CPU) |
|---|---|---|---|
| Dense (Qdrant) | 31/40 | 0.62 | 13 ms |
| Hybrid (dense + BM25) | 35/40 | 0.70 | 16 ms |
| Hybrid + rerank | 36/40 | 0.76 | 328 ms |

Same corpus, embedding model and reranker as aviation-rag (38/40, MRR 0.69 with
LangChain + ChromaDB). LlamaIndex here finds the expected page in the top 5 less
often but ranks it higher; chunking differs (128 tokens here, 512 characters there).

**Refusal threshold**: on the 46 questions of the same set, off-topic questions
scored at most -1.45 and in-scope ones at least +1.61, so a threshold of 0
separates all of them. It was tuned on these questions, so it still needs a
held-out set.

## Run it

```bash
cp .env.example .env          # add a free Groq API key
docker compose up -d --build  # API :8010, review app :8502, n8n :5678, Qdrant :6333
```

Open http://localhost:8502, ask a question, then review it in the queue.

**n8n workflow** ([n8n/ask-workflow.json](n8n/ask-workflow.json)): Webhook → HTTP Request to
`POST /questions` → If `status` is `refused` → respond "refused", otherwise respond with the
run id and the verifier flags. Import it in n8n (http://localhost:5678, *Import from File*),
activate it, then:

```bash
curl -X POST http://localhost:5678/webhook/ask -H 'content-type: application/json' \
  -d '{"question": "When did EASA AD 2024-0038 become effective?"}'
# {"result":"sent to engineer review","run_id":"...","flags":[],"review_queue":"http://localhost:8502"}
```

Without Docker: `make install`, then `make api` and `make app` in two terminals
(Qdrant runs embedded in `data/qdrant`).

Tests (no network, fake LLMs and retriever): `make test`. Each test maps to a
requirement in [REQUIREMENTS.md](REQUIREMENTS.md).

## Limitations

- Public EASA documents stand in for company data; 5 PDFs, 40 evaluation questions.
- The refusal threshold is not validated on unseen questions.
- The claim check uses a smaller model of the same family as the analyst, so it
  can share its blind spots; the rule check and the engineer are the safety net.
- The n8n workflow only routes the result; notifying the engineer (mail, Teams) needs credentials and is not included.
- Monitoring is a log and a dashboard, not production observability (no alerting
  or tracing). No authentication.

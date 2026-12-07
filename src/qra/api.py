"""REST API used by the review app and by the n8n workflow.

POST /questions          run the agents, stop at human review
GET  /reviews            runs waiting for an engineer (or any status)
POST /reviews/{run_id}   approve / edit / reject, resumes the graph
GET  /metrics            monitoring numbers
"""

import os
import sqlite3
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from src.qra.agents import build_graph
from src.qra.store import RunStore

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
FRONTEND_DIR = ROOT / "frontend"


class Question(BaseModel):
    question: str = Field(min_length=8, max_length=500)


class Review(BaseModel):
    decision: Literal["approved", "edited", "rejected"]
    answer: Optional[str] = None
    comment: str = ""


def create_app(retriever=None, analyst=None, verifier=None, data_dir=DATA_DIR):
    """Dependencies are parameters so tests can pass fakes and a temp folder."""
    state = {}

    @asynccontextmanager
    async def lifespan(app):
        if retriever is None:
            from src.qra.retrieval import Retriever  # heavy import, only when serving for real

            state["retriever"] = Retriever()
        else:
            state["retriever"] = retriever
        data_dir.mkdir(parents=True, exist_ok=True)
        saver = SqliteSaver(sqlite3.connect(data_dir / "checkpoints.db", check_same_thread=False))
        state["graph"] = build_graph(state["retriever"], saver, analyst, verifier)
        state["store"] = RunStore(data_dir / "runs.db")
        yield

    app = FastAPI(title="Quality Review Agent", lifespan=lifespan)

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/ui/")

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.post("/questions")
    def ask(body: Question):
        run_id = uuid.uuid4().hex[:12]
        config = {"configurable": {"thread_id": run_id}}
        result = state["graph"].invoke({"question": body.question.strip()}, config)
        status = state["store"].record_run(run_id, body.question.strip(), result)
        return state["store"].get(run_id)

    @app.get("/reviews")
    def reviews(status: str = "pending_review"):
        return state["store"].list(status=None if status == "all" else status)

    @app.get("/reviews/{run_id}")
    def review_detail(run_id: str):
        run = state["store"].get(run_id)
        if run is None:
            raise HTTPException(404, "unknown run")
        return run

    @app.post("/reviews/{run_id}")
    def review(run_id: str, body: Review):
        run = state["store"].get(run_id)
        if run is None:
            raise HTTPException(404, "unknown run")
        if run["status"] != "pending_review":
            raise HTTPException(409, f"run already {run['status']}")
        if body.decision == "edited" and not (body.answer or "").strip():
            raise HTTPException(422, "an edited review needs the corrected answer")
        config = {"configurable": {"thread_id": run_id}}
        result = state["graph"].invoke(Command(resume=body.model_dump()), config)
        state["store"].record_review(run_id, result)
        return state["store"].get(run_id)

    @app.get("/metrics")
    def metrics():
        return state["store"].metrics()

    if FRONTEND_DIR.exists():
        app.mount("/ui", StaticFiles(directory=FRONTEND_DIR, html=True), name="ui")
    return app


app = create_app()

"""Engineer review screen and monitoring page (Streamlit, talks to the REST API)."""

import os

import httpx
import pandas as pd
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8010")
STATUS_ICON = {"pending_review": "🟡", "approved": "🟢", "edited": "🔵", "rejected": "🔴", "refused": "⚪"}

st.set_page_config(page_title="Quality Review Agent", layout="wide")
page = st.sidebar.radio("Page", ["Review queue", "Ask a question", "Monitoring"])


def call(method, path, **kwargs):
    try:
        r = httpx.request(method, f"{API}{path}", timeout=120, **kwargs)
    except httpx.HTTPError:
        st.error(f"API not reachable at {API}. Start it with `make api`.")
        st.stop()
    if r.status_code >= 400:
        st.error(r.json().get("detail", r.text))
        st.stop()
    return r.json()


def show_run(run):
    st.markdown(f"**Question:** {run['question']}")
    if run["flags"]:
        st.warning("**Verifier flags, check these first:**\n\n" + "\n".join(f"- {f}" for f in run["flags"]))
    else:
        st.success("Verifier found no problem. Still check the cited pages.")
    st.markdown("**Draft answer**")
    st.info(run["draft"])
    st.caption("Retrieved passages: " + ", ".join(run["sources"]))


if page == "Review queue":
    st.title("Review queue")
    st.caption("AI drafts wait here until an engineer approves, edits or rejects them.")
    pending = call("GET", "/reviews")
    if not pending:
        st.write("Nothing to review.")
    for run in pending:
        with st.expander(f"🟡 {run['question']}", expanded=len(pending) == 1):
            show_run(run)
            answer = st.text_area("Corrected answer (only for Edit)", key=f"a{run['run_id']}")
            comment = st.text_input("Comment for the audit log", key=f"c{run['run_id']}")
            cols = st.columns(3)
            for col, decision, label in zip(
                cols, ("approved", "edited", "rejected"), ("✅ Approve", "✏️ Save edit", "❌ Reject")
            ):
                if col.button(label, key=f"{decision}{run['run_id']}"):
                    call("POST", f"/reviews/{run['run_id']}",
                         json={"decision": decision, "answer": answer or None, "comment": comment})
                    st.rerun()

elif page == "Ask a question":
    st.title("Ask a question")
    question = st.text_input("Question about the EASA documents",
                             "When was EASA AD 2024-0038 issued and when did it become effective?")
    if st.button("Run the agents"):
        with st.spinner("Retriever, analyst and verifier are working..."):
            run = call("POST", "/questions", json={"question": question})
        if run["status"] == "refused":
            st.write("⚪ Refused: " + run["draft"])
        else:
            show_run(run)
            st.write("Sent to the review queue.")

else:
    st.title("Monitoring")
    m = call("GET", "/metrics")
    if not m["runs"]:
        st.write("No runs yet.")
        st.stop()
    pct = lambda x: "-" if x is None else f"{x:.0%}"
    c = st.columns(5)
    c[0].metric("Runs", m["runs"])
    c[1].metric("Waiting for review", m["pending_review"])
    c[2].metric("Refusal rate", pct(m["refusal_rate"]))
    c[3].metric("Flagged drafts", pct(m["flagged_rate"]))
    c[4].metric("Median LLM time", f"{m['median_llm_ms'] or 0:.0f} ms")
    c = st.columns(4)
    c[0].metric("Approved as is", pct(m["approval_rate"]))
    c[1].metric("Edited by engineer", pct(m["edit_rate"]))
    c[2].metric("Rejected", pct(m["rejection_rate"]))
    c[3].metric("Median retrieval", f"{m['median_retrieval_ms']:.0f} ms")

    st.subheader("Audit log")
    runs = pd.DataFrame(call("GET", "/reviews", params={"status": "all"}))
    runs["status"] = runs["status"].map(lambda s: f"{STATUS_ICON[s]} {s}")
    runs["flags"] = runs["flags"].map(len)
    st.dataframe(
        runs[["created_at", "status", "question", "flags", "top_score", "llm_ms", "comment", "reviewed_at"]],
        width="stretch", hide_index=True,
    )

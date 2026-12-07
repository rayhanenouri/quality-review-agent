// Quality Review Agent UI. Talks to the FastAPI service, or replays recorded runs in demo mode.
"use strict";

const DEMO = Boolean(window.QRA_DEMO);
const STATUS_LABEL = {
  pending_review: "Pending review", approved: "Approved", edited: "Edited",
  rejected: "Rejected", refused: "Refused",
};
const EXAMPLES = [
  "When was EASA AD 2024-0038 issued and when did it become effective?",
  "By when must the AMP be revised under AD 2026-0161?",
  "What does MAIC stand for in the Falcon 7X AD?",
  "What is the weather forecast for Hamburg tomorrow?",
];

const state = { view: "review", filter: "pending_review", selected: null, runs: [], busy: false };
const $ = (sel) => document.querySelector(sel);

function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// ---------- data layer: live API or recorded demo ----------

const live = {
  async request(method, path, body) {
    const res = await fetch(path, {
      method, headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
    return data;
  },
  runs: (status) => live.request("GET", `/reviews?status=${status}`),
  ask: (question) => live.request("POST", "/questions", { question }),
  review: (id, body) => live.request("POST", `/reviews/${id}`, body),
  metrics: () => live.request("GET", "/metrics"),
};

const demo = {
  data: null,
  async load() {
    if (!demo.data) {
      const res = await fetch("demo-data.json");
      demo.data = await res.json();
      demo.data.runs.forEach((r) => (r._recorded = { ...r }));
    }
  },
  async runs(status) {
    await demo.load();
    const runs = [...demo.data.runs].sort((a, b) => b.created_at.localeCompare(a.created_at));
    return status === "all" ? runs : runs.filter((r) => r.status === status);
  },
  async ask(question) {
    await demo.load();
    const run = demo.data.replays.find((r) => r.question.toLowerCase() === question.trim().toLowerCase());
    if (!run) throw new Error("The recorded demo replays the example questions only. Run it with Docker to ask anything.");
    await new Promise((r) => setTimeout(r, 1200));
    const copy = { ...run, run_id: `${run.run_id}-${Date.now() % 100000}`, created_at: new Date().toISOString() };
    demo.data.runs.push(copy);
    return copy;
  },
  async review(id, body) {
    const run = demo.data.runs.find((r) => r.run_id === id);
    if (run.status !== "pending_review") throw new Error(`run already ${run.status}`);
    if (body.decision === "edited" && !(body.answer || "").trim()) throw new Error("an edited review needs the corrected answer");
    Object.assign(run, {
      status: body.decision, comment: body.comment, reviewed_at: new Date().toISOString(),
      final_answer: { approved: run.draft, edited: body.answer, rejected: null }[body.decision],
    });
    return run;
  },
  async metrics() {
    const runs = await demo.runs("all");
    const by = (s) => runs.filter((r) => r.status === s).length;
    const reviewed = by("approved") + by("edited") + by("rejected");
    const answered = runs.filter((r) => r.status !== "refused");
    const med = (xs) => { const s = [...xs].sort((a, b) => a - b); return s.length ? s[Math.floor(s.length / 2)] : null; };
    const r = (a, b) => (b ? a / b : null);
    return {
      runs: runs.length, pending_review: by("pending_review"), refusal_rate: r(by("refused"), runs.length),
      approval_rate: r(by("approved"), reviewed), edit_rate: r(by("edited"), reviewed),
      rejection_rate: r(by("rejected"), reviewed),
      flagged_rate: r(answered.filter((x) => x.flags.length).length, answered.length),
      median_retrieval_ms: med(runs.map((x) => x.retrieval_ms)), median_llm_ms: med(answered.map((x) => x.llm_ms)),
    };
  },
};

const api = DEMO ? demo : live;

// ---------- formatting helpers ----------

function pill(status) {
  return `<span class="pill s-${status}"><span class="dot"></span>${STATUS_LABEL[status] || status}</span>`;
}

function timeAgo(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

const pct = (x) => (x === null || x === undefined ? "-" : `${Math.round(x * 100)}%`);
const secs = (ms) => (ms === null || ms === undefined ? "-" : `${(ms / 1000).toFixed(1)} s`);

function normalizeDashes(text) {
  return text.replace(/[‐-―]/g, "-").replace(/[  ]/g, " ").replace(/[​‌‍﻿]/g, "");
}

// Draft as HTML: bold, citation chips, and values the verifier could not find in the sources.
function renderAnswer(run) {
  let html = esc(normalizeDashes(run.draft || ""));
  html = html.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>");
  html = html.replace(/[【\[]\s*([^\]】\s]+\.pdf) p\.(\d+)\s*[\]】]/g,
    (_, file, page) => `<span class="cite" data-cite="${esc(file)}|${page}" title="Show the source passage">${esc(file.replace(/\.pdf$/, ""))} p.${page}</span>`);
  for (const flag of run.flags || []) {
    const m = flag.match(/^Not in sources: (.+)$/);
    if (!m) continue;
    const date = m[1].match(/^(\d{1,2}) ([A-Z][a-z]{2}) (\d{4})$/);
    const pattern = date
      ? `0?${date[1]} ${date[2]}[a-z]*\\.? ${date[3]}`
      : esc(m[1]).replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    html = html.replace(new RegExp(`(?<![\\w-])(${pattern})(?![\\w-])`, "g"), "<mark title=\"Not found in the retrieved passages\">$1</mark>");
  }
  return html;
}

function citedPages(run) {
  const cited = new Set();
  for (const m of normalizeDashes(run.draft || "").matchAll(/[【\[]\s*([^\]】\s]+\.pdf) p\.(\d+)\s*[\]】]/g)) {
    cited.add(`${m[1]}|${m[2]}`);
  }
  return cited;
}

// ---------- review view ----------

// refreshDetail=false is used by the 5 s auto-refresh: it must never wipe a comment or edit in progress
async function loadQueue(keepSelection = true, refreshDetail = true) {
  const before = state.runs.find((r) => r.run_id === state.selected);
  state.runs = await api.runs(state.filter);
  const pending = state.filter === "pending_review" ? state.runs : await api.runs("pending_review");
  $("#pending-count").textContent = pending.length || "";
  if (!keepSelection || !state.runs.some((r) => r.run_id === state.selected)) {
    state.selected = state.runs[0]?.run_id ?? null;
  }
  renderQueue();
  const after = state.runs.find((r) => r.run_id === state.selected);
  if (refreshDetail || !before || !after || before.status !== after.status) renderDetail();
}

function renderQueue() {
  const list = $("#queue-list");
  if (!state.runs.length) {
    list.innerHTML = `<li class="empty">${state.filter === "pending_review"
      ? "Nothing waiting for review.<br>Ask a question to create one." : "No runs yet."}</li>`;
    return;
  }
  list.innerHTML = state.runs.map((r) => `
    <li data-id="${r.run_id}" class="${r.run_id === state.selected ? "selected" : ""}">
      <div class="q-title">${esc(r.question)}</div>
      <div class="q-meta">${pill(r.status)}
        ${r.flags?.length ? `<span>${r.flags.length} flag${r.flags.length > 1 ? "s" : ""}</span>` : ""}
        <span>${timeAgo(r.created_at)}</span></div>
    </li>`).join("");
}

function renderDetail() {
  const run = state.runs.find((r) => r.run_id === state.selected);
  const el = $("#detail");
  if (!run) {
    el.innerHTML = `<div class="card empty">Select a run in the queue.</div>`;
    return;
  }
  const cited = citedPages(run);
  const flags = run.flags || [];
  const flagBlock = run.status === "refused" ? "" : flags.length
    ? `<div class="flags"><div class="flags-title">${warnIcon()} Verifier: ${flags.length} point${flags.length > 1 ? "s" : ""} to check first</div>
        <ul>${flags.map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>`
    : `<div class="flags ok"><div class="flags-title">${checkIcon()} Verifier found no unsupported value or claim</div>
        <span class="muted">Still open the cited pages before approving.</span></div>`;

  const decided = run.status !== "pending_review";
  const decisionBlock = run.status === "refused"
    ? `<div class="card"><h2>Refused before any LLM call</h2><p class="muted">The best passage scored ${run.top_score?.toFixed(2)}, below the threshold of 0: the documents do not cover this question, so no draft was shown to an engineer.</p></div>`
    : decided
      ? `<div class="card"><div class="card-head"><h2>Engineer decision</h2>${pill(run.status)}</div>
          ${run.final_answer ? `<div class="final answer">${renderAnswer({ draft: run.final_answer, flags: [] })}</div>` : `<p class="muted">No answer released.</p>`}
          ${run.comment ? `<p class="muted">Comment: ${esc(run.comment)}</p>` : ""}
          <div class="meta">Reviewed ${timeAgo(run.reviewed_at)}</div></div>`
      : `<div class="card decision">
          <div class="card-head"><h2>Your decision</h2><span class="muted">nothing is released before this step</span></div>
          <textarea id="edit-answer" placeholder="Corrected answer (only needed for Save edit)"></textarea>
          <input id="comment" placeholder="Comment for the audit log, e.g. dates checked on page 1">
          <div class="actions">
            <button class="btn primary" data-decision="approved">Approve</button>
            <button class="btn" data-decision="edited">Save edit</button>
            <button class="btn danger" data-decision="rejected">Reject</button>
            <button class="btn" id="copy-draft" title="Start the edit from the draft">Copy draft into editor</button>
          </div>
          <div id="decision-error" class="muted"></div>
        </div>`;

  el.innerHTML = `
    <div class="detail-head card">
      <div class="card-head" style="margin-bottom:0"><h1>${esc(run.question)}</h1>${pill(run.status)}</div>
      <div class="meta">
        <span>Asked <b>${timeAgo(run.created_at)}</b></span>
        <span>Best passage score <b>${run.top_score?.toFixed(2) ?? "-"}</b></span>
        <span>Retrieval <b>${secs(run.retrieval_ms)}</b></span>
        <span>Analyst + verifier <b>${secs(run.llm_ms)}</b></span>
        <span>Run <b>${run.run_id}</b></span>
      </div>
    </div>
    ${run.status === "refused" ? decisionBlock : `
    <div class="split">
      <div class="stack"><div class="card">
        <div class="card-head"><h2>Draft answer</h2><span class="muted">analyst, gpt-oss-120b</span></div>
        ${flagBlock}
        <div class="answer">${renderAnswer(run)}</div>
      </div>
      ${decisionBlock}
      </div>
      <div class="card">
        <div class="card-head"><h2>Evidence</h2><span class="muted">${(run.passages || []).length} passages given to the analyst</span></div>
        ${(run.passages || []).map((p, i) => {
          const key = `${p.source_file}|${p.page}`;
          return `<div class="passage" id="passage-${i}" data-key="${esc(key)}">
            <div class="passage-head"><span><b>${esc(p.source_file)}</b> · page ${p.page}${cited.has(key) ? " · cited" : ""}</span><span>score ${p.score.toFixed(2)}</span></div>
            <div class="passage-text">${esc(p.text.replace(/([^\n])\n(?!\n)/g, "$1 "))}</div></div>`;
        }).join("") || `<p class="muted">Passages were not stored for this run.</p>`}
      </div>
    </div>`}`;
}

function warnIcon() {
  return `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1.5 15 14H1L8 1.5Z" fill="var(--warning)"/><path d="M8 6v4M8 11.6v.4" stroke="#191919" stroke-width="1.5" stroke-linecap="round"/></svg>`;
}
function checkIcon() {
  return `<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="7" fill="var(--good)"/><path d="m4.8 8.2 2.1 2.1 4.3-4.4" stroke="#fff" stroke-width="1.6" fill="none" stroke-linecap="round"/></svg>`;
}

async function decide(decision) {
  const run = state.runs.find((r) => r.run_id === state.selected);
  const body = { decision, answer: $("#edit-answer").value.trim() || null, comment: $("#comment").value.trim() };
  try {
    state.busy = true;
    // move to the next question in the list, not back to the top
    const index = state.runs.findIndex((r) => r.run_id === run.run_id);
    await api.review(run.run_id, body);
    const next = state.filter === "all" ? run.run_id
      : (state.runs[index + 1] || state.runs[index - 1])?.run_id ?? null;
    state.selected = next;
    await loadQueue(true);
    toast(`${STATUS_LABEL[body.decision]}: ${run.question}`);
  } catch (err) {
    $("#decision-error").textContent = err.message;
  } finally {
    state.busy = false;
  }
}

function toast(text) {
  const el = document.createElement("div");
  el.className = "toast";
  el.setAttribute("role", "status");
  el.textContent = text;
  document.body.appendChild(el);
  setTimeout(() => el.classList.add("hide"), 3200);
  setTimeout(() => el.remove(), 3700);
}

// ---------- ask view ----------

function renderExamples() {
  $("#ask-examples").innerHTML = EXAMPLES.map((q) => `<button class="chip" type="button">${esc(q)}</button>`).join("");
}

async function ask(question) {
  const steps = [...document.querySelectorAll("#pipeline li")];
  const set = (i, cls) => steps.forEach((li, j) => { li.className = j < i ? "done" : j === i ? cls : ""; });
  $("#ask-result").innerHTML = "";
  $("#ask-btn").disabled = true;
  set(0, "running");
  const timers = [setTimeout(() => set(1, "running"), 700), setTimeout(() => set(2, "running"), 2600)];
  try {
    const run = await api.ask(question);
    timers.forEach(clearTimeout);
    if (run.status === "refused") {
      steps.forEach((li) => (li.className = ""));
      steps[0].className = "done";
      $("#ask-result").innerHTML = `<div class="card"><div class="card-head"><h2>Refused</h2>${pill("refused")}</div>
        <p>${esc(run.draft)}</p><p class="muted">Best passage score ${run.top_score.toFixed(2)} is below 0, so the analyst was never called.</p></div>`;
    } else {
      set(3, "running");
      $("#ask-result").innerHTML = `<div class="card"><div class="card-head"><h2>Draft ready for review</h2>${pill(run.status)}</div>
        <div class="answer">${renderAnswer(run)}</div>
        <p class="muted">${run.flags.length ? `${run.flags.length} verifier flag(s).` : "No verifier flag."}</p>
        <button class="btn primary" id="open-review" data-id="${run.run_id}">Open in review queue</button></div>`;
    }
  } catch (err) {
    timers.forEach(clearTimeout);
    steps.forEach((li) => (li.className = ""));
    $("#ask-result").innerHTML = `<div class="card"><p>${esc(err.message)}</p></div>`;
  } finally {
    $("#ask-btn").disabled = false;
    loadQueue(true);
  }
}

// ---------- monitoring view ----------

async function loadMonitoring() {
  const [m, runs] = await Promise.all([api.metrics(), api.runs("all")]);
  const tiles = [
    ["Questions", m.runs, "all runs in the audit log"],
    ["Waiting for review", m.pending_review, "no answer released yet"],
    ["Approved as drafted", pct(m.approval_rate), "of reviewed drafts"],
    ["Corrected by engineer", pct(m.edit_rate), "edits become eval cases"],
    ["Drafts with flags", pct(m.flagged_rate), "verifier raised a point"],
    ["Refused", pct(m.refusal_rate), "outside the documents"],
    ["Median LLM time", secs(m.median_llm_ms), "analyst + verifier"],
  ];
  $("#tiles").innerHTML = tiles.map(([label, value, note]) => `
    <div class="tile"><div class="tile-label">${label}</div><div class="tile-value">${value ?? "-"}</div><div class="tile-note">${note}</div></div>`).join("");

  const order = ["approved", "edited", "rejected", "pending_review", "refused"];
  const counts = order.map((s) => [s, runs.filter((r) => r.status === s).length]);
  const max = Math.max(1, ...counts.map((c) => c[1]));
  $("#chart-decisions").innerHTML = counts.map(([s, n]) => `
    <div class="bar-row" title="${STATUS_LABEL[s]}: ${n} run${n === 1 ? "" : "s"}">
      <span>${STATUS_LABEL[s]}</span>
      <div class="bar-track"><div class="bar" style="width:${(n / max) * 100}%"></div></div>
      <span class="bar-value">${n}</span></div>`).join("");

  drawLatency([...runs].reverse());

  $("#audit").innerHTML = `<thead><tr><th>Asked</th><th>Question</th><th>Status</th><th>Flags</th>
    <th class="num">Best score</th><th class="num">Time</th><th>Comment</th></tr></thead><tbody>
    ${runs.map((r) => `<tr><td>${timeAgo(r.created_at)}</td><td>${esc(r.question)}</td><td>${pill(r.status)}</td>
      <td class="num">${r.flags.length}</td><td class="num">${r.top_score?.toFixed(2) ?? "-"}</td>
      <td class="num">${secs((r.retrieval_ms || 0) + (r.llm_ms || 0))}</td><td>${esc(r.comment || "")}</td></tr>`).join("")}</tbody>`;
}

function drawLatency(runs) {
  const box = $("#chart-latency");
  if (runs.length < 2) {
    box.innerHTML = `<p class="muted">Needs at least two runs.</p>`;
    return;
  }
  const pts = runs.map((r) => ({ q: r.question, s: ((r.retrieval_ms || 0) + (r.llm_ms || 0)) / 1000, status: r.status }));
  const W = 600, H = 200, L = 34, R = 8, T = 8, B = 22;
  const top = Math.max(1, Math.ceil(Math.max(...pts.map((p) => p.s))));
  const x = (i) => L + (i * (W - L - R)) / (pts.length - 1);
  const y = (v) => T + (1 - v / top) * (H - T - B);
  const ticks = [0, top / 2, top];
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Time per question in seconds">
    ${ticks.map((t) => `<line x1="${L}" x2="${W - R}" y1="${y(t)}" y2="${y(t)}" stroke="var(--grid)"/>
      <text x="${L - 6}" y="${y(t) + 4}" text-anchor="end" font-size="11" fill="var(--text-secondary)">${t.toFixed(t % 1 ? 1 : 0)}</text>`).join("")}
    <text x="${L}" y="${H - 4}" font-size="11" fill="var(--text-secondary)">oldest</text>
    <text x="${W - R}" y="${H - 4}" font-size="11" fill="var(--text-secondary)" text-anchor="end">newest</text>
    <polyline fill="none" stroke="var(--series-1)" stroke-width="2" stroke-linejoin="round" points="${pts.map((p, i) => `${x(i)},${y(p.s)}`).join(" ")}"/>
    <line id="cross" y1="${T}" y2="${H - B}" stroke="var(--text-secondary)" stroke-dasharray="3 3" visibility="hidden"/>
    <circle id="cross-dot" r="5" fill="var(--series-1)" stroke="var(--surface-1)" stroke-width="2" visibility="hidden"/>
    <rect x="${L}" y="0" width="${W - L - R}" height="${H}" fill="transparent" id="hit"/></svg>
    <div class="tooltip" id="tip" hidden></div>`;
  const svg = box.querySelector("svg"), tip = $("#tip");
  svg.querySelector("#hit").addEventListener("mousemove", (e) => {
    const rect = svg.getBoundingClientRect();
    const vx = ((e.clientX - rect.left) / rect.width) * W;
    const i = Math.max(0, Math.min(pts.length - 1, Math.round(((vx - L) / (W - L - R)) * (pts.length - 1))));
    const p = pts[i];
    for (const id of ["#cross", "#cross-dot"]) svg.querySelector(id).setAttribute("visibility", "visible");
    svg.querySelector("#cross").setAttribute("x1", x(i));
    svg.querySelector("#cross").setAttribute("x2", x(i));
    svg.querySelector("#cross-dot").setAttribute("cx", x(i));
    svg.querySelector("#cross-dot").setAttribute("cy", y(p.s));
    tip.hidden = false;
    tip.style.left = `${(x(i) / W) * rect.width}px`;
    tip.style.top = `${(y(p.s) / H) * rect.height}px`;
    tip.innerHTML = `<b>${p.s.toFixed(1)} s</b> · ${STATUS_LABEL[p.status]}<br>${esc(p.q.slice(0, 60))}${p.q.length > 60 ? "…" : ""}`;
  });
  svg.querySelector("#hit").addEventListener("mouseleave", () => {
    tip.hidden = true;
    for (const id of ["#cross", "#cross-dot"]) svg.querySelector(id).setAttribute("visibility", "hidden");
  });
}

// ---------- navigation and events ----------

function show(view) {
  state.view = view;
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === view));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("active", v.id === `view-${view}`));
  if (view === "review") loadQueue(true);
  if (view === "monitoring") loadMonitoring();
  history.replaceState(null, "", `#${view}`);
}

document.addEventListener("click", (e) => {
  const tab = e.target.closest(".tab");
  if (tab) return show(tab.dataset.view);
  const filter = e.target.closest("[data-filter]");
  if (filter) {
    state.filter = filter.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b === filter));
    return loadQueue(true);
  }
  const item = e.target.closest(".queue-list li[data-id]");
  if (item) {
    state.selected = item.dataset.id;
    renderQueue();
    return renderDetail();
  }
  const btn = e.target.closest("[data-decision]");
  if (btn) return decide(btn.dataset.decision);
  if (e.target.closest("#copy-draft")) {
    const run = state.runs.find((r) => r.run_id === state.selected);
    $("#edit-answer").value = normalizeDashes(run.draft);
    return $("#edit-answer").focus();
  }
  const cite = e.target.closest(".cite");
  if (cite) {
    const target = document.querySelector(`.passage[data-key="${CSS.escape(cite.dataset.cite)}"]`);
    document.querySelectorAll(".passage.hit").forEach((p) => p.classList.remove("hit"));
    if (target) { target.classList.add("hit"); target.scrollIntoView({ behavior: "smooth", block: "center" }); }
    return;
  }
  const chip = e.target.closest(".chip");
  if (chip) { $("#ask-input").value = chip.textContent; return ask(chip.textContent); }
  const open = e.target.closest("#open-review");
  if (open) {
    setFilter("pending_review");
    state.selected = open.dataset.id;
    show("review");
  }
});

$("#ask-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("#ask-input").value.trim();
  if (q.length >= 8) ask(q);
});

function setFilter(value) {
  state.filter = value;
  document.querySelectorAll("[data-filter]").forEach((b) => b.classList.toggle("active", b.dataset.filter === value));
}

async function init() {
  renderExamples();
  if (DEMO) {
    $("#demo-banner").hidden = false;
    $("#conn").innerHTML = `<span class="dot" style="background:var(--accent)"></span>Recorded demo`;
  } else {
    try {
      await live.request("GET", "/health");
      $("#conn").innerHTML = `<span class="dot" style="background:var(--good)"></span>API connected`;
    } catch {
      $("#conn").innerHTML = `<span class="dot" style="background:var(--critical)"></span>API unreachable`;
    }
  }
  // nothing waiting for review: open on the full history instead of an empty queue
  if (!(await api.runs("pending_review")).length) setFilter("all");
  show(location.hash.slice(1) || "review");
  // live refresh, paused while the engineer is typing
  setInterval(() => {
    if (DEMO || state.busy) return;
    if (state.view === "monitoring") loadMonitoring();
    if (state.view === "review") loadQueue(true, false);
  }, 5000);
}

init();

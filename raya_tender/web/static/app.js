// Raya Digital Tender Desk. Talks only to this local server's /api/ endpoints.

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (x) => (x == null ? "—" : Number(x).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const human = (s) => String(s ?? "").replaceAll("_", " ").toLowerCase().replace(/^./, (c) => c.toUpperCase());
const time = (iso) => { const d = new Date(iso); return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, "0")).join(":"); };

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.detail || "Request failed"), { status: res.status, body });
  return body;
}

const S = { overview: null, runId: null, after: 0, timer: null, outputs: {}, selected: null, pinned: false, live: false };

/* ---------------- views ---------------- */
function show(view) {
  $$(".view").forEach((v) => (v.hidden = v.id !== `view-${view}`));
  $$(".tab").forEach((t) => (t.dataset.view === view ? t.setAttribute("aria-current", "page") : t.removeAttribute("aria-current")));
  if (location.hash !== `#${view}`) history.replaceState(null, "", `#${view}`);
  if (view === "packages") loadPackages();
  if (view === "catalog") loadCatalog();
  if (view === "partners") loadPartners();
  if (view === "opps") loadOpps();
}
const VIEWS = ["opps", "relay", "packages", "partners", "catalog"];
$$(".tab").forEach((t) => t.addEventListener("click", () => show(t.dataset.view)));
window.addEventListener("hashchange", () => {
  const v = location.hash.slice(1);
  if (VIEWS.includes(v) && $(`#view-${v}`).hidden) show(v);
});

/* ---------------- relay ---------------- */
async function init() {
  S.overview = await api("/api/overview");
  const { llm, counts } = S.overview;
  const short = (m) => m.split("/").slice(-1)[0];
  $("#llm").innerHTML = llm.length
    ? `<b>${esc(llm[0].provider)}${llm.length > 1 ? ` +${llm.length - 1} fallback${llm.length > 2 ? "s" : ""}` : ""}</b>${esc(short(llm[0].model))}`
    : `<b>No model key</b>Add one to .env`;
  $("#chain").innerHTML = llm.map((c) => `<li data-provider="${esc(c.provider)}"><b>${esc(c.provider)}</b> <span class="muted">${esc(short(c.model))}</span> <span class="chk"></span></li>`).join("")
    || `<li class="empty">No model keys in .env. Add GROQ_API_KEY, GEMINI_API_KEY or OPENROUTER_API_KEY.</li>`;
  drawInbox();
  setCount(counts.pending);
  drawTrack();
  await loadRuns();
  const hash = location.hash.slice(1);
  show(VIEWS.includes(hash) ? hash : "opps");
}

function drawInbox(selected) {
  const inbox = S.overview.inbox;
  $("#inbox").innerHTML = inbox.map((f, i) => `
    <label class="file"><input type="radio" name="file" value="${esc(f.name)}" ${(selected ? f.name === selected : i === 0) ? "checked" : ""}>
      <span><b>${esc(f.name)}</b><small>${Math.ceil(f.size / 1024)} KB</small></span></label>`).join("")
    || `<p class="empty">The inbox is empty. Pick an opportunity on the Opportunities tab, or drop a solicitation file (pdf, docx, md, txt) into tenders/inbox/.</p>`;
  $("#go").disabled = !inbox.length;
}

$("#check-llm").addEventListener("click", async () => {
  const btn = $("#check-llm");
  btn.disabled = true; btn.textContent = "Checking…";
  $$("#chain .chk").forEach((c) => { c.textContent = "…"; c.className = "chk"; });
  try {
    const res = await api("/api/llm/check", { method: "POST" });
    res.forEach((r) => {
      const c = $(`#chain li[data-provider="${r.provider}"] .chk`);
      if (c) { c.textContent = r.ok ? "Working" : r.message; c.className = `chk ${r.ok ? "ok" : "bad"}`; }
    });
  } catch (e) { $("#go-error").textContent = e.message; $("#go-error").hidden = false; }
  btn.disabled = false; btn.textContent = "Check models";
});

function setCount(n) {
  const c = $("#pending-count");
  c.hidden = !n; c.textContent = n || "";
}

function drawTrack() {
  $("#track").innerHTML = `<span class="rail-fill" id="rail"></span>` + S.overview.agents.map((a, i) => `
    <li><button class="desk" data-agent="${a.key}" data-state="idle" aria-pressed="false" title="${esc(a.goal)}">
      <span class="num">${i + 1}</span>
      <span class="d-name">${esc(a.name)}</span>
      <span class="now">Waiting</span>
      <span class="stamp-slot"></span>
    </button></li>`).join("");
  $$(".desk").forEach((d) => d.addEventListener("click", () => { S.pinned = true; select(d.dataset.agent); }));
}

function desk(key) { return $(`.desk[data-agent="${key}"]`); }

function setRail() {
  const keys = S.overview.agents.map((a) => a.key);
  const done = keys.filter((k) => desk(k).dataset.state === "done").length;
  const working = keys.findIndex((k) => desk(k).dataset.state === "working");
  const reach = working >= 0 ? working : Math.max(0, done - 1);
  $("#rail").style.width = `${(reach / (keys.length - 1)) * 92}%`;
}

async function loadRuns() {
  const runs = await api("/api/runs");
  $("#runs").innerHTML = runs.map((r) => {
    const st = r.finished ? r.status || "done" : "running";
    return `<li><button data-run="${esc(r.run_id)}" aria-current="${r.run_id === S.runId}">
      <i class="dot ${esc(st)}"></i>
      <span><span class="r-name">${esc(r.label || r.run_id)}</span>
      <span class="r-meta">${esc(r.mode === "live" ? "Crew run" : r.mode === "discover" ? "Search" : human(r.mode))}, ${esc(r.started ? new Date(r.started).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "")}</span></span>
    </button></li>`;
  }).join("") || `<li class="empty">No runs yet.</li>`;
  $$("#runs button").forEach((b) => b.addEventListener("click", () => attach(b.dataset.run)));
}

$("#go").addEventListener("click", async () => {
  const file = $('input[name="file"]:checked')?.value;
  const err = $("#go-error");
  err.hidden = true;
  try {
    $("#go").disabled = true;
    const { run_id } = await api("/api/runs", { method: "POST", body: JSON.stringify({ file }) });
    attach(run_id);
    loadRuns();
  } catch (e) {
    err.textContent = e.message; err.hidden = false; $("#go").disabled = false;
  }
});

function attach(runId) {
  clearTimeout(S.timer);
  Object.assign(S, { runId, after: 0, outputs: {}, selected: null, pinned: false });
  drawTrack();
  $("#feed").innerHTML = "";
  $("#inspector").innerHTML = `<p class="empty">Each desk's structured output appears here once it finishes.</p>`;
  $("#insp-title").textContent = "What the agent produced";
  $("#insp-sub").textContent = "Select a desk to read its work.";
  if (window.matchMedia("(max-width: 980px)").matches) $("#dossier").scrollIntoView({ behavior: "smooth", block: "start" });
  $("#dossier-label").textContent = `Run ${runId}`;
  $("#dossier-title").textContent = "Opening the file…";
  $("#dossier-status").textContent = "";
  $$("#runs button").forEach((b) => b.setAttribute("aria-current", b.dataset.run === runId));
  poll();
}

async function poll() {
  const runId = S.runId;
  try {
    const { events, alive } = await api(`/api/runs/${encodeURIComponent(runId)}/events?after=${S.after}`);
    if (runId !== S.runId) return;
    const replay = events.length > 12 && S.after === 0;
    for (const ev of events) {
      S.after = ev.seq; // advance first so one bad event can never loop
      try { handle(ev, replay); } catch (err) { console.error("event", ev.type, err); }
    }
    const finished = events.some((e) => e.type === "run_finished") || (!alive && S.after > 0 && $("#go").disabled === false);
    if (events.some((e) => e.type === "run_finished")) { $("#go").disabled = false; loadRuns(); refreshCount(); return; }
    if (!finished) S.timer = setTimeout(poll, 450);
  } catch { S.timer = setTimeout(poll, 1500); }
}

async function refreshCount() {
  const o = await api("/api/overview"); setCount(o.counts.pending);
}

const NAMES = () => Object.fromEntries(S.overview.agents.map((a) => [a.key, a.name]));

function feed(ev, cls, text) {
  if (!text) return;
  const who = ev.agent ? `<span class="who">${esc(NAMES()[ev.agent] || ev.agent)}</span> ` : "";
  const li = document.createElement("li");
  li.className = cls;
  li.innerHTML = `<time>${esc(time(ev.ts))}</time><span class="msg">${cls === "tool" ? "" : who}${esc(text)}</span>`;
  const list = $("#feed");
  const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  list.append(li);
  if (atBottom) list.scrollTop = list.scrollHeight;
}

function handle(ev, replay) {
  const d = ev.data || {};
  switch (ev.type) {
    case "run_started":
      $("#dossier-title").textContent = d.file || "Opportunity search";
      $("#dossier-status").textContent = d.model ? `Agents use ${d.model}${d.chain && d.chain.includes("→") ? `, falling back to ${d.chain.split(" → ").slice(1).join(", ")}` : ""}` : "";
      feed(ev, "", ev.message);
      break;
    case "provider_switch":
      feed(ev, "finished warn", ev.message);
      $("#dossier-status").textContent = `Switched to ${d.to_provider} (${d.model})`;
      break;
    case "agent_started": {
      const k = desk(ev.agent); if (!k) break;
      k.dataset.state = "working";
      $(".now", k).textContent = "Working";
      setRail();
      feed(ev, "", `started: ${d.task || ""}`);
      break;
    }
    case "tool_called": {
      const k = desk(ev.agent); if (k) $(".now", k).textContent = `Using ${d.tool}`;
      const args = Object.entries(d.args || {}).filter(([kk]) => !["rates_path", "text", "market"].includes(kk))
        .map(([kk, v]) => `${kk}=${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ");
      feed(ev, "tool", `${d.tool}(${args.length > 140 ? args.slice(0, 140) + "…" : args})`);
      break;
    }
    case "agent_thought":
      feed(ev, "thought", ev.message);
      break;
    case "agent_finished": {
      const k = desk(ev.agent); if (!k) break;
      k.dataset.state = "done";
      $(".now", k).textContent = "";
      $(".stamp-slot", k).replaceChildren();
      const st = document.createElement("span");
      st.className = `stamp ${d.tone === "warn" ? "warn" : d.tone === "stop" ? "stop" : ""} ${replay ? "" : "landed"}`;
      st.style.setProperty("--tilt", `${(Math.random() * 7 - 4.5).toFixed(1)}deg`);
      st.textContent = d.stamp;
      $(".stamp-slot", k).replaceChildren(st);
      S.outputs[ev.agent] = d.output;
      if (ev.agent === "scout" && d.output) {
        $("#dossier-title").textContent = d.output.title || $("#dossier-title").textContent;
        $("#dossier-label").textContent = [d.output.tender_ref, d.output.buyer_name].filter(Boolean).join(", ");
      }
      setRail();
      feed(ev, `finished ${d.tone || ""}`, ev.message);
      if (!S.pinned) select(ev.agent);
      break;
    }
    case "handoff":
      feed(ev, "handoff", `hands the file to ${NAMES()[d.to] || d.to}${d.what ? ` (${d.what})` : ""}`);
      break;
    case "guardrail":
      feed(ev, "finished warn", ev.message);
      break;
    case "tender_stopped":
      $$(".desk").forEach((k) => { if (k.dataset.state === "idle") { k.dataset.state = "skipped"; $(".now", k).textContent = "Skipped"; } });
      $("#dossier-status").innerHTML = `<b>Stopped by the verifier.</b> The other desks were skipped. Saved under rejected packages.`;
      feed(ev, "stopped outcome", ev.message);
      break;
    case "package_written":
      $("#dossier-status").innerHTML = `${esc(human(d.recommendation))}, score ${esc(d.score)}/100. <a href="#packages" data-open="${esc(d.package_id)}">Read the package and decide</a>`;
      $("#dossier-status a").addEventListener("click", (e) => { e.preventDefault(); openPackage(d.package_id, "pending"); });
      feed(ev, "finished outcome", ev.message);
      break;
    case "error":
      feed(ev, "error", ev.message);
      if (ev.agent && desk(ev.agent)) $(".now", desk(ev.agent)).textContent = "Failed";
      $("#dossier-status").textContent = ev.message;
      break;
    case "run_finished":
      $$(".desk").forEach((k) => { if (k.dataset.state === "working") k.dataset.state = "idle"; });
      setRail();
      break;
    default:
      feed(ev, "", ev.message);
  }
}

function select(key) {
  S.selected = key;
  $$(".desk").forEach((d) => d.setAttribute("aria-pressed", d.dataset.agent === key));
  const name = NAMES()[key];
  const out = S.outputs[key];
  $("#insp-title").textContent = name;
  const a = S.overview.agents.find((x) => x.key === key);
  $("#insp-sub").innerHTML = a ? `${esc(a.goal)}<span class="tools-used">Tools: ${a.tools.map(esc).join(", ")}</span>` : "";
  $("#inspector").innerHTML = out ? (RENDER[key] || renderJSON)(out) : `<p class="empty">${esc(name)} has not finished yet.</p>`;
}

/* ---- readable renderers for each agent's output ---- */
const kv = (pairs) => `<dl class="kv">${pairs.filter(([, v]) => v !== undefined && v !== null && v !== "").map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>`;
const list = (title, items, cls = "") => items?.length ? `<div class="block ${cls}"><h4>${esc(title)}</h4><ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul></div>` : "";
const tone = { full: "ok", partial: "warn", none: "stop", met: "ok", not_met: "stop", unknown: "warn", not_applicable: "info" };
const renderJSON = (o) => `<pre>${esc(JSON.stringify(o, null, 2))}</pre>`;

const RENDER = {
  scout: (t) => kv([
    ["Reference", esc(t.tender_ref)], ["Buyer", `${esc(t.buyer_name)} <span class="tag info">${esc(t.buyer_type)}</span>`],
    ["Source", esc(t.source)], ["Notice type", esc(t.notice_type || "Not stated")],
    ["Set-aside", esc(t.set_aside || "None stated")], ["NAICS / PSC", esc([t.naics_code, t.psc_code].filter(Boolean).join(" / ") || "Not stated")],
    ["Deadline", esc(t.submission_deadline || "Not stated")], ["Questions due", esc(t.questions_deadline)],
    ["Place of performance", esc(t.place_of_performance)], ["Estimated value", t.estimated_value_usd != null ? `$${money(t.estimated_value_usd)}` : ""],
    ["Contact", esc(t.contact_email || "Not stated")],
  ]) + list("Requirements, as written", t.requested_items) + list("Conditions", (t.notes || "").split(";").map((s) => s.trim()).filter(Boolean)),

  verifier: (v) => `<div class="verdict"><span class="stamp ${v.recommendation === "stop" ? "stop" : v.recommendation === "proceed" ? "" : "warn"}">${esc(human(v.trust_level))}</span>
      <p>${v.recommendation === "stop" ? "Stop. Do not pay or send anything." : v.recommendation === "proceed" ? "Proceed: the buyer and notice check out." : "Proceed with caution."}</p></div>` +
    kv([["Known buyer", esc(v.matched_known_buyer || "Not in the list")], ["Official domain", esc(v.official_domain || "—")],
        ["Contact domain", v.contact_domain_ok == null ? "Not checked" : v.contact_domain_ok ? "Matches the buyer" : "Does not match"],
        ["Official source", v.found_on_official_source == null ? "Unknown" : v.found_on_official_source ? "Yes" : "No"],
        ["Enough time", v.deadline_ok ? "Yes" : "No"]]) +
    list("Red flags", v.red_flags, "flags") + list("Evidence", v.evidence),

  matcher: (f) => `<p class="muted">${esc(human(f.overall_fit))} fit, ${esc(f.coverage_percent)}% of lines covered.</p>
    <table class="data"><thead><tr><th>Requirement</th><th>Our service</th><th>Match</th><th class="n">Score</th></tr></thead><tbody>
    ${f.lines.map((l) => `<tr><td>${esc(l.requested_item)}${l.gaps.length ? `<div class="gaps">${l.gaps.map(esc).join("<br>")}</div>` : ""}</td>
      <td>${l.service_id ? `${esc(l.service_name)}<div class="gaps">${esc(l.service_id)}</div>` : "No match"}</td>
      <td><span class="tag ${tone[l.match_level]}">${esc(human(l.match_level))}</span>${l.delivery && l.delivery !== "in_house" ? ` <span class="tag ${l.delivery === "none" ? "stop" : "warn"}">${esc(human(l.delivery))}</span>` : ""}</td>
      <td class="n">${esc(l.match_score)}</td></tr>`).join("")}</tbody></table>` + list("Questions for the team", f.questions_for_team),

  compliance: (c) => `<div class="callout ${c.bidder_route === "NOT_ELIGIBLE" ? "stop" : "ok"}"><b>Route: ${esc(human(c.bidder_route))}.</b> ${esc(c.route_reason)}</div>
    ${list("Blocking issues", c.blocking_issues)}
    <table class="data"><thead><tr><th>Rule</th><th>Requirement</th><th>Owner</th><th>Status</th></tr></thead><tbody>
    ${c.requirements.filter((r) => r.applies).map((r) => `<tr><td>${esc(r.rule_id)}</td><td>${esc(r.description)}${r.action_needed ? `<div class="gaps">${esc(r.action_needed)}</div>` : ""}</td>
      <td>${esc(r.owner ? human(r.owner) : "")}</td><td><span class="tag ${tone[r.status]}">${esc(human(r.status))}</span>${r.blocking ? ` <span class="tag stop">Blocking</span>` : ""}</td></tr>`).join("")}
    </tbody></table>` + kv([["Set-aside", esc(c.set_aside_eligibility)], ["Past performance", esc(c.past_performance_strategy)]]),

  pricing: (q) => `${q.complete ? "" : `<div class="callout">Incomplete: ${esc(q.missing_costs.length)} labor categor(ies) have no rate.</div>`}
    ${q.rates_verified ? "" : `<div class="callout">Rates are estimates until confirmed in knowledge/labor_rates.csv.</div>`}
    <table class="data"><thead><tr><th>Line</th><th class="n">Qty</th><th class="n">Rate USD</th><th class="n">Total USD</th></tr></thead><tbody>
    ${q.lines.map((l) => `<tr><td>${esc(l.description)}${l.status !== "priced" ? ` <span class="tag warn">Needs rate</span>` : l.direct_rate_usd != null ? `<div class="gaps">Direct pay ${money(l.direct_rate_usd)}/h</div>` : ""}</td>
      <td class="n">${esc(l.quantity)} ${l.unit === "hour" ? "h" : l.unit === "month" ? "mo" : ""}</td><td class="n">${money(l.unit_price_usd)}</td><td class="n">${money(l.line_total_usd)}</td></tr>`).join("")}
    <tr><td>Travel, hosting and other direct costs</td><td></td><td></td><td class="n">${money(q.odc_usd)}</td></tr></tbody>
    <tfoot><tr><td colspan="3">Total price</td><td class="n">${money(q.total_usd)}</td></tr></tfoot></table>` +
    kv([["Gross margin", q.gross_margin_usd != null ? `$${money(q.gross_margin_usd)} (${esc(q.gross_margin_percent)}%)` : "—"],
        ["Hours", esc(q.total_hours)]]) + list("Market check (GSA CALC)", q.market_check) + list("Assumptions", q.assumptions),

  writer: (p) => `<p>Five documents drafted, including a one-page capability statement. Every fact that could not be verified is left as a placeholder for a person to fill.</p>` +
    kv([["Placeholders", `<span class="tag ${p.placeholders.length ? "warn" : "ok"}">${esc(p.placeholders.length)}</span>`]]) +
    list("Placeholders to fill", p.placeholders.map((x) => x.replace(/^\[PLACEHOLDER:\s*|\]$/g, ""))) + list("Attachments needed", p.attachments_needed),

  manager: (m) => `<div class="verdict"><span class="stamp ${m.recommendation === "GO" ? "" : m.recommendation === "NO_GO" ? "stop" : "warn"}">${esc(human(m.recommendation))}</span>
      <p><b>${esc(m.score)}/100.</b> ${esc(m.deadline_summary)}</p></div>
    <div class="bars">${Object.entries(m.scorecard).map(([k, v]) => {
      const max = { buyer_trust: 15, service_fit: 30, eligibility: 25, margin: 15, timeline: 15 }[k] || 100;
      return `<div class="bar"><span>${esc(human(k))}</span><span class="track-b"><i style="width:${(v / max) * 100}%"></i></span><span class="n">${esc(v)} / ${max}</span></div>`; }).join("")}</div>` +
    list("Why", m.reasons) + list("Conditions before submitting", m.conditions) + list("Consistency errors", m.consistency_errors) + list("Next human steps", m.next_human_steps),
};

$("#show-tools").addEventListener("change", (e) => document.body.classList.toggle("hide-tools", !e.target.checked));

/* ---------------- opportunities ---------------- */
let oppDays = 7;
let findTimer = null;
$$(".win button").forEach((b) => b.addEventListener("click", () => {
  oppDays = Number(b.dataset.days);
  $$(".win button").forEach((x) => x.setAttribute("aria-checked", x === b));
}));
let oppSector = "all";
$$(".sector button").forEach((b) => b.addEventListener("click", () => {
  oppSector = b.dataset.sector;
  $$(".sector button").forEach((x) => x.setAttribute("aria-checked", x === b));
  loadOpps();
}));
$("#opp-all").addEventListener("change", loadOpps);
$("#opp-hidden").addEventListener("change", loadOpps);

const fmtDate = (iso) => iso ? new Date(iso + "T00:00:00").toLocaleDateString("en-US", { month: "short", day: "numeric" }) : "—";
const SECTOR = { federal: "Federal", state: "State", local: "Local government", education: "Education", private: "Private sector", other: "Buyer type unclear" };

// Results appear only after a search started in this tab (the person asked for a clean screen).
const SEARCHED = "raya-searched";

async function loadOpps() {
  if (!sessionStorage.getItem(SEARCHED)) {
    $("#opp-summary").textContent = "";
    $("#opps").innerHTML = `<li class="empty big">Pick a time window and choose Find opportunities. The search reads federal notices on SAM.gov for the company's IT NAICS codes, every open State of Florida bid, and (with a web-search key) city, county, school and private RFPs, then lists those that match the company's services 70 % or more.</li>`;
    return;
  }
  const tier = $("#opp-all").checked ? "low" : "high";
  const data = await api(`/api/opportunities?tier=${tier}&hidden=${$("#opp-hidden").checked}&sector=${oppSector}`);
  const notes = [];
  if (!data.ai) notes.push(data.can_ai ? "Scores are keyword-based (AI check was off)." : "Scores are keyword-based: add a model key to .env for the AI check.");
  if (!data.private) notes.push(data.can_private ? "Local and private RFPs were not searched." : "Local and private web search is off: add a free SERPER_API_KEY (serper.dev) to .env.");
  if (!data.sam) notes.push(data.can_sam ? "SAM.gov was not reachable on the last search." : "Federal (SAM.gov) search is off: add a free SAM_API_KEY to .env.");
  if (data.updated) {
    const when = new Date(data.updated).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
    $("#opp-summary").textContent = `Last search ${when} (${(data.sources || []).join(", ") || "no source"}): ${data.total_in_window ?? "?"} open notices. ${data.items.length} ${tier === "high" ? "match the company's services 70 % or more" : "show some sign of fit (closest first)"}. ${notes.join(" ")}`;
  } else {
    $("#opp-summary").textContent = "";
  }
  $("#opps").innerHTML = data.items.map((o) => {
    const t = o.tier === "high" ? "ok" : o.tier === "medium" ? "warn" : "info";
    const left = o.days_left == null ? "" : o.days_left <= 0 ? "Closes today" : `Closes in ${o.days_left} day${o.days_left === 1 ? "" : "s"}`;
    const urgent = o.days_left != null && o.days_left < 10;
    const ran = o.status === "run";
    return `<li class="opp ${o.status === "hidden" ? "is-hidden" : ""}">
      <div class="o-score ${t}" title="How closely this matches the company's services"><b>${esc(o.score)}%</b><span>match</span></div>
      <div class="o-body">
        <h3>${esc(o.title)}</h3>
        <p class="o-buyer">${esc(o.buyer || "Buyer not stated")} <span class="o-sector">${esc(SECTOR[o.sector] || SECTOR.other)}, ${esc(o.source)}</span></p>
        ${o.ai_reason ? `<p class="o-ai"><b>AI:</b> ${esc(o.ai_reason)} <span class="muted">(keywords ${esc(o.kw_score)}%)</span></p>` : ""}
        ${o.snippet ? `<p class="o-snippet">${esc(o.snippet)}</p>` : ""}
        <p class="o-meta"><span>${o.id.startsWith("web-") ? "Web result" : `Ref ${esc(o.ref)}`}</span>${o.notice_type ? `<span>${esc(o.notice_type)}</span>` : ""}<span>Posted ${esc(fmtDate(o.published))}</span>
          <span class="${urgent ? "urgent" : ""}">${esc(left)}</span>
          ${o.set_aside ? `<span>${esc(o.set_aside)}</span>` : ""}
          ${o.naics ? `<span>NAICS ${esc(o.naics)}</span>` : ""}
          ${o.location ? `<span>${esc(o.location)}</span>` : ""}</p>
        ${o.families?.length ? `<p class="o-fits">Fits ${o.families.map((f) => `<span>${esc(human(f))}</span>`).join("")}</p>` : ""}
        ${o.notes?.length ? `<p class="o-words">${o.notes.map((w) => `<span>${esc(w)}</span>`).join("")}</p>` : ""}
      </div>
      <div class="o-actions">
        ${ran && o.run_id ? `<button class="ghost" data-open-run="${esc(o.run_id)}">Watch the crew</button>` : ""}
        <button class="primary small" data-run="${esc(o.id)}" ${urgent ? `title="Fewer than 10 days left: the verifier will flag the deadline"` : ""}>${ran ? "Run again" : "Run the crew"}</button>
        <a class="o-link" href="${esc(o.url)}" target="_blank" rel="noopener noreferrer">Open notice</a>
        <button class="linkish" data-hide="${esc(o.id)}" data-undo="${o.status === "hidden"}">${o.status === "hidden" ? "Show again" : "Hide"}</button>
      </div>
    </li>`;
  }).join("") || `<li class="empty big">${data.updated ? `Nothing open matches the company's services 70 % or more right now. ${data.best ? `The closest scores ${esc(data.best.score)} %: ${esc(data.best.title)}. ` : ""}Tick “Also show weaker matches”, try 30 days, or look at the Partners tab for primes to subcontract to.` : "No search yet. Pick a time window and choose Find opportunities."}</li>`;
  $$("#opps [data-run]").forEach((b) => b.addEventListener("click", () => runOpp(b.dataset.run, b)));
  $$("#opps [data-hide]").forEach((b) => b.addEventListener("click", async () => {
    await api(`/api/opportunities/${encodeURIComponent(b.dataset.hide)}/hide`, { method: "POST", body: JSON.stringify({ undo: b.dataset.undo === "true" }) });
    loadOpps();
  }));
  $$("#opps [data-open-run]").forEach((b) => b.addEventListener("click", () => { show("relay"); attach(b.dataset.openRun); }));
}

async function runOpp(id, btn) {
  btn.disabled = true; btn.textContent = "Starting…";
  try {
    const r = await api(`/api/opportunities/${encodeURIComponent(id)}/run`, { method: "POST" });
    S.overview = await api("/api/overview");
    drawInbox(r.file);
    show("relay");
    attach(r.run_id);
    loadRuns();
  } catch (e) {
    btn.disabled = false; btn.textContent = "Run the crew";
    $("#find-status").innerHTML = `<p class="form-error">${esc(e.message)}</p>`;
  }
}

$("#find").addEventListener("click", async () => {
  const btn = $("#find");
  btn.disabled = true;
  try {
    const r = await api("/api/discover", { method: "POST", body: JSON.stringify({ days: oppDays, ai: $("#opp-ai").checked, private: $("#opp-private").checked }) });
    followFind(r.run_id);
  } catch (e) {
    btn.disabled = false;
    $("#find-status").innerHTML = `<p class="form-error">${esc(e.message)}</p>`;
  }
});

function followFind(runId) {
  let after = 0;
  const box = $("#find-status");
  box.innerHTML = `<div class="progress"><i style="width:3%"></i></div><p class="muted" id="find-msg">Starting the search…</p>`;
  const tick = async () => {
    const { events } = await api(`/api/runs/${encodeURIComponent(runId)}/events?after=${after}`);
    for (const ev of events) {
      after = ev.seq;
      const p = ev.data?.progress;
      if (p) $(".progress i", box).style.width = `${Math.max(3, (p[0] / p[1]) * 100)}%`;
      if (ev.type === "tool_result" || ev.type === "tool_called") $("#find-msg").textContent = ev.type === "tool_called" && ev.data?.args?.naics ? `Searching SAM.gov, NAICS ${ev.data.args.naics}…` : ev.type === "tool_called" && ev.data?.args?.query ? `Searching the web for “${ev.data.args.query}”…` : ev.message;
      if (ev.type === "error") { box.innerHTML = `<p class="form-error">${esc(ev.message)}</p>`; }
      if (ev.type === "run_finished") {
        if (ev.data?.status !== "error") {
          box.innerHTML = `<p class="callout ok">${esc(ev.message)}</p>`;
          sessionStorage.setItem(SEARCHED, runId);
        }
        $("#find").disabled = false;
        loadOpps(); loadRuns();
        return;
      }
    }
    findTimer = setTimeout(tick, 800);
  };
  clearTimeout(findTimer);
  tick();
}

/* ---------------- packages ---------------- */
let pkgStatus = "pending";
let currentPkg = null;
$$(".pkg-list .seg button").forEach((b) => b.addEventListener("click", () => { pkgStatus = b.dataset.status; loadPackages(); }));

async function loadPackages() {
  $$(".pkg-list .seg button").forEach((b) => b.setAttribute("aria-selected", b.dataset.status === pkgStatus));
  const all = await api("/api/packages");
  setCount(all.pending.length);
  const rows = all[pkgStatus];
  $("#pkgs").innerHTML = rows.map((p) => {
    const rec = p.recommendation || p.status;
    const t = rec === "GO" ? "ok" : rec === "NO_GO" || rec === "STOPPED" ? "stop" : "warn";
    const days = p.days_left == null ? "" : p.days_left < 0 ? "Deadline passed" : `${p.days_left} days left`;
    return `<li><button data-id="${esc(p.package_id)}" aria-current="${p.package_id === currentPkg}">
      <span class="p-title">${esc(p.title || p.package_id)}</span>
      <span class="p-meta"><span class="tag ${t}">${esc(human(rec))}</span>${p.score != null ? `<span>${esc(p.score)}/100</span>` : ""}<span>${esc(days)}</span></span>
    </button></li>`;
  }).join("") || `<li class="empty">${pkgStatus === "pending" ? "Nothing is waiting. Run the crew on an opportunity to create a package." : `No ${pkgStatus} packages.`}</li>`;
  $$("#pkgs button").forEach((b) => b.addEventListener("click", () => openPackage(b.dataset.id)));
}

async function openPackage(id, status) {
  if (status) pkgStatus = status;
  if ($("#view-packages").hidden) show("packages");
  currentPkg = id;
  await loadPackages();
  const p = await api(`/api/packages/${encodeURIComponent(id)}`);
  const meta = p.data.meta || {};
  const memo = p.data.memo || {};
  const quote = p.data.quote || {};
  const rec = memo.recommendation || meta.recommendation || "STOPPED";
  const t = rec === "GO" ? "" : rec === "NO_GO" || rec === "STOPPED" ? "stop" : "warn";
  const docs = p.docs;
  const days = meta.submission_deadline ? Math.round((new Date(meta.submission_deadline) - new Date(S.overview.today)) / 864e5) : null;
  $("#pkg").innerHTML = `
    <header class="pkg-head">
      <div><p class="muted">${esc([meta.tender_ref, meta.buyer].filter(Boolean).join(", "))}</p>
        <h2>${esc(meta.title || id)}</h2>
        <p class="sub">Package ${esc(id)}</p></div>
      <span class="stamp ${t}">${esc(human(rec))}</span>
    </header>
    <div class="facts">
      ${memo.score != null ? `<div><span>Score</span><b>${esc(memo.score)}/100</b></div>` : ""}
      ${quote.total_usd != null ? `<div><span>Total price</span><b>$${money(quote.total_usd)}${quote.rates_verified ? "" : " (est.)"}</b></div>` : quote.lines ? `<div><span>Total</span><b>Needs rates</b></div>` : ""}
      ${quote.gross_margin_percent != null ? `<div><span>Margin</span><b>${esc(quote.gross_margin_percent)}%</b></div>` : ""}
      ${days != null ? `<div><span>Deadline</span><b>${esc(meta.submission_deadline)}${days >= 0 ? `, ${days} days` : ", passed"}</b></div>` : ""}
      ${meta.bidder_route ? `<div><span>Role</span><b>${esc(human(meta.bidder_route))}</b></div>` : ""}
    </div>
    <div class="pkg-body">
      <div class="docs">
        <div class="doc-tabs" role="tablist">${docs.map((d, i) => `<button role="tab" data-i="${i}" aria-selected="${i === 0}">${esc(d.title)}${d.placeholders ? `<span class="ph">${d.placeholders}</span>` : ""}</button>`).join("")}</div>
        <div class="doc" id="doc"></div>
      </div>
      <aside class="decide" id="decide"></aside>
    </div>`;
  const showDoc = (i) => {
    $$(".doc-tabs button").forEach((b) => b.setAttribute("aria-selected", Number(b.dataset.i) === i));
    const d = docs[i];
    const el = $("#doc");
    el.innerHTML = d.html.replace(/\[PLACEHOLDER:[^\]]*\]/g, (m) => `<mark class="ph">${m}</mark>`);
  };
  $$(".doc-tabs button").forEach((b) => b.addEventListener("click", () => showDoc(Number(b.dataset.i))));
  if (docs.length) showDoc(0);
  renderDecision(id, p, memo);
}

function renderDecision(id, p, memo) {
  const el = $("#decide");
  if (p.status !== "pending") {
    const meta = p.data.meta || {};
    el.innerHTML = `<h3>${p.status === "approved" ? "Approved" : "Rejected"}</h3>
      ${meta.decided_by ? `<p class="note">By ${esc(meta.decided_by)}${meta.decision_note ? `: ${esc(meta.decision_note)}` : ""}</p>` : ""}
      ${p.status === "approved" ? `<p class="note">Submit by hand. This system never submits.</p>` + list("Next steps", memo.next_human_steps || []) : ""}
      ${meta.reason ? `<p class="note">${esc(meta.reason)}</p>` : ""}`;
    return;
  }
  const name = localStorage.getItem("approver") || "";
  const nogo = memo.recommendation === "NO_GO";
  el.innerHTML = `
    <h3>Your decision</h3>
    ${p.blockers.length ? `<div><p class="note">Approval is blocked until these are fixed:</p><ul class="blockers">${p.blockers.map((b) => `<li>${esc(b)}</li>`).join("")}</ul></div>`
      : `<div class="callout ok">Ready to approve. Approving does not submit anything.</div>`}
    <form id="approve-form">
      <label>Your name<input name="by" required value="${esc(name)}" autocomplete="name"></label>
      <label>Note<textarea name="note" placeholder="What you checked"></textarea></label>
      ${nogo || p.blockers.some((b) => b.includes("estimates")) ? `<label>Override reason<textarea name="override_reason" placeholder="Required to approve a NO GO or estimated rates"></textarea></label>` : ""}
      <button class="primary" ${p.blockers.some((b) => !b.includes("estimates") && !b.includes("NO_GO")) ? "disabled" : ""}>Approve package</button>
    </form>
    <form id="reject-form">
      <label>Reason to reject<textarea name="reason" required placeholder="Why we will not bid"></textarea></label>
      <button class="reject-btn">Reject package</button>
    </form>
    <p class="note">Fill placeholders by editing the files in outputs/pending/${esc(id)}/, then reload this page.</p>
    <p id="decide-msg" role="alert"></p>`;
  const submit = (path, form) => async (e) => {
    e.preventDefault();
    const body = Object.fromEntries(new FormData(form));
    const byName = body.by || $('#approve-form [name="by"]').value;
    if (!byName) { $("#decide-msg").innerHTML = `<span class="form-error">Enter your name first.</span>`; return; }
    body.by = byName; localStorage.setItem("approver", byName);
    try {
      const r = await api(`/api/packages/${encodeURIComponent(id)}/${path}`, { method: "POST", body: JSON.stringify(body) });
      pkgStatus = path === "approve" ? "approved" : "rejected";
      await openPackage(id);
      if (r.next_steps) $("#decide").insertAdjacentHTML("afterbegin", `<div class="callout ok">Approved. Now do these by hand:</div>`);
    } catch (err) {
      const reasons = err.body?.reasons || [err.message];
      $("#decide-msg").innerHTML = `<ul class="blockers">${reasons.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
    }
  };
  $("#approve-form").addEventListener("submit", submit("approve", $("#approve-form")));
  $("#reject-form").addEventListener("submit", submit("reject", $("#reject-form")));
}

/* ---------------- services ---------------- */
let catalogLoaded = false;
async function loadCatalog(q = "") {
  const data = await api(`/api/services?q=${encodeURIComponent(q)}`);
  if (q) {
    $("#cat-results").innerHTML = data.results.map((r) => `<li><span class="score">${esc(r.score)}</span>
      <span><b>${esc(r.name)}</b><div class="gaps">${esc(r.id)}, ${esc(r.brand)}${r.description ? `: ${esc(r.description)}` : ""}${r.not_offered_words ? ` · outside our services: ${esc(r.not_offered_words.join(", "))}` : ""}</div></span>
      <span class="tag ${r.score >= 70 ? "ok" : r.score >= 45 ? "warn" : "stop"}">${r.score >= 70 ? "Strong" : r.score >= 45 ? "Partial" : "Too weak"}</span></li>`).join("")
      || `<li class="empty">No service matches. The matcher would answer "no match" (teaming partner or no bid).</li>`;
  }
  if (catalogLoaded) return;
  catalogLoaded = true;
  const byCat = {};
  data.services.forEach((s) => (byCat[s.category] ||= []).push(s));
  const hours = (s) => s.default_staffing.map((x) => `${esc(x.labor_category)} ${esc(x.hours)}h`).join(", ");
  $("#cat-table").innerHTML = Object.entries(byCat).map(([cat, ss]) => `<section class="cat-cat"><h2>${esc(cat)} <span class="muted">(${ss.length})</span></h2>
    <table class="data"><thead><tr><th>Code</th><th>Service</th><th>Brand</th><th>NAICS</th><th>Delivered by</th></tr></thead><tbody>
    ${ss.map((s) => `<tr><td>${esc(s.id)}</td><td>${esc(s.name)}<div class="gaps">${esc(s.description)}</div><div class="gaps">Default staffing: ${hours(s)}</div></td>
      <td>${esc(s.brand)}</td><td>${esc(s.naics.join(", "))}</td>
      <td><span class="tag ${s.delivery === "in_house" ? "ok" : "warn"}">${esc(s.delivery === "in_house" ? "Core team" : "Bench expert")}</span></td></tr>`).join("")}
    </tbody></table></section>`).join("") +
    `<section class="cat-cat"><h2>Fixed-price packages <span class="muted">(Raya Digital list prices)</span></h2>
    <table class="data"><thead><tr><th>Code</th><th>Package</th><th class="n">Monthly USD</th><th class="n">Build fee USD</th></tr></thead><tbody>
    ${data.packages.map((p) => `<tr><td>${esc(p.id)}</td><td>${esc(p.name)}<div class="gaps">${esc(p.includes)}</div></td><td class="n">${money(p.monthly_usd)}</td><td class="n">${money(p.setup_usd)}${p.setup_note ? `<div class="gaps">${esc(p.setup_note)}</div>` : ""}</td></tr>`).join("")}
    </tbody></table></section>
    <section class="cat-cat"><h2>Labor rate card <span class="muted">(knowledge/labor_rates.csv, direct hourly pay)</span></h2>
    <table class="data"><thead><tr><th>Labor category</th><th class="n">Direct rate USD</th><th>Status</th></tr></thead><tbody>
    ${data.rates.map((r) => `<tr><td>${esc(r.labor_category)}</td><td class="n">${money(r.direct_rate_usd)}</td><td><span class="tag ${r.verified ? "ok" : "warn"}">${r.verified ? "Confirmed" : "Estimate"}</span></td></tr>`).join("")}
    </tbody></table></section>`;
}
$("#cat-form").addEventListener("submit", (e) => { e.preventDefault(); loadCatalog($("#cat-q").value); });

/* ---------------- partners ---------------- */
async function loadReadiness() {
  const p = await api("/api/profile");
  $("#readiness").innerHTML = `<div class="callout ${p.todo.length ? "" : "ok"}"><b>Registration checklist for ${esc(p.legal_name)}.</b>
    ${p.todo.length ? "Finish these before bidding as a prime (edit knowledge/company_profile.yaml as each is done):" : "All registrations on file."}</div>
    ${p.todo.length ? `<ul class="blockers">${p.todo.map((t) => `<li><b>${esc(human(t.key))}</b>: ${esc(t.value.replace(/^\[(FILL|VERIFY)\]\s*/, "")) || "to fill in"}</li>`).join("")}</ul>` : ""}`;
}

function drawPartners(d) {
  if (!d || !d.primes) {
    $("#partners").innerHTML = `<p class="empty big">Choose Load partners to read the last 12 months of federal IT-services awards (no key needed).</p>`;
    return;
  }
  $("#partners-status").textContent = `${d.awards_read} awards read for NAICS ${d.naics.join(", ")} performed in ${d.state}, updated ${d.updated}.`;
  $("#partners").innerHTML = `<section class="cat-cat"><h2>Small businesses winning this work <span class="muted">(${d.primes.length})</span></h2>
    <table class="data"><thead><tr><th>Company</th><th class="n">Awards</th><th class="n">Total USD</th><th>Agencies</th></tr></thead><tbody>
    ${d.primes.slice(0, 40).map((p) => `<tr><td>${p.url ? `<a href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">${esc(p.name)}</a>` : esc(p.name)}<div class="gaps">${esc(p.examples.join(" · "))}</div></td>
      <td class="n">${esc(p.awards)}</td><td class="n">${money(p.total_usd)}</td><td>${esc(p.agencies.join(", "))}</td></tr>`).join("")}
    </tbody></table></section>
    <section class="cat-cat"><h2>Agencies buying this work</h2>
    <table class="data"><thead><tr><th>Agency</th><th class="n">Awards</th><th class="n">Total USD</th></tr></thead><tbody>
    ${d.buyers.slice(0, 20).map((b) => `<tr><td>${esc(b.name)}<div class="gaps">${esc(b.parent)}</div></td><td class="n">${esc(b.awards)}</td><td class="n">${money(b.total_usd)}</td></tr>`).join("")}
    </tbody></table></section>`;
}

async function loadPartners() {
  loadReadiness().catch(() => {});
  drawPartners(await api("/api/partners"));
}
$("#partners-refresh").addEventListener("click", async () => {
  const btn = $("#partners-refresh");
  btn.disabled = true;
  $("#partners-status").textContent = "Reading USAspending.gov…";
  try {
    drawPartners(await api("/api/partners/refresh", { method: "POST", body: JSON.stringify({ state: $("#partner-state").value }) }));
  } catch (e) {
    $("#partners-status").innerHTML = `<span class="form-error">${esc(e.message)}</span>`;
  }
  btn.disabled = false;
});

init().catch((e) => { document.body.insertAdjacentHTML("afterbegin", `<p class="form-error" style="padding:1rem">Could not reach the server: ${esc(e.message)}</p>`); });

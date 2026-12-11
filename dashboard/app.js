/* Rasta Clear dispatcher console. Calls the Weatherly backend API directly (config.js). No build step, no libraries.
   Trip plans, alert subscribers and the outbox are kept in this browser (localStorage). */
"use strict";

// window.SMOGREADY is the old name of the setting in config.js; still accepted so an old config.js keeps working.
const SETTINGS = window.RASTACLEAR || window.SMOGREADY || {};
const API = (SETTINGS.api || "http://127.0.0.1:8010").replace(/\/$/, "");

const AIRPORTS = {
  OPLA: { city: "Lahore", lat: 31.5216, lon: 74.4036 },
  OPIS: { city: "Islamabad", lat: 33.5491, lon: 72.8256 },
  OPFA: { city: "Faisalabad", lat: 31.365, lon: 72.9948 },
  OPMT: { city: "Multan", lat: 30.2032, lon: 71.4191 },
  OPST: { city: "Sialkot", lat: 32.5, lon: 74.5333 },
};
// Schematic road shapes (lat, lon) through the main towns on each section.
const ROADS = {
  "M2-LHR": [[31.58, 74.28], [31.85, 73.75], [32.19, 73.03]],
  "M2-ISB": [[32.19, 73.03], [32.95, 72.95], [33.62, 73.0]],
  "M3": [[31.48, 74.26], [31.45, 73.65], [31.40, 73.08]],
  "M4": [[31.36, 73.0], [30.85, 72.35], [30.25, 71.52]],
  "M5": [[30.17, 71.42], [29.0, 70.15], [27.72, 68.9]],
  "M11": [[31.6, 74.36], [32.1, 74.3], [32.47, 74.5]],
};
const TOWNS = [["Kot Momin", 32.19, 73.03], ["Sukkur", 27.72, 68.9]];
const DEMO_DATES = [
  { date: "2026-01-15", label: "15 Jan 2026 · dense fog night" },
  { date: "2026-12-04", label: "4 Dec 2026 · latest data" },
  { date: "2023-12-20", label: "20 Dec 2023" },
];

const state = {
  date: localStorage.getItem("smog.date") || todayKarachi(),
  night: 1,
  overview: null,
  highlight: null,
  msgTab: 0,
};

/* ---------------- helpers ---------------- */
function todayKarachi() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Karachi" }).format(new Date());
}
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style" && typeof v === "object") {
      for (const [p, val] of Object.entries(v)) p.startsWith("--") ? el.style.setProperty(p, val) : (el.style[p] = val);
    }
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "html") el.innerHTML = v;            // only ever used with our own static markup
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid == null || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}
const svgNS = "http://www.w3.org/2000/svg";
function s(tag, attrs, ...kids) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null) el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  return el;
}
const pkr = (n) => n == null ? "–" : "PKR " + Math.round(n).toLocaleString("en-PK");
const pkrShort = (n) => {
  if (n == null) return "–";
  const a = Math.abs(n);
  if (a >= 1e6) return "PKR " + (n / 1e6).toFixed(a >= 1e7 ? 0 : 1) + "m";
  if (a >= 1e3) return "PKR " + Math.round(n / 1e3) + "k";
  return "PKR " + Math.round(n);
};
const pct = (p) => p == null ? "–" : Math.round(p * 100) + "%";
const fmtDay = (d) => d ? new Date(d + "T00:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : "–";
const adviceClass = (a) => a === "hold_or_reroute" ? "hold" : a === "send" ? "send" : "none";
function riskColor(p) {
  if (p == null) return "var(--none)";
  if (p >= 0.6) return "#b91c1c";
  if (p >= 0.286) return "#ef4444";
  if (p >= 0.15) return "#f59e0b";
  return "#10b981";
}

async function api(path) {
  let res;
  try { res = await fetch(API + path); }
  catch { throw new Error(`Can't reach the backend at ${API}. Is it running?`); }
  let body = null;
  try { body = await res.json(); } catch { /* not JSON */ }
  if (!res.ok) {
    const detail = body && body.detail ? (typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail)) : res.statusText;
    throw new Error(`${res.status} · ${detail}`);
  }
  return body;
}

let healthCache = null;
async function getHealth() {
  if (!healthCache) healthCache = await api("/health");
  return healthCache;
}

/* ---------------- browser storage ---------------- */
const store = {
  get(key, fallback) { try { return JSON.parse(localStorage.getItem("smog." + key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { localStorage.setItem("smog." + key, JSON.stringify(value)); },
  nextId(key) { const n = store.get(key + ".seq", 0) + 1; store.set(key + ".seq", n); return n; },
};

/* ---------------- trip costing (same rule as the backend's PKR evaluation) ---------------- */
function buildPlan(name, trips, corridors, health) {
  const hold = health.hold_cost_pkr, stuck = health.stuck_cost_pkr;
  const advice = Object.fromEntries(corridors.corridors.map((a) => [`${a.corridor}|${a.horizon}`, a]));
  const totals = { trucks: 0, trucks_to_hold: 0, trucks_to_send: 0, expected_trucks_stuck_if_all_sent: 0,
    cost_follow_advice_pkr: 0, cost_send_all_pkr: 0, saving_pkr: 0, no_forecast_trips: 0 };
  const rows = trips.map((t) => {
    const a = advice[`${t.corridor}|${t.night === "tonight" ? 1 : 2}`];
    const row = { corridor: t.corridor, name: a.name, night: t.night, night_date: a.night, trucks: t.trucks, label: t.label,
      alternative: a.alternative, confidence: a.confidence, p_fog: a.p_fog, advice: a.advice, reasons: a.reasons };
    totals.trucks += t.trucks;
    if (a.p_fog == null) { totals.no_forecast_trips++; return { ...row, decision: "no_forecast" }; }
    const send = a.p_fog * stuck * t.trucks, holdCost = hold * t.trucks;
    const isHold = a.advice === "hold_or_reroute", follow = isHold ? holdCost : send;
    totals[isHold ? "trucks_to_hold" : "trucks_to_send"] += t.trucks;
    totals.expected_trucks_stuck_if_all_sent += a.p_fog * t.trucks;
    totals.cost_follow_advice_pkr += follow; totals.cost_send_all_pkr += send; totals.saving_pkr += send - follow;
    return { ...row, decision: a.advice, cost_send_pkr: Math.round(send), cost_hold_pkr: Math.round(holdCost),
      cost_follow_pkr: Math.round(follow), saving_pkr: Math.round(send - follow) };
  });
  return { name, issue_date: corridors.issue_date, data_source: corridors.data_source, trips: rows, totals };
}

/* ---------------- alert texts ---------------- */
const DEMO_SUBSCRIBERS = [
  { name: "Lahore dispatch desk", channel: "whatsapp", contact: "", corridors: ["M2-LHR", "M3", "M11"], nights: "both" },
  { name: "Multan depot", channel: "sms", contact: "", corridors: ["M4", "M5"], nights: "tonight" },
  { name: "Islamabad hub", channel: "whatsapp", contact: "", corridors: ["M2-ISB", "M2-LHR"], nights: "both" },
];
function subscribers() {
  let subs = store.get("subscribers", null);
  if (!subs) { subs = DEMO_SUBSCRIBERS.map((x) => ({ ...x, id: store.nextId("sub") })); store.set("subscribers", subs); }
  return subs;
}
const shortDay = (d) => d ? new Date(d + "T00:00:00").toLocaleDateString("en-GB", { weekday: "short", day: "2-digit", month: "short" }) : "?";
function alertLine(a, wa) {
  const p = a.p_fog == null ? "n/a" : Math.round(a.p_fog * 100) + "%";
  if (!wa) return `${a.corridor} ${a.advice === "hold_or_reroute" ? "HOLD" : a.advice === "send" ? "SEND" : "no forecast"} (${p})`;
  if (a.advice === "hold_or_reroute") return `🔴 ${a.name}: HOLD (${p})\n    Alternative route: ${a.alternative}`;
  if (a.advice === "send") return `🟢 ${a.name}: SEND (${p})`;
  return `⚪ ${a.name}: no forecast (${p})`;
}
function composeAlert(corridors, sub, health) {
  const wa = sub.channel === "whatsapp";
  const wanted = new Set(sub.corridors.length ? sub.corridors : corridors.corridors.map((a) => a.corridor));
  const horizons = { tonight: [1], tomorrow: [2], both: [1, 2] }[sub.nights];
  const lines = [wa ? `*Rasta Clear fog alert* - issued 3pm ${shortDay(corridors.issue_date)}` : `Rasta Clear ${corridors.issue_date}:`];
  let lowConf = false;
  for (const hz of horizons) {
    const items = corridors.corridors.filter((a) => a.horizon === hz && wanted.has(a.corridor));
    if (!items.length) continue;
    lines.push(wa ? `\n_${hz === 1 ? "Tonight" : "Tomorrow night"} (${shortDay(items[0].night)})_` : (hz === 1 ? "Tonight:" : "Tmrw:"));
    for (const a of items) { lines.push(alertLine(a, wa)); lowConf ||= a.confidence === "low" && a.advice === "send"; }
  }
  if (wa) {
    lines.push(`\nHolding costs about ${pkr(health.hold_cost_pkr)} a truck; a truck stuck in a closure about ${pkr(health.stuck_cost_pkr)}.`);
    if (lowConf) lines.push("Some sections are far from an airport: check motorway police (130) before departure.");
  }
  if (corridors.data_source === "missing") lines.push(wa ? "No forecast data for this day yet." : "No data yet.");
  const text = lines.join("\n");
  const unicode = [...text].some((ch) => ch.codePointAt(0) > 127);
  return { subscriber: sub.name, channel: sub.channel, contact: sub.contact, text, chars: text.length,
    sms_segments: wa ? null : Math.ceil(text.length / (unicode ? 70 : 160)) };
}

let toastTimer;
function toast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), 2600);
}

function banner(kind, content) {
  const b = document.getElementById("banner");
  b.replaceChildren();
  if (!kind) { b.hidden = true; return; }
  b.className = "banner" + (kind === "error" ? " error" : "");
  b.append(...[].concat(content));
  b.hidden = false;
}

function setDate(d) {
  state.date = d;
  localStorage.setItem("smog.date", d);
  document.getElementById("date").value = d;
  state.overview = null;
  route();
}

function dateButtons() {
  return DEMO_DATES.map((x) => h("button", { class: "btn sm", onclick: () => setDate(x.date) }, x.label));
}

function loading(n = 6) {
  return h("div", { class: "loading-grid" }, Array.from({ length: n }, () => h("div", { class: "skeleton" })));
}

function errorView(err, retry) {
  return h("div", { class: "card empty" },
    h("div", { style: { fontSize: "15px", color: "var(--ink)", fontWeight: 600 } }, "Couldn't load this view"),
    h("p", {}, err.message),
    h("p", { class: "small" }, `Check that the Weatherly backend is running on ${API} (python -m uvicorn backend.main:app --port 8010).`),
    retry ? h("button", { class: "btn primary", onclick: retry }, "Try again") : null);
}

async function getOverview() {
  if (!state.overview || state.overview.issue_date !== state.date) {
    const [corridors, stations, health] = await Promise.all([
      api(`/forecast/corridors?date=${state.date}`), api(`/forecast/stations?date=${state.date}`), getHealth()]);
    state.overview = {
      issue_date: corridors.issue_date, data_source: corridors.data_source,
      corridors: corridors.corridors, stations: stations.stations, models: health.models,
      costs: { hold_pkr: health.hold_cost_pkr, stuck_pkr: health.stuck_cost_pkr, hold_when_fog_chance_above: health.hold_when_fog_chance_above },
    };
  }
  const o = state.overview;
  if (o.data_source === "missing" || !o.stations.length) {
    banner("warn", [h("span", {}, `No forecast for ${fmtDay(state.date)}: the data ends on 4 Dec 2026. Download newer data in Weatherly, or look at a past day:`),
      h("span", { class: "spacer" }), ...dateButtons()]);
  } else if (o.data_source === "archive") {
    banner("warn", [h("span", {}, `Replay: you're seeing what Rasta Clear would have advised at 3pm on ${fmtDay(state.date)}.`),
      h("span", { class: "spacer" }), h("button", { class: "btn sm", onclick: () => setDate(todayKarachi()) }, "Back to today")]);
  } else banner(null);
  return o;
}

/* ---------------- board ---------------- */
function corridorsFor(o, night) { return o.corridors.filter((c) => c.horizon === night); }

function boardKpis(o, list) {
  const holds = list.filter((c) => c.advice === "hold_or_reroute");
  const worst = list.filter((c) => c.p_fog != null).sort((a, b) => b.p_fog - a.p_fog)[0];
  const saving = list.reduce((t, c) => t + (c.advice === "hold_or_reroute" ? c.saving_if_hold_pkr : 0), 0);
  const nightDate = list[0] && list[0].night;
  return h("div", { class: "kpis" },
    h("div", { class: "kpi " + (holds.length ? "hold" : "send") },
      h("div", { class: "label" }, "Sections to hold"),
      h("div", { class: "value num" }, `${holds.length} / ${list.length}`),
      h("div", { class: "hint" }, holds.length ? holds.map((c) => c.corridor).join(", ") : "All sections clear to send")),
    h("div", { class: "kpi" },
      h("div", { class: "label" }, "Highest fog chance"),
      h("div", { class: "value num", style: { color: riskColor(worst && worst.p_fog) } }, worst ? pct(worst.p_fog) : "–"),
      h("div", { class: "hint" }, worst ? `${worst.name} (driven by ${AIRPORTS[worst.driven_by]?.city || worst.driven_by})` : "No forecast")),
    h("div", { class: "kpi brand" },
      h("div", { class: "label" }, "Saving per truck, if held"),
      h("div", { class: "value num" }, pkrShort(saving)),
      h("div", { class: "hint" }, "One truck on each section to hold vs. sending anyway")),
    h("div", { class: "kpi" },
      h("div", { class: "label" }, state.night === 1 ? "Tonight" : "Tomorrow night"),
      h("div", { class: "value", style: { fontSize: "22px" } }, fmtDay(nightDate)),
      h("div", { class: "hint" }, `Hold when fog chance > ${pct(o.costs.hold_when_fog_chance_above)} · hold ${pkrShort(o.costs.hold_pkr)} vs stuck ${pkrShort(o.costs.stuck_pkr)}`)));
}

function project(lat, lon) {
  return [20 + ((lon - 67.9) / 7.6) * 470, 18 + ((34.15 - lat) / 6.8) * 420];
}

function mapView(o, list) {
  const byId = Object.fromEntries(list.map((c) => [c.corridor, c]));
  const st = Object.fromEntries(o.stations.filter((x) => x.horizon === state.night).map((x) => [x.station, x.p_fog]));
  const svg = s("svg", { viewBox: "0 0 520 460", role: "img", "aria-label": "Schematic map of motorway sections" });
  svg.append(s("rect", { x: 0, y: 0, width: 520, height: 460, rx: 12, fill: "#f8fafc" }));
  // faint Punjab outline behind the roads (punjab.js, from Natural Earth); skipped if the file didn't load
  for (const ring of window.PUNJAB_OUTLINE || []) {
    const d = ring.map((p, i) => (i ? "L" : "M") + project(...p).map((v) => v.toFixed(1)).join(",")).join(" ") + " Z";
    svg.append(s("path", { d, class: "province", "aria-hidden": "true" }));
  }
  if (window.PUNJAB_OUTLINE) svg.append(s("text", { x: 150, y: 250, class: "province-label", "aria-hidden": "true" }, "PUNJAB"));
  for (const [id, pts] of Object.entries(ROADS)) {
    const c = byId[id];
    const color = !c || !c.advice ? "#cbd5e1" : c.advice === "hold_or_reroute" ? "#dc2626" : "#10b981";
    const d = pts.map((p, i) => (i ? "L" : "M") + project(...p).map((v) => v.toFixed(1)).join(",")).join(" ");
    const path = s("path", { d, class: "road" + (state.highlight === id ? " hl" : ""), stroke: color,
      onclick: () => highlight(id) });
    path.append(s("title", {}, c ? `${c.name}: ${c.advice === "hold_or_reroute" ? "HOLD" : c.advice === "send" ? "SEND" : "no forecast"} (${pct(c.p_fog)})` : id));
    svg.append(path);
    const mid = project(...pts[1]);
    svg.append(s("text", { x: mid[0] + 8, y: mid[1] - 6, class: "road-label" }, c ? c.motorway : id));
  }
  for (const [name, lat, lon] of TOWNS) {
    const [x, y] = project(lat, lon);
    svg.append(s("circle", { cx: x, cy: y, r: 3.5, fill: "#64748b" }));
    svg.append(s("text", { x: x - 8, y: y + 16, class: "city", "text-anchor": "end" }, name));
  }
  for (const [code, a] of Object.entries(AIRPORTS)) {
    const [x, y] = project(a.lat, a.lon);
    const p = st[code];
    svg.append(s("circle", { cx: x, cy: y, r: 13, fill: riskColor(p), opacity: 0.18 }));
    svg.append(s("circle", { cx: x, cy: y, r: 7, fill: riskColor(p), stroke: "#fff", "stroke-width": 2.5 }));
    const right = code !== "OPST" && code !== "OPLA";
    svg.append(s("text", { x: right ? x + 14 : x + 14, y: y - 4, class: "city" }, a.city));
    svg.append(s("text", { x: x + 14, y: y + 10, class: "pct" }, `${code} · fog ${pct(p)}`));
  }
  svg.append(s("text", { x: 500, y: 448, "text-anchor": "end", class: "credit" },
    window.PUNJAB_OUTLINE ? "Schematic roads · Punjab outline: Natural Earth" : "Schematic, not to scale"));
  return h("div", { class: "card map-card" },
    h("h2", {}, "Motorway map", h("span", { class: "sub" }, "click a road to find its card")),
    h("div", { class: "map" }, svg),
    h("div", { class: "legend" },
      h("span", {}, h("i", { style: { background: "#dc2626" } }), "Hold"),
      h("span", {}, h("i", { style: { background: "#10b981" } }), "Send"),
      h("span", {}, h("i", { style: { background: "#cbd5e1" } }), "No forecast"),
      h("span", {}, "● airport, coloured by fog chance")));
}

function highlight(id) {
  state.highlight = state.highlight === id ? null : id;
  renderBoard(state.overview);
  if (state.highlight) document.getElementById("card-" + id)?.scrollIntoView({ behavior: "smooth", block: "center" });
}

function riskBar(p, threshold) {
  return h("div", { class: "risk-bar", title: `Fog chance ${pct(p)}; hold above ${pct(threshold)}` },
    h("div", { class: "fill", style: { width: `${Math.round((p || 0) * 100)}%`, background: riskColor(p) } }),
    h("div", { class: "mark", style: { left: `${threshold * 100}%` } }));
}

function corridorCard(c, o) {
  const cls = adviceClass(c.advice);
  const verb = c.advice === "hold_or_reroute" ? "HOLD" : c.advice === "send" ? "SEND" : "No forecast";
  const confBadge = { high: "send", medium: "brand", low: "warn" }[c.confidence];
  return h("div", { class: `card corridor ${cls}${state.highlight === c.corridor ? " hl" : ""}`, id: "card-" + c.corridor },
    h("div", { class: "c-head" },
      h("div", {},
        h("div", { class: "c-title" }, c.name),
        h("div", { class: "c-meta" },
          h("span", { class: "badge" }, c.motorway),
          h("span", { class: "badge " + confBadge, title: "How well the airports cover this section" }, `${c.confidence} confidence`),
          c.risk_level ? h("span", { class: "badge " + cls }, `${c.risk_level} risk`) : null))),
    h("div", { class: "c-body" },
      h("div", { class: "ring", style: { "--p": Math.round((c.p_fog || 0) * 100), "--c": riskColor(c.p_fog) } },
        h("div", {}, h("div", {}, h("b", { class: "num" }, pct(c.p_fog)), h("span", {}, "fog chance")))),
      h("div", { class: "decision" },
        h("div", { class: "verb " + cls }, verb),
        c.advice === "hold_or_reroute" ? h("div", { class: "via" }, "Alternative route: " + c.alternative) : null,
        c.p_fog != null ? h("div", { class: "money" },
          c.advice === "hold_or_reroute"
            ? ["Holding saves ", h("b", {}, pkr(c.saving_if_hold_pkr)), " per truck"]
            : ["Sending saves ", h("b", {}, pkr(-c.saving_if_hold_pkr)), " per truck vs holding"]) : null,
        c.p_fog != null ? riskBar(c.p_fog, o.costs.hold_when_fog_chance_above) : null)),
    h("div", { class: "airports" }, Object.entries(c.airports).map(([code, p]) =>
      h("span", { class: "ap" }, `${AIRPORTS[code]?.city || code} `, h("b", { style: { color: riskColor(p) } }, pct(p))))),
    c.reasons.length ? h("div", { class: "reasons" }, c.reasons.map((r) => h("span", { class: "reason" }, r))) : null,
    h("details", { class: "msg" }, h("summary", {}, "Dispatcher message"), h("p", {}, c.message.join("\n"))));
}

function renderBoard(o) {
  const view = document.getElementById("view");
  const list = corridorsFor(o, state.night);
  const seg = h("div", { class: "seg" },
    [[1, "Tonight"], [2, "Tomorrow night"]].map(([n, label]) =>
      h("button", { class: state.night === n ? "on" : "", onclick: () => { state.night = n; renderBoard(o); } }, label)));
  const holds = list.filter((c) => c.advice === "hold_or_reroute");
  view.replaceChildren(
    h("div", { class: "page-head" },
      h("div", {},
        h("h1", {}, "Fog board"),
        h("p", {}, `Send or hold? One answer per motorway section, from the 3pm forecast of ${fmtDay(o.issue_date)}.`)),
      seg),
    boardKpis(o, list),
    h("div", { class: "board-top" },
      mapView(o, list),
      h("div", { class: "card" },
        h("h2", {}, "Decision summary", h("span", { class: "sub" }, state.night === 1 ? "tonight" : "tomorrow night")),
        h("div", { class: "table-wrap" }, h("table", {},
          h("thead", {}, h("tr", {}, h("th", {}, "Section"), h("th", { class: "r" }, "Fog"), h("th", {}, "Advice"), h("th", { class: "r" }, "Per truck"))),
          h("tbody", {}, list.map((c) => h("tr", { style: { cursor: "pointer" }, onclick: () => highlight(c.corridor) },
            h("td", {}, h("b", {}, c.motorway), " ", h("span", { class: "muted small" }, c.name.replace(/^M-\d+\s*/, ""))),
            h("td", { class: "r num", style: { color: riskColor(c.p_fog), fontWeight: 700 } }, pct(c.p_fog)),
            h("td", {}, h("span", { class: "badge " + adviceClass(c.advice) }, c.advice === "hold_or_reroute" ? "HOLD" : c.advice === "send" ? "SEND" : "–")),
            h("td", { class: "r num small" }, c.saving_if_hold_pkr == null ? "–" :
              c.advice === "hold_or_reroute" ? `saves ${pkrShort(c.saving_if_hold_pkr)}` : `send, ${pkrShort(c.expected_cost_send_pkr)} risk`)))))),
        h("p", { class: "small muted", style: { marginTop: "12px", lineHeight: 1.5 } },
          holds.length
            ? `Rule: hold when fog chance × ${pkr(o.costs.stuck_pkr)} (a truck stuck in a closure) is more than ${pkr(o.costs.hold_pkr)} (holding it). That's above ${pct(o.costs.hold_when_fog_chance_above)}.`
            : "No section is above the hold line. Trucks can go, but low-confidence sections should still check motorway police (130)."),
        h("div", { class: "actions", style: { marginTop: "10px" } },
          h("a", { class: "btn sm", href: "#plan" }, "Plan trucks for these sections →"),
          h("a", { class: "btn sm", href: "#alerts" }, "Preview the 3pm alert →")))),
    h("div", { class: "cards" }, list.map((c) => corridorCard(c, o))));
}

async function viewBoard() {
  const view = document.getElementById("view");
  view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "Fog board")), loading());
  try { renderBoard(await getOverview()); }
  catch (e) { banner(null); view.replaceChildren(errorView(e, viewBoard)); }
}

/* ---------------- planner ---------------- */
const CORRIDOR_OPTIONS = [
  ["M2-LHR", "M-2 Lahore–Kot Momin"], ["M2-ISB", "M-2 Kot Momin–Islamabad"], ["M3", "M-3 Lahore–Faisalabad"],
  ["M4", "M-4 Faisalabad–Multan"], ["M5", "M-5 Multan–Sukkur"], ["M11", "M-11 Lahore–Sialkot"],
];
// The customer's own trips, kept in this browser. Starts with one empty row: no made-up examples.
const TRIPS_KEY = "smog.mytrips";
const blankTrip = () => ({ corridor: "", night: "tonight", trucks: 1, label: "" });
let trips = JSON.parse(localStorage.getItem(TRIPS_KEY) || "null") || [blankTrip()];

function tripRow(t, i, refresh) {
  const save = () => localStorage.setItem(TRIPS_KEY, JSON.stringify(trips));
  return h("div", { class: "trip-row" },
    h("label", { class: "field" }, "Motorway section",
      h("select", { onchange: (e) => { t.corridor = e.target.value; save(); } },
        h("option", { value: "", selected: !t.corridor, disabled: true }, "Choose a section…"),
        CORRIDOR_OPTIONS.map(([id, name]) => h("option", { value: id, selected: t.corridor === id }, name)))),
    h("label", { class: "field" }, "Night",
      h("select", { onchange: (e) => { t.night = e.target.value; save(); } },
        h("option", { value: "tonight", selected: t.night === "tonight" }, "Tonight"),
        h("option", { value: "tomorrow", selected: t.night === "tomorrow" }, "Tomorrow night"))),
    h("label", { class: "field" }, "Trucks",
      h("input", { type: "number", min: 1, max: 1000, value: t.trucks, oninput: (e) => { t.trucks = Math.max(1, +e.target.value || 1); save(); } })),
    h("label", { class: "field" }, "Load / customer",
      h("input", { type: "text", maxlength: 80, value: t.label || "", placeholder: "Customer or load (optional)", oninput: (e) => { t.label = e.target.value; save(); } })),
    h("button", { class: "btn ghost", title: "Remove trip", "aria-label": "Remove trip", onclick: () => { trips.splice(i, 1); save(); refresh(); } }, "✕"));
}

function planResult(p) {
  const t = p.totals;
  return h("div", {},
    h("div", { class: "kpis" },
      h("div", { class: "kpi brand" }, h("div", { class: "label" }, "Saving vs sending all"), h("div", { class: "value num" }, pkrShort(t.saving_pkr)),
        h("div", { class: "hint" }, `${pkr(t.cost_send_all_pkr)} expected cost if all go, ${pkr(t.cost_follow_advice_pkr)} following advice`)),
      h("div", { class: "kpi hold" }, h("div", { class: "label" }, "Trucks to hold"), h("div", { class: "value num" }, `${t.trucks_to_hold} / ${t.trucks}`),
        h("div", { class: "hint" }, `${t.trucks_to_send} trucks can go as planned`)),
      h("div", { class: "kpi" }, h("div", { class: "label" }, "Trucks likely stuck if all sent"), h("div", { class: "value num" }, t.expected_trucks_stuck_if_all_sent.toFixed(1)),
        h("div", { class: "hint" }, "Expected number, from each section's fog chance"))),
    h("div", { class: "card" },
      h("h2", {}, p.name, h("span", { class: "sub" }, `forecast issued 3pm ${fmtDay(p.issue_date)}`)),
      h("div", { class: "table-wrap" }, h("table", {},
        h("thead", {}, h("tr", {}, h("th", {}, "Trip"), h("th", {}, "Night"), h("th", { class: "r" }, "Trucks"), h("th", { class: "r" }, "Fog"),
          h("th", {}, "Decision"), h("th", { class: "r" }, "If sent (expected)"), h("th", { class: "r" }, "If held"), h("th", { class: "r" }, "Saving"))),
        h("tbody", {}, p.trips.map((r) => h("tr", {},
          h("td", {}, h("b", {}, r.name), r.label ? h("div", { class: "small muted" }, r.label) : null,
            r.decision === "hold_or_reroute" ? h("div", { class: "small muted" }, "Alternative route: " + r.alternative) : null),
          h("td", { class: "small" }, `${r.night === "tonight" ? "Tonight" : "Tomorrow"} · ${r.night_date || "–"}`),
          h("td", { class: "r num" }, r.trucks),
          h("td", { class: "r num", style: { color: riskColor(r.p_fog), fontWeight: 700 } }, pct(r.p_fog)),
          h("td", {}, h("span", { class: "badge " + adviceClass(r.decision) }, r.decision === "hold_or_reroute" ? "HOLD" : r.decision === "send" ? "SEND" : "NO FORECAST")),
          h("td", { class: "r num" }, pkr(r.cost_send_pkr)),
          h("td", { class: "r num" }, pkr(r.cost_hold_pkr)),
          h("td", { class: "r num", style: { fontWeight: 700, color: r.saving_pkr > 0 ? "var(--send)" : "var(--muted)" } }, r.saving_pkr ? pkr(r.saving_pkr) : "–"))))))));
}

// The one page a customer uses: 1) enter trips, 2) get SEND / HOLD per trip, 3) copy the message for drivers.
async function viewPlan() {
  const view = document.getElementById("view");
  const tripsBox = h("div");
  const resultBox = h("div");
  const savedBox = h("div");
  const nameInput = h("input", { type: "text", value: "Tonight's departures", maxlength: 80 });
  const saveTrips = () => localStorage.setItem(TRIPS_KEY, JSON.stringify(trips));
  const refresh = () => tripsBox.replaceChildren(...(trips.length ? trips.map((t, i) => tripRow(t, i, refresh))
    : [h("div", { class: "empty" }, "No trips yet. Click “+ Add trip” to enter your first one.")]));
  refresh();

  async function run(saveIt, btn) {
    const ready = trips.filter((t) => t.corridor);
    if (!ready.length) return toast("Choose a motorway section for at least one trip");
    if (ready.length < trips.length) toast("Trips without a motorway section were skipped");
    btn.disabled = true;
    try {
      const [corridors, health] = await Promise.all([api(`/forecast/corridors?date=${state.date}`), getHealth()]);
      const p = buildPlan(nameInput.value || "Plan", ready.map((t) => ({ ...t })), corridors, health);
      if (saveIt) {
        p.id = store.nextId("plan");
        p.created_at = new Date().toISOString();
        store.set("plans", [p, ...store.get("plans", [])].slice(0, 50));
        toast(`Plan saved (#${p.id})`);
        loadSaved();
      }
      resultBox.replaceChildren(adviceResult(p, corridors));
      resultBox.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { resultBox.replaceChildren(errorView(e)); }
    finally { btn.disabled = false; }
  }
  function loadSaved() {
    const plans = store.get("plans", []);
    savedBox.replaceChildren(plans.length ? h("div", {}, plans.map((p) => h("div", { class: "list-item" },
      h("div", {}, h("b", {}, p.name), h("div", { class: "small muted" }, `#${p.id} · issued ${p.issue_date} · ${p.totals.trucks} trucks, ${p.totals.trucks_to_hold} held`)),
      h("div", { class: "actions" },
        h("button", { class: "btn sm", onclick: () => resultBox.replaceChildren(planResult(p)) }, "Open"),
        h("button", { class: "btn ghost sm", title: "Delete", onclick: () => {
          store.set("plans", store.get("plans", []).filter((x) => x.id !== p.id)); toast("Plan deleted"); loadSaved();
        } }, "✕")))))
      : h("div", { class: "empty small" }, "Saved plans appear here."));
  }

  const adviceBtn = h("button", { class: "btn primary", onclick: (e) => run(false, e.currentTarget) }, "Get advice →");
  const saveBtn = h("button", { class: "btn", onclick: (e) => run(true, e.currentTarget) }, "Save plan");
  view.replaceChildren(
    h("div", { class: "page-head" }, h("div", {},
      h("h1", {}, "Plan your trucks"),
      h("p", {}, `Enter the trucks you want to send. Rasta Clear tells you, for each trip, whether to SEND or HOLD, using the 3pm fog forecast of ${fmtDay(state.date)}.`))),
    h("div", { class: "split" },
      h("div", { class: "card" },
        h("h2", {}, h("span", { class: "step" }, "1"), "Your trips"),
        h("label", { class: "field", style: { marginBottom: "14px", maxWidth: "360px" } }, "Plan name", nameInput),
        tripsBox,
        h("div", { class: "actions", style: { marginTop: "6px" } },
          h("button", { class: "btn", onclick: () => { trips.push(blankTrip()); saveTrips(); refresh(); } }, "+ Add trip"),
          h("span", { style: { flex: 1 } }), saveBtn, adviceBtn)),
      h("div", { class: "card" }, h("h2", {}, "Saved plans", h("span", { class: "sub" }, "kept in this browser")), savedBox)),
    h("div", { style: { marginTop: "16px" } }, resultBox));
  loadSaved();
}

// Step 2 and 3: the advice for the customer's own trips, and the message to send drivers.
function adviceResult(p, corridors) {
  const byKey = Object.fromEntries(corridors.corridors.map((a) => [`${a.corridor}|${a.horizon}`, a]));
  const msg = p.trips.map((r) => {
    const a = byKey[`${r.corridor}|${r.night === "tonight" ? 1 : 2}`];
    return [(r.label ? `${r.label} (${r.trucks} trucks)` : `${r.trucks} trucks`), ...(a ? a.message : [])].join("\n");
  }).join("\n\n");
  return h("div", {},
    h("h2", { class: "step-title" }, h("span", { class: "step" }, "2"), "Your advice"),
    planResult(p),
    h("div", { class: "card", style: { marginTop: "16px" } },
      h("h2", {}, h("span", { class: "step" }, "3"), "Message for your drivers", h("span", { class: "sub" }, "copy into WhatsApp or SMS")),
      h("pre", { class: "driver-msg" }, msg),
      h("div", { class: "actions", style: { marginTop: "10px" } },
        h("button", { class: "btn", onclick: async () => { await navigator.clipboard.writeText(msg); toast("Message copied"); } }, "Copy message"))));
}

/* ---------------- alerts ---------------- */
async function viewAlerts() {
  const view = document.getElementById("view");
  view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "3pm alerts")), loading(2));
  const subsBox = h("div"), previewBox = h("div"), outboxBox = h("div");

  async function buildPreview() {
    const [corridors, health] = await Promise.all([api(`/forecast/corridors?date=${state.date}`), getHealth()]);
    return {
      issue_date: corridors.issue_date,
      messages: subscribers().map((x) => composeAlert(corridors, x, health)),
      broadcast: composeAlert(corridors, { name: "Broadcast (all sections)", channel: "whatsapp", corridors: [], nights: "both" }, health),
      sections_to_hold: [...new Set(corridors.corridors.filter((a) => a.advice === "hold_or_reroute").map((a) => a.corridor))].sort(),
    };
  }
  async function loadPreview() {
    previewBox.replaceChildren(h("div", { class: "skeleton", style: { height: "260px" } }));
    try {
      const p = await buildPreview();
      const all = [p.broadcast, ...p.messages];
      state.msgTab = Math.min(state.msgTab, all.length - 1);
      const m = all[state.msgTab];
      previewBox.replaceChildren(
        h("div", { class: "msg-tabs" }, all.map((x, i) => h("button", { class: i === state.msgTab ? "on" : "", onclick: () => { state.msgTab = i; loadPreview(); } },
          `${x.channel === "sms" ? "SMS" : "WhatsApp"} · ${x.subscriber}`))),
        h("div", { class: "phone" }, h("div", { class: "bubble" + (m.channel === "sms" ? " sms" : "") }, m.text,
          h("span", { class: "meta" }, `15:00 · ${m.chars} chars${m.sms_segments ? ` · ${m.sms_segments} SMS` : ""}`))),
        h("div", { class: "actions", style: { marginTop: "12px" } },
          h("button", { class: "btn", onclick: async () => { await navigator.clipboard.writeText(m.text); toast("Message copied"); } }, "Copy text"),
          h("span", { class: "small muted" }, p.sections_to_hold.length ? `Sections to hold: ${p.sections_to_hold.join(", ")}` : "No section to hold")));
    } catch (e) { previewBox.replaceChildren(errorView(e, loadPreview)); }
  }
  function loadSubs() {
    const subs = subscribers();
    subsBox.replaceChildren(subs.length ? h("div", {}, subs.map((x) => h("div", { class: "list-item" },
      h("div", {}, h("b", {}, x.name), " ", h("span", { class: "badge " + (x.channel === "sms" ? "warn" : "send") }, x.channel === "sms" ? "SMS" : "WhatsApp"),
        h("div", { class: "small muted" }, `${x.corridors.length ? x.corridors.join(", ") : "All sections"} · ${x.nights === "both" ? "tonight + tomorrow" : x.nights}${x.contact ? " · " + x.contact : ""}`)),
      h("button", { class: "btn ghost sm", title: "Remove", onclick: () => {
        store.set("subscribers", subscribers().filter((s2) => s2.id !== x.id)); toast("Subscriber removed"); loadSubs(); loadPreview();
      } }, "✕"))))
      : h("div", { class: "empty" }, "No subscribers."));
  }
  function loadOutbox() {
    const outbox = store.get("outbox", []).slice(0, 10);
    outboxBox.replaceChildren(outbox.length ? h("div", {}, outbox.map((o) => h("div", { class: "outbox-item" },
      h("div", {}, h("b", {}, o.subscriber), " ", h("span", { class: "badge" }, o.channel), " ", h("span", { class: "badge warn" }, "simulated"),
        h("span", { class: "small muted" }, `  ${new Date(o.created_at).toLocaleString("en-GB")} · for ${o.issue_date}`)),
      h("pre", {}, o.text))))
      : h("div", { class: "empty" }, "Nothing dispatched yet."));
  }

  const name = h("input", { type: "text", placeholder: "e.g. Sialkot yard", maxlength: 60 });
  const contact = h("input", { type: "text", placeholder: "optional, never used", maxlength: 40 });
  const channel = h("select", {}, h("option", { value: "whatsapp" }, "WhatsApp"), h("option", { value: "sms" }, "SMS"));
  const nights = h("select", {}, h("option", { value: "both" }, "Tonight + tomorrow"), h("option", { value: "tonight" }, "Tonight only"), h("option", { value: "tomorrow" }, "Tomorrow only"));
  const picks = h("div", { class: "chips-pick" }, CORRIDOR_OPTIONS.map(([id]) => h("label", {}, h("input", { type: "checkbox", value: id }), id)));
  async function addSub(e) {
    e.preventDefault();
    if (!name.value.trim()) return toast("Give the subscriber a name");
    const corridors = [...picks.querySelectorAll("input:checked")].map((x) => x.value);
    store.set("subscribers", [...subscribers(), { id: store.nextId("sub"), name: name.value.trim(), channel: channel.value,
      contact: contact.value, corridors, nights: nights.value }]);
    name.value = ""; contact.value = ""; picks.querySelectorAll("input").forEach((x) => (x.checked = false));
    toast("Subscriber added"); loadSubs(); loadPreview();
  }
  const dispatchBtn = h("button", { class: "btn primary", onclick: async (e) => {
    e.currentTarget.disabled = true;
    try {
      const p = await buildPreview();
      const now = new Date().toISOString();
      store.set("outbox", [...p.messages.map((m) => ({ ...m, created_at: now, issue_date: p.issue_date })), ...store.get("outbox", [])].slice(0, 100));
      toast(`${p.messages.length} messages added to the outbox (simulated)`); loadOutbox();
    } catch (err) { toast(err.message); }
    finally { dispatchBtn.disabled = false; }
  } }, "Run 3pm dispatch (simulated)");

  view.replaceChildren(
    h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, "3pm alerts"),
        h("p", {}, "Each depot gets a WhatsApp or SMS with only its sections. Sending is simulated: messages go to the outbox, never to a phone.")),
      dispatchBtn),
    h("div", { class: "split" },
      h("div", { class: "card" }, h("h2", {}, "Message preview", h("span", { class: "sub" }, fmtDay(state.date))), previewBox),
      h("div", { class: "grid" },
        h("div", { class: "card" }, h("h2", {}, "Subscribers"), subsBox),
        h("form", { class: "card", onsubmit: addSub },
          h("h2", {}, "Add subscriber"),
          h("div", { class: "grid", style: { gridTemplateColumns: "1fr 1fr", gap: "10px" } },
            h("label", { class: "field" }, "Name", name), h("label", { class: "field" }, "Contact", contact),
            h("label", { class: "field" }, "Channel", channel), h("label", { class: "field" }, "Nights", nights)),
          h("div", { class: "field", style: { marginTop: "10px" } }, "Sections (none = all)", picks),
          h("div", { class: "actions", style: { marginTop: "12px" } }, h("button", { class: "btn primary", type: "submit" }, "Add"))))),
    h("div", { class: "card", style: { marginTop: "16px" } }, h("h2", {}, "Outbox", h("span", { class: "sub" }, "latest 10, simulated")), outboxBox));
  loadPreview(); loadSubs(); loadOutbox();
}

/* ---------------- scorecard ---------------- */
async function viewScorecard() {
  const view = document.getElementById("view");
  const start = h("input", { type: "date", value: localStorage.getItem("smog.sc.start") || "2025-11-01" });
  const end = h("input", { type: "date", value: localStorage.getItem("smog.sc.end") || "2026-02-28" });
  const out = h("div");
  async function load() {
    localStorage.setItem("smog.sc.start", start.value); localStorage.setItem("smog.sc.end", end.value);
    out.replaceChildren(loading(3));
    try {
      const sc = await api(`/scorecard?start=${start.value}&end=${end.value}`);
      if (!sc.nights) { out.replaceChildren(h("div", { class: "card empty" }, "No labelled nights in this range.")); return; }
      const t = sc.totals;
      const max = Math.max(...sc.corridors.map((c) => c.cost_always_send_pkr), 1);
      out.replaceChildren(
        h("div", { class: "kpis" },
          h("div", { class: "kpi send" }, h("div", { class: "label" }, "Saved vs always sending"), h("div", { class: "value num" }, pkrShort(t.saved_pkr)),
            h("div", { class: "hint" }, `${Math.round((t.saved_share || 0) * 100)}% of the fog cost, one truck per section per night`)),
          h("div", { class: "kpi" }, h("div", { class: "label" }, "Holds that were needed"), h("div", { class: "value num" }, `${t.needed_holds} / ${t.holds}`),
            h("div", { class: "hint" }, `${t.unnecessary_holds} holds turned out unnecessary`)),
          h("div", { class: "kpi hold" }, h("div", { class: "label" }, "Times stuck anyway"), h("div", { class: "value num" }, t.times_stuck),
            h("div", { class: "hint" }, "Fog the forecast missed (truck sent, motorway closed)")),
          h("div", { class: "kpi" }, h("div", { class: "label" }, "Nights replayed"), h("div", { class: "value num" }, sc.nights),
            h("div", { class: "hint" }, sc.note || ""))),
        h("div", { class: "card" },
          h("h2", {}, "Cost of fog per section", h("span", { class: "sub" }, "always send vs follow Rasta Clear")),
          h("div", { class: "legend", style: { marginBottom: "10px" } },
            h("span", {}, h("i", { style: { background: "#cbd5e1" } }), "Always send"), h("span", {}, h("i", { style: { background: "var(--brand)" } }), "Follow Rasta Clear")),
          h("div", { class: "bars" }, sc.corridors.map((c) => h("div", { class: "bar-row" },
            h("div", {}, h("b", {}, c.name), h("div", { class: "small muted" }, `${c.fog_nights} fog nights · ${c.holds} holds · stuck ${c.times_stuck}×`)),
            h("div", { class: "bar-track" },
              h("div", { class: "bar always", style: { width: `${(c.cost_always_send_pkr / max) * 100}%` }, title: pkr(c.cost_always_send_pkr) }),
              h("div", { class: "bar smog", style: { width: `${(c.cost_smogready_pkr / max) * 100}%` }, title: pkr(c.cost_smogready_pkr) })),
            h("div", { class: "r num", style: { textAlign: "right" } }, h("b", { style: { color: "var(--send)" } }, `−${pkrShort(c.saved_pkr)}`),
              h("div", { class: "small muted" }, `${pkrShort(c.cost_always_send_pkr)} → ${pkrShort(c.cost_smogready_pkr)}`)))))));
    } catch (e) { out.replaceChildren(errorView(e, load)); }
  }
  banner(null);
  view.replaceChildren(
    h("div", { class: "page-head" },
      h("div", {}, h("h1", {}, "Scorecard"),
        h("p", {}, "Replay of the advice against what the airports really reported. Use dates from Nov 2025 for an honest test: earlier winters were used for training.")),
      h("div", { class: "actions" }, h("label", { class: "field" }, "From", start), h("label", { class: "field" }, "To", end),
        h("button", { class: "btn primary", style: { alignSelf: "flex-end" }, onclick: load }, "Replay"))),
    out);
  load();
}

/* ---------------- airports ---------------- */
async function viewAirports() {
  const view = document.getElementById("view");
  view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "Airports")), loading(5));
  try {
    const o = await getOverview();
    const by = {};
    for (const x of o.stations) (by[x.station] ||= {})[x.horizon] = x;
    const roads = (code) => o.corridors.filter((c) => c.horizon === 1 && code in c.airports).map((c) => c.motorway);
    view.replaceChildren(
      h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "Airports"),
        h("p", {}, "The model forecasts fog at five airports. Each motorway section takes the worst airport along it."))),
      Object.keys(by).length ? h("div", { class: "station-grid" }, Object.entries(AIRPORTS).map(([code, a]) => {
        const d = by[code] || {};
        return h("div", { class: "card station" },
          h("div", { style: { display: "flex", justifyContent: "space-between" } },
            h("div", {}, h("h3", {}, a.city), h("div", { class: "code" }, `${code} · ${[...new Set(roads(code))].join(", ")}`)),
            h("span", { class: "badge" }, d[1]?.model || "–")),
          [1, 2].map((n) => h("div", { class: "pbar" },
            h("div", { class: "top" }, h("span", {}, n === 1 ? `Tonight · ${d[n]?.night || "–"}` : `Tomorrow · ${d[n]?.night || "–"}`),
              h("b", { class: "num", style: { color: riskColor(d[n]?.p_fog) } }, pct(d[n]?.p_fog))),
            h("div", { class: "track" }, h("div", { style: { width: `${Math.round((d[n]?.p_fog || 0) * 100)}%`, background: riskColor(d[n]?.p_fog) } })))));
      })) : h("div", { class: "card empty" }, "No airport forecasts for this day."));
  } catch (e) { view.replaceChildren(errorView(e, viewAirports)); }
}

/* ---------------- system ---------------- */
async function viewSystem() {
  const view = document.getElementById("view");
  banner(null);
  view.replaceChildren(h("div", { class: "page-head" }, h("h1", {}, "System")), loading(2));
  const start = performance.now();
  try {
    healthCache = null;
    const fh = await getHealth();
    const ms = Math.round(performance.now() - start);
    const box = (x, y, w, title, sub, ok) => [
      s("rect", { x, y, width: w, height: 56, rx: 10, class: "box " + (ok === undefined ? "" : ok ? "up" : "down") }),
      s("text", { x: x + w / 2, y: y + 24, "text-anchor": "middle", "font-weight": 650 }, title),
      s("text", { x: x + w / 2, y: y + 42, "text-anchor": "middle", class: "sub" }, sub)];
    const arch = s("svg", { viewBox: "0 0 760 120", class: "arch", role: "img", "aria-label": "How the console gets its data" },
      s("defs", {}, s("marker", { id: "a", viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" },
        s("path", { d: "M0 0 L10 5 L0 10 z", fill: "#94a3b8", stroke: "none" }))),
      box(20, 32, 200, "Dispatcher console", location.port ? `this page · :${location.port}` : "this page", true),
      s("path", { d: "M220 60 H290", "marker-end": "url(#a)" }),
      box(290, 32, 200, "Rasta Clear API", `Weatherly backend · ${API.replace(/^https?:\/\//, "")}`, true),
      s("path", { d: "M490 60 H560", "marker-end": "url(#a)" }),
      box(560, 32, 180, "Models + data", "fog_h1/h2 · data-v1 (DVC)", true));
    view.replaceChildren(
      h("div", { class: "page-head" }, h("div", {}, h("h1", {}, "System"),
        h("p", {}, "The console calls the Weatherly backend directly. Trip plans, subscribers and the outbox are kept in this browser."))),
      h("div", { class: "card", style: { marginBottom: "16px" } }, h("h2", {}, "How it fits together"), arch),
      h("div", { class: "split" },
        h("div", { class: "card" }, h("h2", {}, "Backend"),
          h("div", { class: "list-item" }, h("div", { class: "svc" }, h("span", { class: "dot up" }), h("b", {}, "Rasta Clear API")), h("span", { class: "num" }, `${ms} ms`)),
          h("div", { class: "list-item" }, h("span", {}, "Address"), h("code", {}, API)),
          h("div", { class: "list-item" }, h("span", {}, "Interactive API docs"), h("a", { href: API + "/docs", target: "_blank", rel: "noopener" }, "/docs ↗")),
         API.startsWith("http") ? h("div", { class: "list-item" }, h("span", {}, "Prometheus metrics"), h("a", { href: API + "/metrics", target: "_blank", rel: "noopener" }, "/metrics ↗")) : null,
          h("div", { class: "list-item" }, h("span", {}, "Stored in this browser"),
            h("span", { class: "small muted" }, `${store.get("plans", []).length} plans · ${subscribers().length} subscribers · ${store.get("outbox", []).length} outbox messages`))),
        h("div", { class: "card" }, h("h2", {}, "Model"),
          Object.entries(fh.models).map(([hz, m]) => h("div", { class: "list-item" },
            h("div", {}, h("b", {}, hz === "1" ? "Tonight" : "Tomorrow night"), h("div", { class: "small muted" }, `${m.experiment} · ${m.source}${m.data_version ? " · " + m.data_version : ""}`)),
            h("span", { class: "badge brand" }, m.version ? `v${m.version}` : m.file || ""))),
          h("div", { class: "list-item" }, h("span", {}, "Hold cost per truck"), h("b", { class: "num" }, pkr(fh.hold_cost_pkr))),
          h("div", { class: "list-item" }, h("span", {}, "Cost of a truck stuck in a closure"), h("b", { class: "num" }, pkr(fh.stuck_cost_pkr))),
          h("div", { class: "list-item" }, h("span", {}, "Hold when fog chance is above"), h("b", { class: "num" }, pct(fh.hold_when_fog_chance_above))))));
  } catch (e) { view.replaceChildren(errorView(e, viewSystem)); }
}

/* ---------------- status pill, router ---------------- */
async function refreshStatus() {
  const pill = document.getElementById("status-pill");
  try {
    await api("/health");
    pill.className = "status-pill ok";
    pill.querySelector(".label").textContent = "Backend up";
  } catch {
    pill.className = "status-pill bad";
    pill.querySelector(".label").textContent = "Backend down";
  }
}

// "plan" is the customer's page and the default; the other tabs are team pages.
const VIEWS = { plan: viewPlan, board: viewBoard, alerts: viewAlerts, scorecard: viewScorecard, airports: viewAirports, system: viewSystem };
function route() {
  let tab = (location.hash || "#plan").slice(1);
  if (tab === "planner") tab = "plan";                       // old link
  if (!VIEWS[tab]) tab = "plan";
  const fn = VIEWS[tab];
  document.querySelectorAll("#tabs a").forEach((a) => a.classList.toggle("active", a.dataset.tab === tab));
  if (tab !== "board" && tab !== "airports") banner(null);
  fn();
}

document.getElementById("date").value = state.date;
document.getElementById("date").addEventListener("change", (e) => e.target.value && setDate(e.target.value));
document.getElementById("status-pill").addEventListener("click", () => (location.hash = "#system"));
window.addEventListener("hashchange", route);
route();
refreshStatus();
setInterval(refreshStatus, 30000);

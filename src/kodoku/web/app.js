"use strict";

// The chosen theme is set before the page is drawn, so it does not flash. It is the only thing this page stores.
(function () {
  try {
    const t = localStorage.getItem("kodoku-theme");
    if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  } catch (e) { /* storage may be off; the house theme stays */ }
})();

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function icon(name) {
  const s = document.createElementNS(SVG, "svg"), u = document.createElementNS(SVG, "use");
  s.setAttribute("class", "icon");
  s.setAttribute("aria-hidden", "true");
  u.setAttribute("href", "#i-" + name);
  s.append(u);
  return s;
}

function link(href, text, cls) {
  const a = el("a", text, cls);
  a.href = href;
  return a;
}

function button(text, cls, onClick) {
  const b = el("button", text, cls || "btn");
  b.type = "button";
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

// --- names people can read ---------------------------------------------------------------------------------

const PROJECTS = {
  personfinder: "Google Person Finder", vesuvius: "Sahana Vesuvius", smssync: "SMSSync", crisismap: "Google Crisis Map",
  "ushahidi-v2": "Ushahidi v2", ushahidi: "Ushahidi", swiftriver: "SwiftRiver", aidr: "AIDR",
  rietveld: "Rietveld", critic: "Critic", mainline: "Gitorious",
};
const CODES = { ali: "alive", mis: "missing", inj: "injured", dec: "deceased", fnd: "found", unk: "unknown" };
const BAD = new Set(["mis", "dec", "inj", "failed", "error", "refused"]);
const GOOD = new Set(["ali", "fnd", "sent", "ok", "approved", "accepted", "verified"]);
const WARN = new Set(["unk", "pending", "queued"]);

const project = (id) => PROJECTS[id] || id;
const words = (s) => String(s).replace(/__/g, " ").replace(/_/g, " ");
const ACRONYMS = { sms: "SMS", pfif: "PFIF", uuid: "UUID", csrf: "CSRF", url: "URL", uri: "URI", id: "ID", ai: "AI", json: "JSON", ft: "FT" };
const sentence = (s) => {
  const w = words(s).trim().split(/\s+/).map((x) => ACRONYMS[x.toLowerCase()] || x).join(" ");
  return w.charAt(0).toUpperCase() + w.slice(1);
};
const toolTitle = (t) => sentence(t.name.split("__").slice(1).join("__"));
const partTitle = (target) => sentence(target.replace(/-/g, " "));

function originOfRule(rule) {
  const prefix = rule.split(/-R-/i)[0].toLowerCase().replace(/[^a-z0-9]/g, "");
  const ids = ST ? ST.app.parts.flatMap((p) => p.organs) : Object.keys(PROJECTS);
  return ids.find((id) => id.replace(/[^a-z0-9]/g, "") === prefix) || prefix;
}

function partAbout(target) {
  return (ST.app.parts || []).find((p) => p.target === target) || { target, organs: [], does: [] };
}

function origins(target) {
  const organs = partAbout(target).organs;
  return organs.length ? organs.map(project) : [];
}

// --- talking to the app ------------------------------------------------------------------------------------

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Kodoku": "1" }, body: JSON.stringify(body),
  };
  let r, d;
  try {
    r = await fetch(path, opt);
    d = await r.json();
  } catch (e) {
    return { error: "The app could not be reached. If you sent a change, check the records before sending it again." };
  }
  if (r.status === 401) showLogin();
  return d;
}

function showLogin() {
  $("login").hidden = false;
  $("app").hidden = true;
  $("open-palette").hidden = true;
  $("password").focus();
}

// The exact text the gateway asks about, shown in full first. Closing the box in any way means no.
function confirmBox(text, args) {
  return new Promise((done) => {
    const box = $("confirm");
    let answer = false;
    $("confirm-text").textContent = text;
    const more = $("confirm-args");
    more.replaceChildren();
    if (args && typeof args === "object" && Object.keys(args).length) {
      const d = el("details", undefined, "json");
      d.append(el("summary", "What you entered, field by field"), kv(args));
      more.append(d);
    }
    $("confirm-yes").onclick = () => { answer = true; box.close(); };
    $("confirm-no").onclick = () => box.close();
    box.onclose = () => done(answer);
    box.showModal();
    $("confirm-no").focus();
  });
}

// Runs only if the person says yes to the exact text the gateway sent, and sends that exact text back.
async function act(path, body) {
  let d = await api(path, body);
  while (d.confirm) {
    if (!(await confirmBox(d.confirm, body.arguments))) return { error: "Nothing was changed.", declined: true };
    d = await api(path, { ...body, confirmed: d.confirm });
  }
  return d;
}

// --- showing values ----------------------------------------------------------------------------------------

function statusTag(v) {
  const s = String(v), low = s.toLowerCase();
  const label = CODES[low] ? CODES[low] + " (" + s + ")" : s;
  const cls = BAD.has(low) ? "status-bad" : GOOD.has(low) ? "status-good" : WARN.has(low) ? "status-warn" : "";
  return el("span", label, "tag " + cls);
}

function value(k, v) {
  if (v === null || v === undefined || v === "") return el("span", "none", "dim");
  if (typeof v === "boolean") return el("span", v ? "yes" : "no");
  if (/(^|_)status$|^state$|^triage$/.test(k) && typeof v !== "object") return statusTag(v);
  if (typeof v === "object") {
    if (Array.isArray(v) && v.every((x) => typeof x !== "object")) return el("span", v.join(", ") || "none");
    return el("code", JSON.stringify(v));
  }
  const s = String(v);
  return /(uuid|_id$|^id$)/.test(k) ? el("code", s) : el("span", s);
}

function kv(obj) {
  const dl = el("dl", undefined, "kv");
  for (const [k, v] of Object.entries(obj)) {
    dl.append(el("dt", sentence(k)));
    const dd = el("dd");
    dd.append(value(k, v));
    dl.append(dd);
  }
  return dl;
}

const FIRST = [/^full_name$/, /name/, /^title$/, /^status$/, /sender/, /^body$/, /^text$/, /^message$/, /description/, /city|location|place/,
  /date|time|_at$/, /type/];

const IDISH = /(uuid|_id$|^id$)/;

// The few columns a person reads first; identifiers and the rest are one click away in the record's details.
function columnsOf(rows) {
  const keys = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const rank = (k) => { const i = FIRST.findIndex((re) => re.test(k)); return i < 0 ? 50 : i; };
  const useful = keys.filter((k) => rows.some((r) => r[k] !== null && r[k] !== undefined && r[k] !== ""));
  const plain = useful.filter((k) => !IDISH.test(k));
  const pick = plain.length >= 2 ? plain : useful;
  return { all: keys, shown: [...pick].sort((a, b) => rank(a) - rank(b)).slice(0, 4) };
}

// Other tools that take an identifier this record carries, so the next step is one click away.
function nextSteps(row, from) {
  const out = [];
  for (const t of ST.tools) {
    if (t.name === from.name) continue;
    const props = t.input_schema.properties || {};
    for (const k of Object.keys(row)) {
      if (/(_uuid|_id)$/.test(k) && props[k] && typeof row[k] !== "object" && row[k] !== "" && row[k] !== null) {
        out.push({ t, prefill: { [k]: row[k] } });
        break;
      }
    }
  }
  const same = out.filter((s) => s.t.target === from.target);
  return (same.length ? same : out).slice(0, 4);
}

function recordsTable(rows, from) {
  const { all, shown } = columnsOf(rows);
  const wrap = el("div", undefined, "table"), t = el("table"), head = el("thead"), hr = el("tr"), body = el("tbody");
  shown.forEach((k) => { const th = el("th", sentence(k)); th.scope = "col"; hr.append(th); });
  const thAct = el("th");
  thAct.append(el("span", "Details", "sr"));
  hr.append(thAct);
  head.append(hr);
  rows.forEach((r, i) => {
    const tr = el("tr", undefined, "rec");
    shown.forEach((k) => {
      const td = el("td", undefined, typeof r[k] === "string" && r[k].length > 40 ? "clip" : /date|time|_at$/.test(k) ? "nowrap" : "");
      td.append(value(k, r[k]));
      if (typeof r[k] === "string") td.title = r[k];
      tr.append(td);
    });
    const td = el("td", undefined, "act"), open = button("Open", "btn small quiet");
    const detail = el("tr", undefined, "detail"), cell = el("td");
    detail.hidden = true;
    cell.colSpan = shown.length + 1;
    const id = "rec-" + (++uid);
    cell.id = id;
    open.setAttribute("aria-expanded", "false");
    open.setAttribute("aria-controls", id);
    open.setAttribute("aria-label", "Open record " + (i + 1));
    open.addEventListener("click", () => {
      const now = detail.hidden;
      detail.hidden = !now;
      open.setAttribute("aria-expanded", String(now));
      open.textContent = now ? "Close" : "Open";
      if (now && !cell.childNodes.length) {
        const full = {};
        all.forEach((k) => { full[k] = r[k]; });
        cell.append(kv(full));
        const steps = nextSteps(r, from);
        if (steps.length) {
          const row = el("div", undefined, "row-actions");
          steps.forEach((s) => row.append(button(toolTitle(s.t), "btn small", () => openTool(s.t.name, s.prefill))));
          cell.append(row);
        }
      }
    });
    td.append(open);
    tr.append(td);
    detail.append(cell);
    body.append(tr, detail);
  });
  t.append(head, body);
  wrap.append(t);
  return wrap;
}

function emptyResult(k) {
  const box = el("div", undefined, "empty");
  const text = el("div");
  text.append(el("b", "No " + words(k) + " yet."), el("p", "Nothing matched. Try fewer filters, or add a record first."));
  box.append(icon("eye"), text);
  return box;
}

function show(box, d, t) {
  box.replaceChildren();
  if (d.error) return box.append(el("p", d.error, "fail"));
  const r = d.result;
  const isRows = (v) => Array.isArray(v) && v.length > 0 && v.every((x) => x && typeof x === "object" && !Array.isArray(x));
  if (t && !t.read_only) box.append(el("p", "Done. The change was made.", "ok"));
  if (r && typeof r === "object" && !Array.isArray(r)) {
    const rest = {};
    for (const [k, v] of Object.entries(r)) {
      if (isRows(v)) {
        const b = el("div", undefined, "result-block"), h = el("h2", sentence(k), "result-title");
        h.append(el("span", v.length + (v.length === 1 ? " record" : " records"), "dim"));
        b.append(h, recordsTable(v, t || { name: "", target: "" }));
        box.append(b);
      } else if (Array.isArray(v) && v.length === 0) {
        box.append(emptyResult(k));
      } else rest[k] = v;
    }
    if (Object.keys(rest).length) {
      box.append(kv(rest));
      const steps = t && t.name ? nextSteps(rest, t) : [];
      if (steps.length) {
        const row = el("div", undefined, "row-actions");
        row.append(el("span", "Next:", "dim small"));
        steps.forEach((s) => row.append(button(toolTitle(s.t), "btn small", () => openTool(s.t.name, s.prefill))));
        box.append(row);
      }
    }
  } else if (isRows(r)) {
    box.append(recordsTable(r, t || { name: "", target: "" }));
  } else {
    box.append(el("pre", typeof r === "string" ? r : JSON.stringify(r, null, 2)));
  }
  const raw = el("details", undefined, "json");
  raw.append(el("summary", "Show the JSON"), el("pre", JSON.stringify(r, null, 2)));
  box.append(raw);
}

// --- forms from a tool's schema ----------------------------------------------------------------------------

let uid = 0;
const STAMP = /T(\[0-9\]|\\d)\{2\}:/;

function enumLabel(name, v) {
  return /status|triage/.test(name) && CODES[v] ? CODES[v] + " (" + v + ")" : String(v);
}

// One input per property of the tool's schema. A property that is not a plain value is typed as JSON.
function field(name, s, required, start) {
  const id = "f" + (++uid), wrap = el("div", undefined, "field");
  const label = el("label", sentence(name));
  if (!required) label.append(" ", el("span", "(optional)", "opt"));
  label.htmlFor = id;
  let input, read, control;
  if (Array.isArray(s.enum)) {
    input = el("select");
    input.append(new Option(required ? "Choose one" : "Any", ""));
    s.enum.forEach((v, i) => input.append(new Option(enumLabel(name, v), String(i))));
    if (start !== undefined) { const i = s.enum.indexOf(start); if (i >= 0) input.value = String(i); }
    read = () => input.value === "" ? undefined : s.enum[Number(input.value)];
  } else if (s.type === "boolean") {
    input = el("select");
    [["Not set", ""], ["yes", "1"], ["no", "0"]].forEach(([t, v]) => input.append(new Option(t, v)));
    if (start !== undefined) input.value = start ? "1" : "0";
    read = () => input.value === "" ? undefined : input.value === "1";
  } else if (s.type === "integer" || s.type === "number") {
    input = el("input");
    input.type = "number";
    input.step = s.type === "integer" ? "1" : "any";
    if (s.minimum !== undefined) input.min = String(s.minimum);
    if (s.maximum !== undefined) input.max = String(s.maximum);
    if (start !== undefined) input.value = String(start);
    read = () => input.value === "" ? undefined : Number(input.value);
  } else if (s.type === "string") {
    input = el(s.maxLength > 300 ? "textarea" : "input");
    if (input.tagName === "TEXTAREA") input.rows = 3;
    if (s.pattern === "^[0-9]{4}-[0-9]{2}-[0-9]{2}$") input.type = "date";
    else if (STAMP.test(s.pattern || "")) input.placeholder = "2026-01-31T09:30:00Z";
    if (/email/.test(name)) input.type = "email";
    if (/phone/.test(name)) input.type = "tel";
    if (s.maxLength) input.maxLength = s.maxLength;
    if (start !== undefined) input.value = String(start);
    read = () => input.value === "" ? undefined : input.value;
  } else if (s.type === "array" && s.items && ["string", "integer", "number"].includes(s.items.type)) {
    input = el("input");
    input.placeholder = "Separate several with commas";
    if (Array.isArray(start)) input.value = start.join(", ");
    read = () => {
      const v = input.value.split(",").map((x) => x.trim()).filter(Boolean);
      if (!v.length) return undefined;
      return s.items.type === "string" ? v : v.map(Number);
    };
  } else {
    input = el("textarea");
    input.rows = 4;
    input.classList.add("mono");
    input.placeholder = s.type === "array" ? "[ ... ] as JSON" : "{ ... } as JSON";
    if (start !== undefined) input.value = JSON.stringify(start, null, 2);
    read = () => {
      if (input.value.trim() === "") return undefined;
      try { return JSON.parse(input.value); } catch (e) { throw new Error(sentence(name) + " is not valid JSON"); }
    };
  }
  input.id = id;
  input.name = name;
  control = input;
  if (STAMP.test(s.pattern || "")) {
    control = el("div", undefined, "with-btn");
    control.append(input, button("Now", "btn small", () => {
      input.value = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
      input.dispatchEvent(new Event("input"));
    }));
  }
  const bad = el("p", "", "bad"), described = [];
  bad.id = id + "-bad";
  described.push(bad.id);
  wrap.append(label);
  wrap.append(control);
  if (s.description) {
    const hint = el("p", s.description, "hint");
    hint.id = id + "-hint";
    described.push(hint.id);
    wrap.append(hint);
  }
  wrap.append(bad);
  input.setAttribute("aria-describedby", described.join(" "));
  if (required) input.setAttribute("aria-required", "true");

  // Checked here first so a person is not asked to confirm something the gateway will refuse anyway.
  const check = () => {
    let v, msg = "";
    try { v = read(); } catch (e) { msg = e.message; }
    if (!msg && v === undefined && required) msg = sentence(name) + " is needed.";
    else if (!msg && typeof v === "string") {
      if (s.minLength && v.length < s.minLength) msg = "At least " + s.minLength + " characters.";
      else if (s.pattern) {
        try { if (!new RegExp(s.pattern).test(v)) msg = STAMP.test(s.pattern) ? "Use a time like 2026-01-31T09:30:00Z, or press Now." : "This does not have the expected form."; } catch (e) { /* the gateway checks it */ }
      }
    } else if (!msg && typeof v === "number") {
      if (Number.isNaN(v)) msg = "This must be a number.";
      else if (s.type === "integer" && !Number.isInteger(v)) msg = "This must be a whole number.";
      else if (s.minimum !== undefined && v < s.minimum) msg = "At least " + s.minimum + ".";
      else if (s.maximum !== undefined && v > s.maximum) msg = "At most " + s.maximum + ".";
    }
    bad.textContent = msg;
    input.setAttribute("aria-invalid", msg ? "true" : "false");
    return msg ? input : null;
  };
  input.addEventListener("input", () => { if (bad.textContent) check(); });
  return { wrap, read, check, input };
}

// Which optional fields a person most likely fills in, best first; the rest wait behind "more fields".
const RANK = [/^(given|family|full)_name$/, /query/, /^status$/, /^sender_phone$|^phone_number$/, /^(text|body|message|comment)$/,
  /^last_seen$|^description$|^age$|^home_city$/, /^(person_uuid|message_id|report_id|layer_id|feature_id|map_id)$/, /^latitude$|^longitude$/,
  /^enabled$|^opacity$/, /^limit$|^url$|^uri$|^record$/];
const rankOf = (k) => { const i = RANK.findIndex((re) => re.test(k)); return i < 0 ? RANK.length : i; };

// Fields of an object schema: the needed ones first, the rest behind "more", objects inside as their own group.
function fields(schema, prefill) {
  prefill = prefill || {};
  const box = el("div"), parts = [], need = schema.required || [], visible = [], later = [];
  const entries = Object.entries(schema.properties || {});
  entries.sort(([a], [b]) => (need.includes(b) - need.includes(a)) || ((b in prefill) - (a in prefill)) || (rankOf(a) - rankOf(b)));
  for (const [name, s] of entries) {
    let node, read, check;
    if (s.type === "object" && Object.keys(s.properties || {}).length) {
      const inner = fields(s, prefill[name]), set = el("fieldset", undefined, "group");
      set.append(el("legend", sentence(name)), inner.box);
      node = set;
      read = () => { const v = inner.read(); return Object.keys(v).length || need.includes(name) ? v : undefined; };
      check = inner.check;
    } else {
      const f = field(name, s, need.includes(name), prefill[name]);
      node = f.wrap; read = f.read; check = f.check;
    }
    parts.push([name, read, check]);
    const keep = need.includes(name) || name in prefill || (visible.length < 4 && rankOf(name) < RANK.length) || visible.length < 2;
    (keep ? visible : later).push(node);
  }
  if (later.length <= 2) { visible.push(...later); later.length = 0; }
  box.append(...visible);
  if (later.length) {
    const more = el("details", undefined, "more");
    more.append(el("summary", later.length + " more fields"), ...later);
    box.append(more);
  }
  if (!entries.length) box.append(el("p", "This tool needs nothing from you.", "dim small"));
  const read = () => {
    const out = {};
    for (const [name, get] of parts) {
      const v = get();
      if (v !== undefined) out[name] = v;
    }
    return out;
  };
  const check = () => {
    let first = null;
    for (const [, , c] of parts) { const bad = c(); if (bad && !first) first = bad; }
    if (first) {
      const d = first.closest("details");
      if (d) d.open = true;
    }
    return first;
  };
  return { box, read, check };
}

function onSubmit(form, btn, run) {
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    btn.disabled = true;
    try { await run(); } finally { btn.disabled = false; }
  });
}

// --- the views ---------------------------------------------------------------------------------------------

let ST = null, WAITING = [], firstRoute = true;

const TASKS = [
  { icon: "person", title: "Find a person", text: "Search everyone reported missing or found, by name, place, age or status.",
    match: [/__search_persons$/, /__list_persons$/, /__list_person_matches$/], also: "missing people relative family look for someone search" },
  { icon: "plus", title: "Report someone missing or found", text: "Add a person, a note from someone who saw them, or a new status.",
    match: [/__create_person$/, /__add_note$/, /__update_person_status$/], also: "new person register found missing note sighting" },
  { icon: "message", title: "Read incoming messages", text: "Text messages that came in from phones in the field, and the alerts sent on.",
    match: [/__list_messages$/, /__receive_sms$/, /__list_incident_alerts$/, /__list_logs$/], also: "sms text inbox phone messages" },
  { icon: "map", title: "See the map", text: "The map's layers, incidents placed on it, and crowd reports near a place.",
    match: [/__list_layers$/, /__list_incidents$/, /__query_crowd_reports$/, /__generate_shareable_link$/], also: "map layers incidents crowd reports where" },
];

function taskTools(task) {
  const out = [];
  for (const re of task.match) {
    const t = ST.tools.find((x) => re.test(x.name) && !out.includes(x));
    if (t) out.push(t);
  }
  return out;
}

function drawHome() {
  const served = ST.served, parts = ST.app.parts || [];
  const decided = ST.app.projects || [];
  const organs = decided.length ? decided.map((o) => o.organ) : [...new Set(parts.flatMap((p) => p.organs))];
  const alive = parts.filter((p) => served.includes(p.target)).flatMap((p) => p.organs);
  const field = ST.app.field ? sentence(ST.app.field.replace(/-/g, " ")) : "";
  $("hero-eyebrow").textContent = field ? field + ", raised from the dead" : "Raised from the dead";
  $("lead").textContent = alive.length
    ? "Kodoku drained " + organs.length + " dead open-source projects, kept the rules worth keeping, rebuilt them as new tested code, "
      + "and serves what came back to life as one app: " + served.length + (served.length === 1 ? " part" : " parts") + " behind one gateway."
    : "No part has come back to life yet. Raise parts and they will appear here.";
  const reads = ST.tools.filter((t) => t.read_only).length;
  const stats = $("stats");
  stats.replaceChildren();
  [[served.length, served.length === 1 ? "part alive" : "parts alive"], [alive.length + " of " + organs.length, "dead projects living again"],
    [ST.tools.length, "tools: " + reads + " read, " + (ST.tools.length - reads) + " change records"],
    [ST.links.length, ST.links.length === 1 ? "link served" : "links served"]].forEach(([n, label]) => {
    const s = el("p", undefined, "stat");
    s.append(el("b", String(n)), el("span", label));
    stats.append(s);
  });
  const graves = $("graves");
  graves.replaceChildren();
  organs.forEach((o) => {
    const part = parts.find((p) => p.organs.includes(o) && served.includes(p.target));
    const refused = parts.find((p) => p.organs.includes(o) && ST.refused[p.target]);
    const dropped = decided.find((d) => d.organ === o && d.fate === "drop");
    const li = el("li", undefined, "grave" + (part ? " alive" : ""));
    li.append(icon(part ? "organ" : "stone"), el("b", project(o)));
    li.append(el("span", part ? "lives on in " + part.target : refused ? "refused: " + ST.refused[refused.target]
      : dropped ? "left in the grave by the Judge: " + String(dropped.reason).split(/(?<=\.) /)[0]
      : "did not pass Burn; still in the jar", "into"));
    if (dropped) li.title = dropped.reason;
    graves.append(li);
  });

  const box = $("tasks");
  box.replaceChildren();
  // The tasks above name crisis tools. For any other field each live part gets a card of its own tools, the ones
  // that only read first, so a raised app from any jar opens with something to do.
  let shown = 0;
  const generic = ST.served.map((target) => ({
    icon: "organ", title: sentence(target.replace(/-/g, " ")), text: "What this part can do. Tools that only read come first.",
    tools: ST.tools.filter((t) => t.target === target).sort((a, b) => Number(b.read_only) - Number(a.read_only)  // reads first, and among them
      || ((a.input_schema || {}).required || []).length - ((b.input_schema || {}).required || []).length).slice(0, 4),  // one click
  }));
  for (const task of TASKS.concat(generic)) {
    if (task.tools && shown) break;
    const tools = task.tools || taskTools(task);
    if (!tools.length) continue;
    shown += 1;
    const card = el("article", undefined, "task"), head = el("div", undefined, "task-head"), ic = el("span", undefined, "task-icon");
    ic.append(icon(task.icon));
    head.append(ic, el("h3", task.title));
    const from = [...new Set(tools.flatMap((t) => origins(t.target)))];
    const actions = el("div", undefined, "task-actions");
    tools.forEach((t, i) => actions.append(link("#/tool/" + t.name, toolTitle(t), i === 0 ? "btn primary small" : "btn small")));
    card.append(head, el("p", task.text), el("p", from.length ? "From " + from.join(", ") : "", "from"), actions);
    box.append(card);
  }
  const ask = el("article", undefined, "task" + (ST.can_ask ? "" : " off")), ah = el("div", undefined, "task-head"), ai = el("span", undefined, "task-icon");
  ai.append(icon("ask"));
  ah.append(ai, el("h3", "Ask the whole app"));
  ask.append(ah);
  if (ST.can_ask) {
    ask.append(el("p", "Ask a question in words. The answer reads every part, and can never change records."));
    const a = el("div", undefined, "task-actions");
    a.append(button("Ask a question", "btn primary small", () => { $("ask-box").scrollIntoView({ block: "center" }); $("question").focus(); }));
    ask.append(a);
  } else {
    ask.append(el("p", "Switched off here. Asking in words calls a model and costs money, so it runs only when the app is started with --ask. Every tool still works."));
  }
  box.append(ask);
  const dec = el("article", undefined, "task"), dh = el("div", undefined, "task-head"), di = el("span", undefined, "task-icon");
  di.append(icon("scale"));
  dh.append(di, el("h3", "Decide on proposals"));
  const da = el("div", undefined, "task-actions");
  da.append(link("#/decisions", WAITING.length ? "Review " + WAITING.length + " waiting" : "Open decisions", WAITING.length ? "btn primary small" : "btn small"));
  dec.append(dh, el("p", WAITING.length
    ? WAITING.length + (WAITING.length === 1 ? " change is" : " changes are") + " waiting for a person to say yes or no."
    : "Nothing is waiting. Changes proposed in the background will wait here for a person."), da);
  box.append(dec);
  $("ask-box").hidden = !ST.can_ask;
}

function rulesByOrigin(rules) {
  const by = {};
  rules.forEach((r) => { const o = originOfRule(r); (by[o] = by[o] || []).push(r); });
  return by;
}

function drawParts() {
  const box = $("parts");
  box.replaceChildren();
  const plan = ST.app.parts || [];
  const targets = [...new Set([...ST.served, ...plan.map((p) => p.target)])];
  targets.sort((a, b) => ST.served.includes(b) - ST.served.includes(a) || a.localeCompare(b));
  if (!targets.length) {
    box.append(emptyNote("organ", "No part has been raised yet.", "Run the pipeline to raise parts; they will appear here."));
    return;
  }
  for (const target of targets) {
    const alive = ST.served.includes(target), about = partAbout(target);
    const tools = ST.tools.filter((t) => t.target === target);
    const reads = tools.filter((t) => t.read_only).length, changes = tools.length - reads;
    const card = el("article", undefined, "organ" + (alive ? "" : " dead") + (ST.refused[target] ? " refused" : "")), head = el("div", undefined, "organ-head");
    head.append(el("span", undefined, "pulse"), el("h2", target));
    const why = ST.refused[target];
    head.append(el("span", alive ? "alive" : why ? "refused" : "not raised", "tag " + (alive ? "status-good" : "status-bad")));
    card.append(head);
    const from = el("p", undefined, "origin-line");
    from.append(el("span", "Raised from ", "dim"));
    about.organs.forEach((o, i) => {
      if (i) from.append(el("span", " + ", "stitch"));
      from.append(el("b", project(o)));
    });
    if (!about.organs.length) from.append(el("span", "an unknown project", "dim"));
    if (!alive) from.firstChild.textContent = "Would come from ";
    card.append(from);
    if (alive) {
      const meter = el("div", undefined, "meter");
      const r = el("span", undefined, "r"), c = el("span", undefined, "c");
      r.style.flexGrow = String(reads); c.style.flexGrow = String(changes);
      meter.setAttribute("role", "img");
      meter.setAttribute("aria-label", reads + " tools read records, " + changes + " change records");
      meter.append(r, c);
      const legend = el("p", undefined, "legend");
      const a = el("span"), b = el("span");
      a.append(el("b", String(reads)), " read records");
      b.append(el("b", String(changes)), " change records");
      legend.append(a, b);
      card.append(meter, legend);
      const by = rulesByOrigin([...new Set(tools.flatMap((t) => t.rules))]);
      const rl = el("p", undefined, "small");
      rl.append(el("span", "Rules it keeps: ", "dim"));
      rl.append(Object.entries(by).map(([o, rs]) => rs.length + " from " + project(o)).join(", ") || "none listed");
      card.append(rl);
    } else {
      card.append(el("p", why ? "Not served: " + why : "In the approved plan, but no raised part passed its checks, so it is not served.", "small dim"));
    }
    if (about.does.length) {
      const d = el("details", undefined, "more"), ul = el("ul", undefined, "does");
      about.does.forEach((x) => ul.append(el("li", x)));
      d.append(el("summary", "What it does, from the plan (" + about.does.length + ")"), ul);
      card.append(d);
    }
    if (alive) {
      const row = el("div", undefined, "row");
      row.append(link("#/tools/" + target, "Open its " + tools.length + " tools", "btn small"));
      card.append(row);
    }
    box.append(card);
  }
}

function emptyNote(ic, title, text) {
  const box = el("div", undefined, "empty"), t = el("div");
  t.append(el("b", title), el("p", text));
  box.append(icon(ic), t);
  return box;
}

function linkPath(from, to, carries) {
  const p = el("div", undefined, "link-path");
  p.append(el("span", from, "node"), el("span", carries || "records", "wire"), el("span", to, "node"));
  return p;
}

function drawLinks() {
  const box = $("links");
  box.replaceChildren();
  const flow = el("div", undefined, "flow");
  ST.links.forEach((ln) => {
    const card = el("article", undefined, "link-card"), out = el("div", undefined, "out"), btn = el("button", "Hand records on", "btn danger"), form = el("form");
    card.append(linkPath(ln.from, ln.to, ln.carries), el("p", ln.plain),
      el("p", "Carries " + ln.carries + (ln.touches_personal_records ? ", which holds people's records" : "") + (ln.mode ? ". Mode: " + ln.mode : "") + "." + (ln.bridge ? " Planned after Burn, between parts that passed, and approved by a person." : "")));
    out.setAttribute("aria-live", "polite");
    form.append(btn);
    onSubmit(form, btn, async () => show(out, await act("api/link", { link: ln.id }), { read_only: false, name: "", target: "" }));
    card.append(form, out);
    flow.append(card);
  });
  if (!ST.links.length) {
    flow.append(emptyNote("link", "No link is served yet.",
      "Each part works on its own today. A link starts working once both of its parts are alive and the hand-off between them passes its check."));
  }
  box.append(flow);
  const refused = ST.links_refused_detail || Object.entries(ST.links_refused || {}).map(([id, reason]) => ({ id, reason }));
  if (refused.length) {
    box.append(el("h2", "Planned, not served (" + refused.length + ")", "sub"));
    const list = el("div", undefined, "flow");
    refused.forEach(({ id, reason: why, from, to, carries, plain }) => {
      const card = el("article", undefined, "link-card refused");
      card.append(from && to ? linkPath(from, to, carries) : el("p", id));
      if (plain) card.append(el("p", plain, "dim"));
      const ul = el("ul", undefined, "does");
      String(why).replace(/^failed its check: /, "").split(/; (?=(?:from|to) target)/).forEach((x) => ul.append(el("li", x)));
      card.append(el("p", "Why it is not served:"), ul);
      list.append(card);
    });
    box.append(list);
  }
}

async function loadProposals() {
  const d = await api("api/proposals");
  WAITING = d.error ? [] : d.waiting;
  const c = $("waiting-count");
  c.hidden = !WAITING.length;
  c.textContent = String(WAITING.length);
  c.setAttribute("aria-label", WAITING.length + " waiting");
  return d;
}

async function drawProposals() {
  const box = $("proposals"), d = await loadProposals();
  box.replaceChildren();
  if (d.error) return box.append(el("p", d.error, "fail"));
  if (!d.waiting.length) {
    box.append(emptyNote("scale", "Nothing is waiting for you.",
      "When background AI proposes a change, it appears here with what it read. It stays undone until a person approves it, and it expires if nobody does."));
  }
  d.waiting.forEach((p) => {
    const card = el("article", undefined, "proposal"), out = el("p", "", "small"), decide = el("div", undefined, "decide");
    const by = field("your_name", { type: "string", maxLength: 100 }, true), note = field("why_if_you_reject_it", { type: "string", maxLength: 1000 }, false);
    const yes = el("button", "Approve and change records", "btn danger"), no = el("button", "Reject");
    no.className = "btn";
    const meta = el("div", undefined, "meta");
    const tool = ST.tools.find((t) => t.name === p.tool);
    meta.append(el("span", "Would run: " + (tool ? toolTitle(tool) + " in " + tool.target : p.tool)), el("span", "Expires " + p.expires));
    card.append(el("h2", tool ? toolTitle(tool) : p.tool), meta, el("p", p.why, "why"));
    const args = el("div", undefined, "result-block");
    args.append(el("h3", "What it would write", "result-title"), kv(p.arguments || {}));
    card.append(args);
    const ev = el("ul", undefined, "evidence");
    (p.evidence || []).forEach((e) => ev.append(el("li", e.tool + " " + JSON.stringify(e.arguments)
      + (e.seen && e.seen !== "all" ? " (the AI saw " + e.seen + ")" : ""))));
    const evBox = el("details", undefined, "json");
    evBox.append(el("summary", "What it rests on (" + (p.evidence || []).length + ")"), ev);
    card.append(evBox, by.wrap, note.wrap);
    out.setAttribute("role", "status");
    const go = async (ok) => {
      if (by.check()) return by.input.focus();
      if (!ok && !note.read()) { note.input.setAttribute("aria-invalid", "true"); note.wrap.querySelector(".bad").textContent = "Say why you reject it."; return note.input.focus(); }
      yes.disabled = no.disabled = true;
      const r = await api("api/decide", { id: p.id, sha: p.sha, yes: ok, by: by.read() || "", note: note.read() || "" });
      out.textContent = r.error || r.status + ": " + r.detail;
      out.className = r.error || r.status === "refused" ? "fail" : "ok";
      if (r.error || r.status === "refused") yes.disabled = no.disabled = false;
      else loadProposals();
    };
    yes.addEventListener("click", () => go(true));
    no.addEventListener("click", () => go(false));
    decide.append(no, yes);
    card.append(decide, out);
    box.append(card);
  });
}

let toolKind = "all", toolPart = "";

function drawTools() {
  const q = $("tool-filter").value.trim().toLowerCase(), box = $("tool-list");
  box.replaceChildren();
  let n = 0;
  const targets = [...new Set(ST.tools.map((t) => t.target))];
  for (const target of targets) {
    if (toolPart && target !== toolPart) continue;
    const rows = ST.tools.filter((t) => t.target === target
      && (toolKind === "all" || (toolKind === "read") === t.read_only)
      && (!q || (toolTitle(t) + " " + t.description + " " + target).toLowerCase().includes(q)));
    if (!rows.length) continue;
    n += rows.length;
    const g = el("section", undefined, "tool-group"), h = el("h2", target);
    h.append(el("span", "from " + origins(target).join(" + "), "dim small"));
    const ul = el("ul", undefined, "tool-rows");
    rows.forEach((t) => {
      const li = el("li"), a = link("#/tool/" + t.name);
      const tag = el("span", undefined, "tag " + (t.read_only ? "read" : "change"));
      tag.append(icon(t.read_only ? "eye" : "pen"), t.read_only ? "reads" : "changes records");
      a.append(el("span", toolTitle(t), "name"), el("span", t.description, "what"), tag);
      li.append(a);
      ul.append(li);
    });
    g.append(h, ul);
    box.append(g);
  }
  $("tool-count").textContent = n + (n === 1 ? " tool" : " tools") + (toolPart ? " in " + toolPart : "") + (q ? " match" : "");
  if (!n) box.append(emptyNote("search", "No tool matches.", "Try other words, or show all kinds."));
}

let prefillNext = null;

function openTool(name, prefill) {
  prefillNext = prefill || null;
  if (location.hash === "#/tool/" + name) route();
  else location.hash = "#/tool/" + name;
}

function drawTool(t, prefill) {
  const crumbs = $("crumbs"), box = $("tool");
  crumbs.replaceChildren();
  [["#/", "Home"], ["#/tools/" + t.target, t.target]].forEach(([h, txt]) => { const li = el("li"); li.append(link(h, txt)); crumbs.append(li); });
  const cur = el("li", toolTitle(t));
  cur.setAttribute("aria-current", "page");
  crumbs.append(cur);
  box.replaceChildren();
  const head = el("div", undefined, "tool-head"), h1 = el("h1", toolTitle(t));
  h1.id = "tool-title";
  h1.tabIndex = -1;
  const tag = el("span", undefined, "tag " + (t.read_only ? "read" : "change"));
  tag.append(icon(t.read_only ? "eye" : "pen"), t.read_only ? "only reads records" : "changes records");
  head.append(h1, tag);
  const from = el("p", undefined, "small dim");
  from.append("Part ", el("b", t.target), ", raised from " + (origins(t.target).join(" + ") || "an unknown project"));
  box.append(head, el("p", t.description, "tool-desc"), from);

  const layout = el("div", undefined, "tool-layout"), card = el("div", undefined, "form-card"), form = el("form");
  const f = fields(t.input_schema, prefill), out = el("div", undefined, "results");
  form.noValidate = true;
  out.setAttribute("aria-live", "polite");
  const hold = el("div", undefined, "result-empty"), hi = el("div");
  hi.append(icon(t.read_only ? "eye" : "pen"), el("p", t.read_only ? "Results appear here." : "The outcome appears here after you confirm."));
  hold.append(hi);
  out.append(hold);
  const btn = el("button", t.read_only ? "Show" : "Continue", t.read_only ? "btn primary" : "btn danger");
  form.append(f.box, btn);
  if (!t.read_only) form.append(el("p", "Nothing changes yet. Next you will see exactly what will be changed and can say no.", "form-note"));
  card.append(form);
  onSubmit(form, btn, async () => {
    const bad = f.check();
    if (bad) { bad.focus(); return; }
    let args;
    try { args = f.read(); } catch (e) { return show(out, { error: e.message }); }
    out.replaceChildren(el("p", t.read_only ? "Reading..." : "Asking the gateway...", "busy"));
    show(out, await act("api/call", { name: t.name, arguments: args }), t);
  });
  layout.append(card, out);
  box.append(layout);

  const by = rulesByOrigin(t.rules), rules = el("section", undefined, "rules");
  rules.append(el("h2", "The rules it came from"));
  if (!t.rules.length) rules.append(el("p", "No rule is listed for this tool.", "dim small"));
  Object.entries(by).forEach(([o, rs]) => {
    const line = el("div", undefined, "rule-line"), chips = el("span", undefined, "chips");
    rs.forEach((r) => chips.append(el("span", r, "chip")));
    line.append(el("b", project(o)), chips);
    rules.append(line);
  });
  box.append(rules);
  if (t.read_only && /__(list|search)_/.test(t.name) && !(t.input_schema.required || []).length) form.requestSubmit();
}

// --- routing -----------------------------------------------------------------------------------------------

const VIEW_TITLE = { home: "Home", parts: "Parts", links: "How the parts work together", decisions: "Decisions", tools: "All tools" };

function route() {
  if (!ST) return;
  const [view, arg] = location.hash.replace(/^#\/?/, "").split("/");
  let name = VIEW_TITLE[view] ? view : view === "tool" ? "tool" : "home";
  let t = null;
  if (name === "tool") {
    t = ST.tools.find((x) => x.name === arg);
    if (!t) name = "tools";
  }
  document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== "view-" + name; });
  document.querySelectorAll(".side a").forEach((a) => {
    const on = a.dataset.route === (name === "tool" ? "tools" : name);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  let heading;
  if (name === "tool") {
    drawTool(t, prefillNext);
    prefillNext = null;
    document.title = toolTitle(t) + " | Kodoku";
    heading = $("tool-title");
  } else {
    if (name === "parts") drawParts();
    if (name === "links") drawLinks();
    if (name === "decisions") drawProposals();
    if (name === "tools") {
      toolPart = view === "tools" && arg && ST.tools.some((x) => x.target === arg) ? arg : "";
      drawTools();
    }
    if (name === "home") drawHome();
    document.title = (name === "home" ? "Kodoku" : VIEW_TITLE[name] + " | Kodoku");
    heading = document.querySelector("#view-" + name + " h1");
  }
  window.scrollTo(0, 0);
  if (!firstRoute && heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
  firstRoute = false;
}

// --- the command palette -----------------------------------------------------------------------------------

let paletteItems = [], active = 0;

function catalogue() {
  const items = [];
  TASKS.forEach((task) => {
    const tools = taskTools(task);
    if (tools.length) items.push({ group: "Tasks", icon: task.icon, title: task.title, sub: task.text, also: task.also, boost: 30, go: () => openTool(tools[0].name) });
  });
  if (ST.can_ask) items.push({ group: "Tasks", icon: "ask", title: "Ask the whole app", sub: "A question in words", also: "question ai", boost: 25,
    go: () => { location.hash = "#/"; setTimeout(() => $("question").focus(), 0); } });
  items.push({ group: "Tasks", icon: "scale", title: "Decide on proposals", sub: WAITING.length + " waiting", also: "approve reject review queue", boost: 25, go: () => { location.hash = "#/decisions"; } });
  [["home", "Home", "#/"], ["organ", "The revived parts", "#/parts"], ["link", "How the parts work together", "#/links"], ["list", "All tools", "#/tools"]]
    .forEach(([ic, title, h]) => items.push({ group: "Go to", icon: ic, title, sub: "", also: "", boost: 10, go: () => { location.hash = h; } }));
  ST.tools.forEach((t) => items.push({ group: "Tools", icon: t.read_only ? "eye" : "pen", title: toolTitle(t),
    sub: t.target + ", " + (t.read_only ? "reads" : "changes records") + ". " + t.description, also: origins(t.target).join(" ") + " " + t.target, boost: 0,
    go: () => openTool(t.name) }));
  return items;
}

function score(item, q) {
  if (!q) return item.boost >= 10 ? item.boost : -1;
  const title = item.title.toLowerCase(), hay = (title + " " + item.also + " " + item.sub).toLowerCase();
  let s = -1;
  if (title.startsWith(q)) s = 100;
  else if (title.split(/\s+/).some((w) => w.startsWith(q))) s = 80;
  else if (title.includes(q)) s = 65;
  else if (q.split(/\s+/).every((w) => hay.includes(w))) s = 45;
  else {
    let i = 0, gaps = 0;
    for (const ch of title) { if (ch === q[i]) i++; else if (i) gaps++; if (i === q.length) break; }
    if (i === q.length && q.length > 2) s = Math.max(1, 25 - gaps);
  }
  return s < 0 ? s : s + item.boost;
}

function drawPalette() {
  const q = $("palette-q").value.trim().toLowerCase(), list = $("palette-list");
  const all = catalogue();
  paletteItems = all.map((it) => ({ it, s: score(it, q) })).filter((x) => x.s >= 0)
    .sort((a, b) => b.s - a.s).slice(0, 40).map((x) => x.it);
  if (!q) paletteItems.sort((a, b) => ["Tasks", "Go to"].indexOf(a.group) - ["Tasks", "Go to"].indexOf(b.group));
  list.replaceChildren();
  active = 0;
  let group = null;
  paletteItems.forEach((it, i) => {
    if (!q && it.group !== group) {
      group = it.group;
      const g = el("li", group, "p-group");
      g.setAttribute("role", "presentation");
      list.append(g);
    }
    const li = el("li"), ic = el("span", undefined, "p-icon"), txt = el("span");
    li.id = "pal-" + i;
    li.setAttribute("role", "option");
    ic.append(icon(it.icon));
    txt.append(el("span", it.title, "p-title"));
    if (it.sub) txt.append(el("span", it.sub, "p-sub"));
    li.append(ic, txt, el("span", q ? it.group : "", "p-sub"));
    li.addEventListener("click", () => choose(i));
    li.addEventListener("mousemove", () => setActive(i));
    list.append(li);
  });
  if (!paletteItems.length) {
    const none = el("li", "Nothing matches. Try a word like person, message or map.", "p-none");
    none.setAttribute("role", "presentation");
    list.append(none);
  }
  setActive(0);
}

function setActive(i) {
  const opts = $("palette-list").querySelectorAll("[role=option]");
  if (!opts.length) { $("palette-q").removeAttribute("aria-activedescendant"); return; }
  active = (i + opts.length) % opts.length;
  opts.forEach((o, j) => o.setAttribute("aria-selected", String(j === active)));
  $("palette-q").setAttribute("aria-activedescendant", opts[active].id);
  opts[active].scrollIntoView({ block: "nearest" });
}

function choose(i) {
  const it = paletteItems[i];
  if (!it) return;
  $("palette").close();
  it.go();
}

function openPalette() {
  if (!ST || $("confirm").open) return;
  const p = $("palette");
  if (p.open) { p.close(); return; }
  $("palette-q").value = "";
  drawPalette();
  p.showModal();
  $("palette-q").focus();
}

// --- starting up -------------------------------------------------------------------------------------------

function setTheme(t) {
  document.documentElement.dataset.theme = t;
  try { localStorage.setItem("kodoku-theme", t); } catch (e) { /* not stored; fine */ }
  const b = $("theme"), use = b.querySelector("use");
  b.setAttribute("aria-label", t === "dark" ? "Switch to light theme" : "Switch to dark theme");
  use.setAttribute("href", t === "dark" ? "#i-sun" : "#i-moon");
}

async function load() {
  const st = await api("api/state");
  if (!$("login").hidden && st.error) return;
  $("login").hidden = true;
  $("app").hidden = false;
  $("open-palette").hidden = false;
  if (st.error) { $("warning").textContent = st.error; return; }
  ST = st;
  $("field").textContent = st.app.field ? sentence(st.app.field.replace(/-/g, " ")) : "";
  $("warning").textContent = st.audit === "ok" ? "" : "Changes are switched off: " + st.audit;
  await loadProposals();
  route();
}

function start() {
  setTheme(document.documentElement.dataset.theme === "light" ? "light" : "dark");
  $("theme").addEventListener("click", () => setTheme(document.documentElement.dataset.theme === "light" ? "dark" : "light"));
  $("open-palette").addEventListener("click", openPalette);
  window.addEventListener("hashchange", route);
  document.addEventListener("keydown", (ev) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
    if ((ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === "k") { ev.preventDefault(); openPalette(); }
    else if (ev.key === "/" && !typing && !document.querySelector("dialog[open]")) { ev.preventDefault(); openPalette(); }
  });
  $("palette-q").addEventListener("input", drawPalette);
  $("palette-q").addEventListener("keydown", (ev) => {
    if (ev.key === "ArrowDown") { ev.preventDefault(); setActive(active + 1); }
    else if (ev.key === "ArrowUp") { ev.preventDefault(); setActive(active - 1); }
    else if (ev.key === "Enter") { ev.preventDefault(); choose(active); }
  });
  $("palette").addEventListener("click", (ev) => { if (ev.target === $("palette")) $("palette").close(); });
  $("tool-filter").addEventListener("input", drawTools);
  document.querySelectorAll(".seg button").forEach((b) => b.addEventListener("click", () => {
    toolKind = b.dataset.kind;
    document.querySelectorAll(".seg button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    drawTools();
  }));

  $("login").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const d = await api("api/login", { password: $("password").value });
    $("login-error").textContent = d.error || "";
    if (!d.error) { $("password").value = ""; $("login").hidden = true; load(); }
  });

  onSubmit($("ask"), $("ask").querySelector("button"), async () => {
    const box = $("answer");
    box.replaceChildren(el("p", "Reading the app. This can take a while...", "busy"));
    const d = await api("api/ask", { question: $("question").value });
    box.replaceChildren(d.error ? el("p", d.error, "fail") : el("pre", d.answer),
      el("p", d.used ? "Read through: " + d.used.join(", ") : "", "dim small"));
  });

  load();
}

if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
else start();

"use strict";

const $ = (id) => document.getElementById(id);

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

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
  $("password").focus();
}

// The exact text the server asks about, shown in full. Closing the box in any way means no.
function confirmBox(text) {
  return new Promise((done) => {
    const box = $("confirm");
    let answer = false;
    $("confirm-text").textContent = text;
    $("confirm-yes").onclick = () => { answer = true; box.close(); };
    $("confirm-no").onclick = () => box.close();
    box.onclose = () => done(answer);
    box.showModal();
  });
}

async function act(path, body) {
  let d = await api(path, body);
  while (d.confirm) {
    if (!(await confirmBox(d.confirm))) return { error: "Nothing was changed." };
    d = await api(path, { ...body, confirmed: d.confirm });
  }
  return d;
}

function table(rows) {
  const keys = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  const t = el("table"), head = el("tr"), wrap = el("div", undefined, "table");
  keys.forEach((k) => head.append(el("th", k)));
  t.append(head);
  rows.forEach((r) => {
    const tr = el("tr");
    keys.forEach((k) => tr.append(el("td", r[k] === undefined ? "" :
      typeof r[k] === "object" ? JSON.stringify(r[k]) : String(r[k]))));
    t.append(tr);
  });
  wrap.append(t);
  return wrap;
}

function show(box, d) {
  box.replaceChildren();
  if (d.error) return box.append(el("p", d.error, "error"));
  const isRows = (v) => Array.isArray(v) && v.length > 0 && v.every((x) => x && typeof x === "object" && !Array.isArray(x));
  const r = d.result;
  if (r && typeof r === "object" && !Array.isArray(r)) {
    const rest = {};
    for (const [k, v] of Object.entries(r)) {
      if (isRows(v)) box.append(el("p", k + " (" + v.length + ")", "note"), table(v));
      else if (Array.isArray(v) && v.length === 0) box.append(el("p", k + ": none", "note"));
      else rest[k] = v;
    }
    if (Object.keys(rest).length) box.append(el("pre", JSON.stringify(rest, null, 2)));
  } else {
    box.append(el("pre", typeof r === "string" ? r : JSON.stringify(r, null, 2)));
  }
}

let fieldCount = 0;

// One input per property of the tool's schema. A property that is not a plain value is typed as JSON.
function field(name, s, required) {
  const id = "f" + (++fieldCount);
  const wrap = el("div"), label = el("label", name.replace(/_/g, " ") + (required ? " (required)" : ""));
  label.htmlFor = id;
  let input, read;
  if (Array.isArray(s.enum)) {
    input = el("select");
    input.append(new Option("", ""));
    s.enum.forEach((v, i) => input.append(new Option(String(v), String(i))));
    read = () => input.value === "" ? undefined : s.enum[Number(input.value)];
  } else if (s.type === "boolean") {
    input = el("select");
    [["", ""], ["yes", "1"], ["no", "0"]].forEach(([t, v]) => input.append(new Option(t, v)));
    read = () => input.value === "" ? undefined : input.value === "1";
  } else if (s.type === "integer" || s.type === "number") {
    input = el("input");
    input.type = "number";
    input.step = s.type === "integer" ? "1" : "any";
    read = () => input.value === "" ? undefined : Number(input.value);
  } else if (s.type === "string") {
    input = el(s.maxLength > 300 ? "textarea" : "input");
    if (s.pattern && s.pattern.includes("T(?:") || (s.pattern || "").includes("T[0-9]")) input.placeholder = "2026-01-31T09:30:00Z";
    read = () => input.value === "" ? undefined : input.value;
  } else {
    input = el("textarea");
    input.placeholder = "JSON";
    read = () => {
      if (input.value.trim() === "") return undefined;
      try { return JSON.parse(input.value); } catch (e) { throw new Error(name + " is not valid JSON"); }
    };
  }
  input.id = id;
  wrap.append(label);
  if (s.description) wrap.append(el("p", s.description, "note"));
  wrap.append(input);
  return { wrap, read };
}

// Fields of an object schema, with objects inside it shown as their own fields (a link's record, for example).
function fields(schema) {
  const box = el("div"), parts = [], need = schema.required || [];
  for (const [name, s] of Object.entries(schema.properties || {})) {
    if (s.type === "object" && Object.keys(s.properties || {}).length) {
      const inner = fields(s);
      box.append(el("p", name.replace(/_/g, " "), "note"), inner.box);
      parts.push([name, () => { const v = inner.read(); return Object.keys(v).length || need.includes(name) ? v : undefined; }]);
    } else {
      const f = field(name, s, need.includes(name));
      box.append(f.wrap);
      parts.push([name, f.read]);
    }
  }
  const read = () => {
    const out = {};
    for (const [name, get] of parts) {
      const v = get();
      if (v !== undefined) out[name] = v;
    }
    return out;
  };
  return { box, read };
}

function onSubmit(form, button, run) {
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    button.disabled = true;
    try { await run(); } finally { button.disabled = false; }
  });
}

function toolForm(t) {
  const d = el("details"), s = el("summary", t.name.split("__").slice(1).join("__").replace(/_/g, " "));
  s.append(el("span", t.read_only ? "reads" : "changes records", t.read_only ? "tag" : "tag changes"));
  const form = el("form"), f = fields(t.input_schema), out = el("div");
  form.noValidate = true;
  out.setAttribute("aria-live", "polite");
  const button = el("button", t.read_only ? "Show" : "Continue");
  form.append(el("p", t.description, "note"), f.box, button,
    el("p", "Rules it came from: " + (t.rules.join(", ") || "none"), "note"), out);
  onSubmit(form, button, async () => {
    let args;
    try { args = f.read(); } catch (e) { return show(out, { error: e.message }); }
    show(out, await act("/api/call", { name: t.name, arguments: args }));
  });
  d.append(s, form);
  return d;
}

function drawParts(st) {
  const box = $("parts");
  box.replaceChildren();
  st.served.forEach((target) => {
    const about = st.app.parts.find((p) => p.target === target);
    const card = el("div", undefined, "card");
    card.append(el("h3", target));
    if (about) card.append(el("p", "Raised from: " + about.organs.join(" + "), "from"));
    st.tools.filter((t) => t.target === target).forEach((t) => card.append(toolForm(t)));
    box.append(card);
  });
  if (!st.served.length) box.append(el("p", "No part has been raised yet.", "note"));
  Object.entries(st.refused).forEach(([t, why]) => box.append(el("p", "Not served: " + t + " (" + why + ")", "note")));
}

function drawLinks(st) {
  const box = $("links");
  box.replaceChildren();
  st.links.forEach((ln) => {
    const card = el("div", undefined, "card"), out = el("div"), button = el("button", "Hand records on"), form = el("form");
    card.append(el("h3", ln.from + " → " + ln.to), el("p", ln.plain, "note"),
      el("p", "Carries: " + ln.carries + (ln.touches_personal_records ? " (people's records)" : ""), "from"));
    out.setAttribute("aria-live", "polite");
    form.append(button);
    onSubmit(form, button, async () => show(out, await act("/api/link", { link: ln.id })));
    card.append(form, out);
    box.append(card);
  });
  if (!st.links.length) box.append(el("p", "No link is served.", "note"));
  Object.entries(st.links_refused).forEach(([t, why]) => box.append(el("p", "Not served: " + t + " (" + why + ")", "note")));
}

async function drawProposals() {
  const box = $("proposals"), d = await api("/api/proposals");
  box.replaceChildren();
  if (d.error) return box.append(el("p", d.error, "error"));
  if (!d.waiting.length) box.append(el("p", "Nothing is waiting.", "note"));
  d.waiting.forEach((p) => {
    const card = el("div", undefined, "card"), out = el("p", "", "note"), row = el("div", undefined, "row");
    const by = field("your name", { type: "string" }, true), note = field("why, if you say no", { type: "string" }, false);
    const yes = el("button", "Approve", "danger"), no = el("button", "Reject");
    card.append(el("h3", p.tool), el("p", p.why, "note"), el("pre", JSON.stringify(p.arguments, null, 2)),
      el("p", "Rests on: " + p.evidence.map((e) => e.tool + " " + JSON.stringify(e.arguments)
        + (e.seen && e.seen !== "all" ? " (the AI saw " + e.seen + ")" : "")).join("; "), "note"),
      el("p", "Expires " + p.expires, "note"), by.wrap, note.wrap);
    out.setAttribute("role", "status");
    const decide = async (ok) => {
      yes.disabled = no.disabled = true;
      const r = await api("/api/decide", { id: p.id, sha: p.sha, yes: ok, by: by.read() || "", note: note.read() || "" });
      out.textContent = r.error || r.status + ": " + r.detail;
      if (r.error || r.status === "refused") yes.disabled = no.disabled = false;
    };
    yes.addEventListener("click", () => decide(true));
    no.addEventListener("click", () => decide(false));
    row.append(no, yes);
    card.append(row, out);
    box.append(card);
  });
}

async function load() {
  const st = await api("/api/state");
  if (!$("login").hidden && st.error) return;
  $("login").hidden = true;
  $("app").hidden = false;
  if (st.error) { $("warning").textContent = st.error; return; }
  const organs = st.app.parts.filter((p) => st.served.includes(p.target)).flatMap((p) => p.organs);
  if (organs.length) $("lead").textContent = "One living app, made from " + organs.length + " dead ones: " + organs.join(", ") + ".";
  $("warning").textContent = st.audit === "ok" ? "" : "Changes are switched off: " + st.audit;
  $("ask-box").hidden = !st.can_ask;
  drawParts(st);
  drawLinks(st);
  await drawProposals();
}

$("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const d = await api("/api/login", { password: $("password").value });
  $("login-error").textContent = d.error || "";
  if (!d.error) { $("password").value = ""; $("login").hidden = true; load(); }
});

onSubmit($("ask"), $("ask").querySelector("button"), async () => {
  const box = $("answer");
  box.replaceChildren(el("p", "Reading the app...", "note"));
  const d = await api("/api/ask", { question: $("question").value });
  box.replaceChildren(d.error ? el("p", d.error, "error") : el("pre", d.answer),
    el("p", d.used ? "Read through: " + d.used.join(", ") : "", "note"));
});

load();

// Kodoku's front door. Text from the server is only ever set as text.
"use strict";

const $ = (id) => document.getElementById(id);
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
const NAMES = {
  personfinder: "Google Person Finder", "ushahidi-v2": "Ushahidi v2", smssync: "SMSSync", crisismap: "Google Crisis Map",
  swiftriver: "SwiftRiver", aidr: "AIDR", vesuvius: "Sahana Vesuvius",
  rietveld: "Rietveld", critic: "Critic", mainline: "Gitorious",
};
const projectName = (id) => NAMES[id] || id;
const titleOf = (field) => String(field || "app").replace(/-/g, " ").replace(/^./, (c) => c.toUpperCase());

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json", "X-Kodoku": "1" }, body: JSON.stringify(body),
  };
  try {
    const r = await fetch(path, opt);
    return await r.json();
  } catch (e) {
    return { error: "the server could not be reached" };
  }
}

let HUB = null, WATCH = null;

function drawGallery() {
  const box = $("gallery");
  box.replaceChildren();
  if (!HUB.apps.length) {
    box.append(el("p", "No app has been raised here yet.", "dim"));
    return;
  }
  for (const a of HUB.apps) {
    const card = el("article", undefined, "card app-card");
    card.append(el("h3", titleOf(a.field)));
    const alive = a.projects.filter((p) => p.fate !== "drop" && a.parts.includes(p.into || p.organ)).length;
    card.append(el("p", a.parts.length + (a.parts.length === 1 ? " part" : " parts") + " alive, raised from " + alive + " of " + a.projects.length
      + " dead projects; " + a.links_joined + (a.links_joined === 1 ? " link" : " links") + " working", "meta"));
    const ul = el("ul", undefined, "graves");
    for (const p of a.projects) {
      const li = el("li");
      const part = p.into || p.organ;
      const state = p.fate === "drop" ? ["dropped by the Judge", "dropped"]
        : a.parts.includes(part) ? ["lives on in " + part, "alive"] : ["did not pass Burn", "dead"];
      li.append(el("b", projectName(p.organ)), el("span", state[0], "tag " + state[1]));
      if (/^https:\/\//.test(p.repo || "")) {
        const link = el("a", p.repo.replace(/^https:\/\//, ""));
        link.href = p.repo;
        link.rel = "noopener";
        link.target = "_blank";
        li.append(link);
      }
      ul.append(li);
    }
    card.append(ul);
    const row = el("div", undefined, "row");
    const use = el("button", "Use it here", "btn primary small");
    use.type = "button";
    use.addEventListener("click", () => openApp(a));
    const full = el("a", "Open full page", "btn small");
    full.href = "/apps/" + a.name + "/";
    row.append(use, full);
    card.append(row);
    box.append(card);
  }
}

function openApp(a) {
  $("viewer").hidden = false;
  $("viewer-title").textContent = titleOf(a.field);
  $("viewer-open").href = "/apps/" + a.name + "/";
  $("frame").src = "/apps/" + a.name + "/";
  $("viewer").scrollIntoView({ block: "start" });
}

function drawBuild(b) {
  const box = $("build");
  box.hidden = false;
  box.replaceChildren();
  box.append(el("h3", "Building: " + titleOf(b.field)));
  box.append(el("p", "Started " + b.started.replace("T", " ").replace("+00:00", " UTC") + ". Spent " + b.spent + " of "
    + b.cap + " " + b.unit + ".", "dim"));
  const done = new Set(b.done.map((d) => d.stage));
  const ol = el("ol", undefined, "stages");
  for (const s of HUB.stages) {
    const li = el("li");
    let mark = "·", cls = "st";
    if (done.has(s.name)) { mark = "✓"; cls = "st done"; }
    else if (s.name === b.stage && b.state === "failed") { mark = "✗"; cls = "st failed"; }
    else if (s.name === b.stage && b.state !== "done") { mark = "→"; cls = "st now"; }
    li.append(el("span", mark, cls), el("b", s.name), el("span", s.what, "dim"));
    ol.append(li);
  }
  box.append(ol);
  if (b.state === "failed") box.append(el("p", "Stopped: " + b.problem, "msg bad"));
  if (b.state === "done") {
    box.append(el("p", "Done. The new app is in the gallery above.", "msg"));
    load();
  }
  if (b.state === "waiting") {
    const what = b.waiting === "approve-plan" ? "the fusion plan (judge/plan.md in the run folder)" : "the bridges between the parts that passed";
    box.append(el("p", "Waiting for a person to approve " + what + ".", "msg"));
    const f = el("form", undefined, "form");
    const l1 = el("label", "Your name"), by = el("input"); by.id = "by"; l1.htmlFor = "by"; by.maxLength = 100;
    const l2 = el("label", "Access code"), code = el("input"); code.id = "code2"; l2.htmlFor = "code2"; code.type = "password";
    const go = el("button", "Approve and go on", "btn primary"); go.type = "submit";
    const msg = el("span", "", "msg"); msg.setAttribute("role", "status");
    const row = el("div", undefined, "row"); row.append(go, msg);
    f.append(l1, by, l2, code, row);
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      go.disabled = true;
      const r = await api("/api/build/approve", { id: b.id, by: by.value, code: code.value });
      go.disabled = false;
      if (r.error) { msg.textContent = r.error; msg.className = "msg bad"; return; }
      watch(b.id);
    });
    box.append(f);
  }
  if (b.log && b.log.length) {
    const d = el("details");
    d.append(el("summary", "What the stages printed (" + b.log.length + " lines)"), el("pre", b.log.join("\n"), "log"));
    box.append(d);
  }
}

function watch(id) {
  clearTimeout(WATCH);
  const tick = async () => {
    const b = await api("/api/builds/" + encodeURIComponent(id));
    if (b.error) return;
    drawBuild(b);
    if (b.state === "running") WATCH = setTimeout(tick, 5000);
  };
  tick();
}

async function load() {
  HUB = await api("/api/hub");
  if (HUB.error) {
    $("gallery").replaceChildren(el("p", HUB.error, "msg bad"));
    return;
  }
  $("demo-note").hidden = !HUB.public_demo;
  $("builds-off").hidden = HUB.builds;
  drawGallery();
  const live = (HUB.build_list || []).find((b) => b.state === "running" || b.state === "waiting");
  if (live && !WATCH) watch(live.id);
}

document.addEventListener("DOMContentLoaded", () => {
  $("viewer-close").addEventListener("click", () => { $("viewer").hidden = true; $("frame").removeAttribute("src"); });
  $("build-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const msg = $("build-msg"), links = $("links").value.split(/\s+/).filter(Boolean);
    msg.className = "msg";
    const bad = links.filter((x) => !/^https:\/\/[^\s/@]+\.[^\s/@]+\/[^\s?#]+$/.test(x));
    if (links.length < 2 || links.length > 8) { msg.textContent = "Give 2 to 8 links, one per line."; msg.className = "msg bad"; return; }
    if (bad.length) { msg.textContent = "Not a plain https link to a repository: " + bad[0]; msg.className = "msg bad"; return; }
    if (!HUB.builds) { msg.textContent = "The links look right. Building is off on this server; see the note above."; return; }
    $("build-go").disabled = true;
    msg.textContent = "Starting.";
    const r = await api("/api/build", { field: $("field").value, links, code: $("code").value });
    $("build-go").disabled = false;
    if (r.error) { msg.textContent = r.error; msg.className = "msg bad"; return; }
    msg.textContent = "Started. It runs for a while; you can leave this page and come back.";
    watch(r.id);
  });
  load();
});

import { toast } from "/vendor/ui-sdk.js";

const AGENTS = ["claude", "codex", "cursor", "pi"];
const STORE_ORDER = ["agents", "claude", "codex", "cursor", "pi", "pi-agent", "gemini"];
const STORE_ABBR = {agents:"A",claude:"C",codex:"X",cursor:"U",pi:"P","pi-agent":"P",gemini:"G"};
const STORE_LABEL = {agents:"~/.agents",claude:"Claude",codex:"Codex",cursor:"Cursor",pi:"pi","pi-agent":"pi agent",gemini:"Gemini"};
const CATEGORY_RULES = [
  ["Security", /owasp|cis |nist|security|threat|vulnerab|cve|incident|forensic|siem|soc ?2|hipaa|pci|iso 27001|iam|zero trust|firewall|sbom|secrets|alert|detection|containment|privileged|rbac|access review|sast|dast|patch|scanner|prompt injection|segmentation|dns/i],
  ["Design & UI", /design|ui\b|interface|frontend|visual|typograph|brand|figma|landing|website|redesign|shadcn|sonner|mobile|accessib|brutalist|minimalist|taste|copywriting|cro\b|seo/i],
  ["Ship & Review", /\bpr\b|pull request|review|babysit|modernize|take over|takeover|deploy|vercel|netlify|cloudflare|branch|ci\b/i],
  ["Workflow", /plan|debug|tdd|test|brainstorm|grill|skill|agent|orchestrat|worktree|verification|issue|prd|triage|linear|autoresearch|codebase|domain|graph/i],
  ["Personal", /life|goal|resume|research|resource|knowledge/i],
];
const defaults = {range:"0",kind:"all",agent:"all",lbMode:"kind",sort:"uses",dir:-1,cat:"all",store:"any",status:"any"};
const allowed = {
  range:["0", "30", "90", "365"], kind:["all", "called", "activated"], agent:["all", ...AGENTS],
  lbMode:["kind", "agent"], sort:["name", "uses", "last"], dir:[1, -1],
  cat:["all", "Motion", ...CATEGORY_RULES.map(([name]) => name), "Tools", "Removed"],
  store:["any", ...STORE_ORDER], status:["any", "used", "unused", "removed"],
};
const PAGE = 60, DAY = 86_400_000, WEEK = 7 * DAY;
const USAGE_OFF = "Usage history is disabled.";
const $ = s => document.querySelector(s);
const escapes = {"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"};
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => escapes[c]);
const color = id => `var(--${id === "agents" ? "canonical" : id})`;
const empty = message => `<div class="empty">${esc(message)}</div>`;
const tipTrigger = (payload, inner) => `<ui-tooltip-trigger for="tip" payload="${esc(payload)}">${inner}</ui-tooltip-trigger>`;
const state = {...defaults, q:"", limit:PAGE};
let D, skills, storeCounts, today, now, rangeCounts;
let loading = false, syncing = false;

/* ---------- preferences */
function loadSettings(){
  let theme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  try {
    localStorage.removeItem("atlas-seen");
    const savedTheme = localStorage.getItem("atlas-theme");
    if(savedTheme === "light" || savedTheme === "dark") theme = savedTheme;
    else if(savedTheme !== null) localStorage.removeItem("atlas-theme");
    const stored = JSON.parse(localStorage.getItem("atlas") || "null");
    if(stored){
      for(const [key, values] of Object.entries(allowed)){
        const value = key === "store" && stored[key] === "canonical" ? "agents" : stored[key];
        if(values.includes(value)) state[key] = value;
      }
    }
  } catch { /* Preferences are optional when storage is blocked or invalid. */ }
  setTheme(theme);
  save();
}
function save(){
  const settings = Object.fromEntries(Object.keys(defaults).map(key => [key, state[key]]));
  try { localStorage.setItem("atlas", JSON.stringify(settings)); } catch { /* Storage may be blocked. */ }
}
function setTheme(theme){
  document.documentElement.dataset.theme = theme;
  $("#theme").setAttribute("aria-pressed", String(theme === "dark"));
}
function toggleTheme(){
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  setTheme(theme);
  try { localStorage.setItem("atlas-theme", theme); } catch { /* Storage may be blocked. */ }
}

/* ---------- data */
async function fetchData(){
  const response = await fetch("/api/data", {
    headers:{"X-Skill-Atlas":"1"}, mode:"same-origin", cache:"no-store", redirect:"error",
  });
  if(!response.ok) throw new Error("Could not load snapshot");
  return response.json();
}
function categoryFor(skill){
  if(!skill.stores.length) return "Removed";
  if(/animat|motion|gesture|choreograph|interrupt|layout-shift/i.test(skill.name)) return "Motion";
  const text = `${skill.name} ${skill.description}`;
  return CATEGORY_RULES.find(([, rule]) => rule.test(text))?.[0] ?? "Tools";
}
function setData(snapshot){
  now = Date.now();
  today = Math.floor(now / DAY) * DAY;
  const thisWeek = weekStart(today);
  storeCounts = new Map();
  for(const [id, skill] of snapshot.skills.entries()){
    Object.assign(skill, {id, category:categoryFor(skill), events:[], last:null, weeks:new Map()});
    for(const store of skill.stores) storeCounts.set(store, (storeCounts.get(store) || 0) + 1);
  }
  skills = new Map(snapshot.skills.map(skill => [skill.name, skill]));
  if(snapshot.usage_enabled){
    snapshot.uses = snapshot.uses.filter(use => {
      const skill = skills.get(use.skill);
      if(!skill || !AGENTS.includes(use.agent) || (use.kind !== "manual" && use.kind !== "automatic")) return false;
      use.project = typeof use.project === "string" && /^Project [1-9]\d*(?![\s\S])/.test(use.project) ? use.project : "Unknown";
      use.day = use.date ? Date.parse(use.date) : NaN;
      skill.events.push(use);
      if(Number.isFinite(use.day)){
        if(skill.last === null || use.day > skill.last) skill.last = use.day;
        const week = weekStart(use.day);
        if(week >= thisWeek - 11 * WEEK && week <= thisWeek){
          skill.weeks.set(week, (skill.weeks.get(week) || 0) + 1);
        }
      }
      return true;
    });
  } else {
    snapshot.uses = [];
  }
  D = snapshot;
}
function newUseCount(before, after){
  // Date-only records can be identical across sessions. Count matches with multiplicity.
  // Project numbers are snapshot-local and can change between scans.
  const key = u => JSON.stringify([u.skill, u.agent, u.date, u.kind]);
  const previous = new Map();
  let added = 0;
  for(const use of before){
    const id = key(use);
    previous.set(id, (previous.get(id) || 0) + 1);
  }
  for(const use of after){
    const id = key(use), left = previous.get(id);
    if(left) previous.set(id, left - 1);
    else added++;
  }
  return added;
}

/* ---------- helpers */
const rangeStart = () => today - (Number(state.range) - 1) * DAY;
function uses(){
  const cut = state.range !== "0" ? rangeStart() : null;
  if(cut === null && state.kind === "all" && state.agent === "all") return D.uses;
  return D.uses.filter(u => (cut === null || u.day >= cut)
    && (state.kind === "all" || (state.kind === "called" ? u.kind === "manual" : u.kind === "automatic"))
    && (state.agent === "all" || u.agent === state.agent));
}
function fmtDate(value){
  if(value == null) return "—";
  const date = new Date(value);
  if(!Number.isFinite(date.getTime())) return "—";
  return date.toLocaleDateString(undefined, {
    month:"short", day:"numeric", year:date.getUTCFullYear() !== new Date(today).getUTCFullYear() ? "2-digit" : undefined,
    timeZone:"UTC",
  });
}
function ago(day){
  if(day === null) return "—";
  const d = Math.floor((today - day) / DAY);
  return d < 1 ? "today" : d < 30 ? d+"d" : d < 365 ? Math.floor(d/30)+"mo" : Math.floor(d/365)+"y";
}
function countBy(arr, f){
  const m = new Map();
  for(const x of arr){ const k = f(x); m.set(k, (m.get(k) || 0) + 1); }
  return [...m].sort((a,b) => b[1] - a[1]);
}
function weekStart(day){ return Math.floor((day - 4 * DAY) / WEEK) * WEEK + 4 * DAY; }
const hasStore = (skill, id) => skill.stores.includes(id);
const present = skill => skill.category !== "Removed";
const removed = skill => present(skill) ? "" : '<span class="tag">removed</span>';

/* ---------- sections */
function renderHeader(){
  const updated = `Updated ${new Date(now).toLocaleString()}.`;
  const sessions = AGENTS.filter(a => D.sessions[a]).map(a => [a, Number(D.sessions[a])]);
  const total = sessions.reduce((sum, [, count]) => sum + count, 0);
  const split = sessions.length ? `: ${sessions.map(([a, count]) => `${count} ${a}`).join(", ")}` : "";
  $("#sub").textContent = D.usage_enabled ? `Scanned ${total} sessions${split}. ${updated}`
    : `${USAGE_OFF} Start with --usage to include session activity. ${updated}`;
}
function renderStats(U){
  let installed = 0, called = 0, never = 0;
  for(const s of D.skills){
    if(!present(s)) continue;
    installed++;
    if(!s.events.length) never++;
  }
  for(const u of U) if(u.kind === "manual") called++;
  $("#stats").innerHTML = [
    [installed,"Installed skills"],
    [D.usage_enabled ? rangeCounts.size : "—","Used in range"],
    [D.usage_enabled ? U.length : "—","Session uses"],
    [U.length ? Math.round(called / U.length * 100)+"%" : "—","Called by you"],
    [D.usage_enabled ? never : "—","Never used"],
  ].map(([n, label]) => `<div class="stat"><b>${n}</b><span>${label}</span></div>`).join("");
}
function renderLeaderboard(U){
  const by = new Map();
  for(const u of U){
    let entry = by.get(u.skill);
    if(!entry) by.set(u.skill, entry = {called:0, activated:0, agents:{}});
    entry[u.kind === "manual" ? "called" : "activated"]++;
    entry.agents[u.agent] = (entry.agents[u.agent] || 0) + 1;
  }
  const top = [...by].sort((a,b) => rangeCounts.get(b[0]) - rangeCounts.get(a[0]) || a[0].localeCompare(b[0])).slice(0,18);
  const max = top.length ? rangeCounts.get(top[0][0]) : 1;
  const byAgent = state.lbMode === "agent";
  $("#lb").innerHTML = top.length ? top.map(([name,e], i) => {
    const n = rangeCounts.get(name), skill = skills.get(name);
    const bar = byAgent
      ? AGENTS.filter(a => e.agents[a]).map(a => `<i style="width:${e.agents[a]/max*100}%;background:${color(a)}"></i>`).join("")
      : `<i style="width:${e.called/max*100}%;background:var(--called)"></i><i style="width:${e.activated/max*100}%;background:var(--activated)"></i>`;
    const tip = `${name}: ${e.called} called by you, ${e.activated} auto · ` + AGENTS.filter(a => e.agents[a]).map(a => `${a} ${e.agents[a]}`).join(", ");
    return tipTrigger(tip, `<button class="lb-row" data-skill="${skill.id}" aria-label="${esc(name)}, ${n} ${n === 1 ? "use" : "uses"}">
      <span class="lb-rank">${i+1}</span><span class="lb-name">${esc(name)}${removed(skill)}</span>
      <span class="lb-bar">${bar}</span><span class="lb-n">${n}</span></button>`);
  }).join("") : empty(D.usage_enabled ? "No skill uses in this range." : USAGE_OFF);
  $("#lb-legend").innerHTML = !D.usage_enabled ? "" : byAgent
    ? AGENTS.map(a => `<span><i class="sw" style="background:${color(a)}"></i>${a}</span>`).join("")
    : `<span><i class="sw" style="background:var(--called)"></i>Called by you</span><span><i class="sw" style="background:var(--activated)"></i>Auto-activated</span>`;
}
function renderTimeline(U){
  let first = Infinity, last = weekStart(today), max = 1;
  const weeks = new Map(), totals = new Map();
  for(const u of U){
    totals.set(u.agent, (totals.get(u.agent) || 0) + 1);
    if(!Number.isFinite(u.day)) continue;
    const week = weekStart(u.day);
    if(week < first) first = week;
    if(week > last) last = week;
    let entry = weeks.get(week);
    if(!entry) weeks.set(week, entry = {count:0, agents:{}});
    entry.agents[u.agent] = (entry.agents[u.agent] || 0) + 1;
    max = Math.max(max, ++entry.count);
  }
  if(!weeks.size){
    $("#tl").innerHTML = empty(D.usage_enabled ? "No dated uses." : USAGE_OFF);
    $("#tl-axis").textContent = $("#tl-legend").textContent = $("#tl-max").textContent = "";
    return;
  }
  if(state.range !== "0") first = weekStart(rangeStart());
  const bars = [];
  for(let week = first; week <= last; week += WEEK){
    const entry = weeks.get(week), total = entry?.count ?? 0;
    const agents = AGENTS.filter(a => entry?.agents[a]);
    const tip = `Week of ${fmtDate(week)}: ${total} use${total === 1 ? "" : "s"}` + (total ? " · " + agents.map(a => `${a} ${entry.agents[a]}`).join(", ") : "");
    const segments = agents.map(a => `<i style="height:${entry.agents[a]/max*100}%;background:${color(a)}"></i>`).join("");
    bars.push(tipTrigger(tip, `<button class="tl-col" aria-label="${esc(tip)}">${segments}</button>`));
  }
  $("#tl").innerHTML = bars.join("");
  $("#tl-max").textContent = `${max}/wk`;
  const middle = first + Math.floor(bars.length / 2) * WEEK;
  $("#tl-axis").innerHTML = `<span>${esc(fmtDate(first))}</span><span>${esc(fmtDate(middle))}</span><span>${esc(fmtDate(last))}</span>`;
  $("#tl-legend").innerHTML = AGENTS.map(a => `<span><i class="sw" style="background:${color(a)}"></i>${a} <span style="font-family:var(--mono)">${totals.get(a) || 0}</span></span>`).join("");
}
function miniList(el, entries, onClick, message = "—"){
  const max = Math.max(1, ...entries.map(([, count]) => count));
  const tag = onClick ? "button" : "div";
  el.innerHTML = entries.length ? entries.map(([label, n]) => `<${tag} class="mini-row"><span class="lbl" title="${esc(label)}">${esc(label)}</span><span class="bar"><i style="width:${n/max*100}%"></i></span><span class="n">${n}</span></${tag}>`).join("") : empty(message);
  if(onClick) for(let i = 0; i < entries.length; i++){
    el.children[i].onclick = () => onClick(entries[i][0]);
  }
}

/* ---------- catalog */
function sparkline(skill){
  const count = 12, width = 108, height = 20, step = width / count;
  const first = weekStart(today) - (count - 1) * WEEK;
  const bins = Array.from({length:count}, (_, i) => skill.weeks.get(first + i * WEEK) || 0);
  const max = Math.max(1, ...bins);
  return `<svg class="spark" width="${width}" height="${height}" aria-hidden="true">${bins.map((v, i) => {
    const h = v ? Math.max(2, v/max*height) : 1;
    return `<rect x="${i*step+1}" y="${height-h}" width="${step-2}" height="${h}" rx="1" fill="var(--${v ? "ink" : "line"})"/>`;
  }).join("")}</svg>`;
}
function renderChips(){
  const cats = countBy(D.skills, s => s.category);
  $("#chips").innerHTML = [["all", D.skills.length], ...cats].map(([c, n]) => `<ui-toggle value="${esc(c)}"><button>${c === "all" ? "All" : esc(c)}<small>${n}</small></button></ui-toggle>`).join("");
  if(!cats.some(([c]) => c === state.cat)) state.cat = "all";
}
function renderRows(){
  const q = state.q.toLowerCase();
  const sort = D.usage_enabled ? state.sort : "name";
  const dir = D.usage_enabled || state.sort === "name" ? state.dir : 1;
  const list = D.skills.filter(s =>
    (state.cat === "all" || s.category === state.cat) &&
    (state.store === "any" || hasStore(s, state.store)) &&
    (!q || s.name.toLowerCase().includes(q) || s.description.toLowerCase().includes(q)) &&
    (!D.usage_enabled || state.status === "any" || (state.status === "used" ? s.events.length
      : state.status === "unused" ? !s.events.length && present(s) : !present(s))));
  const key = {name:s => s.name, uses:s => rangeCounts.get(s.name) || 0, last:s => s.last ?? -Infinity}[sort];
  list.sort((a,b) => { const x = key(a), y = key(b); return (x < y ? -1 : x > y ? 1 : 0) * dir || a.name.localeCompare(b.name); });
  for(const b of document.querySelectorAll("#thead [data-sort]")){
    const active = b.dataset.sort === sort;
    const label = b.textContent.replace(/ [↑↓]$/, "");
    b.disabled = !D.usage_enabled && b.dataset.sort !== "name";
    b.toggleAttribute("data-active", active);
    b.textContent = label + (active ? (dir > 0 ? " ↑" : " ↓") : "");
    b.setAttribute("aria-label", active ? `${label}, sorted ${dir > 0 ? "ascending" : "descending"}` : label);
  }
  const shown = list.slice(0, state.limit);
  $("#rows").innerHTML = list.length ? shown.map(s => {
    const n = rangeCounts.get(s.name) || 0;
    const dots = STORE_ORDER.filter(k => k !== "pi-agent" && k !== "gemini" || hasStore(s,k)).map(k => {
      const installed = hasStore(s,k);
      return `<span class="dot${installed ? "" : " off"}" style="background:${color(k)}" title="${STORE_LABEL[k]}${installed ? (s.details?.stores?.[k]?.link ? " (symlink)" : "") : ": not installed"}">${STORE_ABBR[k]}</span>`;
    }).join("");
    return `<button class="row" data-skill="${s.id}" aria-haspopup="dialog">
      <span class="nm">${esc(s.name)}${removed(s)}<small>${s.details?.group ? `${esc(s.details.group)} · ` : ""}${esc(s.category)}</small></span>
      <span class="ds">${esc(s.description)}</span>
      <span class="dots">${dots}</span>
      <span class="sp">${D.usage_enabled ? sparkline(s) : ""}</span>
      <span class="num${n ? "" : " zero"}">${D.usage_enabled ? n : "—"}</span>
      <span class="when">${esc(ago(s.last))}</span></button>`;
  }).join("") + (list.length > shown.length ? `<div class="more"><button class="btn" id="more">Show ${Math.min(PAGE, list.length-shown.length)} more of ${list.length-shown.length}</button></div>` : "")
    : empty("No skills match these filters.");
  $("#more")?.addEventListener("click", () => {
    state.limit += PAGE;
    renderRows();
    $(`#rows .row:nth-child(${shown.length + 1})`)?.focus();
  });
}

/* ---------- drawer */
async function copy(value){
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    toast("Could not copy", {description:"Clipboard access is unavailable."});
    return;
  }
  toast("Copied");
}
function openSkill(id, trigger){
  const s = D?.skills[id];
  if(!s) return;
  const evs = s.events, detail = s.details;
  const called = evs.filter(u => u.kind === "manual").length;
  evs.sort((a,b) => (b.date ?? "").localeCompare(a.date ?? ""));
  const stores = STORE_ORDER.filter(k => k !== "pi-agent" && k !== "gemini" || hasStore(s,k)).map(k => {
    const installed = hasStore(s,k), st = detail?.stores?.[k];
    return `<div class="store-item"><span class="dot${installed ? "" : " off"}" style="background:${color(k)}">${STORE_ABBR[k]}</span><span>${STORE_LABEL[k]}</span><code title="${esc(st?.path)}">${installed ? esc(st?.path ?? "installed") : "not installed"}</code>${installed && st ? `<span class="pill">${st.link ? "symlink" : "copy"}</span>` : "<span></span>"}</div>`;
  }).join("");
  const path = detail?.path ? `${detail.path}/SKILL.md` : "";
  $("#d-eyebrow").textContent = (detail?.group ? detail.group+" · " : "") + s.category;
  $("#d-title").textContent = s.name;
  $("#d-body").innerHTML = `
    <ui-drawer-description class="desc">${esc(s.description || (!present(s) ? "This skill appears in session logs but no store has it now." : "No description."))}</ui-drawer-description>
    <div class="stats">
      <div class="stat"><b>${D.usage_enabled ? evs.length : "—"}</b><span>Sessions</span></div>
      <div class="stat"><b>${D.usage_enabled ? called : "—"}</b><span>Called by you</span></div>
      <div class="stat"><b>${esc(ago(s.last))}</b><span>Last used</span></div>
    </div>
    <h4>Installed in</h4><div class="store-list">${stores}</div>
    ${path ? `<h4>Source</h4><dl class="kv">
      <dt>Path</dt><dd><button class="copy" id="copy-path" aria-label="Copy path">${esc(path)}</button></dd>
      <dt>Size</dt><dd>${Number(detail.lines)} lines · ${Number(detail.files)} files · ${(detail.bytes/1024).toFixed(1)} KB</dd>
      <dt>Edited</dt><dd>${esc(fmtDate(detail.modified))}</dd>
      <dt>Command</dt><dd><button class="copy" id="copy-command" aria-label="Copy command">/${esc(s.name)}</button></dd></dl>` : ""}
    ${evs.length ? `<h4>By agent</h4><div class="mini-list" id="d-agents"></div><h4>By project</h4><div class="mini-list" id="d-proj"></div>
      <h4>Recent uses</h4><div>${evs.slice(0,40).map(u => `<div class="ev"><time>${esc(fmtDate(u.date))}</time><span class="agent" style="--agent-color:${color(u.agent)}">${esc(u.agent)}</span><span class="lbl">${esc(u.project)}</span><span class="k">${u.kind === "manual" ? "called" : "auto"}</span></div>`).join("")}</div>`
    : `<h4>Usage</h4><p class="desc empty-uses">${D.usage_enabled ? "No recorded uses." : USAGE_OFF}</p>`}`;
  if(evs.length){
    miniList($("#d-agents"), countBy(evs, u => u.agent));
    miniList($("#d-proj"), countBy(evs, u => u.project).slice(0,8));
  }
  $("#copy-path")?.addEventListener("click", () => copy(path));
  $("#copy-command")?.addEventListener("click", () => copy(`/${s.name}`));
  trigger.focus({preventScroll:true});
  $("#drawer").api.open();
}

/* ---------- command palette */
function renderPalette(){
  const actions = [["refresh", D?.usage_enabled ? "Rescan logs now" : "Refresh skills"], ["theme", "Toggle dark mode"]];
  if(D?.usage_enabled) actions.push(["unused", "Show skills never used"], ["removed", "Show skills used but removed"]);
  if(D) actions.push(["reset", "Reset all filters"]);
  const ordered = D ? [...D.skills].sort((a,b) => b.events.length - a.events.length || a.name.localeCompare(b.name)) : [];
  $("#cmd-list").innerHTML = `
    <ui-command-group><ui-command-group-label>Actions</ui-command-group-label>
      ${actions.map(([v, label]) => `<ui-command-item value="act:${v}">${label}</ui-command-item>`).join("")}</ui-command-group>
    ${ordered.length ? `<ui-command-separator></ui-command-separator>
    <ui-command-group><ui-command-group-label>Skills</ui-command-group-label>
      ${ordered.map(s => `<ui-command-item value="skill:${s.id}" keywords="${esc(`${s.name} ${s.category}`)}">${esc(s.name)}${D.usage_enabled ? `<small>${s.events.length} · ${esc(ago(s.last))}</small>` : ""}</ui-command-item>`).join("")}</ui-command-group>` : ""}`;
}
function scrollTo(el, block){
  el.scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block});
}
function runAction(value){
  $("#palette").api.close();
  if(value.startsWith("skill:")){
    const skill = D?.skills[Number(value.slice(6))];
    if(skill) setTimeout(() => { if(skills.get(skill.name) === skill) openSkill(skill.id, $("#find-skill")); }, 120);
    return;
  }
  if(value === "act:refresh") return refresh();
  if(value === "act:theme") return toggleTheme();
  if(!D) return;
  if(value === "act:reset"){
    Object.assign(state, defaults, {q:"", limit:PAGE});
    $("#q").value = "";
  } else if(value === "act:unused" || value === "act:removed"){
    state.status = value.slice(4);
    state.cat = "all";
    state.limit = PAGE;
  }
  save(); syncControls(); renderAll();
  scrollTo($(".cat-head"), "start");
}

/* ---------- wiring */
function renderAgentControl(){
  const agents = AGENTS.filter(a => D.sessions[a]);
  if(!agents.includes(state.agent)) state.agent = "all";
  $("#agent").innerHTML = `<ui-segmented-control-indicator></ui-segmented-control-indicator>` +
    [["all","All"], ...agents.map(a => [a,a])].map(([v, label]) => `<ui-segmented-control-item value="${v}">${label}</ui-segmented-control-item>`).join("");
}
function renderStoreSelect(){
  if(!storeCounts.has(state.store)) state.store = "any";
  $("#store-items").innerHTML = `<ui-select-item value="any">Any store</ui-select-item>` +
    STORE_ORDER.filter(k => storeCounts.has(k)).map(k => `<ui-select-item value="${k}">${STORE_LABEL[k]} (${storeCounts.get(k)})</ui-select-item>`).join("");
}
function syncControls(){
  const wasSyncing = syncing;
  syncing = true;
  for(const key of ["range", "kind", "agent", "lbMode", "store", "status"]){
    const el = $("#" + key.toLowerCase());
    if(el.value !== state[key]) el.value = state[key];
  }
  const chips = $("#chips");
  if(chips.value?.[0] !== state.cat) chips.value = [state.cat];
  syncing = wasSyncing;
}
function renderAll(){
  const U = uses();
  rangeCounts = new Map();
  for(const u of U) rangeCounts.set(u.skill, (rangeCounts.get(u.skill) || 0) + 1);
  renderStats(U); renderLeaderboard(U); renderTimeline(U);
  miniList($("#coverage"), STORE_ORDER.filter(k => storeCounts.has(k)).map(k => [STORE_LABEL[k], storeCounts.get(k)]));
  const message = D.usage_enabled ? "No skill uses in this range." : USAGE_OFF;
  miniList($("#projects"), countBy(U, u => u.project).slice(0,8), null, message);
  miniList($("#cats"), countBy(U, u => skills.get(u.skill).category).slice(0,8), c => {
    state.cat = c; state.limit = PAGE; save(); syncControls(); renderRows();
    scrollTo($("#chips"), "center");
  }, message);
  renderRows();
}
function bindValue(id, key, all = false){
  $("#" + id).addEventListener("valuechange", e => {
    if(!D || syncing) return;
    const value = key === "cat" ? e.detail.value?.[0] : e.detail.value;
    if(!allowed[key].includes(value)) return e.preventDefault();
    if(state[key] === value) return;
    state[key] = value; state.limit = PAGE; save();
    all ? renderAll() : renderRows();
  });
}
function redraw(){
  syncing = true;
  $("#dashboard").hidden = false;
  for(const id of ["usage-controls", "lbmode", "status"]) $("#" + id).hidden = !D.usage_enabled;
  renderHeader(); renderChips(); renderAgentControl(); renderStoreSelect(); renderPalette(); syncControls();
  syncing = false;
  save();
  renderAll();
}
async function refresh(){
  if(loading) return;
  loading = true;
  const before = D;
  $("#dashboard").setAttribute("aria-busy", "true");
  $("#sub").textContent = before?.usage_enabled ? "Scanning skills and session logs…" : "Scanning local skills…";
  try {
    setData(await fetchData());
    redraw();
    $("#refresh-label").textContent = "Refresh";
    if(before && D.usage_enabled){
      const n = newUseCount(before.uses, D.uses);
      toast("Logs rescanned", {description:n ? `${n} new skill use${n === 1 ? "" : "s"}.` : "No new skill uses."});
    } else if(before) {
      toast("Skills refreshed");
    }
  } catch {
    $("#sub").textContent = "Could not load local data. Make sure the Skill Atlas server is running, then try again.";
    $("#refresh-label").textContent = "Retry";
    if(before) toast("Refresh failed", {description:"The dashboard still shows the last successful scan."});
  } finally {
    loading = false;
    $("#dashboard").removeAttribute("aria-busy");
  }
}

async function init(){
  loadSettings();
  await Promise.all(["ui-button", "ui-segmented-control", "ui-select", "ui-toggle-group", "ui-drawer", "ui-dialog", "ui-command", "ui-input", "ui-tooltip"].map(tag => customElements.whenDefined(tag)));
  renderPalette();
  for(const id of ["range", "kind", "agent"]) bindValue(id, id, true);
  bindValue("lbmode", "lbMode", true);
  for(const id of ["store", "status"]) bindValue(id, id);
  bindValue("chips", "cat");
  $("#q").addEventListener("valuechange", e => { state.q = e.detail.value || ""; state.limit = PAGE; if(D) renderRows(); });
  $("#cmd").addEventListener("action", e => runAction(e.detail.value));
  $("#refresh").addEventListener("action", e => e.detail.waitUntil(refresh()));
  $("#theme").addEventListener("click", toggleTheme);
  $("#tip").addEventListener("payloadchange", e => { $("#tip-text").textContent = e.detail.value ?? ""; });
  $("#dashboard").addEventListener("click", e => {
    const row = e.target.closest("[data-skill]");
    if(row) openSkill(Number(row.dataset.skill), row);
  });
  document.addEventListener("keydown", e => {
    if(!D || e.defaultPrevented || e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey ||
      e.target.closest?.("input, textarea, [contenteditable], ui-drawer, ui-dialog, ui-select-content")) return;
    e.preventDefault(); $("#q input").focus();
  });
  for(const b of document.querySelectorAll("#thead [data-sort]")) b.onclick = () => {
    const sort = b.dataset.sort;
    const sameSort = state.sort === sort;
    const alreadyAscending = !D.usage_enabled && sort === "name" && !sameSort;
    state.dir = sameSort ? -state.dir : sort === "name" && !alreadyAscending ? 1 : -1;
    state.sort = sort; save(); renderRows();
  };
  refresh();
}
init();

"use strict";

const $ = (id) => document.getElementById(id);
const number = new Intl.NumberFormat();
const axisDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric", timeZone: "UTC" });
const DAY = 86_400_000;
const WEEK = 7 * DAY;
const PAGE_SIZE = 60;
const storeNames = new Map(Array.from($("store").options, ({ value, text }) => [value, text]));

let snapshot;
let skillsByName;
let matchingUses;
let filteredSkills = [];
let shown = 0;
let loading = false;

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function openSkill(skill, trigger) {
  $("skill-title").textContent = skill.name;
  $("skill-description").textContent = skill.description || "No description available.";
  $("skill-stores").textContent = skill.stores.length
    ? skill.stores.map((id) => storeNames.get(id)).join(", ")
    : "Not installed in any store.";

  $("skill-usage").hidden = !snapshot.usage_enabled;
  if (snapshot.usage_enabled) {
    const counts = matchingUses?.get(skill.name);
    $("skill-usage-empty").hidden = Boolean(counts);
    $("skill-usage-counts").hidden = !counts;
    if (counts) {
      $("skill-manual").textContent = number.format(counts.manual);
      $("skill-automatic").textContent = number.format(counts.total - counts.manual);
      $("skill-last-used").textContent = counts.last || "Unknown";
    } else {
      $("skill-usage-empty").textContent = matchingUses
        ? "No uses match these filters."
        : "Choose a valid date range to see usage.";
    }
  }

  const dialog = $("skill-details");
  dialog.addEventListener("close", () => trigger.focus({ preventScroll: true }), { once: true });
  dialog.showModal();
  dialog.scrollTop = 0;
}

function skillButton(skill, className) {
  const button = element("button", className);
  button.type = "button";
  button.setAttribute("aria-haspopup", "dialog");
  button.dataset.openSkill = "";
  button.addEventListener("click", () => openSkill(skill, button));
  return button;
}

function showMoreSkills() {
  const start = shown;
  shown = Math.min(start + PAGE_SIZE, filteredSkills.length);
  const rows = document.createDocumentFragment();
  let firstButton;
  for (let i = start; i < shown; i++) {
    const skill = filteredSkills[i];
    const row = element("li", "skill-row");
    const button = skillButton(skill, "skill-name");
    button.textContent = skill.name;
    firstButton ??= button;
    const stores = element("span", "skill-stores", skill.stores.length
      ? skill.stores.map((id) => storeNames.get(id)).join(" · ")
      : "Not installed");
    row.append(button, stores);
    if (skill.description) row.append(element("p", "skill-preview", skill.description));
    rows.append(row);
  }
  $("skill-list").append(rows);
  $("show-more").hidden = shown >= filteredSkills.length;
  if (filteredSkills.length) {
    $("skill-results").textContent = `Showing ${number.format(shown)} of ${number.format(filteredSkills.length)} ${filteredSkills.length === 1 ? "skill" : "skills"}.`;
  }
  if (start) firstButton?.focus();
}

function renderInventory() {
  const query = $("skill-search").value.trim().toLowerCase();
  const store = $("store").value;
  filteredSkills = query || store ? snapshot.skills.filter((skill) => {
    const inStore = store === "not-installed" ? !skill.stores.length : !store || skill.stores.includes(store);
    return inStore && (!query || skill.name.toLowerCase().includes(query) || skill.description.toLowerCase().includes(query));
  }) : snapshot.skills;
  shown = 0;
  $("skill-list").replaceChildren();
  const empty = !filteredSkills.length;
  $("skill-list").closest(".catalog").hidden = empty;
  if (empty) {
    $("skill-results").textContent = snapshot.skills.length ? "No skills match these filters." : "No skills found.";
  } else {
    showMoreSkills();
  }
}

function renderMostUsed(total) {
  const empty = $("most-used-empty");
  empty.hidden = total > 0;
  const list = $("most-used");
  if (!total) {
    empty.textContent = snapshot.uses.length ? "No uses match these filters." : "No recorded skill uses.";
    list.replaceChildren();
    return;
  }

  const top = Array.from(matchingUses).sort(([a, x], [b, y]) => y.total - x.total || a.localeCompare(b)).slice(0, 10);
  const max = top[0][1].total;
  const rows = document.createDocumentFragment();
  for (const [name, counts] of top) {
    const row = element("li");
    const button = skillButton(skillsByName.get(name), "rank-row");
    const bar = element("meter", "rank-bar");
    bar.max = max;
    bar.value = counts.total;
    bar.setAttribute("aria-hidden", "true");
    const count = element("span", "rank-count", number.format(counts.total));
    count.append(element("span", "visually-hidden", counts.total === 1 ? " use" : " uses"));
    button.append(element("span", "rank-name", name), bar, count);
    row.append(button);
    rows.append(row);
  }
  list.replaceChildren(rows);
}

function weekStart(date) {
  // Collect dates are calendar days. Use UTC so local timezones cannot move a day into another week.
  const instant = new Date(`${date}T00:00:00Z`);
  return instant.getTime() - ((instant.getUTCDay() + 6) % 7) * DAY;
}

function renderWeekly(weeks, first, last, total) {
  const empty = $("weekly-empty");
  empty.hidden = weeks.size > 0;
  $("weekly-activity").hidden = !weeks.size;
  if (!weeks.size) {
    empty.textContent = total ? "Matching uses have no dates." : "No dated uses to plot.";
    return;
  }

  first = Math.max(first, last - 11 * WEEK);
  let max = 1;
  for (let week = first; week <= last; week += WEEK) {
    max = Math.max(max, weeks.get(week) || 0);
  }
  const bars = $("weekly-bars");
  const weekCount = (last - first) / WEEK + 1;
  bars.setAttribute("viewBox", `0 0 ${weekCount} 100`);
  const rectangles = document.createDocumentFragment();
  const labels = document.createDocumentFragment();
  for (let week = first, i = 0; week <= last; week += WEEK, i++) {
    const count = weeks.get(week) || 0;
    if (count) {
      const height = count / max * 100;
      const rect = document.createElementNS("http://www.w3.org/2000/svg", "rect");
      rect.setAttribute("x", i + 0.16);
      rect.setAttribute("y", 100 - height);
      rect.setAttribute("width", 0.68);
      rect.setAttribute("height", height);
      rectangles.append(rect);
    }
    const entry = element("div");
    entry.append(element("dt", "", new Date(week).toISOString().slice(0, 10)), element("dd", "", number.format(count)));
    labels.append(entry);
  }
  bars.replaceChildren(rectangles);
  $("weekly-counts").replaceChildren(labels);
  $("weekly-scale").textContent = `${number.format(max)} ${max === 1 ? "use" : "uses"} / week`;
  const dates = $("weekly-dates");
  dates.replaceChildren(element("span", "", axisDate.format(first)));
  if (first !== last) dates.append(element("span", "", axisDate.format(last)));
}

function renderUsage() {
  const agent = $("agent").value;
  const from = $("from-date");
  const to = $("to-date");
  const start = from.value;
  const end = to.value;
  const reversed = Boolean(start && end && start > end);
  const error = from.validity.badInput || to.validity.badInput
    ? "Enter complete dates."
    : reversed ? "From date must be on or before To date." : "";
  from.setAttribute("aria-invalid", String(from.validity.badInput || reversed));
  to.setAttribute("aria-invalid", String(to.validity.badInput || reversed));
  $("date-error").textContent = error;
  $("usage-charts").hidden = Boolean(error);
  if (error) {
    $("usage-count").textContent = "";
    matchingUses = null;
    return;
  }

  const weeks = new Map();
  let total = 0;
  let first = Infinity;
  let last = -Infinity;
  matchingUses = new Map();
  for (const use of snapshot.uses) {
    if (agent && agent !== use.agent) continue;
    if ((start && (!use.date || use.date < start)) || (end && (!use.date || use.date > end))) continue;
    let counts = matchingUses.get(use.skill);
    if (!counts) {
      counts = { total: 0, manual: 0, last: null };
      matchingUses.set(use.skill, counts);
    }
    total++;
    counts.total++;
    if (use.kind === "manual") counts.manual++;
    if (use.date) {
      if (!counts.last || use.date > counts.last) counts.last = use.date;
      const week = weekStart(use.date);
      weeks.set(week, (weeks.get(week) || 0) + 1);
      first = Math.min(week, first);
      last = Math.max(week, last);
    }
  }

  $("usage-count").textContent = `${number.format(total)} matching ${total === 1 ? "use" : "uses"}.`;
  renderMostUsed(total);
  renderWeekly(weeks, first, last, total);
}

function renderSnapshot() {
  const stores = new Set();
  let installed = 0;
  for (const skill of snapshot.skills) {
    if (skill.stores.length) installed++;
    for (const store of skill.stores) stores.add(store);
  }
  const storeSelect = $("store");
  const removedOption = storeSelect.querySelector('[value="not-installed"]');
  if (snapshot.usage_enabled && !removedOption) {
    storeSelect.add(new Option("Not installed", "not-installed"));
  } else if (!snapshot.usage_enabled && removedOption) {
    if (storeSelect.value === removedOption.value) storeSelect.value = "";
    removedOption.remove();
  }
  $("installed-count").textContent = number.format(installed);
  $("store-count").textContent = number.format(stores.size);
  $("inventory-mode").hidden = snapshot.usage_enabled;
  $("usage").hidden = $("session-stat").hidden = !snapshot.usage_enabled;
  if (snapshot.usage_enabled) {
    const sessions = Object.values(snapshot.sessions).reduce((sum, count) => sum + count, 0);
    $("session-count").textContent = number.format(sessions);
    renderUsage();
  } else {
    matchingUses = null;
  }
  renderInventory();
}

async function refresh() {
  if (loading) return;
  loading = true;
  const button = $("refresh");
  const status = $("load-status");
  button.setAttribute("aria-disabled", "true");
  status.classList.remove("error");
  status.textContent = "Scanning local data…";
  $("dashboard").hidden = true;

  try {
    const response = await fetch("/api/data", {
      method: "GET",
      headers: { "X-Skill-Atlas": "1" },
      cache: "no-store",
      redirect: "error",
    });
    if (!response.ok) throw new Error("Could not load snapshot");
    snapshot = await response.json();
    snapshot.skills.sort((a, b) => a.name.localeCompare(b.name));
    skillsByName = new Map(snapshot.skills.map((skill) => [skill.name, skill]));
    renderSnapshot();
    $("dashboard").hidden = false;
    status.textContent = "Scan complete.";
    button.textContent = "Refresh";
  } catch {
    status.classList.add("error");
    status.textContent = "Could not load local data. Make sure the Skill Atlas server is running, then try again.";
    button.textContent = "Retry";
  } finally {
    loading = false;
    button.removeAttribute("aria-disabled");
  }
}

$("refresh").addEventListener("click", refresh);
$("skill-search").addEventListener("input", renderInventory);
$("store").addEventListener("change", renderInventory);
$("show-more").addEventListener("click", showMoreSkills);
$("agent").addEventListener("change", renderUsage);
$("close-details").addEventListener("click", () => $("skill-details").close());
$("from-date").addEventListener("input", renderUsage);
$("to-date").addEventListener("input", renderUsage);
refresh();

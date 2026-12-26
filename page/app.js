// Everything from a session is shown with textContent, so it can never run as code.
const REFRESH_MS = 3000;
const READY = "Ready to continue"; // its limit has reset, but it needs a message from you
const GROUPS = [
  ["new", "New", ""], // sections other than Active are hidden when empty
  ["needs", "Needs you", ""],
  ["active", "Active", "Drag sessions here to keep them at the top."],
  ["working", "Working", ""],
  ["paused", "Usage pause", ""],
  ["inactive", "Inactive", ""],
];
// The order inside Active: what needs you, then what has finished, then what is still going.
const RANK = { needs: 0, done: 1, paused: 2, working: 3 };
const NAMES = { you: "You", claude: "Claude", other: "Sent to Claude" };
const $ = (id) => document.getElementById(id);

let lastList = "";
let open = null;   // the session being read: { id, size, head }
let historyView = false; // the history page is showing
let recapView = false; // the daily recap is showing
let periodView = false; // the period history is showing
const away = () => Boolean(open) || historyView || recapView || periodView; // the list isn't showing
let timer = 0;
let listScroll = 0; // where the list was, for coming back to it

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
}

function setText(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function ago(seconds) {
  const s = Math.max(0, Date.now() / 1000 - seconds);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} hr ago`;
  const days = Math.floor(s / 86400);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

function timeTag(seconds) {
  const time = make("time", "", ago(seconds));
  time.dataset.at = seconds;
  time.dateTime = new Date(seconds * 1000).toISOString();
  time.title = new Date(seconds * 1000).toLocaleString();
  return time;
}

const short = (n) => new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 }).format(n);

// ---------- updating without losing your place ----------

// Makes parent hold one node per item. Nodes whose data is the same are left alone,
// so scrolling, selected text and focus survive a refresh.
function sync(parent, items, keyOf, build) {
  const old = new Map([...parent.children].map((node) => [node.dataset.key, node]));
  const kept = new Set();
  let next = parent.firstElementChild;
  items.forEach((item, i) => {
    const key = String(keyOf(item, i));
    const data = JSON.stringify(item);
    let node = old.get(key);
    old.delete(key);
    if (!node || node.syncData !== data) {
      const fresh = build(item);
      fresh.dataset.key = key;
      fresh.syncData = data;
      if (node) {
        const focus = [...node.querySelectorAll("a, button")].indexOf(document.activeElement);
        if (next === node) next = fresh;
        node.replaceWith(fresh);
        // preventScroll matters: a plain focus() makes the page jump to the card.
        if (focus >= 0) fresh.querySelectorAll("a, button")[focus]?.focus({ preventScroll: true });
      }
      node = fresh;
    }
    kept.add(node);
    if (node === next) next = next.nextElementSibling;
    else parent.insertBefore(node, next);
  });
  // Anything not asked for goes, so nothing can ever pile up.
  [...parent.children].forEach((node) => { if (!kept.has(node)) node.remove(); });
}

// Runs a change, then scrolls so that what you were looking at hasn't moved.
function keepPlace(items, change) {
  if (scrollY < 1) return change();
  const places = [...document.querySelectorAll(items)]
    .filter((node) => !node.classList.contains("lifted"))
    .map((node) => ({ key: node.dataset.key, spot: node.dataset.spot, box: node.getBoundingClientRect() }))
    .filter(({ box }) => box.bottom > 0 && box.top < innerHeight);
  change();
  const now = new Map([...document.querySelectorAll(items)].map((node) => [node.dataset.key, node]));
  // Skip a card that changed section or priority: following it would be a jump of its own.
  const same = places.find(({ key, spot }) => now.has(key) && now.get(key).dataset.spot === spot);
  if (same) scrollBy({ top: now.get(same.key).getBoundingClientRect().top - same.box.top, behavior: "instant" });
}

function useTheme(theme) {
  if (theme) document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
}

// ---------- plan usage ----------

function timeLeft(seconds) {
  const minutes = Math.ceil((seconds - Date.now() / 1000) / 60);
  if (minutes <= 0) return "resets now";
  const [days, hours] = [Math.floor(minutes / 1440), Math.floor(minutes / 60) % 24];
  if (days) return `${days}d ${hours}h left`;
  return hours ? `${hours}h ${minutes % 60}m left` : `${minutes}m left`;
}

function usageBar(limit) {
  const box = make("div", `limit ${limit.severity}`);
  const top = make("p", "meta");
  const track = make("div", "track");
  const fill = make("div");
  fill.style.width = `${limit.percent}%`;
  track.append(fill);
  const detail = `${limit.percent}%` + (limit.resets ? ` · ${limit.left}` : "");
  box.title = `${limit.name}: ${limit.percent}% used`;
  if (limit.resets) box.title += `\nResets ${new Date(limit.resets * 1000).toLocaleString()}`;
  top.append(make("span", "", limit.name), make("span", "", detail));
  box.append(top, track);
  return box;
}

// ---------- how the Mac is doing ----------

const SHORT = { Processor: "CPU", "Disk space": "Disk" };

// The small version: a label with a coloured bar under it.
function macBar(item) {
  const box = make("span", `stat ${item.level}`);
  const track = make("span", "track");
  const fill = make("span");
  fill.style.width = `${item.fill}%`;
  track.append(fill);
  if (item.name === "Temp") box.classList.add("slider"); // a knob on the end of the bar
  box.append(SHORT[item.name] ?? item.name, track);
  box.title = `${item.name}: ${[item.value, item.detail].filter(Boolean).join(", ")}\nClick for details`;
  return box;
}

// Your choice is remembered in this browser.
function showMac(all) {
  $("mac-bars").hidden = all;
  $("mac-more").hidden = !all;
  $("mac-bars").setAttribute("aria-expanded", all);
  try { localStorage.setItem("mac", all ? "all" : "bars"); } catch { /* not allowed to save: fine */ }
}
// Click the bars for the boxes, and the boxes for the bars.
for (const [from, to] of [["mac-bars", "mac-more"], ["mac-more", "mac-bars"]]) {
  $(from).addEventListener("click", (event) => {
    showMac(from === "mac-bars");
    if (!event.detail) $(to).focus({ preventScroll: true }); // pressed with the keyboard: stay on the same spot
  });
}
try { showMac(localStorage.getItem("mac") === "all"); } catch { showMac(false); }

function macTile(item) {
  const box = make("div", `tile ${item.level}`);
  box.append(make("p", "", item.name), make("p", "value", item.value), make("p", "", item.detail));
  box.title = item.more;
  return box;
}

function macWarning({ kind, text }) {
  const box = make("div", "mac-warning");
  const close = make("button", "", "×");
  close.type = "button";
  close.title = "Dismiss. It only comes back if the problem goes away and returns.";
  close.setAttribute("aria-label", "Dismiss this warning");
  close.addEventListener("click", async () => {
    try {
      await post("/api/dismiss", { kind });
      refresh();
    } catch { /* it stays, so you can try again */ }
  });
  box.append(make("p", "", text), close);
  return box;
}

// Turns the dashboard's own Mac notifications on or off.
function drawNotify(on) {
  $("notify").setAttribute("aria-checked", on);
  setText($("notify-problem"), "");
}
$("notify").addEventListener("click", async () => {
  const on = $("notify").getAttribute("aria-checked") !== "true";
  try {
    await post("/api/notifications", { on });
    drawNotify(on);
  } catch (problem) {
    setText($("notify-problem"), problem.message || "That couldn’t be saved.");
  }
});

function drawMac(mac) {
  // A warning takes up room, so hold on to what you're looking at when one comes or goes.
  keepPlace(":is(main, #below):not([hidden]) .card", () => {
    $("mac").hidden = !mac.tiles.length;
    sync($("mac-warnings"), mac.warnings, (warning) => warning.kind, macWarning);
    sync($("mac-bars"), mac.tiles, (item) => item.name, macBar);
    sync($("mac-tiles"), mac.tiles, (item) => item.name, macTile);
    setText($("mac-top"), mac.top.length ? "Using the most memory: " + mac.top.map((app) =>
      `${app.name} ${app.memory}` + (app.copies > 1 && app.name !== "Claude" ? ` (${app.copies} open)` : "")).join(" · ") : "");
  });
}

let usage = null;
function drawUsage() {
  if (!usage) return;
  const notes = { checking: "Checking your usage…", unavailable: "Your usage can’t be read right now." };
  setText($("usage-note"), notes[usage.status] ?? "");
  $("usage-note").hidden = !notes[usage.status];
  const limits = usage.limits.map((limit) => ({ ...limit, left: limit.resets ? timeLeft(limit.resets) : "" }));
  sync($("usage"), limits, (limit) => limit.name, usageBar);
  sync($("usage-boxes"), limits.map((limit) => ({ ...limit, tokens: tokensIn[limit.name] })), (limit) => limit.name, usageBox);
  const none = !limits.length;
  $("usage").hidden = none || usageOpen;
  $("usage-more").hidden = none || !usageOpen;
  refreshTokens();
}

// ---------- the usage details ----------

let usageOpen = false;
try { usageOpen = localStorage.getItem("usage") === "open"; } catch { /* fine */ }
let tokensIn = {};  // limit -> tokens used and left
let tokensAt = 0;

function usageBox(limit) {
  const box = usageBar(limit);
  setText(box.querySelector("p span:last-child"), `${limit.percent}% used`); // the time left has its own row here
  box.classList.add("usage-box");
  const { forecast, tokens } = limit;
  const weekly = limit.name.startsWith("Weekly");
  const at = (seconds) => new Date(seconds * 1000).toLocaleString([], { ...(weekly && { weekday: "short" }), hour: "numeric", minute: "2-digit" });
  const row = (name, value, why = "", look = "") => {
    const line = make("p", `usage-row ${look}`);
    line.title = why;
    line.append(make("span", "meta", name), make("span", "", value));
    box.append(line);
  };
  const over = forecast?.over ?? 0;
  const basis = `Going by the last ${over >= 48 ? `${Math.round(over / 24)} days` : over > 1.5 ? `${Math.round(over)} hours` : `${Math.round(over * 60)} minutes`}.`;
  if (limit.percent >= 100) row("Runs out", "used up", "", "soon");
  else if (forecast?.end) row("Runs out", `~${at(forecast.end)}`, `${basis} It moves as you speed up or slow down.`, "soon");
  else if (forecast) row("At reset", `~${forecast.atReset}% used`, `${basis} You won’t run out at this speed.`);
  else if (limit.name in CLOCKS) row("Runs out", "too early to say", "It needs a bit more use to go by.");
  if (forecast) row("Speed", `${forecast.perHour}% an hour`, basis);
  if (tokens) {
    row("Tokens used", short(tokens.used), `${tokens.used.toLocaleString()}, counting what Claude re-reads`);
    if (tokens.left != null) row("Tokens left", `~${short(tokens.left)}`);
    row("Your messages", tokens.typed.toLocaleString());
  }
  if (limit.resets) {
    row("Resets", at(limit.resets));
    row("Time left", limit.left.replace(" left", ""));
  }
  return box;
}

async function refreshTokens() {
  if (!usageOpen || Date.now() - tokensAt < 30000) return;
  tokensAt = Date.now();
  try {
    tokensIn = JSON.parse(await load("/api/usage-details"));
    drawUsage();
  } catch { /* the rest still shows; it's asked again later */ }
}

// Click the bars for the details, and the details for the bars.
for (const [from, to] of [["usage", "usage-more"], ["usage-more", "usage"]]) {
  $(from).addEventListener("click", (event) => {
    usageOpen = from === "usage";
    try { localStorage.setItem("usage", usageOpen ? "open" : ""); } catch { /* fine */ }
    drawUsage();
    if (!event.detail) $(to).focus({ preventScroll: true });
  });
}

// ---------- countdown to the next reset ----------

// A clock only shows when less than `under` percent of that limit is left.
const CLOCKS = {
  "5-hour": { label: "Refill in", length: 5 * 3600, under: 10 },
  Weekly: { label: "Weekly reset in", length: 7 * 86400, under: 5 },
};
const SVG_NS = "http://www.w3.org/2000/svg";

function shape(tag, attributes = {}, className = "") {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (className) node.setAttribute("class", className);
  return node;
}

function mood(percent) {
  if (percent >= 100) return "Paused till then";
  if (percent >= 80) return "Running low";
  if (percent >= 50) return "Pace yourself";
  return "Plenty of room";
}

const two = (n) => String(n).padStart(2, "0");
function countdown(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const [days, hours, minutes] = [Math.floor(s / 86400), Math.floor(s / 3600) % 24, Math.floor(s / 60) % 60];
  const clock = `${two(minutes)}:${two(s % 60)}`;
  if (days) return `${days}d ${two(hours)}:${clock}`;
  return `${hours}:${clock}`;
}

function resetTime(seconds) {
  const when = new Date(seconds * 1000);
  const sameDay = when.toDateString() === new Date().toDateString();
  return when.toLocaleString([], sameDay ? { hour: "numeric", minute: "2-digit" } : { weekday: "short", hour: "numeric", minute: "2-digit" });
}

function clock(limit) {
  const { label, length } = CLOCKS[limit.name];
  const box = make("div", `clock ${limit.percent >= 100 ? "out" : limit.severity}`);
  box.dataset.resets = limit.resets;
  box.dataset.length = length;
  const ring = shape("svg", { viewBox: "0 0 36 36", "aria-hidden": "true" }, "ring");
  ring.append(shape("circle", { cx: 18, cy: 18, r: 15.5 }, "ring-track"),
    shape("circle", { cx: 18, cy: 18, r: 15.5, pathLength: 100, transform: "rotate(-90 18 18)" }, "ring-fill"));
  const words = make("div", "clock-words");
  const digits = make("p", "digits");
  const below = make("p", "meta clock-mood");
  const name = make("p", "meta", label);
  name.append(make("span", "wide", ` · ${limit.name === "Weekly" ? "week" : "5 hours"}`));
  words.append(name, digits, below);
  box.append(ring, words);
  box.title = `${limit.name}: ${limit.percent}% used\nResets ${new Date(limit.resets * 1000).toLocaleString()}`;
  box.dataset.mood = `Resets ${resetTime(limit.resets)} · ${limit.percent}% used · ${mood(limit.percent)}`;
  tickClock(box);
  return box;
}

// Runs every second, changing only the numbers, so nothing else on the page moves.
function tickClock(box) {
  const left = Number(box.dataset.resets) - Date.now() / 1000;
  const length = Number(box.dataset.length);
  const gone = Math.min(1, Math.max(0, 1 - left / length));
  box.querySelector(".ring-fill").setAttribute("stroke-dasharray", `${(gone * 100).toFixed(2)} 100`);
  const fresh = left <= 0;
  box.classList.toggle("fresh", fresh);
  setText(box.querySelector(".digits"), fresh ? "Refilled" : countdown(left));
  setText(box.querySelector(".clock-mood"), fresh
    ? (length > 86400 ? "New week, full tank." : "Fresh limit. Back to it.") : box.dataset.mood);
}
setInterval(() => document.querySelectorAll(".clock").forEach(tickClock), 1000);

function drawClocks() {
  const limits = (usage?.limits ?? []).filter((limit) => CLOCKS[limit.name] && limit.resets);
  const low = limits.filter((limit) => 100 - limit.percent < CLOCKS[limit.name].under);
  $("reset").hidden = !low.length || away();
  sync($("clocks"), low, (limit) => limit.name, clock);
}

// ---------- the period history: what got done in this usage window ----------

let windowName = "5-hour";
let windowAt = 0;   // when the breakdown was last asked for
let windowShown = "";

for (const tab of document.querySelectorAll("#window-tabs .tab")) {
  tab.addEventListener("click", () => {
    windowName = tab.dataset.window;
    document.querySelectorAll("#window-tabs .tab").forEach((other) => other.setAttribute("aria-pressed", other === tab));
    windowAt = 0;
    refreshWindow();
  });
}

const plural = (n, one, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

function doneFacts(d) {
  const facts = [];
  if (d.typed) facts.push(plural(d.typed, "message") + " from you");
  if (d.replies) facts.push(plural(d.replies, "reply", "replies"));
  if (d.tokens) facts.push(`${short(d.tokens)} tokens`);
  if (d.files) facts.push(plural(d.files, "file") + " edited");
  if (d.commits) facts.push(plural(d.commits, "commit"));
  if (d.prs) facts.push(plural(d.prs, "pull request"));
  return facts.join(" · ");
}

// A session's name. It opens the chat in Claude, or here if the app doesn't have it.
function sessionLink(s, note) {
  const link = make("a", "", s.name);
  link.href = `#${s.id}`;
  link.title = s.title + (s.inApp ? "\nOpen in Claude" : "");
  if (s.inApp) {
    link.addEventListener("click", (event) => {
      event.preventDefault();
      openInClaude(s.id, note);
    });
  }
  return link;
}

function doneItem(d) {
  const box = make("article", "done-item");
  const top = make("p");
  const facts = make("p", "meta", doneFacts(d));
  const strong = make("strong");
  strong.append(sessionLink(d, facts));
  top.append(strong);
  top.append(make("span", "meta", ` · ${d.project}`));
  box.append(top, facts);
  if (d.summary) box.append(make("p", "summary brief", d.summary));
  return box;
}

function pausedItem(p) {
  const box = make("article", "done-item paused-item");
  const top = make("p");
  const reason = make("p", "meta", p.reason);
  const strong = make("strong");
  strong.append(sessionLink(p, reason));
  top.append(strong);
  top.append(make("span", "meta", ` · ${p.project}`));
  box.append(top, reason);
  if (p.asked) box.append(make("p", "summary brief", `You last asked: ${p.asked}`));
  return box;
}

function drawWindow(data) {
  const span = `${new Date(data.start * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" })} to ${data.sure ? "the reset" : "now"}`;
  setText($("window-span"), data.sure ? `From ${span}` : `Your reset time isn’t known yet, so this is the last ${data.name === "Weekly" ? "7 days" : "5 hours"}.`);
  const t = data.totals;
  setText($("window-totals"), t.sessions ? [plural(t.sessions, "session"), plural(t.typed, "message") + " from you",
    `${short(t.tokens)} tokens`, t.files ? plural(t.files, "file") + " edited" : "", t.commits ? plural(t.commits, "commit") : ""]
    .filter(Boolean).join(" · ") : "Nothing yet in this window. A clean slate.");
  sync($("window-done"), data.done, (d) => d.id, doneItem);
  if (data.more) $("window-done").append(make("p", "meta", `And ${plural(data.more, "more session")}.`));
  if (data.paused.length) {
    sync($("window-paused"), data.paused, (p) => p.id, pausedItem);
    $("window-paused").append(make("p", "meta", "Claude may carry some on by itself. For the rest, open one and send a message after the reset."));
  } else {
    $("window-paused").replaceChildren(make("p", "meta", "Nothing is paused waiting for it."));
  }
}

async function refreshWindow() {
  if (Date.now() - windowAt < 30000) return;
  windowAt = Date.now();
  const name = windowName;
  try {
    const text = await load(`/api/window?name=${encodeURIComponent(name)}`);
    if (!periodView || name !== windowName || !text) return;
    const data = JSON.parse(text);
    useTheme(data.theme);
    usage = data.usage;
    if (text === windowShown) return;
    windowShown = text;
    drawWindow(data);
  } catch {
    setText($("window-totals"), "This breakdown can’t be read right now.");
  }
}

// ---------- the list of sessions ----------

const STATUSES = [["needs", "Needs you"], ["working", "Working"], ["done", "Finished"], ["paused", "Paused"]]; // ones you can set yourself
const reasonText = (s) => s.reason + (s.guess ? " (best guess)" : "");
const PLACES = { active: "in Active", inactive: "in Inactive", archived: "archived" };

function tokenText({ new: fresh, reread, written }) {
  const tokens = make("span", "meta", `${short(fresh + reread + written)} tokens`);
  tokens.title = `New input: ${fresh.toLocaleString()}\nRe-read from cache: ${reread.toLocaleString()}\nWritten by Claude: ${written.toLocaleString()}`;
  return tokens;
}

function quietButton(text, action) {
  const button = make("button", "quiet", text);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

async function openInClaude(id, note) {
  try {
    await post("/api/open", { id });
    const box = note.closest(".card");
    if (box) {
      document.querySelectorAll(".card.open").forEach((other) => other.classList.remove("open"));
      box.classList.add("open"); // don't wait for the next update
    }
  } catch (problem) {
    note.textContent = problem.message || "Couldn’t open it in Claude.";
  }
}

// The mark is a button: it shows what would be sent, and pushes only if you confirm.
function unpushedMark(s) {
  const { branch, commits, files } = s.unpushed;
  const mark = make("button", "quiet unpushed", commits ? "Push to GitHub" : "Not on GitHub yet");
  mark.type = "button";
  const what = [commits && plural(commits, "commit"), files && plural(files, "changed file")].filter(Boolean).join(" and ");
  mark.title = `Only on this Mac: ${what}${branch ? `\nBranch: ${branch}` : ""}`;
  mark.addEventListener("click", () => askToPush(s));
  return mark;
}

let toPush = null; // what the box is showing, and so exactly what Push would send
let pushAsks = 0;  // counts each time the box opens, so a slow answer can't fill in a later one
async function askToPush(s) {
  const mine = ++pushAsks;
  const isMine = () => mine === pushAsks && $("push-dialog").open;
  toPush = null;
  setText($("push-title"), `Checking ${s.project}…`);
  for (const id of ["push-where", "push-left", "push-problem"]) setText($(id), "");
  $("push-list").replaceChildren();
  $("push-yes").hidden = true;
  setText($("push-cancel"), "Cancel");
  $("push-dialog").showModal();
  try {
    const response = await fetch(`/api/unpushed?id=${s.id}`);
    const found = await response.json();
    if (!isMine()) return;
    if (!response.ok) throw new Error(found.error);
    const { commits, files, titles, branch, project, head } = found;
    const left = files ? `${plural(files, "changed file")} ${files === 1 ? "isn’t" : "aren’t"} committed yet, so ${files === 1 ? "it" : "they"} can’t be pushed from here. Ask Claude to commit ${files === 1 ? "it" : "them"} first.` : "";
    setText($("push-left"), left);
    if (commits && branch) {
      toPush = { id: s.id, head, branch };
      setText($("push-title"), `Push ${plural(commits, "commit")} to GitHub?`);
      setText($("push-where"), `To ${project}, branch ${branch}`);
      const shown = titles.slice(0, 5);
      $("push-list").replaceChildren(...shown.map((title) => make("li", "", title)));
      if (commits > shown.length) $("push-list").append(make("li", "meta", `and ${commits - shown.length} more`));
      $("push-yes").hidden = $("push-yes").disabled = false;
    } else {
      setText($("push-title"), files || commits ? "Not ready to push" : "Everything is on GitHub");
      if (commits) setText($("push-where"), "This project isn’t on a branch right now. Ask Claude to push it.");
      setText($("push-cancel"), "Close");
    }
  } catch (problem) {
    if (!isMine()) return;
    setText($("push-title"), "Couldn’t check this project");
    setText($("push-problem"), problem.message);
    setText($("push-cancel"), "Close");
  }
}
$("push-cancel").addEventListener("click", () => $("push-dialog").close());
$("push-yes").addEventListener("click", async () => {
  if (!toPush) return;
  const mine = toPush;
  $("push-yes").disabled = true;
  setText($("push-problem"), "");
  setText($("push-title"), "Pushing…");
  try {
    const { commits, project } = await post("/api/push", mine);
    if (toPush !== mine) return;
    setText($("push-title"), `Pushed ${plural(commits, "commit")} to ${project}`);
    $("push-yes").hidden = true;
    setText($("push-where"), "");
    $("push-list").replaceChildren();
  } catch (problem) {
    if (toPush !== mine) return;
    setText($("push-title"), "Not pushed");
    setText($("push-problem"), problem.message || "The dashboard didn’t answer.");
    $("push-yes").hidden = true;
  }
  setText($("push-cancel"), "Close");
  lastList = "";
  refresh();
});

// The note box is separate from the cards, so they can keep updating while you type.
let noteFor = "";
function editNote(s) {
  noteFor = s.id;
  setText($("note-title"), `Note on ${s.name}`);
  $("note-text").value = s.note;
  $("note-delete").hidden = !s.note;
  setText($("note-problem"), "");
  $("note-dialog").showModal();
}
async function saveNote(text) {
  try {
    await post("/api/note", { id: noteFor, text });
    $("note-dialog").close();
    lastList = lastFound = "";
    refresh();
  } catch (problem) {
    setText($("note-problem"), problem.message || "Your note couldn’t be saved.");
  }
}
$("note-form").addEventListener("submit", (event) => { event.preventDefault(); saveNote($("note-text").value); });
$("note-delete").addEventListener("click", () => saveNote(""));
$("note-cancel").addEventListener("click", () => $("note-dialog").close());

// Puts a session in another project's box, or a new one. Only the dashboard changes: no files move.
let projectFor = null;
let projectChoices = new Map(); // project -> the names of its sessions on the list
function editProject(s) {
  projectFor = s;
  projectChoices = new Map();
  for (const other of lastList ? JSON.parse(lastList).sessions : []) {
    const project = projectOf(other);
    if (project && other.id !== s.id) projectChoices.set(project, [...(projectChoices.get(project) ?? []), other.name]);
  }
  projectChoices.delete(projectOf(s)); // it's there already
  setText($("project-title"), `Put “${s.name}” with…`);
  $("project-list").replaceChildren(...[...projectChoices].sort(([a], [b]) => projectName(a).localeCompare(projectName(b))).map(([project, names]) => {
    const choice = make("button");
    choice.type = "button";
    if (!project.startsWith("name:")) choice.title = project;
    choice.append(make("span", "", projectName(project)), make("span", "meta", names.length > 1 ? `${names.length} sessions` : names[0]));
    choice.addEventListener("click", () => saveProject(project));
    return choice;
  }));
  $("project-name").value = "";
  $("project-undo").hidden = !s.inProject;
  setText($("project-problem"), "");
  $("project-dialog").showModal();
}
async function saveProject(project) {
  const s = projectFor;
  try {
    // Its own folder's project needs no saving: that's where it goes by itself.
    await post("/api/project", { id: s.id, project: project === folderOf(s) ? "" : project });
    $("project-dialog").close();
    lastList = lastFound = "";
    refresh();
  } catch (problem) {
    setText($("project-problem"), problem.message || "That couldn’t be saved.");
  }
}
$("project-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const name = $("project-name").value.trim().replace(/\s+/g, " ");
  if (!name) return setText($("project-problem"), "Pick a project, or type a name.");
  // A name that's on the list already means that project, not a second one like it.
  const known = [...projectChoices.keys(), projectOf(projectFor)].find((project) => projectName(project).toLowerCase() === name.toLowerCase());
  saveProject(known ?? `name:${name}`);
});
$("project-undo").addEventListener("click", () => saveProject(""));
$("project-cancel").addEventListener("click", () => $("project-dialog").close());

// The menu is separate from the cards too, so an update can't close it under your mouse.
let menuFor = "";
function openMenu(s, button) {
  const item = (text, action) => {
    const choice = make("button", "", text);
    choice.type = "button";
    choice.tabIndex = -1;
    choice.setAttribute("role", "menuitem");
    choice.addEventListener("click", () => { closeMenu(true); action(); });
    return choice;
  };
  // The same menu again, with the statuses in it. Yours lasts until the real one changes.
  const statusChoices = () => {
    const set = (status) => () => change("/api/status", { id: s.id, status }, true);
    const others = STATUSES.filter(([group, label]) => (s.byYou ? group !== s.group : label !== s.label)).map(([group, label]) => item(label, set(group)));
    return s.byYou ? [item(`Back to real: ${s.byYou.real}`, set("")), ...others] : others;
  };
  const isActive = s.section === "active" || s.place === "active";
  const isInactive = s.section === "inactive" || s.place === "inactive";
  const choices = [];
  if (!isActive) choices.push(item("Activate", () => moveCard(s.id, true, "", true)));
  if (!isInactive) choices.push(item("Deactivate", () => moveCard(s.id, false, "", true)));
  if (s.place !== "archived") choices.push(item("Archive", () => change("/api/archive", { id: s.id })));
  choices.push(item(s.note ? "Edit note" : "Note", () => editNote(s)));
  choices.push(item("Change status", () => showMenu(s, cardFor(s.id)?.querySelector(".more") ?? button, statusChoices())));
  if (byProject && s.section !== "new") choices.push(item("Move to project", () => editProject(s)));
  showMenu(s, button, choices);
}
function showMenu(s, button, choices) {
  const menu = $("menu");
  menu.replaceChildren(...choices);
  menu.hidden = false;
  menuFor = s.id;
  const at = button.getBoundingClientRect();
  menu.style.left = `${Math.max(8, Math.min(at.right, document.documentElement.clientWidth - 8) - menu.offsetWidth)}px`;
  menu.style.top = `${at.bottom + menu.offsetHeight + 8 > innerHeight ? Math.max(8, at.top - menu.offsetHeight - 4) : at.bottom + 4}px`;
  choices[0].focus({ preventScroll: true });
}
function closeMenu(focus = false) {
  if ($("menu").hidden) return;
  $("menu").hidden = true;
  if (focus) cardFor(menuFor)?.querySelector(".more")?.focus({ preventScroll: true });
}
$("menu").addEventListener("keydown", (event) => {
  const choices = [...$("menu").children];
  const at = choices.indexOf(document.activeElement);
  const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: -1 }[event.key];
  if (to != null) choices.at(to % choices.length).focus({ preventScroll: true });
  else if (event.key === "Escape" || event.key === "Tab") closeMenu(true);
  else return;
  event.preventDefault();
});
for (const name of ["wheel", "resize", "blur"]) addEventListener(name, () => closeMenu(), { passive: true });

function card(s) {
  const box = make("article", `card ${s.group}`);
  box.dataset.group = s.section;
  if (s.open) box.classList.add("open"); // the one you have on screen in Claude
  box.dataset.status = s.group;
  box.dataset.spot = `${s.section} ${s.group}`;
  if (s.section === "active" && s.group === "done" && !["Stopped", READY].includes(s.label)) box.classList.add("finished");
  const meta = make("p", "meta");
  meta.append(make("span", "status", s.label), ` · ${s.inProject ? projectName(s.inProject) : s.project}` + (s.byYou ? " · set by you" : ["needs", "paused"].includes(s.group) || s.label === READY ? ` · ${reasonText(s)}` : ""));
  if (s.section === "found" && PLACES[s.place]) meta.append(` · ${PLACES[s.place]}`);
  meta.title = `${reasonText(s)}\n${s.folder}`;

  const top = make("div", "title");
  const title = make("h3");
  const link = make("a", "", s.name);
  link.href = `#${s.id}`;
  const about = s.title + (s.summary && s.summary.brief !== s.summary.text ? `\n\n${s.summary.text}\n` : "");
  link.title = about;
  link.draggable = false; // the page does its own dragging, below
  if (s.inApp) {
    link.title = `${about}\nOpen in Claude`;
    link.addEventListener("click", (event) => {
      event.preventDefault();
      openInClaude(s.id, meta);
    });
  }
  title.append(link);
  top.append(title);
  if (s.lastActive) top.append(timeTag(s.lastActive));
  box.append(top, meta);
  const isNew = s.section === "new";
  if (isNew) {
    box.classList.add("fresh");
    title.prepend(make("span", "badge", "New"), " ");
  }

  if (s.note) {
    const note = make("button", "note-line", s.note);
    note.type = "button";
    note.title = "Your note. Click to change it.";
    note.addEventListener("click", () => editNote(s));
    box.append(note);
  }
  if (s.question) box.append(make("p", "question", s.question));
  if (s.match) {
    const match = make("p", "summary");
    addMarked(match, s.match, s.words);
    box.append(match);
  } else if (s.summary && !s.question) {     // the question matters more; the summary is in the tooltip
    const summary = make("p", "summary brief");
    if (s.summary.who !== "Summary") summary.append(make("span", "meta", `${s.summary.who}: `));
    summary.append(s.summary.brief);
    box.append(summary);
  }
  const below = make("div", "below");
  if (s.tokens) below.append(tokenText(s.tokens));
  if (s.unpushed) below.append(unpushedMark(s));
  const more = make("button", "quiet more", "⋯");
  more.type = "button";
  more.title = "Move, archive, change the status or add a note";
  more.setAttribute("aria-label", `More for ${s.name}`);
  more.setAttribute("aria-haspopup", "menu");
  more.addEventListener("click", () => openMenu(s, more));
  below.append(more);
  box.append(below);
  if (isNew) {
    const ask = make("div", "ask");
    const yes = quietButton("Add to Active", () => moveCard(s.id, true, "", true));
    const no = quietButton("Not now", () => change("/api/known", { id: s.id }, true));
    yes.className = "yes";
    no.className = "no";
    ask.append(make("p", "", "Working on this one now? Add it to Active?"), yes, no);
    box.append(ask);
  }
  return box;
}

const sections = GROUPS.map(([key, title, empty]) => {
  const section = make("section");
  const heading = make("h2", "", title);
  const count = make("span", "count");
  const none = make("p", "empty", empty);
  const list = make("div");
  heading.append(count);
  section.append(heading, none, list);
  section.hidden = key !== "active";
  return { key, count, none, list, section };
});
// Inactive comes last, under the buttons for the other pages.
for (const { key, section } of sections) $(key === "inactive" ? "below" : "groups").append(section);

// Redrawing a card restarts its dot, so give every dot the same starting point to blink in step.
function blinkTogether() {
  for (const animation of document.getAnimations()) {
    if (animation.animationName === "blink") animation.startTime = 0;
  }
}

// When cards in Active change places, slide them there so you can see what moved.
function glide(list, before) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  for (const node of list.children) {
    const moved = before.get(node.dataset.key) - node.getBoundingClientRect().top;
    if (!moved || node.classList.contains("lifted")) continue; // also skips cards that just arrived
    node.animate([{ transform: `translateY(${moved}px)` }, { transform: "none" }], { duration: 300, easing: "ease-out" });
  }
}

// ---------- project mode: the sessions of one project share a box ----------

let byProject = false;
try { byProject = localStorage.getItem("projects") === "on"; } catch { /* fine */ }
$("projects").setAttribute("aria-pressed", byProject);
$("projects").addEventListener("click", () => {
  byProject = !byProject;
  $("projects").setAttribute("aria-pressed", byProject);
  try { localStorage.setItem("projects", byProject ? "on" : ""); } catch { /* fine */ }
  if (lastList) drawList(JSON.parse(lastList));
});

// A worktree is a second copy of a project, so it counts as that project.
// The one you chose yourself comes first.
const folderOf = (s) => s.folder.replace(/\/\.claude\/worktrees\/.*/, "");
const projectOf = (s) => s.inProject || folderOf(s);
const projectName = (project) => (project.startsWith("name:") ? project.slice(5) : project.split("/").pop());
// Where a project's box goes: with Active if any of its sessions is there, and so on down.
const BOX_ORDER = ["active", "needs", "working", "paused", "inactive"];

// What to list: a session on its own, or a box for a project with more than one.
function inBoxes(all, activeIds) {
  const spot = (s) => (activeIds.includes(s.id) ? activeIds.indexOf(s.id) : Infinity);
  const projects = Map.groupBy(all.filter((s) => s.section !== "new" && projectOf(s)), projectOf);
  const boxes = new Map();
  for (const [folder, sessions] of projects) {
    if (sessions.length < 2) continue;
    const rank = (s) => (s.section === "inactive" ? 9 : RANK[s.group]);
    // By id last, because sorting busy ones by time would make them swap places at every refresh.
    sessions.sort((a, b) => rank(a) - rank(b) || (spot(a) < spot(b) ? -1 : spot(a) > spot(b) ? 1 : a.id.localeCompare(b.id)));
    boxes.set(folder, {
      id: `project ${folder}`, folder, name: projectName(folder), sessions,
      section: BOX_ORDER.find((key) => sessions.some((s) => s.section === key)),
      group: sessions[0].group, // the most pressing one comes first
      first: sessions.reduce((a, b) => (spot(b) < spot(a) ? b : a)).id,
    });
  }
  const done = new Set();
  return all.flatMap((s) => {
    const box = s.section !== "new" && boxes.get(projectOf(s));
    if (!box) return [s];
    if (done.has(box)) return [];
    done.add(box);
    return [box];
  });
}

function projectBox({ name, folder }) {
  const box = make("div", "project");
  box.setAttribute("role", "group");
  box.setAttribute("aria-label", name);
  const head = make("div", "project-head");
  if (!folder.startsWith("name:")) head.title = folder;
  head.append(make("strong", "", name), make("span", "meta"));
  box.append(head, make("div", "project-list"));
  return box;
}

// Fills in a project's box. The box itself stays, so its cards update one by one like the others.
function fillBox(node, box) {
  const labels = new Map();
  // One you put away while it needed you isn't asking any more.
  for (const s of box.sessions) if (s.group !== "needs" || !s.quiet) labels.set(s.label, (labels.get(s.label) ?? 0) + 1);
  setText(node.querySelector(".project-head .meta"), [...labels].map(([label, n]) => `${n} ${label.toLowerCase()}`).join(" · "));
  node.classList.toggle("needs", box.sessions.some((s) => s.group === "needs" && !s.quiet));
  node.dataset.status = box.group;
  node.dataset.first = box.first;
  const list = node.querySelector(".project-list");
  sync(list, box.sessions, (s) => s.id, card);
  for (const child of list.children) child.dataset.spot = `${box.section} ${box.group} ${child.dataset.status}`;
}

function drawList(data) {
  // Each session is shown once: in Active, in New, or else by its status.
  const place = (s) => (data.active.includes(s.id) ? "active" : data.new.includes(s.id) ? "new"
    : s.group === "needs" && !s.quiet ? "needs" : s.place === "inactive" || s.group === "done" ? "inactive" : s.group);
  const all = data.sessions.map((s) => ({ ...s, section: place(s), open: s.id === data.focused }));
  const items = byProject ? inBoxes(all, data.active) : all;
  const activeSpot = (s) => data.active.indexOf(s.first ?? s.id);
  const activeList = sections.find((s) => s.key === "active").list;
  const before = new Map([...activeList.children].map((node) => [node.dataset.key, node.getBoundingClientRect().top]));
  const order = () => [...activeList.children].map((node) => node.dataset.key).filter((key) => before.has(key)).join();
  const oldOrder = order();
  keepPlace(".groups .card", () => {
    for (const { key, count, none, list, section } of sections) {
      const found = items.filter((s) => s.section === key);
      if (key === "active") {
        found.sort((a, b) => RANK[a.group] - RANK[b.group] || activeSpot(a) - activeSpot(b));
      }
      // Busy sessions would swap places at every refresh if sorted by time.
      if (key === "working") found.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
      if (key !== "active") section.hidden = !found.length; // Active stays, so you can drag into it
      setText(count, String(found.length));
      none.hidden = found.length > 0;
      // Only a box's name counts as its data here. What's in it is filled in below.
      sync(list, found.map((s) => (s.sessions ? { id: s.id, name: s.name, folder: s.folder, box: true } : s)), (s) => s.id,
        (s) => (s.box ? projectBox(s) : card(s)));
      found.forEach((s, i) => { if (s.sessions) fillBox(list.children[i], s); });
    }
  });
  if (order() !== oldOrder) glide(activeList, before);
  blinkTogether();
  const waiting = data.sessions.filter((s) => s.group === "needs" && !s.quiet).length;
  document.title = waiting ? `(${waiting}) Claude dashboard` : "Claude dashboard";
}

// ---------- searching every session ----------

let searchTimer = 0;
let searches = 0; // counts searches, so a slow answer can't replace a newer one
let lastFound = "";
const searchText = () => $("search").value.trim();

// Adds text with the searched words marked.
function addMarked(box, text, words) {
  const plain = text.replace(/[‘’]/g, "'").replace(/[“”]/g, '"');
  const any = new RegExp(words.map((word) => word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|"), "gi");
  let at = 0;
  for (const hit of plain.matchAll(any)) {
    box.append(text.slice(at, hit.index), make("mark", "", text.slice(hit.index, hit.index + hit[0].length)));
    at = hit.index + hit[0].length;
  }
  box.append(text.slice(at));
}

// The search bar stays out of the way until you press the button.
function openSearch(show) {
  $("find").setAttribute("aria-expanded", show);
  $("search-box").hidden = !show || away();
  if (show) return $("search").focus({ preventScroll: true });
  if ($("search").value) {
    $("search").value = "";
    $("search").dispatchEvent(new Event("input"));
  }
}
const searchShown = () => $("find").getAttribute("aria-expanded") === "true";
$("find").addEventListener("click", () => openSearch(!searchShown()));
$("search").addEventListener("keydown", (event) => {
  if (event.key !== "Escape") return;
  event.preventDefault();
  openSearch(false);
  $("find").focus({ preventScroll: true });
});

$("history").addEventListener("click", async () => {
  setText($("history-note"), "");
  await post("/api/history", {}).catch((problem) => setText($("history-note"), problem.message || "The history folder couldn’t be opened."));
});

// Results take the place of the list while there is something in the search bar.
function showSearch() {
  const searching = Boolean(searchText());
  $("results").hidden = away() || !searching;
  $("groups").hidden = $("below").hidden = away() || searching;
}

async function search() {
  clearTimeout(searchTimer);
  searchTimer = 0;
  const query = searchText();
  const mine = ++searches;
  if (!query) return;
  try {
    const text = await load(`/api/search?q=${encodeURIComponent(query)}`);
    if (mine !== searches || held || query + text === lastFound) return;
    if (!text) throw new Error("no search");
    const { found, total } = JSON.parse(text);
    const words = query.replace(/[‘’]/g, "'").replace(/[“”]/g, '"').split(/\s+/).sort((a, b) => b.length - a.length);
    keepPlace("#found-list .card", () => {
      sync($("found-list"), found.map((s) => ({ ...s, section: "found", words })), (s) => s.id, card);
    });
    const count = `${total} ${total === 1 ? "session" : "sessions"} found`;
    setText($("found"), total > found.length ? `${count}. Showing the best ${found.length}.` : total ? count : "No sessions found. Try fewer words.");
    $("found").className = "";
    lastFound = query + text;
    blinkTogether();
  } catch {
    if (mine !== searches) return;
    $("found-list").replaceChildren();
    setText($("found"), "Search isn’t working. Restart the dashboard and try again.");
    $("found").className = "problem";
    lastFound = "";
  }
}

$("search").addEventListener("input", () => {
  clearTimeout(searchTimer);
  searchTimer = 0;
  searches++; // whatever is on its way is out of date now
  showSearch();
  if (searchText()) searchTimer = setTimeout(search, 200);
  else {
    $("found-list").replaceChildren();
    setText($("found"), "");
    lastFound = "";
  }
});

// ---------- dragging sessions in and out of Active ----------

const DRAG_AFTER = 8; // pixels, so a hand that slips a little still counts as a click
const activeArea = sections.find((s) => s.key === "active").section;
const cardFor = (id) => document.querySelector(`${searchText() ? "#found-list" : ".groups"} .card[data-key="${id}"]`);
const inactiveArea = sections.find((s) => s.key === "inactive").section;
let press = null; // the card under the mouse button: { box, x, y, scroll, dragging }
let held = false; // swapping a card mid-click would lose the click, so refreshes wait
let blockClick = false; // letting go of a dragged card must not also open something
let presses = 0;
let pointer = { x: -1, y: -1, at: 0 }; // where the mouse is, and when it last really moved
let leftAt = 0; // when this window stopped being the front one

const moveCard = (id, active, before = "", focus = false) => change("/api/active", { id, active, before }, focus);

// Saves a change to one card, then shows the result.
async function change(path, body, focus = false) {
  const { id } = body;
  try {
    await post(path, body);
  } catch (problem) {
    const note = cardFor(id)?.querySelector(".meta");
    if (note) note.textContent = problem.message || "That couldn’t be saved.";
    return;
  }
  await refresh();
  if (searchText()) await search(); // the results say where each one is now
  if (focus) cardFor(id)?.querySelector(".more")?.focus({ preventScroll: true });
}

// Where the dragged card would land, or null if letting go would change nothing.
function dropPlace() {
  const area = activeArea.getBoundingClientRect();
  // New and Needs you sit above Active, so a card from there has to be brought down into it.
  if (["new", "needs"].includes(press.box.dataset.group) && pointer.y < area.top) return null;
  if (pointer.y > area.bottom) {
    const from = press.box.dataset.group;
    const over = !inactiveArea.hidden && pointer.y >= inactiveArea.getBoundingClientRect().top;
    return from === "active" || (over && from !== "inactive") ? { active: false } : null;
  }
  // Priority comes first, so a card can only be placed among those with the same status.
  const rank = (node) => RANK[node.dataset.status];
  const others = [...activeArea.querySelectorAll(".card, .project")].filter((node) => !node.closest(".project-list")).filter((node) => node !== press.box);
  const before = others.find((node) => {
    const box = node.getBoundingClientRect();
    return rank(node) === rank(press.box) && pointer.y < box.top + box.height / 2;
  });
  return { active: true, before, line: before ?? others.find((node) => rank(node) > rank(press.box)) };
}

function clearMarks() {
  document.querySelectorAll(".drop, .drop-before").forEach((node) => node.classList.remove("drop", "drop-before"));
}

function drawDrag() {
  press.box.style.transform = `translate(${pointer.x - press.x}px, ${pointer.y - press.y + scrollY - press.scroll}px)`;
  clearMarks();
  const place = dropPlace();
  if (place) (place.active ? activeArea : inactiveArea).classList.add("drop");
  place?.line?.classList.add("drop-before");
}

function startDrag() {
  press.box.classList.add("lifted");
  document.body.classList.add("dragging");
  // Holding a card near the top or bottom edge scrolls the page.
  // The card itself can make the page longer, so stop where the page ended to begin with.
  const end = document.documentElement.scrollHeight - innerHeight;
  press.dragging = setInterval(() => {
    const step = pointer.y < 60 ? -12 : pointer.y > innerHeight - 60 ? Math.min(12, Math.max(0, end - scrollY)) : 0;
    if (step) scrollBy({ top: step, behavior: "instant" });
    if (step) drawDrag();
  }, 16);
}

async function endPress(drop) {
  const ended = press;
  const place = drop && press?.dragging ? dropPlace() : null;
  press = null;
  if (!ended?.dragging) return;
  clearInterval(ended.dragging);
  clearMarks();
  document.body.classList.remove("dragging");
  blockClick = true;
  if (place) await moveCard(ended.box.dataset.key, place.active, place.before?.dataset.first ?? place.before?.dataset.key);
  ended.box.classList.remove("lifted");
  ended.box.style.transform = "";
}

function buttonReleased() {
  held = blockClick = false;
}

document.addEventListener("pointerdown", (event) => {
  held = true;
  blockClick = false;
  presses++;
  if (!$("menu").hidden && !event.target.closest?.("#menu")) {
    closeMenu();
    blockClick = true; // a click away only closes the menu, and doesn't open what's under it
    return;
  }
  const box = event.target.closest?.(".groups .card"); // search results stay put
  if (!box || event.button || event.pointerType === "touch" || event.target.closest("button")) return;
  if (box.closest(".project-list")) return; // these stay with their project; the three dots move them
  press = { box, x: event.clientX, y: event.clientY, scroll: scrollY, dragging: 0 };
}, true);
document.addEventListener("pointermove", (event) => {
  // Browsers can report the mouse again without it having moved, such as when a window wakes.
  if (event.clientX !== pointer.x || event.clientY !== pointer.y) {
    pointer = { x: event.clientX, y: event.clientY, at: Date.now() };
  }
  if (!event.buttons) {
    if (press) endPress(false); // the button was let go somewhere we couldn't see
    buttonReleased();
  }
  if (!press) return;
  if (!press.dragging && Math.hypot(pointer.x - press.x, pointer.y - press.y) > DRAG_AFTER) startDrag();
  if (press.dragging) drawDrag();
}, true);
for (const name of ["pointerup", "pointercancel"]) {
  document.addEventListener(name, () => {
    endPress(name === "pointerup");
    setTimeout(buttonReleased); // after the click, which comes next
  }, true);
}
addEventListener("click", (event) => {
  if (!blockClick) return;
  event.preventDefault();
  event.stopPropagation();
}, true);
document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || event.defaultPrevented) return;
  if (press) endPress(false);
  else if (away() && !document.querySelector("dialog[open]")) location.hash = ""; // back to the list
});
document.documentElement.addEventListener("pointerleave", () => { pointer.at = 0; });

// ---------- making every click count ----------

// Opening a session brings Claude's main window forward. On a Mac, the next click here can be
// used up just waking this window. The sign of that: the mouse moved onto a card while another
// window was in front, stopped, and then this window woke without a click arriving. Coming back
// with the keyboard doesn't move the mouse, so it doesn't count. Only opening is ever done this way.
addEventListener("blur", () => { leftAt = Date.now(); });
addEventListener("focus", () => {
  const before = presses;
  const spot = pointer;
  if (spot.at <= leftAt || Date.now() - spot.at > 1500) return;
  setTimeout(() => {
    const moved = Math.hypot(pointer.x - spot.x, pointer.y - spot.y) > 5;
    if (!pointer.at || moved || open || presses !== before) return;
    const target = document.elementFromPoint(spot.x, spot.y);
    if (!target?.closest("button")) target?.closest(".card h3 a")?.click();
  }, 200);
});

// ---------- one conversation ----------

// Web links work. Links to files or other sessions can't open from here, so show just their name.
function linkOrName(label, address) {
  if (!/^https?:\/\//i.test(address)) return label;
  const link = make("a", "link", label);
  link.href = address;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  return link;
}

// An address may contain one level of brackets, like .../Foo_(bar)
const LINK = String.raw`\[[^\]\n]+\]\((?:[^()\s]|\([^()\s]*\))+\)`;
const PIECES = new RegExp("(`[^`\\n]+`|\\*\\*[^*\\n]+\\*\\*|^#{1,6} .+$|" + LINK + ")", "m");
const IS_LINK = new RegExp(`^${LINK}$`);

// Bold text and headings can hold links and code, so they are formatted the same way inside.
function addFormatted(box, text) {
  for (const piece of text.split(PIECES)) {
    const middle = piece.indexOf("](");
    if (IS_LINK.test(piece)) box.append(linkOrName(piece.slice(1, middle), piece.slice(middle + 2, -1)));
    else if (/^`[^`\n]+`$/.test(piece)) box.append(make("code", "", piece.slice(1, -1)));
    else if (/^\*\*[^*\n]+\*\*$/.test(piece)) addFormatted(box.appendChild(make("strong")), piece.slice(2, -2));
    else if (/^#{1,6} .+$/.test(piece)) {
      addFormatted(box.appendChild(make("strong")), piece.replace(/^#+ /, "").replace(/\*\*/g, ""));
    } else box.append(piece);
  }
}

// Handles the formatting Claude uses most: code blocks, headings, bold, links and inline code.
function formatted(text) {
  const box = make("div", "text");
  text.split(/^[ \t]*```.*$/m).forEach((part, i) => {
    if (i % 2) box.append(make("pre", "", part.replace(/^\n|\n$/g, "")));
    else addFormatted(box, part);
  });
  return box;
}

function message(m) {
  if (m.who === "tools") return make("p", "tool-note", m.text);
  const box = make("article", `message ${m.who}`);
  box.append(make("span", m.who === "other" ? "from" : "sr-only", NAMES[m.who]), formatted(m.text));
  if (m.time) box.append(timeTag(m.time));
  return box;
}

function drawHead(s) {
  const meta = make("p", "meta", `${s.folder} · ${reasonText(s)}`);
  const below = make("div", "below");
  if (s.tokens) below.append(tokenText(s.tokens));
  if (s.inApp) below.append(quietButton("Open in Claude", () => openInClaude(s.id, meta)));
  const heading = make("h2", "", s.name);
  heading.title = s.title;
  $("session-head").replaceChildren(heading, meta);
  if (s.question) $("session-head").append(make("p", "question", s.question));
  $("session-head").append(below);
  document.title = s.name;
}

function drawSession(data) {
  // Follow new messages only if you are at the very end.
  const follow = open.size === null || innerHeight + scrollY > document.documentElement.scrollHeight - 30;

  keepPlace("#messages > *", () => {
    const head = JSON.stringify(data.card);
    if (data.card && head !== open.head) {
      drawHead(data.card);
      open.head = head;
    }
    if (data.messages) {
      const none = !data.messages.length;
      sync($("messages"), none ? [{ who: "tools", text: "No messages yet." }] : data.messages, (m, i) => i, message);
      open.size = data.size;
    }
  });

  if (follow) scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
}

async function post(path, body) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const answer = await response.json();
  if (!response.ok) throw new Error(answer.error);
  return answer;
}

// ---------- the history page ----------

const RANGES = [["10m", "10 minutes"], ["30m", "30 minutes"], ["1h", "hour"], ["3h", "3 hours"], ["6h", "6 hours"], ["24h", "24 hours"], ["7d", "7 days"], ["30d", "30 days"]];
const CHART = { w: 700, h: 118, // the width is set to the space there is, so labels keep their size
  left: 38, right: 8, top: 8, bottom: 20 };
const PRESSURES = ["Normal", "High", "Critical"];
const STRESS = ["Fine", "Stressed", "Very stressed"];
const HEATS = ["Normal", "Warm", "Hot"];
let histRange = "24h";
try { if (RANGES.some(([key]) => key === localStorage.getItem("range"))) histRange = localStorage.getItem("range"); } catch { /* fine */ }
let histAt = 0;      // when the history was last asked for
let histShown = "";
let hist = null;     // what the page is showing
let cursors = [];    // the line that follows the mouse, one per graph
let picks = [];      // the shading for a stretch you clicked, one per graph

for (const [key, label] of RANGES) $("hist-range").append(new Option(`Last ${label}`, key, false, key === histRange));
$("hist-range").addEventListener("change", (event) => {
  histRange = event.target.value;
  try { localStorage.setItem("range", histRange); } catch { /* fine */ }
  histAt = 0;
  refresh();
});

// A round number just above the biggest value, so the scale reads easily.
function roundUp(value) {
  const power = 10 ** Math.floor(Math.log10(value));
  return [1, 2, 2.5, 5, 10].map((n) => n * power).find((n) => n >= value);
}

function axisTime(seconds, span) {
  const when = new Date(seconds * 1000);
  if (span <= 86400) return when.toLocaleTimeString([], { hour: "numeric", ...(span < 4 * 3600 && { minute: "2-digit" }) });
  return when.toLocaleDateString([], { month: "short", day: "numeric" });
}

const atTime = (seconds) => new Date(seconds * 1000).toLocaleString([], { weekday: "short", hour: "numeric", minute: "2-digit" });

function chart(spec) {
  const { w, h, left, right, top, bottom } = CHART;
  const { start, end, step } = hist;
  const x = (t) => left + ((t - start) / (end - start)) * (w - left - right);
  const values = spec.values ?? hist.points.map((p) => p[spec.key]).filter((v) => v != null);
  const max = spec.max ?? roundUp(Math.max(spec.least ?? 1, ...values));
  const min = spec.min ?? 0; // where the scale starts; anything lower sits on the bottom line
  const y = (v) => top + (1 - (Math.max(v, min) - min) / (max - min)) * (h - top - bottom);
  const box = make("figure", "chart-box");
  const head = make("figcaption", "chart-head");
  head.append(make("span", "", spec.title));
  if (values.length) head.append(make("span", "meta", spec.peak ? spec.peak(Math.max(...values)) : ""));
  const svg = shape("svg", { viewBox: `0 0 ${w} ${h}`, role: "img", "aria-label": spec.title }, "chart");
  for (const tick of [min, (min + max) / 2, max]) {
    svg.append(shape("line", { x1: left, x2: w - right, y1: y(tick), y2: y(tick) }, "grid"));
    const label = shape("text", { x: left - 6, y: y(tick) + 4, "text-anchor": "end" }, "axis");
    label.textContent = `${+tick.toFixed(1)}${spec.unit}`;
    svg.append(label);
  }
  const span = end - start;
  for (let i = 0; i <= 4; i++) {
    const t = start + (span * i) / 4;
    const label = shape("text", { x: x(t), y: h - 5, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle" }, "axis");
    label.textContent = i === 4 ? "now" : axisTime(t, span);
    svg.append(label);
  }
  // Orange and red shading behind the line where memory was short.
  if (spec.shade) {
    for (const p of hist.points) {
      const level = p[spec.shade];
      if (level) svg.append(shape("rect", { x: x(p.t), y: top, width: Math.max(1, x(p.t + step) - x(p.t)), height: h - top - bottom }, `shade level-${level}`));
    }
  }
  for (const level of spec.lines ?? []) {
    svg.append(shape("line", { x1: left, x2: w - right, y1: y(level.at), y2: y(level.at) }, `limit-line level-${level.level}`));
  }
  if (spec.bars) {
    for (const p of hist.points) {
      if (!p[spec.key]) continue;
      svg.append(shape("rect", { x: x(p.t), y: y(p[spec.key]), width: Math.max(1, x(p.t + step) - x(p.t) - 0.6), height: y(0) - y(p[spec.key]) }, `bar ${spec.className}`));
    }
  } else if (spec.steps) {
    for (const [name, className] of spec.steps) {
      const points = hist.usageLines.filter((p) => p.limit === name);
      if (!points.length) continue;
      let path = `M${x(points[0].t).toFixed(1)},${y(points[0].percent).toFixed(1)}`;
      for (const p of points.slice(1)) path += `H${x(p.t).toFixed(1)}V${y(p.percent).toFixed(1)}`;
      path += `H${x(end).toFixed(1)}`;
      svg.append(shape("path", { d: path }, `line ${className}`));
    }
  } else {
    // A gap in the saved readings (the dashboard wasn't running) stays a gap.
    let line = "";
    let area = "";
    let last = null;
    for (const p of hist.points) {
      const v = p[spec.key];
      if (v == null) continue;
      const [px, py] = [x(p.t + step / 2).toFixed(1), y(v).toFixed(1)];
      if (last && p.t - last.t <= step * 2.5) {
        line += `L${px},${py}`;
        area += `L${px},${py}`;
      } else {
        if (last) area += `L${last.x},${y(min).toFixed(1)}Z`;
        line += `M${px},${py}`;
        area += `M${px},${y(min).toFixed(1)}L${px},${py}`;
      }
      last = { t: p.t, x: px };
    }
    if (last) area += `L${last.x},${y(min).toFixed(1)}Z`;
    svg.append(shape("path", { d: area }, `area ${spec.className}`), shape("path", { d: line }, `line ${spec.className}`));
  }
  const pick = shape("rect", { x: 0, y: top, width: 0, height: h - top - bottom }, "pick");
  const cursor = shape("line", { x1: 0, x2: 0, y1: top, y2: h - bottom }, "cursor");
  pick.style.display = cursor.style.display = "none";
  svg.append(pick, cursor);
  picks.push({ node: pick, x });
  cursors.push({ node: cursor, x });
  followMouse(svg);
  if (spec.legend) {
    const legend = make("span", "legend");
    for (const [label, className] of spec.legend) legend.append(make("span", `key ${className}`, label));
    head.append(legend);
  }
  box.append(head, svg);
  return box;
}

function followMouse(svg) {
  const { w, left, right } = CHART;
  const { start, end } = hist;
  svg.addEventListener("pointermove", (event) => {
    const box = svg.getBoundingClientRect();
    const t = start + (((event.clientX - box.left) / box.width) * w - left) / (w - left - right) * (end - start);
    pointAt(Math.min(end, Math.max(start, t)));
  });
  svg.addEventListener("pointerleave", () => pointAt(null));
}

// Like atTime, with the date too once a weekday could mean more than one day.
const thenTime = (seconds) => (hist.end - hist.start < 7 * 86400 ? atTime(seconds)
  : new Date(seconds * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }));

// Follows the mouse across every graph at once, and says what was going on at that moment.
function pointAt(t) {
  const point = t == null ? null : hist.points.reduce((best, p) => (
    !best || Math.abs(p.t + hist.step / 2 - t) < Math.abs(best.t + hist.step / 2 - t) ? p : best), null);
  const near = point && Math.abs(point.t + hist.step / 2 - t) <= hist.step * 2;
  for (const { node, x } of cursors) {
    node.style.display = near ? "" : "none";
    if (near) { node.setAttribute("x1", x(point.t + hist.step / 2)); node.setAttribute("x2", x(point.t + hist.step / 2)); }
  }
  const under = document.querySelector(".strip-time");
  if (under) setText(under, t == null ? "" : `${thenTime(near ? point.t : t)} · ${near && point.level != null ? STRESS[point.level] : "nothing saved"}`);
  if (!near) return setText($("hist-detail"), hist.points.length ? "Rest the mouse on a graph to see what was going on then." : "");
  const facts = [];
  if (point.mem != null) facts.push(`Memory ${point.mem}%` + (point.pressure != null ? ` (${PRESSURES[point.pressure]})` : ""));
  if (point.cpu != null) facts.push(`Processor ${Math.round(point.cpu)}%` + (point.busy ? `, mostly ${point.busy}` : ""));
  if (point.big) facts.push(`Most memory: ${point.big}`);
  if (point.claude != null) facts.push(`Claude ${point.claude} GB`);
  if (point.temp != null) facts.push(`Temp ${point.temp}°${hist.tempUnit}`);
  else if (point.heat) facts.push(`Temp ${HEATS[point.heat]}`);
  let text = `${thenTime(point.t)}${hist.step > 60 ? ` (busiest moment of ${Math.round(hist.step / 60)} min)` : ""}: ${facts.join(" · ") || "no Mac reading"}`;
  if (point.working) text += `\nWorking: ${point.names.join(", ")}${point.working > point.names.length ? ` and ${point.working - point.names.length} more` : ""}`;
  setText($("hist-detail"), text);
}

function pickStretch(episode, node) {
  document.querySelectorAll(".episode.picked").forEach((other) => other.classList.remove("picked"));
  node.classList.add("picked");
  for (const { node: pick, x } of picks) {
    pick.style.display = "";
    pick.setAttribute("x", x(episode.start));
    pick.setAttribute("width", Math.max(2, x(episode.end) - x(episode.start)));
  }
  pointAt(episode.start);
  $("hist-charts").scrollIntoView({ behavior: "smooth", block: "start" });
}

function stressStrip() {
  const { w, left, right } = CHART;
  const { start, end, step } = hist;
  const x = (t) => left + ((t - start) / (end - start)) * (w - left - right);
  const box = make("figure", "chart-box strip-box");
  const head = make("figcaption", "chart-head");
  head.append(make("span", "", "Stress"));
  const legend = make("span", "legend");
  legend.append(make("span", "key level-0", "Fine"), make("span", "key level-1", "Stressed"), make("span", "key level-2", "Very stressed"));
  head.append(legend);
  const svg = shape("svg", { viewBox: `0 0 ${w} 16`, role: "img", "aria-label": "How stressed your Mac was over time" }, "chart strip");
  svg.append(shape("rect", { x: left, y: 3, width: w - left - right, height: 10, rx: 3 }, "strip-empty"));
  const known = hist.points.filter((p) => p.level != null);
  known.forEach((p, i) => {
    // Readings come a little over a minute apart, so a single missed one isn't a gap.
    const next = known[i + 1]?.t;
    const until = Math.min(end, next && next - p.t < step * 2.5 ? next : p.t + step);
    svg.append(shape("rect", { x: x(p.t), y: 3, width: Math.max(1, x(until) - x(p.t)), height: 10 }, `strip-part level-${p.level}`));
  });
  const pick = shape("rect", { x: 0, y: 0, width: 0, height: 16 }, "pick");
  const cursor = shape("line", { x1: 0, x2: 0, y1: 0, y2: 16 }, "cursor");
  pick.style.display = cursor.style.display = "none";
  svg.append(pick, cursor);
  picks.push({ node: pick, x });
  cursors.push({ node: cursor, x });
  followMouse(svg);
  box.append(head, svg, make("p", "meta strip-time"));
  return box;
}

function minutes(m) {
  if (m < 60) return `${m} min`;
  return `${Math.floor(m / 60)} hr` + (m % 60 ? ` ${m % 60} min` : "");
}

function episodeItem(episode) {
  const box = make("article", `episode level-${episode.level}`);
  const length = Math.round((episode.end - episode.start) / 60);
  const top = make("p", "title");
  const name = make("button", "episode-time", `${atTime(episode.start)} to ${new Date(episode.end * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}`);
  name.type = "button";
  name.title = "Show this on the graphs";
  name.addEventListener("click", () => pickStretch(episode, box));
  top.append(name, make("span", "meta", `${minutes(length)} · ${episode.level === 2 ? "very stressed" : "stressed"}`));
  box.append(top);
  for (const cause of episode.causes) box.append(make("p", "cause", cause));
  if (episode.sessions.length) {
    box.append(make("p", "meta then", "What Claude was doing then:"));
    for (const s of episode.sessions) {
      const item = make("div", "doing");
      const name = make("p");
      name.append(make("strong", "", s.name));
      if (s.tokens) name.append(make("span", "meta", ` · ${short(s.tokens)} tokens`));
      item.append(name);
      const list = make("ul");
      for (const text of s.doing ?? []) addFormatted(list.appendChild(make("li")), text);
      if (list.children.length) item.append(list);
      box.append(item);
    }
    if (episode.more) box.append(make("p", "meta", `And ${plural(episode.more, "more session")}.`));
  } else {
    box.append(make("p", "meta", "No session was saved as working then, so it was probably something else on your Mac."));
  }
  return box;
}

const SPENT_ROWS = 6;
function drawSpent({ list, total, start, sure }) {
  setText($("spent-title"), `Where your usage went ${sure ? `since ${atTime(start)}, when your week began` : "in the last 7 days"}`);
  const rows = list.slice(0, SPENT_ROWS);
  const rest = list.slice(SPENT_ROWS);
  if (rest.length) rows.push({ name: "Everything else", tokens: rest.reduce((sum, p) => sum + p.tokens, 0), sessions: rest.map((p) => p.name) });
  sync($("spent"), rows.length ? rows.map((p) => ({ ...p, total })) : [{ name: "" }], (p) => p.name, (p) => {
    if (!p.name) return make("p", "meta", "Nothing yet this week.");
    const box = make("div", "spent-row");
    const top = make("p");
    const share = (100 * p.tokens) / p.total;
    top.append(make("strong", "", p.name), make("span", "meta", `${share < 1 ? "under 1" : Math.round(share)}% · ${short(p.tokens)} tokens`));
    const track = make("div", "track");
    const fill = make("div");
    fill.style.width = `${Math.max(1, share)}%`;
    track.append(fill);
    const more = p.sessions.length - 3;
    box.append(top, track, make("p", "meta", p.sessions.slice(0, 3).join(", ") + (more > 0 ? ` and ${more} more` : "")));
    return box;
  });
}

function drawHistory(data) {
  hist = data;
  drawSpent(data.projects);
  CHART.w = Math.min(900, Math.max(300, $("hist-charts").clientWidth || 700));
  cursors = [];
  picks = [];
  const label = RANGES.find(([key]) => key === data.range)[1];
  if (!data.saved) {
    setText($("hist-summary"), `Nothing saved from the last ${label} yet. The dashboard saves a reading every minute while it runs.`);
  } else if (data.episodes.length) {
    setText($("hist-summary"), `Your Mac was stressed ${plural(data.episodes.length, "time")} in the last ${label}, ${minutes(data.stressedMinutes)} in all. Click one below to see it on the graphs.`);
  } else {
    setText($("hist-summary"), `No stress in the last ${label}. Your Mac had it easy.`);
  }
  const claudeMax = Math.max(0, ...data.points.map((p) => p.claude ?? 0));
  $("hist-charts").replaceChildren(
    stressStrip(),
    chart({ key: "mem", title: "Memory used", unit: "%", max: 100, className: "c-mem", shade: "pressure",
      peak: (v) => `Peak ${v}%`, legend: [["High pressure", "level-1"], ["Critical", "level-2"]] }),
    chart({ key: "cpu", title: "Processor", unit: "%", max: 100, className: "c-cpu",
      lines: [{ at: 70, level: 1 }, { at: 90, level: 2 }], peak: (v) => `Peak ${Math.round(v)}%` }),
    chart({ key: "temp", title: "Temp", unit: "°", className: "c-temp",
      ...(data.tempUnit === "F" ? { min: 90, max: 230 } : { min: 30, max: 110 }), // as on the Temp slider
      lines: data.tempPoints.map((at, i) => ({ at, level: ["watch", 1, 2][i] })), peak: (v) => `Peak ${v}°${data.tempUnit}` }),
    chart({ key: "claude", title: "Claude’s memory", unit: " GB", least: Math.max(1, claudeMax), className: "c-claude",
      peak: (v) => `Peak ${v} GB` }),
    chart({ key: "working", title: "Sessions working", unit: "", least: 2, className: "c-working", bars: true,
      peak: (v) => `Up to ${v} at once` }),
    chart({ key: "usage", title: "Plan usage", unit: "%", max: 100, steps: [["5-hour", "c-five"], ["Weekly", "c-week"]],
      values: data.usageLines.map((p) => p.percent), legend: [["5-hour", "c-five"], ["Weekly", "c-week"]] }),
  );
  pointAt(null);
  sync($("hist-episodes"), data.episodes.length ? data.episodes : [{ none: true }], (e) => (e.none ? "none" : e.start), (e) => (
    e.none ? make("p", "meta", data.saved ? "None in this stretch." : "") : episodeItem(e)));
}

let resizing = 0;
addEventListener("resize", () => {
  clearTimeout(resizing);
  resizing = setTimeout(() => { if (historyView && hist && $("hist-charts").clientWidth !== CHART.w) drawHistory(hist); }, 150);
});

async function refreshHistory() {
  if (Date.now() - histAt < 60000 && histShown.startsWith(histRange + "|")) return;
  histAt = Date.now();
  const range = histRange;
  const text = await load(`/api/history-data?range=${range}`);
  if (!historyView || range !== histRange || !text) return;
  const data = JSON.parse(text);
  useTheme(data.theme);
  usage = data.usage;
  if (histShown !== `${range}|${text}`) {
    histShown = `${range}|${text}`;
    drawHistory(data);
  }
}

// ---------- the daily recap ----------

let recapAgo = 0;
let recapAt = 0;
let recapShown = "";

function drawRecapDays() {
  $("recap-days").replaceChildren(...[0, 1, 2, 3, 4, 5, 6].map((ago) => {
    const day = new Date(Date.now() - 5 * 3600000); // days begin at 5 AM
    day.setDate(day.getDate() - ago);
    const tab = make("button", "tab", ago === 0 ? "Today" : ago === 1 ? "Yesterday" : day.toLocaleDateString([], { weekday: "short" }));
    tab.type = "button";
    tab.title = day.toLocaleDateString([], { weekday: "long", month: "long", day: "numeric" });
    tab.setAttribute("aria-pressed", ago === recapAgo);
    tab.addEventListener("click", () => { recapAgo = ago; recapAt = 0; drawRecapDays(); refresh(); });
    return tab;
  }));
}

async function refreshRecap() {
  if (Date.now() - recapAt < 30000) return;
  recapAt = Date.now();
  const ago = recapAgo;
  const text = await load(`/api/recap?ago=${ago}`);
  if (!recapView || ago !== recapAgo || !text) return;
  const data = JSON.parse(text);
  useTheme(data.theme);
  usage = data.usage;
  if (recapShown === text) return;
  recapShown = text;
  const t = data.totals;
  setText($("recap-totals"), t.sessions ? [plural(t.sessions, "session"), plural(t.typed, "message") + " from you",
    `${short(t.tokens)} tokens`, t.commits ? plural(t.commits, "commit") : ""].filter(Boolean).join(" · ") : "Nothing that day.");
  sync($("recap-done"), data.done, (d) => d.id, doneItem);
}

// ---------- keeping the page up to date ----------

async function load(path) {
  const response = await fetch(path, { signal: AbortSignal.timeout(20000) });
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(response.status);
  return response.text();
}

async function refresh() {
  clearTimeout(timer);
  const current = open;
  let message = "";
  let problem = false;
  try {
    if (historyView) {
      await refreshHistory();
    } else if (recapView) {
      await refreshRecap();
    } else if (periodView) {
      await refreshWindow();
    } else if (current) {
      const text = await load(`/api/session?id=${current.id}&size=${current.size ?? ""}`);
      if (open !== current) return;
      if (text) {
        const data = JSON.parse(text);
        useTheme(data.theme);
        usage = data.usage;
        drawSession(data);
      }
      else $("messages").replaceChildren(make("p", "tool-note", "This session can’t be found."));
    } else {
      const text = await load("/api/sessions");
      if (open !== current) return;
      // Redraw only when something changed, so selected text stays selected.
      if (text !== lastList && !held) {
        const data = JSON.parse(text);
        useTheme(data.theme);
        usage = data.usage;
        drawMac(data.mac);
        drawNotify(data.notifications);
        drawList(data);
        lastList = text;
      }
      if (!searchTimer) search();
    }
    drawUsage();
    drawClocks();
    blinkTogether();
    document.querySelectorAll("time").forEach((t) => setText(t, ago(Number(t.dataset.at))));
  } catch {
    if (recapView) recapAt = 0; // try again at the next update
    if (open !== current || historyView) {
      if (historyView) setText($("hist-summary"), "The history can’t be read right now. Is the dashboard still running?");
      if (open !== current) return;
    }
    message = "Can’t reach the dashboard program. What you see may be old. Is it still running?";
    problem = true;
  }
  setText($("state"), message);
  $("state").className = problem ? "problem" : "";
  clearTimeout(timer);
  timer = setTimeout(refresh, REFRESH_MS);
}

// ---------- swiping past the top to refresh ----------

const PULL = 60; // pixels past the top that count as asking for it
let pull = { at: 0, far: 0, ready: false };
let pullTimer = 0;

// In the dashboard's own window, the part you pull into view past the top is the green inside the Mac squares.
// The window draws that part, so it's told the color. Past the bottom it keeps its usual one.
let greenTop = null;
function setGreenTop(on) {
  if (on === greenTop) return;
  greenTop = on;
  const mixed = getComputedStyle($("pulled")).textDecorationColor; // "color(srgb 0.1 0.2 0.1)" or "rgb(28, 48, 31)"
  const scale = mixed.startsWith("rgb") ? 1 : 255;
  const color = on ? mixed.match(/[\d.]+/g).slice(0, 3).map((part) => part * scale) : [];
  window.webkit?.messageHandlers?.pastTop?.postMessage(color);
}
setGreenTop(false);

addEventListener("wheel", (event) => {
  const now = Date.now();
  if (event.deltaY < 0 && scrollY < innerHeight && scrollY + innerHeight <= document.documentElement.scrollHeight) setGreenTop(true);
  else if (event.deltaY > 0 && scrollY >= 0) setGreenTop(false);
  // Scrolling comes as a stream of events. A new swipe has to start at the top, so scrolling
  // up quickly from further down doesn't refresh when it gets there.
  if (now - pull.at > 200) pull = { far: 0, ready: scrollY <= 0 };
  pull.at = now;
  if (!pull.ready || event.ctrlKey || press || document.querySelector("dialog[open]")) return;
  if (scrollY > 0 || event.deltaY > 0) { pull.ready = false; return; }
  if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
  pull.far -= event.deltaY * (event.deltaMode ? 20 : 1); // some mice count in lines
  if (pull.far < PULL) return;
  pull.ready = false; // once for each swipe
  refreshNow();
}, { passive: true });

async function refreshNow() {
  clearTimeout(pullTimer);
  $("pulled").hidden = true;
  try { await post("/api/refresh", {}); } catch { /* the refresh below says what's wrong */ }
  windowAt = histAt = recapAt = tokensAt = 0;
  await refresh();
  if ($("state").className) return; // it says what's wrong
  $("pulled").hidden = false;
  clearTimeout(pullTimer);
  pullTimer = setTimeout(() => { $("pulled").hidden = true; }, 1800);
}

function route() {
  const id = location.hash.slice(1);
  if (!away()) listScroll = scrollY;
  open = /^[0-9a-f-]{36}$/.test(id) ? { id, size: null } : null;
  historyView = id === "history";
  recapView = id === "recap";
  periodView = id === "period";
  $("footer").hidden = $("mac-box").hidden = $("find").hidden = $("projects").hidden = away();
  $("search-box").hidden = away() || !searchShown();
  showSearch();
  $("session").hidden = !open;
  $("history-page").hidden = !historyView;
  $("recap-page").hidden = !recapView;
  $("period-page").hidden = !periodView;
  $("note-dialog").close();
  $("project-dialog").close();
  $("push-dialog").close();
  closeMenu();
  $("reset").hidden = true; // drawn again with the next update, if it belongs
  if (historyView) { histAt = 0; histShown = ""; document.title = "History · Claude dashboard"; }
  if (periodView) { windowAt = 0; document.title = "Period history · Claude dashboard"; }
  if (recapView) { recapAgo = recapAt = 0; recapShown = ""; $("recap-done").replaceChildren(); setText($("recap-totals"), "Loading…"); drawRecapDays(); document.title = "Daily recap · Claude dashboard"; }
  lastList = "";
  if (open) {
    $("session-head").replaceChildren();
    $("messages").replaceChildren(make("p", "tool-note", "Loading…"));
  }
  scrollTo({ top: away() ? 0 : listScroll, behavior: "instant" });
  refresh();
}
history.scrollRestoration = "manual";
addEventListener("hashchange", route);
route();

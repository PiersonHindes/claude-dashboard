// Everything from a session is shown with textContent, so it can never run as code.
const REFRESH_MS = 3000;
const GROUPS = [
  ["new", "New", ""], // sections other than Active are hidden when empty
  ["needs", "Needs you", ""],
  ["active", "Active", "Drag sessions here to keep them at the top."],
  ["working", "Working", ""],
  ["done", "Finished or idle", ""],
];
// The order inside Active: what needs you, then what has finished, then what is still going.
const RANK = { needs: 0, done: 1, working: 2 };
const NAMES = { you: "You", claude: "Claude", other: "Sent to Claude" };
const $ = (id) => document.getElementById(id);

let lastList = "";
let open = null;   // the session being read: { id, size, head, follow }
let timer = 0;
let listScroll = 0; // where the list was, for coming back to it
const drafts = {}; // unsent text, kept per session
const returned = new Set(); // failed prompts already put back in the box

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
$("mac-bars").addEventListener("click", () => { showMac(true); $("mac-less").focus({ preventScroll: true }); });
$("mac-less").addEventListener("click", () => { showMac(false); $("mac-bars").focus({ preventScroll: true }); });
try { showMac(localStorage.getItem("mac") === "all"); } catch { showMac(false); }

function macTile(item) {
  const box = make("div", `tile ${item.level}`);
  box.append(make("p", "", item.name), make("p", "value", item.value), make("p", "", item.detail));
  box.title = item.more;
  return box;
}

function drawMac(mac) {
  // A warning takes up room, so hold on to what you're looking at when one comes or goes.
  keepPlace("main:not([hidden]) .card", () => {
    $("mac").hidden = !mac.tiles.length;
    sync($("mac-warnings"), mac.warnings, (warning) => warning.kind, (warning) => make("p", "", warning.text));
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
}

// ---------- the list of sessions ----------

const reasonText = (s) => s.reason + (s.guess ? " (best guess)" : "");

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

function card(s) {
  const box = make("article", `card ${s.group}`);
  box.dataset.group = s.section;
  if (s.open) box.classList.add("open"); // the one you have on screen in Claude
  box.dataset.status = s.group;
  box.dataset.spot = `${s.section} ${s.group}`;
  if (s.section === "active" && s.group === "done" && s.label !== "Stopped") box.classList.add("finished");
  const meta = make("p", "meta");
  meta.append(make("span", "status", s.label), ` · ${s.project}` + (s.group === "needs" ? ` · ${reasonText(s)}` : ""));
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
  const actions = make("div", "actions");
  const isActive = s.section === "active";
  const move = quietButton(isActive ? "Remove" : "Add to Active", () => moveCard(s.id, !isActive, "", true));
  if (isActive) move.setAttribute("aria-label", "Remove from Active");
  if (!isNew && s.section !== "found") actions.append(move);
  if (s.inApp) actions.append(quietButton("Read or prompt here", () => { location.hash = s.id; }));
  below.append(actions);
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
$("groups").append(...sections.map((s) => s.section));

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

function drawList(data) {
  // Each session is shown once: in Active, in New, or else by its status.
  const place = (s) => (data.active.includes(s.id) ? "active" : data.new.includes(s.id) ? "new" : s.group);
  const all = data.sessions.map((s) => ({ ...s, section: place(s), open: s.id === data.focused }));
  const activeList = sections.find((s) => s.key === "active").list;
  const before = new Map([...activeList.children].map((node) => [node.dataset.key, node.getBoundingClientRect().top]));
  const order = () => [...activeList.children].map((node) => node.dataset.key).filter((key) => before.has(key)).join();
  const oldOrder = order();
  keepPlace("#groups .card", () => {
    for (const { key, count, none, list, section } of sections) {
      const found = all.filter((s) => s.section === key);
      if (key === "active") {
        found.sort((a, b) => RANK[a.group] - RANK[b.group] || data.active.indexOf(a.id) - data.active.indexOf(b.id));
      }
      // Busy sessions would swap places at every refresh if sorted by time.
      if (key === "working") found.sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
      if (key !== "active") section.hidden = !found.length; // Active stays, so you can drag into it
      setText(count, String(found.length));
      none.hidden = found.length > 0;
      sync(list, found, (s) => s.id, card);
    }
  });
  if (order() !== oldOrder) glide(activeList, before);
  blinkTogether();
  setText($("hidden"), data.hidden ? `${data.hidden} ${data.hidden === 1 ? "session" : "sessions"} from more than 48 hours ago ${data.hidden === 1 ? "isn’t" : "aren’t"} listed. Search to find older ones.` : "");
  const waiting = data.sessions.filter((s) => s.group === "needs").length;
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
  $("search-box").hidden = !show || Boolean(open);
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
  $("results").hidden = Boolean(open) || !searching;
  $("groups").hidden = Boolean(open) || searching;
  $("hidden").hidden = searching;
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
const cardFor = (id) => document.querySelector(`.card[data-key="${id}"]`);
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
  if (focus) cardFor(id)?.querySelector("button")?.focus({ preventScroll: true });
}

// Where the dragged card would land, or null if letting go would change nothing.
function dropPlace() {
  const area = activeArea.getBoundingClientRect();
  // New and Needs you sit above Active, so a card from there has to be brought down into it.
  if (["new", "needs"].includes(press.box.dataset.group) && pointer.y < area.top) return null;
  if (pointer.y > area.bottom) {
    return press.box.dataset.group === "active" ? { active: false } : null;
  }
  // Priority comes first, so a card can only be placed among those with the same status.
  const rank = (node) => RANK[node.dataset.status];
  const others = [...activeArea.querySelectorAll(".card")].filter((node) => node !== press.box);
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
  if (place?.active) activeArea.classList.add("drop");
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
  if (place) await moveCard(ended.box.dataset.key, place.active, place.before?.dataset.key);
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
  const box = event.target.closest?.("#groups .card"); // search results stay put
  if (!box || event.button || event.pointerType === "touch" || event.target.closest("button")) return;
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
document.addEventListener("keydown", (event) => { if (event.key === "Escape" && press) endPress(false); });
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
  const running = Boolean(data.job?.running);
  // Follow new messages only if you are at the very end, or have just sent one.
  const follow = open.size === null || open.follow || innerHeight + scrollY > document.documentElement.scrollHeight - 30;

  keepPlace("#messages > *", () => {
    const head = JSON.stringify(data.card);
    if (data.card && head !== open.head) {
      drawHead(data.card);
      open.head = head;
    }
    if (data.messages) {
      const none = !data.messages.length && !running;
      sync($("messages"), none ? [{ who: "tools", text: "No messages yet." }] : data.messages, (m, i) => i, message);
      open.size = data.size;
    }
  });

  // If a prompt never reached Claude, give it back so it can be sent again.
  const unsent = !running && data.job?.unsent;
  if (unsent && !returned.has(data.job.started) && !$("prompt").value) {
    returned.add(data.job.started);
    $("prompt").value = drafts[open.id] = unsent;
  }

  const busy = running || (data.live && data.card?.group === "working");
  let note = "";
  if (running) note = "Claude is working on your prompt…";
  else if (data.job?.problem) note = data.job.problem;
  else if (data.job?.stopped) note = "You stopped this reply.";
  else if (busy) note = "This session is busy. You can send a prompt when it finishes.";
  setText($("job"), note);
  $("job").className = data.job?.problem && !running ? "problem" : "";
  $("copy-note").hidden = !data.live || busy;
  $("stop").hidden = !running;
  if (!open.sending) $("send").disabled = busy;
  setText($("send"), data.live ? "Send to a copy" : "Send");

  if (follow) scrollTo({ top: document.documentElement.scrollHeight, behavior: "instant" });
  if (data.messages || !running) open.follow = false;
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

$("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  const current = open;
  if ($("send").disabled) return;
  current.sending = true;
  $("send").disabled = true;
  $("send-error").textContent = "";
  try {
    const { id } = await post("/api/send", { id: current.id, prompt: $("prompt").value, mode: $("mode").value });
    delete drafts[current.id];
    if (open === current) {
      $("prompt").value = "";
      if (id !== current.id) location.hash = id; // the copy
      else current.follow = true;
    }
  } catch (problem) {
    if (open === current) $("send-error").textContent = problem.message || "Your prompt couldn’t be sent.";
  }
  current.sending = false;
  refresh();
});

$("prompt").addEventListener("input", () => { drafts[open.id] = $("prompt").value; });
$("prompt").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) $("composer").requestSubmit();
});
$("stop").addEventListener("click", async () => {
  await post("/api/stop", { id: open.id }).catch(() => {});
  refresh();
});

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
    if (current) {
      const text = await load(`/api/session?id=${current.id}&size=${current.size ?? ""}`);
      if (open !== current) return;
      if (text) {
        const data = JSON.parse(text);
        useTheme(data.theme);
        usage = data.usage;
        drawSession(data);
      }
      else setText($("job"), "This session can’t be found.");
    } else {
      const text = await load("/api/sessions");
      if (open !== current) return;
      // Redraw only when something changed, so selected text stays selected.
      if (text !== lastList && !held) {
        const data = JSON.parse(text);
        useTheme(data.theme);
        usage = data.usage;
        drawMac(data.mac);
        drawList(data);
        lastList = text;
      }
      if (!searchTimer) search();
    }
    drawUsage();
    blinkTogether();
    document.querySelectorAll("time").forEach((t) => setText(t, ago(Number(t.dataset.at))));
  } catch {
    if (open !== current) return;
    message = "Can’t reach the dashboard program. What you see may be old. Is it still running?";
    problem = true;
  }
  setText($("state"), message);
  $("state").className = problem ? "problem" : "";
  clearTimeout(timer);
  timer = setTimeout(refresh, REFRESH_MS);
}

function route() {
  const id = location.hash.slice(1);
  if (!open) listScroll = scrollY;
  open = /^[0-9a-f-]{36}$/.test(id) ? { id, size: null } : null;
  $("footer").hidden = $("mac-box").hidden = $("find").hidden = Boolean(open);
  $("search-box").hidden = Boolean(open) || !searchShown();
  showSearch();
  $("session").hidden = !open;
  lastList = "";
  if (open) {
    $("session-head").replaceChildren();
    $("messages").replaceChildren(make("p", "tool-note", "Loading…"));
    $("job").textContent = $("send-error").textContent = "";
    $("prompt").value = drafts[id] ?? "";
    $("mode").value = "manual"; // always start careful
    $("send").disabled = true;
  }
  scrollTo({ top: open ? 0 : listScroll, behavior: "instant" });
  refresh();
}
history.scrollRestoration = "manual";
addEventListener("hashchange", route);
route();

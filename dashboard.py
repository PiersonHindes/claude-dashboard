#!/usr/bin/env python3
"""A small dashboard for Claude Code sessions: see how they're doing and open them in Claude.

It only answers this Mac, and it only reads the files under ~/.claude.
Start: python3 dashboard.py      Stop: Ctrl+C
"""
import csv
import ctypes
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import Counter
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs
from zoneinfo import ZoneInfo

PORT = int(os.environ.get("DASHBOARD_PORT", "4777"))
CLAUDE = Path(os.environ.get("DASHBOARD_CLAUDE_DIR", str(Path.home() / ".claude")))
# The Claude app's own list of sessions. Only read, to match each session to its link.
APP_SESSIONS = Path(os.environ.get("DASHBOARD_APP_DIR", str(
    Path.home() / "Library/Application Support/Claude/claude-code-sessions")))
# The Claude app's settings file. Only its light or dark choice is used.
APP_CONFIG = Path(os.environ.get("DASHBOARD_APP_CONFIG", str(
    Path.home() / "Library/Application Support/Claude/config.json")))
# The Claude app's log. It notes each time a session asks for your OK, and when you answer.
APP_LOG = Path(os.environ.get("DASHBOARD_APP_LOG", str(Path.home() / "Library/Logs/Claude/main.log")))
PAGE = Path(__file__).resolve().parent / "page"
# The small app that shows Mac notifications. app/build.sh makes it.
NOTIFIER = Path(os.environ.get("DASHBOARD_NOTIFIER", str(
    Path.home() / "Applications/Claude Dashboard.app/Contents/Resources/Notifier.app/Contents/MacOS/applet")))
# Which sessions you keep in the Active section. Holds session ids only.
ACTIVE_FILE = Path(os.environ.get("DASHBOARD_ACTIVE_FILE", str(PAGE.parent / "active.json")))
# What the dashboard has measured over time, as spreadsheet files. Never any messages.
HISTORY = Path(os.environ.get("DASHBOARD_HISTORY_DIR", str(ACTIVE_FILE.parent / "history")))
# Sessions you've already been asked about, so only fresh ones are marked as new.
KNOWN_FILE = ACTIVE_FILE.with_name("known.json" if ACTIVE_FILE.name == "active.json" else "known-" + ACTIVE_FILE.name)
# Your notes on sessions. They stay on this Mac: git is told to leave this file out.
NOTES_FILE = ACTIVE_FILE.with_name("notes.json" if ACTIVE_FILE.name == "active.json" else "notes-" + ACTIVE_FILE.name)

# Which project you put a session in yourself, for project mode.
PROJECTS_FILE = ACTIVE_FILE.with_name("projects.json" if ACTIVE_FILE.name == "active.json" else "projects-" + ACTIVE_FILE.name)
# The status you gave a session yourself, until its real one changes.
STATUSES_FILE = ACTIVE_FILE.with_name("statuses.json" if ACTIVE_FILE.name == "active.json" else "statuses-" + ACTIVE_FILE.name)
PLACES_FILE = ACTIVE_FILE.with_name("places.json" if ACTIVE_FILE.name == "active.json" else "places-" + ACTIVE_FILE.name)
SETTINGS_FILE = ACTIVE_FILE.with_name("settings.json" if ACTIVE_FILE.name == "active.json" else "settings-" + ACTIVE_FILE.name)
SHOW_FOR = 48 * 60 * 60      # the page only looks at sessions active this recently; search finds the rest
PAUSED_FOR = 8 * 24 * 60 * 60   # but one paused by a limit stays until a day after the reset, up to a week away
DISMISS_KEEP = 10 * 60       # a Mac warning you closed can come back once it has been fine this long
INACTIVE_FOR = 60 * 60       # and once finished, only this long after you last opened or used them
MAX_FOUND = 50               # search results to show, best first
PREVIEW_CHARS = 280
APPROVAL_WAIT = 30           # seconds with nothing running before we suspect it needs an OK
QUIET_AFTER = 90             # with no live record, silence longer than this means "not working"
DAY = 24 * 60 * 60           # after a day, old questions stop counting as "needs you"

MAC_EVERY = 4                # seconds between readings of the Mac's memory, processor and so on
WARN_AFTER = 10              # seconds a problem must last before a warning shows, so spikes don't count
WARN_KEEP = 20               # seconds a warning stays after the problem was last seen, so it can't flicker
LOW_BATTERY = 20             # percent
LOW_DISK = 25                # GB
TEMP_POINTS = (80, 90, 100)  # °C (176, 194 and 212 °F) where the Temp bar turns yellow, orange and red
TEMP_BAR = (30, 110)         # °C at the left and right end of the Temp bar
USAGE_EVERY = 60             # seconds between checks of your plan usage, while the page is open

REPOS_EVERY = 30             # seconds between checks for work that isn't on GitHub yet
MAX_NOTE = 200               # characters in a note on a session
MAX_PROJECT = 1000           # and in a project, which can be a folder
DAY_STARTS = 5               # the daily recap's days begin at 5 AM, so a late night counts as the same day

MAX_REQUEST = 10_000         # bytes the page may send at once

QUESTION_TOOLS = {"AskUserQuestion": "Asked you a question",
                  "ExitPlanMode": "Has a plan for you to approve"}
ENDS_ASKING = "Its last message ends with a question"

# What Claude Code writes in a session when your plan's usage runs out, in its older and newer wordings:
# "Claude AI usage limit reached|1767225600", "5-hour limit reached ∙ resets 2pm",
# "You've hit your 5-hour limit · resets 4pm (America/Indiana/Indianapolis)".
LIMIT_HIT = re.compile(r"(?i)usage limit reached|limit reached|hit your [^.\n]{0,40}?limit|out of (?:extra )?usage")
RESET_AT = re.compile(
    r"(?i)\bresets?\s+(?:on\s+)?(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+(\d{1,2})"
    r"(?:st|nd|rd|th)?,?\s+)?(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\b\.?"
    r"(?:\s*\(([A-Za-z_]+(?:/[A-Za-z0-9_+-]+)*)\))?")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()

# Tools that have been seen writing a "call-started" entry. Only for these does a
# missing entry suggest that the tool is held up waiting for permission.
tools_that_log_start = set()


# ---------- small helpers that never crash on odd data ----------

def as_dict(value):
    return value if isinstance(value, dict) else {}


def as_text(value):
    return value if isinstance(value, str) else ""


def as_count(value):
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1e15
    return int(value) if ok else 0


def as_time(value):
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (AttributeError, TypeError, ValueError):
        return 0


def reset_time(found, when):
    """The moment a "resets 4pm" or "resets Dec 30, 9am" means, counted from when it was written. 0 if unclear."""
    try:
        zone = ZoneInfo(found[6]) if found[6] else None      # None: this Mac's own time zone
    except (KeyError, ValueError, OSError):
        zone = None
    base = datetime.fromtimestamp(when or time.time(), zone)
    if not 1 <= int(found[3]) <= 12 or int(found[4] or 0) > 59:
        return 0
    hour, minute = int(found[3]) % 12 + (12 if found[5].lower() == "p" else 0), int(found[4] or 0)
    try:
        moment = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if found[1]:
            moment = moment.replace(month=MONTHS.index(found[1][:3].lower()) + 1, day=int(found[2]))
            if moment < base - timedelta(days=1):
                moment = moment.replace(year=moment.year + 1)
        elif moment <= base:
            moment += timedelta(days=1)
    except ValueError:
        return 0
    return moment.timestamp()


def limit_pause(text, when):
    """If a message says your usage ran out: which limit, and when it resets (0 if it doesn't say)."""
    if not LIMIT_HIT.search(text):
        return None
    name = "Weekly" if "week" in text.lower() else "5-hour"
    stamp = re.search(r"\|(\d{10})\b", text)
    if stamp:                         # the older wording doesn't say which limit
        return {"limit": "", "resets": int(stamp[1])}
    found = RESET_AT.search(text)
    return {"limit": name, "resets": reset_time(found, when) if found else 0}


def when_text(moment, now):
    """"at 3:00 PM" today, or "on Tue at 3:00 PM" another day."""
    day = datetime.fromtimestamp(moment)
    clock = day.strftime("%I:%M %p").lstrip("0")
    if day.date() == datetime.fromtimestamp(now).date():
        return "at " + clock
    return day.strftime("on %a ") + "at " + clock


HIDDEN_NOTES = re.compile(
    r"<(system-reminder|local-command-caveat|local-command-stdout|task-notification|command-message"
    r"|side-sessions-event"
    r"|artifact-[\w-]+)\b[^>]*>.*?</\1>", re.S)


def clean(text):
    """Remove behind-the-scenes notes that Claude Code adds to messages."""
    text = HIDDEN_NOTES.sub(" ", text)
    return re.sub(r"</?(command-name|command-args|bash-input)>", " ", text).strip()


def tidy(text, limit=PREVIEW_CHARS):
    """Clean, flatten to one line and shorten."""
    text = " ".join(clean(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def brief(text, limit=150):
    """The first sentence, and the second one too if both are short."""
    sentences = re.split(r"(?<=[.!?])\s+(?=[\"“'(]?[A-Z0-9])", text)
    if len(sentences) > 1 and len(sentences[0]) + len(sentences[1]) < limit:
        return " ".join(sentences[:2])
    return sentences[0]


def closing_question(text, limit=170):
    """The question a message ends with, plus the sentence before it if both are short."""
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text.strip().splitlines()[-1])     # links: keep the words
    line = re.sub(r"^\s*(?:[-*>#]+|\d+[.)])\s+", "", line)
    line = tidy(line.replace("**", "").replace("`", ""), 2000).strip(" *_")
    sentences = re.split(r"(?<=[.!?])\s+(?=[\"“'(]?[A-Z0-9])", line)
    if len(sentences) > 1 and len(sentences[-2]) + len(sentences[-1]) < limit:
        return " ".join(sentences[-2:])
    return tidy(sentences[-1])


def content_blocks(message):
    content = as_dict(message).get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


def block_text(blocks):
    return "\n".join(as_text(b.get("text")) for b in blocks if b.get("type") == "text")


# ---------- reading one session file ----------

# ---------- short names ----------

ACTIONS = set("""add analyze audit build change check clean compare connect convert create debug design develop
    explain explore figure find finish fix get help implement improve install investigate launch make migrate
    move plan playtest polish publish redesign refactor remove rename research review rewrite run set
    ship start test troubleshoot update upgrade write""".split())
SMALL = {"a", "an", "the", "my", "our", "your", "new", "simple", "local", "basic", "up", "out", "some"}
VAGUE = {"session", "sessions", "list", "overview"}


def short_name(title):
    """The part of a title that says what it's about: "Build a local Claude session dashboard"
    becomes "Claude dashboard". Each step is skipped if it would leave fewer than two words."""
    def trim(words):
        while len(words) > 1 and words[0].lower() in ACTIONS | SMALL:
            words = words[1:]
        return words[:1] + [w for w in words[1:] if w.lower() not in VAGUE]

    text = re.split(r":\s|\s[-–—|]\s", title)[0]
    if len(text.split()) < 2:
        text = title
    parts = re.split(r"\s+(?:and|then|&)\s+", text)
    if len(parts) > 1 and all(p.split() and p.split()[0].lower() in ACTIONS for p in parts):
        # "Connect Studio and build the bulldozer": two jobs, and the last one is the point.
        text = next((p for p in parts[::-1] if len(trim(p.split())) > 1), text)
    about = re.split(r"\s(?:for|with|in|on|using|from|to|so|that)\s", text)[0]
    words = trim(about.split())
    if len(words) < 2:
        words = trim(text.split())
    if len(words) < 2 or words[0].lower() in ("and", "then", "&"):
        return title
    # "Shop and inventory system" is one subject, so it stays whole.
    joined = any(w.lower() in ("and", "&") for w in words)
    name = " ".join(words if joined else words[:4]).rstrip(",;.")
    return name[0].upper() + name[1:] if name.split()[0].islower() else name


READY = "Ready to continue"           # the label once the limit that paused a session has reset
HELD_UP = "May be waiting for your OK to use a tool"


class Session:
    """Remembers a summary of one file, so later checks read only the new lines."""

    def __init__(self, path):
        self.path = path
        self.reset()

    def reset(self):
        self.offset = 0
        self.inode = None
        self.title = self.first_prompt = self.cwd = self.recap = self.model = ""
        self.last_active = 0
        self.begun = False            # has it had its first prompt?
        self.last_typed = 0           # when you last wrote in it, not counting that first prompt
        self.last_message = None      # {"who": ..., "text": ...}
        self.usage = {}               # message id -> token counts
        self.started_tools = set()    # ids of tools that have begun and not finished
        self.start_turn()

    def start_turn(self):
        self.turn_open = False        # someone spoke and Claude has not finished replying
        self.question = ""            # question Claude left in the app's "next step" box
        self.final_text = ""
        self.error = False
        self.waiting_tools = {}       # tool id -> {"name", "time"}
        self.paused = None            # {"limit", "resets"} if it stopped because your usage ran out

    def update(self):
        info = self.path.stat()
        if info.st_ino != self.inode or info.st_size < self.offset:
            self.reset()              # file was replaced or shortened: start over
            self.inode = info.st_ino
        if info.st_size == self.offset:
            return
        with open(self.path, "rb") as file:
            file.seek(self.offset)
            for line in file:
                if not line.endswith(b"\n"):
                    break             # still being written: pick it up next time
                self.offset += len(line)
                try:
                    entry = json.loads(line)
                    if isinstance(entry, dict):
                        self.read_entry(entry)
                except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                    continue          # damaged or unfamiliar entry: skip it

    def read_entry(self, entry):
        kind = entry.get("type")
        if kind == "custom-title":
            self.title = as_text(entry.get("customTitle")) or self.title
        elif kind == "call-started":
            name = as_text(entry.get("name"))
            tools_that_log_start.add(name)
            # This is often written before the tool's own entry, so remember it by id.
            self.started_tools.add(as_text(entry.get("toolUseId")))
        elif kind == "attachment":
            # A message you sent while Claude was still working is kept in here.
            note = as_dict(entry.get("attachment"))
            if note.get("type") == "queued_command" and as_dict(note.get("origin")).get("kind") == "human":
                self.last_typed = max(self.last_typed, as_time(entry.get("timestamp")))
        elif kind in ("user", "assistant") and entry.get("isSidechain") is not True:
            # Claude can move between folders. The first one is the session's own project.
            self.cwd = self.cwd or as_text(entry.get("cwd"))
            when = as_time(entry.get("timestamp"))
            self.last_active = max(self.last_active, when)
            message = as_dict(entry.get("message"))
            blocks = content_blocks(message)
            text = block_text(blocks)
            if kind == "user":
                self.read_user(entry, blocks, text, when)
            else:
                self.read_assistant(entry, message, blocks, text, when)

    def read_user(self, entry, blocks, text, when):
        results = [b for b in blocks if b.get("type") == "tool_result"]
        for block in results:
            tool_id = as_text(block.get("tool_use_id"))
            self.waiting_tools.pop(tool_id, None)
            self.started_tools.discard(tool_id)
        if results or entry.get("isMeta") or entry.get("isCompactSummary"):
            return
        if text.startswith("[Request interrupted"):
            self.start_turn()
            return
        self.start_turn()
        self.turn_open = True
        shown = tidy(text)
        origin = as_dict(entry.get("origin")).get("kind")
        by_hand = origin == "human" or (origin is None and not shown.startswith("<"))
        if self.begun and by_hand and not entry.get("hostSaysNotTyped"):
            self.last_typed = max(self.last_typed, when)
        self.begun = True
        if shown and not shown.startswith("<"):
            typed_by_user = not entry.get("hostSaysNotTyped")
            self.last_message = {"who": "You" if typed_by_user else "Sent to Claude", "text": shown}
            self.first_prompt = self.first_prompt or tidy(text, 70)

    def read_assistant(self, entry, message, blocks, text, when):
        # One reply is split over several entries that repeat the same usage,
        # so store it by message id instead of adding it up each time.
        model = as_text(message.get("model"))
        if re.fullmatch(r"claude-[\w.-]+", model):
            self.model = model
        usage = as_dict(message.get("usage"))
        key = as_text(message.get("id")) or as_text(entry.get("uuid"))
        if usage and key:
            self.usage[key] = (as_count(usage.get("input_tokens"))
                               + as_count(usage.get("cache_creation_input_tokens")),
                               as_count(usage.get("cache_read_input_tokens")),
                               as_count(usage.get("output_tokens")))
        self.turn_open = message.get("stop_reason") not in ("end_turn", "stop_sequence", "max_tokens", "refusal")
        self.error = entry.get("isApiErrorMessage") is True
        if self.error:
            self.turn_open = False
        # The note about running out is written by Claude Code itself. Claude's own words don't count,
        # because it may just be talking about limits.
        made_up = self.error or as_text(message.get("model")) == "<synthetic>"
        self.paused = limit_pause(text, when) if text.strip() and made_up else None
        if self.paused:
            self.turn_open = False
        elif text.strip():            # the summary keeps Claude's last real words
            self.final_text = text.strip()
            self.last_message = {"who": "Claude", "text": tidy(text)}
        for block in blocks:
            if block.get("type") != "tool_use":
                continue
            name = as_text(block.get("name"))
            self.waiting_tools[as_text(block.get("id"))] = tool = {"name": name, "time": when}
            if name == "AskUserQuestion":
                asked = as_dict(block.get("input")).get("questions")
                texts = [as_text(as_dict(q).get("question")) for q in asked] if isinstance(asked, list) else []
                tool["ask"] = tidy(" ".join(t for t in texts if t))
            if name.endswith("__wrap_up"):
                box = as_dict(block.get("input"))
                self.question = tidy(as_text(box.get("ask")))
                self.recap = tidy(as_text(box.get("recap")), 600) or self.recap

    # ---------- working out the status ----------

    def status(self, live, now):
        """Returns (group, label, reason, is_guess)."""
        if self.path.stem in replaced:
            return "done", "Continued", "This session carries on in a newer file", False
        age = now - self.last_active
        if self.paused:
            resets = self.pause_ends()
            if now < resets + DAY or age < DAY:       # a weekly limit can pause it for days
                limit = (self.paused["limit"] + " limit") if self.paused["limit"] else "usage limit"
                if resets and now < resets:
                    reason = f"Paused until your {limit} resets {when_text(resets, now)}"
                elif resets:          # not paused any more, but it hasn't carried on by itself
                    return "done", READY, f"Your {limit} has reset. Send a message to pick it back up", False
                else:
                    reason = f"Paused because your {limit} ran out"
                return "paused", "Usage pause", reason, False
        live_status = as_text(live.get("status")) if live else ""
        asked = [t["name"] for t in self.waiting_tools.values() if t["name"] in QUESTION_TOOLS]

        tool = ask_log.waiting(self.path.stem, live)
        if tool:
            action = tool.split("__")[-1].replace("_", " ")
            return "needs", "Needs you", QUESTION_TOOLS.get(tool, tidy("Waiting for your OK to use " + action, 80)), False
        if asked and (live or age < DAY):
            return "needs", "Needs you", QUESTION_TOOLS[asked[-1]], False
        if live_status not in ("", "busy", "idle"):
            return "needs", "Needs you", tidy("Claude Code says: " + live_status, 80), True
        if live_status == "busy":
            if self.seems_held_up(now):
                return "needs", "Needs you", HELD_UP, True
            return "working", "Working", "Claude Code reports it as busy", False
        if not live_status and self.turn_open and age < QUIET_AFTER:
            return "working", "Working", "Active in the last moments", True
        if age >= DAY:
            return "done", "Idle", "No activity for over a day", False
        if self.error:
            return "needs", "Needs you", "Stopped because of an error", True
        if self.question:
            return "needs", "Needs you", "Finished with a question for you", True
        last_line = self.final_text.splitlines()[-1] if self.final_text else ""
        if not self.turn_open and last_line.rstrip(" *_`)").endswith("?"):
            return "needs", "Needs you", ENDS_ASKING, True
        if self.turn_open:
            return "done", "Stopped", "Stopped partway through a reply", True
        return "done", "Finished", "Finished its last reply", True

    def pause_ends(self):
        """When the limit that paused it resets: from its own message, or else from your plan usage."""
        if not self.paused:
            return 0
        if self.paused["resets"]:
            return self.paused["resets"]
        name = self.paused["limit"] or "5-hour"
        limit = next((l for l in usage["limits"] if l["name"] == name), None)
        if not limit or (limit["resets"] or 0) <= self.last_active:
            return 0
        opened = limit["resets"] - WINDOWS[name]
        return opened if opened > self.last_active else limit["resets"]     # a new window has begun since

    def asking(self, reason):
        """What it wants from you, in its own words. Empty if there are none."""
        if reason == QUESTION_TOOLS["AskUserQuestion"]:
            return next((t["ask"] for t in self.waiting_tools.values() if t.get("ask")), "")
        if reason == ENDS_ASKING:
            return closing_question(self.final_text)
        return self.question          # the status line already gives the reason

    def seems_held_up(self, now):
        """True if Claude asked to use a tool and nothing at all has happened since."""
        # Claude often asks for several tools at once, and they queue behind the first one.
        # So while any is running, the rest are just in line, not waiting for you.
        if not self.waiting_tools or any(t in self.started_tools for t in self.waiting_tools):
            return False
        first = next(iter(self.waiting_tools.values()))
        if first["name"] not in tools_that_log_start:
            return False              # can't tell whether it's running
        # last_active also moves when a tool finishes, which gives the next in line time to start.
        return now - self.last_active > APPROVAL_WAIT

    def summary(self):
        """Claude's own latest recap if there is one, or else what the files do show."""
        if self.recap:
            return {"who": "Summary", "text": self.recap, "brief": brief(self.recap)}
        if self.last_message:
            return {"who": "Latest from " + self.last_message["who"]
                    if self.last_message["who"] == "Claude" else "Latest message",
                    "text": self.last_message["text"], "brief": brief(self.last_message["text"])}
        return None

    def card(self, live, now):
        group, label, reason, guess = self.status(live, now)
        new, reread, written = (sum(u[i] for u in self.usage.values()) for i in range(3))
        home = str(Path.home())
        folder = self.cwd
        if folder == home or folder.startswith(home + "/"):
            folder = "~" + folder[len(home):]
        title = tidy(self.title, 120) or self.first_prompt or "Untitled session"
        return {
            "id": self.path.stem,
            "title": title,
            # A title you typed yourself stays as it is.
            "name": short_name(title) if self.title and self.path.stem not in named_by_you else title,
            "project": os.path.basename(self.cwd) or "Unknown folder",
            "folder": folder,
            "lastActive": self.last_active or None,
            "group": group, "label": label, "reason": reason, "guess": guess,
            "question": self.asking(reason) if group == "needs" else "",
            "resets": self.pause_ends() or None if group == "paused" else None,
            "summary": self.summary(),
            "inApp": self.path.stem in app_ids,
            "note": notes.get(self.path.stem),
            "inProject": projects.get(self.path.stem),
            "tokens": {"new": new, "reread": reread, "written": written} if self.usage else None,
        }


# ---------- which sessions are running right now ----------

def running_sessions():
    """Claude Code keeps a small record per running session.

    Returns ({session id: record}, sure). "sure" is False if anything couldn't be checked,
    so a session missing from the records might still be open.
    """
    records, sure = [], (CLAUDE / "sessions").is_dir()
    for path in (CLAUDE / "sessions").glob("*.json"):
        try:
            record = json.loads(path.read_bytes())
        except FileNotFoundError:
            continue                  # the session closed just now
        except (OSError, ValueError, RecursionError):
            sure = False
            continue
        if isinstance(record, dict) and isinstance(record.get("pid"), int) and record["pid"] > 0:
            records.append(record)
        else:
            sure = False
    if not records:
        return {}, sure
    # Records can be left behind, so check that each program still exists. If it started
    # after the record was made, the Mac has reused the number for something else.
    started = {}
    try:
        output = subprocess.run(
            ["/bin/ps", "-o", "pid=,lstart=", "-p", ",".join(str(r["pid"]) for r in records)],
            capture_output=True, text=True, timeout=5, env={"LC_ALL": "C"}).stdout
        for line in output.splitlines():
            pid, _, when = line.strip().partition(" ")
            started[int(pid)] = datetime.strptime(" ".join(when.split()), "%a %b %d %H:%M:%S %Y").timestamp()
    except (OSError, ValueError, subprocess.SubprocessError):
        sure = False
    live = {}
    for record in sorted(records, key=lambda r: as_count(r.get("startedAt"))):
        began = started.get(record["pid"])
        if began is not None and began <= as_count(record.get("startedAt")) / 1000 + 5:
            live[as_text(record.get("sessionId"))] = record
    return live, sure


# ---------- finding a session in the Claude app ----------

app_ids = {}                          # session id -> the id the Claude app uses for it
app_files = {}                        # file -> (modified time, session id, was the title typed by you, earlier ids, last opened)
opened_at = {}                        # session id -> when you last had it on screen in the app
replaced = {}                         # session id -> the newer one it carries on in
named_by_you = set()                  # session ids


def update_app_ids():
    """Re-reads only the app's session files that changed."""
    found = {}
    for path in APP_SESSIONS.glob("*/*/local_*.json"):
        try:
            changed = path.stat().st_mtime
            if app_files.get(path, (None,))[0] != changed:
                record = as_dict(json.loads(path.read_bytes()))
                earlier = record.get("priorCliSessionIds")
                app_files[path] = (changed, as_text(record.get("cliSessionId")),
                                   as_text(record.get("titleSource")) not in ("", "auto", "tool"),
                                   [i for i in earlier if isinstance(i, str)] if isinstance(earlier, list) else [],
                                   as_count(record.get("lastFocusedAt")) / 1000)
        except (OSError, ValueError, RecursionError):
            pass                      # being rewritten: keep what we knew before
        if path in app_files and re.fullmatch(r"local_[0-9a-f-]{36}", path.stem):
            found[app_files[path][1]] = path.stem
    found.pop("", None)
    app_ids.clear()
    app_ids.update(found)
    opened_at.clear()
    opened_at.update((known[1], known[4]) for known in app_files.values())
    named_by_you.clear()
    named_by_you.update(known[1] for known in app_files.values() if known[2])
    # After a usage limit, for example, the app can carry a session on in a new file and leave the old one behind.
    replaced.clear()
    for known in app_files.values():
        if known[3] and known[1] and find_session(known[1]):
            replaced.update((old, known[1]) for old in known[3] if old != known[1] and old not in app_ids)


class AskLog:
    """What the app's log says: which sessions are waiting for your answer, and which one is on screen."""
    ASKED = re.compile(rb"^(\S+ \S+) .*Emitted tool permission request (\S+) for (\S+) in session (local_\S+)")
    FOCUS = re.compile(rb"LocalSessions\.setFocusedSession: sessionId=(local_[0-9a-f-]{36}|null)")
    ENDED = re.compile(rb"Received permission response for ([0-9a-f-]+)|Permission request ([0-9a-f-]+) for .*aborted")

    def __init__(self, path):
        self.path, self.inode, self.offset = path, None, 0
        self.focused = ""             # the app's id for the session you have open
        self.open = {}                # request id -> {"app_id", "tool", "time"}

    def update(self):
        try:
            info = self.path.stat()
            if self.inode is None:    # just started: something may be waiting from before a log change
                self.read(self.path.with_name(self.path.stem + "1" + self.path.suffix), 0)
            elif info.st_ino != self.inode:
                # The app began a new log and renamed the old one: finish reading that first.
                self.read(self.path.with_name(self.path.stem + "1" + self.path.suffix), self.offset)
            if info.st_ino != self.inode or info.st_size < self.offset:
                self.inode, self.offset = info.st_ino, 0
            self.offset = self.read(self.path, self.offset)
        except OSError:
            pass                      # no log: the other checks still work

    def read(self, path, offset):
        try:
            file = open(path, "rb")
        except FileNotFoundError:
            return offset
        with file:
            file.seek(offset)
            for line in file:
                if not line.endswith(b"\n"):
                    break             # still being written: pick it up next time
                offset += len(line)
                if b"setFocusedSession" in line:
                    focus = self.FOCUS.search(line)
                    if focus:
                        self.focused = "" if focus[1] == b"null" else focus[1].decode()
                    continue
                if b"ermission re" not in line:
                    continue
                asked, ended = self.ASKED.search(line), self.ENDED.search(line)
                if asked:
                    try:
                        when = datetime.strptime(asked[1].decode(), "%Y-%m-%d %H:%M:%S").timestamp()
                    except ValueError:
                        continue
                    self.open[asked[2]] = {"app_id": asked[4].decode(), "tool": asked[3].decode(errors="replace"),
                                           "time": when}
                elif ended:
                    self.open.pop(ended[1] or ended[2], None)
        return offset

    def waiting(self, session_id, live):
        """The tool this session is waiting for you about, or "" if there is none."""
        app_id = app_ids.get(session_id)
        if not app_id or not live:
            return ""                 # closed sessions can't be waiting
        began = as_count(live.get("startedAt")) / 1000
        # One from before the session was last opened was cut off, so it isn't waiting any more.
        tools = [a["tool"] for a in self.open.values() if a["app_id"] == app_id and a["time"] >= began - 1]
        return tools[0] if tools else ""


ask_log = AskLog(APP_LOG)


def app_theme():
    """"light" or "dark" if you chose one in the Claude app, or "" to follow the Mac."""
    try:
        theme = as_dict(json.loads(APP_CONFIG.read_bytes())).get("userThemeMode")
    except (OSError, ValueError, RecursionError):
        return ""
    return theme if theme in ("light", "dark") else ""


SESSION_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MAX_ACTIVE = 100


def read_ids(file):
    """The session ids saved in a file, in order. None if there is no file yet."""
    try:
        ids = json.loads(file.read_bytes())
    except FileNotFoundError:
        return None
    if not isinstance(ids, list):
        raise ValueError("not a list")
    return [i for i in ids if SESSION_ID.fullmatch(as_text(i))]


def write_ids(file, ids):
    draft = file.with_suffix(".tmp")
    draft.write_text(json.dumps(ids, indent=1))
    draft.replace(file)               # swap it in whole, so it can't be left half written


def mark_known(session_id):
    """Remembers that you've answered for this session, so it isn't shown as new again."""
    ids = read_ids(KNOWN_FILE) or []
    if session_id not in ids:
        write_ids(KNOWN_FILE, ids + [session_id])


def dismiss_new(request):
    session_id = as_text(request.get("id"))
    if not find_session(session_id):
        raise Refused("That session can’t be found.")
    with scan_lock:
        try:
            mark_known(session_id)
        except (OSError, ValueError, RecursionError):
            raise Refused("Your answer couldn’t be saved. Check known.json in the dashboard’s folder.")
    return {}


# ---------- your settings ----------

settings_lock = threading.Lock()


def read_settings():
    try:
        saved = as_dict(json.loads(SETTINGS_FILE.read_bytes()))
    except (OSError, ValueError, RecursionError):
        saved = {}
    kinds = saved.get("dismissed")
    return {"notifications": saved.get("notifications") is not False,
            "dismissed": [k for k in kinds if isinstance(k, str)] if isinstance(kinds, list) else []}


settings = read_settings()
dismissed = {kind: time.time() for kind in settings["dismissed"]}     # Mac warning you closed -> when it was last true


def save_settings():
    settings["dismissed"] = sorted(dismissed)
    write_ids(SETTINGS_FILE, settings)


def switch_notifications(request):
    if not isinstance(request.get("on"), bool):
        raise Refused("That request couldn’t be read.")
    with settings_lock:
        before, settings["notifications"] = settings["notifications"], request["on"]
        try:
            save_settings()
        except OSError:
            settings["notifications"] = before
            raise Refused("That couldn’t be saved.")
    return {}


def dismiss_warning(request):
    """Closes a warning about your Mac until that problem has gone away and comes back."""
    kind = as_text(request.get("kind"))
    with settings_lock:
        if kind not in warned:
            return {}                 # it's gone already
        dismissed[kind] = time.time()
        try:
            save_settings()
        except OSError:
            pass                      # it stays closed until the dashboard restarts
    return {}


def still_dismissed(found, now):
    """The warnings to leave out. One that's been fine for a while is forgotten, so it can warn you again."""
    with settings_lock:
        dismissed.update((kind, now) for kind in found if kind in dismissed)
        over = [kind for kind, last in dismissed.items() if now - last > DISMISS_KEEP]
        for kind in over:
            del dismissed[kind]
        if over:
            try:
                save_settings()
            except OSError:
                pass
        return set(dismissed)


# ---------- where you put sessions ----------

def read_places():
    """session id -> {"to": "active", "inactive" or "archived", "at": when}, for the ones you moved yourself."""
    try:
        saved = json.loads(PLACES_FILE.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(saved, dict):
        raise ValueError("not a list of places")
    return {i: {"to": place["to"], "at": saved_number(place.get("at")) or 0} for i, place in saved.items()
            if SESSION_ID.fullmatch(i) and isinstance(place, dict) and place.get("to") in ("active", "inactive", "archived")}


def places_now():
    """The same, under each session's newest id. Empty if the file can't be read."""
    try:
        saved = read_places()
    except (OSError, ValueError, RecursionError):
        return {}
    return {newest_id(i): place for i, place in sorted(saved.items(), key=lambda item: item[1]["at"])}


def set_places(session_ids, to):
    """Saves where you put these sessions, or forgets it. Stops rather than save over a file it can't read."""
    moved = {newest_id(i) for i in session_ids}
    places = {i: place for i, place in read_places().items() if newest_id(i) not in moved}
    if to:
        places.update((i, {"to": to, "at": time.time()}) for i in session_ids)
    write_ids(PLACES_FILE, places)


def archive(request):
    """Hides a session from the list until you write in it, or it needs you again. Only here, not in Claude."""
    session_id = as_text(request.get("id"))
    if not find_session(session_id):
        raise Refused("That session can’t be found.")
    with scan_lock:
        try:
            ids = read_ids(ACTIVE_FILE) or []
            set_places([session_id], "archived")
            if session_id in ids:
                write_ids(ACTIVE_FILE, [i for i in ids if i != session_id])
            mark_known(session_id)
        except (OSError, ValueError, RecursionError):
            raise Refused("It couldn’t be archived. Check places.json and active.json in the dashboard’s folder.")
    return {}


# ---------- your notes on sessions, and the projects you put them in ----------

def newest_id(session_id):
    """The session's id now, if it moved on to a newer file since."""
    for _ in range(20):
        if session_id not in replaced:
            break
        session_id = replaced[session_id]
    return session_id


class SavedTexts:
    """A file with one short text for each session, read again whenever it changes."""

    def __init__(self, file):
        self.file, self.changed, self.texts = file, None, {}

    def read(self):
        try:
            changed = self.file.stat().st_mtime_ns
            if changed != self.changed:
                saved = json.loads(self.file.read_bytes())
                if not isinstance(saved, dict):
                    raise ValueError("not a list of texts")
                self.texts = {i: text for i, text in saved.items() if SESSION_ID.fullmatch(i) and isinstance(text, str)}
                self.changed = changed
        except FileNotFoundError:
            self.texts, self.changed = {}, None

    def get(self, session_id):
        try:
            self.read()
        except (OSError, ValueError, RecursionError):
            pass                      # keep showing what was read before
        return self.texts.get(session_id) or next(
            (text for i, text in self.texts.items() if newest_id(i) == session_id), "")

    def save(self, session_id, text):
        """Saves one, or forgets it if the text is empty."""
        if not find_session(session_id):
            raise Refused("That session can’t be found.")
        with scan_lock:
            try:
                self.read()           # if the file can't be read, stop here rather than save over it
                changed = {i: old for i, old in self.texts.items() if newest_id(i) != newest_id(session_id)}
                if text:
                    changed[session_id] = text
                write_ids(self.file, changed)
                self.changed = None
            except (OSError, ValueError, RecursionError):
                raise Refused(f"That couldn’t be saved. Check {self.file.name} in the dashboard’s folder.")


notes = SavedTexts(NOTES_FILE)
projects = SavedTexts(PROJECTS_FILE)  # a project's folder as the page shows it, or "name:" and a name you made up


def save_note(request):
    text = " ".join(as_text(request.get("text")).split())
    if len(text) > MAX_NOTE:
        raise Refused(f"A note can be up to {MAX_NOTE} characters.")
    notes.save(as_text(request.get("id")), text)
    return {}


def choose_project(request):
    """Puts a session in a project of your choice for project mode, or back with its own folder. No files are moved."""
    project = as_text(request.get("project"))
    if len(project) > MAX_PROJECT or not project.isprintable() or project.strip() == "name:":
        raise Refused("That project name can’t be used.")
    projects.save(as_text(request.get("id")), project)
    return {}


# ---------- a status you set yourself ----------

STATUSES = {"needs": "Needs you", "working": "Working", "done": "Finished", "paused": "Paused"}


def real_state(card):
    """What has to stay the same for your own status to stay. Another request is a change too."""
    return [card["group"], card["label"], card["reason"] if card["group"] == "needs" else ""]


def read_statuses():
    """session id -> {"to", "was", "active", "at"}: your status, the real one at the time, and when."""
    try:
        saved = json.loads(STATUSES_FILE.read_bytes())
    except FileNotFoundError:
        return {}
    if not isinstance(saved, dict):
        raise ValueError("not a list of statuses")
    return {i: {"to": s["to"], "was": s.get("was"), "active": saved_number(s.get("active")) or 0, "at": saved_number(s.get("at")) or 0}
            for i, s in saved.items() if SESSION_ID.fullmatch(i) and isinstance(s, dict) and s.get("to") in STATUSES}


def statuses_now():
    """The same, under each session's newest id. Empty if the file can't be read."""
    try:
        return {newest_id(i): status for i, status in read_statuses().items()}
    except (OSError, ValueError, RecursionError):
        return {}


def still_set(card, status):
    """Whether the real status is what it was when you set yours. Something new in a session that wasn't
    working means it worked in between, even if it was too quick to see."""
    return (status["was"] == real_state(card)
            and (card["group"] == "working" or (card["lastActive"] or 0) <= status["active"]))


def as_you_set(card, status):
    """The card with your own status on it, if there is one and it still holds."""
    if not status or not still_set(card, status):
        return card
    return dict(card, group=status["to"], label=STATUSES[status["to"]], guess=False, question="", resets=None,
                reason=f"You set this yourself. It goes back when the real status changes from “{card['label']}”",
                byYou={"real": card["label"], "at": status["at"]})


def forget_statuses(ids):
    """Drops the ones that are over, so they can't come back when the real status does. With scan_lock held."""
    try:
        write_ids(STATUSES_FILE, {i: status for i, status in read_statuses().items() if newest_id(i) not in ids})
    except (OSError, ValueError, RecursionError):
        pass                          # the next look tries again


def choose_status(request):
    """Gives a session a status of your choice until its real one changes, or the real one back right away."""
    session_id, to = as_text(request.get("id")), as_text(request.get("status"))
    path = find_session(session_id)
    if not path:
        raise Refused("That session can’t be found.")
    if to and to not in STATUSES:
        raise Refused("That isn’t a status.")
    with scan_lock:
        session = sessions.get(path) or Session(path)
        try:
            session.update()
            ask_log.update()
            card = session.card(running_sessions()[0].get(session_id), time.time())
            saved = {i: status for i, status in read_statuses().items() if newest_id(i) != newest_id(session_id)}
            if to:
                saved[session_id] = {"to": to, "was": real_state(card), "active": card["lastActive"] or 0, "at": time.time()}
            write_ids(STATUSES_FILE, saved)
        except (OSError, ValueError, RecursionError):
            raise Refused("Its status couldn’t be saved. Check statuses.json in the dashboard’s folder.")
    return {}


# ---------- work that isn't on GitHub yet ----------

repos = {}                            # folder -> {"top", "branch", "commits", "files"}, or None without a GitHub repo
repos_checked = {"at": 0}


def ask_git(folder, *command):
    """What git says about a folder. It only looks: it changes nothing, runs none of the
    project's own programs and doesn't go online."""
    done = subprocess.run(["/usr/bin/git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", folder, *command],
                          capture_output=True, text=True, errors="replace", timeout=10, stdin=subprocess.DEVNULL)
    if done.returncode:
        raise ValueError("git could not answer")
    return done.stdout


def check_repo(folder):
    try:
        if not os.path.isdir(folder) or not re.search(r"[@/.]github\.com[:/]", ask_git(folder, "remote", "-v")):
            return None
        top = ask_git(folder, "rev-parse", "--show-toplevel").rstrip("\n")
        # The dashboard's own lists change all the time, and aren't work.
        own = {str(ACTIVE_FILE), str(KNOWN_FILE), str(PLACES_FILE), str(SETTINGS_FILE)}
        changed = [line[3:] for line in ask_git(top, "status", "--porcelain", "-z").split("\0") if line[2:3] == " "]
        return {"top": top, "branch": ask_git(top, "branch", "--show-current").strip(),
                "commits": int(ask_git(top, "rev-list", "--count", "HEAD", "--not", "--remotes")),
                "files": sum(os.path.join(top, name) not in own for name in changed)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None                   # not a repo, or one without any commits yet


def repo_folder(session_id):
    """The project folder of a session, looked up here so a request can't name a folder itself."""
    path = find_session(session_id)
    if not path:
        raise Refused("That session can’t be found.")
    with scan_lock:
        session = sessions.get(path) or Session(path)
        session.update()
        return session.cwd


def github_remote(folder):
    """(remote name, owner/project) of the GitHub copy this project pushes to."""
    found = dict(re.findall(r"^(\S+)\s+\S*[@/.]github\.com[:/](\S+?)(?:\.git)?/? \(push\)$", ask_git(folder, "remote", "-v"), re.M))
    name = "origin" if "origin" in found else next(iter(found), "")
    return name, found.get(name, "")


def unpushed_details(session_id):
    """Exactly what a push would send, read fresh for the box that asks you to confirm."""
    folder = repo_folder(session_id)
    repo = check_repo(folder)
    if not repo:
        raise Refused("This project has no GitHub repo.")
    try:
        titles = ask_git(folder, "log", "-20", "--format=%s", "HEAD", "--not", "--remotes").splitlines()
        return dict(repo, project=github_remote(folder)[1], titles=[tidy(title, 100) for title in titles],
                    head=ask_git(folder, "rev-parse", "HEAD").strip())
    except (OSError, ValueError, subprocess.SubprocessError):
        raise Refused("Git couldn’t read this project.")


push_lock = threading.Lock()


def push_project(request):
    """Sends a project's commits to GitHub. Only the page's confirm button asks for this. It never
    forces, so it can't overwrite anything there, and it never adds files that aren't committed."""
    session_id = as_text(request.get("id"))
    if not push_lock.acquire(blocking=False):
        raise Refused("Another push is still going. Try again in a moment.")
    try:
        now, folder = unpushed_details(session_id), repo_folder(session_id)
        if now["head"] != request.get("head") or now["branch"] != request.get("branch"):
            raise Refused("This project changed since you opened this box. Close it and look again.")
        if not now["branch"]:
            raise Refused("This project isn’t on a branch right now. Ask Claude to push it.")
        if not now["commits"]:
            raise Refused("There are no commits to push.")
        done = subprocess.run(
            ["/usr/bin/git", "-c", "core.fsmonitor=false", "-C", folder, "push", "--no-force", "--set-upstream",
             github_remote(folder)[0], f"{now['head']}:refs/heads/{now['branch']}"],
            capture_output=True, text=True, errors="replace", timeout=120, stdin=subprocess.DEVNULL,
            env=dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_SSH_COMMAND="ssh -o BatchMode=yes", LC_ALL="C"))
        if done.returncode:
            said = done.stderr.lower()
            print("A push failed.", file=sys.stderr, flush=True)
            raise Refused(
                "GitHub has newer work on this branch, so nothing was pushed. Ask Claude to pull first."
                if "fetch first" in said or "non-fast-forward" in said else
                "This Mac isn’t signed in to GitHub for this project. Ask Claude to push it."
                if "could not read" in said or "permission denied" in said or "authentication" in said else
                "GitHub can’t be reached. Check your internet connection."
                if "could not resolve" in said or "unable to access" in said else
                "GitHub didn’t accept the push. Ask Claude to push it, so you can see why.")
        after = check_repo(folder)
        for known, repo in list(repos.items()):
            if repo and repo["top"] == now["top"]:
                repos[known] = after
        return {"commits": now["commits"], "project": now["project"]}
    except subprocess.TimeoutExpired:
        raise Refused("GitHub took too long to answer. Check the mark in a minute to see if it went through.")
    finally:
        push_lock.release()


def mark_unpushed(cards):
    """Marks the latest session of each project that has work only on this Mac. While it's
    still working there always is some, so then it stays unmarked."""
    folder_of = lambda card: os.path.expanduser(card["folder"])
    if time.time() - repos_checked["at"] >= REPOS_EVERY:
        repos_checked["at"] = time.time()
        folders = {folder_of(card) for card in cards if card["folder"]}

        def check():                  # in the background, so the page never waits
            for folder in folders:
                repos[folder] = check_repo(folder)
        threading.Thread(target=check, daemon=True).start()
    seen = set()
    for card in sorted(cards, key=lambda c: -c["lastActive"]):
        repo = repos.get(folder_of(card))
        if repo and repo["top"] not in seen:
            seen.add(repo["top"])
            if card["group"] != "working" and card.get("byYou", {}).get("real") != "Working" and (repo["commits"] or repo["files"]):
                card["unpushed"] = {key: repo[key] for key in ("branch", "commits", "files")}


def make_room(ids):
    """Drops the session unused for longest from a full Active list, if it's too old to be shown."""
    used = {}
    for i in ids:
        try:
            used[i] = find_session(i).stat().st_mtime
        except (AttributeError, OSError):
            used[i] = 0               # its file is gone
    oldest = min(ids, key=used.get)
    if time.time() - used[oldest] < SHOW_FOR:
        raise Refused("The Active section is full.")
    ids.remove(oldest)


typed_checked = {"until": None}       # prompts up to this moment have been dealt with


def add_prompted(active, now):
    """Puts sessions you've just written in into Active. Returns the new list."""
    if typed_checked["until"] is None:
        # Just started. Anything typed since the list last changed still counts.
        try:
            typed_checked["until"] = ACTIVE_FILE.stat().st_mtime
        except OSError:
            typed_checked["until"] = now
    typed = lambda session: session.last_typed
    since, latest = typed_checked["until"], max(map(typed, sessions.values()), default=0)
    if latest <= since:
        return active
    fresh = [s for s in sessions.values() if since < typed(s) and s.path.stem not in active
             and SESSION_ID.fullmatch(s.path.stem)]
    ids = list(active)
    try:
        for session in sorted(fresh, key=typed):
            if len(ids) >= MAX_ACTIVE:
                make_room(ids)
            ids.append(session.path.stem)
        if fresh:
            write_ids(ACTIVE_FILE, ids)
            try:
                set_places([s.path.stem for s in fresh], None)      # writing in it brings it back
            except (OSError, ValueError, RecursionError):
                pass
    except (OSError, Refused):
        return active                 # full, or it couldn't be saved
    typed_checked["until"] = latest
    for session in fresh:
        try:
            mark_known(session.path.stem)
        except (OSError, ValueError, RecursionError):
            pass
    return ids


def move_active(request):
    """Puts a session in the Active section, moves it within it, or moves it to Inactive."""
    session_id, before = as_text(request.get("id")), as_text(request.get("before"))
    if not find_session(session_id):
        raise Refused("That session can’t be found.")
    with scan_lock:
        try:
            ids = [i for i in read_ids(ACTIVE_FILE) or [] if i != session_id]
        except (OSError, ValueError, RecursionError):
            # Saving now would wipe out whatever is in there.
            raise Refused("The saved Active list can’t be read. Fix or delete active.json in the dashboard’s folder.")
        if request.get("active") is True:
            if len(ids) >= MAX_ACTIVE:
                make_room(ids)
            ids.insert(ids.index(before) if before in ids else len(ids), session_id)
        try:
            set_places([session_id], "active" if request.get("active") is True else "inactive")
        except (OSError, ValueError, RecursionError):
            raise Refused("Its place couldn’t be saved. Check places.json in the dashboard’s folder.")
        try:
            write_ids(ACTIVE_FILE, ids)
        except OSError:
            raise Refused("The Active section couldn’t be saved.")
        try:
            mark_known(session_id)
        except (OSError, ValueError, RecursionError):
            pass                      # the move itself worked
    return {}


sessions = {}
scan_lock = threading.Lock()


def carry_over(ids):
    """A saved list with each session that moved to a newer file swapped for the newer one."""
    moved = []
    for i in ids:
        i = replaced.get(i, i)
        if i not in moved:
            moved.append(i)
    return moved


def new_sessions(paths, active, now):
    """Sessions made in the last day that you haven't answered for yet."""
    try:
        known = read_ids(KNOWN_FILE)
        if known is None:             # first time: everything that already exists is old news
            write_ids(KNOWN_FILE, [path.stem for path in paths if SESSION_ID.fullmatch(path.stem)])
            return []
    except (OSError, ValueError, RecursionError):
        return []
    skip, found = set(known) | set(carry_over(known)) | set(active), []
    for path in paths:
        if path.stem in skip or not SESSION_ID.fullmatch(path.stem):
            continue
        try:
            if now - path.stat().st_birthtime < DAY:
                found.append(path.stem)
        except OSError:
            continue
    return found


def scan(for_page=True):
    with scan_lock:
        files = []
        for path in (CLAUDE / "projects").glob("*/*.jsonl"):
            try:
                files.append((path.stat().st_mtime, path))
            except OSError:
                continue
        files.sort(key=lambda item: item[0], reverse=True)
        live, now, cards = running_sessions()[0], time.time(), []
        readable = True
        try:
            active = read_ids(ACTIVE_FILE)
        except (OSError, ValueError, RecursionError):
            active, readable = [], False      # never save over a list that can't be read
        update_app_ids()
        files = [(changed, path) for changed, path in files if path.stem not in replaced]    # the newer file is shown
        # A file is never older than its last message, so old files needn't be read at all.
        # Open sessions are read too, because one may still be waiting for you.
        # So are the ones you put somewhere yourself, or just opened, however old they are.
        places = places_now()
        chosen = {i for i, place in places.items() if place["to"] != "archived"}
        statuses, over = statuses_now(), set()
        chosen.update(statuses)
        chosen.update(i for i, when in opened_at.items() if now - when < INACTIVE_FOR)
        keep = {path for changed, path in files if now - changed < PAUSED_FOR or path.stem in live or path.stem in chosen}
        ask_log.update()
        for old in set(sessions) - keep:
            del sessions[old]
        for path in keep:
            session = sessions.setdefault(path, Session(path))
            try:
                session.update()
            except OSError:
                continue
            if not session.last_active:
                continue
            card = session.card(live.get(path.stem), now)
            if path.stem in statuses and not still_set(card, statuses[path.stem]):
                over.add(path.stem)
            waiting = path.stem in live and card["group"] == "needs" and not card["guess"]
            paused = card["group"] == "paused" or card["label"] == READY
            if now - session.last_active < SHOW_FOR or waiting or paused or path.stem in chosen:
                cards.append(card)
        if over:
            forget_statuses(over)
            statuses = {i: status for i, status in statuses.items() if i not in over}
        tell_apart(cards)
        order = {"needs": 0, "working": 1, "paused": 2, "done": 3}
        cards.sort(key=lambda c: (order[c["group"]], -c["lastActive"]))
        if active is None:            # first time: start with what's going on now
            active = [c["id"] for c in cards if c["group"] != "done"]
            try:
                write_ids(ACTIVE_FILE, active)
            except OSError:
                pass
        elif readable:
            moved = carry_over(active)
            if moved != active:
                try:
                    write_ids(ACTIVE_FILE, moved)
                except OSError:
                    pass
            active = add_prompted(moved, now)
        if not for_page:
            # Notifications and the history go by the real statuses, but one you set yourself needs no notification.
            return {"sessions": cards, "open": len(live),
                    "quiet": {card["id"] for card in cards if card["id"] in statuses or stays_quiet(card, places.get(card["id"]), active)}}
        new = new_sessions([path for _, path in files], active, now)
        cards = [as_you_set(card, statuses.get(card["id"])) for card in cards]
        cards.sort(key=lambda c: (order[c["group"]], -c["lastActive"]))
        cards = [card for card in cards if listed(card, places.get(card["id"]), active, new, now)]
        mark_unpushed(cards)
        return {"theme": app_theme(), "usage": current_usage(), "mac": open_warnings(current_mac(len(live))),
                "notifications": settings["notifications"],
                "sessions": cards, "active": active,
                "focused": next((i for i, app_id in app_ids.items() if app_id == ask_log.focused), ""),
                "new": new, "hidden": len(files) - len(cards)}


def where_you_put(session_id, place, active):
    if session_id in active:
        return "active"
    return place["to"] if place and place["to"] != "active" else ""


def stays_quiet(card, place, active):
    """Whether you put a session away and nothing new has come up since. In an archived one, only a
    question or request that's really waiting for you counts, not a best guess."""
    to = where_you_put(card["id"], place, active)
    if to not in ("inactive", "archived") or "byYou" in card:
        return False
    # The guess that it's held up comes a while after the last activity, so it can be news even so.
    since = card["lastActive"] + (APPROVAL_WAIT if card["reason"] == HELD_UP else 0)
    return since <= place["at"] or (to == "archived" and card["guess"])


def listed(card, place, active, new, now):
    """Whether a session is on the list. Also notes on its card where you put it."""
    to = card["place"] = where_you_put(card["id"], place, active)
    card["quiet"] = stays_quiet(card, place, active)
    if to == "archived":
        # It comes back when you write in it (that puts it in Active), or when it needs you for something new.
        return card["group"] == "needs" and not card["quiet"]
    return (to in ("active", "inactive") or card["group"] != "done" or card["label"] == READY or card["id"] in new
            or now - max(card["lastActive"], opened_at.get(card["id"], 0), card.get("byYou", {}).get("at", 0)) < INACTIVE_FOR)


def tell_apart(cards):
    """Sessions with the same short name keep their full titles."""
    same = Counter(c["name"].lower() for c in cards)
    for c in cards:
        if same[c["name"].lower()] > 1:
            c["name"] = c["title"]


# ---------- searching every session ----------

library = {}                          # file -> {"session", "size", "texts"}, so only changed files are re-read
search_lock = threading.Lock()


def plain(text):
    return text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')


def read_library():
    """What was said in every session, whatever its age."""
    paths = {p for p in (CLAUDE / "projects").glob("*/*.jsonl") if SESSION_ID.fullmatch(p.stem)}
    for gone in set(library) - paths:
        del library[gone]
    for path in paths:
        book = library.setdefault(path, {"session": Session(path), "size": None, "texts": []})
        try:
            size = path.stat().st_size
            if size != book["size"]:
                book["session"].update()
                book["texts"] = [m["text"] for m in read_conversation(path) if m["who"] != "tools"]
                book["size"] = size
        except OSError:
            continue                  # deleted just now, or can't be read


def excerpt(texts, words, phrase):
    """The part of a conversation that matches best. The newest one wins a tie."""
    best, most = "", 0
    for text in reversed(texts):
        low = plain(text).lower()
        score = len(words) + 1 if phrase in low else sum(word in low for word in words)
        if score > most:
            best, most = text, score
            if score > len(words):
                break
    if not best:
        return ""
    best = re.sub(r"\[([^\]\n]+)\]\([^)\s]+\)", r"\1", best)      # a link becomes just its name
    best = " ".join(re.sub(r"\*\*|`|^#{1,6} ", "", best, flags=re.M).split())
    low = plain(best).lower()
    spots = [low.find(phrase)] if phrase in low else [low.find(w) for w in words if w in low]
    start = max(0, min(spots, default=0) - 60)
    if start:                         # don't begin in the middle of a word
        start = best.find(" ", start) + 1
    return ("…" if start else "") + tidy(best[start:], 240)


def search(query):
    """Sessions that contain every word, in their title, folder, summary or messages."""
    words = plain(query[:200]).lower().split()
    if not words:
        return {"found": [], "total": 0}
    phrase, matches = " ".join(words), []
    with search_lock:
        read_library()
        with scan_lock:
            live, now = running_sessions()[0], time.time()
            update_app_ids()
            ask_log.update()
            texts = {path.stem: book for path, book in library.items()}
            places, statuses = places_now(), statuses_now()
            try:
                active = read_ids(ACTIVE_FILE) or []
            except (OSError, ValueError, RecursionError):
                active = []
            def has_all(book):
                about = plain(" ".join([book["session"].title, book["session"].cwd, book["session"].recap, *book["texts"]])).lower()
                return all(word in about for word in words)
            for path, book in library.items():
                newer = texts.get(replaced.get(path.stem))
                if newer and has_all(newer):
                    continue          # the same session is found by its newer file
                if not book["session"].last_active:
                    continue
                card = book["session"].card(live.get(path.stem), now)
                title = plain(card["title"] + "\n" + card["name"]).lower()
                about = title + "\n" + plain(card["project"] + "\n" + book["session"].recap).lower()
                said = plain("\n".join(book["texts"])).lower()
                if not all(word in about or word in said for word in words):
                    continue
                # Best first: the title matches, then the exact phrase, then the words anywhere.
                rank = 0 if all(w in title for w in words) else 1 if phrase in about or phrase in said else 2
                card = as_you_set(card, statuses.get(path.stem))
                card["match"] = excerpt(book["texts"], words, phrase)
                card["place"] = where_you_put(path.stem, places.get(path.stem), active)
                matches.append((rank, -card["lastActive"], card))
    matches.sort(key=lambda m: m[:2])
    found = [card for _, _, card in matches[:MAX_FOUND]]
    tell_apart(found)
    return {"found": found, "total": len(matches)}


# ---------- reading a whole conversation ----------

# ---------- Mac notifications when a session needs you ----------

WATCH_EVERY = 5
SURE_AFTER = {False: 1, True: 3}      # checks in a row before telling you: more for a best guess


def due_notices(cards, seen, first):
    """The cards to tell you about now. "seen" remembers each session between checks."""
    due, here = [], {c["id"]: c for c in cards}
    for gone in set(seen) - set(here):
        del seen[gone]
    for session_id, card in here.items():
        note = seen.setdefault(session_id, {"count": 0, "told": None, "about": None})
        if card["group"] != "needs":
            note["count"], note["about"] = 0, None
            continue
        note["count"] += 1
        about = (card["reason"], card["question"] if card["guess"] else "")
        # Once per request: either it wants something else now, or it stopped needing you in
        # between. And something must have happened since, so a flicker doesn't count.
        if about == note["about"] or card["lastActive"] == note["told"]:
            continue
        if first or note["count"] >= SURE_AFTER[bool(card["guess"])]:
            note["told"], note["about"] = card["lastActive"], about
            if not first:
                due.append(card)
    return due


def notify(cards):
    """Shows one Mac notification, however many sessions need you at that moment."""
    if not cards or not NOTIFIER.exists():
        return
    title, link = "Needs you: " + cards[0]["name"], ""
    body = cards[0]["question"] or cards[0]["reason"]
    if len(cards) > 1:
        title, body = f"{len(cards)} sessions need you", ", ".join(c["name"] for c in cards)
    elif cards[0]["id"] in app_ids:
        link = "claude://claude.ai/epitaxy/" + app_ids[cards[0]["id"]]
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "NOTICE_TITLE": tidy(title, 80),
           "NOTICE_BODY": tidy(body, 200), "NOTICE_LINK": link}
    try:
        subprocess.run([str(NOTIFIER)], env=env, timeout=15, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass                          # the page still shows it


# ---------- history: what was measured, kept as spreadsheet files ----------

class History:
    """Adds rows to one file per subject and month. Only the watch thread uses it."""
    MAC_ROW_EVERY = 60
    TOKENS_ROW_EVERY = 10 * 60
    USAGE_WHEN_CLOSED = 10 * 60       # checks of your plan usage while the page is closed
    COLUMNS = {
        "mac": ["Time", "Memory pressure", "Memory used (GB)", "Memory total (GB)", "Swap (GB)", "Processor (%)",
                "Busiest app", "Claude memory (GB)", "Open sessions", "Heat", "Battery (%)", "Plugged in",
                "Disk free (GB)", "Most memory: app", "Most memory (GB)", "Chip temperature (°C)"],
        "usage": ["Time", "Limit", "Used (%)", "Resets"],
        "sessions": ["Time", "Session", "Project", "Status", "Why", "New tokens", "Re-read tokens",
                     "Written tokens", "Session id"],
        # Only while the Mac is stressed: a sentence or two of what Claude said it was doing.
        "stress": ["Time", "Session", "Doing", "Session id"]}

    def __init__(self, folder):
        self.folder = folder
        self.mac_at, self.limits = 0, {}
        self.doing = {}               # session id -> what its last stress row said
        self.checked = set()          # files whose column names are up to date
        self.sessions = None          # session id -> what its last row said

    def file(self, subject, now):
        return self.folder / f"{subject}-{datetime.fromtimestamp(now):%Y-%m}.csv"

    def add(self, subject, now, rows):
        if not rows:
            return
        self.folder.mkdir(exist_ok=True)
        path = self.file(subject, now)
        is_new = not path.exists() or not path.stat().st_size
        if not is_new and subject not in self.checked:
            self.update_header(path, self.COLUMNS[subject])
        self.checked.add(subject)
        # The mark at the start of the file tells spreadsheet apps how accents are stored.
        with open(path, "a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as file:
            table = csv.writer(file)
            if is_new:
                table.writerow(self.COLUMNS[subject])
            for row in rows:
                table.writerow([self.stamp(now)] + [self.cell(value) for value in row])

    @staticmethod
    def update_header(path, columns):
        """Names columns that were added since this month's file was started. The rows stay as they are."""
        with open(path, encoding="utf-8-sig", newline="") as file:
            header, rows = next(csv.reader([file.readline()]), []), file.read()
        if len(header) < len(columns) and header == columns[:len(header)]:
            new = path.with_suffix(".new")
            with open(new, "w", encoding="utf-8-sig", newline="") as file:
                csv.writer(file).writerow(columns)
                file.write(rows)
            new.replace(path)         # all at once, so a crash can't leave half a file

    @staticmethod
    def stamp(when):
        return f"{datetime.fromtimestamp(when):%Y-%m-%d %H:%M:%S}" if when else ""

    @staticmethod
    def cell(value):
        # A name that starts like a formula would be run by a spreadsheet app.
        return "'" + value if isinstance(value, str) and value[:1] in tuple("=+-@") and value else value

    def last_rows(self, now):
        """What was saved before a restart, so the same thing isn't written twice."""
        found = {}
        try:
            with open(self.file("sessions", now), newline="", encoding="utf-8-sig") as file:
                for row in csv.reader(line.replace("\0", "") for line in file):
                    if len(row) == 9 and SESSION_ID.fullmatch(row[8]):
                        found[row[8]] = {"status": (row[3], row[4]), "tokens": tuple(row[5:8]), "time": 0}
        except (OSError, ValueError, csv.Error):
            pass
        return found

    def record(self, cards, open_sessions):
        now = time.time()
        self.record_sessions(cards, now)
        if now - self.mac_at >= self.MAC_ROW_EVERY:
            self.mac_at = now
            current_mac(open_sessions)
            facts = dict(mac_numbers)
            if facts:
                self.add("mac", now, [[facts.get(name, "") for name in self.COLUMNS["mac"][1:]]])
                if mac_reading(facts)["level"]:
                    self.record_doing(cards, now)
                else:
                    self.doing.clear()
        # The page asks for this once a minute. With the page closed, less often is enough.
        if now - usage_times["tried"] >= self.USAGE_WHEN_CLOSED or 0 < usage_times["failures"] < 3:
            current_usage()
        self.record_usage(now)

    def record_doing(self, cards, now):
        rows, working = [], [card for card in cards if card["group"] == "working"]
        with window_lock:
            if working:
                read_activities(now)
            for card in working:
                doing = " ".join(doing_then(card["id"], now - 90, now, most=1))
                if doing and self.doing.get(card["id"]) != doing:
                    self.doing[card["id"]] = doing
                    rows.append([card["name"], doing, card["id"]])
        self.add("stress", now, rows)

    def record_usage(self, now):
        rows = []
        for limit in list(usage["limits"]):
            # The reset time can wobble by a second between checks.
            said = (limit["percent"], round((limit["resets"] or 0) / 60))
            if self.limits.get(limit["name"]) != said:
                self.limits[limit["name"]] = said
                rows.append([limit["name"], limit["percent"], self.stamp(limit["resets"])])
        self.add("usage", now, rows)

    def record_sessions(self, cards, now):
        if self.sessions is None:
            self.sessions = self.last_rows(now)
        rows, wrote = [], {}
        for card in cards:
            count = card["tokens"] or {}
            tokens = tuple(str(count.get(k, "")) for k in ("new", "reread", "written"))
            status = (card["label"], card["reason"])
            last = self.sessions.get(card["id"])
            if last and last["status"] == status and (
                    last["tokens"] == tokens or now - last["time"] < self.TOKENS_ROW_EVERY):
                continue
            rows.append([card["name"], card["project"], *status, *tokens, card["id"]])
            wrote[card["id"]] = {"status": status, "tokens": tokens, "time": now}
        self.add("sessions", now, rows)
        self.sessions.update(wrote)   # only once they're really saved


history = History(HISTORY)


def open_history(_request):
    """Shows the folder with the history files in Finder."""
    try:
        HISTORY.mkdir(exist_ok=True)
        subprocess.run(["/usr/bin/open", str(HISTORY)], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Refused("The history folder couldn’t be opened.")
    return {}


# ---------- the history page: the saved files, read back as graphs ----------

# How far back each choice on the page goes, and how much time one point on a graph stands for.
RANGES = {"10m": (10 * 60, 60), "30m": (30 * 60, 60), "1h": (60 * 60, 60), "3h": (3 * 60 * 60, 60),
          "6h": (6 * 60 * 60, 60), "24h": (DAY, 5 * 60), "7d": (7 * DAY, 30 * 60), "30d": (30 * DAY, 2 * 60 * 60)}
PRESSURE = {"Normal": 0, "High": 1, "Critical": 2}
HEAT = {"Normal": 0, "Warm": 1, "Hot": 2}
STRESS_GAP = 3 * 60           # readings closer together than this belong to the same stressed stretch
WORKING_LASTS = 12 * 60       # a "Working" row counts for this long, unless a newer row says otherwise
MAX_EPISODES = 30
tables = {}                   # file -> what's been read of it, so each look reads only the new rows
tables_lock = threading.Lock()


def saved_text(value):
    """A cell as it was meant: the dashboard puts ' in front of names that look like formulas."""
    return value[1:] if value[:2] in ("'=", "'+", "'-", "'@") else value


def saved_number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and abs(number) < 1e15 else None    # leaves out "nan"


def read_table(path):
    """The rows of one history file as [(time, {column: cell})], oldest first."""
    try:
        info = path.stat()
    except OSError:
        return []
    table = tables.get(path)
    if not table or table["inode"] != info.st_ino or info.st_size < table["offset"]:
        table = tables[path] = {"inode": info.st_ino, "offset": 0, "header": None, "rows": []}
    if info.st_size > table["offset"]:
        with open(path, "rb") as file:
            file.seek(table["offset"])
            data = file.read(info.st_size - table["offset"])
        end = data.rfind(b"\n") + 1   # a row still being written waits for the next look
        text = data[:end].decode("utf-8", errors="replace")
        if table["offset"] == 0:
            text = text.lstrip("\ufeff")
        table["offset"] += end
        for row in csv.reader(line.replace("\0", "") for line in text.splitlines()):
            if table["header"] is None:
                table["header"] = row
                continue
            try:
                when = datetime.strptime(row[0], "%Y-%m-%d %H:%M:%S").timestamp()
            except (IndexError, ValueError):
                continue
            table["rows"].append((when, {name: saved_text(cell) for name, cell in zip(table["header"], row)}))
    return table["rows"]


def saved_rows(subject, start, end):
    """Saved rows about one subject from start to end, across monthly files."""
    found, month = [], datetime.fromtimestamp(start).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    last = datetime.fromtimestamp(end)
    with tables_lock:
        while (month.year, month.month) <= (last.year, last.month):
            rows = read_table(HISTORY / f"{subject}-{month:%Y-%m}.csv")
            found += [(when, row) for when, row in rows if start <= when <= end]
            month = (month + timedelta(days=32)).replace(day=1)
        while len(tables) > 12:      # a year of files is plenty to keep in mind
            del tables[next(iter(tables))]
    return found


def mac_reading(row):
    """One saved Mac reading as numbers, with how stressed the Mac was: 0 fine, 1 stressed, 2 very."""
    total, used = saved_number(row.get("Memory total (GB)")), saved_number(row.get("Memory used (GB)"))
    claude, cpu = saved_number(row.get("Claude memory (GB)")), saved_number(row.get("Processor (%)"))
    pressure, heat = PRESSURE.get(row.get("Memory pressure")), HEAT.get(row.get("Heat"))
    share = 100 * claude / total if claude is not None and total else None
    levels = [pressure or 0, heat or 0]
    if cpu is not None:
        levels.append(2 if cpu >= 90 else 1 if cpu >= 70 else 0)
    if share is not None:
        levels.append(2 if share >= 60 else 1 if share >= 40 else 0)
    return {"mem": round(100 * used / total) if used is not None and total else None,
            "memGB": used, "pressure": pressure, "cpu": cpu, "claude": claude, "share": share, "heat": heat,
            "temp": saved_number(row.get("Chip temperature (°C)")),
            "swap": saved_number(row.get("Swap (GB)")), "open": saved_number(row.get("Open sessions")),
            "busy": row.get("Busiest app", ""), "big": row.get("Most memory: app", ""),
            "bigGB": saved_number(row.get("Most memory (GB)")), "level": max(levels)}


def session_rows(start, end):
    """What each session was doing: {session id: [(time, status, tokens, name)]}, oldest first."""
    found = {}
    for when, row in saved_rows("sessions", start, end):
        session_id = row.get("Session id", "")
        if SESSION_ID.fullmatch(session_id):
            tokens = sum(int(saved_number(row.get(k)) or 0) for k in ("New tokens", "Re-read tokens", "Written tokens"))
            found.setdefault(session_id, []).append((when, row.get("Status", ""), tokens, row.get("Session", "")))
    return found


def working_spans(by_session):
    """[(from, to, session id, name)] for each stretch a session was saved as Working."""
    spans = []
    for session_id, rows in by_session.items():
        for i, (when, status, _tokens, name) in enumerate(rows):
            if status == "Working":
                ends = rows[i + 1][0] if i + 1 < len(rows) else when + WORKING_LASTS
                spans.append((when, min(ends, when + WORKING_LASTS), session_id, name))
    return spans


def tokens_between(rows, start, end):
    """How many tokens a session used from start to end, going by its saved rows."""
    before = [tokens for when, _s, tokens, _n in rows if when < start]
    during = [tokens for when, _s, tokens, _n in rows if start <= when <= end]
    if not during:
        return 0
    return max(0, during[-1] - (before[-1] if before else during[0]))


def stressed_stretches(readings, by_session, spans):
    """Times the Mac was stressed for more than a moment, newest first, with what was going on."""
    stretches, current = [], None
    for when, reading in readings:
        if reading["level"]:
            if current and when - current["rows"][-1][0] <= STRESS_GAP:
                current["rows"].append((when, reading))
            else:
                current = {"rows": [(when, reading)]}
                stretches.append(current)
    found = []
    for stretch in stretches:
        rows = [r for _, r in stretch["rows"]]
        start, end = stretch["rows"][0][0], stretch["rows"][-1][0]
        level = max(r["level"] for r in rows)
        if len(rows) < 2 and level < 2:
            continue                  # one reading alone is a spike
        causes = []
        worst = max((r["pressure"] or 0 for r in rows), default=0)
        big = Counter(r["big"] for r in rows if r["big"]).most_common(1)
        if worst:
            peak = max((r["bigGB"] or 0 for r in rows if r["big"] == big[0][0]), default=0) if big else 0
            open_now = max((r["open"] or 0 for r in rows), default=0)
            causes.append(f"Memory pressure reached {'Critical' if worst == 2 else 'High'}"
                          + (f". {big[0][0]} used the most memory, up to {peak:.1f} GB" if big else "")
                          + (f", with {open_now:.0f} sessions open" if big and big[0][0] == "Claude" and open_now else ""))
        hot = [r for r in rows if (r["cpu"] or 0) >= 70]
        if hot:
            busy = Counter(r["busy"] for r in hot if r["busy"]).most_common(1)
            causes.append(f"Processor up to {max(r['cpu'] for r in hot):.0f}%"
                          + (f", busiest app {busy[0][0]}" if busy else ""))
        heat = max((r["heat"] or 0 for r in rows), default=0)
        if heat:
            causes.append("The Mac ran " + ("hot and slowed itself down" if heat == 2 else "warm"))
        claude = [r for r in rows if (r["share"] or 0) >= 40]
        if claude and not (worst and big and big[0][0] == "Claude"):     # already said above
            top = max(claude, key=lambda r: r["claude"] or 0)
            causes.append(f"Claude used up to {top['claude']:.1f} GB of memory"
                          + (f" with {top['open']:.0f} sessions open" if top["open"] else ""))
        working = {}
        for began, ended, session_id, name in spans:
            if began <= end + 60 and ended >= start:
                working[session_id] = name
        busy_sessions = sorted(({"id": i, "name": name, "tokens": tokens_between(by_session.get(i, []), start, end + 60)}
                                for i, name in working.items()), key=lambda s: -s["tokens"])
        found.append({"start": start, "end": end + 60, "level": level, "causes": causes, "sessions": busy_sessions[:5],
                      "more": max(0, len(busy_sessions) - 5)})
    return found[::-1][:MAX_EPISODES]


def add_doing(episodes):
    """Adds what each session was doing in each stressed stretch: from the session itself while
    Claude Code still has it, or else what was saved at the time."""
    if not episodes:
        return
    saved = saved_rows("stress", min(e["start"] for e in episodes) - 60, time.time())
    with window_lock:
        read_activities(time.time())
        for episode in episodes:
            start, end = episode["start"] - 60, episode["end"]
            for session in episode["sessions"]:
                then = [row.get("Doing", "") for when, row in saved
                        if start <= when <= end + 60 and row.get("Session id") == session["id"]]
                session["doing"] = doing_then(session["id"], start, end) or list(dict.fromkeys(then))[-3:]


def history_page(span_name):
    """Everything the history page draws, for the chosen stretch of time."""
    if span_name not in RANGES:
        span_name = "24h"
    span, step = RANGES[span_name]
    end = time.time()
    start = end - span
    readings = [(when, mac_reading(row)) for when, row in saved_rows("mac", start, end)]
    by_session = session_rows(start - WORKING_LASTS, end)
    spans = working_spans(by_session)
    buckets = {}
    for when, reading in readings:
        bucket = buckets.setdefault(int((when - start) // step), {"rows": [], "ids": {}})
        bucket["rows"].append(reading)
    for began, ended, session_id, name in spans:
        first, last = int((max(began, start) - start) // step), int((min(ended, end) - start) // step)
        for index in range(max(0, first), last + 1):
            buckets.setdefault(index, {"rows": [], "ids": {}})["ids"][session_id] = name
    points = []
    for index in sorted(buckets):
        rows, names = buckets[index]["rows"], sorted(buckets[index]["ids"].values())
        top = lambda key: max((r[key] for r in rows if r[key] is not None), default=None)
        most = lambda key: (Counter(r[key] for r in rows if r[key]).most_common(1) or [("", 0)])[0][0]
        points.append({"t": start + index * step, "mem": top("mem"), "pressure": top("pressure"), "cpu": top("cpu"),
                       "claude": top("claude"), "heat": top("heat"),
                       "temp": None if top("temp") is None else in_your_unit(top("temp")), "swap": top("swap"), "open": top("open"),
                       "busy": most("busy"), "big": most("big"), "level": top("level") if rows else None,
                       "working": len(names), "names": names[:4], "readings": len(rows)})
    usage_points, before = [], {}
    for when, row in saved_rows("usage", start - 7 * DAY, end):
        percent = saved_number(row.get("Used (%)"))
        if percent is None or row.get("Limit") not in ("5-hour", "Weekly"):
            continue
        point = {"t": max(when, start), "limit": row["Limit"], "percent": percent}
        # Of the readings from before the stretch, only the last of each limit matters: the line starts there.
        if when < start:
            before[row["Limit"]] = point
        else:
            usage_points.append(point)
    usage_points = list(before.values()) + usage_points
    episodes = stressed_stretches(readings, by_session, spans)
    add_doing(episodes)
    return {"range": span_name, "start": start, "end": end, "step": step, "theme": app_theme(),
            "usage": current_usage(), "points": points,
            "projects": usage_by_project(),
            "tempPoints": [in_your_unit(t) for t in TEMP_POINTS], "tempUnit": degrees(0)[-1], "usageLines": usage_points, "episodes": episodes,
            "stressedMinutes": round(sum(e["end"] - e["start"] for e in episodes) / 60),
            "saved": bool(readings)}


def watch():
    """Keeps checking while the dashboard runs, even if the page is closed."""
    seen, first = {}, True            # what already needs you at the start is old news
    while True:
        try:
            now = scan(for_page=False)
            due = [card for card in due_notices(now["sessions"], seen, first) if card["id"] not in now["quiet"]]
            first = False
            if settings["notifications"]:
                notify(due)
        except Exception as error:    # one bad check mustn't end the notifications
            print("Notification check failed:", type(error).__name__, flush=True)
        else:
            try:
                history.record(now["sessions"], now["open"])
            except Exception as error:
                print("History couldn’t be saved:", type(error).__name__, flush=True)
        time.sleep(WATCH_EVERY)


def find_session(session_id):
    """Only a real session file can match, because the id must be a plain UUID."""
    if not SESSION_ID.fullmatch(session_id):
        return None
    return next((CLAUDE / "projects").glob(f"*/{session_id}.jsonl"), None)


def read_conversation(path):
    """Every message in order, with Claude's tool use boiled down to short notes."""
    messages, tools, seen, question_ids = [], Counter(), set(), set()

    def add(who, text, when):
        text = text.strip()
        if not text:
            return
        if tools:
            used = ", ".join(name + (f" ×{n}" if n > 1 else "") for name, n in tools.items())
            messages.append({"who": "tools", "text": "Used " + used, "time": None})
            tools.clear()
        messages.append({"who": who, "text": text, "time": when or None})

    def read(entry):
        kind, when = entry.get("type"), as_time(entry.get("timestamp"))
        if entry.get("isSidechain") is True or entry.get("isMeta") or entry.get("isCompactSummary"):
            return
        if kind in ("user", "assistant", "attachment") and entry.get("uuid"):
            if entry["uuid"] in seen:
                return
            seen.add(entry["uuid"])
        if kind == "attachment":      # messages you sent while Claude was mid-reply
            note = as_dict(entry.get("attachment"))
            if note.get("type") == "queued_command" and as_dict(note.get("origin")).get("kind") == "human":
                add("you", clean(block_text(content_blocks({"content": note.get("prompt")}))), when)
        elif kind == "user":
            blocks = content_blocks(entry.get("message"))
            for block in blocks:
                if block.get("type") == "tool_result" and block.get("tool_use_id") in question_ids:
                    add("you", clean(block_text(content_blocks(block))), when)
                elif block.get("type") == "image":
                    add("you", "[picture]", when)
            text = block_text(blocks)
            if text.startswith("[Request interrupted"):
                add("tools", "You stopped Claude here", when)
            else:
                add("other" if entry.get("hostSaysNotTyped") else "you", clean(text), when)
        elif kind == "assistant":
            for block in content_blocks(entry.get("message")):
                if block.get("type") == "text":
                    add("claude", as_text(block.get("text")), when)
                elif block.get("type") == "tool_use":
                    name, given = as_text(block.get("name")), as_dict(block.get("input"))
                    if name == "AskUserQuestion":
                        question_ids.add(block.get("id"))
                        for q in given.get("questions") or []:
                            choices = [as_text(as_dict(o).get("label")) for o in as_dict(q).get("options") or []]
                            add("claude", as_text(as_dict(q).get("question")) + "".join(f"\n- {c}" for c in choices), when)
                    elif name == "ExitPlanMode":
                        add("claude", as_text(given.get("plan")), when)
                    elif name.endswith("__wrap_up"):
                        continue      # its recap is the summary, its question is in the reply
                    elif not name.endswith("__update_plan"):
                        tools[name.split("__")[-1].replace("_", " ")] += 1

    with open(path, "rb") as file:
        for line in file:
            if not line.endswith(b"\n"):
                break
            try:
                entry = json.loads(line)
                if isinstance(entry, dict):
                    read(entry)
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                continue
    if tools:
        messages.append({"who": "tools", "text": "Used " + ", ".join(
            name + (f" ×{n}" if n > 1 else "") for name, n in tools.items()), "time": None})
    return messages


opened = {}                           # older sessions being read, so each check reads only what's new


def conversation(session_id, known_size):
    path = find_session(session_id)
    if not path:
        return None
    answer = {"id": session_id, "theme": app_theme(), "usage": current_usage()}
    with scan_lock:
        session = sessions.get(path) or opened.pop(path, None) or Session(path)
        if path not in sessions:
            opened[path] = session    # newest last
            while len(opened) > 5:
                del opened[next(iter(opened))]
        session.update()
        update_app_ids()
        ask_log.update()
        live = running_sessions()[0].get(session_id)
        card = as_you_set(session.card(live, time.time()), statuses_now().get(session_id))
        answer.update(card=card, size=path.stat().st_size)
    if str(answer["size"]) != known_size:
        answer["messages"] = read_conversation(path)
    return answer


# ---------- finding Claude Code, which knows your plan usage ----------

def find_claude():
    """The Claude Code program: the installed command, or the one inside the Claude app."""
    command = shutil.which("claude")
    if command:
        return command
    folder = Path.home() / "Library/Application Support/Claude/claude-code"
    found = [p for p in folder.glob("*/*/claude.app/Contents/MacOS/claude") if os.access(p, os.X_OK)]
    version = lambda p: [int(n) for n in re.findall(r"\d+", p.relative_to(folder).parts[0])]
    return str(max(found, key=version)) if found else None


def clean_env():
    """Leave out settings from any Claude session that started this dashboard."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTHROPIC"))}


# ---------- plan usage ----------

usage = {"status": "checking", "limits": []}   # what the page shows
usage_checks = set()                  # checks running right now, so quitting can stop them
usage_times = {"tried": 0, "worked": 0, "failures": 0}
usage_lock = threading.Lock()


def ask_usage():
    """Asks Claude Code for your plan limits. It uses its own sign-in, and no prompt is sent."""
    claude = find_claude()
    if not claude:
        raise OSError("Claude Code not found")
    question = {"type": "control_request", "request_id": "usage",
                "request": {"subtype": "get_usage", "skip_behaviors": True}}
    process = subprocess.Popen(
        [claude, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
         "--no-session-persistence", "--strict-mcp-config", "--setting-sources", "", "--tools", ""],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
        errors="replace", cwd=PAGE.parent, env=clean_env())
    usage_checks.add(process)
    try:
        output = process.communicate(json.dumps(question) + "\n", timeout=30)[0]
    finally:
        if process.poll() is None:    # it took too long
            process.kill()
            process.wait()
        usage_checks.discard(process)
    for line in output.splitlines():
        try:
            answer = as_dict(as_dict(json.loads(line)).get("response"))
        except ValueError:
            continue
        if answer.get("request_id") == "usage" and answer.get("subtype") == "success":
            return as_dict(answer.get("response"))
    raise ValueError("no usage in the answer")


def read_limits(answer):
    names = {"session": "5-hour", "weekly_all": "Weekly"}
    limits = []
    for limit in as_dict(answer.get("rate_limits")).get("limits") or []:
        limit = as_dict(limit)
        kind, percent = as_text(limit.get("kind")), limit.get("percent")
        if not isinstance(percent, (int, float)) or isinstance(percent, bool):
            continue
        name = names.get(kind)
        if not name and kind.startswith("weekly"):      # a weekly limit for one model
            model = as_dict(as_dict(limit.get("scope")).get("model"))
            name = "Weekly · " + (as_text(model.get("display_name")) or "one model")
        if name:
            limits.append({"name": name, "percent": min(100, max(0, round(percent))),
                           "severity": as_text(limit.get("severity")),
                           "resets": as_time(limit.get("resets_at")) or None})
    return limits


# How far back to look for how fast you're going, how much of that is needed to judge it, and what to
# round the time to. In seconds.
PACE = {"5-hour": (60 * 60, 15 * 60, 10 * 60), "Weekly": (DAY, 6 * 60 * 60, 60 * 60)}
STARTED = time.time()


def recent_use(limit, now):
    """(percent used, over how many seconds) lately, or None if there's too little to go by."""
    name, percent, resets = limit["name"], limit["percent"], limit["resets"]
    if name not in PACE or not resets or resets <= now or percent >= 100:
        return None
    look_back, enough = PACE[name][:2]
    opened_at = resets - WINDOWS[name]
    earlier = (opened_at, 0)          # every window starts at 0%
    for when, row in saved_rows("usage", max(opened_at, now - WINDOWS[name]), now):
        try:
            same = abs(datetime.strptime(row.get("Resets", ""), "%Y-%m-%d %H:%M:%S").timestamp() - resets) < 600
        except ValueError:
            continue
        used = saved_number(row.get("Used (%)"))
        if row.get("Limit") == name and same and used is not None and when <= now - enough:
            if when > now - look_back and earlier[0] > opened_at:
                break                 # the last one from before that stretch is the place to start
            earlier = (when, used)
            if when > now - look_back:
                break
    since, before = earlier
    # A new row is saved when the number changes, so it was still the same when the stretch began.
    if since < now - look_back and STARTED <= now - look_back:
        since = now - look_back
    return (max(0, percent - before), now - since) if now - since >= enough else None


def forecast(limit, now):
    """For the usage details: your speed in percent an hour, and either when it runs out or how full
    it will be at the reset."""
    lately = recent_use(limit, now)
    if not lately:
        return None
    speed, step = lately[0] / lately[1], PACE[limit["name"]][2]
    at_reset = limit["percent"] + speed * (limit["resets"] - now)
    return {"over": round(lately[1] / 3600, 1), "perHour": round(speed * 3600, 1), "atReset": round(at_reset) if at_reset < 100 else None,
            "end": round((now + (100 - limit["percent"]) / speed) / step) * step if at_reset >= 100 else None}


def check_usage():
    try:
        answer = ask_usage()
        limits = read_limits(answer)
        if limits:
            for limit in limits:
                limit["forecast"] = forecast(limit, time.time())
            usage.update(status="ok", limits=limits)
        elif answer.get("rate_limits_available") is False:
            usage.update(status="none", limits=[])      # an account without plan limits
        else:
            raise ValueError("no limits in the answer")
        usage_times.update(worked=time.time(), failures=0)
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError) as problem:
        print("Could not check your usage:", type(problem).__name__, problem if type(problem) is ValueError else "",
              file=sys.stderr, flush=True)
        # One check can fail by chance, so try again in 10 seconds before saying anything.
        usage_times["failures"] += 1
        if usage_times["failures"] < 3:
            usage_times["tried"] = time.time() - USAGE_EVERY + 10
        # Keep showing the last numbers for a while. Old ones would be misleading.
        elif time.time() - usage_times["worked"] > 10 * USAGE_EVERY:
            usage.update(status="unavailable", limits=[])


def current_usage():
    """The latest numbers. Checks for newer ones in the background, so the page never waits."""
    with usage_lock:
        due = time.time() - usage_times["tried"] >= USAGE_EVERY
        if due:
            usage_times["tried"] = time.time()
    if due:
        threading.Thread(target=check_usage, daemon=True).start()
    return dict(usage)


def check_now(_request):
    """You asked for a refresh, so your usage and the GitHub marks are checked at the next look, not when they're due."""
    with usage_lock:
        if not usage_checks and time.time() - usage_times["tried"] >= 10:
            usage_times["tried"] = 0
    repos_checked["at"] = 0
    return {}


# ---------- what got done in a usage window ----------

# Everything here comes from what the session files already say: no prompt is sent, so it uses none of your limit.
WINDOWS = {"5-hour": 5 * 60 * 60, "Weekly": 7 * DAY}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SHOW_DONE = 8                 # sessions listed in the breakdown, most active first
activities = {}               # file -> Activity, so each look reads only what's new
window_lock = threading.Lock()


def work_day(when):
    return (datetime.fromtimestamp(when) - timedelta(hours=DAY_STARTS)).date()


class Activity(Session):
    """A session, plus when each thing in it happened, so any stretch of time can be counted."""

    def reset(self):
        super().reset()
        # Each thing is kept under its own id, because a session that carries on in a new file
        # takes its old messages along, and they mustn't be counted twice.
        self.typed = {}               # message id -> when you wrote it
        self.replied = {}             # Claude's message id -> when it wrote text
        self.tokens_at = {}           # message id -> when its tokens were used
        self.edits = {}               # tool id -> (when, file) for each file change Claude asked to make
        self.commits, self.prs = {}, {}
        self.stages = []              # each thing Claude said it was doing, with when its steps ran
        self.asked = ""               # the last thing you wrote
        self.recaps, self.says = {}, {}      # day -> Claude's last recap, and the last thing it wrote
        self.said = ""                # the last thing Claude wrote, not counting a note that usage ran out

    def read_entry(self, entry):
        typed, begun, recap = self.last_typed, self.begun, self.recap
        super().read_entry(entry)
        kind, when = entry.get("type"), as_time(entry.get("timestamp"))
        if entry.get("isSidechain") is True or not when:
            return
        if self.recap != recap:
            self.recaps[work_day(when)] = self.recap
        if self.last_typed > typed or (self.begun and not begun):
            self.typed[as_text(entry.get("uuid")) or str(when)] = when
            if self.last_message and self.last_message["who"] == "You":
                self.asked = self.last_message["text"]
        if kind == "user" and self.stages:
            for block in content_blocks(as_dict(entry.get("message"))):
                if block.get("type") == "tool_result":
                    for stage in self.stages[-5:]:
                        began = stage["running"].pop(as_text(block.get("tool_use_id")), None)
                        if began:
                            stage["steps"].append((began, when))
        if kind != "assistant":
            return
        message = as_dict(entry.get("message"))
        key = as_text(message.get("id")) or as_text(entry.get("uuid"))
        blocks = content_blocks(message)
        if key in self.usage:
            self.tokens_at.setdefault(key, when)
        if key and block_text(blocks).strip() and not self.paused and not self.error:
            self.replied.setdefault(key, when)
            self.said = self.says[work_day(when)] = block_text(blocks)
            self.stages.append({"at": when, "text": brief(tidy(self.said)), "steps": [], "running": {}})
        for block in blocks:
            if block.get("type") != "tool_use":
                continue
            name, given = as_text(block.get("name")).split("__")[-1], as_dict(block.get("input"))
            tool_id = as_text(block.get("id")) or f"{key} {len(self.edits)} {len(self.commits)}"
            if self.stages:
                self.stages[-1]["running"][tool_id] = when
            if name in EDIT_TOOLS:
                file = as_text(given.get("file_path") or given.get("notebook_path"))
                if file:
                    self.edits[tool_id] = (when, file)
            elif name == "Bash":
                command = as_text(given.get("command"))
                if re.search(r"\bgit\b[^\n|;&]*\bcommit\b", command):
                    self.commits[tool_id] = when
                if re.search(r"\bgh\s+pr\s+create\b", command):
                    self.prs[tool_id] = when


def count_window(parts, start, end, counted):
    """What happened from start to end in one session, which may be spread over several files."""
    def fresh(kind, when_of=lambda value: value):
        found = {}
        for part in parts:
            for key, value in getattr(part, kind).items():
                if start <= when_of(value) < end and (kind, key) not in counted:
                    counted.add((kind, key))
                    found[key] = value
        return found

    used = {key: sum(part.usage[key]) for part in parts for key in part.tokens_at if key in part.usage}
    return {"typed": len(fresh("typed")), "replies": len(fresh("replied")),
            "tokens": sum(used.get(key, 0) for key in fresh("tokens_at")),
            "files": {file for _, file in fresh("edits", lambda value: value[0]).values()},
            "commits": len(fresh("commits")), "prs": len(fresh("prs"))}


def window_span(name):
    """(start, end, sure) of the usage window that's running now. Without a reset time, the last 5 hours or 7 days."""
    limit = next((l for l in usage["limits"] if l["name"] == name), None)
    now = time.time()
    if limit and (limit["resets"] or 0) > now:
        return limit["resets"] - WINDOWS[name], limit["resets"], True
    return now - WINDOWS[name], now, False


def usage_window(request):
    name = as_text(request.get("name"))
    if name not in WINDOWS:
        raise Refused("Unknown window.")
    usage_now = current_usage()
    start, end, sure = window_span(name)
    done, paused, totals = work_between(start, end)
    return {"name": name, "start": start, "end": end, "sure": sure, "totals": totals,
            "done": done[:SHOW_DONE], "more": max(0, len(done) - SHOW_DONE), "paused": paused,
            "usage": usage_now, "theme": app_theme()}


def usage_details():
    """Tokens used in each window that's running now, and about how many are left. Claude only gives
    a percent, so what's left is worked out from how many tokens that percent took so far."""
    found = {}
    for limit in current_usage()["limits"]:
        if limit["name"] not in WINDOWS or (limit["resets"] or 0) <= time.time():
            continue
        start, end, _ = window_span(limit["name"])
        totals = work_between(start, end)[2]
        used, percent = totals["tokens"], limit["percent"]
        found[limit["name"]] = {"used": used, "typed": totals["typed"],
                                "left": round(used * (100 - percent) / percent) if used and percent >= 5 else None}
    return found


def usage_by_project():
    """Each project's share of this week's tokens, biggest first."""
    start, end, sure = window_span("Weekly")
    found, names = Counter(), {}
    for session in work_between(start, end)[0]:       # most tokens first, so the first names are the biggest
        found[session["place"]] += session["tokens"]
        names.setdefault(session["place"], []).append(session["name"])
    return {"start": start, "sure": sure, "total": sum(found.values()),
            "list": [{"name": name, "tokens": tokens, "sessions": names[name]} for name, tokens in found.most_common() if tokens]}


def daily_recap(days_ago):
    """What each session got done on one day, going by what Claude already wrote."""
    days_ago = int(days_ago) if re.fullmatch(r"[0-6]", days_ago) else 0
    day = work_day(time.time()) - timedelta(days=days_ago)
    begins = lambda date: datetime(date.year, date.month, date.day, DAY_STARTS).timestamp()
    start, end = begins(day), begins(day + timedelta(days=1))
    done, _, totals = work_between(start, end, day)
    return {"theme": app_theme(), "usage": current_usage(), "ago": days_ago, "start": start, "done": done, "totals": totals}


def read_activities(now):
    """Brings the last week's sessions up to date. Only with window_lock held."""
    paths = set()
    for path in (CLAUDE / "projects").glob("*/*.jsonl"):
        try:
            # The longest window, plus a day, so a session paused a while ago is still found.
            if SESSION_ID.fullmatch(path.stem) and now - path.stat().st_mtime < WINDOWS["Weekly"] + DAY:
                paths.add(path)
        except OSError:
            continue
    for gone in set(activities) - paths:
        del activities[gone]
    for path in paths:
        try:
            activities.setdefault(path, Activity(path)).update()
        except OSError:
            activities.pop(path, None)


def doing_then(session_id, start, end, most=3):
    """What Claude said it was doing in a session from start to end, in order. When that's more than
    `most` things, the ones whose steps took longest. Only with window_lock held."""
    found, latest = {}, None
    for path, activity in activities.items():
        if newest_id(path.stem) != newest_id(session_id):
            continue
        for stage in activity.stages:
            if stage["at"] > end:
                break
            if stage["at"] > start - 10 * 60 and (not latest or stage["at"] >= latest["at"]):
                latest = stage
            # A step that never finished, say because you stopped it, counts for 10 minutes at most.
            running = [(began, began + 10 * 60) for began in stage["running"].values()]
            took = sum(max(0, min(ended, end) - max(began, start)) for began, ended in stage["steps"] + running)
            if took:                  # a copied session has the same words again, so go by those
                found[stage["text"]] = (stage["at"], took)
    longest = sorted(found.items(), key=lambda item: -item[1][1])[:most]
    if not longest and latest:
        return [latest["text"]]
    return [text for text, (at, _) in sorted(longest, key=lambda item: item[1][0])]


def work_between(start, end, day=None):
    """What each session did from start to end, most tokens first, which ones are paused, and the totals.
    With a day, the summaries are what Claude wrote that day."""
    now = time.time()
    with window_lock:
        read_activities(now)
        with scan_lock:
            live = running_sessions()[0]
            update_app_ids()
            ask_log.update()
            done, paused, files, counted = [], [], set(), set()
            ids = {path.stem for path in activities}
            groups = {}               # each session with the older files it came from
            for path, activity in activities.items():
                newest = replaced.get(path.stem)
                groups.setdefault(newest if newest in ids else path.stem, []).append(activity)
            # Oldest first, so what a copy brought along counts for the session it came from.
            began = lambda item: min(min(part.typed.values(), default=now) for part in item[1])
            outside_app = lambda item: item[0] not in app_ids
            for session_id, parts in sorted(groups.items(), key=lambda item: (outside_app(item), began(item))):
                activity = next(part for part in parts if part.path.stem == session_id)
                path = activity.path
                if not activity.last_active:
                    continue
                counts = count_window(parts, start, end, counted)
                busy = counts["typed"] or counts["replies"] or counts["files"] or counts["tokens"]
                card = activity.card(live.get(path.stem), now) if busy or activity.paused else None
                if busy:
                    files |= counts["files"]
                    words = activity.recap or tidy(activity.said)
                    if day:
                        newest_first = [activity] + [part for part in parts if part is not activity]
                        words = (next((p.recaps[day] for p in newest_first if day in p.recaps), "")
                                 or tidy(next((p.says[day] for p in newest_first if day in p.says), "")))
                    # A worktree is a second copy of a project, so it counts as that project.
                    place = os.path.basename(re.sub(r"/\.claude/worktrees/.*", "", activity.cwd)) or card["project"]
                    done.append(dict(counts, files=len(counts["files"]), id=card["id"], inApp=card["inApp"], name=card["name"],
                                     title=card["title"], project=card["project"], label=card["label"],
                                     group=card["group"], summary=brief(words), place=place))
                if card and (card["group"] == "paused" or card["label"] == READY):
                    paused.append({"id": card["id"], "inApp": card["inApp"], "name": card["name"], "title": card["title"],
                                   "project": card["project"], "reason": card["reason"], "resets": card["resets"],
                                   "asked": tidy(activity.asked, 200)})
    done.sort(key=lambda d: (-d["tokens"], -d["replies"]))
    tell_apart(done)
    tell_apart(paused)
    totals = {key: sum(d[key] for d in done) for key in ("typed", "replies", "tokens", "commits", "prs")}
    totals.update(sessions=len(done), files=len(files))
    paused.sort(key=lambda p: p["resets"] or 0)
    return done, paused, totals


# ---------- how the Mac is doing ----------

mac = {"tiles": [], "top": [], "warnings": []}   # what the page shows
mac_numbers = {}                      # the same reading as plain numbers, for the history
mac_read_at = 0
mac_lock = threading.Lock()
warned = {}                           # kind of problem -> {"text", "first", "last"}
cpu_before = None                     # (busy, total) from the last reading


def ask_mac(*command):
    """What one of the Mac's own tools says, or "" if it can't be run."""
    try:
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=3,
                              env={"LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def cpu_percent():
    """How busy the processor was since the last reading, or None the first time."""
    global cpu_before
    system, ticks, size = ctypes.CDLL(None), (ctypes.c_uint32 * 4)(), ctypes.c_uint32(4)
    if system.host_statistics(system.mach_host_self(), 3, ticks, ctypes.byref(size)):
        return None
    user, kernel, idle, nice = ticks
    before, cpu_before = cpu_before, (user + kernel + nice, user + kernel + idle + nice)
    if not before or cpu_before[1] <= before[1] or cpu_before[0] < before[0]:
        return None
    return round(100 * (cpu_before[0] - before[0]) / (cpu_before[1] - before[1]))


class ChipSensors:
    """Reads the temperature sensors in the Mac's chip. It needs no password.

    Apple has no official way to do this, so these are the same unofficial calls that other
    temperature apps use. If they ever stop working, the page falls back to Normal, Warm and Hot.
    """
    TEMPERATURE = 15                  # the kind of reading to ask each sensor for

    def __init__(self):
        frameworks = "/System/Library/Frameworks/"
        kit = ctypes.CDLL(frameworks + "IOKit.framework/IOKit")
        core = ctypes.CDLL(frameworks + "CoreFoundation.framework/CoreFoundation")
        thing, whole, big = ctypes.c_void_p, ctypes.c_int32, ctypes.c_int64

        def call(library, name, answer, *asks):
            function = getattr(library, name)
            function.restype, function.argtypes = answer, asks
            return function

        self.services = call(kit, "IOHIDEventSystemClientCopyServices", thing, thing)
        self.product = call(kit, "IOHIDServiceClientCopyProperty", thing, thing, thing)
        self.event = call(kit, "IOHIDServiceClientCopyEvent", thing, thing, big, whole, big)
        self.value = call(kit, "IOHIDEventGetFloatValue", ctypes.c_double, thing, whole)
        self.count = call(core, "CFArrayGetCount", ctypes.c_long, thing)
        self.item = call(core, "CFArrayGetValueAtIndex", thing, thing, ctypes.c_long)
        self.letters = call(core, "CFStringGetCString", ctypes.c_bool, thing, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32)
        self.release = call(core, "CFRelease", None, thing)
        text = call(core, "CFStringCreateWithCString", thing, thing, ctypes.c_char_p, ctypes.c_uint32)
        number = call(core, "CFNumberCreate", thing, thing, ctypes.c_long, thing)
        table = call(core, "CFDictionaryCreate", thing, thing, thing, thing, ctypes.c_long, thing, thing)
        self.utf8 = 0x08000100
        self.name_key = text(None, b"Product", self.utf8)
        # Only the temperature sensors: page 0xff00, usage 5.
        keys = (thing * 2)(text(None, b"PrimaryUsagePage", self.utf8), text(None, b"PrimaryUsage", self.utf8))
        values = (thing * 2)(*(number(None, 3, ctypes.byref(whole(n))) for n in (0xff00, 5)))
        kinds = [ctypes.addressof(ctypes.c_char.in_dll(core, f"kCFTypeDictionary{k}CallBacks")) for k in ("Key", "Value")]
        self.client = call(kit, "IOHIDEventSystemClientCreate", thing, thing)(None)
        if not self.client:
            raise OSError("no sensors")
        call(kit, "IOHIDEventSystemClientSetMatching", None, thing, thing)(self.client, table(None, keys, values, 2, *kinds))

    def hottest(self):
        """The hottest spot in the chip in °C, or None. Everything named Copy has to be released again."""
        found, services = [], self.services(self.client)
        if not services:
            return None
        for i in range(self.count(services)):
            sensor, letters = self.item(services, i), ctypes.create_string_buffer(100)
            name = self.product(sensor, self.name_key)
            if name:
                self.letters(name, letters, len(letters), self.utf8)
                self.release(name)
            if b"tdie" not in letters.value:      # the chip itself, not the battery or storage
                continue
            event = self.event(sensor, self.TEMPERATURE, 0, 0)
            if event:
                found.append(self.value(event, self.TEMPERATURE << 16))
                self.release(event)
        self.release(services)
        return max((t for t in found if 0 < t < 130), default=None)


chip_sensors = None                   # made at the first reading; False if this Mac's can't be read
chip_recent = []                      # the last few (time, °C)
uses_fahrenheit = None


def chip_temperature():
    """The chip's temperature in °C, evened out over about 10 seconds because it jumps around, or None."""
    global chip_sensors
    try:
        if chip_sensors is None:
            chip_sensors = ChipSensors()
        now, reading = time.time(), chip_sensors.hottest() if chip_sensors else None
    except (OSError, AttributeError, ValueError):
        chip_sensors = False
        return None
    if reading is None:
        return None
    chip_recent[:] = [(when, t) for when, t in chip_recent if now - 12 < when <= now] + [(now, reading)]
    return sum(t for _, t in chip_recent) / len(chip_recent)


def in_your_unit(celsius):
    """The number in °F or °C: the unit chosen in System Settings, or the one your region uses."""
    global uses_fahrenheit
    if uses_fahrenheit is None:
        chosen = ask_mac("/usr/bin/defaults", "read", "-g", "AppleTemperatureUnit").strip()
        region = ask_mac("/usr/bin/defaults", "read", "-g", "AppleLocale").strip()
        uses_fahrenheit = chosen == "Fahrenheit" if chosen else bool(re.search(r"_US\b", region))
    return round(celsius * 9 / 5 + 32 if uses_fahrenheit else celsius)


def degrees(celsius):
    number = in_your_unit(celsius)
    return f"{number}°F" if uses_fahrenheit else f"{number}°C"


def app_use():
    """Memory (bytes), processor use and number of open copies for each app, helpers included."""
    apps = {}
    for line in ask_mac("/bin/ps", "-axo", "rss=,%cpu=,comm=").splitlines():
        rss, cpu, path = (line.split(None, 2) + ["", "", ""])[:3]
        found = re.search(r"/([^/]+)\.app/(.*)", path)
        if path.startswith("/System/Library/") or not (found or path.endswith("/claude")):
            continue
        name = found[1] if found else "claude"
        name = "Claude" if name == "claude" else re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
        app = apps.setdefault(name, {"name": name, "memory": 0, "cpu": 0, "copies": 0})
        app["memory"] += int(rss) * 1024
        app["cpu"] += float(cpu)
        app["copies"] += bool(found and found[2] == "Contents/MacOS/" + found[1])   # not its helpers
    return apps


def gigabytes(size, unit=1024 ** 3):
    size /= unit
    return f"{size:.0f} GB" if size >= 100 else f"{size:.1f} GB"


LEVELS = ("good", "watch", "warning", "critical")     # green, yellow, orange, red


def rate(value, *points):
    """The color for a number that's worse the higher it is: yellow, orange and red start at the three points."""
    return LEVELS[sum(value >= point for point in points)]


def open_warnings(shown):
    """What the page shows about your Mac, without a warning you closed since it was measured."""
    return {**shown, "warnings": [w for w in shown.get("warnings", []) if w["kind"] not in dismissed]}


def steady_warnings(found, now):
    """At most one warning for each kind of problem, without the ones that come and go."""
    shown = lambda w: w["last"] - w["first"] >= WARN_AFTER
    for kind, w in list(warned.items()):
        # One good reading resets the count, unless the warning is already showing.
        if now - w["last"] > WARN_KEEP or (kind not in found and not shown(w)):
            del warned[kind]
    for kind, text in found.items():
        first = warned[kind]["first"] if kind in warned else now
        warned[kind] = {"text": text, "first": first, "last": now}
    closed = still_dismissed(found, now)
    return [{"kind": k, "text": w["text"]} for k, w in warned.items() if shown(w) and k not in closed]


def read_mac(open_sessions):
    tiles, warnings, apps = [], {}, app_use()
    numbers = {"Open sessions": open_sessions}
    in_gb = lambda size, unit=1024 ** 3: round(size / unit, 1)

    def tile(name, value, detail="", level="good", more="", fill=0):
        # "fill" is how full the small bar is, in percent.
        tiles.append({"name": name, "value": value, "detail": detail, "level": level, "more": more,
                      "fill": min(100, max(4, round(fill)))})

    top = sorted(apps.values(), key=lambda a: -a["memory"])[:3]
    if top:
        numbers.update({"Most memory: app": top[0]["name"], "Most memory (GB)": in_gb(top[0]["memory"])})
    facts = dict(re.findall(r"^([\w.]+): (.+)$", ask_mac(
        "/usr/sbin/sysctl", "kern.memorystatus_vm_pressure_level", "hw.memsize", "hw.pagesize", "vm.swapusage"), re.M))
    pages = {k: int(v) for k, v in re.findall(r"^\"?([^:\"]+)\"?:\s+(\d+)\.$", ask_mac("/usr/bin/vm_stat"), re.M)}
    try:
        # The same sum as "Memory Used" in Activity Monitor.
        used = int(facts["hw.pagesize"]) * (pages["Anonymous pages"] - pages["Pages purgeable"]
                                            + pages["Pages wired down"] + pages["Pages occupied by compressor"])
        word, level = {"1": ("Normal", "good"), "2": ("High", "warning"), "4": ("Critical", "critical")}[
            facts["kern.memorystatus_vm_pressure_level"]]
        if level == "good" and used >= .9 * int(facts["hw.memsize"]):
            level = "watch"           # no pressure yet, but nearly full
        swap = re.search(r"used = ([\d.]+)M", facts.get("vm.swapusage", ""))
        numbers.update({"Memory pressure": word, "Memory used (GB)": in_gb(used),
                        "Memory total (GB)": in_gb(int(facts["hw.memsize"]))})
        if swap:
            numbers["Swap (GB)"] = in_gb(float(swap[1]) * 1024 ** 2)
        tile("Memory", word, f"{gigabytes(used)[:-3]} / {int(facts['hw.memsize']) / 1024 ** 3:.0f} GB", level,
             f"Memory pressure is {word.lower()}" + (
                 f"\n{gigabytes(float(swap[1]) * 1024 ** 2)} moved to disk to make room (swap)" if swap else ""),
             100 * used / int(facts["hw.memsize"]))
        if level in ("warning", "critical"):
            biggest = next((a for a in top if a["name"] != "Claude"), None)
            warnings["memory"] = "Your Mac is short on memory, so everything may slow down." + (
                f" {biggest['name']} is using about {biggest['memory'] / 1024 ** 3:.0f} GB. "
                "If you don’t need it, save your work and quit it." if biggest else "")
    except (KeyError, ValueError):
        pass

    cpu = cpu_percent()
    if cpu is not None:
        busiest = max(apps.values(), key=lambda a: a["cpu"], default=None)
        numbers.update({"Processor (%)": cpu, "Busiest app": busiest["name"] if busiest else ""})
        tile("Processor", f"{cpu}%", busiest["name"] if busiest and busiest["cpu"] >= 20 else "",
             rate(cpu, 50, 70, 90), f"{busiest['name']} is using the most" if busiest else "", cpu)

    if "Claude" in apps:
        share = apps["Claude"]["memory"] / int(facts.get("hw.memsize", 0) or 1e12)
        numbers["Claude memory (GB)"] = in_gb(apps["Claude"]["memory"])
        tile("Claude", gigabytes(apps["Claude"]["memory"]),
             f"{open_sessions} open",
             rate(share, .3, .4, .6),
             f"Memory used by the Claude app and {open_sessions} open session{'' if open_sessions == 1 else 's'}",
             100 * share)

    heat = re.search(r" (\d+)\s*$", ask_mac("/usr/bin/notifyutil", "-g", "com.apple.system.thermalpressurelevel"))
    if heat:
        hot = int(heat[1])
        numbers["Heat"] = "Normal" if hot == 0 else "Warm" if hot == 1 else "Hot"
    temperature = chip_temperature()
    if temperature is not None:
        numbers["Chip temperature (°C)"] = round(temperature, 1)
        coolest, hottest = TEMP_BAR
        # If macOS itself says it's slowing down to cool off, that counts as red whatever the number.
        tile("Temp", degrees(temperature), "slowed down" if heat and hot > 1 else "chip",
             "critical" if heat and hot > 1 else rate(temperature, *TEMP_POINTS),
             "The hottest spot in your Mac’s chip. Yellow from {}, orange from {}, red from {}".format(*map(degrees, TEMP_POINTS)),
             100 * (temperature - coolest) / (hottest - coolest))
    elif heat:
        tile("Temp", numbers["Heat"], "", rate(hot, 1, 1, 2), "", (15, 60, 100)[min(hot, 2)])
    if heat:
        if hot > 1:
            warnings["heat"] = "Your Mac is hot and is slowing itself down to cool off."

    battery = re.search(r"(\d+)%; ([^;]+);(?: (\d+):(\d+) remaining)?", ask_mac("/usr/bin/pmset", "-g", "batt"))
    if battery:
        percent, using = int(battery[1]), battery[2] == "discharging"
        left = f"{int(battery[3])}h {int(battery[4])}m left" if battery[3] and (battery[3], battery[4]) != ("0", "00") else ""
        low = using and percent <= LOW_BATTERY
        numbers.update({"Battery (%)": percent, "Plugged in": "No" if using else "Yes"})
        tile("Battery", f"{percent}%", (left or "On battery") if using else "Plugged in",
             rate(-percent, -50, -30, -LOW_BATTERY) if using else "good", "", percent)
        if low:
            warnings["battery"] = f"Battery is at {percent}%. Plug in so your sessions aren’t cut off."

    try:
        disk = shutil.disk_usage(Path.home())
        low = disk.free < LOW_DISK * 1000 ** 3
        numbers["Disk free (GB)"] = in_gb(disk.free, 1000 ** 3)
        tile("Disk space", gigabytes(disk.free, 1000 ** 3), "free",
             rate(-disk.free, -100 * 1000 ** 3, -50 * 1000 ** 3, 1 - LOW_DISK * 1000 ** 3), "", 100 * (1 - disk.free / disk.total))
        if low:
            warnings["disk"] = f"Only {gigabytes(disk.free, 1000 ** 3)} of disk space is left."
    except OSError:
        pass
    return {"numbers": numbers, "tiles": tiles, "warnings": steady_warnings(warnings, time.time()),
            "top": [{"name": a["name"], "memory": gigabytes(a["memory"]), "copies": a["copies"]} for a in top]}


def current_mac(open_sessions):
    """The latest reading. It takes a fraction of a second, and happens every few seconds
    while the page is open, or once a minute for the history."""
    global mac, mac_numbers, mac_read_at
    with mac_lock:
        if time.time() - mac_read_at >= MAC_EVERY - 1:
            mac_read_at = time.time()
            try:
                reading = read_mac(open_sessions)
                mac_numbers = reading.pop("numbers")
                mac = reading
            except (OSError, ValueError, TypeError, AttributeError) as problem:
                print("Could not read the Mac's stats:", type(problem).__name__, file=sys.stderr, flush=True)
                mac, mac_numbers = {"tiles": [], "top": [], "warnings": []}, {}
        return mac


class Refused(Exception):
    """Something that can't be done, with a reason to show on the page."""


def open_in_app(request):
    """Shows a session in the Claude app, using the app's own link for it."""
    with scan_lock:
        update_app_ids()
        app_id = app_ids.get(as_text(request.get("id")))
    if not app_id:
        raise Refused("This session isn’t in the Claude app.")
    try:
        subprocess.run(["/usr/bin/open", "claude://claude.ai/epitaxy/" + app_id],
                       check=True, timeout=10, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise Refused("The Claude app couldn’t be opened.")
    return {}


# ---------- the web page ----------

FILES = {"/": ("index.html", "text/html"),
         "/app.js": ("app.js", "text/javascript"),
         "/style.css": ("style.css", "text/css")}


def same_account(port):
    """Is the program at the other end of this connection run by your own Mac account?"""
    try:
        output = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-a", "-u", str(os.getuid()), f"-iTCP@127.0.0.1:{port}", "-Fn"],
            capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return f"n127.0.0.1:{port}->127.0.0.1:{PORT}" in output.splitlines()


class Handler(BaseHTTPRequestHandler):
    def is_allowed(self):
        # Refusing other Host names stops a website from reaching this page
        # by pointing its own address at your Mac. The account check stops
        # other people who use this Mac.
        return (self.headers.get_all("Host") in ([f"127.0.0.1:{PORT}"], [f"localhost:{PORT}"])
                and same_account(self.client_address[1]))

    def reply_json(self, code, data):
        self.reply(code, "application/json", json.dumps(data).encode())

    def do_POST(self):
        # These change your lists or open things on this Mac, so accept them only from our own page.
        # Browsers always say which site a POST came from, and sites can't fake it.
        self.close_connection = True
        if (not self.is_allowed()
                or self.headers.get_all("Origin") != ["http://" + self.headers["Host"]]
                or self.headers.get("Content-Type") != "application/json"):
            return self.reply(403, "text/plain", b"Forbidden")
        action = {"/api/open": open_in_app,
                  "/api/active": move_active, "/api/archive": archive, "/api/dismiss": dismiss_warning, "/api/refresh": check_now, "/api/notifications": switch_notifications, "/api/known": dismiss_new, "/api/note": save_note, "/api/project": choose_project, "/api/status": choose_status, "/api/push": push_project, "/api/history": open_history}.get(self.path)
        if not action:
            return self.reply(404, "text/plain", b"Not found")
        try:
            size = int(self.headers.get("Content-Length", ""))
            if not 0 < size <= MAX_REQUEST:
                raise Refused("That request is too long.")
            request = json.loads(self.rfile.read(size))
            return self.reply_json(200, action(as_dict(request)))
        except Refused as reason:
            return self.reply_json(400, {"error": str(reason)})
        except (BrokenPipeError, ConnectionResetError):
            return None
        except (ValueError, OSError):
            return self.reply_json(400, {"error": "That request couldn’t be read."})

    def do_GET(self):
        if not self.is_allowed():
            return self.reply(403, "text/plain", b"Forbidden")
        path, _, query = self.path.partition("?")
        try:
            if path == "/api/sessions":
                return self.reply_json(200, scan())
            if path == "/api/history-data":
                return self.reply_json(200, history_page(parse_qs(query).get("range", [""])[0]))
            if path == "/api/unpushed":
                try:
                    return self.reply_json(200, unpushed_details(parse_qs(query).get("id", [""])[0]))
                except Refused as reason:
                    return self.reply_json(400, {"error": str(reason)})
            if path == "/api/usage-details":
                return self.reply_json(200, usage_details())
            if path == "/api/recap":
                return self.reply_json(200, daily_recap(parse_qs(query).get("ago", [""])[0]))
            if path == "/api/window":
                try:
                    return self.reply_json(200, usage_window({"name": parse_qs(query).get("name", [""])[0]}))
                except Refused as reason:
                    return self.reply_json(400, {"error": str(reason)})
            if path == "/api/search":
                return self.reply_json(200, search(parse_qs(query).get("q", [""])[0]))
            if path == "/api/session":
                wanted = parse_qs(query)
                found = conversation(wanted.get("id", [""])[0], wanted.get("size", [""])[0])
                return self.reply_json(200, found) if found else self.reply_json(404, {})
            if path in FILES:
                name, kind = FILES[path]
                body = (PAGE / name).read_bytes()
                if path == "/":       # so the page never flashes the wrong colours
                    body = body.replace(b"<html ", b'<html data-theme="%s" ' % app_theme().encode(), 1)
                return self.reply(200, kind, body)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as problem:  # name the kind of error only, never file contents
            print("Could not answer a request:", type(problem).__name__, file=sys.stderr)
            return self.reply(500, "text/plain", b"Something went wrong")
        return self.reply(404, "text/plain", b"Not found")

    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass                          # keep no request log


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        pass                          # a browser tab closing mid-request is not a problem


def stop_checks():
    """Don't leave a usage check running."""
    for process in list(usage_checks):
        process.terminate()


def interrupt(*_):
    # Ignore repeats, so a second signal can't cut the clean-up short.
    for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, signal.SIG_IGN)
    raise KeyboardInterrupt


def main():
    try:
        server = Server(("127.0.0.1", PORT), Handler)
    except OSError:
        sys.exit(f"Port {PORT} is already in use. The dashboard may already be running: "
                 f"try http://127.0.0.1:{PORT}")
    # Ctrl+C, being told to quit, and the Terminal window closing all end the same way.
    for name in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(name, interrupt)
    try:
        print(f"Dashboard is running. Open http://127.0.0.1:{PORT}\nPress Ctrl+C to stop it.", flush=True)
        threading.Thread(target=watch, daemon=True).start()
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        stop_checks()
    try:
        print("\nStopped.", flush=True)
    except OSError:
        pass                          # the Terminal window has already gone


if __name__ == "__main__":
    main()

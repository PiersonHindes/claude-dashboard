# Claude dashboard

A page on your Mac that shows your recent Claude Code sessions. You can see what each one is doing,
and click it to open the chat in Claude.

## Start it

Press **Cmd+Space**, type **Claude Dashboard** and press Return. The dashboard opens in its own narrow window.
The first time it's a strip down the left side of the screen. After that it opens wherever you left it, at the size you left it.

The window stays on top of others, so opening a chat can't cover it. Turn that off with **Window > Keep on Top** (Cmd+T).
Closing the window keeps the dashboard running, so notifications still come. Open the app again to bring it back.
It doesn't start by itself when you log in.

If you move this folder, build the app again: `sh app/build.sh` (this needs Apple's free command line tools)

Or start it from Terminal:

```bash
python3 ~/code/claude-dashboard/dashboard.py
```

Then open <http://127.0.0.1:4777>. The page updates itself every few seconds.

## Stop it

Quit **Claude Dashboard** (Cmd+Q, or right-click it in the Dock).
If you started it in Terminal, press **Ctrl+C** in that window. Closing the window also stops it.

## Plan usage

The bars at the top show how much of your 5-hour and weekly limits you've used and when they reset,
with the same numbers as the Claude app. They're checked about once a minute while the page is open, and every 10 minutes otherwise.
Checking doesn't use any of your limit.

Click the bars for more: when you'll run out at this rate (or how full you'll be at the reset), your speed, tokens used and left, and when it resets.
Click anywhere in the details to shrink them again. Claude only shares a percent, so **tokens left** is an estimate from how many tokens
each percent has taken so far. Tokens are counted from the sessions on this Mac, so use on other devices isn't in them.

The prediction goes by the last hour for the 5-hour limit and the last day for the weekly one. It moves as you speed up or slow down.

## Refreshing

The page updates itself every few seconds. To refresh it right away, scroll up again when you're already at the top.
A green check mark next to the title says it's done.
That also checks your usage and the GitHub marks early, which can take a few seconds more to show.

## Countdown to the reset

When a limit is nearly used up, a clock under the usage bars counts down to its reset. The 5-hour one shows when less than 10% is left,
and the weekly one when less than 5% is left. To change that, edit `CLOCKS` in `page/app.js`. The ring fills as the window goes by,
and the color follows how much you've used: blue is fine, orange is getting close, red is nearly out, and dark blue means you're out until the reset.

## Period history

Press **Period history** under your sessions to see, for the current 5 hours or the current week:

- each session you worked in, with how many messages you sent, Claude's replies, tokens, files Claude edited and commits it made
- Claude's last words in each one, or its recap if it wrote one
- **When it resets**: the sessions paused by the limit, and what you last asked each of them. Claude may carry some on by itself.
  For the rest, open one and send a message after the reset.

All of this comes from what the session files already say. Nothing is sent to Claude, so it uses none of your limit.

## Your Mac

The small colored bars under your usage show how your Mac is coping. Fuller means more in use, except Battery, which shows the charge left.
Rest your mouse on one for its numbers, or click the bars to see everything. Click anywhere in the boxes to shrink them again, and the page remembers your choice.

- **Memory**: memory pressure, the one to watch. High or Critical means the Mac is running out of memory and will slow down.
- **Processor**: how busy it is, and which app is using it most.
- **Claude**: roughly how much memory the Claude app and all your open sessions use together.
- **Temp**: the hottest spot in your Mac's chip, evened out over about 10 seconds. The knob slides along as it warms up,
  from 86°F (30°C) at the left to 230°F (110°C) at the right. It's in °F or °C, whichever your Mac uses.
- **Battery** and **Disk space**.

Green is fine, yellow is getting up there, orange is worth watching, red is bad:

| | Yellow | Orange | Red |
|---|---|---|---|
| Memory | 90% full | High pressure | Critical pressure |
| Processor | 50% | 70% | 90% |
| Claude's share of memory | 30% | 40% | 60% |
| Temp | 176°F (80°C) | 194°F (90°C) | 212°F (100°C), or the Mac is slowing itself down |
| Battery, unplugged | 50% | 30% | 20% |
| Disk space left | under 100 GB | under 50 GB | under 25 GB |

To change the temperature points, edit `TEMP_POINTS` near the top of `dashboard.py`.

One message for each problem appears if memory runs short, the Mac gets hot, the battery drops to 20% or less than 25 GB of disk is left.
It has to last 10 seconds first, so quick spikes don't set it off.
Press **×** on one to dismiss it. It stays away until the problem has been gone for 10 minutes and then comes back.
It's read every few seconds while the page is open, once a minute otherwise, and stays on your Mac.

## Saved history

While the dashboard runs, it saves what it measures, even with the page closed.
Press **History** under your sessions to see it as graphs (more below). The files themselves are in the `history` folder here,
and a double-click opens them in Numbers. There's one of each per month:

- **mac**: memory, processor, Claude's memory, chip temperature, battery and disk space, once a minute
- **usage**: your 5-hour and weekly limits, each time they change
- **sessions**: each session's name, status and tokens, when the status changes and every 10 minutes while tokens go up
- **stress**: only while your Mac is stressed, a sentence or two of what Claude said it was doing in each working session

Apart from those, your messages and Claude's replies are never copied there. Claude Code already keeps those itself, and Search finds them.
Nothing is deleted automatically. A month takes around 5 MB, and you can delete old files whenever you like.

## The history page

**History** starts with **Where your usage went**: each project's share of this week's tokens, with its biggest sessions.
Tokens are a good guide to what uses up your limit, but not an exact match. Sessions are counted under the folder they started in.

Below that are graphs. Pick how far back they go from the drop-down at the top: 10 or 30 minutes, 1, 3, 6 or 24 hours, 7 days or 30 days.


- **Stress**: one strip that's green when your Mac was fine, orange when it was stressed and red when it was very stressed.
  Stressed means memory pressure was High, the processor was over 70%, the Mac was warm, or Claude was using 40% of the memory.
- **Memory used**, shaded where memory pressure was High or Critical, **Processor**, **Claude's memory**,
  **Temp**, with dashed lines where it turns yellow, orange and red,
  **Sessions working** and **Plan usage**.

Rest the mouse on the stress strip to see the time and how your Mac was doing, right under it.
A line marks the same moment on every graph. The text below the graphs has the rest: memory, temperature, processor and the app using it most, the app using the most memory,
and which sessions were working. On the longer ranges, each point is the busiest moment of a few minutes.

Below the graphs, **When your Mac was stressed** lists each stretch that lasted more than a minute, newest first,
with what likely caused it, which sessions were working and what Claude said it was doing in each.
If there was a lot going on, you see the things that took longest. Click a time to see that stretch on the graphs.
Gaps in the graphs are times the dashboard wasn't running. **Show the saved files in Finder** opens the folder.

## Getting back to the list

Every page has a **Back to sessions** button that stays at the top while you scroll. **Esc** does the same.

## Daily recap

**Daily recap**, a button under your sessions, lists what each session got done on a day, for today and the six days before.
It uses what Claude already wrote, so it uses none of your limit. A day runs from 5 AM to 5 AM, so a late night stays together.

## Notes

Press **⋯** on a card, then **Note**, to leave yourself a reminder, like "test the jump next". Click the note to change or delete it.
Notes stay on this Mac in `notes.json`, which git leaves out.

## Pushing to GitHub

When a project has a GitHub repo and has work that's only on this Mac, its latest session gets a yellow mark once it stops working.

- **Push to GitHub**: there are commits to push. Click it to see where they'd go and what they are. Nothing is sent until you press **Push**.
  It pushes to the same branch, never forces, and doesn't merge.
- **Not on GitHub yet**: files changed but aren't committed, so there's nothing to push yet. Ask Claude to commit them.

Projects without a GitHub repo never get a mark. The check runs about every 30 seconds and doesn't go online.

## Search

Press the magnifying glass at the top. It looks through every session, whatever its age: titles, folders, summaries and all messages.
A session has to contain every word you type. Title matches come first, then the exact phrase, then the newest.
Click a result to open it, just like a card. Press Esc or the magnifying glass again to get the list back.

## Opening a session in the Claude app

Click a card. If you use split view, the session opens in the main (left) pane
and your other panes stay as they are. If it's already showing, the app just moves to it.
Sessions you started in Terminal aren't in the app, so clicking one shows its messages in the dashboard instead.

The session you have open in the Claude app is highlighted. In split view, it's the one you last clicked in.

### Keep it next to your chats

Put the Claude window beside the dashboard's window. A click then opens the chat in Claude, and the dashboard stays where it is.

## New sessions

When you start a session, it appears at the very top with a **New** label and asks if you want it in Active.
Choose **Add to Active** or **Not now**, or drag it into Active. It stays at the top until you answer, or for a day.

## Notifications

Your Mac shows a notification when a session needs you: a question, a request for your OK, or an error.
Click it to open that session. You get one per request, and the page can be closed, as long as the dashboard is running.
Best guesses have to last about 10 seconds first.
The first time, macOS asks whether to allow them. To change that later: System Settings > Notifications > Claude Dashboard.
To turn them off, use the **Mac notifications** switch under your sessions. The page still shows what needs you.
The Claude app has its own notifications too, which the switch doesn't change, so you may see two for one request while Claude is in the background.

## The Active section

Keep the sessions you're working on at the top. Drag a card into **Active** to add it, drag it out to take it out,
or drag it within Active to change its place.
When you write a prompt in a session, it moves to Active by itself.
A brand new session asks you first. If you take one out, it stays out until you write in it again.
Active sorts itself: sessions that need you come first, then finished ones, then usage pauses, then ones still working.
Dragging changes the order among sessions with the same status.

The dots: orange needs you, blue is working, a dark blue pause sign is a usage pause, green is finished (in Active only),
gray is finished, stopped or idle.

## Project mode

Press the folder button at the top to put sessions that work in the same project folder together in one box. Press it again to go back.

- The box says how many of its sessions need you, are working and so on. It turns orange when one needs you, and that session moves to the top of it.
- A project with one session looks the same as always, and a brand new session stays on its own until you answer it.
- The box is in Active if any of its sessions is. Use **⋯** to move a session that's in a box; the others can still be dragged.

To put a session with another project yourself, press **⋯**, then **Move to project** (in project mode only). Pick a project, or type a name for a new one.
**Take out** in the same box puts it back with its own folder. This only changes the dashboard: no files move.
A project shows as a box once it has two sessions. Your choices are saved in `projects.json`, which git leaves out.

## The Inactive section

**Inactive** sits at the very bottom, under the buttons for the other pages. It holds sessions that aren't doing anything, so the list stays short. It shows only:

- ones you opened or used in the last hour
- ones you put there yourself, which stay until you move them. If one needs you for something new, it moves to **Needs you** by itself

Everything else is a search away.

## The three dots

Press **⋯** on any card, search results too:

- **Activate** or **Deactivate** moves it to Active or Inactive
- **Archive** hides it from the list. It comes back when you write in it, or when Claude is waiting for your answer or OK there.
  Until then it sends no notifications, and search still finds it.
  This is only in the dashboard: the chat stays where it is in the Claude app
- **Note** adds a reminder to the card
- **Change status** lets you set it to Needs you, Working, Finished or Paused yourself. The card then says "set by you".
  It goes back by itself as soon as the session's real status changes, or anything new happens in one that wasn't working.
  To undo it sooner, pick **Back to real**. Your own status sends no notifications, and the history keeps the real one

Your choices are saved in `places.json` (ids only) and `statuses.json`, which git leaves out.

## What the statuses mean

- **Needs you**: Claude asked something, stopped with an error, or is waiting for your OK.
  These sit above Active, unless the session is already in Active. Then it goes to the top there.
  For sessions in the Claude app, permission requests show within a few seconds, because the app notes them in its log.
  For sessions in Terminal, it's a guess: Claude asked to use a tool and nothing has happened for 30 seconds.
- **Working**: Claude is busy.
- **Usage pause**: your plan's limit ran out partway through, so Claude stopped. The card says when the limit resets.
  These show in dark blue, with a pause sign, and don't send notifications.
- **Ready to continue**: that limit has reset, but the session hasn't carried on by itself. Send it a message to pick it back up.
- **Finished, Stopped or Idle**: nothing is happening. Idle means no activity for over a day.

**Best guess** means the status was worked out from recent activity, so it can be wrong.
Permission requests in Terminal sessions are the hardest to spot, and some may be missed.

## Good to know

- Session titles are shortened to what they're about. Rest your mouse on one to see the full title.
  Titles in the Claude app don't change, and ones you typed yourself are left alone.
- A session that needs you shows what it's asking instead of its summary.
- The summary is the start of the last recap Claude wrote in that session, so it can be a little behind.
  Rest your mouse on the card to read all of it.
  Sessions without one show their latest message instead.
- Active shows sessions used in the last 48 hours, plus any you put there yourself. An older one comes back once it's used again.
  One paused by a usage limit stays on the list until a day after the reset.
  One that's still open and waiting for your answer stays, however old it is.
- Conversations show all your messages and Claude's replies. Tool use is shortened to notes like "Used Bash ×3".
- "Tokens" includes Claude re-reading the conversation at every step, so the total gets big fast.
  Hover over it for the breakdown. Work done by helper agents isn't counted.
- Only your account on this Mac can open the page. Claude Code asks Anthropic for your usage, and commits go to GitHub when you confirm a push.
  Nothing else is sent anywhere.
- It uses the same colors as the Claude app, and follows the light or dark setting you use there.
- The page shows your conversations, so take care when sharing your screen.
- Claude Code's file format can change in an update. If the page looks wrong afterwards, that's the likely cause.

## Files

- `dashboard.py`: reads the session files, and serves the page
- `active.json`: remembers which sessions are in Active (ids only)
- `history/`: the saved measurements
- `notes.json`: your notes on sessions
- `settings.json`: whether notifications are on, and which Mac warnings you dismissed
- `places.json`: which sessions you moved or archived (ids only)
- `projects.json`: which sessions you put in a project yourself
- `statuses.json`: statuses you set yourself, until they change back
- `known.json`: remembers which sessions you've already been asked about (ids only)
- `app/`: builds the Claude Dashboard app (its window is `window.swift`) and its notification helper, which live in the Applications folder inside your home folder
- `page/`: what you see in the window
- `.claude/launch.json`: lets the Claude app start the dashboard in its preview pane

# Claude dashboard

A page on your Mac that shows your recent Claude Code sessions. You can see a summary of each one,
open it to read every message, and send it a prompt.

## Start it

Press **Cmd+Space**, type **Claude Dashboard** and press Return. The dashboard starts and opens in your browser.
Opening it again just shows the page. It doesn't start by itself when you log in.

If you move this folder, build the app again: `sh app/build.sh`

Or start it from Terminal:

```bash
python3 ~/code/claude-dashboard/dashboard.py
```

Then open <http://127.0.0.1:4777>. The page updates itself every few seconds.

## Stop it

Quit **Claude Dashboard** from the Dock (right-click, then Quit).
If you started it in Terminal, press **Ctrl+C** in that window. Closing the window also stops it.
Any prompt still being answered is stopped too.

## Plan usage

The bars at the top show how much of your 5-hour and weekly limits you've used and when they reset,
with the same numbers as the Claude app. They're checked about once a minute while the page is open, and every 10 minutes otherwise.
Checking doesn't use any of your limit.

## Countdown to the reset

Under the usage bars, two clocks count down to your next 5-hour and weekly reset. The ring fills as the window goes by,
and the color follows how much you've used: blue is fine, orange is getting close, red is nearly out, and dark blue means you're out until the reset.

Press **What got done this window** to see, for the current 5 hours or the current week:

- each session you worked in, with how many messages you sent, Claude's replies, tokens, files Claude edited and commits it made
- Claude's last words in each one, or its recap if it wrote one
- **When it resets**: the sessions paused by the limit, and what you last asked each of them. They don't carry on by themselves,
  so open one and send a message after the reset.

All of this comes from what the session files already say. Nothing is sent to Claude, so it uses none of your limit.

## Your Mac

The small colored bars under your usage show how your Mac is coping. Fuller means more in use, except Battery, which shows the charge left.
Rest your mouse on one for its numbers, or click the bars to see everything. **Show less** shrinks them again, and the page remembers your choice.

- **Memory**: memory pressure, the one to watch. High or Critical means the Mac is running out of memory and will slow down.
- **Processor**: how busy it is, and which app is using it most.
- **Claude**: roughly how much memory the Claude app and all your open sessions use together.
- **Heat**, **Battery** and **Disk space**.

Green is fine, orange is worth watching, red is bad:

| | Orange | Red |
|---|---|---|
| Memory pressure | High | Critical |
| Processor | 70% | 90% |
| Claude's share of memory | 40% | 60% |
| Heat | Warm | Hot |
| Battery, unplugged | 40% | 20% |
| Disk space left | under 100 GB | under 25 GB |

One message for each problem appears if memory runs short, the Mac gets hot, the battery drops to 20% or less than 25 GB of disk is left.
It has to last 10 seconds first, so quick spikes don't set it off.
It's read every few seconds while the page is open, once a minute otherwise, and stays on your Mac.

## Saved history

While the dashboard runs, it saves what it measures, even with the page closed.
Press **Open history** at the bottom of the page to see it as graphs (more below). The files themselves are in the `history` folder here,
and a double-click opens them in Numbers. There's one of each per month:

- **mac**: memory, processor, Claude's memory, heat, battery and disk space, once a minute
- **usage**: your 5-hour and weekly limits, each time they change
- **sessions**: each session's name, status and tokens, when the status changes and every 10 minutes while tokens go up

Your messages and Claude's replies are never copied there. Claude Code already keeps those itself, and Search finds them.
Nothing is deleted automatically. A month takes around 5 MB, and you can delete old files whenever you like.

## The history page

**Open history** shows the last 6 hours, 24 hours, 7 days or 30 days as graphs:

- **Stress**: one strip that's green when your Mac was fine, orange when it was stressed and red when it was very stressed.
  Stressed means memory pressure was High, the processor was over 70%, the Mac was warm, or Claude was using 40% of the memory.
- **Memory used**, shaded where memory pressure was High or Critical, **Processor**, **Claude's memory**,
  **Sessions working** and **Plan usage**.

Rest the mouse on a graph to see that moment: memory, processor and the app using it most, the app using the most memory,
and which sessions were working. On the longer ranges, each point is the busiest moment of a few minutes.

Below the graphs, **When your Mac was stressed** lists each stretch that lasted more than a minute, newest first,
with what likely caused it and which sessions were working then. Click a time to see that stretch on the graphs.
Gaps in the graphs are times the dashboard wasn't running. **Show the saved files in Finder** opens the folder.

## Search

Press the magnifying glass at the top. It looks through every session, whatever its age: titles, folders, summaries and all messages.
A session has to contain every word you type. Title matches come first, then the exact phrase, then the newest.
Click a result to open it, just like a card. Press Esc or the magnifying glass again to get the list back.

## Opening a session in the Claude app

Click a card. If you use split view, the session opens in the main (left) pane
and your other panes stay as they are. If it's already showing, the app just moves to it.
Copies made by this dashboard aren't in the app, so clicking one opens it in the dashboard instead.

The session you have open in the Claude app is highlighted. In split view, it's the one you last clicked in.

## New sessions

When you start a session, it appears at the very top with a **New** label and asks if you want it in Active.
Choose **Add to Active** or **Not now**, or drag it into Active. It stays at the top until you answer, or for a day.
Copies made by sending a prompt from here count as new sessions too.

## Notifications

Your Mac shows a notification when a session needs you: a question, a request for your OK, or an error.
Click it to open that session. You get one per request, and the page can be closed, as long as the dashboard is running.
Best guesses have to last about 10 seconds first.
The first time, macOS asks whether to allow them. To change that later: System Settings > Notifications > Claude Dashboard.
The Claude app has its own notifications too, so you may see two for one request while Claude is in the background.

## The Active section

Keep the sessions you're working on at the top. Drag a card into **Active** to add it, drag it out to remove it,
or drag it within Active to change its place. The **Add to Active** and **Remove** buttons do the same.
When you write a prompt in a session, here or in the Claude app, it moves to Active by itself.
A brand new session asks you first. If you remove one, it stays out until you write in it again.
Active sorts itself: sessions that need you come first, then finished ones, then usage pauses, then ones still working.
Dragging changes the order among sessions with the same status.

The dots: orange needs you, blue is working, a dark blue pause sign is a usage pause, green is finished (in Active only),
gray is finished, stopped or idle.

## Sending a prompt

Press **Read or prompt here** on a card, type in the box at the bottom, and press Send (or Cmd+Enter).

- **If the session is open in the Claude app**, your prompt continues in a **copy**, named "… (copy)".
  Two programs writing to one conversation could tangle it. The original doesn't change, and it won't see the copy's messages.
  Both work in the same project folder, though, so file changes made by the copy are real.
- **If it isn't open**, your prompt goes into the session itself.
- **If it's busy**, wait until it finishes.
- **If Claude can't start**, your text goes back in the box so you can try again.

Claude starts in the folder where the session began, which is also the folder shown on its card.

Permissions go back to Careful each time you open a session:

- **Careful**: Claude can answer, but anything that needs your OK is refused. The page tells you what was refused.
- **Automatic**: Claude Code's auto mode. Claude can change files and run commands, with its own safety checks.

Prompts use your normal Claude plan. Tools that belong to the Claude app, such as its built-in browser, may not work from here.

## What the statuses mean

- **Needs you**: Claude asked something, stopped with an error, or is waiting for your OK.
  These sit above Active, unless the session is already in Active. Then it goes to the top there.
  For sessions in the Claude app, permission requests show within a few seconds, because the app notes them in its log.
  For sessions in Terminal, it's a guess: Claude asked to use a tool and nothing has happened for 30 seconds.
- **Working**: Claude is busy.
- **Usage pause**: your plan's limit ran out partway through, so Claude stopped. The card says when the limit resets.
  Once it has, send a message to carry on. These show in dark blue, with a pause sign, and don't send notifications.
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
- The list shows sessions active in the last 48 hours, including ones you have archived in the app. Use search for older ones.
  One that's still open and waiting for your answer stays, however old it is.
  This goes for Active too: an older session comes back to its place there once it's used again.
- Conversations show all your messages and Claude's replies. Tool use is shortened to notes like "Used Bash ×3".
- "Tokens" includes Claude re-reading the conversation at every step, so the total gets big fast.
  Hover over it for the breakdown. Work done by helper agents isn't counted.
- Only your account on this Mac can open the page. Your prompts go to Claude, as they do in the app,
  and Claude Code asks Anthropic for your usage. Nothing else is sent anywhere.
- It uses the same colors as the Claude app, and follows the light or dark setting you use there.
- The page shows your conversations, so take care when sharing your screen.
- Claude Code's file format can change in an update. If the page looks wrong afterwards, that's the likely cause.

## Files

- `dashboard.py`: reads the session files, serves the page and hands prompts to Claude Code
- `active.json`: remembers which sessions are in Active (ids only)
- `history/`: the saved measurements
- `known.json`: remembers which sessions you've already been asked about (ids only)
- `app/`: builds the Claude Dashboard app and its notification helper, which lives in the Applications folder inside your home folder
- `page/`: what you see in the browser
- `.claude/launch.json`: lets the Claude app start the dashboard in its preview pane

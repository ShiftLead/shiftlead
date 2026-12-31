"""The help text (design §4.5a *The help text*, §4.5 screen 10 *Help*; TD-157, built by TD-167).

What the *i* marks, the `title` tooltips and the Help page say: one paragraph per control — *what it
does · when you would press it · what it does not do*. **This table is the one source in the code**,
and `tests/test_help.py` holds it equal to the design's list word for word and key for key, so the
design is the one place the text is written. A control's `title` is its paragraph's first
sentence; a mark's panel and the Help page carry the whole. Fixed text in the source, never a
session's (TD-071 item 8).
"""

from __future__ import annotations

import functools
import json
from dataclasses import dataclass

# the fixed sentences beside a card page's buttons (design §4.5 screen 12 *The ticket card's page*, TD-3495), each
# under the button's own label; an answer whose writer gave a consequence says that instead. Written here once, and
# `tests/test_card_page_ticket.py` holds them to the design's passage
BUTTON_SENTENCES: dict[str, str] = {
    "Go": "Lifts the hold, so the work goes ahead.",
    "Not yet": "Keeps it waiting.",
    "Done": "Closes this item, once you have done it.",
    "Something else…": "Type what you want instead. A session takes your words back to the stage that asked.",
    "Start session": "Opens a session of your own on this, to talk it through or do it together.",
    "Open session": "Takes you to the session you already have on this.",
}


@dataclass(frozen=True)
class Help:
    key: str  # the control's id: the Help page's heading anchor, and what a template asks for
    name: str  # the control as the design names it
    where: str  # where it sits, in the design's words
    text: str  # the paragraph, verbatim


HELP: tuple[Help, ...] = (
    Help(
        "start",
        "Start",
        "team card",
        (
            "Runs the team again from its definition: every check first, then the concluded sessions closed under the "
            "wrap-up's own safety check, then the members, each started on its brief, and the manager written closed "
            "when it is on call or started when it stands. Press it to run the team again — after a wind-down, or when "
            "a run has concluded and you want the next. A seat still busy — answering, running a command, or holding "
            "work it has not pushed — is left running, and the start says so, as it says each entry no lane will take "
            "and why. It is not a message: a running session "
            "is mailed with Message…, and a session holding uncommitted or unpushed work refuses the start instead of "
            "being closed."
        ),
    ),
    Help(
        "wind-down",
        "Wind down",
        "team card",
        (
            "Sends the wrap-up to every member and then to the manager: each finishes what it holds and pushes, "
            "and the home closes each member once it settles; one on a dialog stays open, in the Inbox. "
            "Press it when the team should stop after the work in hand, not in the middle of it. "
            "It kills nothing — Stop now does — but for a member whose brief is not in yet, which it stops, "
            "and forgets nothing."
        ),
    ),
    Help(
        "stop-now",
        "Stop now",
        "team card",
        (
            "Kills every session carrying this team's badge, at once, whatever it holds. Press it when "
            "waiting for a wind-down is worse than losing the turn in flight. Worktrees and unpushed work "
            "stay on disk under the cards, which read exited; Forget is a separate press."
        ),
    ),
    Help(
        "start-mark",
        "Start",
        "a switched team's card and page",
        (
            "Marks the team started, so the home may start its sessions as work comes: a stage for one of its "
            "entries, one of its audits, its tech lead for a session's question, and, while any of the repo's teams "
            "is started, the repo's own seats and jobs (the sweeper, board answers, pull requests nobody holds, the "
            "explainer, and prompts where the org has no director) and its tagging calls. Press it to let the team "
            "take work again — after a wind-down or its stop time, or for a team never started. It starts, closes "
            "and messages no "
            "session itself: the home starts each when its work is ready and the usage gate, and for a stage or an "
            "audit the team's sessions-at-once limits, allow; a stop time already passed does not stop the team "
            "again."
        ),
    ),
    Help(
        "wind-down-mark",
        "Wind down",
        "a switched team's card and page",
        (
            "Clears the team's started mark: the home starts no new session for the team's entries or audits, and "
            "each running one finishes what it is doing, an entry then waiting where it is for the next Start. Until "
            "the last of them has ended, the team's tech lead may still start to answer one, and the repo's prompts "
            "seat to serve one. The repo's other seats, its jobs and its tagging calls run on while another of its "
            "teams is started, and start nothing more once none is. Press it when the team should take no more work "
            "once what is in hand is done; the team shows how many are still finishing until they end. It closes, "
            "kills and messages no session, and the schedule's next start does not undo it: only Start does."
        ),
    ),
    Help(
        "fold",
        "the fold",
        "*n live · m ended* on a team's card, and a click on its header",
        (
            "Shows or hides a team's cards and its summary; a stopped team's are folded away by default, and its "
            "summary draws only the facets that hold something. "
            "Press it to see what the team left — its repo's numbers, the claims still held, what each member "
            "last said it was doing — to read their mail, or to Forget them. It changes nothing on any record; "
            "which teams you have unfolded is remembered in this browser."
        ),
    ),
    Help(
        "who-for-what",
        "who for what",
        "a team's help panel",
        (
            "Lists whom to write to for what on a team: in the team's help panel, under this paragraph, one line "
            "for each role its definition gives a message line, with the session that holds it. Read it before "
            "you press Message…, to pick the session whose line fits what you have to say. It is the definition's "
            "words and nothing to press, and a team whose roles carry no line has none: Message… on a card opens with "
            "that session's own line."
        ),
    ),
    Help(
        "definition",
        "the Definition line",
        "a team's help panel",
        (
            "Says where this team is defined and how its shape is changed: Members… adds or removes a member "
            "line and sets how many sessions each line runs, Open file opens the file that defines it, and Flow "
            "on Settings → goes to the flow it follows. Open it when the team should be shaped differently — "
            "another member, another flow — rather than run differently. It changes nothing by itself, and a "
            "team a repo defines is changed by a pull request to that repo, so its Members… opens with Add "
            "member and Remove disabled, the reason beside them, and only its − / + live. Since the switch-over a "
            "team is shaped on its team page instead, and Members… refuses a change."
        ),
    ),
    Help(
        "not-concluded",
        "not concluded",
        "a live team's help panel, its Definition line",
        (
            "Says why this team cannot be started yet: one clause for each session that keeps it from reading "
            "concluded — one that is working, one idle that has not declared, one that crashed or wants a "
            "restart, one waiting on your answer to its question. Read it to see what to wait for, or which "
            "session to message or close, before the team can be started again. It is read from the sessions' "
            "records and your Inbox each time the page is drawn and is nothing "
            "to press: Wind down and Stop now, on the team's header, are the controls for it."
        ),
    ),
    Help(
        "forget",
        "Forget",
        "a card's foot, the exited banner",
        (
            "Drops this session's record: the card, its report line and its mail. Press it when a finished "
            "session's card is clutter — its work merged, or pushed and accounted for. It stops nothing, "
            "since a live session offers no Forget; the worktree and the run log stay on disk, and the "
            "conversation stays in the tool's own files: the tool's own resume in that directory finds it, and "
            "the New session form's Resume id (under More) starts it again here. No page here lists past "
            "conversations yet. On a team the seat stays: the definition names it, and Start fills it again."
        ),
    ),
    Help(
        "forget-all",
        "Forget all",
        "team card",
        (
            "The Forget of every exited or closed card of this team, in one press. Press it when the team's "
            "run is over and everything it pushed has landed. It never forgets a card carrying work that "
            "exists only on this machine — those it names, and you forget them one at a time with the flag in "
            "view — nor a seat on call."
        ),
    ),
    Help(
        "plus",
        "+ card",
        "team card",
        (
            "Starts a session of your own in this team, and changes no definition: the New session form "
            "opens with the team picked and Role at Interactive, so the session gets the team's host and repo, "
            "and on a team a file defines its manager and techlead too. Press it to work beside the team, on its "
            "repo. Nothing is written to org.yml or settings.yml and no member is added: for a permanent member "
            "of a team a file defines, Members… before the switch-over; since then a team has no members, and its "
            "stages start their own sessions as work appears."
        ),
    ),
    Help(
        "kill",
        "Kill",
        "Focus header, *more ▾*",
        (
            "Ends this session's process now and destroys its pane; the record stays, reading exited, and the "
            "worktree stays. Press it when a session is stuck or running away and a Wrap up would not be "
            "read. It is not Close, which also reaps the worktree, and not Forget, which drops the record; "
            "both are still there after it."
        ),
    ),
    Help(
        "close",
        "Close",
        "*Close session* on a card's foot, the Focus side panel, *more ▾*",
        (
            "Kills the session; the record reads closed. It reaps the worktree it made, unless that would "
            "lose something; a kept worktree says why on the Session card. It is offered only when every "
            "line of Ready to close is green — Kill always is."
        ),
    ),
    Help(
        "wrap-up",
        "Wrap up",
        "Focus header, *more ▾*",
        (
            "Sends the wrap-up prompt — the one a policy sends before a stop — so the session finishes, "
            "pushes and ledgers what it holds, then ends its turn. Press it when you want the work saved "
            "rather than the process stopped. It kills nothing, but for a session whose brief is not in yet, "
            "which it stops: the session ends when it says it has, and a stop time does the same on a clock."
        ),
    ),
    Help(
        "resume",
        "Resume",
        "the exited banner",
        (
            "Starts the conversation again under this name, on this record: the same mail, a new process at "
            "the tool's composer. Press it when you want to continue a finished session's conversation. To "
            "only read it, press Transcript instead: a resume is a start, which a manager may act on and "
            "which has to be closed again. On a team's member it asks first: while you hold it, its mail does not "
            "wake it. Restart, where drawn, puts it back unattended."
        ),
    ),
    Help(
        "resume-form",
        "Resume with changes…",
        "the ending banner",
        (
            "Opens the New session form filled in from this record: its name, directory, tool, profile (its login "
            "after the switch-over), role and team, and Unattended as the record had it. Press it to bring a "
            "finished session back with something changed, unattended again or under another profile or login. "
            "Nothing starts until the form's Start,"
            " and a changed name starts a record beside this one rather than in its place."
        ),
    ),
    Help(
        "new-here",
        "New session here",
        "the ending banner",
        (
            "Opens the New session form with this session's directory filled in and nothing else. Press it to "
            "start fresh work in the same place. It does not continue this conversation, which is Resume, and it "
            "leaves this record as it is."
        ),
    ),
    Help(
        "side-panel",
        "» put away",
        "Focus side panel",
        (
            "Puts the side panel away to a narrow rail, and the terminal takes its width; « or any of the "
            "rail's glyphs brings it back, a glyph opening its card. Press it when the terminal is what you "
            "want wide — on a laptop, or reading a long diff. It hides no prompt and changes no fold: Allow "
            "and Deny stay on the identity line, and the choice is this browser's, for every session."
        ),
    ),
    Help(
        "prompts",
        "Prompts",
        "Focus side panel",
        (
            "What this conversation was sent, and your saved prompts, in two tabs. Sent lists the prompts newest "
            "first, each with the first line of its reply: press one to scroll the terminal back to it, and typing "
            "returns to the live screen; one no longer in the terminal's history opens in the Transcript instead. "
            "Saved lists your prompt files in ~/.shiftlead/prompts/: press one to put it in the composer, unsent, "
            "or ✎ to edit it in your editor."
        ),
    ),
    Help(
        "pinned-prompts",
        "pinned prompts",
        "Focus composer",
        (
            "Your saved prompts marked `pinned: true`, beside Send and on the folded bar: a press sends one as it is "
            "written. Shift+press, or a long press on a phone, puts it in the composer instead, to fill in. They are "
            "files in ~/.shiftlead/prompts/, edited in your editor, never on this page."
        ),
    ),
    Help(
        "pane-link",
        "a URL is a link",
        "Focus pane",
        (
            "Ctrl+click (Cmd+click on a Mac) on an http:// or https:// URL in the terminal opens it in a new "
            "tab; the URL underlines when the pointer is over it. Press it to follow the pull request, the CI "
            "run or the page a session just printed, instead of copying it into the address bar. A plain "
            "click or a drag over it only selects, as before, and nothing is sent to the session."
        ),
    ),
    Help(
        "pane-hyperlink",
        "a hyperlink is a link",
        "Focus pane",
        (
            "Ctrl+click (Cmd+click on a Mac) on a label a program printed with a link behind it — Claude Code's "
            "*⧉ Team Spend by Seat* — opens that link in a new tab; the label underlines when the pointer is over "
            "it, and rest the pointer on it to see where it goes. Only an http:// or https:// link opens. A plain "
            "click or a drag only selects, and nothing is sent to the session."
        ),
    ),
    Help(
        "pane-path",
        "a path is a link",
        "Focus pane",
        (
            "Ctrl+click (Cmd+click on a Mac) on a file the session named — `src/x.py:12` — opens it in your "
            "editor, at the line where the editor's link takes one; it underlines only when the file is in the "
            "session's repo, which the host checks when you hover. A plain click or a drag selects, as before; "
            "without an editor button on the Session card there are no file links. It opens the session's folder "
            "first, so the file lands in the worktree's window, unless you turned that off under file link on the "
            "Settings page; your browser may ask twice until you tell it to always allow this site."
        ),
    ),
    Help(
        "disconnect-card",
        "disconnect card",
        "Focus",
        (
            "While the terminal reconnects, the spend the page last held: this session, its team and all teams, "
            "today and this week, as money and as tokens, a subscription's API-equivalent (≈$) apart from a "
            "metered profile's bill ($), the account's windows under them with their resets, and when the figures "
            "were read. It fetches nothing while the link is down and goes when the terminal paints; the Spend "
            "page has the live figures."
        ),
    ),
    Help(
        "soft-key-row",
        "soft-key row",
        "Focus pane",
        (
            "Keys under the terminal — esc, tab, ⇧tab, ctrl, the drag pad ◂▴▾▸, ↵ and 1–9 — that type into the "
            "session as a keyboard would. Press one on a phone or a tablet, which has no such keys: tab accepts"
            " Claude Code's suggestion, ⇧tab cycles its mode, 1–9 then a digit picks from a menu, ctrl then a "
            "letter sends that control key (hold ctrl to lock it), and a slide from the pad sends arrows for as"
            " long as it is held away. It moves no focus, so the phone's keyboard stays as it is — while it is "
            "up, ⌄ in 1–9's place puts it away — and it is not there while the terminal is read-only."
        ),
    ),
    Help(
        "strip",
        "the strip",
        "Focus on a phone",
        (
            "The one row at the top of Focus on a phone: ‹ back to the Sessions page, this session's name and "
            "state, ▲ with how many other sessions need you, and ⋯. Press the name to switch to another "
            "session, ▲ to go to the one that has waited on you longest, ⋯ for everything else Focus holds. It "
            "sends nothing to the session."
        ),
    ),
    Help(
        "watching-line",
        "the Watching line",
        "Focus on a phone",
        (
            "Under the terminal of a session that runs unattended: it says you are watching, with Take over "
            "beside it. Press Take over when you want to type to the session yourself. While you watch, nothing"
            " you press reaches the pane; a permission it asks for is answered from the Inbox."
        ),
    ),
    Help(
        "input-bar",
        "the input bar",
        "Focus on a phone",
        (
            "Under the terminal on a phone: its field opens the composer over the terminal, and ⌨ brings the "
            "keyboard up typing straight into the terminal. Write a prompt in the composer, where autocorrect, "
            "paste and dictation work; press ⌨ for a menu, a short reply or Ctrl-C. A tap on the terminal does "
            "not bring the keyboard up: ⌨ does."
        ),
    ),
    Help(
        "sheet",
        "the sheet",
        "Focus on a phone, ⋯",
        (
            "Everything Focus holds that the phone's one screen leaves out: the session's marks, its acts — "
            "Close session, Take over, Message, Wrap up, Transcript, Open shell here, Paste — one row per "
            "side-panel card, and Kill last. Press ⋯ to reach any of them; a card's row opens that card on its "
            "own. It holds no Copy: on a phone, copy text from the Transcript."
        ),
    ),
    Help(
        "switcher",
        "the switcher",
        "Focus on a phone",
        (
            "Every session, in the Sessions page's order — needs you first, then working, then idle — each with"
            " what it waits on and its age, this one marked here. Press one to open its Focus in this tab. It "
            "changes nothing on any session."
        ),
    ),
    Help(
        "pinch",
        "a pinch",
        "Focus on a phone",
        (
            "Two fingers on the terminal make its text larger or smaller, from 9 to 16 px, and a note says the "
            "size and the columns it gives. Pinch when the lines are too small to read or too few fit across. "
            "The size is this browser's, on its phone layout only: the Settings page's terminal size still sets"
            " your other browsers and this one's desktop page, and the page itself does not zoom."
        ),
    ),
    Help(
        "strip-swipe",
        "a swipe on the strip",
        "Focus on a phone",
        (
            "A sideways swipe on the strip opens the next session, or the previous one, in the switcher's "
            "order: to the left for the next, to the right for the one before. Swipe to walk the sessions that "
            "need you without opening the switcher. A swipe that starts at the screen's edge is the browser's "
            "back and forward, not this."
        ),
    ),
    Help(
        "saved-menu",
        "Saved ▾",
        "New session",
        (
            "Your saved prompts, to start the Opening prompt from: a pick puts one in, its first <placeholder> "
            "selected. Nothing runs until Start. They are files in ~/.shiftlead/prompts/, edited in your editor."
        ),
    ),
    Help(
        "restart",
        "Restart",
        "the restart row, in the Inbox or on its entry's Queue card, a card's *more ▾*, the ending banner",
        (
            "Puts this session back in its team's run as its launch record started it: closed if it is still "
            "there, then started again under the same name, team, lane and brief, unattended if it was "
            "started so, on a fresh prompt and with its mail. Press it when the host agent will not restart a "
            "member by itself and you want it working again. It is not Resume, which brings the conversation "
            "back attended, under you. It is refused, saying what is left, while its checkout holds "
            "uncommitted or unpushed work. On a seat at its fill ceiling it clears the mark and starts nothing: "
            "the host agent fills the seat when it is next due."
        ),
    ),
    Help(
        "idle-open",
        "idle · open work",
        "an Inbox row, a card's slot",
        (
            "A member that the host agent nudged once and that is still idle with its work open, in a team "
            "with no manager to read it. Open it to see what stopped it, then Send it a line or Wrap it up; "
            "Snooze sets the row aside and changes nothing on the session. The row leaves by itself when the "
            "session's state changes. A team with a manager shows no such row: the reading goes to the "
            "manager, and the card's slot says idle · open work either way."
        ),
    ),
    Help(
        "held-mail",
        "held · mail waiting",
        "an Inbox row",
        (
            "A session with a team or controllers that you took over and left: it is interactive, so its mail "
            "does not wake it, and unread mail its doorbell has not rung for has waited half an hour, counted "
            "from the take-over at the earliest. Hand back returns it to its team and its doorbell; Open it if "
            "you meant to hold it; Snooze sets the row aside and changes nothing on the session. The row leaves "
            "by itself when the session reads its mail, changes mode or ends."
        ),
    ),
    Help(
        "cadence-failed",
        "cadence check failed",
        "an Inbox row",
        (
            "A member's pull request that fails the repo's cadence check after the host agent told the member "
            "once, or that failed when it was already merged, which no new report cures. The row names the failed"
            " checks, and beside review says whether the techlead's reply was seen or the review is only recorded. "
            "Open the member to see what it is doing about it. Snooze sets the row aside. Dismiss removes it and "
            "keeps the reading on the record; a later failing read brings it back. The row leaves by itself when "
            "a later read passes."
        ),
    ),
    Help(
        "held-missed",
        "merged without its read",
        "an Inbox row",
        (
            "Two pull requests of one member that touched held paths and merged with no reply from the techlead "
            "they wait for. The first such merge is a note under FYI and one line to the member; this row is the "
            "second. The host agent undoes nothing: read what merged, and revert it if it should not stand. Open "
            "the member to tell it so. Dismiss removes the row and keeps the two on the record, so the next such "
            "merge is a note again."
        ),
    ),
    Help(
        "message",
        "Message…",
        "a seat's card, *more ▾*, Focus header",
        (
            "Mails a question or a note into this session's inbox; the session reads it when it next looks, "
            "and a question fills a seat on call. Press it to ask or tell a session something without typing "
            "into its terminal. It types nothing into the pane — Send does — and it starts no team: a stopped "
            "team is started by Start."
        ),
    ),
    Help(
        "switch-profile",
        "Switch profile…",
        "a `limited` card, its Inbox row",
        (
            "Re-launches this session under another profile with its conversation carried over. Press it when "
            "the account it runs on is capped and another is not. It is a new process on the same record, started "
            "attended; Wait leaves the session where it is until the account resets."
        ),
    ),
    Help(
        "promote",
        "Promote",
        "Inbox row: promote",
        (
            "Makes main's head live for this repo: the home starts the repo's own promote run with it, and a "
            "note says when it is live. Press it when what is merged should be what runs, and on a held row "
            "once main holds the cure: a press that concludes ends the hold. It never goes back to an older "
            "commit — that is `ao promote --sha` or `--back` — and it is refused, in words, while a run is "
            "in flight or main cannot be read; a failed promote never stops it — the press runs "
            "again, and clears the failure."
        ),
    ),
    Help(
        "promote-now",
        "Promote now",
        "Inbox row: promote",
        (
            "Makes main's head live now while `auto` is on, without waiting for the home's own clock: the same "
            "press as Promote, the settle and the thirty-minute wait skipped. Press it when what is merged "
            "should run before the time the row names. It goes through checks that are not green, as your press "
            "does, and it is refused, in words, while a run is in flight or main cannot be read; a "
            "failed promote never stops it — the press runs again, and clears the failure."
        ),
    ),
    Help(
        "promote-green",
        "Promote `<sha7>`",
        "Inbox row: promote, the Queue's promote line",
        (
            "Makes live the newest commit of main whose precheck passed, while main's newest commit is still "
            "being checked. Use it when merges land faster than a precheck runs and the live copy falls hours "
            "behind. It is not a rollback and never stops auto, which still promotes main's newest commit once "
            "it passes."
        ),
    ),
    Help(
        "promote-snooze",
        "Snooze ▾",
        "Inbox row: promote",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. Press it when you "
            "promote in batches and want to be left alone until then. It changes nothing at the home: more "
            "merges meanwhile do not bring the row back; a snoozed hold still stops the policy, and a snoozed "
            "failure still holds back its own commit. A wait of two hours or more wakes a snooze taken earlier, "
            "once."
        ),
    ),
    Help(
        "work-start",
        "Start",
        "Inbox row: team start",
        (
            "Starts this team from its definition, exactly as the Start on its card does: every check first, then the "
            "members with their briefs, and the manager written closed when it is on call or started when it stands. "
            "When the team is running and the row names members that finished, it starts those members alone, each on "
            "its brief. Press it when the entries the row names are work you want the team to take now. It is refused, "
            "in words, where the card's Start would be or where a bound holds the members back, and it hands no entry "
            "to anyone: each member takes from its lane's shared list."
        ),
    ),
    Help(
        "work-snooze",
        "Snooze ▾",
        "Inbox row: team start",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. Press it when the "
            "entries can wait and you want to be asked again then. It changes nothing at the home: the "
            "entries stay waiting, and more of them meanwhile do not bring the row back early."
        ),
    ),
    Help(
        "work-dismiss",
        "Dismiss",
        "Inbox row: team start",
        (
            "Marks the entries this row names as seen by the team's members, so they do not ask again. "
            "Press it when those entries are not a reason to start the team. It starts nothing and removes "
            "no entry from the ledger, and an entry filed later raises a new row. Questions waiting on a "
            "held seat stay on the row until the Start."
        ),
    ),
    Help(
        "ci-open",
        "Open",
        "Inbox row: CI not starting",
        (
            "Opens this account's billing page on GitHub: the organisation's, or your own for a user account. "
            "Press it to see why Actions does not start, and to pay the bill or raise the spending limit. It "
            "changes nothing at the home: paying does not re-run a pull request, and Re-run is what starts the "
            "waiting checks."
        ),
    ),
    Help(
        "ci-rerun",
        "Re-run",
        "Inbox row: CI not starting",
        (
            "Asks GitHub to re-run the failed jobs of every run this row names, and says how many it asked for "
            "and how many GitHub refused. Press it once the bill is paid or the limit raised. The row stays, "
            "reading re-run asked, while those runs are queued or running, and a run that again does not start "
            "keeps it without telling you again."
        ),
    ),
    Help(
        "ci-snooze",
        "Snooze ▾",
        "Inbox row: CI not starting",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. Press it when the bill will "
            "be paid later and you want to be left alone until then. It changes nothing at the home or on GitHub: "
            "the pull requests keep waiting, and the row is not told on Telegram while it is snoozed."
        ),
    ),
    Help(
        "disk-low-snooze",
        "Snooze ▾",
        "Inbox row: temporary space low",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. It frees no space and changes "
            "nothing on the host, and the row is not told on Telegram or push while it is snoozed."
        ),
    ),
    Help(
        "prefs-accept",
        "Accept",
        "Inbox row: preferences proposed",
        (
            "Moves the proposal over your preferences file in your agent-cadence layer and commits it there, "
            "never pushing: push it when you will. It is refused, saying why, while that file has edits you have "
            "not committed, your layer clone is behind its upstream, or the file has changed since the proposal was "
            "written, so nothing you wrote is overwritten. Either Accept or Discard ends the director's groom pass."
        ),
    ),
    Help(
        "prefs-discard",
        "Discard",
        "Inbox row: preferences proposed",
        (
            "Deletes the proposal and leaves your preferences file as it is. The director's groom pass ends, "
            "so it grooms again on its interval or when you press Groom now."
        ),
    ),
    Help(
        "memory-low-snooze",
        "Snooze ▾",
        "Inbox row: memory low",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. It frees no memory and stops no "
            "process, and the row is not told on Telegram or push while it is snoozed."
        ),
    ),
    Help(
        "room-wait-snooze",
        "Snooze ▾",
        "Inbox row: waiting for room",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. It closes no session and starts "
            "none, and the row is not told on Telegram or push while it is snoozed."
        ),
    ),
    Help(
        "left-behind-snooze",
        "Snooze ▾",
        "Inbox row: processes left behind",
        (
            "Sets this row aside until the time you pick: +1 day, +1 week or a date. It stops no process, and the "
            "row is not told on Telegram or push while it is snoozed."
        ),
    ),
    Help(
        "killed-dismiss",
        "Dismiss",
        "Inbox row: sessions killed",
        (
            "Takes this row away. It changes no session: a session still ended stays so, and Resume on its card brings "
            "it back."
        ),
    ),
    Help(
        "notice-offer",
        "Offer it again",
        "Queue card, Inbox row: a notice",
        (
            "Clears the job's wait and its counts, so a fresh session is offered it. Nothing is written in your repo's "
            "files."
        ),
    ),
    Help(
        "notice-dismiss",
        "Dismiss",
        "Queue card, Inbox row: a notice",
        "Takes this notice away until it stops for another reason. Nothing is written in your repo's files.",
    ),
    Help(
        "stuck-open",
        "Open",
        "Queue card / Inbox: stuck row",
        (
            "Opens the session the stuck work waits on, in Focus. Press it to see why that session is not acting — at "
            "its usage cap, stalled, or idle with the work open — and to act there. It answers nothing and hands "
            "the work to no other session: the row goes once a session acts on the work."
        ),
    ),
    Help(
        "on-work",
        "when work appears",
        "Team page: When it runs, a team not switched",
        (
            "Says what the home does when this team has wound down and its lanes then gain entries: ask you with a row"
            " in the Inbox, start the team itself, or nothing. While the team runs on, a member that finished and was "
            "closed is started alone when its lane gains an entry. Start the team is the default; pick ask me where "
            "you want to look first. A start it would make is still held back, the row saying why, by the usage line, "
            "a passed stop time, three starts in a day that found no work, a start in the last thirty minutes, or "
            "the team's balance line. A team that stopped is never started for its work; the Inbox says its lanes "
            "gained it — under Later if you stopped it yourself."
        ),
    ),
    Help(
        "balance",
        "balance",
        "Team page: When it runs, *Holds new work*",
        (
            "Stops this team's unattended members taking a new claim while its repo is over a line you draw: more "
            "open pull requests than a number, the oldest open longer than a time, or the techlead's queue past its "
            "bound. Turn it on when the team opens pull requests faster than they are read and merged, and set "
            "each line against the numbers under it, which are today's; a field left empty draws no line. Work in "
            "hand goes on and nothing is paused or closed, and turning it off removes a standing mark, which the "
            "team's manager and you are told as the line clearing."
        ),
    ),
    Help(
        "schedule",
        "schedule",
        "Team page: When it runs, *Starts*",
        (
            "Starts this team again when a usage window resets: pick the profile and the window, such as grind's "
            "week, and at that reset the home starts the members a person last started, with the briefs they last "
            "read. A team that is running, or that you stopped, is left alone, and a reset found more than an hour "
            "late starts nothing. Turn it off and the team waits for Start, or for its work if you set that. ao "
            "schedule sets the same rule."
        ),
    ),
    Help(
        "file-link",
        "file link",
        "Settings page: You",
        (
            "Has a file link open the session's folder in your editor first, then the file after the wait you "
            "set, so the file lands in the worktree's window. Turn the folder off if the pair misfires for you, or "
            "lengthen the wait if the file lands in the wrong window. It runs no command; your browser may ask "
            "twice until you tell it to always allow this site."
        ),
    ),
    Help(
        "telegram",
        "tell me on Telegram",
        "Settings page: You",
        (
            "Has the home send you one Telegram message when a session or a team is stopped until you answer and "
            "no page of shiftlead is open. Turn it on once the Doppler project/config that holds the bot's token "
            "and chat id is saved beside it, so a team's question does not wait behind a closed tab. It sends no "
            "text a session wrote, tells a row once and only after a minute, and tells nothing while a page is "
            "visible; off, nothing is sent."
        ),
    ),
    Help(
        "telegram-test",
        "Send a test",
        "Settings page: You",
        (
            "Sends one Telegram message from the home now, with the saved secrets and link, whatever the switch "
            "says, and prints the result beside the button. Press it after saving the card, to see that a message "
            "reaches your phone and that its link opens this page. It saves nothing and changes no setting, and "
            "it waits while the card has changes not yet saved."
        ),
    ),
    Help(
        "board-answers",
        "answers",
        "Inbox board row",
        (
            "Records the answer you press as your decision on this board item: it is written in the item's "
            "Decided field, with today's date, in one commit landed on the repo's origin by a pull request the "
            "host agent opens and merges itself. Press the one you mean when "
            "the item asks you to choose and its answers are offered. It does not close the item and wakes "
            "nobody: the item stays on the board as its session's work order and the row moves to Waiting on "
            "them, coming back if no session acts on it in three days; your checkout catches up when it next "
            "pulls, and an answer in your own words is a Reply."
        ),
    ),
    Help(
        "board-go-with-it",
        "Go with it",
        "Inbox board row",
        (
            "Records the answer marked default as your decision on this board item, in one press: the same write "
            "as pressing that answer. Press it when the session's own recommendation is what you want. Nothing "
            "takes the default for you — an item nobody decides stays undecided — and the item is not closed: it "
            "stays on the board as its session's work order, and the row moves to Waiting on them, coming back "
            "if no session acts on it in three days."
        ),
    ),
    Help(
        "board-have-a-session-do-it",
        "Have a session do it",
        "Inbox board row",
        (
            "Asks a session to do this step. If the item names who should do it, it goes straight to that repo "
            "or team and the item closes; otherwise it goes to this repo's team as a work order, and the session "
            "does it, hands it on, or gives it back to you with the exact steps. Nothing runs from the press."
        ),
    ),
    Help(
        "spend-view",
        "Spend · Shape",
        "Spend page",
        (
            "Turns the Spend page to the team's shape over the current day or week: per team its suggestions, its"
            " members by role as hours by class, and its queues, one per stage of its flow. Press it when a "
            "team's spend or its waiting makes you ask whether a different shape — more of one role, fewer of "
            "another — would do better. It only suggests: nothing on it changes the team, and a change of members"
            " is yours, through the team page (Members… on the team card before the switch-over)."
        ),
    ),
    Help(
        "spend-picks",
        "Day · Week · Month",
        "Spend page",
        (
            "Picks the period every figure on the page reads — a day, a week from Monday, or a calendar month — "
            "and the size of the chart's bars; beside it All or a team's chip picks whose spend is drawn, and ‹ ›"
            " step to the period before or after. Press them to see which teams and which sessions spent the "
            "quota, and when; the picks are carried in the page's address, so a link opens where it was. They "
            "change nothing but the view: no weight, no setting and no session is touched."
        ),
    ),
    Help(
        "spend-bar",
        "a bar",
        "Spend page: Over time",
        (
            "Picks the period the bar stands for, as ‹ › do, and every table under the chart reads it; its hover "
            "lists what the bar is made of. Press the bar where spend jumped, to see who spent it. A dashed bar "
            "is a period before the seat ledger began and cannot be picked, and a press charges, moves or resets "
            "nothing."
        ),
    ),
    Help(
        "usage-chip",
        "usage",
        "Sessions top bar, every page",
        (
            "Opens the Spend page on All: which teams and which sessions spent the quota, over time. Press it "
            "when the chip's number climbs faster than you expected. The chip shows each account's worst quota "
            "window, the rest on hover, and a press changes no reserve and pauses nothing."
        ),
    ),
    Help(
        "up-next-number",
        "the number",
        "Queue page: Up next",
        (
            "Is the card's place among the Up next cards with an entry in its repo, from 1, so two repos' first "
            "cards both read 1; where the home reads more than one repo each number carries its repo's name, and "
            "a card whose entries span repos carries one per repo. Up next is drawn by it, every repo's 1, then "
            "every repo's 2, a card spanning repos at its smallest. Read it as the order that repo's lanes pick in, "
            "the lowest number first — on a card spanning repos you never moved, a lane's own order can differ. "
            "It is not a control: a card moves by its grip or ⤒ ↑ ↓, and a Waiting or In progress card has no "
            "number."
        ),
    ),
    Help(
        "wait-column",
        "the wait column",
        "Queue page: Waiting",
        (
            "Shows what the card waits for — a date, an event, settling, a build not yet live, or blocked — and "
            "the place it would take in Up next once the wait ends. Read it to know when a card nobody can pick "
            "now comes back, and where. It is not a control: a Waiting card has no grip and no ⤒ ↑ ↓, and it "
            "returns to Up next by itself when the wait ends."
        ),
    ),
    Help(
        "read-n",
        "Read n",
        "Queue card",
        (
            "How many things on this card are for reading only — answers given for you, answered questions, notes. "
            "Open the card to see them."
        ),
    ),
    Help(
        "card-start",
        "Start session",
        "Queue card",
        (
            "Starts your own session on this card's team, on its top entry, with the card's entries as its "
            "context. It is drawn where no item on the card asks you anything. Reads Open session while yours "
            "is running."
        ),
    ),
    Help(
        "card-start-all",
        "Start session",
        "Queue card, all items",
        (
            "Starts one session for every item on this card that waits on you, one at a time: it reads each "
            "with you and waits for your answer before the next. Reads Open session while yours is running."
        ),
    ),
    Help(
        "steps-done",
        "All done",
        "Queue grouped steps",
        (
            "Checks off every line this card lists, the folded ones too and none a filter or find hides, one at a "
            "time, after asking once with the number; the ones that will not close stay, with Try again."
        ),
    ),
    Help(
        "steps-start",
        "Start session",
        "Queue grouped steps",
        (
            "Starts one session for every line this card lists, to walk through them with you one at a time, "
            "closing each as it is done. Where your own session is already on one of them, opens that instead."
        ),
    ),
    Help(
        "card-item-start",
        "Start session",
        "Queue card item",
        (
            "Starts your own session about this item: it opens on the card's entry, or on this entry where the "
            "item is one (on a completed card, the archived entry the item is about), with the item as its "
            "subject, to read first and walk through with you. Reads Open session while yours is on the card: the "
            "press goes there and copies the item's id for you to paste."
        ),
    ),
    Help(
        "card-tell",
        "Tell me more",
        "Queue card: a question",
        (
            "Starts your own session on this question: it explains it first, checked against the entry and its pull "
            "request, answers what you ask, and records the answer you give it. It holds nothing, so an answer frees "
            "the work at once. Reads Open session while yours is on the card: the press goes there and copies the "
            "item's id for you to paste."
        ),
    ),
    Help(
        "card-answers",
        "answers, Answer…",
        "Queue card",
        (
            "Answers this item: each button says what it leads to, and the outlined one is recommended. Answer… "
            "sends your own words."
        ),
    ),
    Help(
        "not-clear",
        "Not clear",
        "Queue card / Inbox row",
        (
            "Sends this item back to whoever wrote it, to rewrite it for you: a question is closed and its asker "
            "told, a pass-up goes back to the session that passed it up, and a board line or a ledger entry is "
            "decided with fixed words its session acts on. Press it when you cannot follow what is asked. It "
            "chooses none of the item's answers and takes no default; each press is counted for the feedback review."
        ),
    ),
    Help(
        "card-dots",
        "⋯",
        "Queue card",
        (
            "The team's controls for this card, row or item: send it back to design, close it, open it on the Repo "
            "page, and an item's own — delete, pause, send to reviewer."
        ),
    ),
    Help(
        "card-open-card",
        "Its own page",
        "Queue card",
        ("Opens this card alone on a page of its own, to keep it in a tab or send a link."),
    ),
    Help(
        "card-how",
        "How it got here",
        "Queue card: a question",
        (
            "Opens what the session that asked wrote: its context, the review rounds, what is still open and its full "
            "text. It stands in Details' place where a question has an explanation."
        ),
    ),
    Help(
        "card-show-words",
        "Show them",
        "Queue card: a question",
        (
            "Draws the explanation of this question that arrived while you were reading: a second session's plain "
            "words and its own recommendation. A reload or Refresh draws it too."
        ),
    ),
    Help(
        "board",
        "the board",
        "Repo page: Technical debt",
        (
            "Shows this repo's open work by stage: For you, one column per worker stage of the teams' flows, then "
            "Review and Merged, each heading saying who is on that stage, and an entry no lane takes folded under For "
            "you with why. Read it to see whether a stage holds more "
            "work than people, or has nobody running at all. It moves nothing by itself — a card moves by its grip "
            "or ⤒ ↑ ↓ among this repo's cards in the same column — and an entry is edited in its file, never here."
        ),
    ),
    Help(
        "live-divider",
        "live divider",
        "Repo page: Merged",
        (
            "Draws one line across this list at the commit that is live: the closes above it, under not yet "
            "live, are merged on main but not yet in the running copy, and the ones below it are. Read it "
            "when you want to know whether a fix you saw merge is what runs now. It promotes nothing — the "
            "Inbox's promote row does — and while live cannot be read the list draws no line and says why."
        ),
    ),
    Help(
        "live-mark",
        "live mark",
        "Queue page: Recently completed",
        (
            "Marks each completed line not yet live while the commit that closed it is merged on main but not"
            " in the running copy, and live once it is. Read it before you try a fix you saw close, to know "
            "whether you will meet the old code or the new. It speaks of the close and not the code, and says"
            " nothing in a repo that does not promote or while live cannot be read."
        ),
    ),
    Help(
        "row-done",
        "Done…",
        "Queue card and Inbox: any open row",
        (
            "Closes the entry with your one line. In a repo that has moved, the press archives it itself, with "
            "your words; elsewhere your line is written on the repo's board and its session archives it. The "
            "sessions holding it and its PR's reader are told first. Press it when the work is finished or no "
            "longer wanted and you want the ledger to say so. It merges no PR, and a design with open builds has "
            "none: it closes with its last build."
        ),
    ),
    Help(
        "row-back-to-design",
        "Back to design…",
        "Queue card and Inbox: any open row",
        (
            "Sends the entry back to design with your one line. In a repo that has moved, the press marks it "
            "design-first itself; elsewhere your line is written on the repo's board and its session does that. "
            "The sessions holding it and its PR's reader are told to stop first. Press it when a build, a live "
            "check or an entry waiting on a sibling turns out to need its design settled again. Where the home "
            "writes the entry itself, it closes a PR that a build stage wrote, its code kept there to read, and "
            "leaves any other open; elsewhere it closes no PR. It is refused where no team's lane takes "
            "design-first."
        ),
    ),
    # TD-1761: §4.5 screen 12 *The page holds still*
    # TD-1762: §4.5 screen 12 *The card's page*
    Help(
        "card-bar",
        "the bar",
        "Card page",
        (
            "Counts what changed on this card since it was drawn — new items, a move to another group — without "
            "moving anything; Refresh draws it."
        ),
    ),
    Help(
        "queue-bar",
        "the bar",
        "Queue page",
        (
            "Counts what changed since the page was drawn — new asks for you, cards done, moved, new — without "
            "moving anything; Refresh draws it."
        ),
    ),
    Help(
        "review-answer",
        "Approve",
        "Queue page: Entries to review",
        (
            "Sends this part of what you added where its card says, or gives its question the answer on the button. "
            "Press it when the title, the place and your own words quoted under them are right. It is held for the "
            "undo wait first, as any answer is, and a part whose repo has no techlead has no Approve."
        ),
    ),
    Help(
        "review-approve-all",
        "Approve all",
        "Queue page: Entries to review",
        (
            "Sends every card that has Approve, after asking once with the number. Press it when you have read them "
            "and all are right. It takes only the cards drawn when you pressed it, it is not held for Undo, and one "
            "that is refused stays with its why."
        ),
    ),
    Help(
        "review-fix",
        "Fix it",
        "Queue page: Entries to review",
        (
            "Opens where this part goes, whose it is and a box for what to change in your own words. Press it when "
            "the sorting put it wrong: a new place or owner sends it there at once, and words send it back to be read "
            "again. A part not yet sorted takes a place alone."
        ),
    ),
    Help(
        "review-drop",
        "Drop it",
        "Queue page: Entries to review",
        (
            "Drops this part, so nothing is filed for it and no session starts on it. Press it for words you no "
            "longer want acted on. It is held for the undo wait, and Earlier brings a dropped one back for 14 days."
        ),
    ),
    Help(
        "review-session",
        "Start session",
        "Queue page: Entries to review",
        (
            "Opens a session of your own on this part's words alone, not sent, in the place the card names. Press it "
            "to talk it through before anything is filed. With no place named it opens the New session form with the "
            "words in its prompt."
        ),
    ),
    Help(
        "review-priority",
        "Priority",
        "Queue page: Entries to review",
        (
            "Sets the priority the entry is filed with, saved as you change it. Change it before you approve. It "
            "moves no card and ranks nothing."
        ),
    ),
    Help(
        "review-sort-again",
        "Sort again",
        "Queue page: Entries to review",
        (
            "Gives words the sorting could not read back to it, with its failed tries forgotten. Press it on a note "
            "that reads why it was not sorted. It is off while the note only waits for a login, a limit or the hour's "
            "ceiling, which frees by itself."
        ),
    ),
    Help(
        "review-try-again",
        "Try again",
        "Queue page: Entries to review",
        (
            "Files an entry that is not filed yet in Personal now. It also goes by the clock, so press it once you "
            "have mended what the card names."
        ),
    ),
    Help(
        "review-setup-personal",
        "Set up Personal…",
        "Queue page: Entries to review",
        (
            "Opens the Settings page's Personal repo, where you name a repo or have one made. What is no project's "
            "waits here until you have."
        ),
    ),
    Help(
        "review-earlier",
        "Earlier",
        "Queue page: Entries to review",
        (
            "Lists every part of the last 14 days with its words and what became of it. Open it to follow something "
            "you said to where it went. Bring back, on a dropped one or one given to a session, puts it back where it "
            "stood."
        ),
    ),
    Help(
        "card-held",
        "held",
        "Queue card",
        "Nothing on this card changes while your pointer, keyboard focus or an open menu is on it.",
    ),
    Help(
        "card-gone",
        "gone — refresh",
        "Queue card",
        "This item was answered or closed elsewhere; Refresh takes it away.",
    ),
    Help(
        "tools-check",
        "Check again",
        "Tools page",
        (
            "Reads this host's coding tools again, or the node's whose part it heads: each tool's binary on the PATH, "
            "its version and its default home. Press it after installing or updating a tool, or signing one in outside "
            "ShiftLead. It installs, updates and signs in nothing, and reads no other host."
        ),
    ),
    Help(
        "clear-pin",
        "Clear pin",
        "Team page, Built-in seats page: cannot run",
        (
            "Takes the pin off this login, so it offers every model its account does. A pin keeps a login to one "
            "model, and here it is why nothing in the list can run the model named. Refused if the login was changed "
            "since the page read it; the line goes once the login is read again."
        ),
    ),
    Help(
        "tools-install",
        "Install",
        "Tools page: Not ready to run here",
        (
            "Opens the tool's install shell, its vendor's install line typed and not run: you press Enter there. "
            "Press it to install a tool ShiftLead supports that this host lacks, then Check again. ShiftLead runs "
            "no install itself, and a tool with no adapter has no Install."
        ),
    ),
    Help(
        "tools-label",
        "✎",
        "Tools page: a login, an account",
        (
            "Gives this login or account a label of your own, drawn in place of its name with the name beside it. "
            "The name stays fixed and is what `ao` takes; an empty label clears it."
        ),
    ),
    Help(
        "tools-name-account",
        "Name its account",
        "Tools page: a login",
        (
            "Says which account this login is signed into: an account's key, or a new account's name. A login "
            "whose account is not named, or whose logins read different accounts, launches nothing until you name "
            "it."
        ),
    ),
    Help(
        "tools-sign-in",
        "Sign in",
        "Tools page: a login",
        (
            "Opens this login's tools shell with the tool's sign-in command typed and not run: you press Enter "
            "there. The login moves under its account as soon as the tool has written the sign-in; Sign in again "
            "does the same for a login whose sign-in has lapsed."
        ),
    ),
    Help(
        "tools-login-shell",
        "Open a shell here",
        "Tools page: a login",
        (
            "Opens this login's tools shell, a shell of your own with the tool pointed at this login's folder. A "
            "second press reopens the same shell; nothing in it is kept or handed to a session."
        ),
    ),
    Help(
        "tools-note",
        "Edit note",
        "Tools page: a login",
        (
            "Writes one line under this login, drawn in italics; an empty note clears it. It must hold no secret, "
            "as the logins file is kept in git."
        ),
    ),
    Help(
        "tools-forget",
        "Forget this login",
        "Tools page: a login",
        (
            "Takes this login off the page and leaves its folder on disk; adding that folder again takes back its "
            "name. Refused, naming them, while a session runs on it or a team's, a built-in set's or the director's "
            "list or a team's schedule names it. Its ended sessions read nothing until the folder is added again."
        ),
    ),
    Help(
        "tools-settings",
        "Settings",
        "Tools page: a login",
        (
            "Opens this login's settings under it: its billing, a metered login's prices, the arguments added to "
            "every launch and to an unattended one, how long a permission prompt waits, and a model pin. Save writes "
            "only what you changed, each checked as the design's login rules say; an empty field clears it."
        ),
    ),
    Help(
        "briefs-new",
        "+ New brief",
        "Briefs page",
        (
            "Opens an empty brief of your own: a name, a kind and its text. Save keeps it as a Markdown file beside "
            "the org's flows, and the Flows page offers it to stages or audits of that kind only."
        ),
    ),
    Help(
        "briefs-delete",
        "Delete",
        "Briefs page",
        (
            "Removes this brief of your own. It is refused while a flow names the brief, and the refusal names the "
            "flow; change that flow first."
        ),
    ),
    Help(
        "flows-new",
        "+ New flow",
        "Flows page",
        (
            "Makes a flow of your own with one build stage that takes every new entry. Nothing is written until "
            "you press Save."
        ),
    ),
    Help(
        "flows-copy",
        "Copy",
        "Flows page",
        (
            "Makes a flow of your own from the one shown, which is how a built-in's stages are changed. A repo can "
            "set what a built-in's audits read, fix and measure in its .shiftlead.yml, with no copy. Nothing is "
            "written until you press Save."
        ),
    ),
    Help(
        "flows-delete",
        "Delete",
        "Flows page",
        (
            "Removes this flow of your own, on a second press. It is refused while a team runs the flow, and the "
            "refusal names the team."
        ),
    ),
    Help(
        "flows-save",
        "Save",
        "Flows page",
        (
            "Writes this flow to its file under the org's flows. It stays disabled while the check finds a "
            "problem, and a renamed stage takes its entries with it."
        ),
    ),
    Help(
        "tools-add-login",
        "+ Add login",
        "Tools page",
        (
            "Adds a login of this tool: a name, and a folder that is empty to make a new one beside the tool's own, "
            "or an existing folder to use. A new folder's tools shell opens for Sign in, but on a node you sign in "
            "inside it; the account is named when it signs in, or now. A metered login also takes prices and an amount "
            "to pause at; on a node, set the amount with keep back after sign-in."
        ),
    ),
    Help(
        "tools-credit",
        "remaining credit",
        "Tools page: an account",
        (
            "Opens the vendor's own page with this account's remaining credit. ShiftLead cannot read that balance; the "
            "spend beside it is what ShiftLead counted from this login's sessions, so use elsewhere is not in it."
        ),
    ),
    Help(
        "tools-shell-close",
        "Close and return to Tools",
        "Focus: a login's tools shell",
        (
            "Closes this shell and opens the Tools page. The line beside it says what to press, and changes once the "
            "login is signed in; closing before then leaves the login as it was, and Sign in opens a shell again."
        ),
    ),
    Help(
        "tools-add-found",
        "Add",
        "Tools page: a found row",
        (
            "Adds the tool's default home, found signed in here, as a login: it opens + Add login with the folder "
            "filled and the billing the tool's record reads chosen, which you may change; leave the name empty to have "
            "one suggested from who is signed in. It is never added unasked, since it may be a scratch copy."
        ),
    ),
    Help(
        "tools-keep-back",
        "keep back",
        "Tools page: an account",
        (
            "Holds back this much of the account's window for your own use: unattended sessions pause when the "
            "use reaches the hatched end. It takes what ao gate takes, a percent (30) or a percent per day "
            "(10/day), and a metered account an amount ($5, 20M tok); empty clears it. It is the account's, so "
            "every login on it shares it."
        ),
    ),
    Help(
        "tools-kept-clear",
        "Clear",
        "Tools page: Kept reserves",
        (
            "Removes the reserve kept on an account no login and no node is on: every window of it is emptied, as "
            "keep back emptied does, and the row goes on the next read. It is the account's, so it is removed for "
            "every host that shares the key; set one again with ao gate, or beside its gauge once a login is on it."
        ),
    ),
    Help(
        "tools-allow",
        "Allow",
        "Tools page: a tool's heading",
        (
            "Lets sessions run unattended on this tool without what the line says it lacks, on every host. Press it "
            "once you accept what that costs; until then none is started or restarted unattended on it. It moves and "
            "stops no session, and Withdraw undoes it."
        ),
    ),
    Help(
        "tools-withdraw",
        "Withdraw",
        "Tools page: a tool's heading",
        (
            "Takes back your Allow for this tool, on every host. Press it to have no more sessions started or "
            "restarted unattended on it. It stops no session already running, and Allow gives it again."
        ),
    ),
    Help(
        "inbox-more",
        "+n more",
        "Inbox: Answered for you and FYI",
        (
            "Draws the rest of this list. The newest ten are sent with the page, so it opens sooner; once drawn, the "
            "rest stay until you load the page again."
        ),
    ),
)

BY_KEY: dict[str, Help] = {h.key: h for h in HELP}

# §4.5a the ***i*** mark row: one mark per control group, and the group's controls in its order
GROUPS: dict[str, tuple[str, ...]] = {
    "team": (
        "start",
        "wind-down",
        "stop-now",
        "definition",
        "not-concluded",
        "forget-all",
        "fold",
        "plus",
        "forget",
        "resume",
        "close",
        "message",
        "who-for-what",
    ),
    # a switched team's card (§4.9d *Start and Wind down*, TD-2717): its own Start and Wind down, and neither
    # Stop now nor the *not concluded* line, since its card draws neither
    "team-mark": (
        "start-mark",
        "wind-down-mark",
        "definition",
        "forget-all",
        "fold",
        "plus",
        "forget",
        "resume",
        "close",
        "message",
        "who-for-what",
    ),
    "focus": ("wrap-up", "kill", "close", "message"),
    "exited": ("resume", "resume-form", "new-here", "forget", "restart"),
}
# where each group's *every control → Help* lands on the Help page
GROUP_SCREEN = {"team": "org", "team-mark": "org", "focus": "focus", "exited": "focus"}

# §4.5 screen 10: the Help page, by screen in the §4.5a table's order, each paragraph once
SCREENS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "org",
        "Sessions",
        (
            "start",
            "wind-down",
            "stop-now",
            "start-mark",
            "wind-down-mark",
            "fold",
            "definition",
            "not-concluded",
            "forget-all",
            "plus",
            "forget",
            "close",
            "message",
            "who-for-what",
            "switch-profile",
        ),
    ),
    (
        "focus",
        "Focus",
        (
            "wrap-up",
            "kill",
            "resume",
            "resume-form",
            "new-here",
            "side-panel",
            "prompts",
            "pinned-prompts",
            "pane-link",
            "pane-hyperlink",
            "pane-path",
            "disconnect-card",
            "soft-key-row",
            "strip",
            "watching-line",
            "input-bar",
            "sheet",
            "switcher",
            "pinch",
            "strip-swipe",
        ),
    ),
    ("new", "New session", ("saved-menu",)),
    (
        "inbox",
        "Inbox",
        (
            "promote",
            "promote-now",
            "promote-green",
            "promote-snooze",
            "work-start",
            "work-snooze",
            "work-dismiss",
            "ci-open",
            "ci-rerun",
            "ci-snooze",
            "disk-low-snooze",
            "prefs-accept",
            "prefs-discard",
            "memory-low-snooze",
            "room-wait-snooze",
            "left-behind-snooze",
            "killed-dismiss",
            "notice-offer",
            "notice-dismiss",
            "stuck-open",
            "board-answers",
            "board-go-with-it",
            "board-have-a-session-do-it",
            "restart",
            "idle-open",
            "held-mail",
            "cadence-failed",
            "held-missed",
            "inbox-more",
        ),
    ),
    ("repo", "Repo page", ("board", "live-divider")),
    (
        "queue",
        "Queue",
        (
            "up-next-number",
            "wait-column",
            "read-n",
            "card-start",
            "card-start-all",
            "card-item-start",
            "card-tell",
            "steps-done",
            "steps-start",
            "card-answers",
            "not-clear",
            "card-dots",
            "card-open-card",
            "card-how",
            "card-show-words",
            "live-mark",
            "row-done",
            "row-back-to-design",
            "queue-bar",
            "review-answer",
            "review-approve-all",
            "review-fix",
            "review-drop",
            "review-session",
            "review-priority",
            "review-sort-again",
            "review-try-again",
            "review-setup-personal",
            "review-earlier",
            "card-bar",
            "card-held",
            "card-gone",
        ),
    ),
    ("settings", "Settings", ("file-link", "telegram", "telegram-test")),
    ("spend", "Spend", ("usage-chip", "spend-view", "spend-picks", "spend-bar")),
    (
        "tools",
        "Tools",
        (
            "clear-pin",
            "tools-check",
            "tools-install",
            "tools-label",
            "tools-name-account",
            "tools-sign-in",
            "tools-login-shell",
            "tools-note",
            "tools-forget",
            "tools-settings",
            "briefs-new",
            "briefs-delete",
            "flows-new",
            "flows-copy",
            "flows-delete",
            "flows-save",
            "tools-add-login",
            "tools-credit",
            "tools-shell-close",
            "tools-add-found",
            "tools-keep-back",
            "tools-kept-clear",
            "tools-allow",
            "tools-withdraw",
        ),
    ),
    ("team-page", "Team page", ("schedule", "balance", "on-work")),
)


def first_sentence(key: str) -> str:
    """A control's `title` (§4.5a *The help text*): its paragraph's first sentence."""
    text = BY_KEY[key].text
    end = next(
        (i + 1 for i, c in enumerate(text) if c in ".!?" and (i + 1 == len(text) or text[i + 1] == " ")), len(text)
    )
    return text[:end]


HELPS_JS = "helps.js"


@functools.cache
def helps_js() -> bytes:
    """`helps.js` (§4.5 *Page loads*: *Each fixed text once a page*, TD-3298): every key's first sentence,
    written from the table once per process and served under `/static/` with a `?v=` hash of its text, as
    the static files are. It adds `AO.help(key)` to the `window.AO` that `app.js` makes, and one listener
    on the document that sets a `data-tip` element's `title` the first time it is hovered or focused,
    only where it has no `title` attribute — so a title the script has set wins."""
    table = json.dumps({h.key: first_sentence(h.key) for h in HELP}, ensure_ascii=False, separators=(",", ":"))
    return (
        "/* shiftlead: each help sentence once, by key (design §4.5 Page loads: Each fixed text once a page). "
        "Written from ui/help.py; do not edit. */\n"
        "(function () {\n"
        f"  const H = {table};\n"
        "  const AO = window.AO || (window.AO = {});\n"  # never assigned again where app.js made it
        '  AO.help = (key) => H[key] || "";\n'
        "  const tip = (ev) => {\n"
        '    const el = ev.target && ev.target.closest ? ev.target.closest("[data-tip]") : null;\n'
        '    if (el && !el.hasAttribute("title")) el.setAttribute("title", AO.help(el.dataset.tip));\n'
        "  };\n"
        '  document.addEventListener("pointerover", tip, true);\n'
        '  document.addEventListener("focusin", tip, true);\n'
        "})();\n"
    ).encode()

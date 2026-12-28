# A preset for a window of extra usage, or a checklist (2026-12-26)

**Status:** taken for TD-3537 on 2026-12-27, as the default of a question to Paul that lapsed with no answer. The answer
is a checklist, *Next time* below, and no preset; a word from Paul reopens it.

**Read** from `settings.yml`'s history in the home's directory, the transcripts of the two sessions that prepared the
window (`25decreset`, `td-3534`) and of a guardians-devenv session (`guards`), `ao gate`, `ao spend`, the suite slots'
usage log (`use.jsonl`, from 2026-12-23 09:49) and the sessions' unit. Times are local.

## The window

Anthropic doubled the account's usage from the weekly reset on 2026-12-22 at 17:00 until 2026-12-25 at 00:59, and gave
one more reset to press inside it. The plan was to press it at the limit, or shortly before it lapsed.

| when | the week, used |
|---|---|
| 12-22 17:29 | 1% |
| 12-23 08:06 | 16% |
| 12-24 09:04 | 45% |
| 12-24 22:47 | 72% |

So two hours before the end the limit had not been reached. By 12-26 at 15:06 the same week read 51%, which only the
second reset explains; the minute it was pressed is recorded nowhere here.

## What was set by hand

| what | from → to | when | where | put back by 12-26 18:00 |
|---|---|---|---|---|
| the machine: memory, cores | 30 → 42 GB, 16 → 24 | 12-22, up again at 12:20 | the hypervisor, a reboot | no |
| the usage gate's week reserve | 10 → 2 → 0 | 12-22 07:03, 13:56 | `ao gate` or the Tools page | to 5, 12-25 00:50 |
| the sessions' unit's `MemoryMax` | 16 → 28 GB | 12-22 17:36 | `systemctl set-property`, with sudo | no |
| suites at once | 2, the host's own → 3 | 12-22 17:40 | the Settings page | no |
| ao-grind: design, review, first and second read | 1 → 2 each | 12-22 20:26 | `ao team set` | no |
| gd-grind: design; first and second read | 1 → 2 → 3 → 5; 1 → 2 → 3 each | 12-24 22:01 to 22:46 | `ao team set` or its page | no |

gd-grind's build number went from 1 to 2 on 12-25 at 18:38, after the window.

## What each step cost

- **The presses were cheap**: two for the reserve and one to put it back, one for suites, one command for memory, one
  command for ao-grind's four numbers, five saves for gd-grind's.
- **Knowing the numbers was the work**, and they changed as the window ran:
  - the first advice, 5 builds at once for ao-grind, was wrong: two suite slots were the limit, not lanes;
  - the next, 4 builds, was withdrawn three minutes after it was given, when five suites queued and load passed 20;
    builds stayed at 3;
  - memory was advised at 32 GB and set to 28.
- **The time went elsewhere.** `25decreset` cost about $33 over 12-21 and 12-22, nearly all of it ordering the queues
  and taking Paul through 13 decisions. `td-3534` cost about $9, and also filed two defects.
- **Two things that failed were defects, not settings.** The reading scheduled for 17:15 was lost (TD-3573, fixed
  since). The suites' own number did not follow the raised memory, since it is read when the host agent starts
  (TD-3574, open).

## What held the window back

- **The test line.** From 12-23 09:49 to the end, a full suite waited a median of 3.6 minutes for a slot and one in ten
  waited over 15. In the day and a half after, the median was none and one in ten waited over 4.5
  (12-25 01:00 to 12-26 13:00).
- **`/tmp` filling up.** Starts were held on the whole machine from 22:42 to 22:53 on 12-24.
- **Design work spent the most for the least test time**, though not for none: a docs-only check takes a slot too, and
  those were 352 of the 1,085 runs logged in the window and 14% of their run time, full suites 69%. The usage climbed
  fastest, 27 points in the last 14 hours read, on 12-24, the day guardians-devenv's designs ran beside ao-grind's work
  and that team spent the most of any (about $865). Its sizes went up only for the last three hours.

## The three choices

**A preset: not recommended.** It would hold a named set of numbers, apply them at once and put the old ones back at
an end time.

- *What it adds*: a new block in the settings; a copy of the old values; a rule for a number changed by hand while it
  is on, which happened here; an expiry on the tick; its controls, command, help and tests; and its upkeep with every
  change to how teams are sized.
- *What it cannot reach*: the machine's size and the unit's memory, which need the hypervisor and sudo.
- *What it would have done here*: saved about ten presses, and applied build and memory numbers that turned out wrong.
- *How often*: this is the first window with a fixed start and end in this repo's records, which begin in September
  2026. The two resets of [2026-11-11](2026-11-11-fable-reset-plan.md) were pressed at a time of Paul's choosing.
- Settings that expire by themselves were already dropped, on Paul's scope answer of 2026-09-25 (TD-026).

The reserve alone is changed often, 21 times between 2026-11-13 and 2026-12-25. That is one field and one press, which
a preset would not shorten.

**Nothing: not recommended.** What was learned, above all that tests and not lanes are the limit, would be worked out
again, and so would the list of what to put back.

**A short checklist: recommended.** It costs nothing until it is used.

## Next time

Every step here is Paul's to press: a session reads and advises, and is refused the settings.

**The day before**

1. Clear what waits on you, and put designs that are ready high in more than one repo's queue.
2. Write down every number as it stands, before changing any:
   - the machine's memory and cores, if you mean to change them;
   - the sessions' memory limit: `systemctl show shiftlead-tmux.service -p MemoryMax` (in bytes);
   - suites at once, and whether you set it or it is the host's own: `ao doctor suites`;
   - the week's reserve: `ao gate`;
   - each team's sessions at once, stage by stage: `ao team show <team>`.
3. For a bigger machine, resize it now: it needs a reboot, which ends every session.
4. Read `ao doctor suites` again: how many at once, what that number came from, and how many wait. If memory sets the
   number, raise it: `sudo systemctl set-property shiftlead-tmux.service MemoryMax=<size>`, leaving the machine several
   GB. Then set **suites at once** on the Settings page: until TD-3574 is done the host's own number does not follow.
5. Check that `/tmp` has room, in space and in files: `df -h /tmp; df -i /tmp`.

**When it opens**

6. `ao gate <account> week=0`.
7. Raise design and the read stages first, in each team with designs ready:
   `ao team set <team> --at-once design=2 --at-once first-read=2 --at-once second-read=2`.
8. Raise builds by one only when `ao doctor suites` has shown one or none waiting several times in a row.

**Halfway, and again with a quarter left**

9. Compare `ao gate`'s percent with the share of the window gone. If it is behind, raise design and reads again.

**At the end**

10. Press a gifted reset at the limit, or before it lapses.
11. Put back every number written down in step 2, but for any you decide to keep, in this order:
    - the reserve: `ao gate <account> week=<old>`;
    - each team's sessions at once: `ao team set <team> --at-once <stage>=<old>`, or `<stage>=none` where the stage had
      no number;
    - suites at once, on the Settings page; empty the field if it was the host's own;
    - the memory limit, last: `sudo systemctl set-property shiftlead-tmux.service MemoryMax=<old>`. First see that the
      sessions use well under it (`systemctl show shiftlead-tmux.service -p MemoryCurrent`): the kernel ends processes
      in a unit that is over its limit;
    - the machine's size, at a reboot you choose.

Correct this list in place when it is next used.

## What would reopen this

Three windows with a fixed start and end inside six months, or one where a step on this list was missed and cost part
of the window. If test runs stop being the limit (TD-3574, or test files run in parallel), the order here is wrong:
steps 4, 7 and 8 rest on it.

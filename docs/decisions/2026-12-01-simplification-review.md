# Simplification review, 2026-12-01

Status: **for discussion**. Nothing here changes the design; TD-2578 to TD-2583 are filed from it, and Paul agreed its
recommendations on 2026-12-01 (a host at its limit holds a start back: TD-2512). Eight read-only reviewers read main at
`75b7091ea` by subsystem, two tried to refute the main claims, and two Fable reviewers re-judged the result. Their
files name this home's own set-up, so they are kept on the machine and not in this public repo; what they concluded is here.

Periods (Paul, 2026-12-01: the teams were largely idle while tools and flows were built). 10-05 to 11-01 is the first
shape at load; 11-03 to 11-28 shiftlead's own team busy and the others near idle; from 11-29 the second shape, under
three days, inside the incident, never at load. Counts from the last period are not used as evidence below.

## The answer

The tools, flows and team design is **not** needlessly complicated in itself. It is two shapes at once (about 15.5k
first-shape src lines, about 140 marker branches), plus four heavy satellites: the job engine beside the entry engine, a
question kept as PR, gate and board item, node refusals that never clear, and re-keying on rename. The slowness is one
fact worked out again per item, plus a push that builds every record; both grow with load and with history.

## A. Runtime: two changes, not ten patches

Designed in TD-2578. The ledger index below is built (TD-2576).

- **S1. One owner of the state branch per origin**, holding records by blob sha. Today each read is an `ls-remote` and a
  `git show` per file, closed records (kept 30 days) included, 8 to 10 times a repo pass; with teams started this
  dominates, about a minute a repo a pass at an assumed 30 closes a day. **The write's lease is the tip the read came
  from, with no retry inside `write`**: today `write` re-reads the tip, so a stale snapshot would overwrite silently.
  The lock is not held across a session create.
- **S2. A push builds only records marked changed** (by `_save`); the tick's push builds all. Built per record at about
  0.4 ms, 300 records and 5 to 15 hooks a second (an estimate) is 0.7 to 2 s of loop per second. Derived words up to 2 s
  late. TD-2510 is **not** closable: its Fix becomes this plus a clock that forgets exited records.
- **Ledger index once per pass** (`ledger_on`, 108 parses, about 32 s). Small and behaviour-free. Skipping teams that
  are not started is not the fix: it saves nothing once they are.
- **A thread-pool deadlock class.** `stage_make.offer` holds the store lock across a create (up to 480 s) while each
  waiting `ao stage end` holds a `to_thread` worker (20 here); once 20 wait, the create cannot run. Fits TD-2490;
  that it was that incident is not proven.

Beside them: the smoke's *slow* split (TD-2513; slow only after every other check ran, holds auto, no "go forward
again"); `_cache_restart` returns False when `_first_shape_off` (three finished stage sessions restarted 11-29, in the
journal; TD-2580); what a node may forward to the home becomes a closed list (TD-2581, beside TD-2537; read, not tried);
records waiting `merging` have their PR read by number, so a merge is not recorded as refused (TD-2579); a node refusal is a
back-off per (team, model) in memory (TD-2582); `flow_save.running` reads settings teams (TD-2583); TD-2509's resend is retry amplification.
Low: gone-peer alarms, false no-lane marks, Queue fingerprint (needs a narrow key and a floor).

#5106 and #5107 merged on 12-01; re-judge #5106 and the ten-minute quiet after a profile **with teams started**.

## B. TD-2056

TD-2073 is met in substance (ledgerboard TD-205, #493 to #531). 20 or more sessions, not 12: every part is a held path.
Parts, in order: test home defaults to switched (578 of 615 test files run the old shape); switch-over code out and a bare
home starts switched; rule 14 out, host cap kept; rules 8, 9, 6, 2, 7; rules 10 to 12 and reader chain, with AGENTS.md and
`skill.md`; lanes, no-lane, Team shape; members, Apply, sizes; rules 1 and 5; stored fields; TD-2056 itself, last, blocked
by the rest. Then profile to login as its own entry. Tick parts go one at a time.
`_team_stop_times`, rule 4 and `_stuck_order`'s held branch stay.

TD-2056 must not become pickable whole: re-gate it or split it before TD-2073 is archived. That archive also releases
TD-1573 (overtaken), TD-2074 and TD-2336. Four `until 2026-12-04` checks of dead code are open.

**Host cap:** `_evict_for_room` is called at a start, but it only closes an extra seat and never refuses, so nothing
bounds live sessions on a host under the new flows, while §4.9d says `scale.live` holds (TD-2511, 2512, 2515 wait on Paul).

## C. Process

- Withdrawn: "files faster than it closes". Closes were 96% of filings over the four busy weeks.
- Scope the audits now: diff since the previous base, count merges that are not docs-only, amend TD-2531 (filed in open PR #5081, TD-2522's design).
- The per-PR test audit ended at the cut-over. Whole life: 8 of 214 closed entries changed `src`; docs audit 32 of 93.
  Regression catches were never measured.
- `tests/ledgerboard` (125,782 lines) can go if the test itself checks the header hash and ADR 2026-10-12 is amended.
- Docs-only heads do not inherit a precheck. `test-docs` lacks `test_left_behind` and `test_person_text`.

## D. Paul's to rule

1. Split TD-2056 as B and start it.
2. A host-wide session bound that refuses, before teams start at scale.
3. Rules 1 and 5: a stage is told it is over a context bound and refused the restart. What bounds it?
4. Drop the grinder to builder rewrite, keep a label (reverses 11-21).
5. Cadence coverage rule: no board item for an entry (Paul's first wording, TD-1954). Changes agent-cadence, ledgerboard.
6. Home lands dated lifts and board-only sweeps: 3 to 5% of throughput, so a small gain (reverses TD-1854, TD-2165).

After three weeks with at least four teams started, with TD-2078: mail bounds, control graph, team move, operational
waits, jobs into the entry engine, `most` and reserves. Run recording stays: it is the instrument.

## Leave alone

Identity checks on acts and reports; login list and reserves; usage gate; offer-again; sizes; stop time; audits apart
from entries; org.yml shrinks and does not end; the director design; the pass in a child process (moves the cost).

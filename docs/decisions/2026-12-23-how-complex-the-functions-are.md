# How complex the functions are, and how fast more arrive (2026-12-23)

**Status:** a measurement, for TD-3449. TD-3720 reads the same figures again.

**The answer.** 468 functions in `src` are over a complexity of 10. In 30 days 124 passed it and 10 left. So a limit that
came down in steps from 40 would reach 10 with more functions over it than there are now.

**How it was counted.** `complexity.py`, beside this file, runs ruff's `C901` over two exported trees: main at
71897fa1f (2026-11-23) and at 726c1b530 (2026-12-23), vendored code left out. Ruff counts a nested function into the one
that holds it, and also by itself. It counts each `if`, `elif`, loop, `except`,
a `try`'s `else` and `case` (not a last `case _`), but no comprehension, ternary, `and` or `or` (tried on ruff 0.16.6),
so a function that leans on those is harder to follow than its figure says.

| over | `src`, 23 Nov | `src`, 23 Dec | new functions | grown past it | gone or lowered | `tests`, 23 Dec |
|---|---|---|---|---|---|---|
| 40 | 14 | 21 | 0 | 7 | 0 | 0 |
| 25 | 39 | 49 | 3 | 7 | 0 | 2 |
| 15 | 151 | 197 | 27 | 20 | 1 | 6 |
| 10 | 354 | 468 | 91 | 33 | 10 | 19 |

Of the 362 functions of both trees that were over 10 and are still there, 129 grew, 18 fell and 215 stayed.

**The pages' JavaScript**, by ESLint 10.17.0's `complexity`, vendored files left out: 166 functions over 10 (152 of them
in `app.js`), 67 over 15, 26 over 25, 8 over 40. One handler, of every press on a page, is at 456.

**Is a function between 11 and 15 clear as it stands?** `src` has 225 outside `ui/app.py` and `agent_tick.py`, half of them
53 lines or shorter. Twenty were drawn by chance and read:

- **A cut would help 11.** Six do one thing to each item of a loop or a set of keys, and the item's part would stand by
  itself: `_heal_carries`, `_seats_to_home`, `permissions`, `_person_change`, `_Places.__init__`, `_seat_move`. Five do
  two or three jobs in a row: `measured`, `logins.join`, `rpc_pr_wait`, `_ledger_road`, `_identify`.
- **9 are clearest whole.** Four are a list of refusals or steps, each ending the function: `Gate.judge`, `_sit_out`,
  `_offer`, `_sync_merge_in`. Three are held together by the order of their cases or steps: `keep_live_ref`,
  `link_copies`, `logins.add`. `_touch` is one walk, and `_account_on` four short sources of one answer.

So the functions just over 10 are not nearly all clear, and not nearly all at fault. By this sample about 100 of the 225
would carry an excuse. It is one reader's judgement of twenty.

**The marks were tried** on a copy of main's tree: a comment on each of the 487 functions, the rule on at 10. The linter
passed, `ruff format --check` found nothing to change, and `RUF100` reported a mark on a function under the limit. Two of
the 487 lines already held a comment.

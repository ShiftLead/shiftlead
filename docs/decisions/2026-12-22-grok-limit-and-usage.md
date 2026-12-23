# What Grok Build says of its plan's limit and usage (TD-3520)

**Read** on kmaster on 2026-12-22 and 23 (local), from what the tool itself had written on this machine's three Grok
homes (`~/.grok`, `grok-reader`, `grok-conformance`: `logs/unified.jsonl`, `sessions/*/updates.jsonl`), a fact-check
seat's run log of 2026-11-28, the installed 1.0.116's guide, and the tool's public source
(`github.com/xai-org/grok-build` at `2bdd1d6`, the commit of 1.0.77). The design it backs is §4.3 *The third adapter:
Grok Build*, *No `limited` yet* and *The plan's usage*.

## The plan's limit is HTTP 402, not `rate_limit`

The limit was met on 2026-11-21 (`~/.grok`), and on 2026-11-28 by the fact-check seat on `grok-reader` and again on
`~/.grok`, always in these words:

    {"ts":"2026-11-29T02:36:21.839Z","ver":"1.0.77","lvl":"error","msg":"shell.turn.inference_failed","ctx":{"kind":"api",
     "status_code":402,"is_retryable":false,"message":"API error (status 402 Payment Required): Grok Build usage balance exhausted"}}

The tool does not retry it. The seat's billing replies (`grok-reader`) trail it: after the 402 at
02:36:21.839Z, `creditUsagePercent` read 99.0 at 02:36:23.690 and at 02:36:39.714, and 100.0 first at 02:37:10.145, 48
seconds on, and at every reply after.

A throttle is another status and is retried, up to 15 times (`~/.grok`, 2026-12-22, 1.0.116):

    API error (status 429 Too Many Requests): Some resource has been exhausted: You are sending requests too quickly.
    Please slow down, or upgrade to a Grok subscription for higher limits: https://grok.com/supergrok

In the source, `stop_failure_error_type` maps 401 to `authentication_failed`, 429, 503 and 529 to `rate_limit`, and
**any other 4xx to `invalid_request`**. So the plan's limit reaches a `StopFailure` hook as `invalid_request`. No hook
payload of a 402 is kept: the hook logs failures only since TD-2965 (2026-12-15), and none has come since. The
captured 400 (`hooks-stop-failure.jsonl`) shows the form: `errorDetails` is the same `API error (status …): …` text.

The tool's own test for its limit dialog, `is_credit_limit_error`: a 402 whatever its text, or a 403 whose text holds
*run out of credits*; and apart from it, a free plan's allowance, `subscription:free-usage-exhausted` in a 429's text.

## The dialog over the composer

After a 402 the interactive tool draws a question over its composer. The seat's pane (97 by 20) as its run log draws it:

     ┃  You hit your weekly limit.
     ┃
     ┃
     ┃
     ┃  ↑/↓ navigate · y copy                                                       Enter:submit
     ┃
     Tab:next answer  │  Esc:scrollback  │  Shift+x:dismiss

Its rows, cut off in so short a pane, are in the source: *Upgrade tier*, *Buy more credits*, *Try Again*. Later in the
same log an Enter had reached it and taken the first, *Can't open links without a display. Open this URL manually:
https://grok.com/supergrok?referrer=grok-build*, the dialog still up. The log does not say who pressed it. The other
headings in the source are *You've hit your spending cap.*, *You've hit the credit limit for your plan.* and, on a free
plan, *You hit your free usage limit.* The guide (`03-keyboard-shortcuts.md`) says of `Shift+X`: *Dismiss the question
(the agent continues without an answer)*.

## The plan's usage

- `grok usage --json` prints none here and exits 1 (1.0.92 and 1.0.116). It works on what the guide calls the daemon
  route. The guide names no setting that chooses the route.
- The tool reads the plan's usage by an extension method of its own agent protocol, `x.ai/billing`, before the footer's
  *Weekly limit left: 1%*, at every prompt and for `/usage`. `grok agent stdio` serves the same methods with no session.
  Asked on a signed-out home, it answered in 0.2 seconds, the process gone at 0.4:

      → {"method":"initialize","params":{"protocolVersion":1,"clientCapabilities":{}}}
      → {"method":"_x.ai/billing","params":{}}
      ← {"error":{"code":-32000,"message":"Authentication required","data":"Authentication required to fetch billing data"}}

  The same call as `x.ai/billing`, without the underscore the protocol puts before an extension, is *Method not found*.
  **It has not been asked on a signed-in home**: none here is one a design may use.
- What it answers there is known from the tool's log, which writes each reply but its history:

      {"config":{"creditUsagePercent":99.0,"currentPeriod":{"type":"USAGE_PERIOD_TYPE_WEEKLY",
       "start":"2026-11-24T02:28:08.085+00:00","end":"2026-12-01T02:28:08.085+00:00"},"prepaidBalance":{"val":0},
       "isUnifiedBillingUser":true,"historyLen":0},"subscriptionTier":"SuperGrok"}

  Over that week it rose with use: 51 on 26 November, 73 on the 28th at 18:00Z, 99 at 02:32Z and 100 at 02:37Z.
- **Bought credits.** No reply here holds any: `prepaidBalance` is 0 in every one, and `onDemandCap` and `onDemandUsed`, in
  two of 11 November, are 0 as well. What the design says of them is from the source (`xai-grok-pager`,
  `views/credit_bar.rs`): *Credits are only drawn down at 100% usage*, and for the older pay-as-you-go plan the tool warns
  on the dollars left in the cap once the included allowance is spent. The balance is held in signed cents.
- On 2026-12-21 `~/.grok` read 100 with `subscriptionTier` `Free`, so the SuperGrok plan had ended by then.

## A side effect of the reading, seen

`grok-reader`'s sign-in was from 28 November. The first call made the tool renew it, xAI refused (`invalid_grant`,
*Invalid or unknown refresh token*), and the tool emptied the home's `auth.json` to `{}`. The sign-in was already dead,
but until then the file said nothing of it. `grok-conformance` has held the same `{}` since 21 November, and
`credentials_ok`, which asks only that the file exists, reads both as signed in.

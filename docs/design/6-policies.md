## 6. Policies (the tdgrind supervisor, generalized)

Each runs on the host agent's tick, per repo, only for sessions whose record says
`unattended: true` (set at start by New session's Role pick, or flipped later by the mode toggle —
on the Focus header, and in a card's *more*; interactive sessions are exempt from gates). Mode is a
field on the session record, never re-derived from the brief or the name, and a flip takes effect
on the next tick without restarting the session. The brief file is required only when a *policy*
starts a worker; a session flipped to unattended keeps whatever it was doing. Policies key on
`unattended`, `supervised` (*Keeping a team running*, below) and the session's schedule, never on
its role preset or its grants (§4.8, §9 invariant 9): a manager session left running past the
window is wrapped up like any worker, and a plain session with a stop time is stopped like any
worker. What a policy starts for a team comes from the team: for one not switched over, a replay of the
launch records its start made from its definition (§4.9; *Keeping a team running* and *Schedule*, below);
for a switched one, a fresh session for a stage or an audit of its flow (§4.9c), or for a job or a built-in
seat of its repo's (§4.9d). When the clock starts a team is the team's schedule, in `settings.yml` (§5
`teams.<team>.schedule`). Not every start is a team's: a session a person gave a start time starts from its own
launch record (*Start time*, below); until the cut-over (§4.9e), one a person started by hand with
`ao new --supervised` is restarted from its own too (*Keeping a team running*); and the org's director seat,
written from `org.yml`'s `director:` (§4.9b, §4.9d), is filled by rule 3 of *Keeping a team running*. A policy
is agent code and needs no grant; a session doing the same work does.

- **Stop time** (`run_until`): a session may carry the instant it must stop, set at start
  (`ao new --unattended --until 06:00 | +8h | <ISO>`) or after it (`ao until <session> <when>`,
  `--clear`; the Focus header's **stops** note, §4.5a), shown by `ao status -v` as *stops 06:00* in
  the reader's own local time (a session of an adapter whose start hooks core runs, whose brief is not in yet at the instant, is stopped at once, §4.3 *The repo's start hooks*). At the instant, the host agent sends the wrap-up prompt **once** and
  then kills the session when it settles or ten minutes later, whichever comes first — the same two
  steps, and the same words, as `ao team stop`. A record with no agent (§4.3, a shell or a command
  run) is killed at the instant, with no prompt typed. The wording travels on the record, since
  `sessionorc` must not know what a brief is. A session sitting on a permission or a question at
  its stop time is stopped without being asked: typing at it would answer the dialog rather than
  reach the composer (which is why `send` refuses too), and nobody is coming to answer it. This is
  the general form the rest of this section's schedules reduce to: the run window (*not built*, below)
  would set a stop time rather than be a second mechanism. Setting one on an interactive session is refused rather
  than stored: policies leave those alone (§4.2). The card and the Focus header show it, and the
  New session form takes one (§4.5a). Window overrides with an expiry and calendar-shaped schedules
  were dropped on the person's scope answer of 2026-09-25; the start rules by the clock are *Start
  time* and *Schedule*, below.
- **Start time** (`start_at`): the stop time's twin. `ao new --unattended --at 20:00 | +2h | <ISO>`
  (and the New session form's **At** field, §4.5a) creates the **record now** — the name taken
  under §4.1's rule, the worktree made, the launch record written (`launch/<id>.json`, the same one
  a restart replays, *Keeping a team running*) — in the state **`scheduled`**: no pane, no run log
  yet, the directory's agent slot held from this moment (§9 invariant 2: a second session there is
  refused as if it were live), and `supervised` as any supervised create. At the instant, once its
  account has room (*A start waits for its account*, below), the home's
  tick creates the session from the launch record (`restarts: [{why: start}]`, under
  `RESTART_CEILING` as any replay is, a failed create counted and shown), and the record goes on as
  any session's; a `scheduled` record on a node whose link is down waits and is looked at again on
  the next tick, as a restart does. Before the instant, `ao at <session> <when>` moves it,
  `ao at <session> now` starts it at once, and **Cancel** (§4.5a; `ao close` on a scheduled record)
  forgets the record — nothing ran, so there is nothing to keep — and frees the slot; **Kill** on a
  scheduled record is the same Cancel (so `ao team stop --now` stops a member not yet started), and
  **Switch to interactive** is refused until it runs, since the start is a policy's act. `--at`
  with `--until` gives a stop time after the start, parsed together and refused when the stop is
  not after the start. **Refused**: `--at` without `--unattended` (a start nobody is at the keyboard
  for is unattended by definition; §9 invariant 5 keeps a policy's act off an interactive session),
  an instant in the past (say `now`), and a start time on a live session (`ao at` is for
  `scheduled` records). It is the per-session form of *Schedule*, below: a person's press with a
  clock on it, replayed from a launch record, never a definition re-read. The card and the Focus
  header show it as the **starts** note (§4.5a), `ao status -v` prints *starts 20:00* by the same
  formatter as *stops*, and the New session form takes it. In the agent: the record carries
  `start_at` (home-owned, as `run_until` is) and ranks between idle and exited; `create` with
  `start_at` writes it, and the tick's replay passes `start_of`, naming the record it starts, so the
  create supersedes it in place — its mail moved to the session — rather than refusing it as the
  live holder of its name and slot. The usage gate and the stop time pass a scheduled record by: it
  has nothing running to pause or stop, and what they mean for its start is *A start waits for its account*'s,
  below. Starting a scheduled record supersedes it and takes its
  mailbox, so `start_of` is an act on that record: a person's, or one of its controllers' — as
  `keep_mail` is (§4.9b, §9 invariant 11); the tick's own start carries no caller. At the restart
  ceiling the record is a person's: a person's new time (`ao at`) spends the ceiling and the failed
  starts' count, while a controller's is refused, naming the ceiling, and below it moves the time
  and leaves the count.
  **A start waits for its account** (TD-3592; *designed, not built*, TD-3810: until it lands a start comes at its
  instant whatever the account's usage). A start whose instant has come is not made while the account it would run
  on has no room: the record stays `scheduled`, holding its name and its
  directory's slot, and the tick makes the start on the first pass that finds room, with no press. A start time is often
  set for after a usage reset, and one that came too soon would spend its brief on a turn the cap refuses, which nothing
  sends again.
  - **No room** is either of two readings, the first that holds: **the tool's own limit**, a window of the account's
    reading at 100% or more whose reset has not passed (`cap_window`, what marks a live session `limited`, §4.2; never
    on a metered profile, whose amount is no cap); or **the person's line**, a window over its line (`_profile_over`,
    as every policy reads it, a projection counting as it does at the gate,
    *Usage gate*, below). Both read the account's reading as the gate does, a profile's own copy or its account's. So these
    hold no start: no reading at all, a tool that gives none, a window whose reset has passed (its number
    is then unknown until it is read again). **How old a reading may be is the line's rule alone**: one past `usage.max_age`
    with no rate to project by holds nothing at the person's line, while the tool's own limit has no age test, so a window
    last read at 100% holds the start however old the reading, until its reset passes or a newer reading shows room. A window
    at 100% whose reset is **not known** holds it too, as it marks a live session `limited`. A record
    with no agent (a shell, a command run) has no account and starts at its instant. The home's own
    starts and a person's Restart are held at the same two readings, each in its own way; a person's New session, `ao new`
    and Resume are not (*Keeping a team running*, *No start into a full account*, below).
  - **How long.** As long as there is no room, with no bound of its own: a window past its reset holds nothing, so a
    wait with a known reset ends there at the latest unless another window is full. The wait writes no `restarts`
    entry and counts toward no ceiling. At 100% with no reset known it lasts until a newer reading shows room; if none
    comes, until a person acts, and the card says *no reset known*. A `scheduled` record is one whose account its own
    host's usage poll asks for (§4.4 *Usage*), so that host's reading stays fresh with no other session on the account.
  - **The account is read where the session would run**, since that host holds the login: a profile of one name may be
    another login at the home, and a node's own answer from the endpoint stays at the node (§4.4 *Usage*). For its own
    record the home reads itself. For a node's it asks the node, while the start is due and at `set_start`,
    over the link method `start_room {id}` (§4.4a), and the node answers from its own readings and its copy of the
    settings, by the same function: `{held: null}`, or `held` with the mark's fields. The home still decides and makes the
    start, and it alone writes `start_held`. So a node's start is held by what would mark or pause the session there a
    moment later. **The tick never waits on that answer**, since it takes each record in turn and a silent node would hold up
    every later one. A pass that finds the start due and no ask of that record's out sends one beside the tick and goes on;
    the first pass after the answer comes uses it, once, for that record alone, behind the checks that come before the
    account (*The order on a due start*, below), and where the start is still not made the next ask goes out. So a node's
    start comes a tick or two after its instant. An answer for a record that has since gone, or been given another start
    time, is dropped. A node that does not answer within `START_ROOM_WAIT` (10 s), or answers with something else, is read
    as its link being down: no start is made, the mark stays as it was, nothing is counted, and the next pass asks again.
    `set_start`, a call whose caller waits on its reply, does wait for the answer, for no longer than that. A node too old
    to have the method holds nothing, and its start is made once it has said so.
  - **On the one login it was given.** A timed start is a person's or a session's own create, which names one login and
    carries no list (§4.9e), so there is no later login to try: it waits for that one.
  - **`start_held`** is the record's mark while it waits, home-owned as `start_at` is: `{why, since, …}`, `why` being `cap`,
    `line` or `stopped` (below), and for the first two the gate mark's own fields (`profile`, `account`, `label`, `pct`,
    `line`, `next`, `resets`, `projected`, `read_at`, as *Usage gate* gives them; a cap's `line` is 100 and
    its `next` its `resets`). The tick writes it on the pass that finds no room, rewrites it when what it says changes,
    a projection's by a whole point as the gate's is, and clears it when there is room or the start is no longer due.
    `state` stays `scheduled` in every payload, and `start_at` stays the time that was set. The person is sent nothing:
    the wait ends by itself, and the card, Focus and `ao status -v` say it (§4.5a **starts** note).
  - **`ao at <session> now` and Start now wait too.** They make the start due at once and pass no account over: the cap would
    refuse the brief, and the gate would pause what the press started, as it would a person's Restart, which is refused
    over the line for that (rule 2 *A person's restart*). `set_start` reads the account itself for a start then due, so its
    answer carries the mark and says the wait; where a node cannot be asked, the time is taken and the tick reads it later. On a start already due `now` leaves `start_at` as it is. To go sooner the person keeps back
    less (`ao gate`, the Tools page), where the line is what holds it; a new time (`ao at`) clears the mark with the due.
    A new time is refused when the record's stop time is not after it, as at any `ao at`, so where the stop time is in the
    way it is changed first: with `ao until`, or, where it is the team's and still ahead, with `ao team until`, since the
    tick gives a team's instant that is ahead back to the record.
  - **Its stop time can pass while it waits.** Then the start is not made, since the session would be asked to
    wrap up on its first tick: `why` is `stopped`, whatever the account reads, and one `system` note tells the person,
    *<name> was not started: its stop time <time> passed while it waited for <account>*. The same holds for a start that
    comes due past its stop time by any other road (a node's link down over both), its note then ending at *passed first*.
    The record stays, a person's to end: a new stop time, or none (`ao until`, the **stops** note), and the start is
    made on the next tick with room; or Cancel. The start is made with the record's `run_until` and `wrapup_prompt`, the two
    fields `set_stop` writes, not the launch record's, so a stop time set while it was `scheduled` is the one it runs under,
    and at it the session is asked to wrap up, in the words that came with it (*Stop time*, above), though it was
    scheduled with no stop time and so with no such words.
  - **A team's stop time holds a start only while it is ahead.** A `scheduled` record with the team's badge takes the team's
    instant (*Team stop time*, below), at its create or on a tick, only while that instant is ahead and after the
    record's `start_at`. So a start that waits past the instant it took is `stopped` as by its own stop time, and
    the passed instant is never written back: the person's `ao until` on the record, a time or none, stands, and the
    start is made with room, the team's stop being spent as it is for any session created after it. `ao team until`
    releases it too: a Clear takes the instant back from the record that carries it, and a later one replaces it. A
    start set for after the team's instant is not stopped by it, and an instant moved to one not after the `start_at` of
    a record that carries it leaves that record none. A record on a node whose link was down from before the
    instant was set until it passed never took it, and starts when the link is back.
  - **The order on a due start**: its host's link, the ceiling, the stop time, the account, then the tmux
    server and the adapter (`_start_refused`), then the replay. The account alone is read at the record's host; the rest
    are the home's readings, for a node's record as for its own.
- **Keeping a team running**: rules that lived in the manager's brief, applied by a model every
  round, are policies of the host agent's tick; the manager preset is silent on them. **Scope: a
  session is *supervised* when its record says `unattended: true` and `supervised: true`.**
  `supervised` is a home-owned intent field (§4.4a), set by `ao team start` on **every session it
  creates — the manager, the seats and the members alike**, one member started from the form among them
  (§4.9 *A member started from the form*) — by `ao new --supervised`, by any start given a time (`ao new --unattended
  --at`, the New session form's **At** field: *Start time*, above), **and by the home on every session and seat
  record it makes itself**: a stage's, an audit's and a job's session (§4.9c *The home acts only where no session
  will*), the three built-in seats' records, the director's (§4.9d *How each one runs*) and the sorter's (§4.9f *The
  sorting*). Nothing else sets it: the New session form offers no tick for it (not built), so a session a person starts
  there on no member line and with no time is not supervised. From `ao team start` or `--supervised` it says
  *someone chose to keep this session running*, which is the whole of what the rules act on; on a timed start it is
  there because the tick starts the session by a replay of its launch record, and it stays once the session runs, so
  that session is read as any other so marked. **On a session the home
  made for a stage, an audit or a job it asks the tick for no restart under rules 1 to 5**: the tick neither restarts nor nudges one
  under them (§4.9e *What decides which shape runs*). The mark does three other things there. **It gets the session's
  permission prompt a seat to answer it**: a pending prompt fills the director, or the repo's prompts seat where the
  org has no director, only where its session is `supervised` and `unattended` (rule 3; §4.9b *The director seat*,
  §4.9d *How each one runs*). It keeps the session's launch record, which a move down its login list replays (§4.9e
  *A session moves down the list*) and so does a person's **Restart**, which such a session still takes as any
  supervised one that is no seat does (rule 2 *A person's restart*). And it says the session is no person's own
  (`by_person`, §4.10). **It is cleared by
  nothing but Forget**: it is inert while the session is interactive (below) and live again when a
  person hands it back, and every Resume carries it as it carries `controllers` — the one-press
  Resume starts an attended session, where it is inert until a person flips the mode; *Resume with
  changes…* carries it with *Unattended*. So a manager that crashes is restarted as a member is
  (rule 1), and a manager that ends a wind-down with `ao close` on itself (§4.9a) has closed, not
  crashed. Nothing keys on a role, a team badge or a controller (§9 invariant 9): a
  `manager: person` team's members are supervised exactly as a manager's are. An interactive
  session is never supervised (§9 invariant 5: **Take over** on Focus takes a member out of these
  rules on the next tick, and **Hand back** returns it); a suspended record never is (§4.8a).
  **A restart is not a start.** The rules here start nothing *new*. What does is the home's stage pass, for a
  switched team: it starts a stage's, an audit's and a job's session and writes the built-in seats' records, only
  while a team of the repo is started (§4.9c *The home acts only where no session will*, §4.9d *When it runs*,
  *When they run*; the sorter's record it writes whether or not any team is started, §4.9d) — the person's standing
  word, given by a Start or a schedule — and it writes the director's record wherever `org.yml` has a `director:`. Under
  the first shape the host agent starts nothing new by itself, and what it starts again without a press at the time is a
  person's standing word — a schedule, or rule 8's `on_work: start`, which starts the team, or one member of a team that
  runs on, or a team's `max` (§4.9 *Scaling with the work*, TD-1529), which fills an **extra** a Start (`ao team start`,
  Apply's *starts*) already wrote held under a `max` not written `off`, as a Start writes a manager on call; a schedule
  is a person's to turn on and is off by default, and a `max` is on by default only for a team defined after td-max
  lands (§4.9 *On by default*). A restart re-creates a session the person or `ao team start` already chose to run, or
  fills a seat whose record the home wrote — same name, directory, worktree, profile, brief, lane,
  role, badges and `controllers` — and supersedes its record in place (§4.1), so a restart
  puts nothing on the Sessions page that was not there before it; what the home puts there itself is the stage
  pass's, above. It replays the session's **launch record**: at every
  create whose record carries `supervised` — attended or not, so a *Resume with changes…* that
  leaves *Unattended* off still writes one and a later Hand back replays the person's latest
  choices — the host agent writes `launch/<id>.json` under its home — the adapter, the profile, the
  prompt as handed (placeholders filled) and the files and texts it was made from (`prompt_from`,
  rule 7), the lane and the fields above — and a restart is that record handed to `create` again,
  its prompt filled afresh from `prompt_from`, never the definition re-read (the restart is `sessionorc`'s own code, which does not
  read `org.yml`, §5 *Who reads them*). **So a definition's later edit reaches a launch record only by a person's
  Apply** (§4.9c *What this replaces*): a role's `profile:`, lane, reader or stage brief changed in `org.yml`
  shows on the team's card as *definition changed — Apply*, and Apply rewrites the record by the
  `relaunch` RPC; until then a replay is the record as the last start or Apply wrote it (TD-619). A member's name is
  the same: one renamed or dropped in the definition is replayed under its old name until a person's
  Apply or Start (§4.9 *A member renamed or removed*, TD-703). The launch record is deleted with the record on Forget and kept across a
  supersede. **A replay that fails** — the worktree reaped, the profile gone, the name taken by a
  live session — is not retried silently: it counts toward the ceiling as any restart does, keeping
  its `why` and carrying the error text as `error` on the entry, so an unrepairable record reaches
  the Inbox row within three ticks rather than never. The one exception is a node's refusal of the list of a
  built-in seat or of the director, as *no login usable* or *no login offers* its model, before anything is made:
  it is no restart and no fill, writes no entry and counts toward no ceiling, the seat drawn unfillable in the
  node's words (§4.9d *How each one runs*). **Each supervised session's pass is
  isolated**: one session's exception is logged and the tick goes on to the next (the stop-time
  policy guards only its send today). **The restarts run at the home** (§4.4a: policies that start
  run at the home), so a member on an unreachable host is left as it is until its link returns —
  refused, not queued, looked at again on the next tick; the nudge and the seat close run at the
  home and execute on the member's node as any act does. A policy needs no grant and passes no
  gate; it acts on the record's own fields and never on text a session wrote.
  **No start into a full account** (TD-3812). An account is full at **the tool's own limit** as it is over **the
  person's line**, the two readings of *A start waits for its account* (*Start time*, above): a brief sent into either is
  refused by the tool or paused by the gate. What the home's own starts after the cut-over, and a person's Restart, do
  there:
  - **A start on a list of logins takes the first usable one**, and *usable* already leaves out a login at its limit as it
    does one at its reserve (§4.9d *The logins, in order*). So a seat's fill, the director's, the sorter's, and a
    stage's, an audit's or a job's launch pass to the next login of the list, and wait only where none is usable: a seat
    as *no login usable*. This holds with no reserve set, on the home and on a node, whose own launch picks.
  - **A seat's lost-brief replay picks as its fill does** (rule 1; *designed, not built*, TD-4298: until it lands, one
    goes to the login its launch record names, held back by that login's line and by the gate's mark, and one on a node
    whose launch record names none sends that record's list). It is asked for as a fill of that seat is, before anything
    is closed: the list is the one a fill would read now, with the seat's model. On the home it takes the first usable
    login of it; on a node it sends the list with no login, whatever login the launch record holds (a move down the list
    leaves one there), and the node picks.
    - *With no login*, none usable or none offering the model, nothing is closed or replayed and nothing is counted, and
      each later tick picks again; a record the tick has already closed for the replay stays pending with the pick's
      word, *no login usable* or *cannot run*, as its unfillable one, so a question goes round it. A node that refuses
      the list after the close leaves the record pending the same way (§4.9d *How each one runs*).
    - *The pick alone holds it.* The gate marks any live unattended session over the person's line, one whose brief was
      lost among them (*Usage gate*, below), and that mark does not hold this replay, nor does the home's own reading of
      the last run's account: the mark is about the login the seat would leave, and the pick already leaves out every
      login over the line or at its limit. The mark goes with the closed run. Where the pick finds none, the mark
      stands as on any session.
    - *A move down the list does not take it first.* A built-in seat's or the director's record marked *no hook since
      launch* is not moved (§4.9e *A session moves down the list*), on the home or a node: a move looks only below the
      last login and hands over a conversation, and here there is none, while the replay looks at the whole list and
      says again why the seat was filled.
  - **A person's Restart** (rule 2; *designed, not built*, TD-4298: until it lands it reads the person's line alone, at the
    home, of the login or profile the launch record names).
    - *Of a session launched on a list*, a stage's, an audit's or a job's: it starts on the first usable login of the
      launch record's `login_list` that offers its `seat_model`, which may be another login, and another tool, than the
      last run's. That is the list it was launched with, as at a move down the list (§4.9e), and not the team's or the
      set's as it stands now: a Restart starts the session as its launch record says, so a login taken off the list since
      can still be picked, while a seat's replay, which stands for a fill, reads the list of now. It is refused where
      none is usable or none offers the model, in the pick's own words: *<name>: no login usable on kmaster for opus: claude-code:paul: limited*.
    - *Of any other*, which names one login: it is refused at the tool's own limit, *<name>: its account claude-code:paul
      is at its limit (week, resets Thu 07:00), so the tool would refuse its brief: restart it after that*, the end
      reading *(week, no reset known) … restart it once the account has room* where no reset is known; and over the
      person's line in today's words. The limit is read first.
    - A press never waits: it is refused, and pressed again. Nothing marks the record. A seat's Restart at its
      fill ceiling creates nothing, so it reads neither.
    - **On a node the node answers**, since it holds the login (*The account is read where the session would run*, above):
      the home asks it over `restart_room {id}` (§4.4a) after every refusal it can make itself and before the close,
      and waits up to `START_ROOM_WAIT`. With a list the node runs the pick, and the create then sends the
      list with no login, as a team's launch there does. A node that does not answer, or answers with something else,
      refuses the press, *<host> did not say whether the account has room: nothing was touched, press again*. One too old
      to have the method, one that answers a timed start's `start_room` among them, holds nothing, and the create's own
      answer stands.
    - **Two of its outcomes are counted** in the log of what the home witnesses (§4.4, `press`): a Restart refused at the
      tool's own limit (of a session launched on a list, one whose pick names a login as *limited*) that the test before
      this rule would have let through, and one made on another login than the last run's. That earlier test is the
      home's reading of the person's line for the launch record's profile. It is kept for this count alone and holds
      nothing: a refusal it would have made too is not counted, though the limit, read first, gives the words.
  - **What a person or a session starts by name is not held**: New session, `ao new` and Resume, with no start time, start
    at once on the login they name, whatever its usage. Whoever starts one chose the login, and may want the session open
    for when the account has room; at the tool's limit its state reads `limited`, and the gate pauses it as it does any.
    With a start time it waits, as *A start waits for its account* says.
  - **The first shape's starts read the person's line alone**: rules 1, 2, 7 and 8's restarts of a member and the
    fills of a team's own seats. None of them runs after the cut-over (§4.9e *What decides which shape runs*), and they
    go with the first shape (TD-2056), so they are left as they are.

  The rules:
  1. **Crash restart.** (Never a session whose record is marked `moving`, §4.9e *A session moves down the list*. Never a session started for a stage or an audit of a format-3 flow, TD-1954: one that
     exits is offered again by §4.9c *The home acts only where no session will*, and a clean exit after `ao stage
     end` is no crash.) A supervised member **other than a seat** (an extra seat excepted: restarted here while it holds unread mail or
     an unanswered ask addressed to it, closed held otherwise, §4.9 *Scaling with the work*; a seat's ending is its own,
     and rule 3 is the only rule that fills one, save the replay of a seat whose run never started,
     *A lost brief* below) that is `exited` by a **natural exit** — `pane` true,
     the tool left on its own, or a signal ended it (`ended.how: signal`, §4.2 *A session the machine ended*, a crash
     to this rule, counted toward the ceiling as any crash, so a host short of memory cannot restart a member into it
     without bound, TD-2641) — with **no declaration** (`out_of_work` and `restart_wanted` both
     absent), **not winding down** (`wrapup_at`, `wrapup_sent_at` and `wind_down` all empty, §4.9a), **no stop time
     passed**, **not gated** (§6 *Usage gate*: a paused profile is not restarted into a pause)
     and **not suspended** is restarted on the next tick — but not within `RESTART_SETTLE` (60 s)
     of a restart of its own that succeeded, and an exit event carrying another tool session id
     than the record's is the end of the run a restart replaced, ignored whole. A kill (`pane`
     false) is a person's or a controller's act and is never undone; an exit after a wrap-up is an
     ending. **The ceiling**: `RESTART_CEILING` — three counted restarts of one session in two
     hours (a wanted restart with new work is not counted: §4.9a *Inside the ceiling*;
     `agent_common._counted`; one left out only for a push counts toward `RESTART_PUSHED_CEILING`, six
     in the window, tested by rule 2 after this one, §4.9a *A pushed commit is new work*, TD-1900),
     `one_for_one` (only the session that exited, never its siblings).
     Each restart is appended to the record's `restarts: [{at, why}]` (home-owned, carried across
     the supersede so the count survives the restart it counts, and drawn for `RESTART_WINDOW` as
     the card's **restarted** chip, §4.5a; each replay's entry also carries
     `done: [{ref, pr}]` and `left: [ref]`, what the run it replaced reported and what it claimed
     and did not close, from the old record's `progress`, and a wanted restart's `pushed: <sha>` where its
     mark carried one (§4.9a *A pushed commit is new work*, TD-1900), which the new record does not keep but for
     its waiting claims, rule 5);
     **the mail is kept**: every replay of the tick's — this rule's, rule 2's, rule 7's and
     rule 8's — is a `create` with `keep_mail` (§4.9b), so the closed run's inbox and outbox move
     to the new record and a reply to an `ask` the run before sent — a reader's to a held PR's,
     rule 11 — lands on a thread the new record holds; `why` is `crash`, `wanted` or `fill` (and
     `start`, `schedule`, rule 7's `brief` and rule 8's `work`, each named where it is written),
     and a replay that failed keeps its `why` and adds `error` (the text), so a failed entry still
     says what it was trying. **A lost brief** (§4.1 *A launch whose hook never comes is recovered*, TD-717): a supervised record marked *no hook since launch*, a seat included, is closed by the tick and replayed once on the next tick with `why: lost-brief`, counted in `RESTART_CEILING` and not in the fill ceiling, a seat's replay repeating its fill's context (the sorter's is never replayed, but filled afresh: §4.9f *A fill that ends with no answer*, *Built by TD-3636*); a record that came from such a replay and loses its brief again is not replayed and is the person's (*Inbox row: restart*, *brief lost twice*). At the ceiling the policy stops, writes `restart_ceiling: {at, count}`
     on the record, and the session is a person's: the card's slot says *restarts exhausted · 3 in
     2 h* as an ending (§4.5 row 5 (b)) and the Inbox lists it under *Needs you* (§4.5a **Inbox
     row: restart**). The host agent writes no board line of its own (§4.4's write-back acts at a person's
     press and never on a session's behalf); an audit's run that ends as `other` and a job that comes to the person
     are each a notice read from its record (§4.4b, TD-3599). The Inbox row is the person's channel, and a manager
     reads the field.
  2. **Wanted restart.** A supervised member carrying `restart_wanted` (§4.9a) that is `idle`, or
     `exited` by a natural exit (`pane` true) — a kill or a Close, a person's or the stop time's,
     is never undone, as in rule 1 — with **no stop time passed**, **not `early`**, not suspended,
     **not gated**, with **nothing uncommitted and nothing unpushed** on its git fields (known, not
     merely absent: an unknown git state is left alone) is closed if it is still there — the one
     close a policy makes outside a wrap-up — and restarted as rule 1 does, under the same ceiling
     (`why: wanted`); a close or replay that failed keeps its `wanted` entry with `error` and is
     tried again by the tick. The tick writes `closed_for: {why: wanted, closed_at}` (rule 7's
     `brief`) on the record after its own close, naming the `closed_at` that close wrote — a node's
     own stamp for a node's member, taken from the close's reply. Any close the home runs clears
     it, the local one and one routed to a node; a person's Close made at the node, which never
     crosses as an act, writes a new `closed_at` that no longer matches. So a `closed` record is
     the tick's to retry only when it carries the mark, the mark names its `closed_at`, and its
     last entry carries the `error`; any other is a Close by someone else. One failed close is not
     retried: a close routed to a node whose verdict never came back (the link dropped, or no
     answer in time) leaves no mark, so if the node did close it the record reads as someone
     else's Close and waits for a person — a stranded restart, never an undone Close.
     With work left it is **not** restarted: one send of fixed text naming what is left (the dirty
     files' count and the unpushed count, from the record, never a session's words), once
     (`restart_blocked_sent_at`) — typed only into an idle member's empty composer on the home's
     own host, as rule 4's line is; an exited one, or a node's, gets no line and its clock runs from
     the declaration — and if the git fields still show work after `IDLE_NUDGE` the record carries
     `restart_blocked: {at, dirty, unpushed}` and the same Inbox row lists it. The tick keeps
     looking: the moment the git fields read clean and pushed — a person or a sibling pushed — the
     restart runs and clears the mark itself, so `restart_blocked` is transient where
     `restart_ceiling` is not: the ceiling stands until a person's Resume or Forget (save a seat's
     plain fill mark, which lapses after the hour, rule 3), or until the
     window holds fewer than `RESTART_CEILING` counted restarts (a `why: pushed` mark: fewer than
     `RESTART_PUSHED_CEILING` by its own count, §4.9a, TD-1900) and the member declares a clean
     `restart_wanted`, which rule 2 then acts on — the ceiling guards against a crash loop, not a
     member that has worked for hours since — and rule 1 never restarts past it; a person's Resume
     clears `restarts` with the mark, so a resumed session gets three fresh restarts, where the
     tick's own supersede carries the list. An `early` one is the Inbox row at once, as §4.9a says:
     a controller does not act on it, and neither does the tick.
     **A person's restart.** What the tick would not do, a person can say in one press, and the
     home then does it the tick's way: the **`restart`** RPC — a person's alone, as `set_settings`
     is (§5; no controller gains it: an `early` or a `repeat` one is the person's by §4.9a, and a
     manager that could restart its members past the marks would be the loop the marks catch) —
     on a supervised record that has a launch record and is `idle`, `exited` or `closed` — never one
     already marked `closed_for: {why: run_ended}`, refused *its run ended: start the team, or add one
     from the form* (§4.9 *A member started from the form*, TD-1149) — **closes
     it if it is still there under the same test the tick's own close makes** — the git fields
     known, nothing uncommitted and nothing unpushed; else refused by name with what is left (*git
     state unknown*, *2 uncommitted*, *1 unpushed*), as a wanted restart is held — and **replays it
     from its launch record** as this rule replays one: the same name, directory, worktree,
     profile, role, team, lane, brief and start context (§4.3), `unattended` and `supervised` as the
     launch record says whatever the old record had become (a member a person took over with `ao
     mode` comes back unattended when its launch record says so: a restart is the team's run
     resumed, where Resume is the person's own), the prompt as rule 7's replay hands it — refilled
     from the files it was made from, as merged, on the home's own host; the stored prompt for a
     node's member or a launch record with no `prompt_from` — and the mail kept: the create moves
     the old record's mail to the new one, as a seat's fill does (`keep_mail`, §4.9b), and with it any owed
     outcome, which its own close leaves standing (§4.9a *The third declaration*). What it
     asked the person follows the close, not the mail: an `idle` member is closed first, and a
     close ends the open `ask`s and `steer`s it put to the person (`asker_gone`, §4.10; one about a
     ledger id or a PR is orphaned instead, and the new record, holding the name, adopts it), while
     an `exited` or `closed` one is not closed again, so an exited member's open questions stand
     and their answers reach the new record. **The new record starts fresh** otherwise: no
     `out_of_work`, `progress`, `doing` or `lane_seen` of the old run. It **clears the marks the
     person is answering** — `restart_wanted`, `restart_ceiling`, `restart_blocked` — and, as a
     person's Resume does, **clears `restarts`**: the new list holds one entry, `{at, why:
     person}`, so a restarted member has three fresh restarts and the press never counts toward
     the ceiling it lifts (not `_replay`'s append: the same create, a list of one). Refused, each
     by name: a record with no launch record (*Resume with changes…* is the way back, since
     nothing says how it was started), a `working` or `needs-you` one (wait, or Wrap up), a
     suspended one (§4.8a), a `scheduled` one (`ao at`), a seat (rule 3 fills it) — save one whose `restart_ceiling` says `why: fill`, where — after the suspended, superseded and scheduled refusals, and before any other, since it creates nothing — the press clears the mark and leaves the fill to rule 3 (*The ceiling is a rate, not a stop*, TD-1422), a record whose
     name is held by another live record, one whose launch record's stop time has passed (*its
     stop time has passed — Resume with changes…*), and one whose account is full, at the tool's own limit or over the
     person's line, with no other login to take (*No start into a full account*, above: the tool would refuse the brief,
     or the gate would pause what the press started; the tool's own limit and the pick down a list are *designed, not
     built*, TD-4298). Every refusal is made before anything is
     touched. A create that fails after the close is told to the person as the press's answer:
     the record stays `closed` with its marks, so the row stands and the press can be made again —
     a run-only record too, since the close a restart makes writes no `run_ended` (§4.9, TD-1149).
     A member on a node is closed and created over the link as rule 1's replay is, and waits for
     the link. **Where it is pressed**: **Restart** on the restart row (the Inbox's, or the Queue card's of the entry the record holds, §4.5 screen 6, TD-1856) beside Resume in the Inbox and beside Open on the card
     (§4.5a, with the help saying which is which: *Restart puts it back in its team's run as its
     launch record started it, on a fresh prompt; Resume brings it back attended, under you*) —
     drawn for a record that is not a seat, and for a seat at the fill ceiling (the *fills
     exhausted* row: Restart there clears the mark and rule 3 fills it, TD-1422), and on a `restart_blocked` row it answers with what is left — on the
     card's **more ▾** for a supervised `idle`, `exited` or `closed` record that is not a seat, and
     `ao restart <session>` (§4.7). **A manager's board line names the control and never asks for
     words**: *its restart row's Restart, or `ao restart <id>`* is what it writes beside a member it
     puts on the board, and the press is the person's. Restart, not *Resume with changes…*, is a
     supervised member's way back into its team's run (§4.9a *One member back, today*).
  3. **Seats.** (After the cut-over this rule fills three built-in seats and the director alone, their records written by the home, no manager among them, and `TECHLEAD_FILL_CEILING` (25) bounding a tech lead's fills where `FILL_CEILING` (25 too, since TD-2256) bounds the others'; the sorter, *Built by TD-3636*, is refused past it with no mark and no Inbox row, §4.9f *Its fills have the ceiling*: §4.9d *How each one runs*, §4.9e *What decides which shape runs*.) `ao team start` writes each seat's trigger on its record as **`seat: {trigger}`**
     (home-owned, set at create like `review`, §4.9b) — each member of a pool as a seat of its own, its `seat`
     also carrying `pool` and `rank` (§4.9b *A seat as an ordered pool*, TD-1476), so this rule fills a member
     only when mail waits on it — and the tick computes **`seat_due: {at,
     by}`** from it — set only once the trigger is met, `by` naming what met it (`asks`, `prs`,
     `every`, **`swept`**, `work`, **`tag`** — the repo's tagging seat while the reading's `needs_team` holds
     ids not yet filled for, `seat_due: {at, by: tag, ids}` and `seat_filled` keeping `{by: tag,
     ids}`, so a fill is once per set of ids (§4.4 *An entry names its team*, TD-730) — and `prompt`, the org's director seat's alone: due while a prompt no rule of the
     person's answered is pending on a supervised unattended record of the org, neither superseded nor suspended, whose adapter has a permission
     channel (§4.3 `permission_channel`: one without it is the terminal's, never the seat's), cleared when none is — an
     unattended record started without `--supervised` is no team's, and its prompt, which `permit` may still answer (§4.8),
     fills no seat (TD-2528), §4.9b
     *The director seat*, TD-636, **a prompt a cause by its own id** — the due and its `seat_filled` entry carry
     `prompt`, the hook's `tool_use_id` (the prompt's text where it gave none), beside `member`, one for each open permission
     the record holds, so a second prompt a member raises before any tick saw the first answered fills the seat afresh; the director's seat is also due by `asks` while a question passed
     up to it is open in its inbox, and by **`groom`** (TD-663) once `director.groom` has passed since its last
     groom pass concluded (with none concluded, at once) or at a press of **Groom now**, never while
     its proposal stands — and a groom fill that ended without proposing a day after it was filled, under a new key
     (§4.9b *Grown and groomed*; sooner while a kind of question is in training, §4.9j *How it learns*, *designed, not built*,
     TD-4182), §4.9b *The director answers what is passed
     up to it*, TD-657; by **`brief`** while a brief the person asked for is `writing` with a repo or its *In short* unwritten, the cause carrying the brief's id, whatever `director.work` is, after `prompt` and
     `asks` and before `watch`, at most two fills for that brief at one press, never raised while the seat has used all but one of its fills in the hour
     (§4.5f *The words*; *designed, not built*, TD-4033); and, with `director.work` on, by **`watch`** (TD-1934; its wake on a ready PR, TD-1936) once `director.watch` has passed since its
     last watch fill's close (`seat_filled.at`, as `swept`'s; with none, at once) and the `repos` or `boards`
     reading or its inbox has changed since (`watch_seen`, a digest over the fields §4.9b names, left as it
     was by a fill whose send to the person was refused for its depth; the cause carries `since`, the
     `watch_seen.at` it was read after, which `seat_filled` compares as it compares `member`, so a cause that
     came after a watch fill is never taken for that fill's), at once on the person's answer to one
     of its asks (with `director.work` off, a *File it* alone, keeping `seat_due: {at, by: watch, filing}`,
     for a fill that files it and nothing else, which the turn-off's close does not reach) and on a
     note from a person's session, and, while `merge` is in `director.delegate`, at once when the home reads a PR turn ready with every file it changes in `director.merge_paths`
     (§4.9b *Acting by delegation*), keeping `seat_due: {at, by: watch, ready}` and `seat_filled` keeping
     `{by: watch, ready}` (`ready` the `<repo>#<n>` list), so a fill is once per set of PRs; never raised
     while the seat has used all but one of its 25 `FILL_CEILING` fills in the hour; a fill running when `director.work`
     turns off is closed at that tick (`watch` and `groom` are
     `by` words of the director's alone, beside `prompt` and `asks`), §4.9b *The director works for the person*, TD-1910), and kept until the fill: for `asks`, when `asks_waiting` leaves zero (and
     cleared again if it returns to zero before a fill — the question was answered elsewhere), and, after the questions,
     while a request for an entry the seat has answered has its pull request still to land (§4.10 *A session's request is
     answered when its pull request opens*; *designed, not built*, TD-3813);
     for `prs: n`, when **`seat_count: {prs, at}`** (home-owned) reaches `n` — the PRs merged to
     the seat's repo's default branch since the seat's record was created, read with `gh` on the
     reports' five-minute cadence, one read per repo, at the home in the seat's checkout (a
     node's is at the same absolute path, §4.4a; a path the home cannot see gives no reading), a
     read that failed leaving the last reading rather than zero (on a code host that is not GitHub there is none, and the
     trigger never comes due: §4.4 *Which code hosts are read*; GitLab gains one with TD-4476, *designed, not built*); for `every: <d>`, when `d` has
     passed since it was created; for `swept: <d>` (§4.9b *The sweep*, TD-1061), when the repo's
     board's `Swept:` stamp is older than `d` or absent, read with the board at the repo facts'
     cadence (§4.4), **and** `d` has passed since the seat's last `seat_filled` entry `by: swept`, so a
     pass that wrote no stamp is not refilled at once — a board that cannot be read sets nothing. **A
     switch-made sweep seat** (`sweep:` in `settings.yml`, §4.9b *The sweep*) is written by `ao team
     start` with the mark `{trigger: swept, after: <every>, by: settings}`; the tick computes its cause
     only while `sweep.on` is true, the repo is not `off`, no live record of the repo carries a
     `trigger: swept` mark that is not `by: settings`, and its team is the first live one in the
     repo's order of teams among the repo's `by: settings` seats — any other is never due — with `d`
     read from `sweep.every` at the cause, not the mark. For a sweep seat, the eligibility (these
     tests, and the stamp read from the repo reading's `swept`, §4.9b) is tested before a standing
     `seat_due` is returned, and a seat that fails it has its `seat_due` cleared, so a switch turned off
     fills nothing already due. Every `swept` fill writes its cause to `seat_filled` (`{by: swept,
     at}`), as a `team` or `tag` fill does — the fill's cause is kept for a `swept` trigger as for
     theirs — which is what the next cause's wait is measured from; unlike
     theirs, it adds no *you are filled for* line to the prompt (`filled_for` gives none for `swept`), since
     the brief reads the stamp itself. The
     stamp is the boards reading's `swept` (§4.9b *The sweep*): null — origin holding no board file, or
     no read against origin yet — sets no cause, and neither does an `error` reading, whatever `swept`
     it carries from the last; `{at: null}`, a board without the line, is due. A seat whose run never started, its brief lost at launch, is replayed by rule 1's *A lost
     brief* (TD-717), not filled here. A supervised seat that is `exited` or `closed` with `seat_due`
     set, not suspended, on a profile that is not gated, and not held (*A stopped team's seats are held*, below), is filled: `create` with `keep_mail`
     (§4.9b), the launch record, and `seat_due` cleared; a seat that is `idle` with no `seat_due` —
     or with a `prs`, `every` or `swept` one, met while it ran and so the next fill's cause (the count starts again at the fill, from the new record's creation) —
     hook-confirmed for two minutes (`SEAT_IDLE_GRACE`, so a fill is not closed before its prompt
     lands) — fifteen (`SEAT_ASK_LINGER`, TD-1422) for a seat whose trigger is `asks`, so a question
     that lands while it lingers rings it as mail rings any idle session and a trickle of asks is
     one fill, not one fill each; where the ring cannot reach it, the ask waits as on any idle seat
     — its wake budget spent (§4.10), it is rung when the budget refills, or read at rule 4's nudge, which reaches a home seat alone; its profile gated, it is rung
     after the gate, as a fill would have waited on it (fifteen since the asks that tripped
     the ceiling on 2026-11-05 came 7 to 18 minutes apart; an idle seat at the composer spends no
     tokens, so the linger costs a pane and the context it carries into the next ask, and a fill
     it saves is one fewer under `FILL_CEILING`) — with its git known and nothing dirty or unpushed (a count missing or not a number is work left, as rule 2's, TD-3431) and **no live subagent and no live background shell** (§4.2 *Working on its own*,
     TD-734, TD-761: a seat that ended its turn on an Agent-tool reviewer or a background CI wait is working, as its card says; its
     grace — two minutes, or the linger — counts from the later of `since`, `subagent_at` and `shells_at`, as rule 4's do), is
     closed (a seat that left work is the board's) — **unless it waits on a PR of its own**: an open PR on the branch it has checked out, as the
     repo reading has it; a claim on its record carrying a PR not read merged or closed (`pr`, or
     `review_pr`); or a claim derived from that branch whose PR no reading has yet — a close would
     kill a fact-check or CI it left running and leave the PR with nobody. A PR it handed to a
     reader — an `ask` carrying it, open in any record's inbox — is the reader's, and no longer
     holds it; and the wait is bounded: idle `SEAT_PR_WAIT` (two hours, `review.bound`'s default),
     it is closed as before, and the PR stands among the repo's open ones — a filing PR among them an order a
     day after it opened (§4.4 *A filing PR nobody holds is a work order*, TD-1804). **The fill ceiling**:
     `FILL_CEILING` — 25 fills an hour (Paul, 2026-11-25: six stopped the tech lead on ordinary work and no runaway was ever seen) over all seats sharing a controller (the graph, not the
     team badge), then `restart_ceiling` (with `why: fill`; the card says *fills exhausted · 25 in
     1 h*) on the seat whose fill tripped it and the Inbox row as for a crash, its siblings merely
     refused fills until the hour rolls; fills are not crash restarts and do not count toward
     `RESTART_CEILING`. **The ceiling is a rate, not a stop** (TD-1422): the tripping seat's
     `why: fill` mark lapses an hour after the trip, outlasting its fellows' refusals, which end as the oldest counted fill rolls out of `FILL_WINDOW` — on every pass the tick makes over the
     seat, cause due or not (after the pass writes `seat_due` and finds the seat's link up, before it
     reads the seat's state; a suspended or sat-out seat, which the pass leaves, keeps its mark and
     row; a node's seat's lapse is written and pushed as its trip is), a plain mark whose `at` is
     `FILL_WINDOW` old is cleared and **`fill_lapsed: {at}`** written on the record (`at` the lapse's own time, not the mark's; home-owned, carried
     to the record any replay creates, as `restarts` is, cleared by a person's Restart; no reader of
     `restarts` sees it, so it is no restart, no chip and no count), and the Inbox row leaves with the
     mark; the seat is filled on the next pass its cause is due, under the same count. A seat that
     answers a trickle of asks one fill each can reach the ceiling in an hour by working, and a mark that
     waited for a person left every later ask waiting with it. **A second trip holds**: a trip whose
     every counted fill was made after the newest `fill_lapsed.at` among the fellows `_fill` counts
     over (the group's, wherever the trip lands; a fill stamped in the lapse's own second is after it, since a
     pass writes the lapse before it fills), that lapse no more than `2 × FILL_WINDOW` old, two windows included (an
     older one is no lapse straight before, and is ignored) writes the mark with `held: true`, which never
     lapses — so a trip within two hours of a lapse is held unless it counts a fill made before the
     lapse (only in its first hour can one): fills at the ceiling straight after a lapse are a loop or
     a load the rate cannot serve, and either is a person's. The words say which: a plain mark reads *fills exhausted · 25 in 1 h · fills
     again after the hour*, a held one *fills exhausted · 25 in 1 h · tripped twice running — yours*. A
     lost brief's ceiling (`why: lost-brief`) never lapses. **A person brings a seat back** with
     Restart (§6 rule 2 *A person's restart*, `ao restart`): on a seat whose `restart_ceiling` says
     `why: fill`, plain or held, the press clears the mark and `fill_lapsed`, writes the seat's
     `restarts` as `[{at, why: person}]`, and creates nothing — the fill is this rule's, made on the
     next pass the seat is due, and that one fill is made whatever its fellows' count, since a person
     asked for it (it is written `{why: fill}` and counts from then); the seat's own `fill` entries
     go with the rewrite, so the press resets its share of the count, and the pass past the count is
     for its fellows' fills. The card draws the count toward a `prs:` trigger from `seat_count` (*on
     call — runs after 10 PRs · 4 of 10*).
     **No seat is filled in a main checkout** (§4.9b *No anchor seat*, retired 2026-10-15): no seat
     carries the trigger `work` or a lane, so no fill is gated by a checkout and no record carries
     `seat_held`.
     **A manager on call is a seat of this rule.** `ao team start` writes `seat: {trigger: team}`
     on a manager whose definition does not say `on_call: false` — the `manager` role's default
     alone, another role's manager being a seat only where its definition says `on_call: true`
     (§4.9) — and the tick sets its `seat_due` with `by` one of four words, each a reading of the
     records and never of a screen: **`asks`**, as the techlead's — an open `ask` or `steer`
     addressed to it, or an answer waiting on a question of its own (`asks_waiting` leaves zero, §4.9b, TD-1051); **`pending`** — a member of its team (a
     supervised record listing it in `controllers`) hook-confirmed `needs-you` with a `permission`
     pending, its adapter having a permission channel (§4.3 `permission_channel`: one without it is
     the terminal's, never the seat's; a question or a menu fills nothing: it is a person's, and the Inbox's state row has
     it), and never an unattended member's while a director seat stands (a `prompt` seat this rule would fill — not
     suspended, sat out or refused its last fill: its prompt is the director's, one judge, not two, §4.9b *The director seat*, TD-642); **`stalled`** — a member `stalled?`; **`open`** — a member *idle · open work*:
     `nudged_at` set and the member still hook-confirmed idle `IDLE_NUDGE` after it with the same
     work open, which the tick writes as **`idle_open: {at, ref}`** on the member's record
     (home-owned; a member's alone, never a seat's; `ref` the first open reference when it was
     written, and none where the open work is an outcome owed alone, rule 4's owed clause;
     cleared when its state changes, the work closes or the member declares), the one reading the
     card's slot, this trigger and the person-led team's Inbox row (§4.5a *Inbox row: idle · open
     work*) draw; the page reads it from the record and derives nothing from `nudged_at`.
     `seat_due` carries the cause — `{at, by, member}`, with `ask` in `member`'s place for `asks` and `ids`, the uncovered entries, for a techlead seat's `tag` (§4.4 *An entry names its team*) — and **a cause fills once per stretch**:
     the home keeps **`seat_filled: [{member, by, at}]`** on the seat's record, an entry dropped
     when its cause has gone (the state changed, the question closed), and a cause still standing
     after a fill raises no second `seat_due` until then, so a manager that chose to leave a
     member as it was is not refilled into the same reading; the fill ceiling guards the rest. **A
     question is a cause by its id**: for `asks` the due and the entry carry `ask`, the question's
     id (an answer waiting, its question's), in `member`'s place, so a question the manager left standing does not fill it again and
     a second question does — an entry the person handed it excepted, which is never remembered
     and fills the seat while it owes its outcome, as it does any seat (§4.10). A member's cause
     is its word and the member, nothing finer: a second permission raised before a tick saw the
     first one go is the same cause, and waits for a person as a question does; and a question
     waiting on an idle, filled seat holds its due, as the techlead's does, so a member's reading
     waits behind it for rule 4's nudge or the answer. The causes are read in that order —
     questions, then each member's permission, `stalled?`, *idle · open work* — and the first one
     no fill was made for is the due; one whose cause goes before the fill is cleared, as `asks`
     is. **A reading that comes while the seat is filled is the next fill's**: a fill starts cold
     on the one reading its `seat_due` names, so a manager on call that is idle past
     `SEAT_IDLE_GRACE` with a member's reading due — never a question, which an idle seat reads as
     the techlead does — is closed as one with nothing due is, and filled for it on the next
     tick. The fill and the close are this rule's as for any seat — `create` with `keep_mail`, the
     launch record, `restarts: [{why: fill}]`; closed once idle with no `seat_due` for
     `SEAT_IDLE_GRACE` with nothing dirty or unpushed. **A Start writes the seat and never fills
     it**: `ao team start`, and a Start's or an Apply's create of a manager the run lacks (§4.9c),
     writes a manager on call's record by `create` with `held` (§4.9b) — `closed`, no pane, the launch record written, `seat:
     {trigger: team}`: it is simply not due — and the
     Start's line for it reads *on call — comes when a member needs a reading*, the card's words.
     The team's other records list its id in `controllers` as before: the id is the name's (§4.1)
     and the fill keeps it, so the members' briefs name it before it has ever run, as they name
     the techlead's. The first tick reads its causes as it reads any seat's, so **a Start with
     something already due fills at once** — a question in the mail a Start keeps (`keep_mail`;
     the held create moves the mail as a fill does), a member `needs-you` from the first minute —
     by this rule and no Start-time case: the Start itself is never a cause.
     **A replay of the team writes its seats the same way**: rule 8's start and §6 *Schedule*'s
     replay at a reset hand every seat record they replay — the manager on call, the techlead, any seat with a trigger — to `create` with `held` and `keep_mail`: `closed`, no
     pane, the launch record, the mail moved, `closer: {by: start, why: held}`, its `restarts` entry
     the replay's (`why: work` or `schedule`, the start's `ids`, `start` and `of`) with **`held:
     true`**. A replayed seat is on call again with its trigger standing, and the first tick fills it
     only for a cause, as after a Start; a seat that ended with a question in its mail is filled on
     that tick. A seat the definition asks to be watched (`unattended: false`) replays live, as a Start makes it (a held record is an unattended seat's), and a standing manager (`on_call: false`) is no seat and replays live too; a session's own
     start time (§6 *Start time*) is not a team's replay and creates what it was set for.
     **A fill says why it came**: the prompt a fill hands `create` is the brief, filled again as
     rule 7 has it, with **one closing line** in fixed words — *[shiftlead] you are filled for: <by>
     — <member or the question's id>* — the cause as `seat_due` carries it, so the seat's first
     act is the reading and not `ao status`; `seat_due` on the record stays the truth it reads
     back, and a replay for any other `why` adds no such line. Its `control` grant and its place
     in its members' `controllers` are the record's and survive the close, since a fill supersedes
     the record in place at the same id (§4.1) — which is why a person's session joins the team
     under the seat's id as its controller, live or not (§4.5a New session **Controllers**): a
     member's mail to its controller lands in the closed seat's inbox and waits for the fill, as a
     question to the techlead does — and the mail sweep (§4.10) **spares an `ask` to a closed
     record that carries `seat`**, for every seat: a fill refused by its ceiling, a gate or a down
     link would otherwise turn a question to an empty seat into a lost one on the next sweep.
     **The ceiling's groups**: `FILL_CEILING` is over the seats sharing a controller, so a team's
     techlead and auditors (`controllers: [manager]`) are one group whether the manager is
     standing or on call, the manager seat itself is a group of one (its controller is a
     director's, where there is one), and in a person-led team, whose seats have empty
     `controllers`, every seat is its own group with 25 fills an hour of its own.
     **An extra seat** (§4.9 *Scaling with the work*, TD-1529; Paul, 2026-11-07: *up, on need, no timers*): a
     held record carrying `scale` whose `line` names an `asks` seat carries `seat: {trigger: asks}`. **Up, at
     the send**: mail addressed to the seat (a question, a reader's `ask` carrying `pr`, an `entry` envelope)
     that finds **the seat's own record live and busy** (a record filled and not yet reported on by any hook is
     free, §4.9 *Mail to a scaled seat*) — `working` (on its own included, §4.2) or
     `needs-you` — and each live extra busy too fills the seat's lowest-placed held extra, `create` from its
     launch record with `keep_mail`: the mail is written to the held extra's mailbox and the fill started in
     the same call, the sender's reply naming where it went, and the send does not wait for the pane; there is
     no wait before it (§4.9 *Mail to a scaled seat*). Mail goes first to a free live record of the seat in place order (the seat,
     then its extras), so a warm idle extra takes it while the own record is held; where none is free and the
     seat's own record is not live — held after its linger, never filled, or `exited` — the own
     record takes it and is filled on its cause as today (rule 1 restarts no seat's own record, save the replay of a seat whose run never started, *A lost brief*): the own record comes back before an
     extra is added. **Each tick, by the state** and never by how the mail got there: a seat whose
     own record is live and busy, each live extra busy, and holding unread mail §4.9's *Mail to a scaled seat*
     lets move fills its lowest-placed held extra once one can be filled (not every extra live and busy, the
     host below `scale.live`, the profile not gated; the balance mark holds no seat's extra, §4.9 *The bounds*) and **moves that
     mail** there, oldest first, `entry` envelopes and an `ask` carrying a `pr` among them — a mover of its own
     beside the tick's move of a routed ask (`_reroute_waiting`, which moves only from a seat that cannot answer,
     passes an `entry` envelope over, and moves a `pr` ask only to the person); the sender's `ao inbox --sent` reads where it went. So a send that could not
     fill, and a second ask that landed on a closed seat behind the first before its fill, are one case. The same
     pass moves unread mail left on an extra that is not live (held, closed, or `exited` and not restarted) to
     the seat's first free live record, else to the own record filled on its cause (§4.9 *Mail to a scaled
     seat*); the send's choice of record and its delivery are one step under the lock, new with td-max, that serializes `create`
     and the eviction.
     **The cause pass never fills an extra**: `seat_due` and a seat's fill on its cause pass over a record
     carrying `scale`, whose fills are the send's and this mover's alone, both reading `scale.live`. An idle record, one lingering, is free and takes its mail
     at the ring as today; a seat that cannot answer is routing around's case (§4.9b, TD-1443), which reads its
     extras first. **An extra's fills count toward a `FILL_CEILING` of their own**: the group is the seat's
     extras together, never the seats sharing their controller, so churn among extras never refuses the seat's
     own fill or a sibling seat's. **Down, only when the slot is needed**: a live extra seat is never closed by
     the `asks` linger — idle, it costs no tokens, only a slot, and keeps its thread's context warm for a
     follow-up — and is closed back to held only when its host is at `scale.live` and a start needs the room
     there (an extra of any line or seat, a member's fill, a team's start, a person's new session): the home
     first closes the host's longest-idle extra seat that is idle at the composer, with nothing dirty or
     unpushed, no live subagent or shell, no PR of its own waiting within `SEAT_PR_WAIT`, and no unread mail in its mailbox, then starts. A start **needs the room** when the host's live count is at or
     above `scale.live` as it starts; the eviction runs in the host agent's `create`, which every start goes
     through (the person's `ao new` and the UI's New session among them), a start that does not wait for room never
     refused (one the home starts on its own waits for room and may be, §4.9 *Room on a host*, TD-2512); an
     extra seat's fill never evicts an extra of its own seat. A
     team that winds down or stops closes its extras with the rest, held for the next run. Its record stays,
     held, with its mailbox. The seat's own record is no extra, and closes and fills as it always has. The fill
     and the close each write `scale.last` (*filled: an ask for techlead-ao-1, every record busy*; *back to held:
     host full, room for grinder-ao-4*).
     **A stopped team's seats are held** (TD-1564; Paul, 2026-11-10: *I could not stop ao-grind* — after each
     Stop the tick filled its fact-check seat again for a question waiting on it). A seat of a team (one whose
     record carries a `team`; a seat with none, the director's among them, is never held) is **held** while its
     team has **nobody of its crew live** (`work.crew`, every record `DEAD`) and **its last end was the person's
     or the stop time's**: among the team's current crew records (not superseded, not sat out, not run-only),
     leaving out a record whose end is rule 3's own close of a seat (the end `record_end` reads: no `ended`, and
     `closer.why` `seat`, the tick closing a seat between questions),
     the newest end and those within `FINISHED_SETTLE` of it are read as rule 8 reads a stopped team's
     (`_how_stopped`: the person's Stop, Close, Kill or a Wind down left undeclared is `person`; the team's stop
     time is `until`), and the seat is held where they say `person` or `until` — one helper,
     `work.seats_held_by(records) -> {by, at} | None`; and one predicate over it, `work.held_for(r, records)` — a
     record that is a seat (`seat` set), supervised, unattended, neither suspended nor sat out, whose team's
     `seats_held_by` gives a word — the single test for the fill's hold, `stop_held`, `seats_held` and the
     reply line (§4.10). It reads ends, not whether the team wound down, so a
     person's Close of the seat of a team whose members had all declared out of work holds it too, and a seat
     rule 3 closed twenty minutes after a Wind down does not turn the team's word into the tick's. A held seat
     is filled for no cause (`asks`, `prs`, `every`, `swept`, `tag`, `team`; a scaled seat's extras with it,
     where td-max's extra fill and mover are built), and nothing else starts it; the hold is tested before
     the gate and the ceiling, so a held seat takes no word of `unfillable` and is never routed around (§4.9b):
     its questions land and wait. Its `seat_due` stands, the mail waits in its mailbox, and every pass over the
     seat, due or not — `_seat_pass`'s returns in its own order: (a) a record that is not a supervised,
     unattended seat, a superseded one or a suspended one, and (b) one its flow sat out, each clearing any
     `stop_held` it finds and keeping its own words; the write comes after them and before (c) the return
     for a node seat whose link is down, which keeps the mark as it keeps its other marks — writes **`stop_held: {at, by, team}`** on its record while it holds (after the cut-over also `by: unserved` with `repo` and `lack`, a started team's seat while its repo reads unserved, §4.9d *A team whose repo is unserved is not started*; home-owned,
     `by` and `at` the helper's, `at` the last end it read, rewritten when either changes, pushed to a node's
     seat as its other home-owned marks are) and clears it once it does not; the send never reads the mark but the helper itself, over the graph's
     records of the seat's team, so the first sender after a Stop is told too and none is told of a hold a
     Restart has just lifted (`read_when`, §4.10). Bounds run as ever: an `ask`
     waiting on a held seat lapses at its bound and a `steer` takes its default, as on any closed seat. The
     next **Start** lifts it: `create` replaces each closed record in place with a fresh one carrying no
     `stop_held`, its members and its `asks` seat started live (or `scheduled`, a start time's, which is not
     `DEAD`) and a seat rule 8's start, or the schedule's (`_schedule_start`), replays held carrying the start's
     own closer (`{by: start, why: held}`),
     which `_how_stopped` reads as neither word — so a team with members has someone live, a team of seats
     alone reads no word, and a held seat is filled on its standing cause on the next pass, its mail intact — a seat the person
     killed, `exited` rather than closed, keeps its mail through the Start as a closed one does (the Start's
     `keep_mail` asks for a held holder in either state).
     (For a team that is not switched; a switched team's rule is *Schedule*'s *After the cut-over*.)
     A team stopped by its stop time is not started again by its schedule (`_schedule_start` starts only a team
     that reads wound down), so its seats hold until the person's Start, while one that wound down by its stop
     time is started by the schedule at a reset, which lifts the hold; a wound-down team is started by rule 8 for lane news
     under `start`, which lifts the hold as a Start does, but **never for a held seat's questions alone** (a
     mark with no lane ids starts nothing). A person's Restart or Open of one record of the team makes its crew
     live, which lifts the hold on its other seats too: they fill on their causes, as the person's act says. A seat whose team's last end was
     another's — a crash the restart rules gave up on, a kill by a session, members that finished and were
     closed, or none but rule 3's own closes (a team of seats alone between questions) — is filled as above,
     as TD-1128 made it (*whatever its team*, §4.10 *A team or a repo as the address*): running out of work is
     no word against running, and a question is work (§4.9a). A person's Close of a team's last live record, or of one member within `FINISHED_SETTLE` of the rest
     finishing, is a Stop like any other, so a team of seats alone whose idle seat the person closed holds until a
     Start. So a Stop the home undoes is no longer possible, and cross-repo filing keeps its seat-only and
     wound-down teams.
  4. **The idle nudge.** A supervised member that has been hook-confirmed `idle` for `IDLE_NUDGE`
     (twenty minutes) with **open work on its record** — a `lane` reference with no `done` or
     `dropped` entry, a declared `claimed` entry with no `done` or `dropped` that is not a waiting
     claim (rule 5, TD-820: its next move is someone else's), for a seat,
     `seat_due` set (a question waiting on an idle techlead), or, for a member that is no seat, a
     question waiting on it, read or not (`asks_waiting`: an open `ask` or `steer` addressed to it from any
     sender, the person's included, less one it passed up — an answer to its own question is a seat's
     count alone, since a member reads its own on the doorbell; TD-1435: a read question is never rung again, since the doorbell rings only undecided mail) — and no
     declaration (a member that declared `none` is not nudged for its questions either: its brief reads its
     inbox before declaring), no `restart_wanted` mark (its next move is the restart's: rule 2's, or the
     person's for an early one, whose Inbox row and Queue card name it, TD-1863; so such a member writes no
     `idle_open` either, and rule 3's *open* cause never reads it, TD-1900), no pending, not
     gated, **no live subagent and no live background shell** (§4.2 *Working on its own*, the card's reading: its own work is
     running, and its card says *working*; TD-734, TD-761; the twenty minutes count from the later of
     `since`, `subagent_at` and `shells_at`, and *idle · open work* is not marked, nor a standing one read as
     rule 3's `open` cause, while one is live), its
     composer empty (§4.2 `send`'s rules; the doorbell's *one typist per pane* holds), is
     sent **one fixed line** through `send`'s path: *[shiftlead] you have been idle 20 minutes with
     `<ref>` open — end the run with one of `ao progress done <ref> --pr N`, `ao progress drop
     <ref> --why`, `ao progress none --why` or `ao progress restart --why`*, naming the first open
     reference — and the asks waiting, for a seat (once `seat_due` is set) or any other member: *you have
     N questions waiting — run `ao inbox`*, after the open reference where there is one and alone where there
     is none,
     and an entry the person handed it (§4.10 *An entry handed to a seat*) named apart, since one
     already read wants its outcome and not another read: *1 entry the person handed you owes its
     outcome — `ao msg person --outcome done|blocked|dropped "…" --for <id>`*. **An outcome the
     member owes** (§4.10 *Outcomes*: the record's `owed()` reading, the `owed:` line `ao status -v`
     prints from `mail.owed`) counts as open work for this rule, seat or not, named apart the same
     way — *you owe 1 outcome on <id> — `ao msg person --outcome done|blocked|dropped "…" --for
     <id>`*, after the open reference where there is one and alone (*you have been idle 20 minutes:
     you owe …*) where there is none; several are counted and named three at most, *and n more*,
     and a seat's clause counts its own answered questions, a handed entry being the part before
     it; a request for an entry the seat has answered and not landed is named apart too, *1
     entry you filed is not merged yet: PR #<n>*, or §4.10's words for one the home cannot see (§4.10 *A session's request is answered when its pull request opens*;
     *designed, not built*, TD-3813); the slot's *idle · open work* follows this nudge as it follows any other, a debt being
     work the member left — **but not a nudge for questions alone** (TD-1435): a member idle with nothing
     open but the questions waiting on it is not marked, and is not rule 3's `open` cause, since each
     question has an asker who hears of its lapse or asks again (§4.10 *How the sender hears that one
     closed without a reply*), and a manager cannot read the member's inbox to act on it; a finished member is never sent to, and its debt is the Inbox's
     *Waiting on them* and nothing more. The line holds nothing a session wrote; it is recorded on
     `sends` as the home's own (`system`). A node's member is not nudged yet: the composer is read
     on the member's host, and no node act does that. Once per idle stretch (`nudged_at`; a
     stretch ends when the state changes), never a second before the first is answered — the same
     rule as the doorbell's *rung only for new mail*. It spends no wake budget (§4.10: it is the
     host agent's own clock, like a lapse). After the nudge the policy is done: what the member
     does next is its own, and a member still idle another `IDLE_NUDGE` later reads *idle · open
     work* in the slot for a person or its manager to judge. **A stage's, a job's or an audit's session is never this
     rule's** (§4.9e): the stage pass nudges it, by a line of its own, before it may read it silent (§4.9c act 4
     *Nudged before it is replaced*, TD-3383), so one rule owns each session's nudge.
  **What is left is judgement, and a seat holds it.** Four jobs a standing manager's round once held read
  fields and scripts and no screen — the cadence check (agent-cadence's gate, §5 *The seams*;
  `agent-cadence run check_cadence.py --json` gives a verdict per row), the held-path check (a merged PR's files against `held:`, the reader's reply in a
  mailbox the home holds), the relay of `docs/cadence-changes.md` (a file as merged, a list of
  headings) and the chase of an owed outcome (the record's `owed()`) — and they are rules 10, 11
  and 12 below and rule 4's owed clause: each fixed text and a mark, an Inbox row where a second
  failure earns one, none typed by a session. What is left reads a screen or weighs words: an
  `ask` addressed to the manager, a permission on an unattended member (rare, since an unattended
  launch skips them — the Claude Code adapter's `--dangerously-skip-permissions`, §4.8; a profile's
  `permission_prompts: ask` or `all` does not, on a switched home a flow stage's or audit's `prompts`, §4.2a *On a
  switched home the word is a flow seat's*, and its prompts go to the person's rules and the director seat
  before a manager, §4.9b *The director seat*), a `stalled?` member, one *idle · open work* after the nudge, and the
  prose of an escalation. So **the manager is a seat on call** unless its definition says
  otherwise (`on_call`, §4.9, whose default is the `manager` role's alone), filled by rule 3's
  `team` trigger on exactly those readings and closed when it has acted, as the techlead is; a
  standing manager stays what a definition may ask for (`on_call: false`); and `manager: {role:
  person}` means the readings are the person's — the Inbox's state rows for a permission and a
  `stalled?` member, and the *idle · open work* row (§4.5a), nothing started. **No permission
  allow-list joins the definition**: the tool's own settings are the allow-list, an unattended
  launch passes them all, and what still prompts is by construction what nobody pre-allowed — the
  judgement the seat is for; a second list in `org.yml` would be the same rule in two places, and
  the host agent matching a prompt's text is a policy acting on text (this section's first rule).
  The second reading of the ledger goes with the round: rule 6 tells a dropped lease and an entry
  that became pickable, rule 8 a team that wound down, and the member's own `none --why` names
  what it saw and left. **On call is the default**: a definition with no `on_call` means the seat
  for a manager of the `manager` role (§4.9: the template with a seat's shape is that role's, so
  another role's manager stands unless its definition says `on_call: true`), and every team takes
  the shape at its next Start, since the seat field is written at the create.
  **A fill's first reads are its brief and what its cause names**: the on-call template
  (`manager_on_call.md`, 1,400 words) reads `ao --skill` and its own log, and each of the four
  causes says what to read for it (a tail, a transcript, the member's record), never a section of
  the design whole; a repo's supplement to it names reads for a reading, never for a round, its
  *first reads* under the readings that need them. A switched team has no manager, and this repo
  keeps no supplement for one (§4.9d *Where a switched team's repo rules are named*, TD-2522). The standing manager's brief
  (`manager.md`, 4,200 words, reading §4.8 and §6 whole and the cadence's rules, §4.8 *A brief carries its role's guide to the cadence*) is `on_call: false`'s
  alone. The wind-down is rule 9's whichever shape the manager has: a manager on call that is
  closed is not live, so the reading holds without it, the home closes the members and writes the
  announcement, and the seat is not filled for a finished team — every act the manager's last
  round made (the declaration, the note, the board lines) is a row or a note the home already
  writes: an orphaned question, a member left open, a refused start. With the four rules on the
  tick a standing manager's round is the fallback timer alone — `ao wait` on an hour, not ten
  minutes. The briefs carry none of the four rules — a brief is read at team start, so a team
  started before a change keeps the old words until its next start — and the restart ceiling, the
  fill ceiling and the twenty minutes are these constants, never numbers in `manager.md`. The
  built-in manager preset reads the marks and performs no restart, fill or nudge — except the
  nudge to a member on a node, which rule 4 does not reach yet; a fill on call reads its one
  cause and ends, and a standing manager's round ends in `ao wait --timeout 3540`, run in the
  background because a tool call is capped at ten minutes.
  5. **Context bound.** A supervised member whose **context reading** (§4.3 `context`, on the
     record as `context: {tokens, at, window}` — the window kept beside the tokens, since the
     model may change mid-run) is over its role's **bound** (§4.8 `context: {bound}`; 300k for
     every built-in preset that writes one — grinder, hunter, auditor, sweeper, fact-checker, reviewer, as `PRESETS` has
     them — and for every role that sets none, a seat taking no default, and a repo's own number under its `.shiftlead.yml`,
     §4.8 *The bound has two layers*) is told so **once it is hook-confirmed `idle` and holds no claim in progress** —
     between entries, never mid-turn — by **one fixed line** through `send`'s path, as rule 4's
     is: *[shiftlead] context 231k, over your 200k bound — take nothing new: push, ledger, then
     `ao progress restart --why "context bound"`*, with *; #2015, #2018 carry over* when it holds
     waiting claims; `context_sent_at` marks it, and it is sent again after twenty minutes if the
     member is still idle and over. **A seat is never sent the line**: an `auditor`, `sweeper` or `fact-checker` seat keeps
     the bound its preset writes, and it shows on its card and on its `ao` replies, but a seat is not a member and ends by
     its own outcome. **A waiting claim is not in progress, for this rule and rule 4**
     (TD-820; and for rule 7's boundary, TD-1485; rules 9 and 3, the flow's restart (§4.9c) and §4.10 still count it as in progress):
     a claim whose PR is open (the claim's `pr` or `review_pr`, TD-814) **and**
     whose next move is someone else's — the *waiting* reading of §4.2: an open `ask` or `steer` of
     the member's about that reference, or its ask held in a seat's `prs_waiting.asks`. A designer's
     design waiting on its steer's bound or its reader is a waiting claim; a PR whose CI runs or which
     waits on its own author's merge is not, since the author's context is what moves it. So a member
     holding only waiting claims is between entries, and a designer — which holds designs open while
     their steers run, and so was never told — is told as a grinder is (TD-820: 955 of the
     designer's 4,105 requests in a week were over 300k). **A replay carries the waiting claims**:
     every replay of the tick's that keeps mail (rules 1, 2, 7 and 8, `_replay`) copies the old run's
     waiting claims onto the new record, as a succession carries its claims (§4.9, TD-706), each
     stamped with the replay's `at` — a renewal of the lease, which §4.8 *A claim is a lease* reads as
     claiming again — so no other member takes a design whose steer is still running; `left` names
     the claims that were not waiting, and a person's **Restart** still starts fresh (rule 2). A
     steer that lapses or is answered meanwhile reaches the new run by the kept mail (§4.10 *A
     question about a reference outlives its asker*). The new run reads its carried claims first
     (`ao status --json`, its own `progress`) and its own PRs — its carried claims' `pr` and `review_pr`, and
     the branch its worktree holds; never `gh pr list --author @me`, which is every
     session's, since all push as the person's one account (TD-1026) — and finishes each from its PR, its thread and the
     entry, which hold everything the old run knew of it; a run holding only waiting claims with
     nothing to pick declares `none` beside them (§4.9a) and ends its turn, woken by the reply or
     the lapse. A member that is `working`
     past the bound is not interrupted: every `ao` reply it makes ends with *(context 231k over
     the 200k bound)* beside the unread line (§4.10 *Busy for hours*), and its brief says what that
     means — finish the entry in hand, then declare; for a manager, end the round with the
     declaration in place of `ao wait` (§4.8 *The manager's restart at the bound*). The
     declaration is the member's (§4.9a *A run that ends with work left*, §9 invariant 14) and
     rule 2 restarts it. Ordered as the doorbell is: a wrap-up under way or a gate pause beats
     it, and a member that has declared already (out of work, a restart wanted) or is a seat is
     not sent it; a member on a node is not told yet, as rule 4's is not. The reply clause is read
     at the home: a read a node serves alone carries none. **Not compaction**: Claude Code
     documents no settable auto-compact threshold, no way for another process to send `/compact`,
     and no hook before it, its summary is lossy and keeps merged work, and it is one tool's — so
     the bound restarts, which every adapter can do, and compaction stays what a person types into
     their own session. The reading is drawn whether or not a bound is set (§4.5 *The card's
     anatomy* row 4, `ao status -v`).
  6. **New work in a lane.** A member that declared `out_of_work` is never sent to (§4.9a), and
     filing a ledger entry sends no mail, so the tick tells a finished member that its lane gained
     work. For a supervised member, not a seat, carrying `out_of_work`, the tick keeps
     **`lane_seen: {at, ids}`** (home-owned) — written on the first tick after the declaration as
     the ids of the entries in its repo's ledger reading (§4.4 *Repo facts*) that **match its
     lane**, and cleared with `out_of_work`. An entry that settles (§4.4 *A new entry settles
     before it is pickable*, TD-707) matches no lane until it has settled, so it is
     told when a member may take it, and rule 8's news, reading the same lanes, waits the same. An entry marked `waiting` (§4.4 *An entry says what it waits for*, TD-715) is withheld the same way, and told when its `until` day comes or its gate is lifted. **The first write is the ledger as it stood at the
     declaration**: the ledger (a file or a directory, §4.4 *Either layout*) as the last commit of `origin/<default>` before
     `out_of_work.at` held it, read from the checkout's history, so an entry merged between the
     declaration and the first tick that looks is new and is told; an entry the checkout's reading
     holds and that ref's tip does not (a branch checked out at the home) is written into it
     untold, so neither that tick nor a later one tells as new an entry the checkout held at the
     first write and `origin/<default>` does not. That is the first write's alone: an entry that
     appears in the checkout's reading only after it (a person's session checking out a ledger branch) is
     told once, as any new id is, though its note's *read the ledger on `origin/main`* will not
     find it there — the ledger read is the checkout's for an entry only the checkout holds (§4.4 *The
     ledger is read against origin, as the board is*); where the history cannot be read, the
     reading at that tick. **A work order is never in the first write**: a decided line or a red PR's
     order that sat unclaimed while its member declared is told on the next tick — save one the member
     itself reported `done` (a `pr:<n>` by its ref or a `done`'s `pr`) while the reading that holds it,
     the board reading's `at` for a line and the PR reading's for a PR, was taken no later than that
     `done`: it is kept out of `lane_seen`, untold, so the line or PR the member just closed, still in a
     reading up to `REPOS_EVERY` old, is not told back to it after each `none`, and a reading taken
     after the `done` that still holds it (the close did not land) tells it once (TD-1389); **and save one the member
     itself released** — one its record carries a **`released`** mark for, `released: {ref: {at_drop, told}}` on the
     **record** (home-owned, not in `lane_seen`, which a claim and a `none` clear): the `ao progress drop` handler
     writes it only where the caller is the member itself (the caller as the home receives it, a node's forwarded
     one included, compared with the record's address) (a person's drop of its claim writes none: both read
     `source: declared` on the entry, so the entry cannot tell them apart and the mark does; the tick's closure of an
     extra never passes the handler, so it writes none either), both values the order's `Decided:` text and date as the repo reading holds them
     at the drop (`null` for a `pr:<n>`, which keeps none) — `at_drop` never changes after, and `told` is the last
     answer told to the member. It is written only where the drop applied (not a repeat), on a `board:` or `pr:`
     ref, and where the home's reading holds the order (a node's member's `progress` is forwarded to the home, §4.4a
     *A node forwards; the home answers*, so the home's handler writes every mark); the mark is home-owned (`HOME_OWNED`); the member's next claim of that ref clears it, and so does a
     reading that no longer holds the ref (the line closed), removed by the tick's pass over every record of the repo, at work or not (the
     join's, below) — a reading that carries `error`, or none, removes no mark; it ends with the record, is carried with `lane_seen` when a record is
     renamed — `_carry` copies it beside `lane_seen`, a restart that renames among them — and a restart that keeps
     its name carries none. Such an order is written into
     `lane_seen` untold, with no reading's bound — in `lane_seen`, not out as a `done` one is, so a sibling's
     release of it can be told (below, which reads only ids `lane_seen` holds) — and a re-answer between two
     declarations is not taken as the baseline. A drop leaves the line or the PR open on purpose and its `--why`
     already says why the member left it, so it is not told back to the member after each `none` (TD-1590,
     ledgerboard's grinder rung four times in ten minutes for a line it had dropped). It is told to that member
     again once, as news, when the line's `Decided:` text or date differs from the mark's `told` (the person
     answered again: a work order's key survives a re-decide, §4.4 *Board write-back*) — `told` then takes the new
     answer, advanced only in the step that sends the note, after the gates and the lease test, so a gated member
     is told once its gate clears, and a third answer is told once again — or as another's release is (below), a sibling that claims and
     drops it; a `pr:<n>` is told again only by the latter. A restarted
     member that keeps its name is a new record with no such mark, so the order is its news once again. **A lane word matches by the entry's header, never its prose**: with
     pickable derived (§4.4 *Repo facts*), `design-first` is a pickable entry with `Kind:
     design-first` — a decision owed to the designer is that `Kind:`, never a `decision (designer)`
     item (TD-1296), and a decision on an entry's `Blocked by:` matches no lane: the person's,
     `decision (paul)`, is *for you* (§4.4 *Repo facts*) —, and `free-pick` a
     pickable entry whose kind is `build` or unwritten — or `live-check`, **once its `event (live…)` gates are
     lifted** (§4.9b *A live check waits on a gate for its build to be live*, TD-1437) — and **every open
     decided line of the repo's board**, a work order `board:<key>` (§4.4 *Board write-back*),
     which `owner:<word>` never narrows out, since a line has no owner — **save a design's answer** (TD-1590): a
     decided line whose `Context:` is a design's gate, `TD-n decision (<person>)` (any person) with TD-n an open
     `Kind: design-first` entry of the reading (the end-of-rounds item, cadence §4.8; any decide line gating a
     design) — exactly one such gate in its `Context:` (read from the line's text, since its `refs` are bare ids); a line naming two designs' gates stays
     `free-pick`'s, a grinder carrying each — is a work order in the **`design-first`** lanes instead, `free-pick`'s no longer, wherever the repo
     has a **designer to reach** — a supervised member, not a seat and not a scale extra (§4.9 *Scaling with the
     work*), of a team servicing the repo, whose `lane` takes the routed order (`lane_matches`: `design-first` in it,
     whatever else it holds, and any `owner:<word>` naming TD-n's `Owner:`, so a design owned by `techlead` and only
     `[design-first, owner:designer]` lanes leave the line `free-pick`'s), that is live (suspended, or with a
     wrap-up asked, it still counts: the line waits for it as an entry in its lane does) or that rule 8 would
     start for work (its team wound down and not stopped by the person, or it finished while its team runs on —
     not sat out and not run-only, rule 8's crew, `work.sat_out`;
     under `on_work: ask` the answer then waits on the Inbox's team-start row, with no `free-pick` fallback) — and
     in `free-pick` as before where there is none. The answer is a design's next step (*Go*, *One more round*,
     *Hold: <note>*), its designer knows the round, and a grinder that took it could only carry it to a
     design-first entry, or a *Go* on a line naming no gate to a new `decide` item on the design's gate
     (§4.9a *What a session does with a decided line*, *A design's answer*). It carries TD-n's `Owner:` and is
     narrowed by a lane's `owner:<word>` as an entry is. **The design's own designer first**: of the designers to
     reach, the one whose own `progress` names TD-n in its latest word (`claimed` or `done`, the design PR's merge
     being a `done`; never `dropped`), the newest such word winning, is the order's `for` — and the line matches that
     record's lane alone — rule 6 and rule 8 tell or start it and no other designer; with no such record it
     matches every designer's lane. A designer whose record carries a `released` mark for the line (its own drop,
     above) is not *to reach* for that line while the line's `Decided:` equals the mark's `at_drop`, so a repo whose
     only designer dropped it sends it to `free-pick`; once the person answers again it differs, the designer is *to
     reach* once more and stays so (`at_drop` does not move) until it drops the line again, and the line is told to
     it once, as above, if it is then the line's `for` or the line has none. A designer that carries a mark for a line
     that has no `for` still has a lane that takes the line, so the team card and rules 8 and 13 count it, while
     rule 6 tells it nothing, accepted; rule 8 may start that designer's wound-down team for the line, and a
     restart that keeps its name carries no mark, so the started designer is *to reach* and told, with no loop. The mark is read on the current record alone: a restart that keeps
     its name carries none. **Across a restart** a superseded
     record (one carrying `superseded_by`: rule 8's start, rule 2's, a resume) never counts: its words **on TD-n**
     that decide `for` are read along the record's line of successors (`superseded_by`), the newest record of that
     line standing for it, since a restart carries only `claimed` words and the `done` on TD-n stays on the ended
     record. Once an ended record is removed (at its keep, §4.4 *An ended unattended record goes by how it ended*, TD-3025; §4.10) its words go with it and
     `for` falls back to every designer, accepted: the line is then news to each. A designer at work on another entry is not told (rule 6 tells only a member
     out of work) and takes the line at its next pick, work orders first (§4.8); a busy or stuck `for` holds the
     line as long as its own entries wait, accepted, since rule 13's *stuck work* reads the line's age as any
     work's. The join is run **every tick**, on the event loop, over the stored board orders, the ledger reading
     and the repo's records (a node's included, as the lanes' peers are read), and writes the stored orders only
     when a field changes (on a failed ledger reading it leaves the stored fields as they are), so `for` follows a record's `progress` within a tick, not the board's `REPOS_EVERY`; the
     board's refresh runs the same join on its fresh orders before it stores them, in the same step, so no reader
     ever sees a routed line unjoined (the refresh's static readers hand the orders back, and each site that stores
     them — the tick's refresh and a press's re-read of the board — joins them first, before it stores them and before
     the refresh's comparison of old and new). When
     `for` changes (that record gone past rule 8's reach, its word on TD-n a `drop`, its `released` mark for the line
     written) the line matches the lanes it now matches and is news to each, as an entry that enters a lane is
     (`lane_seen` is the lane's memory, below). The line's lane is the repo reading's, written on its work order
     (`lane: design-first`, `design: TD-n`, `owner` from TD-n, and `for: <record address>` where one is — `id@host`
     for a node's record, as `_successor` addresses one — beside `refs`),
     computed where the tick joins the board's orders to the ledger reading and the repo's records, stored on the
     repo reading's `work_orders` by the tick's refresh (every reader reads it there, none recomputes), and read by
     `lane_matches` beside the lane's own record address — called with none, an order with a `for` matches no
     lane, so every caller passes the address of the record whose lane it reads, a team's count included; so the team card, `ao repo`, the Repo page's column, the
     Inbox's *pickable by <team>* (§4.5 screen 6), rule 8 and rule 13 (whose orders are the stored ones, never re-derived from the board) read the one answer. An order with a `lane` is in no
     team's `rest` (§4.4 *In a team's lanes*). A grinder's claim of the line, taken while it was still
     `free-pick`'s, is a lease like any other and stands when the line leaves its lane: it does the fallback's
     work (§4.9a), carrying *One more round* or *Hold*, never dropping it. The line is still `High` and still a work
     order, taken first; and **every red PR nobody holds**, a work order `pr:<n>` (§4.4 *A red PR nobody holds is a work order*, TD-613), the same: the grinders' pick list takes both first (§4.9b *No anchor seat*); every filing PR nobody holds past `FILING_AFTER` is one too, at *Medium*, after the red, lifts and sweep orders and before the lane's entries (§4.4 *A filing PR nobody holds is a work order*, TD-1804) — so an
     evaluation, a decision and a live check whose gate stands match no lane, and a ledger
     with no header lines at all gives a `free-pick` lane everything it has unblocked; a lane of
     references gains nothing, and any other lane word matches nothing until a role gives it a
     meaning here. **An `owner:<word>` in a lane narrows it**: with one or more, an entry matches
     when it matches one of the lane's other words and its `Owner:` is one of the owners named or
     is absent, so `[free-pick, owner:grinder]` leaves an entry that is the designer's or Paul's out. The word is the lane's, written where the lane is (`org.yml`, a role's preset), and is
     compared with the ledger's line alone: a session's role badge is not read (§9 invariant 9). A
     lane with no owner word matches as it did. An owner word is **not a reference and not a lane
     of its own**: it is set aside before a lane is checked as `free-pick` or a list of references
     (so `[free-pick, owner:grinder]` is accepted where `free-pick` beside a reference is refused),
     and it is never counted, nudged about or offered to `ao progress` as something held; the
     brief's `{lane}` slot leaves it out (and the count and the nudge leave `design-first` out as
     they leave `free-pick`), and the lane as written (the card, `ao team list`) shows it. When a
     later reading holds a matching id that `lane_seen` does not — an entry filed since, or one
     that has become pickable, its blocker archived or its decision made — and the member is
     **live** (not `exited`, not `closed`), with no wrap-up asked, no stop time passed, not gated
     and not suspended, the home delivers **one `note` from `system`** into its inbox: *your lane
     gained n entries since you declared out of work: TD-180, TD-181, TD-183 — read the ledger on
     `origin/main`, then claim one or declare again* — the ids from the reading, five at most and
     *and n more*, nothing a session wrote — and adds them to `lane_seen`, so an entry is told
     once. **`lane_seen` is the lane's memory, never the ledger's**: on every reading, an id in it
     that the reading holds and the lane no longer matches is removed, its drop mark under
     `dropped` removed with it, for a live member and a gone one alike, so an entry that leaves
     the lane and comes back is news once more — a live check whose `event (live…)` gates were
     lifted, a `Blocked by` that reopened and cleared, an `Owner:` that moved away and back; an id
     the reading does not hold is kept, since an entry absent from the ledger reading is archived
     or origin's moment, not the lane's. The reading is one function (`sessionorc.work`),
     the memory pruned and the news read in one pass, so rule 6 and rule 8 never disagree on what is new; it keys on the id alone, since
     *matches the lane now and did not when last seen* is what being news means, and no kind or
     workability is written beside the id. The promote tells nobody itself: it is one of the ways
     an entry comes back, and the reading sees them all. **Unknown is not *not live***: until the
     promote's first reading since the host agent started, no live commit is known, and a reading
     taken then gives each live check the `live` its checkout's last reading gave it (`no` for one
     that reading did not hold), so a restart never changes a live check's *not live #n* words
     (TD-516); since TD-1437 the reading holds nothing, and a live check's lane is its gate's. It is mail, so the doorbell is what
     wakes the member, under every rule the doorbell has (§4.10: hook-confirmed idle, an empty
     composer, a pending stop beats it, **one unit of the wake budget**), and a node's member is
     reached as any mail reaches it. What the member does is its own: a claim clears
     `out_of_work` as it always has (§4.9a), and a second `none` is a declaration like the first.
     **Not covered, on purpose**: an entry that was in the ledger when the member declared — one a
     sibling held and dropped, one that came off the board — is not new by this rule; the one
     case that is a fact on the records is this rule's: an id in `lane_seen` that still matches
     the lane and whose lease a sibling released — a `dropped` entry in the `progress` of any
     other record of the same repo, its `at` later than the member's `out_of_work.at` — is told
     once, in the note a new id is told in and counted with them (*TD-108 (dropped by
     grinder-ao-2)*), the release's instant kept beside the id in `lane_seen` (`dropped: {id:
     at}`) so a second look at the same drop tells nothing and a later drop of the same id is told
     again; an id a live record has claimed since, its lease unexpired, is not told while that
     lease holds — the entry is its holder's, and a new id a live record of the repo holds such a lease on when
     the reading first finds it (a decided line its sibling claimed before the declaration, which the first
     write leaves out) is written into `lane_seen` untold, so only its release is told, as a dropped lease, and a
     lease that lapses unreleased is not (TD-899; under a format-3 flow the lane is told nothing either: the home
     itself offers the entry again to a fresh session of its stage, §4.9c *The home acts only where no session will*); an entry that came off the board is *has become
     pickable*, above, already. **An exited or closed member is not written to**, and its
     `lane_seen` is kept all the same: what its lane gains while it is gone is rule 8's once its
     team has wound down. A finished member closed while the team runs on — by rule 9's pass, by
     its manager, or by itself — is rule 8's *A member that finished while its team runs on*: told
     nothing where it sits, it is started again alone for what its lane gained. The ledger read is
     against origin (§4.4 *The ledger is read against origin, as the board is*), the checkout's only for an
     entry only the checkout holds, so an entry counts from the moment either holds it.
  7. **Brief changed.** A member reads its brief once, at its start; a restart replays the brief's
     files, not the prompt its first start was handed. Two halves. **A replay reads the brief's
     files again.** The client that composes a brief (§4.8) hands the create, beside the filled
     `prompt`, what it was made from — **`prompt_from: {base, slots}`**: `base` the template's path
     as installed (a role with no template: the repo's brief), and each slot, in the order it is
     filled, either `{file: <path>}` (the repo's supplement, its text stripped and `none` when
     empty) or `{text: …}` (the lane, the techlead's and the manager's ids, the seat's primer's
     path, `none`), with **`prefix`** the §4.9 Project block put in front as it stands — and the
     launch record keeps it; a prompt a person typed whole (`ao new --prompt`, the form's Opening
     prompt) sends none. A replay — rules 1, 2 and 3, and this one — fills `base`'s slots from those
     files and texts, plain replacement of the slot's name and nothing else, and hands that to
     `create`; where `base` is the package's template (its `slots` name `{repo}`), any placeholder
     of `base` (lower-case letters alone between `{` and `}`) the record's `slots` do not name is
     filled from the file beside `base` named `<base's stem>.<slot>.md` where there is one, else
     `none`, so a template that gains a slot never replays it literally (§4.9c *What this replaces*);
     a **layout slot** (§5 *The seams*: `{gate}`, `{test}` …) left in the filled text that `slots` does not name
     makes the record's replay take the stored prompt instead, since one repo's layout is no file
     beside the package's template (TD-588); such a member keeps its old brief, stage-brief edits
     included, until the team's next start or Apply. A record
     carrying **`relaunch: {at, lane, review, profile}`** (§4.9c *What this replaces*) is restarted under this rule's
     conditions as one carrying `brief_changed` is, save that a declaration of `out_of_work` does
     not hold it back and a waiting claim still counts as in progress (§4.9c; the entry boundary
     below is the `brief` trigger's alone). The host agent's own code (`sessionorc`) knows a file and a slot and no role, template or team, and
     never reads a definition. A file inside a checkout is read **as merged** —
     `origin/<default>:<path>` as last fetched — so a branch checked out there is never a running
     team's brief; the template is the installed package's, so it is what was promoted. *Origin's
     default* is `origin/HEAD`, else `origin/main`, else `origin/master`; a file in a checkout with
     no origin is read from disk. A file that cannot be read, a launch record with no `prompt_from`
     (`ao new --prompt`, a record written before this), or a member on a node (its files are that
     host's, and the home reads its own disk) replays the stored prompt — the one the last create
     was handed, a refill included — and the `restarts` entry says so (`prompt: stored`). **The tick
     sees the change.** The record carries **`brief: {at, sources: [{path, sha}]}`** (home-owned),
     written at each create from the files as they were read; on the reports' cadence the home reads
     each source the same way and, when one differs for **ten minutes** (`BRIEF_SETTLE`: a run of
     merges is one change), writes **`brief_changed: {at, paths}`** (`at` when that difference was
     first read), cleared by the next create under the name or when the files read as recorded
     again; a source that cannot be read now is no change. A replay of the stored prompt writes no
     `brief`. The card and `ao status -v` say it (§4.5a **brief changed** chip). Then, as rule 5
     does and in the same two ways. **A changed brief applies at the next entry boundary, never
     mid-entry** (TD-1485): the boundary is rule 5's — the member holds no claim in progress, a
     waiting claim not counting (rule 5) — so a designer whose design waits on its steer or its
     reader is between entries, and one whose rounds are still running is not. A member that is
     **`working`** is not interrupted — every `ao` reply it makes ends with *(your brief changed —
     it applies from your next entry: finish the one you hold, merged, dropped or waiting, then
     `ao progress restart --why "brief changed"`)*, and rule 2 restarts it on its word — a word said
     while the record carries the mark is never *early*, and a member that has declared, or a seat,
     is not given the clause; a member that is **hook-confirmed `idle`, holds no claim in progress
     (a waiting claim not counting, as for rule 5; the replay carries it), has declared nothing,
     and has nothing uncommitted or unpushed** (known, as in rule 2) **is restarted by the tick
     itself**, closed first and replayed, `restarts: [{why: brief}]`, under the ceiling as
     every replay is; a close or replay that failed keeps its `brief` entry with `error`, counts
     toward the ceiling, and is tried again by the tick, while a Close by anyone else is never
     undone. The same tick restart, under its precondition as it stood before TD-1485 (every claim in
     progress: the shared test `tick_ready`, unchanged), serves §4.10 *A lapsed cache is
     started again, not rung*: the doorbell hands it a member idle past the cache lifetime with a
     long context, and the entry reads `why: cache`. Never a seat, never — for `brief_changed` — a
     member that declared `out_of_work`, never an interactive session, never past a stop time, into
     a wrap-up, a gate pause or a suspension, and not on a node yet, as rule 4's nudge is not. **A standing manager
     (`on_call: false`) is under rule 5's context bound too** (§4.8 *The manager's restart at the bound*): a crash, this
     rule and its own restart at that bound are what restart it. **Not covered, on purpose**: a team's first
     start still reads a `brief:` from the checkout's working tree (§4.9); when that differs from
     what is merged, the record says *brief changed* ten minutes later and the rule above brings the
     merged text. `org.yml` is not a brief's file: a changed lane, profile or member is a person's
     Start or **Members…**.

  8. **Work for a team that wound down.** A team that winds down closes its members, so rule 6 has
     nobody to tell. A member the current flow sits out (`closed_for: {why: sit_out}`, §4.9c) is
     passed over: no lane of it is watched, and `wound_down` skips it as it skips a `finished` one.
     **A run-only member** (`run_only: true`, §4.9 *A member started from the form*, TD-1149) is
     never replayed, an exited one included, and a record marked `closed_for: {why: run_ended}` is
     passed over as a sat-out one is: the home writes that mark on any Close of a run-only record but a
     person's Restart's own (§4.9; rule 2),
     when rule 9 concludes its team, and, when the team winds down or is stopped, on every dead
     run-only crew record not yet marked. While it is live it is a member like any other: `crew` holds
     it, so it keeps its team from reading wound down, and rule 9 counts it — the team concludes only
     once it too is finished. The readings below that leave run-only records out (a stopped team's
     lanes, the `work_waiting` mark's crew) are of a team with nobody live, and leave it out only of
     what is replayed and watched.
     The tick keeps `lane_seen` for a member that is gone as it does for a live one, and reads a
     team as **wound down** as its card does (§4.5a *wound down* note), over the team's
     **unattended** sessions as the card's reading is (§4.9 *A person in the team*): none of them
     live, and every one that is not a seat — the record's `seat` field, since the policy, `sessionorc`'s own code, reads no
     definition — having declared `out_of_work`; a member killed or closed by a person makes it
     *stopped*, which this rule never starts but still reads (*A team that stopped*, below), and a person's own session in the team changes
     nothing. The reading is written once (`sessionorc.work`), and the card's is the same function
     given the definition's seat names. When a wound-down team's member's lane holds a matching id
     its `lane_seen` does not — the memory pruned as rule 6 prunes it for a member that is gone, so
     an entry that left the lane before the wind-down and came back after it is this rule's news —
     and `WORK_SETTLE` (ten minutes) has passed since the home first read the newest of them — a
     time the home keeps in memory, so a restart of the home starts the settle again — the home
     writes **`work_waiting: {at, repo, members: {<name>: [ids]}}`**, `repo` being the ledger's, on
     its own `host` record under the team's name — for its repo, the one registry root its records name (a team works
     one repo, §4.9, TD-722). It is removed when every
     member it names is live again (a wound-down team's: any crew session live again), when no id is
     new, and under `off`; a member's ledger that cannot be read removes nothing, since *could not
     look* is not *no id new*: what stands stands, its `at` and the settle's memory kept; while more
     ids settle, what stands stands, its `at` kept, its ids possibly stale until the settle ends.
     What follows is the team's setting, **`teams.<team>.on_work`** (§5 `settings.yml`), a person's
     alone:
     - **`ask`**: the **Inbox row: team start** (§4.5a) under *Needs you* — *ao-grind · wound down
       00:56 · its lanes gained 3 entries: TD-213, TD-214, TD-223* — whose **Start** is the team
       card's. Nothing starts until the press.
     - **`start`**, and what a team with no key has (`ON_WORK_DEFAULT`; TD-466 slice 2): a person's standing press, as a schedule is. The home
       replays the team: the launch record of every record carrying the badge that ended by the
       team's own ending, as §6 *Schedule* replays at the reset and under its rules (seats included,
       each written on call by rule 3's held create and never filled by the start, no launch record no start, a suspended record or one at its ceiling left out — a seat's
       fills, which rule 3 never counts toward `RESTART_CEILING`, not counted here either), `why:
       work`, each entry carrying the `ids` it was started for, the start's instant as `start` and
       `of`, how many records the start set out to replay (so a start whose replays partly fail is
       still one start, removes the mark, and is counted *n of m* from the records), the records
       other ones name as a controller first so the lead is up before its members, and every
       record's mail kept, as a fill's and a Restart's is (§4.10 *The name coming back adopts it*).
       It starts **the whole team**, a member whose lane gained nothing included: each member picks
       from its own lane, nobody hands it an entry, and a member with nothing to pick declares `none`
       again at the cost of one short run. Five bounds, each
       read before the first replay and each leaving the row of `ask` in its place, saying which: a
       profile of any member **over its usage line** (§6 *Usage gate*); the team's **stop time**
       passed and not cleared; **`WORK_STARTS_DAY`** (three) **idle starts** of that team by this rule
       in the last twenty-four hours, a start being one instant however many records it replayed (the
       home keeps `work_started: [at]` beside `work_waiting`) — **a start the team worked counts for
       nothing** (TD-1441; Paul, 2026-11-06: on a day of his answers the cap held a team his Go had
       just unblocked). A start is *worked* once a record it replayed — one whose newest `restarts` entry is
       the start's own (`why: work`, `start` equal to its instant) — holds a progress entry it
       declared itself (`source: declared`, never `derived` from a branch) reading `claimed` or
       `done`, stamped after that entry's `at`. A member the start did not replay never credits it,
       nor does a run a later restart of the record began (a person's Start, a schedule's, rule 2's),
       whose entry is then the newest, nor an unattended seat, which a start replays held and rule 3 fills for a cause
       (its fill is the newer entry: a cause's fill is not the lanes' work; a seat the start replays
       live is read as a member is); and the claims the replay renewed (rule 5's waiting claims,
       TD-820, which `_replay` restamps with its entry's `at`) count for nothing until they move or are declared again — the rule reads
       the stamp, not the substance, so a member that re-declares a carried reference credits the start,
       the lenient side and bounded as below. The tick reads it for each start of
       the day not yet worked, as its own step immediately before `_keep_running` in the tick, ahead of every pass that
       replays — a replay supersedes the record in place and its progress with it, which is why the
       reading is kept; so a member that claims and then crashes or restarts itself between two ticks
       is read before its record is replaced, and one a person restarts by hand inside that interval
       reads idle (accepted: the error is a start counted, never one spared); a node member's record is
       read from the home's copy, so a down link reads the last snapshot, and the start stays counted
       until the link brings the claim — and writes the
       start's instant into **`work_worked: [at]`** beside `work_started` the tick it first holds, so a record pruned later takes nothing back; both lists
       drop an instant past the day together, pruned by the same reading. The cap counts `work_started` less `work_worked`; a
       start not yet read worked — the team still at it — counts, so a team never has more than
       `WORK_STARTS_DAY` starts on the day it has not yet shown work for. A runaway — a team started
       into lanes nobody can pick from, wound down, started again — claims nothing, so every one of
       its starts counts, and the cap holds it as before; one that does work is bounded by
       `WORK_EARLY`, at most two starts an hour, and before that by `RESTART_CEILING`, since a `why:
       work` entry is a counted restart: a record with three in two hours is left out of the replay, and
       a start with none left holds as `nothing` (*no record to start*) — a ceiling, not the expectation: the home writes a
       member's lane ids into its `lane_seen` on the first tick after its `none` (rule 6), so the same entries are no news
       again and start nothing. Rule 9's wind-down is unchanged: a team whose
       lanes hold only entries gated on the person still winds down (rule 9 holds no wind-down on a lane: that would make it a second reader of the lane, below), and
       the person's answer starts it again, a start its members then work; a start by this rule inside the last
       **`WORK_EARLY`** (thirty minutes); and its repo **over the team's balance line** (§6
       *Balance*), read here by the rule itself, since the mark goes with the team's last live
       member: the team's `balance` against the registry root its records name — one, since a team works
       one repo (§4.9, TD-722) — and `review` against the queue its ended seats keep. A reading
       that cannot be told writes no new hold and lifts none, and a standing hold whose repo, lines
       and limits are unchanged is kept as it stands, so its numbers are the crossing's. A standing
       balance hold that an earlier bound displaces is kept beside it, as `held.balance`, and read
       as the standing hold once that bound lifts, so a reading that fails at that moment does not
       start a team that was over its line. Under `on_work: ask` the rule starts nothing, so it
       holds nothing back: the mark drops every hold, the balance one with it, and a later `start`
       reads the line afresh, a failed reading writing no new hold. A person's turn of `on_work` is
       the person's own start or stop, and is read so. A bound that holds writes
       **`held: {why}`** on `work_waiting` — `usage` with the `profile` and, when the reading has
       one, the window's `resets`, `until` with the instant, `day` with the `count` of idle starts, `early` with
       the last start, `balance` with the `repo` and the `crossed` lines in the mark's shape —
       re-read on every tick, so the start follows on the tick the bound lifts; a team with no
       record left to replay is held as `nothing`, and one with a member on a node whose link is
       down as `link` with every down host as `hosts` (and `host`, the first, for a page before it),
       the whole start waiting for a tick the links are up; one with a member to replay live whose adapter its host does
       not have (§4.3, TD-3443) as `adapter` with the `adapter` and the `host`, waiting in the same way, and one with a
       member to replay live on a tool that needs the person's OK (§4.3 *Unattended work needs a usage reading and a
       limit*; TD-3522) as `ok` with the same two; one with a record to replay live on this home while
       the tmux server is not the unit's (§4.1, TD-2514) is held as `tmux`, asked before `work_started` is
       written, so the start it could not make counts toward no `WORK_STARTS_DAY` and is made on the tick
       the unit's server answers. The row is drawn from `held`.
     - **`off`**: nothing is written and nothing drawn; the team waits for Start or its schedule.

     Dismiss — `clear_work {team}`, a person's own RPC and the home's alone (`modes.HOME_EDITS`: a
     node forwards it and refuses it offline) — adds the ids to each member's `lane_seen`; a start
     needs no such write, since the records it makes begin with no `lane_seen` and rule 6 writes
     theirs at their next declaration. A person's Start, a schedule's, or Dismiss clears
     `work_waiting` — Dismiss all but a held part, `seats_held`, which stays until the Start or the questions
     close (*A team that stopped*, below, TD-1564); lane news that comes to a mark holding no lane ids and no
     `questions` (a held-only one, or one Dismiss left) takes the tick's own instant as its `at`, so its row is
     aged, and told, from the news, never from the held part's instant (which is `seats_held_at`). The note on the team card (§4.5a *work waiting* note) says which of the two
     happened: *3 entries waiting since 14:02* or *started 14:12 for TD-213 and 2 more*. **With no
     key the home starts the team** (Paul's decision, 2026-10-08, TD-457): `ask` and `off` are written
     only by `set_settings`, which a session cannot call. Not on a node yet, as rule 4 is not; a team with
     no lane that matches by header (a lane of references) never has work waiting by this rule.
     **A member that finished while its team runs on.** A team is not wound down while a seat or a
     member is live, and a closed member is written to by no rule, so an entry merged into a
     finished member's lane would wait for a wind-down a long seat never gives. So this rule reads
     **member by member** as well. A crew member — not a seat, not the manager — that is `closed` or
     `exited` after declaring `out_of_work` (closed by rule 9's pass, by its manager, or by itself;
     one a person closed — its `closer` names the person, §4.7 — or anyone killed — a kill writes no
     closer and destroys the pane, `pane: false` — is *stopped* and left unread while its team
     runs on — *A team that stopped*, below, reads only a team with nobody live; one closed `why:
     wind_down`, or any ended record carrying a member's mark, is the presser's ending and left unread too, and
     none is read while any live record of the crew reads `winding`, TD-1895, after which a live seat or member is a team that runs on), while a seat or a member of its team is live (nobody live and not wound down is
     *stopped*), whose lane holds a matching id its `lane_seen` lacks while its team is not wound
     down, is this rule's news as a wound-down team's member is: after `WORK_SETTLE` the home writes
     the same `work_waiting` mark, `members` naming it, and the team's `on_work` follows. **What a
     start replays is read at the start**: a wound-down team is replayed whole, as above; a team
     that runs on has only the members the mark names replayed, each alone — its launch record,
     `why: work` with its `ids`, `start` and `of` counting the members replayed, its mail kept —
     under the same five bounds, the usage line read for its profile, one such start counting as one
     of the team's `WORK_STARTS_DAY` while idle, read worked as a whole-team start is; a named member at its ceiling, suspended, sat out, run-only, or
     without a launch record is left, and a mark naming only such members holds as `nothing`. Under `ask`
     the row reads *ao-grind · grinder-ao-1 finished 00:56 · its lane gained TD-428* (§4.5a **Inbox
     row: team start**), and its
     **Start** replays the named members and not the team, which is running — `work_start {team}`, a
     person's own RPC and the home's alone (`modes.HOME_EDITS`), the same replay under the same
     bounds, refused in the row's words when one holds; `off` writes nothing. The member started
     again reads the ledger at its start and finds the entry, as any start does: nothing is typed at
     it, and rule 6 tells it nothing it has not read. **A seat still holds a wind-down**: a team whose seat is at work is running; what changed is that a member's lane no longer waits for
     that reading. **Rule 9's race** — a member closed as finished on the tick before the checkout's
     reading held the entry merged into its lane — needs no hold on the finished pass: the closed
     member is this reading's on the next tick, and the miss costs one restart rather than a day.
     **A question's end is work.** A member closed with a question out — a `steer` or an `ask` to
     the person about a reference, orphaned at the close (§4.10 *A question about a reference
     outlives its asker*) — meant to act on the answer, and the lapse of its `steer` is an answer
     too (§4.10 *An orphaned `steer` lapses to its default*). So when the asker's team is **wound
     down** by this rule's reading, the lapse, or the person's Reply, suggested answer or *Go with
     it* on the orphaned entry, writes `work_waiting` for the team as a lane's new id does —
     `members[<orphaned.name>]` gaining `orphaned.ref`, `repo` being `orphaned.repo`, and
     **`questions: [{id, ref, name, how, kind}]`** beside `members`, `how` one of `lapsed`,
     `answered`, `kind` the entry's (`steer`, `ask`) — with no settle; a mark already standing gains
     the question and keeps its `at`. What follows is the team's `on_work` as above, under the same
     five bounds: `ask` draws the Inbox row *team start* saying what ended — *designer-ao-1's steer
     about TD-222 lapsed to its default*, *designer-ao-1's ask about TD-222 was answered* — and
     `start` replays the team, where the create that puts a record under the asker's name keeps the
     closed record's mail (§4.10 *The name coming back adopts it*), so the successor reads the lapse
     note or the `handed` answer at its first `ao inbox` and owes the outcome. A **seat's** orphaned question goes under
     `questions` alone and its name gains no `members[]` row — a seat holds no lane, and rule 3's *answer waiting*
     fills it for the answer (§4.9b, TD-1051). Dismiss clears the
     mark (all but a held part, TD-1564); a question ends once, so nothing is added to `lane_seen` for it. A team that is *stopped*
     rather than wound down — a stop time, a person's Stop — is never started for it: the note
     waits in the mailbox for the person's Start, which keeps it the same way, while the team's
     lanes are read (*A team that stopped*, below). A member
     whose team is live when its question ends is not this rule's: it is waiting (§4.9a *Waiting is
     read, never declared*), and the answer or the lapse rings it where it sits. A `steer` whose
     asker merely `exited` is not orphaned (§4.10), and one whose bound passes inside the
     wind-down's settle lapses as any does, its note waiting in the mailbox for the next Start: the
     window is `FINISHED_SETTLE` wide and is left as it is.
     **A team that stopped** (TD-781). A team with **nobody live** that is not wound down is
     *stopped*: a person's Stop, Wind down, Close or Kill, its stop time, a kill by a session, a
     crash the restart rules gave up on, or a member that ended without declaring. This rule
     **starts none of them**, under any `on_work`, since each stop is someone's word or a rule's
     judgement already made. **It reads their lanes all the same**, so work that arrives at a
     stopped team is said rather than left to wait in silence (Paul, 2026-10-16: dc-grind stood
     seven hours, nothing drawn, with TD-119, the Queue's first build, the one pickable entry of
     its ledger).

     **How the lanes are read.** The tick reads a stopped team's records exactly as it reads a
     wound-down team's: the crew less its seats, superseded records, run-only records and members the flow sat out,
     the manager included where its role carries a lane. It uses the same reading of ledger
     entries and the repo's work orders, the same `gained`, the same `WORK_SETTLE`. **A baseline**
     is added for both kinds of team:
     - A record that this pass reads and whose `lane_seen` is None has never been read for news,
       because rule 6 writes the memory only at a supervised member's declaration. Today that is a
       member stopped before it declared, a manager with a lane (rule 9 closes it without one), or
       an unsupervised member.
     - Such a record gets one, **`lane_seen: {at, ids, base: true}`**, on the first tick that reads
       it. It is written as rule 6 writes its first: the ledger's entries as `origin/<default>` held
       them before the record's end (`ledger.entries_before` at the record's **end**:
       its `ended.at` where `ended` stands, else `closer.at`, else `closed_at` — so a Close that
       tidies an exited card later does not move its end), with the work orders standing at the reading, since
       orders keep no history, and, as rule 6's first write does, the entries the checkout's reading
       holds and that ref's tip does not, seen untold. An entry filed after the record ended is news, even if the home was
       down in between. The work it held when it stopped, and the decided lines and red PRs
       standing then, are not news. A ledger that cannot be read at that commit writes nothing,
       and the next tick tries again.
     - A `base` memory older than the record's `created` is written again the same way. That is a
       baseline a supersede carried onto a run that ended without declaring (`lane_seen` holds
       across the name, §4.9 *A member renamed or removed in the definition*, TD-706). A declaration writes rule 6's memory, which has no `base`.
     - `_work_mark` writes the memory pruned as `reread` prunes it, since rule 6 never prunes a
       record with no `out_of_work`.

     **A finished member stays out of it.** A member a person closed, or anyone killed, while its
     team runs on stays unread, as *A member that finished while its team runs on* says. This
     reading is for a team with nobody live.

     **The mark** is the same `work_waiting`, with **`stopped: {by, at}`** beside `members`, read
     over the team's **current** crew records (not superseded, not sat out, not run-only):
     - A record's **end** is its `ended.at` where `ended` stands, else `closer.at`, else
       `closed_at` (a record closed before those fields existed). A Close that tidies an exited
       card later does not move it. `at` is the newest end among those records, rule 3's own seat
       closes included, so a team of seats alone keeps its instant.
     - `by` is read from **the team's ending** alone: leaving out rule 3's own seat closes (the end
       `record_end` reads is a `closer` with `why: seat`, TD-1564, the filter rule 3's hold reads), the
       records whose end falls within `FINISHED_SETTLE` of the newest end that remains (`other` where none
       remains). A member the person closed a day earlier, while other members ran
       on and ended later, does not decide how the team stopped; where the team ran on only on its seats
       after that Close, rule 3's closes are left out and that Close is its ending — the person's (TD-1564). The
       manager's rule 9 close after a wind-down is read by the `wound_down_by` that close carries, and a manager
       rule 9 finds closed after its line by its `closed_for`'s (rule 9 *A wind-down's close*, §4.9a *The manager
       is not marked*), so a manager with no `wrapup_by`, restarted or its
       wrap-up refused, still reads the person's where the person wound the run down. Otherwise it is `person` where one of the window's records was
       ended by the person:
       - its `ended.by`, or for a record with no `ended` its `closer.by`, names the person (Stop
         now, a Close, a Kill); or
       - it left on its own after a wrap-up the person sent (Wind down, Wrap up). Such a record's
         end names nobody, so the wrap-up send stamps **`wrapup_by`** beside `wrapup_at`, read
         from the caller as `closer` is.
       - it was closed by the tick after the person wound it down: its closer's `by` is `tick`, its
         `why` `wind_down` or `finished`, and its `wind_down.by` or `wrapup_by`, as the record holds it,
         is the person — a member's `wind_down` close, and a manager's rule 9 close after the person's
         Wind down sent it the wrap-up (TD-1895, rule 9 *A wind-down's close*); or
       - it closed itself (its closer's `by` its own id) after the person's wrap-up, or, marked, left on
         its own naming nobody after the person wound it down, its `wind_down.by` the person where a
         later send of the person's cleared its `wrapup_by`, read by its `wind_down.at` against the stop
         time's stamp as `wrapup_at` is (TD-1895). The manager (`work.manager_of`) carries no member's mark
         (§4.9a *The manager is not marked*; an inert one changes nothing here) and reads by its `wrapup_by`; an unmarked record reads as before. A tick's close for any
         other cause names nobody, as before; such a close after a session's wind-down reads as that
         session's, `other`.

       Otherwise it is `until` where one's `ended.why` or `closer.why` is the stop time's own word,
       `stop time`, as the tick writes it when it ends a record at its `run_until`, or where one
       whose end names nobody carries `wrapup_sent_at`, the stop time's own wrap-up stamp (§4.4a),
       as `wrapup_by` (or, where a person's send cleared it, a marked record's `wind_down.by`) is the
       person's. Otherwise it is `other`.

     It is removed as a wound-down team's is: by a crew session live again, by no id new, by `off`,
     by Start or by Dismiss — save a held part, `seats_held`, which no id new or Dismiss removes (below). A team whose reading turns *wound down* has its mark rewritten without
     `stopped`, its ids kept, and the rule above follows.

     **What follows** is the same under `ask` and `start`: the Inbox row *team start*, never a
     start.
     - For `until` and `other` the row is under *Needs you*, counted, and told on Telegram as the
       `ask` row is (§4.10), since no start follows under either setting.
     - For `person` it is under *Later*, uncounted and never told. The person's own Stop is not a
       question the home asks back, only a fact it keeps in view.
     - `off` writes nothing.

     A question's end on a stopped team still waits in the mailbox for the person's Start, as
     above, while the team's lanes are read. So does a question to a held seat (rule 3 *A stopped team's seats
     are held*, TD-1564: its team's last end the person's or the stop time's, whether the team reads stopped
     or wound down): the team's mark carries **`seats_held: {<seat id>: n}`**, keyed only by a seat
     `work.held_for` holds this pass (never the stored `stop_held`, a pass behind) with `n` at least 1, beside
     **`seats_held_by`** (`person` or `until`, the helper's word) and **`seats_held_at`** (the instant its first
     key was written, dropped with its last, kept through Dismiss), `n` the seat's `asks_waiting(home=…)`, the count rule 3's `asks` cause reads (a key of its
     own: the mark's `held` is rule 8's bound that held a start back, and the strip that drops `held` unless a
     start is due leaves `seats_held` standing). `seats_held` is recomputed and attached on **every** return of
     the mark's reading — lane news, a question's end, a ledger the pass could not read (the old mark kept),
     news still inside `WORK_SETTLE` — and where the reading would return none, a held seat with questions
     makes a **held-only** mark: `members` empty, `seats_held` alone, `repo` the seat record's, no settle, `at`
     the standing mark's where one stands, else the first tick that read a question waiting; stamped as any
     mark is (`_stamped`), so a stopped team's carries `stopped` and a wound-down team's does not. It is written
     under `ask` and `start`; under `off` nothing is written and the seat's card says it alone. The row and the
     team card's note add *· n questions wait on <seat name>* per key, the name resolved from the records
     the page or the graph holds (the seat's id where none is found; `work_note` is given the records). It makes the row no more pressing than
     the team's word does: `stopped.by` is read over the same ends as the hold (`work.stopped_by` leaves rule
     3's own seat closes out as `seats_held_by` does — one filter, TD-1564), so the two agree; a row with lane ids
     sits as it does without `seats_held` — by `stopped.by`, a wound-down one under *Needs you* — and only a
     **held-only** row reads the mark's own `seats_held_by` (a wound-down team's mark carries no `stopped`): for
     `person` under *Later*, uncounted and never told; for `until` under *Needs you*, counted. The questions of
     an `until` hold are told once on **Telegram** — for any mark carrying `seats_held`,
     with lane ids or without, whatever `on_work` says and whatever bound `held` names — on a notify row of
     their own, `held:<team>`, apart from the lanes' `work:<team>`, whose `began` is `seats_held_at`, its link
     and its snooze the team-start row's (`work:<team>`, `work:<team>|work`), so a snooze before the telling
     holds it (*<team> · stopped at its
     stop time · n questions wait on <seat name>* — *stopped* whatever the team reads, as the `held` stamp's
     words, since it says who ended the team; *n* the total and the seats joined by *and* where several
     are held), never again for a rising count or a second seat. A held-only mark never starts the team, under
     any `on_work` — neither the tick's start nor `work_start` with no lane ids, which answers `started: false` before it
     refuses a stopped mark and before it takes the mark away (the row's **Start** for a team with nobody live
     is the team card's Start, run by the client, which starts the team and lifts the hold; only `work_start`,
     the runs-on path, is guarded) — and under `start` its row ends *· not started: questions alone start no team*.
     **Dismiss** clears a row's entries and leaves its held part — the mark becomes `{at, repo, members: {},
     seats_held, seats_held_by, seats_held_at}` with `stopped` kept where it stood and `questions` dropped — which no press but the Start, or the
     questions closing, takes away (`clear_work` on a held-only mark answers `cleared: false` and leaves it) —
     the questions still wait, so a dismissed count would only come back on the next tick; a held-only row
     draws **Start** and **Snooze** alone, no Dismiss.

     **A team with no record** carrying its badge (defined and never started, or every record
     Forgotten) has no lane on any record. `sessionorc`'s own code reads no definition, so the home cannot read
     that team's lanes; the client, which reads the definitions, says what they hold.
     - Its reading is `teamrun.lanes` (§4.5a team card **Start**, *What the lanes hold, before the
       start*), with *n* the **distinct** ids its lanes match (an entry two roles take counts
       once). It is read at most once in `DEFS_TTL` on the page, and once per run of
       `ao team list`.
     - It draws the team card's note, `ao team list`'s line, and, under `ask` and `start`, an Inbox
       row under *Later*, uncounted and never told: *dc-grind · stopped · its lanes hold 1 entry:
       TD-119*. That row has **Start** and **Snooze** (kept in the attention store as a new row
       kind, `lanes`, its `sid` `lanes:<team>` as the mark's row's is `work:<team>`, which
       `attention_snooze` accepts as it accepts `work`) and no Dismiss, since nothing is stored to clear.
       It leaves when an **unattended** record carries the badge; a person's own session in the
       team does not take it away.
     - It makes no start. There was no earlier reading for an entry to be new against, and a first
       start from a definition is a person's press (§4.9 *A member renamed or removed in the
       definition*).

     A team whose members were renamed still has records under the old names. So it is a stopped
     or a wound-down team as its records read, and not this case. TD-781's own incident (records
     gone after the Start that rewrote them) is read either way: as a stopped team if its records
     stood, or by this row if none did.
  9. **Finished is the home's reading** (`sessionorc.work.finished`, which the page's *concluded*
     returns; the tick's `_finished_pass`). Whether a team had finished was the manager's judgement
     (§4.9a *The manager runs the stop itself*), and a manager judges from what it remembers; every
     fact it needs is on the records, so the home reads it: a team is **finished** when every
     unattended live session carrying its badge that is not a seat and not the manager is finished
     as §4.9a defines it — `out_of_work` on the record and `idle`, `exited` or `closed` — none of
     them carries `restart_wanted` (that one is rule 2's, and a team with a restart wanted is not
     finished), its seats are `idle` or gone, and its manager, when live, is `idle`, declared or
     not — where `idle` in this rule is an idle record with no live subagent and no live background shell (§4.2 *Working on its
     own*, TD-734, TD-761). A team whose only unattended live sessions are its seats and its manager is finished too:
     nobody is working and nobody has anything to take. An interactive session in the team is a
     person's and counts for nothing, as everywhere (§4.9 *A person in the team*). **The reading is
     made from the records and nothing else**, since the policy, `sessionorc`'s own code, reads no definition (§5
*Who reads them*): a seat is
     a record with `seat`, the manager is the record the team's other records list in
     `controllers` and that holds `control` — as `team_groups` finds it — a person's is
     `unattended: false`, and a team with no such manager (a person leads it) is read with nobody
     to tell. It is **derived on every tick from the records and never stored as a fact**, and it
     is the one the page's *concluded* draws (§4.5a *team groups*): one function, `finished`, in
     `sessionorc`, answering `{at, restart, names, why}` — it holds when `why` is empty, and `at` is
     the latest declaration counted, none where nobody declared — or nothing for a team with no
     unattended session live, the clients calling it with the same records, so the card and the
     tick never disagree. Where a lead under the manager also holds `control` and is listed
     (manager → lead → worker), the manager is the one no other such record controls, and the
     lead is a member. **Which members count.** An ended (`closed` or `exited`) record carrying a member's `wind_down` mark (on a record that is not the one `work.manager_of` names; a `wind_down` on the manager's record is inert here, read only by the one-record readings, §4.9a *The manager is not marked*) is passed over,
     as a sat-out one is, and a live one is a clause, *<name> winding down*, so the reading holds only
     once every marked member is gone (§4.9a *A wind-down closes its members*, TD-1895). A live member with `out_of_work` is finished; a
     `closed` or `exited` one with `out_of_work` is finished too; a member `exited` with `pane`
     true and no declaration (rule 1's crash), or `exited` or `closed` with `restart_wanted` (rule
     2's), **blocks the reading** until that rule has acted, since a team about to have a member
     back is not finished; a live member that is **waiting** on the person (§4.9a *Waiting is read,
     never declared*) — the person inbox holds an open `ask` or `steer` from it about a reference —
     **blocks it too**, declared or not, its clause naming the reference and the bound, so
     `finished` reads the person inbox's open entries beside the records; so does a live member
     holding a **waiting claim on a reader** (rule 5's second kind, TD-854): a claim declared on its
     own record, still `claimed`, whose `pr` or `review_pr` is the PR of an `ask` of its own that a
     seat of the team holds in `prs_waiting.asks` (§4.9b *The reader*) — read from the records,
     the seat's asks and the member's claims, which the tick's view of a record carries as the
     page's does, so the page and the tick still read one thing — its clause *grinder-ao-1 waiting
     on techlead-ao-1: #2049*; and the wind-down taken back after the manager was told (below) reads
     the same wait as the person's. A wind-down under it would
     close the reader with the team, and nothing starts a wound-down team for a held PR or its
     findings — rule 8 starts one on lane news alone — so the PR would sit with nobody to read it
     and nobody to fix what the reader finds; any other dead record is
     passed over, as *concluded* passes it over; and a record the current flow sat out
     (`closed_for: {why: sit_out}`, §4.9c), or whose run ended with it (`run_ended`, §4.9), is passed over whatever it declared — rules 1, 2 and 7
     never recreate it, so a `restart_wanted` on it would otherwise block the reading for good.
     `restart` is true when any counted member carries `restart_wanted`: the page reads
     *concluded · restart wanted* then, mixed with declarations of `out_of_work` or not, and **the
     tick winds down only a team whose `restart` is false** — one that wants another run is rule
     2's. **What the tick does with it.** When the reading has held for **`FINISHED_SETTLE`** (ten
     minutes, a clock the home keeps in memory per team from the tick the reading first held,
     dropped the tick it stops holding, so a restart of the home starts it again as rule 8's
     `WORK_SETTLE` does: a finished member may claim again on rule 6's news, and a standing manager
     whose round has the wind-down in hand makes it) the home **winds the team down itself** — and it
     **holds no wind-down for an entry a declared member has not been told of**: rule 6 tells on
     the tick an entry matches, inside this rule's settle, and the cases it does not tell in —
     gated, wrapping up, past its stop, suspended, over its balance line — are each a reason the
     member is not to be started into it, and leave the id out of `lane_seen`, so the wound-down
     team finds it by rule 8; a hold would make this rule a second reader of the lane —: the
     members' half is `ao team stop --close`'s (§4.9a) — each finished member is closed under the
     wrap-up's own safety check, one with uncommitted or unpushed work left open and the Inbox row
     it is after any wrap-up — and the manager's half is this rule's own. The manager, if live and
     on the home, gets **one** send of fixed text, *[shiftlead] your team is finished: every member
     has declared. Make your last acts — `ao progress none`, the note to the person — then `ao
     close` yourself*, typed only into an idle composer as rule 4's line is, and
     `finished_sent_at` on its record says it landed (§4.3's list of the home's fields). From that
     send on the reading is no longer asked of the manager, whose last acts are work:
     `WRAPUP_GRACE` after `finished_sent_at` it is closed once `idle` and clean, with
     `closed_for: {why: finished, closed_at}` on its record as rule 2 marks its close; one that is
     never idle, or is `needs-you` or `limited`, is left as it is and is the Inbox row *manager did
     not close*, under *Needs you* — drawn from `finished_sent_at` past its grace on a live record,
     nothing more stored. A manager that closed itself, as the line asks (`closed`; one that
     `exited` is rule 1's or a person's kill, and is left) gets the same mark on the tick that
     finds it gone, by a step that runs ahead of rule 3's fill in the tick (§4.9a *The manager is not
     marked*), so the team reads *wound down* without its declaration. **A member live and
     not finished after the send takes the wind-down back** — one working, one that never
     declared, one that now wants a restart, or one now waiting — on the person, or on a reader for
     its own PR (above) —: `finished_sent_at` is removed and the reading is
     asked afresh; a member left open with work is still finished, and is closed the tick its work
     reads pushed, its manager live or already closed, with nothing said again: a team whose
     manager carries the mark was announced. A manager on a node gets no line and the close alone,
     routed as rule 2 routes one, and waits for the link. **The announcement the manager did not
     make** the home makes: one `system` note to the person with the two lines §4.9a asks of the
     manager, and the lines §4.9a *The home's note says more* adds — the pull requests in the
     members' `progress` entries reported `done` with a `pr` since the team's start, the start
     being the earliest `created` among the team's records that are neither superseded nor
     forgotten (§4.9a's own list is the manager's, from `gh`; this window is wider than a mark's
     run, §4.9a *A mark counts for its run only*, and is kept so: an earlier run's records only
     add pull requests to the list, never hide one), and each member's `out_of_work.why`
     — written on the tick the manager is closed or found closed (for a team with no live manager,
     the tick that closes its last member; where one was left open with work, the tick that finds
     the last one gone, whoever closed it — that the note is owed is kept in memory per team from
     the settle, as the settle's clock is, and dropped the tick a member is at work again), and
     only when no `note` from the manager reached the person inbox after the reading first held, so
     a team that dissolves is never quiet and never told twice, whoever ended it. **Then the card
     reads *wound down <t> ago · by the tick*** — `wound_down` and rule 8's reading skip the
     manager as they skip a seat when its `closed_for` says `finished`, since the premise of this
     rule is a manager that never declared — and rule 8 watches its lanes as after any wind-down. The same conclusion's closes mark each of the
     team's run-only records, the finished live ones it closes and any dead one not yet marked,
     `closed_for: {why: run_ended}` (rule 8, TD-1149).
     Seats are not this rule's to close: an idle seat closes under rule 3's grace, and a Start
     closes it. An interactive manager, or member, is a person's: never typed at, never closed,
     and not counted (§9 invariant 5). Not while a member is gated: a paused member has declared
     nothing, so the team is not finished, and nothing here reads the gate. A node's member is
     closed as rule 2 closes one, routed over the link, and waits for the link. **What this leaves
     the manager**: a manager on call has no cause in a finished team but a question to it,
     which fills it as any seat's does, so the wind-down is the tick's alone; a standing manager's round still ends the team
     when it sees the same reading first — the
     sequence is one code path — and its brief says the reading is the records' each round
     (`ao team status --json`, §4.9) and never an earlier round's; what it may not do is keep a
     finished team live by not saying so.
     **A wind-down's close** (TD-1895, §4.9a *A wind-down closes its members*). The same pass closes,
     on every tick at the home, each live unattended record carrying a member's **`wind_down`** mark (stamped by
     a Wind down's wrap-up send once submitted, or by `mark_wind_down` on a finished member sent nothing — a person's
     press or a session's), that is not a seat and not its team's manager, once it has settled — `idle`
     as this rule reads idle, and the mark's `waits` false, or a turn ended after the mark (`turn_at`,
     the same clock) with the record idle since for `SEND_STALL_SECONDS` (measured on the home's clock
     from the first tick that read it idle after that turn, and started again by any tick that reads it not idle), or `WRAPUP_GRACE` past the mark (on the home's clock, from the first tick that read the mark) — under `_finished_close`'s check, with closer `{by: tick, why: wind_down}`, **whether or not
     it declared and whether or not the reading holds**: the presser's word is the ending (§4.9a). It
     runs **first** in the team's pass, and the members and their views are read again after it, so a
     member it just closed is never read as one at work. One left open with work is closed the tick its
     work reads pushed; one on a dialog is left open and named, never killed. It needs no
     `FINISHED_SETTLE` (the press is not a reading that could stop holding) and is never taken back by
     a member at work (that member is simply not settled yet). Where any member of the team carries a
     mark of this run (§4.9a *A mark counts for its run only*) whose `by` is the person, this rule writes no note, and owes none (`_finished_owed` is not
     written for such a team). Where only a session pressed it, `_finished_tell` writes the note in a
     wound-down team's words (§4.9a gives them) where it writes today — at the manager's close, this rule's or
     one found after the line, and, with no live manager, on the tick whose `wind_down` close leaves no live
     marked member, seats not counted — under its check that no `note` from the manager has come since `since`,
     its `since` the earliest `wind_down.at` among this run's marks; `_finished_owed` is never written for a
     team with a member's mark of this run, and an entry written before the press is dropped once the pass
     finds one; where the last marked member is closed by another hand (a `--close`, a person's Close) none is
     written. With no live manager, the reading-held path writes nothing for a team with a member's mark of this
     run, so a declared member the press did not reach, closed by this rule after, brings no second note. While a marked member stays open the reading carries its clause and a live
     manager is neither told nor closed. A manager the reading then finds alone is told and closed as
     above — `FINISHED_SETTLE` from the last member's close, then `WRAPUP_GRACE` — the line in a
     wound-down team's words — *your team was wound down by <presser>; its members are closed*, `<presser>`
     from this run's marks (§4.9a) — since its members may have closed undeclared, and its close carries
     `wound_down_by` (§4.9a *The manager is not marked*); after the line, the check that takes the manager's
     wind-down back passes over a marked member. Every pass that holds off a record under a wrap-up
     reads one predicate, `winding` (`wrapup_at`, `wrapup_sent_at` or a `wind_down`), rule 7's changed-brief restart
     (`_brief_restart`), rule 1's lost-brief replay (`_lost_brief`) and its restart (`_crashed`), and rule 2's
     wanted restart (`_wanted_restart`) among them, so none of them restarts a marked record.

  10. **The cadence check** (`sessionorc.cadence`; the Inbox row from `ui/inbox.py`
     `cadence_marks`). The script's verdict needs no reader, so the home runs it, not the
     manager. A `done` whose PR's required checks had failed or were still running was refused at the
     declaration (§4.8 *A `done` with a PR is told what its checks read*, TD-637, TD-658), so what
     reaches this rule is a PR green or merged when declared — a later push that turns it red is this
     rule's *fail* — and a derived `done`; an entry still carrying `ci: pending` from before TD-658 is
     cleared by this rule's read at that head, as it was. The script's `ci` row reads an open PR as
     the declaration does: where its base branch requires checks, it judges those and `cadence/precheck`
     alone, and a run nothing requires that failed is a note, not a *fail*. A base that requires
     `cadence/precheck` and nothing else counts here as one that requires no check (§4.9c *What the forge
     itself refuses on main*), but a head with no such status is *unknown* there, `precheck` set or not. A
     merged PR, and an open one whose base requires no check, is judged on every run on its head. With nothing required the
     declaration takes every run too and names no failure as not required, so only a merged PR can
     *fail* here on a failure its declaration named as not required: one declared while open against
     a required set and read by this rule after the merge. For a supervised member, not a seat, each `progress` entry `done` carrying `pr` —
     declared or derived, so a PR merged from the member's branch is one too (§4.4 *Repo facts*,
     `reports.derive`) — that the record's **`checks: [{pr, at, sha, verdict, failed, told, row,
     merged, read_by}]`** (home-owned) does not hold at that head is checked **at the home** on
     the reports' five-minute cadence, detached as `seat_count`'s read is: the script run `--json`
     in the registry root the record's `repo` names, at the home (a node's member's checkout is at
     the same absolute path, §4.4a; a path the home cannot see, or a root without the script — a
     repo not on agent-cadence — gives no reading), one PR per run; its exit of 2 (no such PR) ends
     the reading, and an `unknown` verdict is kept and read again on the next cadence, nothing
     told. The entry keeps the head it was read at, so a PR whose head moved is read again: the
     head and the PR's state are read from the repo's PR reading (§4.4 *Repo facts*: its open PRs
     and those it saw close, each with its head), so a PR is asked no more often than that reading
     reads it, and only a PR the reading lacks is one `gh pr view` before the script; a head
     neither can give is no reading. A merged PR's head no longer moves, and nor does one closed
     unmerged, so its entry carries `merged` or `closed` (a PR found closed at the head it was
     read at is marked so with no second run) and a settled read of it stands with nothing asked,
     until the member's own new `done` names the PR — so a PR reopened after it was marked is read
     again only at that `done` (a derived entry is written anew at every derivation, so its date
     is no report). Of the PRs waiting, the one longest unread is looked at first. A pass takes
     `told` away with `row`, so a fail after it is a first fail again. **`pass`** writes the entry
     and nothing else. **`fail`** the first time for that PR — `told` empty — is one fixed line to
     the member, rule 5's two ways: typed into the idle composer of an unattended member on the
     home's own host (never into an attended session, invariant 5: it is told by the clause),
     *[shiftlead] PR #842 failed the cadence check: review, ledger — fix it, then report `ao
     progress done TD-257 --pr 842` again*, the row names from the script's `rule` field and never
     its `detail`, and on a working member the clause at the end of every `ao` reply, *(PR #842
     fails the cadence check: review, ledger)*, read at the home as rule 5's is; `told` marks it.
     **The second** fail of the same PR — read again at a new head, or after a new `done` names
     it, and still failing — or **a fail read on a PR already merged**, which no re-report cures,
     is the **Inbox row: cadence check failed** (§4.5a), under *Needs you*, counted, `#842` a
     link, the failed rows named, and `row` on the entry; a later pass removes the row and leaves
     the entry as the record of what was read. **A PR closed unmerged** asks nobody: its fail is no
     line, no clause and no row, and a row an earlier read set goes once the entry is `closed`.
     Nothing can cure it, since a PR closed on purpose (a moot lift, a filing PR found moot) gets no
     review a reader would pass, and its member's `done` or `drop` already said it is over. **The `review` row is still self-attested**: the
     script proves the comment was posted before the merge, not that it was honest, and the home
     adds beside the verdict what it alone knows — *read by techlead-ao-1* when a mailbox it holds
     has an `ask` carrying `pr: 842` with a reply from the seat on its thread (§4.9b *The
     reader*), *recorded* otherwise — and never says *verified*; the reader is kept on the entry
     as `read_by` the first time the reply is seen, since mail is pruned and the read is not. `ao
     status -v` prints the record's last check per PR; a member on a node is checked as any (the
     script runs at the home) and told by the clause alone, as rule 5 tells it. **Not this
     rule's**: a PR from a session with no `progress` entry naming it (a person's anchor — the
     cadence is theirs to run). **The gate is agent-cadence's `check_cadence.py`** (§5 *The seams*; [ADR 2026-10-25](../decisions/2026-10-25-shiftlead-requires-dev-cadence.md), *Decision* 2; TD-1011): `check_cadence.py --pr <n> --json`, run in
     the checkout (`cadence.check`) — in a repo that pins agent-cadence (dev-cadence TD-129) the pinned tree's,
     through the resolver (`agent-cadence run check_cadence.py`, §5 *How the readers find agent-cadence*), and
     only in a repo that keeps synced copies its own `scripts/check_cadence.py` — its rows kept as above, and a run that does not end in the script's time is no
     reading. There is no `gate:` key and no repo without a gate: a repo that lacks the script is
     unserved (§5), so the home runs no gate there and its review stage never merges; the Repo page
     and `ao doctor` say *unserved: no gate*, and nothing is written on the record.
  11. **Merged without its read** (`sessionorc.held`, the tick's `_held_pass` and `_held_line`;
     the Inbox row from `ui/inbox.py` `held_mark`). `ao pr held <n>` is the author's own read of
     its record's `review` against the PR's files (§4.9b *The reader*); whether a held PR merged
     without the reader's reply, the home checks. For a supervised member whose record carries
     `review`, each `done` with a PR — the member's own word or a derived one, since a declared
     `done` stands in a derived one's place (§9 invariant 10) — is read at the home once the PR
     has **merged**: the PR's changed files and its merge time (the paginated file list `ao pr held` reads,
     renamed files' old names matched too, TD-1804, and `mergedAt` by its own call, five PRs a pass on the reports' cadence, the longest unread
     first; a PR not merged yet is read again, a settled one no more — kept in memory, so a
     restarted home reads each once more, and a PR merged longer ago than half the mail's
     retention is settled unjudged, since the reply that would clear it may be pruned — in the
     record's registry root at the home; the matching lives in `sessionorc.held`, where `ao pr
     held` reads it, since the package rule runs one way) against the record's `held:` globs; a
     PR touching none is not held, and the reading ends. A held one looks for its read **in the
     mail the home holds**, link by link (`review_links`; the one-reader form is a chain of one,
     §4.9c *What this replaces*): the PR is **read** when **every link whose paths it
     touches** has, on the thread of an `ask` of the record's carrying `pr: <n>` addressed to that
     link's reader — the seat, by its name, the match `ao pr held` makes (`addressed`) — a reply
     from that reader, whatever it says, since a reader answers `pass`, `merged` or `findings` and
     never stays silent (§4.9b); **or** one such thread holds a reply with the verdict `merged`,
     since only the last reader holding the PR merges it (§4.9c); **or** one holds the person's
     reply, where an ask went up past its bound and the PR became the person's, the rest of its
     chain with it (§4.9c *What this replaces*); for `reader: person`, the same `ask` to the
     person, replied by the person alone. So a chain's PR merged after its first reader's `pass`
     and before its last reader's reply is a crossing, as a one-reader PR merged before its reply
     is. `held.read_by(s, pr, files)` walks `review_links` against the PR's files, `addressed` (in
     `sessionorc.held`, re-exported by `shiftlead.review`) matching each reply's sender and each
     ask's addressee to a link's reader; the older `{reader, held}` reads as before. The mail read
     is the record's own — its `ask` in its outbox, the reply in its inbox — and, since mail is
     pruned, the `read_by` rule 10 kept on the PR's `checks` entry — one sender, so for a chain
     the read of the one link it matches, and once mail is pruned a chain keeps that link's read
     and no more. Neither found, **fifteen minutes after the merge** (`held.GRACE`: the reader
     merges first and replies after, and the home may read in between), is a crossing, written to
     the record as **`held_missed: [{pr, at, paths, told, dismissed}]`** (home-owned): the member
     gets one fixed line, rule 5's two ways — typed into the idle composer of an unattended member
     on the home's host, else the clause on its next `ao` reply, said once, `told` marking either
     — *[shiftlead] PR #845 touched held paths (`src/sessionorc/agent_tick.py`) and merged without
     the techlead's read — a held PR waits for `ao msg --kind ask --pr <n> <seat> "…"` and the
     reply before the merge* — and the person gets one `system` note, FYI and uncounted, naming
     the PR, the paths and the member, since a gate was passed and the person should know each
     time; the **second** crossing by the same member — two entries on `held_missed` not
     `dismissed` — is the **Inbox row: merged without its read** (§4.5a), under *Needs you*,
     counted, each `#<n>` a link, Open the member, Dismiss marking the entries `dismissed`
     (`clear_mark`; they stay, so no PR is a crossing twice). The home undoes nothing: a revert is
     a person's word, or the reader's finding on a later thread. **Not a crossing**: a PR the
     reader merged itself, which replied; a PR whose record carries no `review` (a person's own session's); a
     PR merged before the record carried `review`; a files read that failed — no reading, read
     again next cadence, never a crossing by default. A node's member is read as rule 10 reads
     one.
  12. **Conventions relayed** (`sessionorc.conventions`, the tick's `_conventions_pass`).
     agent-cadence's SessionStart hook prints the new entries of `docs/cadence-changes.md` to a
     session that starts, so only a session that outlives a change needs telling, and the tick
     tells it as rule 6 tells lane news. For each registry root at the home whose checkout holds
     `scripts/cadence_changes.py` (in agent-cadence's source `files/scripts/cadence_changes.py`, §5 *The seams*; in a pinned repo the pinned tree's, run through the resolver, §5 *How the readers find agent-cadence*, which reads agent-cadence's own changes, *In a pinned repo* below) — every served repo's — the home runs it `--json` on the reports' cadence — it reads
     the file as merged, `origin/<default>`, as rule 7 reads a brief's file — taking each entry's
     `heading` and `landed`; a root without the script, or whose origin has no default branch
     (exit 2), gives no reading. On each supervised member record of that root, not a seat (every
     fill starts cold, and the hook tells it) and not finished (`out_of_work`: never sent to, and
     its next start is told at its start) and not `scheduled`, `exited` or `closed` (it runs again
     as a new record, which the hook tells), the home keeps **`conventions_seen: {at, headings}`**
     (home-owned), written at the first reading after the create as the headings whose `landed`
     is at or before the record's `created` — an entry whose `landed` the script could not read
     (`None`: the `git log` call failed or timed out) is left for the next reading — and when
     that reading or a later one holds a heading `conventions_seen` does not, landed after
     `created`, the member gets **one `note` from `system`**: *docs/cadence-changes.md gained 1
     entry since you started: "2026-09-29 — a review comment's first line carries the verdict" —
     read it on `origin/main`, then go on* — each as the script's `date` and `title` fields give
     it, three at most and *and n more*, nothing a session wrote — and the headings join
     `conventions_seen`, so each is told once. It is mail: the doorbell wakes the member under
     every rule the doorbell has, one unit of the wake budget, and a node's member is reached as
     any mail reaches it. A member restarted by any rule starts with no `conventions_seen`, is
     written afresh at its create, and the hook has told it. **The manager's `relayed.json` is
     gone**: nothing reads it, and neither the preset nor this repo's supplement names the step.
     **In a pinned repo** (TD-1025) the changes are agent-cadence's own and arrive by a bump: the
     repo carries no `docs/cadence-changes.md` once migrated, and the bump PR's body lists the entries
     between the two pins for its reviewer alone (dev-cadence's private plan *2026-10-25-pinned-not-synced*, *Decision* 7). **The script reads
     them, not the home**, and the home's call is the same: the resolver runs the script from the tree
     of the *checkout's* pin (§5), and the script reads the pin on **`origin/<default>`**
     (`docs/cadence.toml` there, as rule 7 reads a brief's file) and the `cadence-changes.md` of the
     agent-cadence commit it names, from the launcher's cache, never the repo: the commit's tree on disk
     first, `trees/<commit>/`, else the launcher's bare clone of the source, `sources/<the first 16 hex
     digits of the source's sha256>.git`. It imports none of the launcher's code: it finds both by the
     cache's layout, which is the launcher's frozen interface, and makes its own clone or fetch under the
     cache's one lock, `lock`, so a change to that layout or to the launcher's patterns is made in the script too
     (in a tree with no pin on origin it reads as today, the repo's own file; run from inside the checkout it reads, as that checkout's synced copy is, the pin on origin is
     not read: origin's file is the repo's own path as today, so once migrated it gives none, never exit
     2, in `--json` and `--hook` alike, with no *behind* line; that copy runs only while the main
     checkout is unpinned, since the hooks run the main checkout's pin, so a worktree branched before the migration runs the pinned tree's script once the main
     checkout pins — in a session ShiftLead starts, or on the seed's current SessionStart line; under an
     older line nothing runs, or the worktree's own copy, which says nothing (dev-cadence TD-149) — and
     the wordings below for it stand), the lock taken only to clone or fetch (origin's pin commit in neither the trees nor the clone),
     non-blocking with a 20-second deadline, a miss exit 2 — the walk's reads take none, as
     `--hook`'s do; `source` and `ref` both come from origin's `[agent-cadence]` table, parsed with `tomllib` and
     checked by the script's copies of the launcher's patterns, a table that fails either read as no pin; the clone is origin's source's,
     and a walk commit naming another source is skipped as one the cache lacks.
     In `--json`, when origin's pin commit has no tree on disk and is not in the clone, it is one fetch of the source bounded at 60 seconds (the cache's lock is held for it,
     so this bound, not the launcher's 300, is what other launchers on the machine may wait), or with no clone one clone at the launcher's bound, once a run; one that
     fails, or after which that commit is still absent, is exit 2, no reading this pass (an earlier
     commit of the walk the cache lacks is skipped, never fetched for); its `ref` stays the repo's
     `origin/<default>`; and a pinned root's run is bounded at the resolver's tree bound
     (`cadence.TREE_TIMEOUT`, 330, which covers the lock's 20-second wait and a first clone's 300 seconds together, a fetch being 60; a first clone that
     overruns the bound with the walk is retried on the next pass, which finds the clone made, accepted) rather than the 180 seconds an unpinned one keeps, a run past it no reading — per call: the
     resolve that finds the tree is bounded on its own, so the first pass after a bump may spend both. A source that cannot be reached is tried again on each pass, each costing that root, and any launcher
     waiting on the lock, up to the fetch's 60 seconds, or a
     clone's 300 while there is none; passes never overlap (the tick starts one
     only once the last is done), so it delays only this rule, which is accepted.
     Its `--json` keeps today's shape, each `landed` being when the entry reached the repo — the commit
     time, on `origin/<default>`, of the commit whose pin last brought it in (the migration's merge, a bump's, or the adopt
     commit of a repo adopted pinned, which plays the migration's part throughout). It is read in one walk: the first-parent commits that change `docs/cadence.toml` on
     `origin/<default>`, oldest first (so a bump merged with a merge commit lands at the merge), each pinned commit's file read once — the walk assigns `landed` only; the
     entries listed are the headings of the file at origin's current pin — each heading given the commit where it last
     came in — the first of its latest run of presence in the walk — so an entry withdrawn by a
     rollback and brought back lands again at the rebump, and a member created inside the rollback is
     told it, while one that already holds it in `conventions_seen` is not told twice. A commit in the walk that has no `[agent-cadence]` table, a ref that does
     not parse, a pinned commit the cache cannot give (a force-pushed source), or one lacking
     `files/docs/cadence-changes.md` is skipped, and a skipped commit neither starts nor ends a run: runs are over the readable commits, so a
     heading first present at a skipped commit lands at the next readable one — later than it came, a
     member created between the two told what its SessionStart hook may have printed, accepted. So `conventions_seen`, `created` and `sort` are read
     exactly as above, and a member that outlives a bump is told what the bump brought. Every entry the
     retired copy carried lands at the migration's merge: a member whose `conventions_seen` was written
     from the copy holds those headings already, and one created before the migration whose first
     reading falls after it — a window of one reading — is told them in one note, three named and *and n more*. The window is that one reading — or a first reading taken from a lagging, unpinned checkout, which
     gives none — however long
     the checkout lags: `sort` only adds to `conventions_seen`, so an empty reading from a lagging
     checkout clears nothing, and a member created after the migration holds those headings untold as
     landed before its `created`. One script serves both ends. Its `--hook` keeps today's
     rule, a heading of origin's file not in the worktree's own, or dated within its 14 days — or absent from the file of the pin before the oldest bump commit within them
     (a first-parent commit on `origin/<default>` whose `docs/cadence.toml` names another `ref` than its
     parent's readable pin — so the migration and an adopt, whose parent has none, are never bump commits — by committer date — a settings edit to the same file is passed over), so the entries of
     every bump in the window, written long before it, reach a session started after it (one `git log
     --first-parent --since` of the file, each commit's `ref` against its parent's, one `git show` of the
     oldest's parent's file, one read of the cache); where the cache lacks that parent's pinned commit the clause adds
     nothing —
     less its per-worktree marker: origin's file is that of origin's pin, and the worktree's own is its pin's (the
     tree on disk, else the clone's object), or, in a worktree branched before the migration, its retired copy
     (while origin holds no pin, a worktree's pin is not read and the unpinned rule stands: the migration
     PR's own worktree, which has lost its copy, is printed every entry once, with that rule's line that its
     `docs/` are behind), so once merged a migration tells only what it brought and a bump what it brought, with no walk of
     every pin commit, only the bump lookup above; a
     worktree whose own file cannot be read is told only what is dated within the 14 days.
     Its *behind* line is the worktree's pin against origin's (*this worktree pins `<old7>`, `origin/main` pins `<new7>` — rebase; `agent-cadence path cadence.md` prints the path of the rules it runs now*, before the migration *this worktree carries its own copy; `origin/main` pins `<new7>` — rebase*, and
     before an adopt *this worktree runs no agent-cadence; `origin/main` pins `<new7>` — rebase*),
     printed when the two pins differ unless the clone proves origin's pin an ancestor of the worktree's
     (a clone lacking either commit proves nothing, so the line prints), entries or none, once per worktree per origin pin
     (the pin joins the marker, printed or not). It fetches no source (the repo's own fetch,
     TD-044, as today) and takes no lock (its child is stopped at 25 seconds; reading the clone's
     objects needs none), so a commit the cache lacks says nothing there: a session starting while the
     cache lacks origin's pin is told nothing but its *behind* line, and the home's
     first reading, after its `created`, records those headings untold — accepted, as the checkout's lag is — while a member that predates
     the bump is told by the home; the heading's format stays agent-cadence's (its parity row), never parsed a
     second time here. That reading is agent-cadence's change, filed in its ledger; ShiftLead's half is
     the note (TD-1046). Since the repo holds no file, and a member's worktree branched before the bump
     resolves the old pin, **a pinned repo's note carries each told entry's `body`** (agent-cadence holds
     an entry to three lines; the note names three at most, each body's lines joined by a space, a body over 300 characters cut to its first 300 and *…*), and names the file by the resolver's typed command (§5 *The seams*,
     as the brief slots name the gate): *agent-cadence's cadence-changes.md gained 1 entry since you
     started: "2026-10-27 — …": <its body> — after rebasing onto `origin/main`, `<python> <launcher>
     path cadence-changes.md` prints its path; go on* — for a member on a node (`host` not the
     home's), whose container has neither path, the command is `agent-cadence path cadence-changes.md`,
     the link `ao host up` puts on its `PATH`. **The checkout's pin selects the script**, and
     the home never moves the checkout: while it is pinned before agent-cadence's change, or has not yet pulled the migration (unpinned, its copy reads a file origin no longer has),
     or holds a pin beside a `docs/cadence-sync.lock` (`cadence.pinned` false while the lock stands, so
     its copy is read, though the hooks, by `cadence.hook_pinned`, run the tree), the old script
     runs, gives no entries, and nobody is told — nor is a member created in that window told later of
     what landed before its `created`. Once the checkout's pin carries the change, every later bump is
     read from origin however far the checkout lags, so the lag matters once. Nothing warns of it, since
     the same pin's SessionStart hook tells a starting session nothing either; the home logs a root's empty reading (entries, none) at info, pinned or
     not, once per root while it lasts; no reading at all keeps today's line, now
     carrying its reason (every exit 2 prints one as its last stderr line), and a pinned root whose tree cannot
     be made, which today passes silently, logs *pinned, no tree: <why>* (the why from `cadence.tree`)
     once per root and line.
  13. **Stuck work** (`sessionorc.stuck`, the tick's `_stuck_pass`; TD-1470; Paul, 2026-11-06: *nothing asks
     whether open work has a live session able to act on it*). Every other rule acts on a session; this one
     asks of the **work**, each tick at the home, whether any live session is able to act on it, and where
     none has been for longer than its kind's wait it tells the person, naming why. It rings no session and
     presses nothing: each cause keeps its own cure (TD-1443's routing around, TD-1435's nudge, TD-1441's
     cap, TD-1434's held member), and this rule is the one alarm over all of them, so a cause nobody has
     named yet still reaches the person as the reading of the session that cannot act. It runs in the
     home's tick, which no seat runs, so a stuck seat cannot stop it; a home that is down runs nothing,
     and is drawn by the page itself (§4.6: its banner, *agent down on <host>*) and by the sends that missed
     it (*A send that did not land*, below).
     - **The work it reads**, three kinds (the third built by TD-3152), each with its **actors** — the
       records whose act moves it:
       - **An open question to a session**: an `ask` open in a session's mailbox (§4.10), a handed entry
         and a session's own ledger request among them; never a `steer`, which lapses to its default, and
         never one whose `to` includes the person, which is the person's, nor one a seat passed up to the person
         (`MailEntry.passed_to` is `person`: the seat's copy stays open only for its thread, as `asks_ids` leaves it
         out of an ask and `owes` of a handed entry, whose passed-up copy is the person's likewise). One a seat passed
         up to the director seat (§4.9b *The director answers what is passed up to it*) is read, as the director's
         open question: its one actor is the director (`passed_to`, `stuck.ask_actors`), never the seat that passed
         it, whose part ended with the pass: `asks_ids` leaves it out of that seat's asks, so nothing rings it for the
         question, and a seat passes a question up once; the director passing it on to the person takes it out of the reading. Every other's actors are
         its addressees. Each actor is walked to
         its newest record by `_successor` as a send's is (a seat: its current fill or its empty record) —
         an `ask` to two or more sessions is answered by either, so it is stuck only when none is acting.
         Wait:
         **`STUCK_ASK_AFTER`**, sixty minutes — twice `ROUTE_AROUND_AFTER`, so a question a seat could
         not answer has been routed around first (§4.9b) and one still stuck is one routing could not
         move: an addressee that is no seat, a seat the person's team pick holds, a session's own ledger
         request.
       - **A decided board line waiting on a session**: a work order `board:<key>` (§4.9a *What a
         session does with a decided line*), read from the lanes as `ao repo` reads them — joined first
         (`workorders.join`), so an order rule 6 routes to the design-first lanes, or to one designer, is
         that lane's and never the free-pick lanes' (TD-1900) — open while
         its line is open. Its actors are the records of every lane that takes it (a seat has no lane,
         §4.9b, so none is an order's actor, nor is a member its flow sat out, `work.sat_out`); a team none of
         whose members is live and that `work.team_wound_down` reads wound down, or `work.team_stopped`
         stopped, is read whole, by its `work_waiting` (rule 8) — one whose members ended otherwise (a
         crash, a restart ceiling) keeps each member's own state as its reason, the cure's name — where two teams' lanes
         take it, each team's, the reason the first's in `teams` order. A line no team's lane takes reads
         *no lane takes it* once past the wait. While the line has a **holder**, its holders are its only
         actors: each record that `mail.lease_holders(f"board:{key}", records, now)` returns over the
         records of the board reading's repo (as the lanes' peers are read) — a declared `claimed` entry on
         that ref, the record not `exited`, `closed` or `scheduled` (`mail._NOT_LIVE`), its `at` inside
         `LEASE_TTL` (§4.8 *A claim is a lease*), whatever its kind, a seat among them; two (a `--force`
         over a lease) are both actors, and its claim `at` is that `claimed` entry's. A claim that is no lease (a drop, a `done`, the
         holder's exit, a restart whose next run has not taken it up, a lapsed lease) holds nothing, and the
         line is back with its lanes' records — as the lanes read it, so a `done` before the close PR
         merges leaves the line to the lanes until it closes. An idle holder waiting on its PR's review or
         merge reads stuck past the wait like any (the close PR's precheck runs in its background shell,
         which is acting, §4.2 *Working on its own*); after the cut-over a line with no lease holder is read
         through its job, whose review stage holds the record while its PR is read (§4.9e *Rule 13*). Wait:
         **`STUCK_ORDER_AFTER`**, sixty minutes.
       - **An open pull request, after the cut-over** (TD-1572, built by TD-3152; Paul, 2026-12-10:
         since the switch-over each entry has one record and one holder, which is the simpler claim model his
         Hold on TD-1470 waited for). Before the cut-over no pull request is read (TD-1571). After it, every `open` row of a served
         repo's pull request reading is work, but a **draft** (parked on purpose: *no order while a draft*,
         §4.4), a **fork's** (`fork`: the person's alone, TD-1285, its Review row saying so; another login's is
         the person's too until handed over, and is *Left to the person*, below) and **one a
         board answers job carries** (its `pr`: the decided line is read through that job already, as
         §4.9e *Rule 13* says, so the pull request would be the same cause twice). An unserved repo (§5
         *The seams*) is the person's whole, and none of its pull requests is read. Its key is
         **`pr:<repo>#<n>`** (`pr:shiftlead#5163`), `<repo>` the `root.name` a `board:` entry's `repo` is:
         a pull request's number is its repo's own and the `stuck` map is the home's, so two repos' #100 are
         two entries. Its `stuck` entry carries `repo` as a `board:` entry does, `pr`, the number, and, where
         a stage record carries it, that record's `entry` and `stage`, which the row names, and `queued: true` where
         it is read against the sessions it waits behind (*It waits for a place*, below). It is read one of
         two ways, by what carries it:
         - **A pull request a record carries** is read against that record, the first of: an open stage record
           whose `pr` is its number (§4.9c *The stage record*); the unheld-pull-requests seat's open job
           record for it (`pr-<n>`, an audit's fix job among them, §4.9d); an audit's run record — one whose
           filing pull request it is while the home's gate on it runs (`filing_merge`), or one that has a
           holder and whose fix branch is its head (§4.9c *An audit may fix the docs itself*). Once neither
           holds, the audit's record carries it no longer. What each waits on is read from what the stage pass
           leaves (`stage_job_tick.pr_waits`, beside `board_waits`, by number, from each pass's whole reading,
           kept, dropped and, for a repo no team names, read with no team started, as `_board_waits` is
           (§4.9e *Rule 13*), so a pass that could not read the records keeps the last); a repo with no such
           reading yet reports none of its pull requests, since a carried one would read as nobody's. The
           first that holds:
           - **it waits on the person**: not read, since the person's card has it (*Left to the person*, below);
           - **it has a holder**: read against that session, its one actor, as any actor below, but while the
             holder has an open `ask` or `steer` of its own (in its `outbox`) about the record's entry or the
             pull request, by the same match as a question to the person (*Left to the person*, below), the pull
             request is not read: the question is the work, an `ask` read as one above and a `steer` lapsing to
             its default. One about the entry holds its lease too (§4.9c *Lost*, TD-2522). A request for an entry, in
             another repo or its own, is not such a question, here or for a session ahead (*It waits for a place*, below): it
             holds nothing of its sender's (§4.9c *Which questions hold a holder*; TD-3456, *designed, not built*,
             TD-3755). One the holder adopted (§4.10) is in the person inbox, so the pull request is left to the
             person already;
           - **the person's own live session holds it** (`persons_own`, by the holder test below): not read,
             since the person is already there. Any other session that test finds is no actor here: a record with
             no holder is read by its own reason below, which an idle session's old claim never replaces;
           - **it waits `merging`**, an audit's filing gate among them: *its pull request waits on the home's
             merge* (`merging`);
           - **it waits for its entry's `parts`**, as a design does whose standing Go was adopted before its
             pull request merged (§4.9c *A decision already standing is adopted*): no stage and no seat takes
             the pull request, so it reads *<TD-n> waits for its parts, and nothing takes its pull request*
             (`parts`);
           - **its entry waits** for a date, an event or a decision, on a stage record with no holder (`gate`, with the
             wait's words; §4.9c *An entry that waits is offered no session*), or
             behind an entry that still blocks it (*designed, not built*, TD-3768): not
             read, whether its team is started or not, since nothing is to act until the wait ends. The same holds while
             its record waits for another pull request (`gate` with `on: pr`, *TD-465 waits for #437*; §4.9c *A finished
             pull request that waits for another*; *designed, not built*, TD-4432): the one waited for is read by itself;
           - **it waits on nothing**: for a stage record, the first that holds of *<team> is not started*
             (`stopped`: the record's team not started, a Stop included), *<team> cannot run <flow>: …*
             (`cannot_run`, the team page's own words, §4.9d *A team that cannot run says why*), **it waits for
             a place** (below), and *the home has not offered <TD-n>'s <stage>* (`next`, which a stage waiting on
             logins unusable now reads too, the team page saying for what). For a job, `board_waits`' reasons read
             the same way over the seat's records, worded for this seat (*no team of <repo> is started*, *its
             review has not started*, *`<set>` cannot run unheld pull requests: …*, the seat's one place taken,
             which is *it waits for a place* again, and *unheld pull requests has not started on it*). One whose act is
             refused pass after pass, or whose start waits for a login, or whose review stage's model no login of its team's
             list offers, says that instead (`refused`, `login`, `cannot_run`; §4.9d *An
             audit's or a job's act that is refused pass after pass is said*; *designed, not built*, TD-4657).

           Each reason is `{state: "job", why, …}`, but a session's, which is that session's own reading.

           **It waits for a place.** A busy team runs fewer sessions than it has work: a stage holds its number, one
           where none is set, a team its `most` (§4.9d *Sessions at once*), the seat one job (§4.9d *How each one
           runs*), and a host what it has room for (§4.9 *Room on a host*). A pull request whose session would start
           but for one of these is in a queue, not forgotten, and the sessions ahead of it are what moves it.
           `pr_waits` reads this once every sweep of the pass is done, by the count an offer is held by
           (`stage_size.Room` over the records as the pass left them, with the pass's starts held for room in it):
           - **behind a start held for room** (`room`): its own start was held for want of room on its host in that
             pass, or a start so held has the place it waits for (a held start keeps its place in the numbers, §4.9
             *A held start keeps its place in the pass's numbers*). It is not read: nothing but the host's room moves
             it, and the Inbox's *waiting for room* row asks the person for that already, once for all of them;
           - **behind running sessions** (`queued`, with their addresses): its stage is at its number, and its
             **actors are the sessions holding that stage's records**; else the team is at `most`, and they are every
             session holding one of the team's stage records or audit runs; for a job, the seat's one running job
             session (`board_waits`' `busy`). It is read against them as any work against its actors, by id: while one
             is acting, the place will come free and the pull request is **not stuck, however long it waits**; with
             none acting it is stuck once the wait is past, the first one's reason its own. Two readings are this
             case's. A session ahead that has an open `ask` or `steer` of its own about what it holds (its record's
             entry or pull request, by the match below) counts as acting, as its own pull request would go unread.
             And an idle one's figure is its own idle start (`agent_common.idle_from`), not this pull request's open
             time: its turns are work on what it holds, so one that has just ended a turn after hours of work has its
             whole wait. The row says which kind of actor it is: *it waits for a place, and `<name>` <reason>*, an
             idle one's reason without *with it open*.

           **The end of the queue starts the wait again.** A place that frees is taken by the next pass, not at that
           instant, and a pull request that queued for hours would read stuck in between. So while it is `room` or
           `queued` its `stuck_open` entry is kept with `asked` set, as while it is left to the person (*Left to the
           person*, below), and the first tick it is neither moves `at` to that tick: the home has a whole wait to
           offer it.
         - **A pull request no record carries** — one a session or the person opened outside a flow, a
           cloud session's, another login's once handed over (§4.4 *What a hand-over gives*), and a seat's order
           before its job is written — is read against
           its **holders**: each record of the repo that `workorders.holds_pr` finds, the one test the red-PR
           orders and the Repo page's *held by <name>* use, so the two pages never disagree. A live record
           that has not declared itself out of work holds it when any of its `progress` entries names it
           (`pr:<n>`, its `pr` or its `review_pr`, whatever the entry's status or source) or its checkout is on
           its head branch; a lease is not asked for, since a session
           that opened it under `TD-n` and idles past its lease is still the one to act. Two are both actors,
           and a pull request only the person's own live sessions hold is never stuck (below). With no holder
           it has no actor, and reads the first that holds: where it is a pickable entry's work with no record
           (§4.9c *Ways in*; `stage_job.entries_work`, the set the seat's trigger skips), *the home has not
           offered <TD-n>* (`next`), or *it waits for a place* as above where the stage a new entry of its kind starts in
           (the way in, `stage_pass.offer_stage` with no record), or the team, is at its number, read for the
           started team its being pickable was read for; where it is the unheld-pull-requests seat's order (§4.9c
           *Built-in seats*), the seat's reasons as above, *no team of <repo> is started* and the seat's one running job
           among them; else
           **`{state: "pr", why: "nobody"}`**, *no session holds it and no flow carries it*. Whether an entry is
           pickable is asked for a started team (`pickable_on`), so with none started no pull request is an
           entry's work here: one the seat has an order for reads *no team of <repo> is started*, and any other
           the last, which is as true of it.

         **One whose entry waits is not read** (*designed, not built*, TD-3762; one a stage record carries is read as its record's `gate` is). A pull request no record carries that
         the reading's `pr_orders.entry_waits` names (§4.4 *A pull request whose entry waits is no work order*), held by
         a session or not, whatever its checks, is parked until its entry's gate lifts. It would otherwise read
         *no session holds it and no flow carries it* and make the card *needs you* over a date the person set. Its
         `stuck_open` entry is kept with `asked` set, as while it is left to the person (below), so the lift gives it a
         whole wait. One a stage record carries with no holder is left the same way, by its record's `gate` above, its
         `asked` set too. Any other a record carries is read as above: a session at work on it, a merge and a job are
         each still to act, gate or none.

         **Its clock.** Its open time is the latest of:
         - the pull request's **`updated`**: the forge's own, which a push, a comment and a review move —
           GitHub's `updatedAt` (`reports.OPEN_PR_FIELDS`) and GitLab's `updated_at`, which
           `_gitlab_reading` copies;
         - the end of its last wait on the person or for a place, the one instant the home keeps for it (*Left to the
           person*, below);
         - for one a record carries, the record's own instants — a stage or job record's `entered_at` and its
           newest `history` row's `at`, an audit run's `started_at` or its `filing_merge`'s `since` — and
           **its holder's claim `at`** on the reference the offer claimed for it (the entry, the job's, the
           run's `audit:` lease; `stuck.claim_at`);
         - for one none carries, the latest `at` among its holders' declared claims that name it. A derived
           claim's `at` is each pass's own and never counts, and a holder by its checkout alone adds none.

         So a move starts the wait again by the record's own row, and an offer, which writes neither a row nor
         `entered_at`, by the claim the home takes for the new holder: one offered a pull request that sat for hours
         has its whole wait to begin. The person's answer starts it again whatever it writes on the record: *Try the
         merge again* sets `merging` with no row, and **Offer it again** on a job's notice (§4.4b) clears its wait with
         none, and each has a whole wait from the tick that reads it waiting on the person no longer. No release is
         kept and no holder marker, which is what TD-1470's rounds kept finding edges in: a session outside a flow that
         lets go starts no clock, and a pull request untouched for longer than its wait reads stuck the tick its
         last holder lets go, on purpose, since nothing has moved on it for that long. An idle holder's figure is
         that open time, as an order's is its `stuck_open` `at`; an idle session it only waits behind gives its own
         idle start (*It waits for a place*, above). **A row with no readable `updated`** (a reading
         stored before the field was) is treated as a repo not read: nothing of it opens, and its entries stand as
         stored, until the next reading brings one.

         **Left to the person.** A pull request is not read while the person already has it, on its entry's card or
         on an Inbox row: one need for one entry. *Its entry* here is the one its stuck row would be drawn on: its stage record's,
         else the entry the pull request names in its repo's rows (`queue.pr_refs`), carried or not; one that
         names none has only its own number. A pass's lifts pull request (§4.4 *The sweep's lifts land together*) reads,
         in every served repo and whether or not a Queue item is drawn for it, the entry among those it holds up whose
         card is first by its key, else, with none on a card, the first its body names; its stuck row is drawn on that
         card, and is the Inbox's only where no card holds any of them. It is left to the person while any of these
         holds:
         - the record that carries it waits on the person;
         - an open `ask` or `steer` in the person inbox is about its entry or about the pull request itself,
           filtered by repo and snooze as a line's are (*Never stuck*, below). It is about the entry when its
           `about` is that `TD-n` (`reference_of`), and about the pull request when its `about` is `#<n>` or a
           bare `<n>` (both `#<n>` by `reference_of`) or `pr:<n>`, the form a job's claim is written in, or when
           its `pr` is the number. `reference_of` reads no `pr:<n>` and is left as it is, since
           `work.waiting_of` and every *waiting* mark read it: this match is rule 13's own, over the same filtered
           entries, and a line's match stays `asked_refs`';
         - its entry is gated `decision (<person>)` (`ledger.decided_by`), however long the gate stands: the
           entry's own row asks for it, and an answer not yet applied is a decided line, work of its own here;
         - an open, undecided board item of its repo, of any kind but `watch` and `fyi`, names its entry in its
           `Context:` or `Parts:`, or, its `Context:` naming no entry, the pull request itself
           (`queue.context_pr`). Its `Due:` does not matter: a line dated ahead is a park its date brings back. In a
           repo that has moved to `Ledgerboard: 4` this and the point above read the entries: a person's gate of either
           kind on its entry, or another entry's that names it (§4.4b *A pull request the person already has is not
           stuck work too*);
         - **an Inbox row of the person's names it already**, whatever carries or holds it:
           - it is **another login's**, not handed over (the reading's `outside`, §4.4 *Another login's PR is no work
             order either*, TD-3149), whose one row is *Inbox row: another login's PR*. A hand-over ends that, and the
             pull request is then read as the org's own;
           - it has an ***Inbox row: red PR*** (§4.5a): an order the reading lists for it, but a filing one, in a repo
             no team services (`teamrun.serviced`) — red or conflicting past `ORPHAN_AFTER`, a sync, one the gate
             sweep opened (a pass's lifts pull request has a Queue item there in its place, which counts the same), or one
             handed over. One function says which orders have that row, over the repo's reading
             and the home's records, and the row and this rule both call it, so the two never disagree. One there that has no such row yet (red
             for less than the hour, green, or a filing one, which draws none) is read as any, and its stuck row
             goes when the red row comes. In a repo a team services such an order is the seat's, and is read;
           - an ***Inbox row: CI not starting*** lists it: a standing spell on `host` (`ci_spells`) has it among its
             row's items, by root and number. Nothing on it can merge until the account's Actions start.

           **A snoozed row counts as a row.** The person set that pull request aside by their own press, and the snooze
           ends by its time, so no second row takes its place meanwhile; a snoozed question (*Never stuck*, below)
           is another matter, since it was asked by a session that waits. The two rows a member's pull request could
           have, *cadence check failed* and *merged without its read*, come from rules 10 and 11, which act on no
           member after the cut-over (§4.9e).

         **While the home's login is unread** (§4.4 of that name) the row of a pull request not handed over, a fork's
         aside, does not say whose it is: it is treated as one of a repo not read, so nothing of it opens and its
         entries stand as stored until a reading says, but for one the reading lists open no longer, which drops as
         any does.

         The home keeps when that ends as the pull request's **`stuck_open`** entry, `{at, repo, asked?}` under its
         key, moved by the line's own rule (*The clock*, below; `stuck.opened` with no holder): written the first
         tick one of these holds, with `asked` set, and on the first tick none does `asked` is cleared and `at` is
         that tick's instant, which stays the floor of its open time. A pull request never left to the person has no
         such entry, unless it waited for a place. The holder's own open question (above) leaves it unread the same way
         and is kept by the same mark, so its answer gives the holder a whole wait too. A gate or a board item is read
         from the repo's reading: while its ledger is not read, or its boards are not read `good` (`stuck.board_read`),
         nothing of that repo's pull requests opens and both maps' entries stand as stored, but for one a good pull
         request reading drops.

         It drops as a board line does: the first good reading that no longer lists it open, or that reads it a
         draft; a repo whose pull requests are not read (no reading, or an errored one) keeps it as stored, and one
         that left the roster drops it; its `stuck_open` entry goes with the same readings. Wait: for one a record
         carries, **`STUCK_ORDER_AFTER`**, sixty minutes, as a decided line's job (the same records, read the same
         way); for one none carries, **`STUCK_PR_AFTER`**, one day, `FILING_AFTER`'s length: with no flow behind it
         a pull request may rest overnight as its author means, and a draft parks one for longer. The person's own
         pull requests are read too, since the person's own session that has ended holds nothing; one they mean to
         leave is made a draft.
     - **With several homes on one repo** (§4.4c *Stuck work another home has*; the record of a team another home lists is
       built, TD-3956, what no record carries TD-3958, and a claim's and a branch's TD-3959) a
       decided line or a pull request that another home has is not read here: one carried by a record of a team
       another home lists (TD-3956), one a claim or a branch of another home holds (TD-3959), and one nobody holds that is
       another home's to begin (TD-3958). One no rule gives to a home, under a team no home lists among them, is read by
       the home that does the shared work. A session here that holds one no record carries is still its actor. It is kept
       in `stuck_open` with `asked` set, as one left to the person is.
     - **Acting.** `_stuck_pass` runs after rule 3's pass in the same tick, so `unfillable` holds this
       tick's words, and reads the repo readings (`_repos`) as the tick finds them — the detached repo pass's
       last readings, loaded from disk at a restart, stale but good — so a reading is absent only for a repo
       never yet read well, or whose board reading a raised pass left out (a raise drops the board reading,
       absent, which only the board's own failed read keeps errored;
       absent and errored read alike, below).
       An actor is **acting** when `unanswered.read` (§4.9b *Why it did not answer*,
       TD-1423 — called, never copied; its `question_at` the work's open time, below, and its other
       inputs gathered as `MailMixin._unanswered` gathers them, but for the usage row of a record in a state of its
       own, *The usage gate's pause is never a need*, below) gives `working` — or `idle` with a live
       subagent or background shell, which rule 4 counts as working (`agent_common.on_its_own`, §4.2
       *Working on its own*, bounded by `STALL_AFTER` and `SHELL_WAIT`) —, or `gated` while it is still at work
       (*The usage gate's pause is never a need*, below), unless its
       `stalled_ticks` is at least 2 (TD-1443's test, `agent_mail.seat_unable`). An actor is also
       **acting** when it is a supervised, unattended seat whose record is not live and for which
       `unfillable` holds no word this tick and that is not held (`stop_held`, rule 3 *A stopped team's seats are held*,
       TD-1564: its reason is `held`) (the `exited`/`closed` branch of `seat_unable`); this overrides
       `ended` and `not_filled`. A working session gets to its work, and a fillable seat is filled for it. Every
       other actor is **not
       acting**, and its state is the **reason**: `gone`, `suspended`, `held` (a seat held by its team's stop,
       rule 3, TD-1564), `fills_exhausted` (*parked at its
       fill ceiling*), `restart_ceiling`, `unreachable`, `scheduled`, `taken_over` (*interactive*: a
       member the person took over, whose Hand back is the cure), `gated`, `limited`, `not_filled`,
       `ended`, each in `unanswered.words`' fixed words — a seat the exited or closed branch finds
       unfillable is this rule's own reason instead, built from `agent.unfillable[r.id]` (its words —
       *suspended*, *sat out*, *restart ceiling*, *profile gated*, *fill ceiling*, and after the cut-over a built-in
       seat's or the director's *no login usable* and *cannot run*, §4.9d *The login a seat starts on* and §4.9e
       *The launch on a login*), stored as
       `{state: "unfillable", why}` and drawn as `why`, never through `words` (the `stuck` shape check takes
       any `state` string); and
       three whose words are this rule's own, for which
       `words` is not called: a record
       with `stalled_ticks` at least 2 reads **`stalled`**, *`<name>` is `stalled?` — a request held past
       `STALL_AFTER` with nothing new on its screen*; a record whose restart waits on the person — one for
       which `agent_common.restart_waits_of` gives a mark that does not lapse (`lapses` false), the Inbox
       restart row's own reading (an early or a repeated `restart_wanted`, a restart ceiling, a lost brief,
       a held restart; a fill mark that lapses cures itself and is not this) — reads **`restart`**,
       *`<name>` waits on your Restart: <word>*, `<word>` that function's short word, its `until` none
       (it never comes back on its own), in place
       of `idle` and of whatever reason `read` gives that record (`restart_ceiling` and `fills_exhausted`
       among them, the same cure in the row's words) (TD-1900: a designer idle behind an early restart read only as
       idle, so the press that cured it went unnamed), for every kind of work this rule reads (an ask's
       addressee, an order's actor, a holder), its `since` read as `idle`'s is (the
       actor's figure floored at the work's open time, *The clock*), tested only on an actor not acting, whose state is `idle` or `exited` (the
       states `restart_waits` reads an early mark in; a `needs-you` or permission-waiting record keeps
       `read`'s more specific reason) — so a working one, one on its own (`on_its_own`), a fillable seat and the person's own session are
       never it — after `stalled` and before `idle`; the Queue card's holder row keeps its own restart word
       (TD-1856) and the stuck line beneath it says the same cure, as any reason's line does; and an `idle` one reads *`<name>` has been idle
       since `<time>` with it open*, `<time>` the record's own idle start (`agent_common.idle_from`), the
       stamp's `since` keeping the clock's instant (*The clock*, below) (TD-1435's cause: a seat that read its asks
       and ends every turn on
       them; making it act stays rule 4's and rule 6's, and this rule only says so once the wait is
       past). A **`needs_you`** actor is waiting on the person's own pending row (a permission, a
       question on its pane): the work is read as stuck as any, but its words are a line under that row
       wherever it is drawn, never a row of their own. A work order whose team is read whole (wound down or stopped, above) reads its team's
       `work_waiting.held` (rule 8), in words that are this rule's: `day` *<team> is held by its daily
       start cap: <count> idle starts today*; `usage` *<team> is held by the usage gate on `<profile>`
       until <resets>* (with no `resets`, *until its usage reading resets*); `until` *<team> is held until <instant>*; `early` *<team> started at <last> and
       waits to start again*; `balance` *<team> is over its balance line on <repo>*; `link` *<team> waits
       for <hosts> to answer*; `tmux` *<team> waits for the tmux server's unit to run*; `adapter` *<team> waits for the codex adapter on kmaster*; `ok` *<team> waits for your OK for Grok on Tools*; `nothing` *<team> has no record left to start*. A `work_waiting` with no
       `held` (`on_work: ask`) reads *<team> waits for your Start* — a held-only mark (`seats_held` and no
       lane ids, TD-1564) reads as no mark here, since it names no lane work; none at all (`on_work: off`, a
       team stopped), *<team> is not running*; none where the team wound down with the line in its
       members' `lane_seen` (rule 8 writes no mark for a seen id), *<team> wound down with it seen and
       unpicked* (its cure the team's Start). Its members are the team's records that no newer record
       supersedes, as the lanes read them; these team words take the place of the members' own `ended`
       or `not_filled`.
     - **Never stuck.** Work whose only actors are the person's own live sessions (`unattended: false`
       and no member — `by_person`, §4.4 *The card's status*, TD-1281): the person is already there; beside
       other actors, a person's own session is passed over: not in the acting test, nor `since`, nor the
       choice of the first actor and its reason. A
       member the person took over is not the person's own: it reads `taken_over`. And a **line the person
       is asked about** — one whose `Context:` is a bare `TD-n` (a PR, a repo-qualified ref or no entry has
       no such question) that an open `ask` or `steer` in the person inbox is about, from any sender in the
       line's repo — is not read while one is open, whatever holds it or its lanes hold. The open questions
       are `work.waiting_of` (open only, `about` by `reference_of`, an entry with no sender skipped) called
       on the person inbox's entries filtered first by repo, since its values carry none: an entry counts
       whose envelope `repo` (§4.10 *An envelope carries its sender's `repo`*, TD-1467), a registry name,
       resolves by `queue.repo_roots` over the tick's repo readings to the root the line was read from
       (the line's `repo` is that root's basename, which a registry name need not be), and an entry with
       no `repo` (sent before the stamp, or from a record that resolves to none) counts for no line, since
       entry numbers are each repo's own. The result's sender keys are dropped: the questions are the set
       of its values' `ref`s, by `normalize_ref`. No sender is matched, so a replayed holder, a node's
       address and a lapsed lease change nothing. An open `ask` the Inbox draws in its *Snoozed* fold counts for no
       line (a `steer` is never snoozed, having Pause; one in the fold all the same counts for none) — one the person **snoozed** (`snoozed_until` ahead of the tick; an unreadable one is read as
       not snoozed, as the Inbox reads it) or a look handed to a reviewer (`snoozed_for` set, §4.5a **Send
       to reviewer**, whose handed `ask` is itself work this rule reads) — since that fold is on no Queue
       card and in no Inbox count (§4.5 screen 6, §4.10 *Snooze*), so a stuck row is the one need left to
       draw; the fold's end (the time, a *now* press, the look's debt closing) counts it again. It is filtered out of
       the entries with the repo filter, before `waiting_of`, whose values carry no snooze. This filter
       is rule 13's own: `host.waiting` and a session's *waiting* mark read `waiting_of` unfiltered.
       While one counts, the line's `stuck` entry drops and its `stuck_open` entry is kept and still moved
       (*The clock*: a claim, a release), with `asked` set. An open `ask` and a paused `steer` (§4.10
       *Pause*: under *Needs you*, counted) are on the person's card already, the entry's card the stuck
       row would be drawn on — one need for one entry (§4.9a *Waiting is read, never declared*). A running
       `steer` (under *Steering*, uncounted) is no need; it mutes because its bound ends it and its default
       then moves the work, however long a bound its sender chose. That is so on purpose for any question
       about the entry, a design question on a build's parent among them, however long it stands: a
       narrower match would need the sender or the topic. The line is read again the tick none counts —
       answered, lapsed, withdrawn or any other close, or snoozed; a Pause is no close — that tick's
       instant its open time (below); a snooze's end counts the question again.
     - **The clock.** The work's **open time** is the ask's `at`, the first tick the home read the line
       decided (below), or, for a pull request, what *Its clock* gives (above; its
       `stuck_open` entry keeps only the end of its last wait on the person or for a place). The home keeps a board
       line's moving parts on `host.json` as **`stuck_open`** (below; shape-checked by
       `HostStore.load` as
       `stuck` is, an entry that fails it dropped), so a home restart keeps them: a line's `at` is the
       first tick it was among `workorders.orders()`'s work orders (every open decided line that is
       not `fyi`), and from then the **latest** of its stored `at` (so it never moves back), the holder's
       claim `at` (the latest among its holders) while one holds it, the release — the first tick that
       reads no holder where the tick before read one: a drop, a `done`, an exit, a restart or a lapsed
       lease alike, the tick's own instant — and the answer — the first tick that reads no question that counts
       about the line's entry (above) where `asked` is set, the tick's own instant. Two markers tell those
       ticks from the next, so a restart keeps them and each moves `at` once: **`holder`**, `true` on each
       tick the line has a holder (which holder, under a `--force`, does not matter: a change of holder is no
       release) and cleared on the release tick, and **`asked`**, `true` on each tick such a question counts, and
       open and cleared on the answer's tick; a tick that is a release and an answer moves `at` once, to its instant, and clears
       both; a line first read while such a question counts is written with `asked` set and `at` that
       first tick's instant; each moves on its own tick, `applying` or not, only the draw waiting for the
       press's re-read; a release or an answer in a repo not read that tick is clocked from its first good read (`stuck_open: {<key>: {at, repo, holder?, asked?}}`);
       the entry dropped when the line closes or is no longer
       decided as a reading that holds it says — a repo
       whose board reading is absent (not yet read, or its read raised), errored, or fell back to the
       checkout's (`fetch_case` *skipped*, or no `fetch_case` at all, null: the board pass's plain checkout read, which
       may only
       close, below) is not read
       that tick for which works stand: the works its `stuck_open` and `stuck` entries name are kept (on
       disk, so a restart has them; each `board:` entry of both maps carries its **`repo`**, the
       repo's `root.name` whose board reading it was read from, since a
       `board:<key>` names none; a repo that leaves the
       home's roster (the tick's `hosts.local_host().repos()`: the registry — `hosts.yml`'s `repos_registry`, else
       the home's `repos.txt` — then agent-cadence's imported roster where no registry is set) drops its entries;
       it has left when no roster path's basename is the entry's `repo`), as any failed read
       keeps the last good reading: every board line of that repo
       (a fallback read's close aside) stays exactly as stored until a good read (an ask needs no repo
       reading), and nothing of that repo opens; a board read that fell back to the
       checkout may still close a line it finds closed or archived there — a closed decided line naming an
       entry, the only kind the reading's `carried` lists — never one it finds absent from both `items` and
       `carried`,
       which the stale checkout may not yet have. Its **`since`** is the later of its open
       time and the newest state change among its actors (each record's `since`, which moves only on a
       real change of state, or its `subagent_at` or `shells_at` where later — `agent_common.idle_from`,
       as rule 4 clocks), except an **`idle`** actor, whose own state changes say nothing of this work, since a
       turn that woke for other mail and ended with it open moved nothing: for a question it gives the
       later of the `read_at` of the copy in the walk's last record's mailbox (stamped when `ao inbox`'s ack says it
       printed it, and carried onto a fill's copy, so bounded below by that record's `created`) and that
       record's `created`, or, unread there, that record's `since`; for an order, the
       `stuck_open` entry's `at` (the claim, the release or the answer, which moves the clock for an
       idle holder alone), and for a pull request its open time, or the record's own
       idle start where the pull request only waits behind it for a place — in every case the
       later of that and its `subagent_at` or `shells_at`, so one
       whose shell has just ended gets its grace; and a **`stalled`** actor, whose `since` (the start of
       its turn) says nothing of the stall, gives the instant nothing new began — the later of the two
       clocks §4.2 *Liveness cross-check* reads (`work_at`, its last work-naming hook event, and `screen_at`), which is
       also its stamp's `since`. Every actor's figure is floored at the work's open time — the moment from which
       no actor has been acting — recomputed every tick, never kept from an earlier one
       (an unread repo's works excepted, *The clock*). The work is **stuck**
       when no actor is acting and `since` is older than its kind's wait: one wait from the last moment
       anything moved, never two. The home keeps **`stuck: {<key>: {since, reason, actor, repo?}}`** on its
       `host.json` for the work that is stuck (a key `HostStore.load` keeps beside `teams`, `last_tick`
       and `ci_spells`, shape-checked as `ci_spells` is; the key `ask:<id>`, `board:<key>` or
       `pr:<repo>#<n>`, the last two with their `repo`), its `since`
       the recomputed one (the row's age is drawn from it), dropped on the
       first tick an actor acts, the work closes or is no longer one of the three kinds as read that tick, or
       `since` is no longer older than the wait — the map recomputed whole each tick (an unread repo's works
       excepted: they stay as stored, *The clock* above); `reason` and `actor` re-read every tick: **`reason`**
       the first actor's `unanswered` stamp — `needs_you` among the
       reasons, its words a line under its pending row — as `read` gives it (with its
       `since`, `start_at`, `gate`, `ended` and the rest), rule 13's own as `{state: "stalled" | "idle",
       since}` or `{state: "restart", word, since}` (TD-1900), a team's as `{state: "team", team, held}` (`held` as rule 8 writes it, none for *waits
       for your Start*, `{why: "stopped"}` and `{why: "wound_down"}` for the other two), *no lane takes
       it* as `{state: "no_lane"}`, and after the cut-over a line's job's reasons as `{state: "job", why}`
       (`no_team`, `review`, `cannot_run`, `merging`, `next`; §4.9e *Rule 13*, TD-2539; and `failing` with its `since`,
       *designed, not built*, TD-4621), a pull request's the first five
       with `stopped` and `parts` beside them, and one nobody carries or holds as
       `{state: "pr", why: "nobody"}` (TD-1572); **`actor`** `{id, host,
       name, more}` — the first not acting (an ask's in its `to` order, an order's by lane order then id),
       `more` the count of the rest, none
       for a team's. The sentence and the `+n` are made at render. Kept on
       disk, so a home restart keeps the row standing, and time the home was down counts: nothing
       could act then either.
     - **The usage gate's pause is never a need** (TD-3207, built by TD-3209). The gate resumes a session by itself, and the person reads
       the pause where it is said (§4.5a *team card: limited mark*), so work that waits on it asks them for nothing.
       - **Who is paused.** An unattended actor **whose record is `idle`**, and either `agent_common.gate_holds` reads
         it (§4.2 *Limited by your line*) or its `unanswered.read` gives `gated`. Both are asked, since either can stand
         alone for a while: the mark can outlast the reading, when `read` gives `idle` (it stands until `RESUME_MIN` after
         the pause began, and until the resume prompt is taken), and
         the profile can be over its line a tick before the mark is written. It is read only where `read` gives `gated`
         or `idle`, so a state that comes before `gated` there (`suspended`, `unreachable`, `taken_over` and the rest)
         keeps its own reason, and after this rule's own `stalled` and `restart`, which want the person's press
         whatever the gate does.
       - **A record in a state of its own is read by that state, not by the gate.** `read` puts `gated` before
         `limited` and `needs_you`, and a profile the tool has capped is nearly always over the person's line too (a
         capped window reads 100%), so its `gated` would hide a cap, or a permission, that the person can act on. So
         **for this rule `read` is called with no usage row (`over` none) where the record's state is `limited`,
         `needs-you` or `stalled?`**: a `limited` actor reads `limited`, its reset `limited_reset`; a `needs-you` one
         `needs_you`; a `stalled?` one not yet two ticks old `working`, as on a profile under its line. None of them is
         ever paused. The stamp on a question taken up to the person (§4.9b *Why it did not answer*) keeps its own
         order. An ended seat that reads `gated` is not paused either, having no session for the gate to resume: its
         reason is read by *A reason that names its own end waits*, below, alone.
       - **One still at work is acting.** An actor that `read` gives `gated` is **acting** while its record is
         `working` (it is finishing its step before it takes the pause) or its own subagent or background shell is live
         (`on_its_own`), as its pill and its Queue row read it (§4.2: held to no reader).
       - **Otherwise it is not acting, and its reason waits**, however far off the reset is and whether or not one is
         known. The reason is `{state: "gated", gate}` in `words`' own sentence, `gate` the stamp's, or, where only the
         mark says it, the mark's `profile` and `resets`. Its clock is what it would be with no pause. Stuck work whose
         every actor not acting is so paused is drawn at *waiting*. Beside others, a paused actor counts as one whose
         reason ends by itself, within the wait: with a `limited` one whose reset is days off the work is at
         *waiting*, since either can move it, and with an `idle` one it is a need, as below.
       - **What this covers** is every kind of work this rule reads against a session: an open question's addressee, a
         decided line's holder, a pull request's holder, and the sessions one waits behind for a place. **It covers no
         reason that is not a session's pause.** An empty seat that is not filled (`unfillable`: *profile gated*, *no
         login usable*) and work with no session at all, whose next one has no login to start on (`next`), stay needs
         past the wait: no session is there for the gate to resume, and another login is the person's to give. The
         tool's own `limited` is no pause, whether or not its profile is over the person's line as well: its reason
         waits only where its reset is within the wait (*A reason that names its own end waits*, below). It asks the
         person for **Switch profile…** or **Wait** already, on the holder's state row (§4.5 screen 6), and the stuck
         words are a line under that row, or a row of their own where the two are on different surfaces.
       - **A start waiting for its account is read the same way** (*Start time*, *A start waits for its account*; *designed,
         not built*, TD-3810): a `scheduled` actor whose `start_held` says `cap` or `line` is paused, its reason
         `{state: "scheduled", start_at, held}` in `words`' own sentence, since the tick starts it by itself. One
         whose `start_held` says `stopped` is not: only the person moves it, so it is a need at once.
       - **How it is served.** Stuck work drawn at *waiting*, for this reason or the next bullet's, carries `waiting:
         true` in the reading, the one key every reader tests, and `waiting_until` beside it only where an instant
         ahead is known (the earliest one named, a pause's `gate.resets` among them), which only the words *its reason
         ends in 3d* read; with none the row says *waiting* alone. Neither is stored. When the pause ends the work can
         read as a need for one reading, until the resume prompt's turn begins, as a Queue row can read *stalled*
         (§4.4 *When a holder is stuck*).
     - **A reason that names its own end waits.** (A person's own live session, passed over above, is
       neither acting nor a reason here, nor in `more`.) Where **every** actor not acting has a reason that
       carries an instant when it comes back — `scheduled`'s `start_at` (one waiting for its account, *Start time*, is
       read as a paused session is, by the bullet above; *designed, not built*, TD-3810), `limited`'s `limited_reset` on
       the record, `gated`'s `gate.resets` (the `unanswered` stamp's, from the profile's usage row; a paused
       session's reason waits with none, above), a team held `early` (its last start
       plus `WORK_EARLY`) or `usage` with a `resets` (one without is a need; a team held `until` is one too, its stop time
       already passed and held until the person clears it or starts the team) — and the **earliest** of them
       (any one actor is enough) is ahead of now by no more than the kind's wait, the stuck work is drawn
       at *waiting* (§4.4 *The card's status*; on the card under *Waiting on them*, in no number), its
       words the same; one actor whose reason carries no instant makes it a need, as does the earliest
       instant passing with the work still stuck. It is recomputed every tick from each actor's own reading,
       never from the stored `reason` (the first actor's alone), served
       with the reading as `waiting_until` (that earliest instant; `waiting` beside it, above), and never stored. Nothing is the
       person's to do while the work's own reason says when it ends.
     - **What the person sees.** A stuck work's **stuck row** is a need of the person's (§4.4 *The card's
       status*: it makes its card *needs you*), drawn once (§4.5 screen 6 *One place for each thing
       that needs the person*): on the card of the entry its work names — the question's first held
       ref (`item_home`), the board line's `Context:` (`item_home`'s home for it, a `Context:` naming a PR
       included, TD-1538), for a pull request its record's entry, else
       the entry the pull request names in its repo's rows — as a **Do** item
       (screen 12 *Three wants*), else in the Inbox under *Needs you* (`item_home` gains a branch for a
       stuck row, whose refs are its work's; the home serves an `ask:` entry's work with it, `work: {from, from_name,
       to_names, about, refs, repo}` on `host` — its sender, its addressees' names, its `about`, the refs its subject
       and text name and its envelope's `repo`, never its text — read off the open asks at serve time and never
       stored, since the page reads no session's mailbox, TD-1497). It reads *stuck <age>: <the
       work> — <reason>* (*stuck 1h 10m: grinder-ao-2's ask to techlead-ao-1 — techlead-ao-1 is at its
       usage cap: resets 08:00Z — it is rung after*; *stuck 1h: the One more round on TD-1437 — ao-grind
       is held by its daily start cap: 3 idle starts today*; a pull request's work is *<repo>'s PR #<n>*, with
       *(<TD-n>, <stage>)* after it where a stage record carries it: *stuck 1d 2h: shiftlead's PR #5163 — no
       session holds it and no flow carries it*). Where the person already sees the work as
       a row — a decided line, drawn under *Waiting on them* while it waits on its session — that row
       **moves** while it is stuck and a need (at *waiting* it stays under *Waiting on them*, the stuck
       words its line, uncounted): to the card's Do group, or, its `Context:` homed on no card (`item_home`, TD-1538), under the
       Inbox's *Needs you*, with the stuck words as a line under it, never a second row (`ao card` prints it as the stuck row, its id the `stuck` key and its kind *stuck*); it goes back
       under *Waiting on them* the tick an actor acts; while the line's item carries `applying` (§4.4 *A
       press is drawn as it lands*) the row reads as the mark says and the stuck row makes no *needs you*,
       its `stuck_open` entry still moved by claims, releases and answers (*The clock*), only its draw held until the press's re-read; a handed entry's row under *Waiting on
       them* (screen 6) moves the same way, to *Needs you* or its named entry's Do group. Where a stopped
       holder's state row (TD-1453; its restart row among them, TD-1856) draws the same actor **on the same surface** (one card, or both in the Inbox), the
       stuck words are a line under it alone, and the work's own row stays where it was, in no number: one
       counted item for one cause (§4.5 screen 6, TD-1500); a moved row is counted while it is stuck. On
       two surfaces — the holder's row on one card and the work on another, or one on a card and the other in
       the Inbox (a stuck line with no `Context:`, or a holder that holds no card's entry), or a line whose `Context:` names a card
       other than the holder's; both in the Inbox
       is one surface, as above — each row is drawn on its own,
       the stuck row's words ending *— its holder row is on <TD-n>* or *— its holder row is in the
       Inbox*. Several stuck works with the same actor and reason draw each row, the first by its open
       time in full and the rest with the reason cut to *— <actor>, as on <first work>*, so one parked
       seat reads once — the first chosen per surface (one card, or the Inbox), at render, never stored; a row
       with no actor (a decided line's job that nobody holds, §4.9e *Rule 13*) is never cut, each drawn whole. Its one control is **Open**, the actor's Focus (none for a `gone` actor, a work order
       with no live actor) (§4.5a
       *Queue card / Inbox: stuck row*); the cure the reason's words name (Restart on its row, Hand
       back, a team's Start) is drawn where it already is. The row goes on the tick the work has an
       acting actor or closes.
     - **A send that did not land.** A session's `ao` that finds no host agent exits 3 (§4.8a *With no
       host agent to ask*), and to a session says so — after a verb that writes a missed mark (below):
       *error: the host agent is down — this did not land: end your turn and run it again when you are rung*;
       after any other verb, which writes none, so no note rings it: *error: the host agent is down — nothing was
       done: end your
       turn and run it again*, without `missed` (the session branch's `hint`, under
       `--json` too, which also carries `missed: true` after a marked verb; a restart under the command keeps *run it
       again* and writes no mark). Before it exits, a verb a session files with (§4.7: those that call the host agent to file — `msg`, `td add`, `td reserve`, `progress`, `doing`,
       `finding`, `rank` with a move, never `rank --list`, a read; `board edit` writes the branch with no host agent,
       and every other verb writes no mark, so nothing rings the session: its exit-3 words say run it again) writes a
       **missed mark**,
       `$SHIFTLEAD_HOME/missed/<session id>-<at>.json` (its `SHIFTLEAD_SESSION`, else the ancestry walk's) `{at, verb}`,
       one file per miss, written to a temporary name and renamed, so no read meets half a file — the verb alone (`msg`, `td add`,
       `progress`), never its arguments, which may hold what a message says. Each host agent, a node's
       as the home's, reads its own `$SHIFTLEAD_HOME`'s marks: every tick reads the directory (empty, it costs nothing), so a mark written after the first tick back, by a
       call that timed out on the restart, is read on the next (`_unavailable`'s ping decides: an agent
       that answers it is a restart, no mark; one that does not is down, a mark). A node's records hold no mail, so a node sends
       what it read to the home over its link (`missed {marks: [{id, at, verb}]}`, each id its own record's bare id, read
       there as `id@<node>` and never another host's; a mark not three strings refuses the batch, so the node sends none
       such and deletes it with the rest) and deletes the files once the home has taken them — a link that is down, or a
       home that refuses, leaves them for the next tick, and a reply lost after the home took them sends them again, a
       second note (at least once, never none) — and the home
       answers them as it answers its own. For each mark the home walks the session it names to its
       newest record by `_successor` as a send does (a seat to its current fill; a note is no cause of
       rule 3's, so an empty seat's note waits in its mailbox for the next fill a question makes, within `MAIL_RETENTION`), sends that record, where it is live or an empty seat, a `[system]` note — *the host agent was not
       answering when you ran `ao <verb>` at <at>* (one line per mark) *: it may not have landed — check
       `ao inbox --sent` or `ao status`, and run it again if it did not* — which rings it as any mail does, and deletes the
       files it read, leaving one that fails to parse for the next tick; and whenever the walk ends on no live record (none, a non-seat that ended, or an empty seat,
       whose note still waits for its next fill) the person inbox is sent a note (*a send from <name> at <at> did not land and no
       session is left to run it again*), a node's mark's as the home's own. An `ao` that is
       not there at all (the shell's *command not found*, exit 127, as a promote's install can leave
       it for a moment) runs no code and writes no mark, and nothing on the host can know who ran it — a
       note to every session after every install was weighed and not taken, since it would ring every
       session on every promote for a window of seconds: every brief's rule says such a command did
       not land, to be run again on the next turn, and a member that ended its turn on it is rung by
       rule 4's idle nudge if it holds open work (a seat by its next question); one with nothing open
       is not rung, accepted: what it lost, its record does not show as owed.
  14. **Scale with the work** (§4.9 *Scaling with the work*, TD-1529; Paul, 2026-11-07: *up, on need, no
     timers; down, no idle timers*). For each running team whose records carry a held **extra** of a worker
     line (a record with `scale`, its `line` naming a member line), the home asks whether the line is
     **short** at the events that change the answer, never on a timer: **an entry becoming pickable** in the
     line's lane (filed, or its block dropped — the team's lane reading — `ledger.in_lanes` (§4.4 *In a
     team's lanes*), read home-side as the shape reads it — gaining an id it did not hold, a reading of its
     own beside rule 8's `lane_seen`), and **a member of the line claiming** (`ao progress claim`, §4.8) while that lane
     still holds a pickable entry nobody holds; and the events that clear what held a fill back — a start of the
     team or a raised `max`, an extra closing, a session closing on the host, the balance mark or the usage gate
     lifting, the guard's ten minutes passing — which the tick reads as it passes: while a line is short with
     a fill held back (its newest `scale.last` `stopped`, or a guard standing), each tick reads it again until
     it fills or is no longer short, so a backlog never waits on a claim that does not come. The line is short when its lane holds a pickable entry nobody
     holds — no live record at the home holding a lease on it, a claim declared or derived that is not `done`
     or `dropped` (the lease's test, §4.8 *A claim is a lease*, as `ao progress claim` reads it) — and **every live member of the line is busy — holding a lease** — its kept members, its run-only members and
     its live extras alike, so a live extra between items is free and the line not short —, a claim declared or derived that
     is not `done` or `dropped` (a waiting claim included, §4.8 *A claim is a lease*); a member between items,
     holding no lease, idle or not, is free and picks, so the line is not short; a member `limited` or paused by
     the usage gate with no lease is neither free nor busy — it cannot pick — so a line whose members are each
     busy or so held is short (the gate, below, still holds back an extra on the gated profile); so is an
     extra whose start stuck — its newest `scale.last` reads `unstuck` and its `progress` holds no claim — which
     cannot pick until it claims, so the guard's lifting lets the line's next event fill another. A kept member
     rule 1 is restarting (`exited`, its restart due) counts as free — it picks on its return — so a crash
     never reads as a short line. Short, the home **fills** the
     line's lowest-placed held extra: `create` from its launch record with `keep_mail`, as rule 3 fills a seat,
     the record keeping `scale`. A line's extras' fills count toward a `FILL_CEILING` of their own, the line's extras together, as a
     seat's extras' do (rule 3). **One guard**: no second extra on a line until the last one filled has
     claimed (its `progress` holds a claim), and a closed extra holds no guard, so one that filled, found its entry
     taken by a freed sibling and declared out of work frees the line at its close; an extra filled ten minutes
     ago (`SCALE_STEP`) with no claim no longer holds the guard — that is a start that stuck, not a reason to
     wait, and its `scale.last` says so (`did: unstuck`, *not claimed in 10 min*) — so the line's next event may fill another. **It fills nothing** for a team its
     balance mark holds (*Balance*, below: the team takes no new work), on a profile the usage gate pauses or
     would pause, while the line has no live member (*unstaffed* is rule 8's and a Start's, not this rule's:
     the line's kept members come first), while the team winds down (§4.9a), or while the extra's host is at
     **`scale.live`** (§4.9 *The bounds*: every live session on the host; a node's at the node's host), where
     the home first closes an idle extra seat to make room (rule 3) and, with none, writes *+0: host full, 30
     live* on the line — `scale.last` with `did: stopped` on its lowest-placed held extra, the line having no
     record of its own. **Down, with no idle timer**: an extra that **declares out of work** (`ao progress
     none`, §4.9a) is closed back to held once it is clean — nothing dirty or unpushed, no subagent or shell
     live, **no PR of its own open**, and **no unread mail** — at once if it is, else at the first tick it is.
     The PR test is this rule's own, not rule 3's (where a PR handed to a reader no longer holds a seat): an
     open PR of the extra's, one handed to a reader included, holds it open with no bound, so a worker extra
     whose PR waits on its reader stays open idle, as an extra seat does (no tokens, only a slot), until the PR
     merges or closes; and the unread-mail test keeps it open past a merge while the reader's reply is waiting unread, so a
     reply sent before the close reaches the live record holding the work's context; a close in the moment
     between the merge and the reply drops a claim whose PR merged, harmlessly, the merge having derived the
     entry done (§4.8). The eviction, which takes only extra seats (rule 3), never closes it. While a seat of the team
     holds its PR's ask it reads *waiting on <reader>: #n* as any member does (§4.9a), and the team is neither
     wound down nor finished; an open PR nobody was asked about holds the extra open but not the team, and a
     wind-down closes it held with the rest — accepted: the PR keeps its branch and the entry its PR, which the
     lane's next member finds as it finds any dropped claim's. At the close a claim of its not `done` is
     dropped (*extra closed*), as a succession drops one, so the lane reads its entry as nobody's; mail that
     comes to the held extra after waits in its mailbox for its next fill. Its record stays with its mailbox and its `scale`, never marked sat
     out, so the line's next short event fills it again. An extra is never sent rule 6's *new work* note: out
     of work, it closes, and new work fills whichever extra is held. Its out-of-work declaration ends only its
     own run: the wound-down and finished readings (`work.wound_down`, `work.finished`; §4.9a) pass over a held
     extra as they pass over a seat, so a team winds down when its kept members and its live worker extras have
     declared (a seat's extra counts as a seat does, never declaring), and one with held extras is not kept running by them. A filled extra is otherwise a member:
     rules 1, 2, 4, 5 and 7 apply to it (rule 1's restart replays the record and is no start of the crew; an
     extra `exited` after declaring out of work is closed held, never restarted — one exited with work left kept as it stands, its claims with it, for a person to read), rule 8 and a schedule's start never replay it (`_work_replays` skips a
     record carrying `scale`) — every start of the team first reconciles its held extras to the merged `max`: a
     person's (`ao team start`, Apply's *starts*) writes the missing and removes the surplus; rule 8's and a
     schedule's, which read no definition, only remove the held extras the merged `max` no longer holds (every one
     at `off` or `0`, one whose name's number is past its line's written ceiling; one with unread mail kept), and a
     missing extra waits for the person's next Start or Apply, since its launch record is the one the line's next
     kept member would get (§4.9 *An extra*) — so a `max` changed while the team was down is read at its next run — and a team that winds down or stops closes it with the rest, held for the next
     run. Each fill and close writes **`scale.last: {at, did: fill | hold | stopped | unstuck, why}`** on the extra's
     record (*filled: 4 pickable, every grinder claimed*; *back to held: out of work*; *stopped: host full, 30
     live*), which the team card's *td-max* line reads (§4.9).
- **Promote**: a repo's live copy — the host agent and every session's `ao` for this repo, a cluster
  for samscrape — is made from `main` by **a person's press or this policy, never by a session**
  — the anchor session included (the one agent in a main checkout, §9 invariant 2: the person's own session,
  but an agent), and the hand-run pair as much as the press (*Who runs the pair by hand*, below). The
  `promote` RPC is refused to every caller naming a session but the person's own shell, as `set_settings` is (§4.7); an agent the person starts
  by hand in their own shell, or in a terminal outside ShiftLead, passes that gate as the shell's process
  (§4.8a *A process under the person's shell is the shell*), so for it, as for the pair, the rule is the
  guide's and not a refusal. It runs **at the home** (§4.4a), for each checkout in the home's registry (`hosts.yml`
  `repos_registry`) whose `.shiftlead.yml` carries `promote:` (§5); a repo whose checkout is on a
  node only has no promote: its `run` is the person's, by hand (*Who runs the pair by hand*), and so for a repo whose
  agents run in a sandbox node (§4.4a *A sandbox node*; *designed, not built*, TD-3886). On the reports' cadence (five minutes, one read per repo, each detached
  from the tick as the `gh` reads are) the home takes **three readings** and keeps them on `host`
  under `promotes`: **live**, `check`'s commit, a failed read keeping the last good one with its
  reason; **main**, `origin/main` of the checkout after the home's own `git fetch origin main`;
  **checks**, the verdict on main's head read with `gh` — the check runs of `commits/<sha>/check-runs`
  and the commit statuses of `commits/<sha>/status` (its `statuses` list, the newest per context; its
  combined `state` is not read, since it says *pending* for a commit with no status at all), folded
  together (TD-1033): `green` when every run and status has concluded and none failed (a run's
  `failure`, `timed_out`, `cancelled`, `action_required`, `startup_failure` or `stale` fails it, the
  conclusions an open PR's checks fold red as well (§4.4 *Repo facts*), its
  `success`, `neutral` or `skipped` passes; a status's `failure` or `error` fails it, its `pending` keeps
  the verdict pending), `pending`, `failed`, or
  `unknown` with why (no `gh`, no remote, a rate limit, no check runs and no statuses at all — a
  commit nothing has looked at is not a green one; failing runs that all never started, *CI never
  ran: <reason>*, kept per sha with **`checks_not_run: {reason, kind, runs}`** beside it, a real
  failure beside them still *failed*, §4.4 *CI that never started is the person's*). **Where the
  repo sets `precheck`** (agent-cadence §4.12; read as *The precheck on main* says, on the same pass), main's head is green
  only when it also carries a `cadence/precheck` status that succeeded, the rest folding as above
  (a hand-run workflow that failed beside a green precheck is still *failed*, as agent-cadence's `ci`
  row folds it), except that runs that **never started** are outranked by a green precheck — they
  checked nothing, and with `precheck` set the precheck is the check — so a repo whose push workflow
  can no longer start reads green on its precheck, and its reading carries no `checks_not_run`, so
  the *CI not starting* row does not name main (the cure for the never-started runs is removing the
  trigger, as TD-1035 does here). The outrank is the home's own rule: agent-cadence's `ci` row reads a
  never-started run as *unknown* whatever else passed. The reading keeps what the status read found
  as a field of its own, **`precheck`**: `absent`, `success`, `failure`, `pending` or `unread` (the
  read failed), and null where the repo sets no `precheck` or its `docs/cadence.toml` does not parse (the
  reading then `unknown` with that why, as §4.8's *checks unknown*) — the rules below key on it, never on the
  `why` text. The rule is main's head's alone: a rollback's commit (`read_checks`' `keep=False`) is
  read as before, since an old commit never carries one. With none it reads `unknown`, *no cadence/precheck on <sha7>*, or `pending`, *prechecking <sha7>*, while
  the home's own run on it is going (*The precheck on main*, below), or `pending`, *main waits for a suite slot*,
  while the home's own run, on it or an older commit, waits for one (*Suites at once*), as agent-cadence's `ci` row reads
  an open PR's head. *When main moved*
  is its head's committer time (a squash merge stamps it), so the settle and the row's age survive a
  restart of the home; the readings are held in memory and re-read at start, and what must survive
  one — a run in flight, a failure — is in the intent files below. Beside the three, for the page's
  build chip (§4.5a; TD-539): **`live_at`**, the live commit's committer time, and **`pending`**, the
  commits of main past live as `{sha, subject}`, newest first — every commit of `live..main`, one `git log`
  in the same pass, empty when live is main's head and absent when the two cannot be compared; past a thousand commits it stops, `pending_more` saying so, and every close reads as unknown (the chip draws the first ten
  and the count of the rest; the Repo page's Merged column and the Queue's completed lines test a close's
  commit against the whole list, §4.5 screen 11 *Merged*, TD-900) — and **`promoted`**, `{sha, subject,
  at, by}`: the live commit, its subject, and when and by what it went live, read from `last.json` (*The
  outcome*, below: `at`, and `by` — *auto* for the policy, *you* for a press, *rollback* for a rollback,
  `last.json` keeping the run's `kind`) when its `sha` is the live commit's, and `at` and `by` null when
  it is not, as for a copy installed by hand (TD-900, built by TD-904; named apart from **live**, which is
  the commit itself). **Three preconditions** stand
  between the readings and a promote: **(1) main's head is read** — the reading holds `main`, the
  commit the run's tree is made at (*How it reaches `run`*, under *A rollback*: every run, a promote's
  as a rollback's, starts in a detached worktree at its commit, never in the checkout). The person's
  checkout is not asked: what is installed is the commit, not the files beside it, so a branch checked
  out there, a change left in it or an untracked file (TD-2314: an empty `tmp.6vlGTywsTX` in the main
  checkout stopped `auto` for two days, 2026-11-24 to 11-26) stops no person's press. Under `auto` an
  untracked file stops nothing; a branch or a changed tracked file still waits the policy through (2),
  since the precheck on main asks the checkout (*The precheck on main*, *When*) and main's checks stay
  `unknown` meanwhile, and a wait that stands names it (*A wait that stands is told*); the person's tree is theirs,
  and the policy reads it and never makes it — no checkout, no reset, nothing beyond the fetch. **The
  block is main's too**: whether the repo has a `promote:` block, and its `run`, `check` and `smoke`, are
  read from main's head (`git show origin/main:.shiftlead.yml`, after the pass's fetch), never from the checkout's file, so a
  branch checked out there whose file has no block, or a broken one, neither hides the repo's row nor
  changes what `run` and `smoke` are and the text of `check` (TD-2314; `check` still runs in the checkout,
  so a `check` naming a repo-relative script runs the checkout's copy of it — this repo's names the live
  venv's path); no `origin/main` yet, or no `.shiftlead.yml` at main's head, is no block
  (no row, as for a repo without one) — but a block already read stands while main cannot be read (below; *designed, not built*, TD-2363), and a block that main's head itself cannot use is logged and the
  repo skipped, as ever. **A main that cannot be read keeps its block** (TD-2354; *designed, not built*, TD-2363: today `survey` sets no block where `read_main`
  answers no `main` and skips the repo, so no `block.json` is written or read, the repo has no row, no standing wait
  and no note, and a press answers that it has no `promote:` block): a pass that reads a
  block at main's head writes it to `~/.shiftlead/promotes/<repo>/block.json` (`{sha, run, check, smoke}`,
  `sha` the head it was read at, written when any of the four differs from the file, so a new head is a
  write; a block the person types is kept in its own form, *A typed block is kept whole*, below), and one that reads main's head with no block removes the file; a block main's head cannot use
  (logged and the repo skipped, above) leaves the file as it is. Where a pass cannot read main — `read_main`
  answers no `main` (its `git log` fails, or `origin/main` is gone after the home had read it), or, on a
  pass that does not read main, `origin/main` does not resolve (`git rev-parse --verify origin/main`
  fails) — the block is the file's: the repo keeps its row, reading *main cannot be read — <why>*
  (§4.5a; `<why>` the reading's `main_why`), precondition (1) is unmet, so `auto` starts nothing new and a press is refused in
  `unmet`'s words, *main cannot be read: <why>* (§4.5a *Promote*), and the wait
  is counted and told as *A wait that stands is told* says. With no file, a repo whose main's head the
  home has never read with a block, it is no block, as *no `origin/main` yet* is. Every survey reads the
  file, a press's among them (which starts from no readings) and the first after a restart of the home,
  so neither drops the row a readings' pass keeps, and a press's survey, a full reading, writes and removes
  the file as a readings' pass does (it writes nothing to `stale.json`, as ever); a run in flight concludes
  with the file's `run`, and live is read with its `check`. One resolver in the promote module answers the
  block, main's head's else the file's where main is unread, and every reader of the block calls it: the
  survey, and the Settings page's repo card (§4.5a *Settings page*), so the card's **auto** switch stands
  while the home keeps the row. Any pass that finds main unread — a reading pass, or one that does not
  read main and takes the file's block because `origin/main` does not resolve — writes `main: None` and
  `main_why` (*origin/main does not resolve* on the latter) and drops `checks`, `checks_why`,
  `checks_not_run` and `precheck`, so no row and no `ao promote status` shows a verdict for a head it
  cannot read (`ao promote status` reads *main cannot be read: <why>*, no checks part), and `auto` starts nothing at a head whose ref is gone; it sets `ahead`, `ahead_since` and
  `moved` to None, so a standing wait's `since` is `waiting` alone, and `acts` is None, so the row has no
  clock. A main that resolves again between reading passes stays unread on the reading until the next
  reading pass reads it, and the file stays until a reading pass removes it. The resolver takes main as
  a reading pass read it, or, from a pass that reads no main and from the Settings card, none and whether
  `git rev-parse --verify origin/main` succeeds: the file's block where main is unread, main's head's
  otherwise, and a block main's head cannot use skips the repo and leaves the file, so it answers one of
  three. A failed fetch never makes main unread, since `read_main` keeps the last-fetched `origin/main`
  beside `fetch_why`: main is unread only when `origin/main` is gone or `git log` on it fails. A `block.json` that does not parse or lacks `run` or `check` is no file (no row), logged (a typed block's is judged by
  its own keys, *A typed block is kept whole*, below); the
  file belongs to the repo's registered checkout, as every file under `promotes/<repo>/` does, so a repo
  that leaves the registry leaves it unread; every read
  of it asks that its `sha` be an object of the checkout (`git cat-file -e`), and one that is not is no
  file, so a repo registered again with another history reads no block left from the first. A main that resolves to a head with no `.shiftlead.yml` is a block
  removed, never a main unread: no row, on a pass that reads main or not. A promote's `run` is read from its tree, the file that is installed (*How it
  reaches `run`*), and the smoke's rollback (*The smoke*) keeps main's head's. **A tree that cannot be made** (`make_tree` fails: git refuses the worktree, the disk is
  full; or its `run` cannot be spawned there) is a failure at main's head under `auto` — `failed.json` with `blocks` main's head, the *failed*
  note, retried by `auto` only when main moves, as any failure is, its row's **Promote** the retry before
  that, never a raise out of the pass — and a person's press is refused in
  words, *promote `<repo>` failed to start — <why>*, with no intent left;
  **(2) checks green**; **(3) nothing in flight** for that repo, and for the policy,
  **no failure standing at the commit it would start** — a failure blocks only the commit it failed at
  (below). With **`auto: true`** (§5 `settings.yml` `repos.<repo>.promote.auto`, the Settings
  page's switch — the one part of the block a person flips, so it is not in the checked-in file) the
  home promotes when live ≠ main, the three hold, and main has stood still for `PROMOTE_SETTLE` (ten
  minutes) — a burst of merges is one promote, since for this repo every promote restarts the host
  agent — **or main has been ahead of live for `PROMOTE_MAX_WAIT` (thirty minutes)** whether or not it
  has stood still (TD-581: on 2026-10-12 a team merging every few minutes kept main from standing
  still for over half an hour, and the fix for Paul's lagging terminals stayed off the live copy that
  long): the reading keeps `ahead_since`, the time main first moved past the live commit — while a failure
  stands whose `blocks` main's head has moved past, the time main first moved past `blocks` (the first
  commit of `blocks..main`, TD-1554) — cleared when live catches up, and the settle is a batching rule, never a hold without limit. A number the person may set adds a second way to start,
  which waits for neither clock (*A number of entries sets off a promote*, below; *designed, not built*, TD-4809).
  **The person's
  press stands under `auto` too**: the Inbox row (§4.5a *Inbox row: promote*, drawn under FYI while
  main is ahead, saying when the home will act) and `ao promote` (§4.7) promote main's head at once —
  the settle and the wait are the policy's clocks, not preconditions, so a press skips both and is
  refused only on (1) and (3), as with `auto` off. **`auto` acts only on a live it has read**: while `check` is not answering (live *unknown*,
  with its reason, a last good reading kept beside it), the home waits for a reading rather than
  take unknown for behind, and the row still offers the person's press. With **`auto: false`** the
  Inbox row (§4.5a *Inbox row: promote*) and `ao promote` (§4.7) are the press: refused, naming it,
  on (1) or (3); on (2) a person may press through `pending`, `failed` or `unknown` — a rollback
  (`--sha`) or a merged hotfix past a flaky check is the person's word — with the row saying what
  the checks said. **The run is detached** from the agent's own process group, its output to
  `~/.shiftlead/promotes/<repo>/<sha>.log` (pruned with the run logs, `runs_keep_days`), and an
  intent file `~/.shiftlead/promotes/<repo>/inflight.json` — `{sha, at, pid, log, by}`, `by` being
  `auto` or the person, `kind` and `tree` (the run's worktree, *How it reaches `run`*), and for a rollback `from` too (below) — is written
  **before** the start, because for this repo the run restarts the host agent that started it: **the
  outcome is read from `check` on later ticks, never from the run's exit code** (`check` read every
  fifteen seconds, `PROMOTE_WATCH`, while it is in flight), and the agent that judges it need not be
  the one that started it — a restart mid-run finds the file and carries on. Live reads the wanted
  commit **and the run has ended** (`alive(pid, started)` false, TD-1031: *The smoke*, *When and
  where*) → done (where the run's tree's block has `smoke:`, once the smoke passes, *The smoke* below): the file cleared, **`done`** written into `last.json` (*The live ref*, below) and a `system` note to the person inbox, *promoted `<repo>`
  `<sha>` — n commits* (FYI, uncounted, §4.10); the wheel and the nodes follow §4.4a. The process
  gone with live still elsewhere, or `PROMOTE_BOUND` (twenty minutes) passed — the process killed at
  the bound as the stop time kills, and only while it is still the run: the intent keeps the
  process's start time beside its pid, so after a restart of the home a pid taken again by another
  process reads gone and is never killed — → **failed**: `failed.json` `{sha, at, log, exit, why, blocks}`
  beside it, the Inbox row under *Needs you*, a `system` note to the person inbox (*promote of `<repo>`
  `<sha7>` failed — <why>*, FYI, uncounted, §4.10, sent as the *promoted* notes are), so the reason outlives a row the next start takes away,
  and **a failure blocks only the commit it failed at** (TD-1554, Paul's Hold on TD-1437). The commit it
  blocks is `failed.json`'s **`blocks`**:
  - a promote's own `sha`;
  - the smoke's rollback's `from`, the commit the smoke failed on (the smoke starts a rollback only with a
    `from` read; without one the promote fails itself, blocking its own `sha`);
  - a person's rollback's `main`, main's head as the press read it (the reading's `main`, which the press writes
    on the intent as `main`, as `_concluded` gives the hold the same reading's): the rollback took no hold, so the commit the person meant to keep from running stays blocked; a
    merge after the press moves main past it and `auto` goes on — accepted, as the person's rollback never
    took hold (an intent written before it carried `main`: main's head as the failing pass reads it, which the pass
    hands `fail`, or the intent's `sha` where that too is unread);
  - and, in a `failed.json` written before `blocks` was, its `sha`.
  `fail` tells them apart by the intent: `kind: rollback` with `by: smoke` blocks `from`, any other
  rollback `main`, a promote its `sha`.
  `auto` starts nothing while main's head is that commit — the policy's one test, `blocks` = main's head —
  and retries once main's head is any other commit, a run at the new head, the settle and the wait as ever,
  the row reading the policy's clock (§4.5a) meanwhile. Where main's head **moves past it** — `blocks` an
  ancestor of main's head and not main's head itself, the test the reading's clear (below) and `ahead_since`
  use — `ahead_since` is read from that move, so
  a failed commit that sat ahead of live past `PROMOTE_MAX_WAIT` does not spend the next merge's cap. A
  person's press — Promote of main's head, that commit among them (a retry is the person's word), or a
  rollback (below) — is never refused by it. **Every start clears it**, on the one start path every run
  takes, once the run has started: under the promote lock, after `start` returns with the intent written,
  so a start that raises (its tree not made, its process not spawned, the intent it had written then
  removed) leaves no intent and the failure as it was. A home that dies between the intent and the clear
  restarts with both files; the pass that finds `failed.json` beside `inflight.json` clears the failure, the
  intent being the newer fact, so the two never stand together past one pass. A run that fails writes its
  own in its place. **A reading clears it too** when live reads main's head (installed there by hand) and
  main's head has moved past `blocks`: no start is left to clear it, and nothing remains for it to block.
  Nothing else clears it: there is
  no Dismiss. Sessions are never told: no send, no state change; they
  live in tmux and survive a restart of the home, an attached Focus reconnects under §4.6's
  contract, and a blocked `wait` ends with the socket as §4.7 says. This repo's block is `docs/promote.md`'s pair: `run` rebuilds the live venv from the tree it runs in, the promote's detached worktree (its path from where it runs, never written
  in) and `ao service install` replaces client and host agent together; `check` prints the live
  install's build commit (§4.4 *What is running says which commit it is*), or exits 1 with *build
  unknown*. The home reads the block from main's head (*The block is main's too*), so it stands as
  soon as `main` holds it; with `auto` off, the row or `ao promote` is the person's press, and `docs/promote.md`'s pair by hand stays the fallback where no press can run (*Who runs the pair by hand*).
  **Who runs the pair by hand** (TD-2435). **No agent makes a live copy as its own step** — not a seat, a
  lead or a worker, and not the anchor session, whoever asked it to: it presses no `ao promote` (which an agent
  started by hand in the person's shell would pass, above), runs no pair, and starts no repo's `promote.run` by
  hand. The pair, the going back by hand beside it (*A rollback* → *What it does not reach*), and any repo's
  `run` started by hand are **the person's, typed by the person**, in a terminal outside ShiftLead or in
  a shell pane of theirs (**Open shell here** makes a new one only while a host agent answers).
  They are for three cases, the ones **no press can reach**:
  - **a first install**, before any host agent runs to answer a press;
  - **a press that cannot run**: the host agent does not start or answer, or it answers and neither the row nor
    `ao promote` runs — for a going back `ao` alone, since a rollback is never the page's. An `ao` gone, or a
    host agent not answering, while a promote's run replaces them is no such case until `PROMOTE_BOUND` has
    passed since that run started: it ends and they answer again. A press that is refused ran, so
    it is none either: where it was refused on a precondition (*main cannot be read*, a run in flight) it names
    it, and is pressed again once that is cured;
  - **a repo whose checkout is on a node only**, which has no promote (above), so no press whatever answers: the
    person starts its `run` in that checkout, on that node, each time, and the home reads, tags and holds
    nothing for it.

  Everywhere else the press is the road, since only a run writes `last.json` and tags what is live (*A copy
  installed by hand*). An agent asked to promote answers with the press (the row, or the `ao promote` line for
  the person to type) and, in those three cases, with the pair, the going back or the `run` for the person to type.
  **A repo with a typed block** (*A deploy only the person can run*; *designed, not built*, TD-4725) has no press, no pair
  and no `run`: its deploy is the command its block gives, the person's to type each time, and an agent asked to promote
  it answers with that command, each part's where it has several, and where to type it.
  A line the person types into a ShiftLead-run session's prompt (Claude Code's `!`) runs as that session
  (§4.8a): `ao promote` from it is refused, while the pair runs there, the `ao service install` of main's head
  finding the user's manager itself (§4.1, TD-2420). **A going back sets the manager's directory itself**: the commit it
  installs may be older than TD-2420 (`79f5b5905`), and in a shell pane or a `!` line, whose environment may carry
  no `XDG_RUNTIME_DIR` (§4.1: none under the tmux system unit), its `ao service install` fails after `pip` has replaced the package, leaving the units
  unrestarted; so `docs/promote.md`'s going back runs it as `XDG_RUNTIME_DIR=/run/user/$(id -u) … ao service install`,
  which changes nothing in a login's terminal.
  Neither the pair nor the press of an agent started by hand (in the person's shell, or a terminal outside
  ShiftLead) meets a refusal, so the rule is held by `AGENTS.md` (which CLAUDE.md includes) and the briefs; an
  agent in another repo's checkout, a node's among them, reads neither — accepted, since that repo's own
  `promote.run` is the person's there by this paragraph, and its own guide says so or not.
  **A wait that stands is told** (TD-2314). Under `auto: true` the policy's waits are drawn under FYI,
  uncounted (§4.5a *Inbox row: promote*), which is right for a settle of minutes and wrong for one that
  never ends. So once main is ahead of live, or unread (*A main that cannot be read keeps its block*; *designed, not built*, TD-2363: today an unread main drops the repo from the readings, so no such wait is counted or told), and the wait has stood for **`PROMOTE_STALE`** (two hours, four times
  `PROMOTE_MAX_WAIT`) by `since` (below), with nothing in flight, no other home's promote or this home held back, no wait for one press after the shared work moved here (§4.4c), no hold, no failed precheck on main's head, and no failure whose `blocks` is main's head,
  the wait is **standing** (a failure at an older commit, which stops nothing, does not keep it from standing): the reading carries **`stale: {since, why}`** — `since` the time it counts from,
  `why` the policy's own reason for not starting, the text of the first precondition `unmet` names (*checks
  on main are unknown: no cadence/precheck on <sha7>*, *main cannot be read: …*; for (2) main's reading's own
  `checks_why`, so a checkout in the way reads *checks on main are unknown: precheck waits: <the tree's why>*), or *waiting for a live
  reading — <check's reason>* while `check` is not answering. **`since`** is the later of `ahead_since`
  and `stale.json`'s **`waiting`** (and, while a number of entries is set, of a third time: *A number of entries sets
  off a promote*, *A wait that stands*; *designed, not built*, TD-4814), the first `auto` pass that found the policy not starting with none of
  the exclusions above standing — main ahead with a precondition unmet, or live or main unread (no
  `ahead_since`, so `waiting` alone) — written then, and cleared when the wait ends (a run starts, live
  catches up) and on any pass where an exclusion stands (something in flight, another home's promote or this home held back,
  the wait for one press after the shared work moved here, a hold, a failed precheck on main's head, a failure whose `blocks` is main's head), so the count starts again once it ends; a readings'
  pass with `auto` off clears it too (a write only when the file holds it), so a stretch with `auto` off
  carries no count over: so turning `auto` on, ending a hold or
  clearing a failure while main is days ahead stands only two hours of `auto`'s own waiting later, never
  at once. A repo whose waits alternate with exclusions never stands: each exclusion's row is under
  *Needs you* already, so nothing is untold. A wait whose `unmet` names
  nothing starts a run, so a standing wait always has a `why`; one whose start fails is a failure at
  main's head (*A tree that cannot be made*, above), drawn as a failure. The row moves to **Needs you**, counted,
  reading *· auto has not promoted for <age> — <why>*, and one `system` note goes to the person inbox
  (*auto promote of `<repo>` has waited <age> — <why>*, FYI, uncounted, §4.10, sent as the *failed*
  notes are), once per `since`, written to `~/.shiftlead/promotes/<repo>/stale.json` (`{since, told_at, woken, waiting}`) before the
  send, so a restart of the home does not send it again; a later `since` overwrites it. `stale`, `waiting`
  and the note are the readings' pass's under `auto` alone (but for that clearing): a press's survey (run with `auto` off, its
  `auto` set after, as `acts` is) computes `stale` from the reading once `auto` is set and writes nothing
  to `stale.json`. A failure at main's head, a failed precheck on main's head (*checks failed on
  <sha7>*), and a hold, are drawn under *Needs you* already and are not standing waits: their rows win as
  ever. A standing wait's row wins over the FYI *retry* row of a failure at an older commit. The standing ends when a run starts or live catches
  up, and a later standing (a new `since`) is told again. The store keeps a snooze's end, not when it was
  taken, so the standing wakes the row once: in the step that sends the note, the policy drops
  `promote:<repo>`'s snooze and writes `woken` beside `told_at` in `stale.json`, since a snooze taken
  before was taken on a wait of minutes; one taken after holds as on any row, and the standing row is
  snoozable through the row's own Snooze ▾, as any counted row is. The note is sent whatever the
  snooze, since it is the one word that outlives the row. With `auto: false` the row
  is under *Needs you* already, and nothing is added.
  **A deploy only the person can run** (TD-4718; *designed, not built*: the home's side TD-4725, the page's TD-4726). A
  repo whose block has `typed` or `parts` (§5 *`promote.typed`*) gets a line on the Queue that says what waits and the
  command to type, with no button. Below, a **typed block** is such a block, and one with no `parts` is a block of one
  part.
  - **Nothing in ShiftLead starts it.** The home runs each part's `check` and never its `typed`. `auto` reads as off
    whatever `settings.yml` holds. The `promote` RPC, and so `ao promote` with `--sha`, `--back` or `--green` or with
    none, is refused on the press's own fresh read of main, before a tree is made: *contractmatch's deploy is yours to
    type: `./deploy.sh`* (with several parts, *contractmatch's deploys are yours to type: worker, site*). The one
    function that starts a run refuses too where main's head has a typed block, so a road added later cannot pass by it.
    No agent types the command either (*Who runs the pair by hand*).
  - **What is read**, on the reports' cadence: main, as for any block, and for each part **live**, by its `check`. The
    checks on main are not read and the home starts no precheck there: that run serves a promote the home may start, and
    a suite for every merge is a high price for a repo deployed once a week. So the line never says that main has
    passed; each change passed its own pull request's gate.
  - **What waits for a part** is each commit of its `live..main` that touches its `paths`, newest first, or every one
    with no `paths`. A merge commit touches what differs from its first parent, and a commit whose files cannot be read
    touches every part. A live commit that is main's head, or one past which nothing touches the part, has nothing
    waiting. A change outside every part's `paths` waits for none, so it is never on the line and reads as live: the home
    cannot tell a shared folder a part is built from (§5) from a document that goes nowhere.
  - **When a part is not read.** A part is read only when, on that reading, main was read, its `check` printed a commit,
    and its `live..main` was listed whole. Anything else is **not read**, and *nothing waits* is never said of it: its
    `pending` and `since` are null, its line is drawn with the reason (§4.5d), and no change reads as live by it. There are four cases:
    - main cannot be read (*A typed block is kept whole*, below);
    - its `check` failed, its reason in `live_why`;
    - **its live commit cannot be compared with main**: `git log` on `live..main` fails, as it does where the person
      deployed a commit they never pushed and the home's checkout does not hold it. `live` is that commit and
      `live_why` is null, so a reader goes by `pending` being null, never by `live` being there. It is read again once the commit reaches origin and
      the checkout has it, or something else is deployed;
    - it is more than a thousand commits behind main: the list would hold the newest thousand alone, and a part touched
      only by an older one would seem to have nothing waiting. Its `pending_more` is true, and it says *over 1,000
      changes merged since*.
  - **What waits for the repo** is every change known to wait for any part, each once; its `pending` is null where no
    part was read, and its `pending_more` is true where any part's is.
  - **When a merged change is live**, for the *live* marks (§4.5 screens 11 and 12) and a live check's `live` (§4.9b):
    *not yet live* while it waits for any part; *live* when it is in the main that was read, every part was read (above) and it
    waits for none; otherwise (one merged since that reading among them)
    unknown, so no mark, and `no` for a live check. So a change to one part goes live with that part, and one that
    touches no part never waits.
  - **The reading** is the repo's own under `promotes`: `typed: true`, `main`, `moved`, `at`, `each_home`, `elsewhere`;
    `parts`, each `{name, typed, where, what, live, live_why, live_at, pending, pending_more, since}`, `since` the
    committer time of the oldest change that waits; and `pending` and `pending_more` for the repo. `live` and `live_why`
    stand on the reading itself only where the block has one part. `checks`, `green`, `passed`, `went`, `acts`, `stale`,
    `unmet`, `held`, `failed` and `inflight` are null. A failed `check` keeps the part's last good commit beside its
    reason, as ever, and counts nothing from it.
  - **It is never the agent's own build.** A repo's promote reading is taken for the build the host agent runs in two
    places, `ao doctor`'s **agent** line (§4.7) and the top bar's **build** chip. Both pass over a typed reading, as if
    the repo had none, before they count how many readings there are.
  - **It informs, and never needs the person.** It is the promote line of *Recently completed* (§4.5d *The promote
    line*) in every state: no row of the Inbox or of *Also for you*, in no count, no Snooze, no note, nothing sent to a
    phone. A `run` with `auto` off is counted, because one press there ends it. This line would stand most of the time
    in a repo that merges daily and is deployed weekly, and a count that never clears hides the ones that matter. How
    long the oldest change has waited is on the line instead.
  - **It may lag by five minutes**, the readings' cadence, after the command is typed. That will do, since it asks for
    nothing and blocks nothing: at worst the person sees for five minutes what they just did. No press reads it sooner.
  - **A release is the same thing in other words** (`what: release`): `check` prints the commit of the newest release,
    and the line, the page and the marks say *released* where they say *live* (§4.5d). A repo with no release yet has a
    `check` that fails, and the line says why. One part may be a release beside another that is live. A live check's own
    words stay *not live #n*, as its kind is *live check* in every repo.
  - **No hold, no failure, no tag.** The home saw no run, so it keeps no `last.json`, no rollback and no smoke, and it
    does not push `promote/live` (*The live ref*): it cannot say that what is live works, and one tag cannot speak for
    two parts. So such a repo has no live ref, as one with no block has none, and its ledger carries no `Live ref:` line
    that names `promote/live`. With no such line an archive writes no `event (live…)` gate, and the home asks for none
    (§4.4b). So nothing holds a live check there until the person has deployed: it is offered at the merge, and a session
    that finds its build not live puts it off for a day, each day until the deploy (§4.9b *Where the person types the
    deploy, no gate is written*). TD-4765 is to design how the home holds it back.
  - **A block that turns from `run` to `typed`.** On the first pass that reads it the home clears
    `failed.json`, `held.json` and `stale.json`, and `inflight.json` and `precheck.json` where nothing they name is
    going. **What is still going keeps its bound**: its file stays, no page draws it, and each pass looks at it alone
    until it ends or is killed, a promote's run at `PROMOTE_BOUND`, its smoke at `SMOKE_BOUND`, and a precheck on main
    at `PRECHECK_BOUND`, or at its wait's bound while it waits for a suite slot, its tree removed as after any kill.
    Then the file is cleared. Such an end is a line in the home's log and nothing more: no failure, no smoke started, no
    rollback, no tag. A sync's precheck is bounded as in any repo. The tag stays where it was, so **a gate that still waits on it waits until a person lifts it**, once they
    have deployed what it waits for. The body of the pull request that turns the block names each open entry with an
    `event (live…)` gate, so that they know which those are.
    **The pull request that turns the block removes the ledger's `Live ref:` line** where that names `promote/live`:
    ledgerboard's archive writer goes by that line alone and never reads the block, so with the line left each later
    archive of a fix would gate its live check on a tag that no longer moves. Where the line was left, the home's own
    archive and its presses refuse, naming the line to remove (§4.4b); a session's `ledger.py archive` cannot know, and
    names the check's file only among those it wrote; the end of its stage is then refused (§4.9b *Where the person types
    the deploy, no gate is written*). A block that turns back is a repo whose live copy was installed by
    hand (*A copy installed by hand*), and its pull request writes the line again.
  - **A typed block is kept whole**, in `~/.shiftlead/promotes/<repo>/block.json` (*designed, not built*, by whichever of
    TD-2363 and TD-4725 is built second), since the repo's own file cannot be read while main cannot be. The
    block is main's head's, as for any, and *A main that cannot be read keeps its block* holds for it but for what the
    file has in it and what makes it no file.
    - **What is written**: `{sha, promote}`, `promote` the block as main's head has it, every key of it: `typed`,
      `check`, `where`, `paths`, `what` and `each_home`, or `parts` with each part's own keys, and `each_home`. It is
      written when either differs from the file, and it replaces a file in the other form, as that form replaces it.
    - **What makes it no file**: it does not parse, its `sha` is no object of the checkout, or its `promote` is not a
      typed block by §5's rules, read by the same function that reads the repo's file. The want of a `run`, of a `smoke`
      or, with `parts`, of a `check` at the top makes it no less a file.
    - **What is read from it** while main is unread: each part's `check` still runs, so **live** is known; `pending` and
      `since` are null for every part and for the repo, and the line reads *main cannot be read — <why>* with each
      part's command. A press is refused as this deploy's always is, in the same words, and the Settings card draws what
      it draws for a typed block.
  - **Which repos.** One whose checkout is on a node only has no line: `check` runs at the home, in a checkout there.
    The cure is a checkout on the home, registered, which need not be the one the person deploys from. One whose agents
    run in a sandbox node has none either: `check` is the repo's own code, and the home runs none of that (§4.4a *A
    sandbox node*).

  Not taken: a key on a `run` block that hides its button, since a `run` the home holds is one it can start; one line
  for each part, since a repo has one place on the page and the filters, the addresses and the opened list all go by
  repo.

  **The newest green commit** (TD-2400; Paul, 2026-11-28; the home's side and `ao promote --green` built by TD-2405,
  the page side, the Inbox promote row's and the Queue's promote line's **Promote `<sha7>`**, by TD-2406). Where the repo sets `precheck`, `auto` promotes
  main's head only once the home's own precheck on that head is green, and a run takes minutes: while merges
  land faster than that, each green verdict lands on a commit main has already moved past (on 2026-11-28 the
  precheck on main took 335–423 s a commit, the team merged every one to ten minutes, and `auto` did not
  promote for over three hours while every precheck on main passed). So the home keeps **the newest commit of
  main its own precheck passed**, and a person's press can make that commit live while main's head is still
  prechecking — a **forward promote**, which writes no hold. `auto` by itself promotes main's head alone; where the
  person has set a number of entries, it promotes this commit too (*A number of entries sets off a promote*, below;
  *designed, not built*, TD-4809).
  - **What is kept.** `~/.shiftlead/promotes/<repo>/green.json`, `{sha, at}`: the commit and when its green
    verdict was read, written only where the reading's `precheck` is not None (the repo sets `precheck`). A
    readings' pass writes it when the checks on main's head read `green` (writing `verdict` `green` onto
    `precheck.json` too where it names main's head, so that run is not read again once main moves), and for the commit `precheck.json`
    names (*The precheck on main*) once that commit is not main's head, its run has ended (the file's `pid`
    set and the process gone, as `precheck_on_main` tests it: the read is made inside `precheck_on_main` on
    every pass that finds those true and no `verdict`, after the `exit` write where that pass makes it and
    ahead of its returns on a head that already carries a status, so a run that ended while main's head was
    green or failed is read too, and a read not yet made is tried again on the next pass) and the file carries no **`verdict`** yet: the pass reads that commit's checks with `read_checks` —
    the fold main's head is read with, the precheck rule among it, through a keyword of its own
    (`rule=True`, `keep=False`): the precheck rule is read, and main's kept state, `_seen` and `_jobs`, is
    neither read nor replaced, as a rollback's read leaves it — writes what it read onto `precheck.json` as
    `verdict`, and writes `green.json` where the commit **passed**: its `precheck` is `success` and the fold
    is not `failed` (`green`, or `pending` while another check still runs beside a precheck that passed — the
    precheck is the check, as main's head's rule has it). Every other verdict is written too, `failed` and an
    `unknown` among them, and an `absent` where the run's `exit` is a number other than 0, so each run's commit is read once; only a read
    that was never made — `read_checks`' fourth part `unread`, a `gh` call that failed — writes none, and
    so does a `precheck` of `absent` for a run whose `exit` is 0 or unknown (None: not this home's child),
    since its status may not yet show, and the next pass reads it again (one `gh` read a pass), until a new
    run replaces `precheck.json` or an hour has passed since the run's `at` (an absent read kept meanwhile as `read`), when what the last read found is
    written as its `verdict` (`unread` where no read was made, which is read and not passed): a run's verdict a failed `gh` kept
    unread past that is lost (accepted: the newer run's commit, if it passes, is the newer green). The read is
    made before a new run's start replaces `precheck.json`, on the same pass, and never holds that start back:
    one more status read for each run of the home's on main, never one for each commit of `live..main`. A write
    replaces the file only where its commit is a descendant of the file's (`git merge-base --is-ancestor`),
    so a verdict read late never moves it back (a commit neither side of the other, after a history rewrite of
    main, replaces it), and never where its commit is the file's own, so `at` is when
    that commit was first read green. Only the home's own runs on main are read: a repo without
    `precheck` keeps no file. The file is never cleaned: after a rollback or a promote past it, its commit is
    no longer in `pending`, and the reading reads no `green` from it.
  - **The reading.** `green: {sha, subject, at, behind}`, derived on every pass from the file and the
    pass's reading, as `acts` is, and set to None by every start (a press's, a rollback's, a green press's,
    `auto`'s), as `stale` is, so a run in flight never serves a kept one; it is on the promote reading where `green.json`'s commit
    is in the reading's `pending` (a commit of `live..main`) and is not main's head — `subject` from
    `pending`, `at` the file's, `behind` the commits from it to main's head (its place in `pending`, newest
    first, from 0) — and while main's head's checks do not read `green` (the plain press covers that), no
    promote or rollback is in flight (an `inflight` intent; the precheck on main running on main's head is
    not one, and is the very wait this answers) and no hold stands (the hold's row and its **Promote**, to main's head, stand in its place,
    *The hold*). It is None otherwise, and where live or main is unread, the two cannot be compared, or
    `pending_more` cut the list before it is found, since then whether the commit is ahead of live is not
    known. Being in `pending` is the test that the commit is ahead of live and on main. A failure standing does
    not clear it: a failure blocks only its own commit, and where that commit is the green one, a failed green
    press, the button is offered again as its retry, as a failure row's **Promote** is.
  - **The press.** `promote` with `green` (§4.7 `ao promote --green`; the Queue's promote line and the Inbox
    row's **Promote `<sha7>`**, §4.5a) is a person's, refused to a session as every press is. It is a branch
    of its own in the RPC, beside the plain press and the rollback, tested before the rollback's (`green` with
    `back`, a `sha` given or not, refused in the existing words, *promote takes --sha or --back, not both*), and takes nothing of the rollback's road (no `resolve`,
    no `run` from main's head, no hold). It takes a fresh survey, as the plain press does, and derives `green`
    on it as it derives `acts` and `stale`, so every refusal below reads the fresh reading, never the held one, and promotes the commit it is given — the one the page showed, so
    the press acts on what the person read; `ao promote --green` gives none and takes the fresh reading's
    `green.sha` — refused in words, naming the reason, where: (1) or (3) is unmet, as for the plain press;
    the commit is not in the fresh reading's `pending` (*`<sha7>` is not ahead of live*: live reached or
    passed it; *live unknown — <why>* where live is unread, so there is no `pending`); a rollback's hold
    stands (*live was rolled back to `<sha7>`: promote main's head, which ends the hold, or roll back with
    `--sha`* — a green press would end the hold, *The hold*, without reaching main's head; reached only from a
    page read before the hold or from `ao promote --green`, since the reading carries no `green` under a hold); its checks, read
    again with `read_checks` with the precheck rule (`rule=True`, `keep=False`, as the file's read is), do not
    pass as the file's write asks (*checks on `<sha7>` are <verdict>*: unlike the plain press it never goes through (2), since a commit that is not green is what
    `--sha` is for); with no commit given, the reading carries no `green` (*main's head is green — ao promote* where it
    is, else *no commit of main ahead of live has passed its precheck*); or its tree cannot be made or holds no usable `promote:` block, as a
    plain press's is refused (*promote `<repo>` failed to start — <why>*, *A tree that cannot be made*). They
    are asked in this order: (1) and (3), the hold, live unread, not ahead of live, the checks, no `green`,
    the start; a `sha` that is main's head is tested before the hold, after `green` with `back`. A
    `sha` that is main's head (never the page's, since a commit behind main's head never becomes it, but a
    caller may give one) takes the plain press's branch, with all its tests. It skips the settle and the
    wait, as any press does. Its reply is the plain press's, `{repo, sha, kind, from, started, log, checks,
    checks_why}`, `sha` the green commit, `kind` `promote`, `checks` and `checks_why` the press's own re-read
    of that commit, with `green: true` and `behind`, the commits of main past it. A newer green commit the fresh
    reading holds than the one the page showed does not refuse the press: the person promotes what they read,
    and the next press, or `auto`, takes main further (accepted).
  - **It is a promote, not a rollback.** (What it does to a standing failure is narrowed by *What a green run does to a
    failure*, below; *designed, not built*, TD-4814: it then keeps only one at a later commit, and a failed run's own is
    written over any other.) The run starts as a plain press's does (*How it reaches `run`*), in
    the detached tree at that commit, its `run` and its `smoke` read from that tree; the intent's `kind` is
    `promote`, `by` the person, `from` what is live, `ahead` the commits it makes live (those of
    `live..<sha>`) and `green: true`. **It keeps a failure whose `blocks` is not its own commit** (a flag
    of `start`'s): every other start clears a failure standing (TD-1554), since a press of a commit is the
    person's word on that commit, but a press of the green commit says nothing of main's head, so a failure
    at main's head still keeps `auto` off that head until main moves past it; and where the green run fails
    while such a failure stands, `failed.json` keeps the standing one (`fail` skips its `failed.json` write and
    does the rest as ever), the green run's failure told by its
    *failed* note and its log alone. It writes no `held.json`, so
    `auto` goes on: with live at the green commit, `ahead_since`
    is the committer time of the first commit past it, so `auto` promotes main's head once that head is green
    and main has stood still for `PROMOTE_SETTLE` or that first commit is `PROMOTE_MAX_WAIT` old, as for any
    live behind main; the Inbox row draws its clock as ever. While the run is in flight the precheck on
    main starts nothing (precondition (3), *The precheck on main*, *When*); a run already going on main's head
    goes on, and a head no run has checked is checked on the pass after the press concludes. Its conclusion is
    any run's: `last.json` with `done`, the tag moved (*The live ref*), the note *promoted `<repo>` `<sha7>` — n
    commits · main is m ahead*, the clause *· main is m ahead* drawn for an intent with `green: true` where m,
    the commits of `<sha>..main` at the conclusion, which `_conclude` computes for an intent with `green: true`
    as it does a rollback's `behind` (in `_passed`, whose test becomes a rollback or `green: true`), is a
    positive count. A failed run blocks its own commit, which is not main's head, so
    it stops no later `auto` start: where no failure stood before it, its row is a failure's at an older commit — under `auto`, the FYI *retry*
    row with the policy's clock, `ahead_since` counting from the first commit past it; with `auto` off, the
    plain failure, counted — and the *failed* note is sent as for any failure; a failed smoke rolls back to `from`, as any smoke does (*The smoke*).
  **A number of entries sets off a promote** (TD-4809; *designed, not built*: the home's side TD-4814, the page's
  TD-4815). While merges land faster than a precheck runs, main's head is never green and `auto` starts nothing. The
  person may give a repo a number, `repos.<repo>.promote_at` (§5): **once that many completed entries are ready to go
  live, the home promotes the newest commit that has passed, main's head or not.** Unset, which is how it starts, `auto`
  does what the text above says, and of what follows only *What a green run does to a failure* and the press's line in
  its run's log hold.
  - **It only adds a way to start.** With a number set, a green main's head still goes live on the settle and the wait,
    however few entries are ready: the number holds nothing back, and work that closes no entry is never left waiting
    for a count it does not raise. What a start by the number does cost is what any promote costs the commits past it.
    `ahead_since` then counts from the first of them, and the precheck on main starts nothing while the run is in
    flight. So a head that turns green just after waits for the settle, or until that first commit is
    `PROMOTE_MAX_WAIT` old, where with no number the wait might have run out already and the head gone live at once
    (accepted: most of what waited is live by then).
  - **What is counted** is §4.5e's *ready to go live*: the completed entries, less those set apart, whose closing commit
    is at or before the **passed commit** (the reading's `passed`, §4.5e *The reading*). It is the number in the title of
    the repo's promote line, by the same function, so there is one number to know. Other changes are not in it.
  - **When it is counted.** On each readings' pass (every five minutes), only where `auto` is on and a number is set,
    from the pass's `pending` and `passed` and the repo reading's `completed`. The files each commit touches and the
    entries' text at main's head are read once and kept until live, `passed`, main's head or `completed` moves. A close
    `completed` does not hold yet is counted on a later pass. Where the count cannot be made (no `completed` read yet,
    git failing, live or main not compared) it is unknown, and an unknown count starts nothing. A watch pass and a
    press, a rollback's among them, count nothing and start nothing by the number: each **carries the held reading's
    `by_count` over** (below), and a press does so before it works out `stale`, which reads it.
  - **When it starts.** On that pass, where main's head does not start by `auto`'s own clocks, the home starts the
    passed commit at once when the count is at or over the number and all of these hold. They are what the person's own
    **Promote `<sha7>`** asks, and what `auto` asks:
    - (1) and (3) are met, and live was read on this pass and is not main's head; (2) is not asked, since it is about
      main's head;
    - no rollback's hold stands. So after a failed smoke that put the last copy back, nothing starts by the number until
      a promote the person presses has concluded (*The hold*);
    - this home promotes the repo, and does not wait for one press after the shared work moved here (§4.4c), asked again
      as the run is about to begin, as for main's head;
    - **no failure stands at the passed commit or at a later one**: one whose `blocks` is the passed commit, or a commit
      the passed commit is an ancestor of, holds it until a commit past the failed one has passed. Where git cannot say,
      it waits for the next pass. So a commit that failed, in a run of the home's or of a person's press, is not started
      again by the number, nor gone round by an older one. This stands on every failed run leaving a failure at its own
      commit or at a later one, which *What a green run does to a failure*, below, sees to;
    - the commit's checks, read again as the press reads them (`read_checks`, `rule=True`, `keep=False`), still pass as
      *What is kept* asks. Where the passed commit is main's head they were read on this pass, and are not read again.
      A read that does not pass starts nothing and is no failure; the next pass asks again.
  - **Main's head failing its precheck does not hold it**, nor does a head still being checked: the passed commit is an
    earlier one, whole and tested.
  - **What it starts** is a promote as **Promote `<sha7>`** starts one (*It is a promote, not a rollback*), `by` *auto*:
    the tree, the `run` and the `smoke` of that commit, no hold, `green: true` on the intent where the commit is not
    main's head, so the note says *main is m ahead*. A failure still standing is by the test above at an earlier
    commit, so this start clears it (below). A run that fails blocks its own commit and is told as any
    failure is; one whose tree cannot be made or whose `run` cannot be spawned is a failure at that commit too (*A tree
    that cannot be made*). Once live has moved the count begins again from what is left.
  - **What a green run does to a failure** (*designed, not built*, TD-4814; for the person's **Promote `<sha7>`** and the
    number's start alike, whether or not a number is set). A run with `green: true` keeps a standing failure **only
    where that failure's `blocks` is a later commit**, one its own commit is an ancestor of, as main's head is. One at
    an earlier commit, or at one on neither side, blocks nothing that `auto` or the number would start, so it goes as it
    goes at any other start. One test says it in three places:
    - the start clears the failure it does not keep, once the intent is written; where git cannot say, it keeps it;
    - the pass that finds both files after a restart does the same (`kept_beside`);
    - a green run that fails writes its own failure over one it does not keep; where git cannot say, it writes its own.
      Where it keeps the later one, that one holds the run's commit too, by the test above.

    So where `auto` failed at W, main moved on, X passed and the person's **Promote `<sha7>`** of X failed, the
    failure that stands is X's: the row names X, `ahead_since` counts from the first commit past X, and the number waits
    for a commit past X to pass. Where W is main's head and X is behind it, W's stands, `auto` stays off W, and the number
    waits for a commit past W.
  - **Each start is kept where it can be counted.** The home's own log says it, and so does the first line `start` writes
    into the run's `<sha>.log`, before the run's output: *started by the number: 10 of 10 completed entries ready, 4
    commits behind main*, and for the person's **Promote `<sha7>`** *pressed by <who>: the newest passed commit, 4 commits
    behind main*. The run logs are kept `runs_keep_days` (30 unless set), while `last.json` holds the newest run alone and
    the notes fold into one.
  - **With `auto` off** the number starts nothing and is kept. A repo with a typed block, and one whose agents run in a
    sandbox node, has no `auto`, so none of this.
  - **In a repo with no `precheck`** only main's head can be the passed commit, since only the home's own runs write
    `green.json`. The number then does no more than skip the settle and the wait on a green head. Its field says so
    (§4.5a).
  - **What the row and the line say.** The reading carries **`by_count`**, `{at, ready, why}`: the number, the count
    (null where unknown) and why nothing starts, null while the count is below the number. It is null where no number is
    set, `auto` is off, live is main's head, a run is in flight, a hold stands, or another home promotes the repo or this
    one waits for a press, and every start sets it null. A watch pass or a press keeps the last count where live is the
    commit it was made at and none of these holds on its own reading, else it is null until the next readings' pass. So
    a press that is refused leaves the row with its clause, and does not call a wait standing that the last pass did not. After `auto`'s own clause, wherever that is drawn, `ao promote status` among them, stands
    *, or once 10 completed entries are ready (7 now)*; with the count unknown, *(not counted: <why>)*; with the number
    reached and something holding it, *· 10 completed entries are ready, but <why>*, the why being *the promote of
    `<sha7>` failed: it waits for a later commit to pass*, *git could not compare `<sha7>` with the failed `<sha7>`*, or *checks on
    `<sha7>` are <verdict>*.
  - **A wait that stands** counts, while the number is set and the count is known and below it, from no earlier than the
    passed commit's `at` in `green.json` where that commit is ahead of live. A busy main whose prechecks go on passing
    is then what the person asked for, and is not told as a wait; two hours in which nothing passed is told as ever.

  Not taken: a number that also holds a green main's head back, which would strand the last few entries of a quiet day
  unless a time limit came with it; and a limit in hours, which Paul turned down for a count.
  **The live ref (TD-1437).** For each repo with a `promote:` block that has a `run`, the home keeps a tag on the
  repo's origin, **`promote/live`**, at the live commit, so a check run against the forge can see what
  runs (§4.9b *A live check waits on a gate for its build to be live*). A tag rather than a branch: it is
  in no branch list or PR base picker, and a branch protection rule never refuses it; it must not be
  matched by a tag protection rule. It says which commit is live, so on a public repo that is public
  too. It assumes one home per origin: a second home that promotes the same repo reads the first's tag
  as someone else's, below. (TD-3958: with several homes on one repo, only the one that does its
  shared work pushes the tag, §4.4c *Work that belongs to no team*; and it alone promotes a repo whose live copy is one for
  all homes, TD-3971.)
  **The home tags only a commit a run finished at** (TD-1554; Fable's F132 form, Paul's Hold on TD-1437). A
  run **finishes** when it concludes — `check` reads its commit, the run has ended, and its smoke, where the
  run's tree's block has `smoke:`, has passed (*The smoke*, below) — and the conclusion then writes **`done`**,
  its time, into `last.json`, the record the run's first reading wrote (*The outcome*). Each full pass that
  reads **live** at the commit `last.json` names with `done` set, a commit of `origin/main`, with no promote or
  rollback of the repo in flight, and the watch pass that concludes a run, reads the tag and a branch of that
  name with one
  `git ls-remote --refs origin refs/tags/promote/live refs/heads/promote/live`, off the loop, so a tag
  deleted or moved between promotes is seen within a full pass. Every other pass reads and pushes nothing:
  - **a run in flight** — its smoke included, though `check` already reads the new commit (*The promote is
    in flight until the smoke ends*, below): a tag at a build whose smoke then fails would lift a gate no
    rollback puts back;
  - **a run that did not finish** — `last.json` names its commit with no `done`: a run that failed after
    `check` read it, a failed smoke that rolls nothing back, and a rollback whose own smoke failed, so a
    failed build is never tagged, whatever the failure's state;
  - **a copy installed by hand**, which `last.json` does not name (*A copy installed by hand*, below).
  One rule stands where the failure's, the smoke's and a dismissed failure's exceptions stood: nothing is
  tagged that no run finished at, and no other file is kept for it. A `last.json` written before `done` was
  reads as not finished. The run that promotes the build is concluded by the new home, which writes
  `done`, so the window is only a repo whose last run predates the build: there the row reads *installed
  by hand* until its next run concludes, though the build chip's `promoted` still reads *by auto* or *by
  you* from the same `last.json` — accepted. While
  live is at any commit but the one a run finished at, the tag stays where the last push left it, so it may
  name a build no longer live — after a hand install of an older commit, or a run that failed after `check`
  read it — and a gate it lifted stays lifted, as one lifted before a rollback does: accepted.
  **A copy installed by hand** — `docs/promote.md`'s pair, or its going back by hand — is tagged only by a run.
  While live reads main's head and `last.json` does not name it with `done`, the row (§4.5a *Inbox row:
  promote*) is drawn under FYI, uncounted, *installed by hand — promote to tag it* — never while a run is in
  flight, any failure stands or a hold stands, whose rows stand in its place (the held row's
  Promote is the same press) — and its **Promote**, or
  `ao promote`, is taken, never refused as *nothing to promote*: the press runs `run` again at that commit,
  its smoke too, and the pass that concludes it writes `done` and tags it (a run whose `from` is its own
  commit writes as `last.json`'s `from` the standing `last.json`'s `sha`, the last commit a run put live, or
  that file's own `from` where the two are the same, so `--back` still goes somewhere; with no `last.json` at
  all, `from` null, so `--back` is refused as *never read*, as after any run whose `from` was not read), its note reading *promoted
  `<repo>` `<sha7>` again — tagged* (a rollback to the live commit's: *rolled back `<repo>` to `<sha7>` again
  — tagged*). The press at main's head is refused as *nothing to promote* only when a run finished there
  **and** no failure blocks it, so a failure at main's head is always a press away from its retry. Its `from` is the commit itself,
  so a smoke that fails on it rolls nothing back (*It never rolls back a rollback*): a failure stands,
  blocking that commit, with live where it was. `auto` never starts it: live at
  main's head is nothing for the policy to promote, so a hand install under `auto` is tagged by the next run
  that concludes, after the next merge. A hand install of an older commit is tagged by a rollback to it
  (`ao promote --sha`), as any going back is: a rollback whose commit is live already is refused only when a
  run finished at it, so this one is taken, runs that commit again and tags it when it concludes. Its `from`
  is its own commit, so it **writes no hold** (none stood for the hand install, and a hold *rolled back from*
  itself would name nothing; one standing already is kept as it is), and its failed smoke rolls nothing
  back, its failure blocking main's head as any person's rollback's does; `auto` goes on as it would after the hand install, which is why `docs/promote.md`'s going back by hand turns
  `auto` off first.
  The sha compared is the ref's own object as `ls-remote`
  prints it (`--refs` leaves out an annotated tag's peeled `^{}` line), so an annotated tag (its tag
  object's sha) never reads as at the live commit. A read that
  fails (the origin not answering, refused, timed out) is no reading: it pushes nothing, keeps the
  lease and the noted lines, is logged and is read again on the next full pass; only a read that
  answers can find a ref absent. Then, by what it finds:
  - **a branch `promote/live`**, which may shadow the tag (the forge reader resolves a ref by name):
    the home keeps its lease, pushes nothing, and sends the person one `system` note, as the promote's
    *promoted* notes go (§4.10): *a branch promote/live on <repo> shadows the home's live tag: delete it
    (`git push origin :refs/heads/promote/live`)*. While it stands the tag's noted line is neither read
    nor cleared; once it is gone, the tag is read as below;
  - otherwise, **the tag at the live commit**: adopted as the lease if the lease differs (a push that
    landed before its lease was written); nothing is pushed;
  - **no tag**: the home pushes onto the absent tag;
  - **the tag at the stored lease**, the lease not the live commit: the home pushes with the lease;
  - **the tag anywhere else** — at another commit with no lease stored, or at neither the lease nor the
    live commit — is someone else's: the home clears the stored lease, pushes nothing, and sends the
    person one `system` note: *the promote/live tag on <repo> was moved by someone else: delete it
    (`git push origin :refs/tags/promote/live`) and the home pushes it again*.
  Each note is sent once per ref and sha it was found at; until it is acted on, the checks read
  what that ref names (an annotated tag through its commit, as the forge resolves it, so the checks may
  pass against an annotated tag the home calls someone else's), and a lift from it is caught by review.
  The push is `git push --force-with-lease=refs/tags/promote/live:<lease> origin <live>:refs/tags/promote/live`,
  from the checkout, its lease empty onto an absent tag. The lease is **`promotes.<repo>.live_ref`**,
  the sha the home last pushed or adopted, written to `~/.shiftlead/promotes/<repo>/live_ref` beside
  `last.json`, and each ref's last note in `live_ref_noted` beside it: at most two lines, one per
  ref, its ref and sha (`refs/heads/promote/live <sha>`, `refs/tags/promote/live <sha>`), a new
  note of a ref replacing that ref's line alone, so a branch note never stands for a tag note and
  a tag noted before a branch came and went is not noted again. A read that does not find a noted
  ref at its noted sha (the branch gone, the tag absent or elsewhere) clears that ref's line, so a
  ref put back at a noted sha is noted again; a landed push clears the tag's line too, since it moves
  the tag. A pass that reads nothing (a run in flight, a failed read, a live *unknown* or off
  `origin/main`, a live no run finished at) keeps the lines,
  so a ref removed and put back at its noted sha
  within it is not noted again. Both files are read at every read, never held from the home's start:
  a press's or a rollback's own full read carries no earlier reading, and a promote of this repo restarts the home that
  pushed it; the reading's `live_ref` is a copy for
  `ao promote status` (its `--json`'s `promotes.<repo>.live_ref`, §4.7).
  The read and the push run in the
  pass's thread under the promote lock, so no promote moves **live** between them. A push refused for its lease
  (the tag moved between the read and the push) changes nothing: the next read acts on what is there.
  Any other failure of the push is logged and retried on the next full pass. A live that is *unknown*, or a commit
  `origin/main` does not hold, reads and moves nothing. The tag is the home's alone: no session pushes
  it (the briefs say so), and a lift read from a tag someone else moved is caught as any forged lift
  is, by review. A push that lands, or an adoption that changes the lease (the tag put at the live
  commit by hand reads at once too), clears that repo's last-swept day (the event runner's `_swept_on`,
  §4.4), or, while its sweep is running, adds it to `_resweep`, which clears its day when that run
  ends; the check reads the forge, so the next sweep reads the gate (once past the start's quiet time, §4.6), and only its lifts PR is
  written from the clone as last fetched. GitHub and GitLab both answer `file-contains` at a tag (the
  forge reader resolves a ref by name).
  **The live copy is read as installed** (TD-3344). `check` reads which commit is live, not whether the venv
  still holds what was installed: a `pdm sync` or `pip install -e` aimed at the live venv makes it an editable
  install of a worktree, the running units keep the modules they have imported, and the pages fail one by one as
  each loads a template it has not loaded yet, with nothing saying why. So the host agent reads **its own
  install** — the venv its
  interpreter is in — at its start and on the reports' cadence with the promote readings, and keeps it on `host`
  as **`install`**: `{state, why, url, pending, restore}`, `pending` the unconfirmed reading below or null, `state`
  null until a first reading stands, and `restore` the restore line, there only while `state` is *not as built*.
  - **What it is read against: the install record.** `ao service install` writes `<home>/installed.json`,
    `{prefix, commit, source, at}` — `prefix` its own `sys.prefix` with symlinks resolved, `commit` and `source`
    its build record's (§4.4 *Version skew is survivable*) — whenever that build record holds a commit, before
    it restarts the units; an `ao service install` from an install with no build record (an editable one, a
    wheel built outside a checkout) leaves the file as it stands and never removes it. The host agent reads
    `install` only where that file names its own `sys.prefix`, resolved the same way. The gate is the record in
    the home, not the agent's own build record, because an editable install has none (the same record says
    which agent may write the sessions' bin, §4.1 *Who writes it*): a host agent the units
    restart over a live venv a session made editable (a reboot, `Restart=on-failure`, a restart because the
    pages answer 500) runs the worktree's code with `build.info()` empty, and it is the agent that must say so.
    A dev run (`pdm run shiftlead-agent serve`, its prefix the checkout's `.venv`) and a scratch home's agent
    (its home's own, with no record) read nothing, and `install` is absent; so does a home whose last
    `ao service install` predates this build, until the next promote writes the record.
  - **What makes it not as built.** `state` is **`as built`**, or **`not as built`** when either reading of the
    venv's `purelib` (`sysconfig`'s, of the agent's own interpreter) says so: the `shiftlead` distribution's
    `direct_url.json` there carries `dir_info.editable: true` (*an editable install of `<url>`*, the `url` its
    `file://` path), or a package the build installed, `shiftlead` or `sessionorc`, has no directory there
    (*`<package>` is gone from the live venv*). A read that fails keeps the last `install` as it stands and is
    logged.
  - **A promote passes through it, so one reading is not enough.** `pip install --upgrade` uninstalls the old
    `shiftlead` before it installs the new one, so every healthy promote leaves `shiftlead` with no directory in
    `purelib` for a moment, and a reading that lands there would note a broken copy and print a restore line that
    reinstalls over the running promote. So no reading is taken while any repo's promote or rollback is in flight
    (an `inflight` intent, *The promote is in flight until the smoke ends* below), and one taken then is thrown
    away, the next tick reading again; and a reading of *not as built* is first kept as `pending`, shown nowhere and noted to nobody, and
    becomes `state` only when the next reading, on the reports' cadence (five minutes on), says it in the same
    words. A reading of *as built* stands at once and clears a `pending`. The pair by hand, which the home does not
    see in flight, takes seconds, so the second reading finds it done; a lasting breakage is told within one
    cadence of its first reading. A non-editable install of another commit is not this reading's: `check` reads its commit
    as live, and the promote readings tell it (*A copy installed by hand*).

  It is shown where the promote is read:
  - `ao promote status` prints it first, above the repos' lines: *the live copy is not as built: an editable
    install of /home/…/worktrees/build-td-3318 — put it back: `<the restore line>`*, and `--json` carries the
    reading as a `host.install` key beside the repos';
  - `ao doctor`'s **agent** line is a lack with the same words and the line as its cure (§4.7);
  - the person gets **one system note** with the same words, once per `url` and reading, so a state that
    stands notes once, across a restart of the home too (what was told is in the host record, `install_told`,
    until a reading of *as built*), and a second breakage notes again; a note is all the page draws, since the Inbox's
    promote rows are per repo and this is the home's own install.

  The **restore line** puts back the commit the record names, without a press, since the press needs a host
  agent that may be what broke. It is printed with absolute paths, `<prefix>` the record's `prefix`, `<root>`
  the checkout of the registry's repo whose checkout is, or holds as a worktree, the record's `source` (its promote
  tree is its worktree, git's entry for it gone or not), and
  `<tree>` that repo's promote tree (`~/.shiftlead/promotes/<repo>/tree`). The tree is at the commit the
  repo's last run *started* at, not the one it made live (`start` makes it before `run`, and nothing moves it
  back when the run fails), so the host agent reads the tree's `HEAD` with each reading:
  - at the record's `commit`: `<prefix>/bin/pip install --upgrade '<tree>[ui]' && <prefix>/bin/ao service install`;
  - anywhere else, or with no tree: the same line led by `git -C <root> worktree remove --force <tree>;
    git -C <root> worktree add --detach <tree> <commit> && `, as `docs/promote.md`'s going back by hand is;
  - with no such repo: *the pair by hand (docs/promote.md), at `<commit7>`*.

  The person's or the anchor's to run, as *Who runs the pair by hand* says. A **Promote** press cures it too, and
  `auto` goes on as it would: the reading blocks nothing, since a promote's `pip install` replaces an editable
  install with the wheel. Until the units restart they run what they imported, so the reading is the warning
  before a restart runs a worktree's code; after one it is the reading that still names it.
  **A rollback** is a person's press with a commit: `ao promote --sha <commit>` or `--back` (§4.7),
  never the page's, since the page may be what broke, and the policy's only after a failed smoke
  (*The smoke* below). A press of one while main cannot be read is refused in `unmet`'s words, *main
  cannot be read: <why>*, before its commit is resolved, since *Which commit* asks `origin/main`
  (TD-2354; *designed, not built*, TD-2363: today it is refused, as a plain press is, as having no `promote:` block).
  - **Which commit.** The home fetches, then resolves the commit in the checkout. It is refused when
    it is not hex (a branch, a tag or `HEAD` would be read in the person's checkout, not on main),
    when it names no commit or more than one, when it is **not an ancestor of `origin/main`** (a
    branch is never promoted, `docs/promote.md`; a hotfix is a merge and then a press), and when it is live
    already and a run finished at it (`last.json` names it with `done`; a copy installed by hand there is
    taken, *A copy installed by hand*). Main's head is the plain press, by the path above. `--back` is `from` in
    `~/.shiftlead/promotes/<repo>/last.json` — `{sha, from, at, by, kind, done}`, `done` set by the conclusion alone (*The live ref*), the rest written on the first pass whose
    `check` reads the run's commit (*The smoke*, *When and where*: `read_at`), `from` being what
    `check` read before the run — so a run killed at the bound after that reading leaves it, and
    `--back` then goes to its `from` — and is refused when there is no such
    record or its `from` was never read, and **while a hold stands**: the last promote was then the
    rollback, and its `from` is the commit the person went back from.
  - **How it reaches `run`.** The checkout stays where the person left it, for a rollback and for a
    plain promote alike (TD-2314: a promote too runs in the tree, at main's head). The home adds a detached
    worktree of the checkout at the commit, `~/.shiftlead/promotes/<repo>/tree` (`git worktree add
    --detach`; one left by an earlier run is removed first), and starts `run` **there**, which is
    why §5 says `run` makes live *the tree it is started in*. It is the one write the promote makes
    to a repo: an entry in the repo's worktree list, touching no branch, no index and no file of the
    person's tree (git runs the repo's `post-checkout` hook, if it has one, in the new tree). For a
    promote the block's `run` is read from the tree's own `.shiftlead.yml`, as `smoke:` is (*The smoke*), so the
    `run` that starts is main's head's whatever the checkout has checked out (TD-2314); for a rollback `run` is
    read from main's head, and `check` from main's head for both (precondition (1), *The block is main's
    too*), so a rollback's `run` names a path, and what runs is that path as
    the commit had it; a commit older than the script fails to start, and reads as any failure does.
    **The tree stays** until the next promote or rollback of that repo starts, which removes it:
    what was installed from it may name it as its source, as this repo's build record does to say
    how far main is ahead.
  - **What stands in its way.** Precondition (1) is the commit, resolved as above: the checkout's tree
    is not what is installed, so a rollback, as a promote, goes through with a branch checked out there
    or a change left in it; it asks only that main be read at all (above, TD-2354; *designed, not built*, TD-2363).
    (2) is the person's word, as on any press, and the reply says what the checks read on *that*
    commit. Of (3), a run in flight refuses it and **a failure never does**: the rollback clears it
    as it starts, as any press does (*Promote*).
  - **What the repo may refuse.** `run` is started with `SHIFTLEAD_PROMOTE_SHA` (the commit),
    `SHIFTLEAD_PROMOTE_FROM` (what is live, empty when unread) and `SHIFTLEAD_PROMOTE_ROOT` (the
    checkout, for what a run needs that no commit holds), on every promote. The home knows no repo's
    schema, so a commit that cannot be gone back to (one older than a migration) is the repo's `run`
    to refuse, by exiting before it changes anything: live reads as it did, and the row is a failure
    with the script's own words in the log's last lines.
  - **The outcome** is `check`'s, as ever: live reads the commit → done, `last.json` written, and
    the note reads *rolled back `<repo>` to `<sha7>` from `<sha7>` — main is n commits ahead*. The
    wheel and the nodes follow as after any promote: the run writes the wheel of what it installed,
    and that is the newest.
  - **The hold.** A rollback whose `check` reads its commit, its `from` another commit (*A copy installed by hand*), writes `~/.shiftlead/promotes/<repo>/held.json` (before its smoke, if it has one, *The smoke*) — `{sha,
    from, main, at}`, with `by` and `why` when a failed smoke started it (*The smoke*) — and the reading carries it as `held`. **While it stands the policy starts
    nothing for that repo**, whatever `auto` says and however far main moves: the commit the person
    went back from is still on main, and a later merge that is not its cure would put it live again.
    The hold ends by the person's word alone: a plain press that concludes (main's head, by then
    holding the cure or the revert), after which `auto` goes on as if nothing had been held. There is
    no Dismiss (TD-1554): a person who wants `auto` back presses Promote once main holds the cure, the
    press doing what `auto` would then. **With a failure standing too** (a plain press under the hold that failed) the person's next
    press clears the failure as it starts and ends the hold when it concludes. **A second
    rollback under a hold** rewrites `sha` and `at` and keeps `from`: what the person first went
    back from is what the row goes on naming. The row (§4.5a) is drawn while it stands and says
    *rolled back*, never *behind*: live is older than main because a person put it there.
  - **What it does not reach.** The press is an RPC, so it needs a host agent that answers and an
    `ao` that runs. Below it are a live copy that does not start and one whose host agent answers but
    whose `ao` does not run: the person makes the worktree and starts the repo's `run` in it by hand (*Who
    runs the pair by hand*), and this repo's `docs/promote.md` says so beside the promote's own pair.
  **The smoke** (TD-804). CI judges a commit on fixtures, so a build that breaks only on the person's
  real state passes it. A repo's block may carry **`smoke:`** (§5), a command the home runs **after
  `check` reads the new commit**, to say whether what is now live works.
  - **When and where.** It starts on the pass whose `check` reads the run's commit **and whose run
    has ended** (`alive(pid, started)` false; TD-1031), for a promote and a rollback alike. A `run`
    may change what `check` reads before it restarts what serves the pages — this repo's `pip install`
    writes the build record `check` reads, and its `ao service install` restarts the units after —
    so a smoke started on `check` alone met a UI going down (three failed smokes, 2026-10-20 to
    2026-10-26, each a rollback and a hold). The wait is **every promote's**, not the smoke's alone: a
    repo with no `smoke:` concludes on `check` and the run's end too, so it is never told *promoted*
    while its run is still restarting. Until the run ends the promote stays in flight as a run — the
    row and `ao promote status` keep *promoting `<sha7>` · started <t>* — and `PROMOTE_BOUND` kills
    one still alive as ever: a run killed there after `check` read its commit is a failure as any
    other — its why the existing *still running after 20 minutes: killed* with *(live read `<sha7>`)* after it —
    keyed on `read_at` standing, not on that pass's live, so a pass reading live unknown still says it, live left where it
    reads, and never a smoke's failure, so no smoke rollback follows it; a rollback killed so fails
    beside its hold. *The run has ended* is `alive(pid, started)` false; an intent with no `started`
    (one written before it was kept) is judged by its pid alone, as before, and a `pid` that is null
    is ended — a gap accepted for a home that died between the intent's two writes, whose run may
    still be going. **Once `read_at` stands, a pass whose `check` cannot read** (live *unknown*, as
    while `pip` replaces the package) waits for a reading within `PROMOTE_BOUND`, as `auto` does, and is never
    the *run ended and live unknown* failure: the commit was read once. Past the bound with live
    still unread it fails plainly — *live still unknown after 20 minutes — <live_why>*, nothing to
    kill, never a smoke failure, a rollback failing beside its hold. A reading of another commit
    after `read_at`, the run ended, fails as before (*the run ended and live is …*), `last.json`
    standing. **What the first reading writes**: `last.json`, and a rollback's
    `held.json`, are written once, on the first pass whose `check` reads the commit, the run ended or
    not: the same pass sets the intent's `read_at` and writes `inflight.json` right after the two
    files, so a later pass, or a home restarted between the reading and the run's end, does not
    rewrite them — save a home that died between the two writes, which writes them again, their `at` the
    later pass's. The build chip (§4.5a) then names the commit *promoted* from `last.json` through
    the window while the row says *promoting*: accepted, since live does read it — a rollback whose run
    then hangs to the bound fails beside its hold, never without one. `check` stays the installed
    copy's build (the repo's choice, §5), and the home reads no exit code, so a run that installed and
    then failed its restart (this repo's `ao service install` after `pip install`) ends reading its
    commit with the old units serving: the smoke is what catches that, and this repo's compares the
    running build — `ao service status --json`'s `build.built_from.commit` — with the full
    `SHIFTLEAD_PROMOTE_SHA`, failing on a null `build` or a missing commit, its last line *running
    build <sha7> is not the promoted <sha7>* or *running build unknown* (TD-1041) — read from the
    smoke's own `ao service status --json` read (`ao status --json` is the session list, with no
    build), and skipped with a line saying so when
    `SHIFTLEAD_PROMOTE_SHA` is unset (a smoke run by hand). A repo with
    no smoke accepts the gap. It runs in the tree `run` was started in, `promotes/<repo>/tree`, for a promote
    and a rollback alike (TD-2314). **`smoke:` is read from that tree's own `.shiftlead.yml`
    when the run starts**, not from the checkout's, and is kept on the intent. So the smoke that runs is
    the one that commit carries, and a pull that moves the checkout during the run changes nothing.
    A repo whose block (main's head's) has no `smoke:` concludes on `check` and the run's end with its
    note unchanged. Where
    main's head's block has one but the tree's does not (a rollback to a commit older than the
    smoke; a tree with no `.shiftlead.yml` reads as no block), no smoke runs and the note says
    *no smoke in `<sha7>`*. A tree whose file or block cannot be read runs none either: *no smoke
    read in `<sha7>`: <why>*.
    It gets `SHIFTLEAD_PROMOTE_SHA`, which for the smoke is the commit now live, along with
    `SHIFTLEAD_PROMOTE_FROM` (what was live before), `SHIFTLEAD_PROMOTE_ROOT` and
    **`SHIFTLEAD_PROMOTE_KIND`** (`promote` or `rollback`). Nothing names a URL or a port: what
    *live* is, and how to reach it, is the repo's, as it is for `check`. It is detached as the run
    is, and its output goes on to the run's log after a line `── smoke ──`.
  - **How it is judged.** By its **exit code**: 0 passes, 75 is **no verdict** (*A smoke that cannot
    judge*, below), and anything else fails with the smoke's own last line as the reason. Unlike `run`,
    a smoke restarts nothing.
    - The home starts it through a wrapper that writes `{sha, exit, at, last}` to
      `~/.shiftlead/promotes/<repo>/smoke.json` when the smoke ends. So an agent restarted
      mid-smoke reads the result rather than a lost child's exit.
    - `last` is the smoke's last non-empty lines (twenty), which the wrapper keeps as it copies the
      output to the log. The reason is read from there, since whatever else writes to the log after
      the smoke (the run's own closing lines) would otherwise stand in for it. A smoke that kept no
      line at all (`last` empty) fails as *it exited <code>*, never with the log's tail. A result with no
      `last`, and a smoke that wrote no result, read the log's last line after the mark. The result is written once
      the shell exits, not when its output closes, which a child the smoke left behind may hold.
    - A smoke gone with no result written fails.
    - So does one past **`SMOKE_BOUND`** (ten minutes), which is killed at the bound as the run is,
      but only while the pid is still the smoke. Once the smoke starts, the run's `PROMOTE_BOUND`
      no longer applies: the run reached its commit, and `SMOKE_BOUND` from the smoke's start is
      the only clock.
    - A repo with no `smoke:` concludes as before, with no smoke, on `check` and the run's end. So does a rollback to a
      commit older than its repo's smoke, whose tree's block names none.
  - **The promote is in flight until the smoke ends.** The intent stays in `inflight.json`, with
    `phase: smoke` and the smoke's pid, start time and `at`. So precondition (3) refuses a press,
    `--back` included, and `auto` waits through the smoke.
    - When `check` first reads the commit, `last.json` is written, once (*When and where*: `read_at`),
      and so is a rollback's `held.json`. A restart of the home mid-smoke therefore finds both, and a rollback's failed
      smoke stands as a failure beside its hold.
    - **A plain promote's hold is cleared only when its smoke passes** (at the `check` reading and the
      run's end for a block with no `smoke:`), since that is when it concludes. So under a hold, a press whose smoke
      fails rewrites the standing hold, and a smoke rollback that cannot start leaves the hold beside
      the failure.
    - The note waits for the smoke: *promoted `<repo>` `<sha7>` — n commits · smoke passed in
      48 s*. A smoke whose last line is *smoke passed; …* has what follows on the note after it, `; `
      apart — what it told beside the pass (this repo's: a page over its budget, a reach refused, the
      browser half skipped).
    - Meanwhile the row reads *checking `<sha7>` live · started <t>* under FYI with its press
      disabled, and `ao promote status` uses the same words.
    - The nodes are not held back. `run` wrote its wheel before the home restarted, so a node that
      is behind follows that wheel during the smoke, and follows the rollback's wheel after a
      failed smoke (§4.4a).
  - **A failed smoke puts back what was live before**, at once. This holds under `auto` and a
    press alike, and whatever the repo (Paul's steer m-bf390074fccb, the default). The home starts
    a rollback to the intent's `from`, with `by: smoke`. **It is the one rollback that is not a
    person's press**: a copy the smoke found broken should not stay live until a person reads a
    row.
    - It goes as any rollback goes: the tree, the variables, its own smoke and the hold. It
      always runs, even under a standing hold, which it rewrites as a second rollback does.
    - The hold it writes carries `by: smoke` and `why`, the failed smoke's *smoke failed on
      `<sha7>`: <the log's last line>*.
    - The row then reads, under *Needs you* and counted: *`<repo>` · live `<sha7>`, rolled back
      by the smoke from `<sha7>` <t> ago — <why> · main `<sha7>`, n commits ahead · checks … ·
      held*.
    - The note reads *rolled back `<repo>` to `<sha7>`: the smoke failed on `<sha7>` — <why>*.
    - The hold ends as any hold does: a press that concludes once main holds the cure, its smoke
      passing.
    - A rollback that cannot start (its tree cannot be made) stands as a
      failure of the promote, with live left where it is. Its `failed.json` carries both reasons:
      *smoke failed on `<sha7>`: <why>; its rollback could not start: <why>*.
    - A rollback whose `run` does not conclude stands as a failure, as any run does. Either failure
      blocks the commit the smoke failed on, the rollback's `from` (*Promote*), so live left at that
      broken build is never promoted over by `auto` until main moves past it.
  - **A smoke that cannot judge** (TD-2513, TD-2918) exits **75**
    (`SMOKE_NO_VERDICT`, sysexits' *temporary failure*): what it would read was stopped by hand, what it
    must read to pass could not be read for a slowness the old build had too, or its deadline left part of
    it unchecked, so its result is neither a pass nor a fault of the build (this repo's: *What the host
    agent not answering means*, *The running build is never excused* and *The smoke's own deadline*,
    below). The home rolls nothing back for it and concludes nothing: the result stands as a
    **failure** in `failed.json`, *smoke could not judge `<sha7>`: <the reason>*, the reason being the
    smoke's last line without its own opening *smoke could not judge:*, so the words are not doubled, live
    left where it is, as in *It never rolls back a rollback* — under *Needs you* with the smoke's words,
    the *failed* note sent as for any failure, blocking the commit *Promote*'s `blocks` names for its run — and the
    next run started clears it: the person's press, which runs the smoke again, or, with `auto` on, the
    policy's promote once main has moved past `blocks`. A rollback's smoke that cannot judge
    stands so beside its hold, which keeps `auto` off until a press. A rollback started then would undo a person's stop, since this repo's
    `run` ends in `ao service install`, which starts the units again, and would buy nothing against a
    slow host. A stop by hand is honoured only until the next promote: under `auto` the next merge's
    `run` starts the units again, as it does today. A home older than this reads 75
    as any other failure.
  - **It never rolls back a rollback.** In three cases a failed smoke leaves live where it is:
    a rollback's own smoke fails (the person's or the smoke's), no `from` was read, or `from` is
    the commit itself. The result stands as a **failure** in `failed.json`, with *smoke failed on
    `<sha7>`* and the log's tail, under *Needs you*. It blocks the commit *Promote*'s `blocks` names for
    its run (a promote's own commit, a person's rollback's `main`, the smoke's rollback's `from`), as any
    failure does, and the person's next press clears it. After a rollback that leaves the failure beside
    its hold, that press clears the failure as it starts and ends the hold when it concludes, as *The
    hold* says.
  - **What it is not.**
    - It is no gate before the promote. Nothing runs a build against a copy of the person's state
      before it is live. A second host agent on a copy of the home acts on what it reads: the
      tick restarts members, pulls checkouts and reconciles sessions on its own tmux. That is
      safe only if every act is fenced, and no mode of the agent fences them. So a bad build is
      live for the run's and the smoke's minutes, and then put back.
    - It is not a staging step. A staging target belongs to the repo's `run`: a `run` that deploys
      to staging, tests it, and exits before touching production when that fails reads as any
      refused run (*What the repo may refuse*). The smoke checks what `check` calls live.
  - **This repo's smoke** is `scripts/smoke.py`, run by the live venv's interpreter in the tree.
    It presses nothing and changes nothing.
    - It waits up to 90 seconds for the UI's plain port to answer, since the run restarts the UI
      after the agent. The address is read from the installed unit's `ExecStart` (`--bind` and
      `--port` in `shiftlead-ui.service`): loopback when `--bind` is absent or `0.0.0.0`, and
      `DEFAULT_PORT` when the unit is absent or names no port.
    - It loads the Sessions page (`/`), the Inbox (`/inbox`), the Queue (`/queue`), the Repo
      (`/repo/shiftlead`) and Settings (`/settings`). **It loads no Focus**: opening one is the
      person's *seen* (§4.2), and its attach sizes the pane (§4.6). Both are the person's acts.
    - **It never tells the home that the person is looking** (TD-3183): a page open in a headless browser reads as visible,
      and would say so on its event stream and its count read, so whatever fell due in the next two minutes would be told to
      nobody (§4.10 *Looking*). The browser half, the reading before the install's too, makes each page's document read as hidden
      before the page's own scripts run. The stream still opens and the browser's cache still works, so a load is what it
      was, and its times stay comparable with the budgets and with the reading before the install.
    - **It tells of a page wider than its window** (TD-2895, built by TD-3170): once the browser half has loaded a
      page for the second time it sets the window to 1440, 1101, 820, 721, 390 and 360 px wide in turn (§4.5 *Widths*: each shape at a common width and at its
      narrowest), and where the document is wider than the window at any of them says so on its last line, one line a page,
      *Sessions / wider than the window at 1101 px (1139 px), 820 px (1139 px), 721 px (1139 px)*. It fails nothing, as a budget does: a page that scrolls sideways is not a broken one. No page is
      loaded again for it, it starts past no `DEADLINE`, and the reading before the install skips it. It reads once the
      page is laid out whole (§4.5 *Responsiveness* rule 4, TD-4495): a page still carrying `data-soon` at the page's
      bound has no widths read, and the last line says that instead.
    - A page **fails at once** on a status other than 200, a body that does not end its `</html>`, a
      gzipped body that does not read, a connection refused once the port has answered, or an uncaught
      script error: each is the build's.
    - **It tells of a Queue that keeps the browser busy** (TD-4492; built by TD-4496, the reads in
      `scripts/smoke_tasks.py`): last of all, the browser half reads the main thread's tasks of `/queue` and
      `/queue?filter=needs-you` as §4.5 *Responsiveness* rule 4 (*How the figure is read*) says, three reads of each,
      the two pages in turn, each after a load that is not read. Each page is read in a browser of its own with a profile
      on disk, in a temporary folder removed after the run however it ended (the smoke makes that folder, so a child it
      cuts leaves none behind: a cut child's browser runs on for a moment, writing to its profile, so the removal first
      waits, up to `GONE_BOUND` (10 seconds), for every process whose command line names the folder to end; one still
      there is said, and the folder removed all the same), and three loads that are not read come before a
      page's first read (built by TD-4850; *How the figure is read*). A read
      is a Playwright trace of one load up to five seconds after its first paint, not ten: no unasked re-read is sent
      before that, so it holds the load's own tasks, and the hidden document (above), on which a re-read draws whole,
      does not change it. A page that says its rows are still loading is not read, and a read whose trace does not show
      `app.js` taken from the profile's code cache is no figure (*not judged: 0 of 3 reads (app.js compiled afresh)*).
      The log has a line a page, its median by processor time and by the clock, the size of the largest task of any read
      and the load (the median of the
      one-minute loads as the reads started): *tasks Queue /queue · 176 ms of processor time (427 by the clock),
      largest 98 · load 30.1 on 24 CPUs*. Over 300 ms at a load the rule judges at, the promote's note has a line,
      *Queue keeps the browser busy: 340 ms of tasks over 300 ms after the first paint — load 30.1 on 24 CPUs* (*Queue,
      needs you* for the other); past that load the log's line ends *not judged* and the note has none. A page with
      fewer than three figures judges nothing, the log saying why (*tasks Queue /queue · not judged: 0 of 3 reads (the
      rows are still loading)*): a browser that gives no trace, or one with no processor times, a read that failed, or
      no time left, or `app.js` not from the cache. A read's trace is stopped only once the main thread has answered
      after the window, waited for up to
      10 seconds, since a task still running as a trace stops is not in it (past that the page is not read, the log
      saying why). It fails nothing. It takes some 40 seconds, starts no read that could end past `DEADLINE` (a read's
      loads at their bound, its window and that wait: 95 seconds for a page's first read, 55 for each after), and is
      counted in the child's uncut timeout; a
      child cut in these reads, or exiting nonzero in them (a browser that died, say), has failed nothing, since its
      pages are done, and the log says the exit. The reading before the install skips them, and so does a
      run where a page has failed other than by being slow, which fails the build at once. The two reads by hand are the
      same functions: `scripts/smoke.py --tasks` reads the installed UI's two Queue pages, or those of an address given
      after
      it, and exits (`--page /`, repeatable, reads the pages named in their place: the Sessions page among them),
      `--reads` (nine) reads of each over `--window` (ten) seconds, printing each read and the medians;
      over ten seconds a re-read can land, and a hidden document would draw it whole, so there the document stays seen
      and the two places it says so to the home are changed in the page before they are sent: its stream's `visible` is
      sent false, and its count read goes without `watching` (never by Playwright's routing of requests, which turns the
      browser's cache off). Every request but a GET is answered in the page and never sent. It says for each read
      whether a re-read's answer landed in it and whether that had a body.
    - **A slow load is not yet a broken one** (TD-2513, TD-2919; the browser half judged
      like against like by TD-3096, TD-3099). A load past
      `PAGE_BOUND` — no answer within it, a body still coming at it, or in the browser half a `load` that
      does not fire within it — is retried, then judged against the old build:
      - It is tried once more after `RETRY_PAUSE` (15 seconds): one retry a page, across its two loads
        and both halves. A retry that answers within the bound passes the load, told: *Sessions / slow
        once: answered in 3.1 s on its retry*.
      - A retry past the bound too, and any later load of the page past it once the retry is spent, is
        judged against **the reading before the install** (below) of the same route. Where that reading
        got **no answer within the bound** either, the old build had the slowness too and rolling back
        would buy nothing: the page is told and fails nothing, *Sessions / slow, as before the install
        (no answer within 20 s) — <the host's load>*. Otherwise — the old build answered the page within
        the bound, however slowly, or there is no reading of it — it fails: *Sessions /: no answer within
        20 s, twice; 12.0 s before the install — <the host's load>*, with *no reading before the install*
        in place of the time where there is none.
      - **A browser `load` is judged like against like**: against the reading's browser load of the same route
        (*The reading before the install*, below), never its HTTP load. A page's `load` waits for its scripts and
        styles as well as its HTML, and on a loaded host the browser's own work adds to it, so the HTTP figure is
        no measure of it: a page's HTML can answer near the old build's time while its `load` does not fire. It
        is judged in this order:
        1. **Where the reading has a browser load of the route, that alone decides**, whatever the reading's HTTP
           load of it says. Null, its `load` not fired within the bound either: the page is told, *Queue /queue
           slow, as before the install (its load did not fire within 20 s) — <the host's load>*. Seconds: it
           fails, *Queue /queue: its load did not fire within 20 s, again, its retry spent; 14.2 s before the
           install — <the host's load>*, the time the reading's browser load. So a reading whose one HTTP load of
           the route met a spike but whose browser load fired condemns a new build whose `load` never fires.
        2. **Where the reading has no browser load of the route** (no `browser` key: no smoke venv when it was
           taken, or a browser that could not start; or the route left out: a load that failed another way, a
           script error), the reading's HTTP load of the route decides: null, no answer within the bound, and the
           page is told as above, since a page whose HTML did not come could not have fired its `load`; seconds,
           or no HTTP reading of it either, and it fails, *no browser reading before the install* in place of the
           time.
        The new build's own HTTP load of the page answering within the bound excuses nothing: a page whose
        scripts or styles hang shows only in the browser, and that is the browser half's to catch.
      - So a build that hangs a page the old build answered within the bound is still put back, and a
        host too loaded to serve either build is told so rather than rolled back and back again. Accepted:
        where the old build did not answer a page within the bound either, the smoke cannot tell a slow
        host from a new build that never answers it, and passes it. That holds too where the one reading
        before the install met a passing spike, and a hang passed so is read unanswered before the next
        install and passed again; each such promote's note names the page, which is the person's to act on.
      - **A home that has just started is given three minutes to settle** (TD-4304, built by TD-4315). It holds for every load and read the smoke judges: the HTTP
        half's, the browser half's and the `ao` reads.
        - **The rule.** A load or read that got **no answer** is tried again after `RETRY_PAUSE` and spends no
          retry, where that try begins within `SETTLE` (180 seconds) of the UI's port answering. *No answer* is a load or
          an `ao` read past its bound, an `ao` read's exit 3, and the running build's read exiting 0 with a null `build`,
          which is how `ao service status` says that the host agent did not answer it. That read is the smoke's first, right
          after the port answers, so it is the likeliest to meet a home still starting. Where the try would begin later,
          it is judged as above, its one retry included. One that answers on such a try passes, told: *Sessions / slow
          while the home started: answered in 3.1 s, 85 s after the UI*. What fails at once still does, a build that is not
          the promoted one among it; and a `build` given with no commit in it is an answer, so it has its one retry as now.
        - **Why.** The reading before the install is of a home that has run for hours, and the smoke's first loads are of
          one a minute old. Of the 20 starts from 2026-12-25 00:37 to 2026-12-26 11:28 (local), 8 had a build of the page
          rows over 20 s in their first two minutes, two of them one of 59 s; from two to five minutes after a start (or to
          the next start, where that came sooner) the median build was 1.8 to 8.0 s. The commit rolled back on 2026-12-26
          (434c5bf) was one of the 8: in its builds over 20 s the `settings` and `list` reads took 3.5 to 5.7 s each. So was
          the commit put back in its place, a minute later (1.2 to 5.7 s). So what failed it was the start and not the
          commit, as far as these show.
        - **The browser half has it too**, since it starts as soon as the HTTP pages and the `ao` reads are done: where
          those are quick, that is inside the same two minutes. Its child is given what is left of `SETTLE` when it starts,
          and says in a page's row when a load that was slow in it fired (the first of the page's two that did), which the
          smoke tells as the others. A load with an uncaught script error is not tried again for free: it fails at once.
          The reading before the install (`--once`) loads once, as before.
        - **What it does to the clocks.** `DEADLINE` and `SMOKE_BOUND` stay. A page that never answers is judged at most 235
          seconds after the UI's port answers where it is the first to hang (its last free try begins by 180, ends by 200,
          and the retry after the pause ends by 235), so by 325 of the 480 even where the port took its whole `WAIT_BOUND`. An
          `ao` read, whose bound is `AO_BOUND` (60 seconds), is by the same count judged by 315, so by 405 of the 480. A
          build that hangs a page the old one answered so still fails and is put back. The browser half's uncut timeout
          grows by what is left of `SETTLE` when it starts, so in a settling home it is cut by `DEADLINE` instead. Accepted:
          there a browser that hangs outside any load, or five pages that each hang in the browser and hung before the
          install too, run the smoke out of time, and it cannot judge (*The smoke's own deadline*, below): a failure left for
          the person, with nothing rolled back.
      - **A page slow before the install too stays as it is**: unanswered in both, it is told and fails nothing; answered in
        both and over its budget, it is told and fails nothing. The passing smokes since 2026-12-24 were all over the page
        budget, and that is a line for the person to read, never a reason to put a build back.
      `PAGE_BOUND` stays the smoke's own 20 seconds, a constant of the script and not a page budget: a
      larger one would hide the fault the smoke is for. The budgets are §4.5 *Page loads*' (TD-805),
      read beside it and told, never failed: a failed smoke puts back what was live, and a slow page is
      not a broken one, so rolling back a working build over a budget would cost more than the slowness
      (the reach loads are told for the same reason).
    - **The reading before the install** (`smoke.py --before`, TD-2513, built by TD-2919) is the
      first step of this repo's `run:`, before its `pip install`, joined by `;` so that nothing it reads
      stops the install. Against the copy still live it loads each page of the smoke's once and makes
      each `ao` read once, under the smoke's bounds, prints a line per load to the run's log as the
      smoke does, and writes `{from, at, loads: {<route>: <seconds or null>}, ao: {<command>: <seconds
      or null>}, browser: {<route>: <seconds or null>}}` to `.smoke-before.json` in the run's tree — the directory the smoke runs in, ignored by
      git, and made anew for every run (*How it reaches `run`*), so the file never outlives its run. A
      route or command holds seconds where its load passed the smoke's checks within the bound, or its
      read exited 0 with JSON within it, and null for **no answer within the bound**, a body still coming
      at it included. One that failed another way sooner (a connection refused because the old UI is down,
      another status, a body that does not read, `ao` exiting nonzero, 3 among them, output that is not
      JSON) is **left out**: there is no reading of it. `from` is the run's `SHIFTLEAD_PROMOTE_FROM`. It loads once,
      not twice, with no retry and no wait for the port, to keep the run short on the slow host it is for; it
      always exits 0.
      - **Its browser half** (TD-3096) comes last, where the smoke's venv exists: the same `--browser` child the
        smoke runs, under that venv's python, with `--once`, which loads each page once in headless Chromium,
        cold, with no retry, its row carrying `load`, the seconds from the navigation's start to its `load`
        event, or null where it did not fire within `PAGE_BOUND`. It writes `browser: {<route>: <seconds or
        null>}` beside `loads`: seconds where the `load` fired within the bound with no uncaught script error,
        null where it did not fire within it, and the route **left out** where the load failed another way or
        a script error was caught (the old build's fault is no measure of the new one's speed). A line per page
        goes to the run's log, *before browser Queue /queue · 14.2 s*. With no smoke venv, or one that cannot
        start a browser (the child's `UNAVAILABLE`), the file has no `browser` key and the log says *before:
        browser half skipped* with the reason. The child is cut at five pages at `PAGE_BOUND` and
        `BROWSER_SLACK` (two minutes forty seconds); cut short, the pages it reported keep their readings and
        the rest are left out.
      - Each load and read is cut at its bound by the clock, so it takes at most eight minutes twenty seconds
        (five pages at `PAGE_BOUND`, four reads at `AO_BOUND`, the browser half's cut) of the run's
        `PROMOTE_BOUND`, leaving over eleven for the install, and keeps no deadline of its own.
      **Where `SHIFTLEAD_PROMOTE_FROM` is empty or equals `SHIFTLEAD_PROMOTE_SHA` there is no
      reading before the install**: the copy live may be the build under test, as in a press on a live
      build that no run finished at or that a failure blocks (*A copy installed by hand*; the press after
      a smoke that could not judge, or after one whose rollback could not start), and a build compared with
      itself would pass its own hung page. `--before` then reads nothing and writes no file. The smoke
      takes the file only where its `from` is the smoke's own `SHIFTLEAD_PROMOTE_FROM`, and neither of
      those; a file absent, unreadable or of another `from` (a smoke run by hand) is *no reading before
      the install*, and a slow page then fails as it did before this. A rollback's `run` is main's head's
      (*How it reaches `run`*), so a rollback to a commit older than this runs `--before` in the old tree,
      whose `smoke.py` refuses the flag: the `;` goes on to the install, and that tree's own smoke reads no
      file. A browser load that never fires is judged against the same route's browser reading, and against
      its HTTP reading only where the route has no browser reading (*A slow load is not yet a broken one*,
      above).
    - **An `ao` read that does not answer** — past `AO_BOUND`, or exit 3, the host agent not answering
      (§4.7) — is retried once after `RETRY_PAUSE`, as a page is. Past the bound on its retry too, it is
      judged as a page is, against the same read's reading before the install: told only where that got
      no answer within `AO_BOUND` either. Exit 3 on its retry too is never told: the units are read
      (*What the host agent not answering means*, below), a unit stopped by hand making it exit 75, and
      otherwise it fails, both units active with the agent not answering its socket included. Any other
      nonzero exit, and output that is not JSON, fails at once.
    - **The running build is never excused** (TD-2513, built by TD-2919). Where `SHIFTLEAD_PROMOTE_SHA`
      is set, the smoke makes its `ao service status --json` read and the build check (TD-1041) first, once
      the port answers and before any page, so the deadline never leaves it unreached. The read is retried
      as any `ao` read is, and once after `RETRY_PAUSE` too where its JSON has no build, since the command
      gives none when the agent does not answer it; in a home that has just started, those tries are free (*A home that has
      just started is given three minutes to settle*, above). A build read is judged at once, another or none failing
      as before. A read that gives no JSON is never told and passed over: where it is past `AO_BOUND` twice and
      unanswered before the install too, the smoke exits 75, *smoke could not judge:
      running build unknown — <the read's words> — <the host's load>*, and otherwise it fails as any read
      does, its line naming the running build unknown. So a run that installed and then failed its restart,
      the old units serving and slow, is never passed or tagged.
    - **What the host agent not answering means** is read from the units before the smoke fails for
      anything or tells anything slow — the wait for the UI's port, a page, a read, the build check, the
      deadline: `systemctl --user show shiftlead-agent.service shiftlead-ui.service
      -p LoadState,ActiveState,Result`. A unit **stopped by hand** — `loaded`, `inactive` and
      `Result=success`, as `systemctl --user stop` leaves it — means the smoke cannot judge the build: it
      exits 75, its last line *smoke could not judge: the host agent was stopped by hand* (or *the UI*). A
      unit that ended by itself with status 0 reads the same, since `Restart=on-failure` leaves it down and
      systemd's two properties do not tell it from a stop: accepted, as the build is then not rolled back
      but stands as a failure for the person, never passed or tagged. A unit that is not loaded
      (uninstalled), `failed`, restarting, or ended with `Result=oom-kill` fails as the page or read did,
      the line naming the unit's state: a build may be what crashes it, and the host's load on the line
      lets the person tell a host out of memory from a build that is. Each `systemctl` call, this one and
      the host's load's, is bound at `UNITS_BOUND` (10 seconds) and made whatever is left of `DEADLINE`,
      within the two minutes under `SMOKE_BOUND`. Where the units cannot be read (no `systemctl`, a
      nonzero exit as with no user bus, no answer within the bound, output without those properties) the
      read **decides nothing**: the smoke gives the verdict it would give without it, its line saying
      *units not read: <why>*. After a call that got no answer within the bound the smoke makes no other.
    - **The host's load** ends every line about a slow or unanswered load or read, told or failed:
      *host: load 14.2 on 4 CPUs, swap 3.1 GB used, agent 7.9 of 8 GB* — `/proc/loadavg`'s one-minute
      figure and the CPUs `os.cpu_count()` counts, `/proc/meminfo`'s `SwapTotal` less `SwapFree`, and the
      agent unit's `MemoryCurrent` of its `MemoryMax`, read when the line is written; a part that cannot
      be read is left out, the agent's where `MemoryMax` is `infinity`. The *failed* and *rolled back*
      notes carry it, since they carry the smoke's last line.
    - **The smoke's own deadline.** Retries lengthen a smoke on a slow host, and one past `SMOKE_BOUND`
      is killed and fails, a rollback following. So the script keeps `DEADLINE`, eight minutes from its
      start, two under `SMOKE_BOUND`: a load, a read or a retry whose bound would end past it is not
      started. The browser half's own timeout grows for the retries, to every load it may make at its
      bound (a page's two loads and its one retry with the pause before it, five pages, then the Queue's task reads
      above, and a minute: 845 seconds; and what is left of `SETTLE`), and is cut to what is left of `DEADLINE`. A child
      that outlasts the uncut timeout before the task reads have begun has hung outside any load, and fails as *the
      browser half did not finish*; one cut in those reads fails nothing; one cut short by `DEADLINE` has
      the pages it reported judged as ever and the rest unreached. What the deadline leaves unreached (a
      page whose retry could not start among them) is named and never passed unchecked, and the smoke
      **cannot judge**: it exits 75, *smoke could not judge: not reached by the deadline: Queue, Settings,
      the browser half — <the host's load>*, whether a load or read before it was told slow, passed on its
      retry, or answered just within its bound. Time run out is the host's slowness as far as the smoke
      can tell, and anything that had already failed has failed it by then. Accepted: a build whose own
      slowness, or a hang on a page never reached, runs the smoke out of time stands as a failure for the
      person rather than being rolled back. The build check, made first, is never among them.
    - Where `settings.yml` has a `reach:`, it loads the Sessions page and the Queue once more through
      `reach.url`, the route the person uses. Those loads are told and fail nothing: whether the
      home's own request carries an identity the route allows is the route's business, not the
      build's. A refusal is written in the log and on the note.
    - It reads `ao status --json`, `ao repo --json`, `ao promote status --json` and `ao service
      status --json`, each of which must exit 0 with JSON (one that does not answer is retried, above); the last's build is the running build above, read first (*The running build is never excused*). It never runs `ao inbox`, since reading marks entries read (§4.10).
    - Each page is loaded twice and the second load judged against the budget, the first printed as
      *cold*. Each load prints one line to the log, so every promote also measures the pages: the
      page, its status, time to first byte, total time, size, DOM ready and the page's `Server-Timing`
      steps — the HTTP half's numbers and the browser half's DOM ready on the one line.
      A page over §4.5 *Page loads*' budget is a line on the promote's note naming the page and its
      longest step; it fails nothing. Its decoded size is judged with the rest (TD-4341, built by TD-4345):
      past 850 KB on the Queue and 1 MB on any other page the line says it, *Queue over budget: 990 KB of HTML decoded over
      850 KB* (*over 1 MB* for another page), after its size on the wire where it is over both, so a page that grows with the home is told at the next promote. The Queue is loaded with no pick, as now; with
      its needs-you switch it is a few percent larger. It also reads the home's press timings (`press-timings.jsonl`, §4.5 *Responsiveness*, TD-3191): a control whose presses over the last week have a median, press to answer, over a second is a line on the note (*press <control> over budget: median <s> over <n> presses*), after the pages', and fails nothing. It reads the UI's builds of the rows a page draws beside them (`rows-timings.jsonl`'s `rows` lines, §4.4 *The rows a page draws*, TD-3217): the week's median of `told_ms`, how long a move waited from the keeper hearing it to its rows kept (§4.4 *What a build costs*, TD-3485), past two seconds is a line after the presses', and fails nothing; it says the same builds' reads, own work and end beside it (*rows over budget: median <s> from a move told to its rows kept, over <n> builds (reads <ms>, own work <ms>, end <ms>)*); a line without `told_ms` is not judged.
    - The browser half (script errors, `load`) needs Playwright and its Chromium headless shell.
      They live in `~/.local/share/shiftlead-smoke/`, a venv of their own that
      `scripts/smoke.py --setup` makes once, at a person's hand, and never inside the live venv.
      The script re-runs itself under that venv when it exists. Without it, the HTTP half alone
      judges, the log says *browser half skipped: run scripts/smoke.py --setup*, and the reading before the
      install has no browser half either.
  **Suites at once** (TD-2511; TD-2590, TD-2591, TD-2892, TD-3477). A host runs at most **N** full test suites at a
  time. A **suite** is a repo's `precheck` run by agent-cadence's `precheck.py`, and its `[precheck-paths]` command
  where the repo's `docs/cadence.toml` sets `precheck-paths-suite = "on"` (this repo does: its docs-only command runs
  `pdm run test-docs`; unset, agent-cadence counts that command as none, its TD-328), and a pytest run of this repo with four or more workers,
  however it was started (`pytest -n 8` on one file is one). Anything smaller is none, and a session runs those
  one at a time (*A session runs one test run at a time*, below). The host agent starts and stops
  nothing for it: whoever runs a suite takes a slot for it first.
  - **The slots.** `~/.cache/agent-cadence/suites/` (`CADENCE_SUITE_DIR` names another: this repo's pytest controller
    names a temp one to what it runs, after its own take, so a test that starts `precheck.py` never waits in the real
    line) holds `slot-0` to `slot-<N-1>`. A run takes the first it can lock by `flock`, without waiting, lowest first,
    and writes `{pid, start, sid, repo, what, since}` into it: the holder's pid and start time (field 22 of
    `/proc/<pid>/stat`), its session id, what it runs, a pull request, `main` or *by hand*, and whether it is
    `unattended` (*The order*, below). The lock is the
    holder's own, never passed to what it runs, so any end of the holder frees it, a kill included, and nothing is
    swept. A reader takes no lock: a slot whose pid and start time are no live process's, or whose text is empty or
    half-written, is free to it. A directory that cannot be made or locked (no write, a file system without `flock`)
    is one warning line, and the run goes on uncounted.
  - **Two kinds of holder.** `precheck.py` around the repo's command, for every repo that pins a version that does;
    and this repo's pytest controller, in `tests/conftest.py`'s `pytest_sessionstart`, for a run by hand whose
    workers, as xdist has resolved them (`config.option.numprocesses`), are four or more. The second prints through
    the terminal reporter. A run inside a holder takes none: the holder exports
    `CADENCE_SUITE_SLOT=<n>:<pid>:<start>`, and a run that finds it takes no slot while that slot's file still names
    that live process, and its own otherwise, so a shell, a tmux server or a session that outlives the holder is
    counted. A `precheck.py` killed with `SIGKILL` leaves what it ran going and its slot free: one suite more than N
    for that while, kept rather than a lock a dead parent could hold for good. Each slot's run leaves a line of its
    wait and what it used (agent-cadence's TD-360, `suite_slot.py usage`). A run by hand says how it ended in that
    line once its workers have, at `pytest_unconfigure`: *passed* for exit 0, *stopped* for a keyboard interrupt, and
    *failed* for anything else, a `-x` run's interrupted exit included (TD-3751). An audit's measure, a third holder,
    takes its slot inside the host agent, which is not the suite, so it passes a line of its own that it never begins
    and leaves none. Its mutation tools, which run after it with the slot given back, take none: two test processes at a time,
    under a memory limit of their own (§4.9c *The home changes the code to see which tests notice*, *designed, not built*, TD-3918).
  - **Another machine's slots** (agent-cadence's TD-401). Where the machine's `cadence.toml` names `[[suite-workers]]`,
    a `precheck.py` run of the repo's whole `precheck`, of a repo in the worker's `repos` and never of a fork's head,
    takes a free slot of one, a file `worker-<host>-<k>` in the same directory, before one of the host's
    own, and runs that command there over ssh; the verdict is recorded from here. N does not count such a run. A
    docs-only command (`[precheck-paths]`) always runs here (agent-cadence's TD-419): its ledger check looks up other
    repos' entries in this machine's clones.
    One that ends with no verdict (the worker cannot be reached, or met its memory cap) starts again here in its old
    place in the line; one ended at `CADENCE_SUITE_MAX` does not. A run passes over a worker that an earlier waiter
    still asks for. This holds for the home's prechecks as for a session's; a pytest run by hand never goes to
    one. The Settings page and `ao doctor` name the host's own holders alone; `suite_worker.py status` names a
    worker's.
  - **N** is `settings.yml`'s `scale: {suites: {<host>: <n>}}` (a whole number, 1 or more), else the host's own: the
    smaller of *half the memory limit over 3 GB* (`SUITE_GB`) and *the cores over 4*, rounded down, never below one.
    The limits are the sessions' unit's (`/sys/fs/cgroup/system.slice/shiftlead-tmux.service/`: `memory.max`, and
    `cpu.max`'s quota over its period), and the machine's memory and cores where it sets none (`max`). On kmaster (28
    GB, 24 cores) that is 4. The host agent writes the number to `limit` in the slots' directory at its start, when the
    number changes, and on a tick that finds the file gone, as nothing else does; its own is read as *The default
    follows its limits* (below) says. A caller
    with no `limit` reads the same default from its own cgroup, or the nearest ancestor that sets one. The home's
    setting is for its own host; a node runs its own default. Only the live home writes the file: a host agent whose
    `SHIFTLEAD_HOME` is the default path (a symlink to it is), or one whose environment names `CADENCE_SUITE_DIR`,
    which then writes there. A scratch home (`scripts/look_home.py`, a serve by hand, a test's agent with no
    directory named) shares the machine's real directory and writes nothing to it, so it never moves how many real
    suites run; its Save is kept in its own `settings.yml`, and its page and `ao doctor` say *not written*. A number lowered frees no slot held: a run past it goes
    on, and the next one waits.
  - **The default follows its limits** (TD-3574; *designed, not built*, TD-4501: today the limits are read once, at the
    host agent's start). The host agent reads the unit's two limits, and the machine's memory and cores, on every tick
    and at a Save, before it settles the number, so a limit raised or lowered on the running unit moves the host's own
    number by the next tick, with no restart. Where a number is set, the setting stands and `limit` does not move; the
    default drawn beside it, on the Settings page and wherever the reading is shown, is the new one. A default that
    changed is one line in the agent's log, with the words it came from. The unit's cgroup is gone for a moment while
    the unit restarts, and the machine's larger memory is not the answer then: once a limit has been read from the unit, a
    read that finds the unit's directory gone when it ends keeps the last default whole, until the directory is back. A
    host whose unit never stood, such as a container, reads the machine's as it always has. A scratch home reads the
    limits too, for its page, and still writes no file.
  - **Every suite counts as one** (TD-3574). A slot is a slot whatever takes it: a suite has no weight by the cores or
    the memory it uses, though they differ about tenfold in cores and more in memory. `SUITE_GB` is the average suite
    and not the largest: the peaks of the runs measured, weighted by how long each ran, average 3.1 GB. Weights would
    shorten the line, and are not built because the number of slots, which exists, does most of the same. Replayed over
    five measured days with run times held still, three slots give 156 hours of waiting and a fourth 24. Weights give 93
    under the most three slots can commit, or 57 where small runs may pass a large one that waits, and 8 under the most
    four can. Most of that gain is a fuller machine: weights of 20 cores and 20 GB, which keep about as
    much running as four slots while runs wait, give 27 hours. What weights alone give is a lower ceiling for the same
    wait, or, at four slots' ceiling, 16 hours less over 2826 runs, about 20 seconds a run. That does not pay for a
    learned figure per command, a floor and a ceiling for it, a guard against a crowded suite reading as a small one,
    and a rule for when a small run may pass a large one, each to be kept right in two repos. The figures are TD-3574's
    history. Two things reopen it: the person wants the number held below the host's own because of what the suites
    may load at worst, where weights are the better way to shorten the line under that ceiling; or, with the number at
    4 or more, the runs in `use.jsonl` that took one of the host's own slots at that `limit`, 2000 of them at least,
    waited more than 5 minutes at the 90th percentile. The file keeps the newest 5000 lines, under a week here.
  - **Memory, at the take.** `slot-0` is always taken, so one suite always runs. A higher slot is kept only if, at the
    take, the caller's own cgroup and each ancestor that sets a limit leave it `SUITE_GB` plus 1 GB, and the machine's
    available memory, and each limit the caller shares with another holder, leave it that plus `SUITE_GB` for each
    other holder of under five minutes, whose suite has not yet taken its memory (a slower one is under-reserved by
    what it still has to take, accepted); it is let go at once otherwise and the wait goes on. The limits shared with
    a holder are the common ancestors of `/proc/self/cgroup` and `/proc/<its pid>/cgroup` that set a numeric
    `memory.max`; a holder that cannot be read counts on the machine only. So a run with a limit of its own (the
    home's, TD-2577) is not asked for another's. Free memory under a limit is the limit less what it holds and has not
    freely reclaimable, of which only `inactive_file` counts (the room test of §4.6 counts more). It is one check, not a
    watch. Active file cache counts as held, so after a large `pdm sync` the second slot can be refused, which the wait line says with the numbers, and so
    do the Settings page and `ao doctor` (TD-2892), from the waiter's `wait-<pid>` file.
  - **The wait.** With no slot free a run looks again every 5 s, says so at once and each minute, *waiting for a suite
    slot, 2 of 2 held (shiftlead #5021, 4m; samscrape main, 1m), 3m so far*, or *short of memory, 2.1 GB free of 4
    needed*, and keeps a `wait-<pid>` file with its pid, start time and session id, read only while its pid lives; while a
    slot was free but memory refused it, the file also says what is short (`short`, agent-cadence's TD-308), rewritten
    whole when that changes, and with every slot held it does not. A
    caller's own time limit (a session's `timeout`) counts the wait, and a session runs a suite in the background: a
    foreground call ends at ten minutes, wait included. The wait reaches neither a holder's silence (`SILENT_AFTER`,
    two hours) nor `SHELL_WAIT`.
  - **The order** (TD-3477, agent-cadence's TD-328). The waiters go in one line: a run a person waits on first, then
    the one that has waited longest, and a free slot is tried only by a run with fewer waiters ahead of it than slots
    are free; a waiter not seen for 15 s (a stopped process) is passed over. A run is a person's unless
    `CADENCE_SUITE_UNATTENDED=1` is in its environment, or its caller takes its slot with `take(unattended=True)`; an
    unattended run goes in line as a person's once it has waited the machine's `suite-promote-after` minutes (its
    `cadence.toml`, 20 when unset), so it is never held back for good. The wait line and the holders' and waiters' lists
    mark an unattended run (*…, 1m, unattended*). ShiftLead marks every run of its own that no person waits on:
    - **An unattended session.** Its launch environment carries `CADENCE_SUITE_UNATTENDED=1`, and an interactive
      session's `0`, whatever the tmux server's own environment holds; so its pytest controller's take, its
      `precheck.py` and anything else it runs inherit the mark. A session switched with `ao mode` keeps the value it
      was launched with until its next launch: its environment is its process's, which the switch does not reach.
    - **The home's prechecks.** `_spawn_precheck` starts the precheck on main and a sync PR's with it set, beside its
      `CADENCE_SUITE_SID`.
    - **An audit's measure.** `stage_audit_measure.slot_taker` takes its slot with `unattended=True`, where the pinned
      tree's `take()` has that argument (a pin older than TD-328 takes it unmarked, as before).
    A run by hand in the person's own shell sets nothing and is a person's.
  - **The home's runs.** `PRECHECK_BOUND` on a main precheck and a sync precheck (`promote.precheck_on_main` and
    `promote.precheck_pr_bound`) counts from the `since` of the slot, the host's or a worker's, whose pid or
    session id is the one in the run's file, and from the run's own `at`, as now, for a run that holds none and waits for none (a light precheck, a repo
    whose pin has no slots). A run is *waiting* only while a live `wait-<pid>` file names its pid or session id, and
    is ended after 60 minutes of it: the kill is *waited 60 minutes for a suite slot*, counts as no failure, and drops
    the run's file, so the run is started again, since a main run that ended and recorded nothing is never run again
    on its commit. While a main run waits, its reading's checks read `pending`, *main waits for a suite slot*, in
    place of *prechecking <sha7>* (`suite_wait` on the reading; the Inbox row's *· main waits for a suite slot — promotes
    when green*), a run on an older commit, which main moved past while it waited, and the run started again after an
    hour reading the same, so a wait that stands is told as any is (*A wait
    that stands is told*), its `why` *checks on main are pending: main waits for a suite slot*, and an hour on the row is
    never unnoticed. The home's runs take slots as any precheck does; each has a limit of its own (TD-2577), and where no
    scope can be made it reads the host agent's unit's instead, so it may get only `slot-0`, accepted. A run of 45
    minutes holding a slot (`CADENCE_SUITE_MAX`, for a repo that needs longer) is ended by `precheck.py`, its group
    killed, exit 124, nothing recorded; a nested run and one that opts out are not bounded by it, and a run by hand
    only by pytest's own timeouts.
  - **Where the person sees it.** The Settings page's **Hosts** section: *suites at once*, the number, the default and
    what it came from, and the holders and waiters as they stand, a waiter refused for memory with its numbers (*waiting 1: samscrape
    main, 1m, short of memory, 2.1 GB free of 4 needed*), and `ao doctor`'s **suites** check the same line
    (§4.7), a warning where the `limit` file does not hold the number; a repo's row says
    *main waits for a suite slot* in place of *prechecking*. A suite's own wait is on its terminal or its log.
  - **Who the killer takes** (TD-2625). The bound makes a full unit rarer; it does not decide who dies when the unit
    still fills. A test worker and a claude session weigh about the same to the kernel's OOM killer (~250–290 MB each),
    so a suite's processes ask to go first: this repo's pytest raises its own `/proc/self/oom_score_adj` to 1000 at
    `pytest_configure`, in the controller and in each xdist worker, whatever the run's size, and what they start
    inherits it; agent-cadence's precheck does the same for the command it runs (its own entry). Raising needs no
    privilege; a write that fails (another system, no `/proc`) is ignored. Nothing lowers a session's. A worker the
    killer takes fails its run, which is run again; a session it takes loses its conversation.
  - **A session runs one test run at a time** (TD-2871). The slots count a run by its workers, so
    runs of one to three workers each count as none however many go at once: on 2026-12-04 an audit's mutation run
    started ten single-worker `pytest -x` runs together, more than two suites' work, and with their worker trees and
    homes on the `tmpfs` the sessions' unit went from 1.7 GB to 5.6 GB of shmem and the OOM killer ended 25 of its
    processes. So this repo's pytest controller also takes **the session's run lock** before its run: an exclusive
    `flock` on `$SHIFTLEAD_SCRATCH/.test-run.lock`, taken in `pytest_sessionstart` before the suite slot (a suite takes
    both, the lock first), held by the controller's open file until its process ends, so any end frees it, a kill
    included. It writes `{pid, start, argv}` into the file, the start as the slots read it and the argv cut to 200
    characters. A second run of the same session waits for it: it looks again every 5 s and says so at once and each
    minute through the terminal reporter, *waiting for this session's other test run: pid 4242, 3m (pytest -x
    tests/test_agent_tick.py), 1m so far — a session runs one test run at a time*, the holder read from the file without
    a lock and named only while its pid and start time are a live process's. The wait counts against the caller's own
    time limit, as a slot's does. Whatever the run's size, a run of one worker included, it takes the lock when it runs
    as a session's: `SHIFTLEAD_SESSION` and `SHIFTLEAD_SCRATCH` both set, in the controller (never an xdist worker), not
    inside a test (`PYTEST_CURRENT_TEST` unset), and not inside a holder (`CADENCE_SUITE_SLOT` naming a live process,
    which counts the run already). A run in the person's own shell sets neither variable and takes none. A scratch whose
    lock file cannot be made or locked is one warning line, and the run goes on uncounted, as a slot directory's failure
    is. The lock keys on the scratch, so a reviewer subagent's run in a review clone waits for its session's own, since
    a subagent shares the session's scratch. Waiters keep no order and a waiter looks only every 5 s, so it can wait out
    a loop that starts each run the moment the last ends; a mutation loop leaves 15 s between its runs for that (§4.6).
    A session that wants two runs at once has none: it runs them one after the other, or as one run of the files of
    both. **One exception:** a session's own precheck (`precheck.py`) holds a suite slot and its inner pytest takes no
    lock, so it can run beside the session's one locked run. It stays open because closing it deadlocks: a run holding
    the lock and waiting for a slot would wait on a precheck holding the slot and waiting for the lock. What escapes the
    lock is still counted, since each precheck takes one of the host's N slots, so a session runs at most one run the
    slots do not count, beside prechecks they do.
  - **Not here.** Weights per repo or command (*Every suite counts as one*, above), an order among waiters beyond *The order*'s two ranks, other repos' runs by hand, a limit across
    two users, and the suites of a container with its own home (the contractmatch node), which are counted in its own
    directory and beside the host's. A host with no room for one more session (TD-2512) and who sets the units' memory
    limits (TD-2515) are their own.
  **The precheck on main** (TD-1033). A repo that gates its PRs on `precheck` runs no CI on `main`,
  and a squash merge's commit carries no status of its own: its tree is its PR's head's only when
  that PR was current with main, which the cadence does not ask (agent-cadence's `base` row reads the
  base branch, not how far behind it the head is). So the home checks main's head itself, as CI on a
  push to main did, and since PRs are prechecked on heads behind main, this run is the one check of
  what main actually holds. It is also the one run of the whole suite on a docs-only change: a PR whose every file matches a glob
  of `docs/cadence.toml`'s `[precheck-paths]` is prechecked by that table's narrower command (`pdm run test-docs`, the host-log
  validation, the ledger check and lint; TD-1483), so its `cadence/precheck` green says those passed, not the suite.
  `test-docs` holds every test that reads a file those globs match, `docs/synopses/*`, `README.md` and `AGENTS.md` among them, and
  `tests/test_docs_list.py` keeps the list from drifting by reading each test file's text: it fails one that imports
  `design_doc` or a conftest helper that reads the checkout's docs, or that has a way to the checkout (its own
  `__file__`; a conftest constant, imported by name or read as `conftest.X`; `Path.cwd()`, `os.getcwd()`, or a docs path
  handed straight to `Path`, `open`, `os.listdir`, `os.walk` or `glob`) and names a docs path a glob could match, each
  docs literal read on its own as well as joined to the pieces after it, and is neither in the list nor excused there
  with its reason (TD-2667). It fails one too that joins `README.md` or `AGENTS.md` to the checkout's
  path (`ROOT`, `REPO`, `Path(__file__).parents[1]`, or a name it gave that path) and is neither. A test that reaches the docs only through code under
  `src/`, or through a path it builds with no docs literal, is beyond that reading: an audit of the suite finds it and
  it joins the list by hand.
  - **When.** On the readings' pass, for a repo whose `promote:` block has a `run` and which sets `precheck`
    (read as below), `auto` on or off — the row offers the press with the verdict beside it, so the
    verdict is wanted either way — when live is not main's head, the reading's `precheck` is `absent` (a status read of
    `commits/<sha>/status?per_page=100` that succeeded and lists no `cadence/precheck` on main's head;
    `unread` leaves the reading `unknown` with its why and starts nothing), precondition (3) holds, **the checkout is on main's head with no
    tracked file changed** (`HEAD == origin/main` and `git status --porcelain --untracked-files=no`
    empty: the reading's **`tree`**, None when it holds, else the text of why not), no hold stands, and no
    precheck of that repo is running or has run on that commit. The checkout is asked here, and not by the
    promote, because `precheck.py` reads the command from the working tree it is started in: on main's
    head with no tracked file changed, the command is main's, and an untracked file changes no tracked one
    (TD-2314). Only when the checkout is the one thing in the way — status `absent`, no run file on the
    sha with a pid, no precheck of the repo going (main's or a PR's), live not main, nothing in flight, no hold, no failure blocking — is main's
    reading `unknown`, *precheck waits: <the tree's why>*, so a standing wait (*A wait that stands is
    told*) names the checkout; any other reason keeps the reading it would have had (*prechecking <sha7>* while main's own run goes, *main waits for a suite slot* while it, or its run on an older commit, waits for one (*Suites at once*), *no cadence/precheck on <sha7>* while a PR's precheck goes or main's run on an older commit runs, a hold's). It does not wait for the settle: a run takes minutes, and the settle runs beside it.
    **One at a time per repo**, the sync pass's run included (*Sync* step 4): a run starts only when
    neither the repo's `precheck.json` nor its `precheck-pr.json` shows a live one, the check and the
    start made under the agent's promote lock so the readings pass and the sync pass never both start;
    while the sync pass's run goes, main's reading stays `unknown`, *no cadence/precheck on <sha7>*, and
    the row says nothing of a precheck, until main's own run starts. Main moving during a run leaves it
    running on its commit, and the new head is checked on the pass after it ends.
  - **What runs.** `python3 scripts/precheck.py --commit <sha>` (agent-cadence's, the commit form of its
    `--pr`; asked of agent-cadence by TD-1038), located by `sessionorc.cadence.precheck_script(root)` →
    `((argv, env) | None, why | None)`: the three layouts the gate has (the checkout's `scripts/`,
    agent-cadence's own `files/scripts/`, the resolver's `agent-cadence run` in a pinned repo, whose `env`
    is `cadence.command`'s, as the pinned gate is run with it; None in the other two), or None with a
    why when the script is absent, as in a pinned tree older than it; then nothing starts and main's reading is
    `unknown`, *no precheck.py here*, as step 4 waits uncounted — started from that argv with `--commit <sha>` appended (no shell), in the checkout, stdin closed, in a session of its
    own (`start_new_session`) and detached from the tick as the promote's run is. It runs in a systemd scope of its own under the person's
    user manager, with a memory limit of its own (6 GB, 1 GB of swap; `sessionorc.ownscope`, TD-2577), so a suite
    that runs out of memory meets its own limit first, not the host agent's, whose cgroup it was in. Where no scope can be made
    (no systemd-run or user manager, as in a container, or a try that failed, asked again after ten minutes) it runs in the
    host agent's as before, with a line in the log. The limit needs systemd 254 and the memory controller in the user
    manager's, and the person's slice (`user-1000.slice`) above both can still be met first. `systemd-run --scope` runs it in
    the process that asked, so its pid, start time and session are its own. The sync pass's run is started the same way.
    It runs the command in a clean detached worktree of its own at the
    commit and records a `cadence/precheck` commit status there, so the verdict outlives the home and
    is the one any reader sees. Its output goes to `~/.shiftlead/promotes/<repo>/precheck-<sha7>.log`
    (pruned with the run logs), and **`~/.shiftlead/promotes/<repo>/precheck.json`** — `{sha, at, pid,
    started, log}`, the process's start time beside its pid as the intent keeps it, main's runs alone
    (the sync pass's run has a file of its own, *Sync* step 4) — is written before
    the start, so a restarted home finds a run going and never starts a second, and never kills a pid
    taken again; a file whose `pid` is null (the home died between the write and the start) is a run
    that never started, started again while its sha is main's head and dropped once it is not. The
    file is kept after the run ends — it is how *has run on that commit* is known — and replaced only
    by the next sha's. `PRECHECK_BOUND` (twenty minutes; CI's job had fifteen) kills a run still going:
    the process group (TERM, then KILL after a few seconds), since `pdm run test` is a grandchild, and
    only while the start time matches. A kill skips `precheck.py`'s own cleanup, so the home then
    finds the run's worktree in `git worktree list --porcelain` — `precheck.py` makes it as `head`
    inside a `mkdtemp` directory on disk, `CADENCE_PRECHECK_DIR` in the environment the home starts it with,
    else `/var/tmp/agent-cadence-<uid>` (agent-cadence's TD-306, TD-2626: on a tmpfs `/tmp` the tree and its
    `.venv` were the sessions' memory), and under the temp root for a run of an older pin or the precheck's
    fallback (`tempfile.gettempdir()`, `TMPDIR` inherited) — these are the precheck roots — named by its exact prefix: `precheck-<sha7>-` for a
    `--commit` run, `precheck-<pr>-` for a `--pr` one — so the entry at the sha whose path is
    `<precheck root>/<prefix>*/head`, a session's own run on another PR or commit never matching — removes it
    with `git worktree remove --force`, removes any **empty** directory with that prefix (a kill between `mkdtemp` and the `worktree add`
    leaves one; a non-empty one the list does not name at the sha is a session's own run, left
    alone), and then runs
    `git worktree prune`, as `drop_tree` does for the promote's tree.
  - **How it ends.** The status is the verdict, read on the next pass like any other, and it wins over
    the file: a status on the sha ends the run whatever the file says. Green, and the promote goes on
    by the rules above. **Failed is told**: main's head is red, and with every PR prechecked behind
    main nothing else will say so, so the promote row (§4.5a *Inbox row: promote*) is drawn under
    **Needs you**, counted, whatever `auto` says, *checks failed on `<sha7>`*, with the log's last
    lines as text, until main's head moves. The way past it is a merge that mends main (its head is
    checked afresh) or the person's press, which goes through (2) as ever; the home never runs a failed
    status again on its commit. Where the fault came from outside the commit and is mended there, whoever mended it runs
    `precheck.py --commit` on the head, and the newer status is read like any other. **A run that ends with no status** — the process gone by any road (an
    exit 2 or 3, a crash, the bound's kill) and no `cadence/precheck` on the sha — reads `unknown`,
    *precheck on <sha7> ended and recorded nothing*, with its exit code and its log's last line where
    the home that started it saw them (a restarted home cannot read a detached process's exit), and
    is not run again on that commit; the next head runs afresh.
  - **Where `precheck` is read.** One helper, `sessionorc.cadence.precheck_command(root, rev)` →
    `(command | None, why | None)` (built by TD-1037):
    `tomllib` on `docs/cadence.toml` at `origin/<default>` in the registry checkout, no script, so a pinned repo
    (which carries no `scripts/cadence_config.py`) reads it the same way, and every reader of the
    key at the home — this rule, the checks reading, §4.8's `done` — reads the one copy the gate on
    main reads. A value that is not a non-empty string is no `precheck`; a file that does not parse
    is its own answer (`why` *docs/cadence.toml does not parse*), which leaves the checks `unknown`.
  - **What it does not do.** It never runs on a commit that is not main's head and never promotes one — a
    run's verdict is read once on the commit it ran on, and only a person's press promotes a commit behind
    main's head (*The newest green commit*) — and never cuts `PROMOTE_MAX_WAIT` short: while merges land faster than a run takes, the head
    never carries a status, the row says *prechecking*, and the person's press is the way through — of main's
    head, or of the newest commit a run passed (*The newest green commit*, TD-2400, TD-2405).
    It runs on the home's machine beside the sessions' own `precheck.py --pr` runs, which it does not
    count: its load is one suite at a time per repo.
  **The pages' JavaScript is linted for errors** (built, TD-3448; the style that can hide a fault, TD-3450). It is a rule of shiftlead's own code, held by `pdm run lint`,
  which every precheck runs.
  - **The tool is oxlint**, one binary in a Python wheel, at one exact version in the `dev` group. `pdm sync` fetches it as
    it fetches ruff, its hash held by `pdm.lock`, so a clean worktree needs no node package, and the network only where
    pdm's cache lacks the wheel (about 7 MB). The wheel is packaged by a third party (dhruvkb/oxc-py); 1.100.0's x86-64
    Linux binary is byte for byte the one oxc releases, and whoever bumps the version compares them again.
  - **The errors it looks for**: a name not defined, a name never used, a key written twice in an object, unreachable code
    and an assignment in a condition. No formatting (TD-4764's). Every category is off, so a new
    version turns on no rule by itself. Two uses of a name are let by: the error of a `catch` that does not read it, and a
    key named beside `...rest` to leave it out.
  - **The style that can hide a fault is held too** (TD-3450): `==` or `!=` (`== null`, *null or undefined*, is allowed),
    a name that hides an outer one, a `let` never changed, a name added to a script's globals (`sw.js` is one function
    for it) and a control character in a pattern.
  - **Left off, each for its reason**: a ternary inside another (most are chains read as a table); a parameter given a
    new value (nearly all fill in a default); a name used above where it is set (helpers stand below their callers in one
    closure, and are called later); a function that returns a value on some paths only (oxlint has the rule only with its
    type checker, a node package; the places were read on 2026-12-30 and each bare `return` means *nothing to give*);
    the depth of blocks and the length of a function (TD-3441's guidance, while `app.js` is one file).
  - **What it reads**: every `.js` file of `ui/static` but `vendor/`, and `helps.js`, which `ui/help.py` writes, from a
    temporary copy. The scripts written inside `ui/templates/*.html` are not read: it reads no HTML, and they hold Jinja.
  - **What the files share** is named in `.oxlintrc.json`: `AO`, which `app.js` makes, for the files loaded after it; the
    terminal's libraries for `app.js`; and `sw.js` has a service worker's globals and no page's.
  - **An excuse** is `// oxlint-disable-next-line <rule> -- <reason>`. One that excuses nothing fails.
  - `scripts/lint_js.py` runs the virtualenv's own binary, never one on `PATH`, and fails naming `pdm sync -G ui -G dev`
    where there is none.

  Rejected: **ESLint** (a tree of npm packages and a `node_modules` in every precheck's worktree); **biome** (its binary
  comes from npm too).

  **No function in this repo's code is over a complexity of ten, but one marked with why** (TD-3449: the limit on the
  Python is built, TD-3710, and on the pages' JavaScript, TD-3735). It is a rule of shiftlead's own code, held by `pdm run lint`, which every
  precheck runs. Complexity is ruff's `C901`: one, and one more for each `if` and `elif`, loop, `except`, a `try`'s `else`,
  `case` (not a last `case _`) and nested function, with all that one holds. It does not count a comprehension or the ifs in it, a ternary, or an `and` or `or`.
  - **The limit is ten from the day it is turned on**, for `src` and `tests`, with no file left out but the vendored ones. It
    does not come down in steps: 124 functions of `src` passed ten in the 30 days to 2026-12-23 and 10 left, so a limit still at 40 would let
    in more than the work takes out ([the figures](../decisions/2026-12-23-how-complex-the-functions-are.md)).
  - **Each function that was over it when the limit was turned on carries a mark** at the end of its `def` line, so no work stops on a function nobody
    has reached. A mark has one of two forms:
    - `# noqa: C901 — TD-<n>`: still to be done, by the open entry it names. A script writes these once, and no later change
      adds one: a new function over ten is made simpler or given the other form.
    - `# noqa: C901 — whole: <reason>`: it stays, for the reason given.
  - **What holds it.** `tests/test_complexity.py` fails on a mark of any other shape, on a `whole:` with no reason, and on a mark that names
    an entry which is not open. So an entry cannot be archived while a function still waits for it. Ruff's `RUF100` fails on
    a mark whose function has come down to ten, so what is done stays done. It is asked about these marks alone from the day the limit is turned on, by a
    second ruff command in `pdm run lint`; TD-3447 asks it about every rule's, and that command then goes. What no test sees is a reviewer's:
    whether a new `whole:` holds, a new `TD-<n>`, and the moves under *What is no cure*. `docs/briefs/reviewer.md`, which every review here is given,
    lists the three as findings.
  - **What a good cut is.** The part has a name that says what it answers or does, is handed what it reads, and can be understood without the
    function it left:
    - *one item of a loop*: `_heal_carries` in `agent.py` walks every record's old records and, five levels in, mends one. The
      mending of one is the part.
    - *the refusals before an act*: `_ledger_road` in `agent_inbox.py` asks six questions before it writes. They become one function that returns the refusal's words, or
      None.
    - *a job after another*: `measured` in `coverage.py` counts lines, sums them, then compares them with the goals.
    - *a table in place of a chain on one word*: `words` in `unanswered.py` has a branch for each state.
  - **What is no cure**: a part named for its place (*the second half*); one that needs most of the function's own names handed to it, or hands
    several back to be joined; a flag that picks which half runs; a branch moved to where `C901` does not count it, the function no simpler: a loop and its ifs
    turned into a comprehension, an `if` into a ternary or an `and`/`or`. A comprehension that reads plainer than its loop is welcome, but where the function comes to
    ten only by such moves it is not done: it is cut, or marked `whole:`.
  - **What may stay whole**: a list of refusals or cases, each a line or two that ends the function (`Gate.judge` in `ui/listener.py`); steps
    whose order is the rule (`link_copies` in `scratch.py`); a parser's walk; a function that only holds others, as the one that registers a
    page's routes, since each route in it is counted by itself too. Over 25, only the last kind may, or one whose reason says which cut was tried and
    why it read worse.
  - **How a slice lands.** A slice is one entry and one pull request, over the functions whose marks name it. It changes no behaviour, and no test's expected value
    changes. Before a cut, the lines it moves are looked up in a coverage run of the module's own tests; a branch none of them runs gets its test first,
    in a commit before the cut, passing on the old code. A fault found on the way is an entry of its own, never mended in the slice. A name a test patches is
    still read where the patch is set. Where main changed a function under the slice, it is cut again from main's text. A cut can make a recorded type error look new, and *The record is written again only where
    code moved* (below) is the way out. The pull
    request says how many were cut, how many stay whole and what was found.
  - **The order.** What is both complex and often changed comes first: mail, the Queue, the host agent's calls, the command line and the settings
    (TD-3711 to TD-3719). TD-3720 then looks at what they cost and gave. It asks the person whether the limit should be 15 only
    where two in three of the functions between 11 and 15 stayed whole; else the rest follow (TD-3721 to TD-3730). No other slice that holds a function
    between 11 and 15 starts before TD-3720 is done, the divided files' (TD-3732, TD-3734) and the JavaScript's among them. If the person says 15, TD-3720 files the
    build that sets it, and an entry left with no function over 15 is dropped. Slices of different files
    may be open at once; those of one file follow each other.
  - **`ui/app.py` and `agent_tick.py` are marked with the rest and cut after they are divided** (TD-3731 to TD-3734, after TD-3688 and TD-3697). TD-3731 and TD-3733
    hold only functions over 15, so they do not wait for TD-3720. A mark is on
    the `def` line, so it moves with its function (§4.4 *How a slice lands*).
  - **The pages' JavaScript the same way**, in its linter (*above*): oxlint's `complexity` at ten over every file it reads, and the same two forms in its own
    comment, on the line before the function: `// oxlint-disable-next-line complexity -- TD-<n>`, or `-- whole: <reason>`. `tests/test_complexity.py` reads them
    too, and also fails on any other comment that would turn the rule off: one that names no rule, one over a block or a file, or one under ESLint's name.
    A mark whose function has come down to ten fails as an unused directive. 196 functions were over ten when it went on, marked for its slices (TD-3736 to TD-3741).
    Its linter counts a nested function only by itself, so the figures of the two are not compared.

  Rejected: **steps of 40, 25, 15 and ten** (above; each file would also be opened up to four times); **leaving the two largest files out until they are
  divided** (they are two of the four files of `src` that change most, and would go on growing); **a list of today's figures in a file of its own** (every slice and every move would
  conflict in it, where a mark is beside its function).
  **This repo's types are checked before every code merge** (TD-3470; *designed, not built*, TD-3891 to TD-3897, TD-3952, TD-3953). It is a rule of shiftlead's own code.
  Nearly every function in `src` says its types; a checker holds the code to them, and fails on an error that is new
  ([the figures](../decisions/2026-12-24-what-a-type-checker-finds.md)).
  - **The tool is basedpyright at its basic level**, agent-cadence's choice (agent-cadence#TD-317), at one exact version in the `dev` group.
    `pyrightconfig.json` at the root holds its settings: `include` is `src`, `exclude` is the vendored code, `tests`, `scripts`, `docs` and `pdm_build.py`, `basic`, Python 3.12, Linux, `enableTypeIgnoreComments` false, `failOnWarnings` true, and
    `reportIgnoreCommentWithoutRule`, `reportUnnecessaryTypeIgnoreComment`, `reportUnreachable`, `reportUnnecessaryIsInstance` and `reportUnnecessaryComparison` as errors. Everything outside `src` that holds Python is excluded by name, since
    `include` does not keep out a file that is given to the checker by name, where `exclude` does. The record is `docs/lint-types.json`, and the config does not name it (`baselineFile`), since a path there wins over the one a run is given and the check below gives its
    own.
  - **A script of this repo's own runs it** (`scripts/check_types.py`, below), and does so until this repo takes agent-cadence's lint set, which is work of its own (TD-3898) and no part of this design. agent-cadence's
    `lint.py` runs the same checker where `[lint]` in `docs/cadence.toml` has `type-checker = "on"` (agent-cadence#TD-333), which it takes only beside a generation of its ruff rules, 2027-01 or later: with no `set` it fails,
    and with `set = "none"` it says that the repo takes no lint set and exits 0 with nothing checked. The agent-cadence this repo pins is older than that `lint.py`, so the move needs the pin moved too. So the script comes with the rules or not at all, and `check_types.py` goes only where `lint.py` has been seen to fail on a new type error here.
    The config and the record are where agent-cadence's design has them, so that move should need neither changed.
  - **What the host agent's partial classes share is declared once**, in `HostShared` (`sessionorc/agent_shared.py`), which every one of them takes as its base (TD-3891). It holds
    each name that one of them reads and another, or `HostAgent`, holds:
    - *a value* is an annotation alone (`_archived: dict[str, list[dict[str, Any]]]`). `HostAgent.__init__`, or the class that makes it, still sets it, with no second annotation. A name that only its own class reads
      stays out.
    - *a method* is named by where it is, `_walk = TickMixin._walk`, under `TYPE_CHECKING`, so its signature is written once, in its own class, and a call with a wrong argument is an
      error in every other.
    - Nothing in it exists when the program runs, so nothing that runs changes. `tests/test_host_shared.py` holds that, and that a `HostAgent` the suite makes has every value named
      there: the checker believes the annotation, and would not say that nothing sets it.
    - It is written after the first shape's code is out (TD-2056), and the tick's slices neither wait for it nor hold it up: whichever comes second brings the base into line (§4.4 *How a slice lands*).
  - **Today's errors are recorded and a new one fails** (TD-3892). `pdm run types` is the check: it fails on an error that is not in the record, and on a recorded one that
    is gone. `pdm run types-shrink` takes the gone ones out and can add none; while a new error stands it changes nothing. Both are `scripts/check_types.py`, which copies the record to a temporary file, runs
    `basedpyright --baselinefile <the copy> --baselinemode=auto --threads 4`, and fails, naming which, on anything on stderr (a setting the checker does not know is said there, and it then goes on without it), on an
    exit that is not 0 (a new error, or a new warning, which exits 0 without `failOnWarnings`; `src` has no warning today), or on a copy that is no longer the record byte for byte (a gone one: the checker took it out). The check writes nothing in the tree; the shrink puts the copy in the record's place.
    The checker's own check of a gone error, `--baselinemode=lock`, is not used: with `--threads` it prints that the record changed and exits 0. The record keeps an error by its file, rule and columns, not its line, and the checker matches a
    file's errors to it in their order. So code that only shifts up or down as lines come and go above it keeps its record, code that is moved past another recorded error or to another indentation may not (next), and an edited
    line may have to be cured. For the same reason one error cured and another made, of the same rule at the same columns of the same file, passes as the old one. That is accepted:
    it is rare, and the count does not grow.
  - **The record is written again only where code moved, and no rule's count grows by it**, or where the checker's version changes (next). Code has moved where its lines say what they said and only their place is another: another file, as in a slice of a divided file
    (§4.4 *How a slice lands*); another place in the same file; or another indentation, as when part of a function becomes one of its own (*No function in this repo's code is over a complexity of ten*, above). A line whose only change is how it reaches what was `self` or the enclosing function's,
    which is all a slice may change in a body (§4.4), counts as moved too: a recorded error in it is carried and not cured. The check can then call an old
    error new, and the shrink cannot help, since it adds none. That pull request runs
    `pdm run types-record` (`basedpyright --writebaseline --baselinefile docs/lint-types.json`), and its body gives the count for each rule over the whole record, main's and its own: none is higher. An error in a line edited in
    any other way, and one the move or the new reach itself made (a value whose test stayed behind in the old function), is cured and not recorded. The check's message on a new error says both ways out. No test sees a record
    written again to pass a new error, so `docs/briefs/reviewer.md` lists two findings: a rule's count that is higher, and a record written again where no code moved, a version's change apart.
  - **A new version of the checker, or of a package whose types it reads**, may report errors in lines nobody edited. It comes in a pull request that changes that version, `pdm.lock` and what the new version needs, and no other code. That one
    may run `pdm run types-record`, and there a rule's count may be higher: its body gives each rule's count before and after, and the reviewer reads that nothing else in it could have made an error. The new ones are recorded and not
    cured there, so a version's change is never held up by old code. Where any is about a value that may be `None` (*The values that may be `None` are all read*, below), that pull request files one build entry that reads them, listed by file and line.
  - **A conflict in the record** is resolved by taking main's copy and running `pdm run types-shrink`, never by hand. Where the pull request moved code and the check still names a new error on main's copy, as it
    does for every error of code now in another file, the shrink cannot add it, so it runs `pdm run types-record` again instead, and gives the count for each rule again, against main's copy. Two pull requests that each pass can together leave
    a new or a gone error on main, which the precheck on main finds, as it finds a test's.
  - **Where it runs**: in `docs/cadence.toml`'s `precheck`, after `pdm run lint` and before the suite, and in `ci.yml` in the same place. A documents-only pull request's narrower command
    leaves it out, since no document changes what it reads. It is not in `pdm run lint`, which is quick and is run at every commit.
  - **What it costs** is 30 to 90 s with four threads, about twice that with one, of a precheck whose median is 13 minutes, so it runs with four and no cache and no partial run is made. The check's last line is the time it took. TD-3892 and TD-3893
    each read it in their own pull request's precheck, and where both are over two minutes TD-3893 runs it beside the suite in the same command. Checking only the changed files is not an answer at any cost: a changed signature's errors are in the files that call it.
  - **An ignore names its rule and says why**: `# pyright: ignore[<rule>]  # <reason>`, for a limit of the checker alone. It excuses that rule on its line and no other.
    A `type: ignore` excuses nothing: with the checker's default it would pass any error on its line whatever rule it names, and a whole file from the first line, so the config turns
    it off. The old ones go when the check is turned on; what they hid is recorded like the rest.
  - **What would hide an error with no ignore is refused.** Four things no setting stops, so `tests/test_type_silence.py` (TD-3892) reads `src`, the vendored code left out, and fails on each, naming the line:
    - *a comment the checker obeys that is not that ignore*. `# pyright: reportArgumentType=false` turns a rule off for a whole file, and it is obeyed with no space after the `#`, with more than one
      before the word, and on any line of its own. So a comment that holds `pyright:`, whatever its spacing, is the ignore above written exactly, and nothing else; and no comment is a `type: ignore`. Comments are found with
      `tokenize`, so a string that holds the words is not one.
    - *`no_type_check`*, the decorator of `typing` that passes a function's whole body. The name is not in `src` at all, imported, renamed or read off a module.
    - *a branch on `TYPE_CHECKING` that the checker never reads*: the name stands only as the whole test of an `if` with no `else` or `elif`, and is only ever imported from `typing` under its own name, never set and never read off a module.
      `typing.TYPE_CHECKING` is refused wherever it stands: the checker takes it for the real one under any name of the module, and inside an expression says nothing of the part it skips.
    - *a test inside an expression whose answer is fixed before the program runs*: `f(x) if sys.platform == "win32" else None`, `True or f(x)`. The tests read are that of a conditional expression, each `if` of a comprehension, and each
      side of an `and` or `or` but the last. Taken apart at every `and`, `or` and `not`, no piece of one is a constant or a tuple, list, dict or set written out (one with a `*` or `**` in it may be empty, and passes), and none holds `sys.platform`,
      `sys.version_info` or `os.name`, by whatever name the module is imported. The cure is an `if` statement, which *Code the checker takes for unreachable is an error* covers. `src` has none.
  - **Code the checker takes for unreachable is an error** (`reportUnreachable`), because it reads nothing there: a branch for another platform or Python version, the lines after a `raise`, or the body of an `if` on a value
    whose type says it cannot be so. `src` has seven, recorded like the rest; those read were checks of raw input. A new one is cured by giving the value the type it can really arrive with (`object`, for raw input),
    or by taking the dead code out; a branch that must stay has the ignore above, and its reason. The rule sees statements alone (next).
  - **A test the types say has one answer is an error** (`reportUnnecessaryIsInstance`, `reportUnnecessaryComparison`). Inside an expression the checker also reads nothing in a part it takes as never reached, and `reportUnreachable` does not say so: the arm of
    `x if isinstance(x, dict) else f(y)`, or the right side of `x is None and f(y)`, where the type of `x` leaves one answer. That is this code's own habit, so these two rules name the test itself, in a statement too. They report 202 places in `src` (159 and 43), counted before the shared base and
    recorded like the rest; TD-3891 changes the number, since the base says which values may be `None`. A new one is cured by the truth: a value that comes from outside (a file, another program, a message) is typed `object` where it comes in, and its test stays; where only this code sets the value,
    the test goes; where the type is wrong, the type is put right. A test is never taken out only because the checker says so.
  - **What is still not read is accepted.** Neither rule names a test that a narrower type settles: a value whose type is one word or one member of an enum (`k == "a"`), an object that can never be false (`x.y if x else f(z)` with `x` never `None`), `callable`, `type(x) is C`,
    the right side of a call that never returns, and the message of an `assert` the types say always holds. A wrong type in such a part passes, and the part is one the types say never runs. A trial that marked every arm, right side, comprehension and `assert` message in `src`, 37,517 of them, found eight
    the checker does not read, all eight behind an `isinstance` the first rule reports. Running that trial in every check would double its time, and is not done.
  - **The values that may be `None` are all read** (TD-3893 to TD-3897, TD-3952, TD-3953). The checker reports them under many rules: 248 of the 452 left after TD-3893 are *used* as if never `None` (the `reportOptional*` rules), and the rest
    are mostly *passed*, *returned* or *compared* where `None` does not fit, under `reportArgumentType` and others. So what is read is told by the message and not by the rule: every error whose message holds `None`, and the two that
    give no type, `Expected mapping for dictionary unpack operator` and `No overloads for`. A few more than the values themselves are caught so (a message may name `None` only in the type that was wanted), and they are cured as well.
    `pdm run types-none [<file or folder> …]` (`scripts/types_none.py`, TD-3893) lists them: it runs the checker over an empty record in a temporary file, since the record keeps no message, prints those under the paths given, or all, and exits 1
    while there is one. It leaves out the two rules on a test with one answer (above), whose messages name `None` where a value never is it. The last of the six slices to land takes it out: from then on a new one is a new error.
    Each ends as one of these, never as an ignore, a `cast` or an `Any`:
    - *it can be `None` there*: a fault. A test that fails without the cure comes first, then the cure.
    - *it was read twice*: `x.get("k") if isinstance(x.get("k"), dict) else {}` is 130 of the places and the cause of two reports in five. Three helpers in `sessionorc/narrow.py`, `as_dict`, `as_mapping` and
      `as_list`, take the value once and give it back, or an empty one (TD-3893). They change nothing that runs.
    - *one name is used for two things*, or the type says `| None` where none is ever given: the name or the type is put right.
    - *it is set under one condition and used under another that means the same*: the use tests the value itself, or the two are joined.
    - *something elsewhere makes sure of it*: an `assert` whose message says what does. It is the last choice, since it stops the program where it is wrong.
  - **Six slices read them**, each of a size a session can finish: the host agent's modules (TD-3894), the rest of `sessionorc` but the tick's parts (TD-3952), `shiftlead` outside its pages (TD-3895), the pages' modules (TD-3953), and the two largest files.
    **Those two are read after they are divided**: what comes out of `ui/app.py` after TD-3688 (TD-3896), of `agent_tick.py` after TD-3697 (TD-3897).
  - **The other recorded errors**, about 210 and the 200 or so tests with one answer, have no slices of their own. Those met in edited lines are cured there, and the rest stay in the record, which cannot grow by them. If this repo takes
    agent-cadence's script, its clean-up takes them in pieces (TD-3898).
  - **`tests` is not checked.** It would add 5,890 reports, mostly a stand-in passed for the real thing and a value a test knows is there, and more than double the time. A test that is wrong about a type
    fails when it runs, and a test runs every time; a line of `src` may wait months.

  Rejected: **mypy** (quicker, and no record of old errors); **pyright itself** (no such record either); **a `__getattr__` in the shared base that answers any name** (it would silence the errors and let a misspelt
  name through); **`self: HostAgent` on each method** (an error of its own on each of some 1,100 methods); **signatures copied into the base** (a second copy of 256, free to drift);
  **agent-cadence's script in place of our own** (it checks types only
  beside its lint set; Paul, 2026-12-24: keep our own script); **taking that
  lint set as this design's last build** (the set marks today's style faults all through the code, and is decided by itself).
- **Pull: the main checkout follows origin**: the registry's main checkouts move only when someone
  pulls, and the precheck on main waits on any checkout no one has pulled since the merge (*The
  precheck on main*, *When*), so the home's tick pulls them. It runs **at the home** (§4.4a), in the promote's pass and on its
  cadence (five minutes, the full readings, detached from the tick as the `gh` reads are), over
  **every checkout in the home's registry**, `promote:` block or not, served or not, the Personal repo's too (§4.9f) (§5 *The seams*: the pull is how an adoption or a sync lands in an unserved repo) — one `git fetch origin
  <default>` per repo per pass (the promote's own fetch where the repo has one, never a second),
  then `git merge --ff-only origin/<default>` when two things hold. **(1) Git allows**: the checkout
  is on its default branch (`origin/HEAD`'s); no merge, rebase, cherry-pick or index lock is under
  way (the list `board.busy` keeps, `BUSY`); and the fast-forward itself goes through — git refuses one that
  would overwrite a locally changed tracked file, so a dirty file elsewhere (an unsaved memory note
  under `docs/claude-memory/`) stops nothing and nothing of the person's is overwritten, and a
  checkout with a commit of its own is left alone, `--ff-only` refusing it. The policy makes no
  checkout, no reset, no rebase and no stash: nothing beyond the fetch and the fast-forward, and it
  never pushes — a checkout ahead of origin is the person's to push (the write-back's commit lands
  on origin's head, §4.4 *Board write-back*). **(2) The anchor session is idle**: no session in the
  checkout's root is mid-turn. The home reads it from what the anchor rule reads (`occupants`, §9
  invariant 2), with shells counted too: every record of ours whose `dir` is that root, and a
  container node's record over the same path while its link is up, is at rest — `idle`, `exited` or
  `closed`; `working`, `needs-you`, `stalled?`, `limited` and `unreachable` are not rest, since a
  turn may be under way or about to resume — and every live session the adapters see there outside
  shiftlead (a plain `claude` in a terminal, `external_sessions`, §4.3) reports `idle` from the
  tool's own registry (`status`: busy | idle | shell). One the home cannot read the state of is
  taken as mid-turn, and the pass waits (no pull, and the note stays). No session at all is idle. A `shell` record running a
  foreground command is `working` and counts: it may be `git` itself. So tracked files move under
  the anchor only while it sits at the composer, which is where a person's own `git pull --ff-only`
  (cadence §1.10) finds it. **It says nothing**: a pull is routine, so no mail, no state change and
  no trail line; the outcome is a reading on `host` under `pulls`, one per registered checkout, kept
  beside `promotes` — `{at, outcome, why, from, to, commits, occupant}`, `outcome` one of *current*
  (already at origin's head), *pulled* (with `from`, `to` and `commits`), *waiting* (with the
  `occupant` it waits on, or *unreadable*), *refused* (with git's reason, or *on <branch>*, *a git operation under way*) and *off* — drawn by the Inbox's origin note
  (§4.5 screen 6 *Boards are read against origin*: the *behind* note's tail) and by the Settings
  page's Repos card (§4.5a), never pushed to anyone. **The switch** is `repos.<repo>.pull` in
  `settings.yml` (§5; the Repos card's **pull**), `true` when absent, and `false` leaves the
  checkout to the person, the reading *off*. What it is not: it does not move the live copy (the
  promote stays its own press or policy; that a pull lets the precheck on main start, and so `auto`'s (2) hold, more often is all),
  it never touches a worktree (a member's home is its own, §4.9 *Home and reach*), and it never
  moves a checkout to a branch or a commit (that is the person's, and a rollback's tree is the host
  agent's own, §6 *A rollback*). *The tree is a person's* (§6 *Promote*) stands: the pull is the one
  move the host agent makes in a person's checkout, and only ever a fast-forward. What the views show does not
  wait on it: the board and the ledger are read against origin (§4.4 *The ledger is read against origin, as
  the board is*, TD-1471), so the pull moves the person's tree and what the precheck on main waits on, and no
  reading. For a repo whose agents run in a sandbox node (§4.4a *A sandbox node*; *designed, not built*), this pull runs
  with git's hooks off and refuses a commit that would have the home run the repo's code (TD-3886); the node pulls its
  own checkout by this same policy, and the precheck of *Sync* step 4 runs there and not on the home (TD-3880).
- **Sync: a mechanical sync PR is merged at the home** (TD-681; steps 1 and 2 built as `sessionorc.sync.check`
  by TD-685 slice 1, and replaced by the bump's check, TD-1015; the pass, the evidence, the gate, the merge and the setting by slice 2, as
  `sessionorc.sync`'s pass functions and `agent_sync`; the Repos card's switch by slice 3; step 4's precheck by TD-1039; Paul,
  2026-10-14: *each team should pick up those PRs and run them to ground, but if it's mechanical and
  post_sync would handle it that's even better*). A sync PR (§4.4 *A sync PR is the team's at once*:
  head branch `cadence-sync-*`, the pin's `docs/cadence.toml` or a lock in its diff) changes only what agent-cadence owns, and a
  mechanical synced-file change needs no repo's judgement (Paul, 2026-09-12), so one the check below
  finds mechanical needs no session. The policy runs **at the home** (§4.4a), in the promote's pass
  and on its cadence (five minutes, detached as the `gh` reads are), over every checkout in the
  home's registry, from the open PRs of the repo's PR reading (§4.4 *Repo facts*: each with its
  `branch`, `head` and `author`). It looks at a sync PR that no live record holds (§4.4's test), that no
  live session of another home holds (§4.4c *A claim no team made*, by the reading the last homes' step took) and, after the cut-over (the host agent's own reading of the marker, §4.9e), that no open job
  record names, one waiting on the person aside, since the person cures that one by hand and the policy
  may merge it (its merge is otherwise the flow's, §4.9c *Two of the five are not seats today*,
  TD-2164) — the numbers of the pull requests open `pr-<n>` job records name, read once per repo per
  pass, in a thread, before the candidates are chosen, and kept for the pass's later re-checks; the pass
  asks them of `shiftlead` through a new module on the `shiftlead.home_calls` entry point, as the stage
  calls reach `shiftlead`, since `sessionorc` never imports it; a call that fails is no reading, and the
  pass judges no sync PR of that repo that turn,
  that is not a draft and not `conflicting`, and whose `checks` read *green* — or, in a repo that
  sets `precheck` (*The precheck on main*, *Where `precheck` is read*), *none*. **In such a repo a head
  with no `cadence/precheck` status is unprechecked, whether it reads *none* or *green*** (TD-4164): a
  workflow whose jobs are all skipped on the PR folds to *green*, and no check there stands for the
  status the gate asks for, so step 4's precheck comes first and the *green* test applies after it
  (TD-1033). The lifts pass below asks the same. Only one that is
  **not cross-repository**, whose **author is the home's own `gh` login** (the account `sync-all.sh`
  pushes as), in a served repo, or an unserved one whose one lack is a tree older than `OLDEST` — or, for a v2 ledger, than `OLDEST_V2`, the ledger's *predates* (§4.4 *Either layout*) — (§5 *The seams*: the sync is its cure), goes on to the steps; any other unserved repo's PR is the person's, as an adoption PR is (§4.7 `ao repo add`) — not read, nothing written.

  **The same pass lands the gate sweep's lifts** (§4.4 *The sweep's lifts land together*, TD-3509), by step 4's precheck and with entries of their own, whether or not this policy is on for
  the repo and whether or not a team services it, and in no unserved one. **So it does a pull request that gives numbers
  to entries filed without one**, where it finds one open (§4.4b *Giving the number*).

  It waits on *pending*, leaves a `not_run` PR alone with no verdict (§4.4 *CI that never started
  is the person's*: it waits for the person, with no timeout), and leaves red, conflicting and draft
  PRs to the team (§4.4). A green sync
  PR it declines is written as verdict *refused* at its head, and nothing is posted, so what follows the
  verdict, below, comes at once (§4.4). A branch name alone vouches for nothing. It declines two kinds:
  - a forked PR: *forked*;
  - another login's: *author <login> is not the home's*;

  the two words of one test, `reports.outside` with no hand-over (§4.4 *Another login's PR is no work order
  either*, TD-3149), which the PR reading stamps as `outside`. Neither is the team's after it: a sync outside the
  org's asks for no job (§4.9c), and is the person's: a fork's on the *Inbox row: red PR* (§4.5a), its reason the
  decline's, another login's on the *Inbox row: another login's PR*, with it or without a verdict.
  A person's hand-over of another login's sync PR makes it the seat's job, never the pass's to merge.

  **A bump of a pin** (TD-1015; ADR 2026-10-25 *Decision* 5, which replaces TD-681's steps 1 and 2, and
  dev-cadence's private plan *2026-10-25-pinned-not-synced*, *Decision* 7). Every served repo pins agent-cadence in `docs/cadence.toml`'s
  `[agent-cadence]` table, so there is no lock and no copied file to replay. The lock's road — its files hashed
  against agent-cadence's, then replayed with the repo's `post_sync` in a tree of the home's own — left
  `sync.check` once no served repo held a lock (TD-1015). A merge base with no pin is *refused*, *no
  [agent-cadence] pin at the merge base: docs/cadence.toml holds none*, and the PR is the team's.

  Each head is checked once. Steps 1 and 2 are one check, and the PR is a **routine bump** only when all
  of these hold:
  - it changes `docs/cadence.toml` alone, and there only the pin's `ref` line, with its tag comment
    (*not a routine bump: <path> changed*, *not a routine bump: docs/cadence.toml changed beyond the
    pin's ref*, *not a routine bump: docs/cadence.toml holds no [agent-cadence] pin*, *not a routine bump:
    the pin's ref did not move*);
  - its `source` is the merge base's (*the pin's source changed*);
  - the new `ref` is a full commit on the default branch of the clone the registry holds of that
    source, fetched once a pass (*no agent-cadence clone to check the pin against*, *ref <sha> is not a
    full commit on agent-cadence's <default>*);
  - the new `ref` descends from the old one: a rollback is a bump the person makes by hand (*ref <sha>
    does not descend from <old>*);
  - `docs/cadence.toml` is not a held path (*docs/cadence.toml is a held path*).

  A bump refused for any of these is the team's order, as any refused sync PR is, and merging it is
  the person's. The check proves the PR moves the pin and nothing else. Whether the agent-cadence it moves
  to is right is the review of its compare (step 3) and agent-cadence's own review, at its merge.
  3. **The review evidence.** **For a bump the home posts none.** A bump is reviewed on its compare,
     never merged unread (dev-cadence's private plan *2026-10-25-pinned-not-synced*, *Decision* 7). It waits, uncounted, until the PR carries a
     review of the compare: a `cadence-review: SHIP` or `FIXED` comment whose reviewer, as its line
     names it (the gate's own self-attested reading, never the comment's author), is not `sync-check`, whose body names the head (seven hex characters or more), and which no later BLOCK
     follows. While it waits, its entry keeps `waits: review` and `waiting_since`. It is no longer the
     home's to hold: the team's order carries it with *no review of the compare at <sha>*, since the review is
     the team's to give. A bump with no such review after `SYNC_PRECHECK_WAIT` (a day) at one head is
     *refused*, *review waited a day: …*. Comments that cannot be read are no reading, counted as
     step 4's are. Once reviewed, the bump goes on to step 4. A bump is the only mechanical PR since the
     lock's road left, so the home posts no SHIP comment of its own on any PR: `sync-check` signs only the
     gate's BLOCK (step 4).
  4. **The gate** is rule 10's: agent-cadence's `check_cadence.py --pr <n>`. It is run in the
     registry checkout, as rule 10 runs it: in a pinned repo the tree the registry checkout's pin names, through
     the resolver (`agent-cadence run check_cadence.py`), and in a repo that keeps synced copies the default
     branch's copy of the script, `scripts/check_cadence.py`. In a repo whose tree is older than
     `OLDEST` the script is older than the shapes this build reads, so its exit code alone judges and
     its rows are kept only when they parse. **Where the repo sets `precheck`** (agent-cadence §4.12)
     and the head carries no `cadence/precheck` status, step 4 first starts `precheck.py
     --pr <n>`, located by `precheck_script` (absent, the pass waits uncounted), as main's run is started (TD-1033, *The precheck on main* above):
     detached, in the registry checkout, under `PRECHECK_BOUND`, its own intent file below. The head's bytes are the ones step 1 proved, so
     it is the gate's own trust. It starts only while the registry checkout is on `origin/<default>`
     with a clean tree, since `precheck.py` reads the command from the tree it runs in, and only while
     no precheck of the repo runs, main's or another PR's (*The precheck on main*: one at a time); an
     untracked file stops it still (its own clean-tree test, apart from main's precheck's), a wait TD-2314's standing does not cover. A pass
     that finds it cannot start, or finds the run going, waits: no reading, not counted toward
     `SYNC_TRIES`, the pass going on to the next repo, so no task is held and no repo's cover lapses
     behind it. The run's verdict is the status the gate reads on a later pass, whatever its exit
     (precheck's exit 1 also covers a failure it could not record); a status already on the head is
     never run again. **Its own file**, `~/.shiftlead/promotes/<repo>/precheck-pr.json` — `{pr, sha, at,
     pid, started, log}`, written before the start as main's is — keeps the run's life: a `pid` that is
     null is a run that never started, dropped, an uncounted wait; the process gone, by any road the
     bound's group kill included, with the file's sha still the head and no status on it, is one pass
     with no reading, counted toward `SYNC_TRIES` once (the file marked `counted`), after which a later
     pass may start a new run, replacing the file; a head that moved or a PR no longer open kills a
     live run (the group, only while its start time matches) and drops the file. The cleanup after a
     kill is main's. **A wait has a bound**: the PR's `sync` entry at the head keeps **`waiting_since`**, set on the
     first waiting pass at that head (its verdict empty, so it is not settled) and reset by a new head;
     once it is `SYNC_PRECHECK_WAIT` (a day) old the verdict is *refused* and the PR the team's order as
     a declined one is, its reason the last pass's wait — *precheck waited a day:* and the checkout
     off `origin/<default>` or dirty, a run going, or *no precheck.py here* — so a sync PR never waits
     unseen. **Who ends it**: the readings' pass judges `precheck-pr.json`'s bound and kills at
     it as it does main's (it already reads both files under the lock), so a run outlives no bound
     when the sync pass skips the repo; the sync pass judges the head, the PR's state and `counted`.
     **The gate's exit decides one of three
     things.** A pass (exit 0) merges. A **fail** (the script's exit 1) gets a second comment, `cadence-review: BLOCK · sync-check · code · 1
     findings`, with the gate's line. The script reads the first comment as the review, and a latest
     BLOCK outvotes it, so the PR stays blocked until a session posts its own review after its fix.
     The verdict is then *gate*, and the PR goes to the team. **No reading** — the script's exit 2
     or 3 (nothing could be checked, a row *unknown*), a run past its time, or the home's own error
     (the tree, `gh`, the clone) — posts nothing and is tried again on the next pass. After
     `SYNC_TRIES` (three) passes at the same head it is verdict *error* with the last reason, and
     the PR goes to the team. An unserved repo never reaches this step (above).
  5. **The merge is pinned.** Just before it, the home reads the PR's head and the holders again
     (§4.4's test, over the live records), and what the other homes hold, from a tip asked of origin then
     (§4.4c *A claim no team made*, TD-4460). Where that cannot be read, nothing is merged, no verdict is
     written and no try is counted. A head that moved means the PR was not checked: the pass
     drops it, and the next pass checks the new head. A record that now holds it means the merge is
     dropped and no verdict is written. The PR stays off the home's list while a live record holds
     it, and comes back only once the claim ends. **The merge is then cadence step 5's line**
     (TD-1412, cadence §4.2). Its three parts are split across the two steps so the gate runs once. A
     sync PR is a pin's bump, so its repo is pinned, and both scripts run through the resolver
     (`cadence.command`, `cwd` the registry checkout), as `cadence.check` runs the gate.
     **Step 4's gate run** takes `--trailers <dir>/gate` (`cadence.check(root, pr, timeout,
     trailers=None)`, a new keyword that an injected `gate=` need not take when it is `None`). `judge`
     makes `<dir>` itself (a `mkdtemp`) just before the gate, after the precheck road has returned. It
     removes the directory on every road but one that sets `ready`, and on that one it hands it on as the
     in-memory entry's `gate_dir`. The gate file's `expect` is the head the rows judged.
     **Step 5.** `_sync_merge` pops `gate_dir` first, before any return, so it is never written to the
     reading, and removes the directory in a `finally` that covers every exit. A cancel that lands while
     `judge` still runs in its thread drops its result, and that one directory is left in the system's
     temporary directory: accepted, as small and harmless. Then, in order:
       - the sync-off and holder checks, unchanged;
       - `forge.py squash-message <n> --gate <dir>/gate --out <dir>` under `GATE_TIMEOUT`, since it makes
         paginated `gh api` reads;
       - the head and the holders read again, just before the merge;
       - `gh pr merge <n> --squash --match-head-commit <sha> --subject <subject> --body-file <dir>/body`.
     The merge is made only when the sha in `<dir>/sha`, the PR head steps 1–3 proved and the head just
     re-read are one. Any other combination is the moved head, and nothing is written. The forge's head
     match is still the one atomic guard, and a push it refuses is the moved head again. A
     `squash-message` refusal is *no reading* with its words, counted as step 4's are. `squash-message` runs
     with `AGENT_NAME=shiftlead-sync` and with `AGENT_MODEL` and `AGENT_MODEL_FILE` removed from its
     environment (its `merged_by` reads them; the gate reads none, so `cadence.check` needs no environment
     of its own), so the squash ends in `Merged-by: shiftlead-sync`. It never names the person's
     `user.name` and never a model, since the home runs none. `shiftlead-sync` and `sync-check`, which
     signs step 4's BLOCK, are the same policy's two names: one signs the gate it failed, the other the
     merge it made. **Whether the tree composes** is `cadence.composes(root)` (TD-1419), read on
     the registry checkout's current pin just before step 4's gate, after `judge`'s earlier returns. It is `cadence.tree(root)`, the resolve the
     gate's own reads use (a subprocess under `TREE_TIMEOUT`, its answer cached for `TREE_FOR`), and then
     whether that payload's `scripts/forge.py` names `squash-message`.
       - *Yes:* the line above.
       - *No:* a tree read whose `scripts/forge.py` does not name `squash-message`, which is a pin older
         than agent-cadence TD-233. Step 4's gate runs without `--trailers`, and the merge is as before,
         `gh pr merge <n> --squash --match-head-commit <head>` with no body. So the bump that first
         brings `squash-message` in is merged bare. Where no `Merged-by:` commit precedes it on the
         default branch, the weekly read's cutoff, it is never listed; where one does (a session merged
         through the line first), it is listed once, as the cost of the bump.
       - *Unreadable:* `cadence.tree` gave `(None, why)`, or the file could not be read. That is *no reading* with its words,
         counted, never taken as *no*.
     `--trailers` is older than `squash-message` in agent-cadence (#141, then #143), so a tree that
     composes also takes the flag. A merge is followed by a `system`
     note to the person inbox, FYI and uncounted: *merged `<repo>` #<n> — bump of the agent-cadence pin
     to <sha>*.

  The outcome is kept on the repo reading as **`sync: {<n>: {head, verdict, why, tries, at,
  waiting_since}}`** (home-owned). The verdict is *merged*, *refused* (a declined PR, the reason from step 1
  or 2, or `SYNC_PRECHECK_WAIT` run out in step 4), *gate* (the gate's line), *error* (no reading after `SYNC_TRIES`) or *off*, and it is empty
  while a retry is counted. A PR's entry is dropped once it leaves the open list, except the newest
  *merged* one, which the Repos card names (§4.5a) and which neither the pass nor the order reads. So a head with a
  verdict is never checked again, a new head is checked again, and the team's order says `why`
  (§4.4), *sync is off* for an *off* one. **The home holds a green sync PR with no verdict at its
  head** out of the team's order only while the switch is on and a pass covered the repo whole within
  `SYNC_COVER` (three readings, fifteen minutes). A pass that could not read the home's `gh` login
  judges nothing and covers nothing, and so does one whose read of the repo failed, so a home that
  stopped judging leaves the PR the team's rather than hiding it. **The switch** is `repos.<repo>.sync.auto` in `settings.yml` (§5; the Repos card's
  **sync**, §4.5a), `true` when absent, as `pull` is. `false` checks nothing and merges nothing,
  every sync PR is the team's at once, and the reading is *off*. Beside the switch the card names
  the newest entry with a verdict, by its `at` (the kept *merged* one among them), and *no sync PR*
  only when no entry has a verdict and the PR reading holds no open sync PR. An open one still
  waiting for its checks or its retries, or a PR reading that failed, says nothing. **What it is not**: it never pushes
  a commit to a PR (a sync that needs a step is the team's), never merges a PR that is not a sync,
  runs nothing from the PR's head except bytes step 1 proved are agent-cadence's, and never moves a
  checkout. The pull (above) follows the
  merge on its next pass, and the promote follows main as it always does.
- **Schedule: a team start at the reset** (TD-133: the tick's rule, `ao schedule` and the card's note;
  the Settings page's field designed by TD-1344, built by TD-1346): the one start the host agent makes that no person pressed at the time, and the general form
  the run window (below) reduces to. **A schedule is a person's standing press, kept in
  `settings.yml`** under the team's own key (§5 `teams.<team>.schedule`; read on every tick, written
  only by `set_settings`, so a session cannot set one):

```yaml
teams:
  ao-grind:
    schedule: {start: reset, profile: grind, window: week}   # start ao-grind when grind's weekly window resets
```

  The window is named by its label as the adapter reports it (§4.3), refused when no adapter of that
  profile reports it, as `ao gate` refuses; the instant is that window's `resets` in the account's
  reading (§4.2a), so nothing here knows a tool's week by name. **A scheduled start is a replay,
  never a definition re-read** (*Keeping a team running*: a restart replays the launch record, and
  the policy, `sessionorc`'s own code, does not read `org.yml`). At the reset, for every record carrying that team's badge
  that is `exited` or `closed` **by the team's own ending** — an `out_of_work` declaration, or the
  manager's own close after a wind-down (§4.9a) — not suspended and not at a restart ceiling, the
  tick replays its launch record as rule 2 does for a wanted restart, `why: schedule`, under
  `RESTART_CEILING` as every restart is, the seats included (a replayed seat is on call again, its
  trigger standing: written held by rule 3's create, no pane, filled only for a cause), each entry
  carrying the start's instant as `start` and `of`, as rule 8's do, and rule 8's `work_waiting` mark goes
  (only with a start: a team left alone keeps it).
  **Once per reset**: the home keeps on its host record, under the team, `schedule_next` (the upcoming
  reset last read, with the profile and window it was read for) and `schedule_fired` (the reset last
  acted on), so a reading that has already rolled to the next week still fires the reset that passed,
  and a restart of the agent never fires one twice (instants compared parsed, so one reset spelled two
  ways is one); with no reading nothing fires, said once in the log. A reset found more than
  **`SCHEDULE_LATE`** (an hour) after it passed — a stale reading when the schedule is set, the agent
  down across it — is counted and starts nothing: a team starts at a reset, never at an arbitrary hour. A member on a node
  whose link is down holds the start to the next tick, the same reset, however long the link stays
  down (a held reset is never counted late), and so does a tmux server that is not the unit's (§4.1,
  TD-2514) where a record would be replayed live on this home, or a member to be replayed live whose adapter its host does not
  have (§4.3, TD-3443), or whose tool needs the person's OK (§4.3 *Unattended work needs a usage reading and a limit*;
  TD-3522): nothing is written until it is. A switched team's start is held the same way while the homes' branch
  cannot be read or written, while the home's ten minutes' check of another machine runs (§4.4c; TD-3956), and while a
  take-over of this home's work is not yet handled (TD-4457, kept as `branch`). The held reset
  keeps its why on the home's record (`schedule_next.held`: `link`, `tmux`, `adapter`, `ok` (with `adapter`, the tool waited for), `branch` or `check`; an older record's `true` reads as
  `link`), and the `settings` read's `starts` carries it, so the team card and `ao schedule` say which wait it is. A team with anything live at the
  reset is left alone, and so is one a person stopped (it did not end by its own ending); either way the
  reset counts as fired. One with no launch
  records — never started by a person on this home, or its cards forgotten, which deletes them —
  starts nothing: **a schedule restarts a team a person once started and never invents one**, so the
  briefs a scheduled team runs are the ones its last person-pressed start read, and a brief change
  is a person's `ao team start`. **After the cut-over** (§4.9d *When it runs*, TD-1153) this paragraph
  holds for a team that is not switched, and a switched team has one rule, stated here and nowhere
  else: at the reset the schedule sets the started mark of a team that is **not started** and either
  **has no `stopped` record** (it was never started: a switched team has no launch records to replay,
  and its flow and briefs are read at each session's start, so nothing is invented by starting it) or
  whose **`stopped.by` is the stop time**; it leaves alone a team that is started, one whose
  `stopped.by` is the person, which waits for the person's Start, and one whose repo the home reads as
  unserved (§5 *The seams*; §4.9d *A team whose repo is unserved is not started*, TD-2671), logged with the
  lack. A team this would start is put to the homes' files first (§4.4c *A team belongs to one home*; TD-3956), and
  the tick never waits for that answer, which needs the network: it is asked in a task of its own, one for each team,
  the reset held meanwhile as below (as `branch`, or as `check` where it was already held so), and a later tick
  applies the answer, only where the team is then still set to start at this reset, not started and not wound down by
  the person. After an answer that holds the reset the files are asked again no sooner than a minute later
  (`SCHEDULE_ASK_PAUSE`). One of three things follows: it may start, and the mark is set; a refusal that waiting does
  not end (another home lists the name, or has another team there; the team has work from a home not heard from; a
  newer format; this home stands aside), and the team is left alone, logged with the words; or the branch cannot be
  read or written, a take-over of this home's work is not yet handled, or the ten minutes' check runs on a home not
  standing aside, and **the same reset is held to the
  next tick**, as above, counted as fired only once one of the first two answers. In every case but that held one the
  reset counts as
  fired. A kill or a person's Close is never undone, as rule 1 says. With
  the ledger still empty each member runs once, declares `none`, and the team winds down again. The
  team card says it (§4.5a *starts* note); `ao schedule` (§4.7) and the Settings page's **schedule**
  field set and clear it (the field's shape is §4.5a *Settings page: Teams*; TD-1346). A rule on a **metered** profile (§4.2a) waits on that profile's own spend reading, which has no account to fall back on and is kept only while some session — anyone's — runs under that profile, so with none running a wound-down team's rule has no reset to wait for and fires nothing; the field offers no such profile. A start time for one session is **Start time**,
  above. Window overrides with an expiry, calendar-shaped windows and one-off runs were dropped on the
  person's scope answer of 2026-09-25: none is designed or to be built.
  **There is no preset for a known window of extra usage** (TD-3537): no named set of numbers that is applied together
  and put back at an end time. The usage gate's reserve, a team's sessions at once, *suites at once* and the sessions'
  unit's memory each stay a setting of their own that the person sets and puts back. The steps, in order, and why a
  preset is not worth its upkeep are the checklist in
  [ADR 2026-12-26](../decisions/2026-12-26-extra-usage-window.md) (*Next time*).
- **Team stop time** (§5 `teams.<team>.until`; the Settings page and `ao team until`, §4.7): the
  team-wide form of a session's `run_until`. On every tick, each live session carrying the team's
  badge — members and seats — whose `run_until` is unset or later than the team's takes the team's
  instant, exactly as `set_stop` would give it (`wrapup_sent_at` reset, the wrap-up then the kill
  as the stop time's own rule says), and a start the team makes after the instant is set stamps it
  on what it creates — while the instant is still ahead: a session created after it has passed is
  not given it, since starting the team again after its stop time is the person's word. (A `scheduled` record takes it
  only while it is ahead and after the record's start time: *Start time*, *A team's stop time holds a start only while it
  is ahead*; *designed, not built*, TD-3810.) It runs at
  the home, whose file it is; a node's member takes it through `set_stop` over the link, and waits
  for the link. **Clear** removes the key and takes the team's instant back from the members that
  carry it, and a moved instant moves the unattended ones with it (a session a person took over
  keeps what it carries: a move is a policy's); a session's own `ao until` is kept as the earlier of
  the two, and a Clear leaves it alone. A stop time in the past is refused when set, as `ao until`'s
  is. **After the cut-over** (§4.9d *When it runs*, TD-1153) the rule is the same and reads the team's
  sessions by their stage records and the team's name, there being no members: each takes the instant
  as its `run_until`, and at the instant the home also clears the team's started mark, so it starts
  nothing more for the team until a Start. A stage record whose holder the stop ended is not lost
  (§4.9c *The home acts only where no session will*): it stays in its stage and is offered again at
  the next Start, spending no offer; an audit's run it killed is not counted as that audit's one loss.
  **The stop time writes `stopped: {at, by}` only when it clears a set mark**: an instant that passes on
  a team that is not started is spent and writes nothing, so it never overwrites a stop the person made;
  a Start, the person's or the schedule's, deletes `stopped`. **Who may start a stopped team** is the
  person, always but while its repo reads unserved (§4.9d), and the schedule by the one rule *Schedule* gives (*After the cut-over*, above). A stop
  time is one instant and is spent once it has passed: a Start after it is not stopped by it again
  (§4.9d *Start and Wind down*). **Rule 8's start for work and
  `teams.<team>.on_work` are the first shape's and go at the cut-over**: a started format-3 team holds
  no session while it has no work and takes an entry as soon as one is pickable, so no team winds down
  for lack of work and nothing is left for the setting to decide. **Wind down** is the softer stop: it clears the mark and ends
  no session. **Run window** (Not built — phase 3, the tdgrind port): start missing workers inside the
  window; wrap-up-then-kill outside, by setting a stop time.
  **Usage gate** (per account's reserve, applied to each profile's sessions): pause every unattended session on a profile (on an adapter whose start hooks core runs, a pause line waits for a brief not yet in, §4.3 *The repo's start hooks*) when **any** of its
  reported windows reaches that window's **line**, and resume them when every window is back under
  its line — the windows being the **account's** reading (reported or asked, §4.4 *Usage*), the one
  poll every profile on that account shares (§4.2a), read against its account's lines (*A reserve is the account's*, below) — a
  profile no live session runs under, which keeps no copy of the reading, reads its account's, so a
  start under a wound-down team's profile is gated by the reading a person's session keeps fresh,
  and `ao gate` prints it with its age and source; a fetch failure never pauses — the last good
  reading stands, as the chip's does (§4.5a).
  **A reading the gate can no longer trust** (`usage.project` is the one reader; `_gate_windows`
  asks it for the gate's pass; `ao gate --max-age` and the Settings page's **trust a reading for**
  set the age, and both print the projection, as the chip does). A window's reading older than
  **`max_age`** (§5 `usage.max_age`, one hour unless set; `off` for never) is **projected**, for a
  profile with unattended sessions live and **while the window's `resets` is still ahead**: the
  held percentage plus the window's **rate** times the reading's age, never above 100, the rate
  being the rise per hour between the oldest and the newest of the kept readings (§4.4) that lie
  inside the two hours before the newest, never below zero, and **no rate at all** unless they span
  twenty minutes. One reader gives the gate its number, a reading or a projection, and every policy
  that asks whether a profile is over its line asks that reader, so a profile paused on a
  projection is not restarted or filled the next tick. A window with no age at all (never
  confirmed, on a reading with none) and a metered profile's spend are read as they are. **When the
  projection reaches the account's line, the gate
  pauses as it pauses on a reading**, the mark saying which it was — *paused · usage — claude-code:paul
  week projected 96% ≥ 95%, last read 6h ago* (§4.2 *Limited by your line*; TD-3207, built by TD-3209) — and one `system` note tells the person, FYI, *pausing on a
  projection: no reading of Claude · paul for 6h*, once per account while a pause on a projection
  stands. **A pause on a projection ends** when a reading shows every window under its line (paused
  sessions report nothing, so that reading is the endpoint's, asked for as §4.4 says), when the
  window's `resets` passes, or when the person turns `max_age` off or moves a reserve so that the
  projection no longer reaches the line; `RESUME_MIN` holds as for any resume. A pause, on a
  projection or a reading, never ends because a window went unknown for want of a rate: that is a
  reading growing older, not one under the line. **A window that is unknown pauses nothing**: past
  its reset, or with no rate to project by, the gate has no number (the gate's rows carry `unknown:
  "reset"` beside the number last read, which `ao gate` prints as *week 5 → unknown since its reset
  (was 99%)* and the Settings card as *unknown since its reset*, and a pause on that window lifts
  once the reset passes), and one note says *usage unknown for 1h, n unattended sessions working*,
  once per account per day and not at all with `max_age: off` — for a window past its reset, once
  it has been so for `max_age`, since a session at work reports the new window within a minute. A
  profile with nothing unattended live is never projected. The windows and their labels are the
  adapter's (§4.3); the gate knows none of them by name.
  **After the cut-over** (§4.9d *The logins, in order*, TD-1153; the launch path is §4.9e's, TD-1976) the gate
  reads a session's login's account where it read its profile's, and **a session is held only when no
  later login in its team's list, or for a built-in seat its repo's built-in set's, is usable for its model**: one whose login reaches its line is moved to the
  next usable login below it in the list first, and pauses, as above, only where there is none, even while an earlier login is usable
  (a running session never moves back up, §4.9e *A session moves down the list*). The sorter is neither moved nor
  paused: it is closed, and filled afresh on the next usable login (§4.9f; *Built by TD-3636*).

  **A tool with no usage reading** (TD-3522) gives the gate no number for a
  subscription, so the gate never pauses a session on one; a metered login is still paused at its amount, where it has
  one. That is why no session runs unattended on such a tool until the person allows it (§4.3 *Unattended work needs a
  usage reading and a limit*); once allowed, a session on a subscription runs
  until it reads `limited`, where its adapter can tell.

  **A reserve is the account's** (TD-1581; Paul, 2026-11-10: *one reserve per account, and no profile
  keeps a reserve of its own*). A quota is one number per account, so its reserve is too.
  - **The key.** `usage_gate:` is keyed by the account's usage key, `<adapter>:<account>` — the profile's
    `adapter` and its `account`, else its name, as `_usage_key` gives it from the adapter's
    `account_for`, which answers only for a profile naming that adapter. **A key holding a `:` is an
    account key**, read as one whether or not any profile here names it (a node's account, one set
    before its first profile, one whose adapter this host lacks); a key holding none is a profile's,
    which no reader reads (*The migration*, below). Every profile on the account reads the one entry, so
    one change moves the line for every unattended session on the account; a metered account's
    **amount** is the account's too, the window's `pct` the account's spend over it (§4.2a).
  - **The profiles on an account** come from the adapters, as `account_for` does: an adapter's optional
    `profiles()` (§4.3) lists the profiles naming it, each `{name, account, billing}`, read from
    `profiles.yml`; with node usage and spend calls, which name a node's profiles and their key (§4.4
    *Usage*), it is the host agent's one list of accounts and their profiles. One `gate` reading reads `logins.yml` and `profiles.yml` once, however
    many profiles and adapters it asks: every question in it is answered from the one parse (TD-3125).
  - **The readers.** Every reader of `usage_gate:` reads by account, none by profile: `_gate_reserves`,
    which resolves a profile to its account and returns the account's reserves or amounts and which the
    gate's pass, the projection notes, `_profile_over` (every restart, fill and wake that asks whether a
    profile is over its line) and the usage-only check ask; the spend readers of amounts (the metered
    reading's `pct` and the spend mark); and the `gate` RPC, whose reply is **`{accounts: {<key>:
    {profiles, billing, reserves | amounts, windows, nodes, on}}}`** (`nodes`, where nodes have reported under the key, their
    names; `on`, built by TD-3214: on a switched host, `{logins, nodes, unsaid}`: the home's `logins.yml` logins whose account is the key;
    each node of `hosts.yml` still on it as `{node, logins}`, by its held report's `held` (the logins named) or, with
    no report held, by a use of the key; and the nodes that could say and have not; left out of every entry where the home's `logins.yml` does not parse,
    the reply answering still — which the Tools page's *Kept
    reserves* reads, §4.2b, TD-3208. A use is the spend ledger's `hosts` for the key, `_spend_named`, or a node's
    usage call naming the key, which the host agent keeps for its run as `(host, key)` pairs beside
    `_usage_remote_keys`, never forgetting one when the sessions under it end, as that map does), an account for
    each key under `usage_gate:`,
    each account the adapters' profiles name and each a node has reported under, by a session's usage or spend
    call or in the report of its logins the home holds (§4.2b *A node's logins*) — one with no reading
    yet carries `windows: []`, so its card can take a first reserve, and an orphan key no profile names
    is listed with `profiles: []`, so it can be cleared, carrying both `reserves` and `amounts` where it holds a
    percent and an amount (a hand edit, or a billing since changed), so **Clear** clears every label (TD-3214). The unnamed default profile, `""`, which a record
    here runs under when it names none, is listed on the account it resolves to, since a reading and a
    chip are keyed by it. No reply carries a per-profile copy of the gate. A label is checked against the account's
    reading's labels where there is one, and accepted unchecked where there is none.
  - **One billing.** An account has one billing (§4.2a), so its reserve is a percent or an amount, and
    its metered card posts `{account, reserves}` as a subscription card does, the unit telling them
    apart. An account whose profiles disagree (a file written before this rule) is named by `ao
    doctor`'s profiles check and on its Settings card, `set_settings` refuses a reserve on it naming the
    profiles and their billing, and until the file is fixed its entry is read only by the profiles whose
    billing fits the entry's unit. An account no home profile names takes its billing, prices and
    labels from the node calls made under its key, and, with none, its billing and prices from the node's report of its
    logins the home holds (§4.2b *A node's logins*); with no call, no report and no profile, a set is refused naming
    the account as one this home has not seen, but for a clear of a reserve the file holds.
  - **A team has no reserve of its own** (TD-2544, Paul, 2026-12-22; *designed, not built*, TD-4293: until it lands
    `teams.<team>.reserve` is added to the account's reserve for every unattended session that carries the team, but
    at the home's fill of a built-in seat). Every unattended session on an account, whatever team it carries and
    whichever list of logins it was launched from, is under that one reserve: at the gate, at a launch's pick on
    either host, at the move down the list and wherever a policy asks whether a profile is over its line. So all of
    them pause at one line, and a login found usable when a session starts is not left or paused on the next tick for
    a line the start never read. Nothing takes the setting's place. What keeps one team from an account is its own
    list of logins (§4.9d *The logins, in order*), and what keeps it small is its sessions at once. A `reserve` left
    under a team in `settings.yml` is not read (§5). A session that a team's reserve had paused is resumed as any is,
    once its windows are under the account's line, and a mark written before is written again without the team's part
    on the next tick.
  - **The migration** — the host agent's second write of `settings.yml` outside `set_settings` (§5),
    beside the td-max one (§4.9 *On by default*), which it leaves as it is. Once per tick, first in the
    home's part of the tick, before any pass that reads a reserve (the detached usage refresh may read
    one tick stale), the home walks `usage_gate:` of the
    file as `settings.read()` gives it (a dict; a missing or unparseable file, None, is never migrated
    or written) for a key holding no `:` — never on a node, whose replica the home sends whole (§4.4a),
    nor in a CLI's or a page's read; a tick with none does nothing more, so the walk is its whole cost.
    Each such key — a profile's, the per-profile file's or one written by hand since; `""` the default
    profile — moves to its profile's account, resolved by asking each adapter's `account_for(key)`, which only the
    adapter the profile names answers (and which reads `""` as the default profile), or, for an adapter
    with no `account_for`, by its `profiles()` (the key `<adapter>:<profile>`, as `_usage_key` keys it;
    a `""` key there is unresolved), asked only then. Per window label the account keeps one reserve from among its
    profiles' and any entry already under the account: those whose unit fits the account's billing (an account whose profiles disagree on billing keeps
    none: every profile key's value is removed and named in the note, an entry already under the
    account staying as it is and named in the note too, since a set on it is refused until the file is
    fixed), and of them **the one whose line is lowest on the window's last day** (a flat `r`, `100 − r`; a
    per-day `d`, `100 − d`; a tie, the per-day one, then the entry already under the account, then the
    first profile by name; a metered account, the smallest amount, money before tokens, which no reading
    converts) — an order
    that needs no reading; one whose unit does not fit is removed and named. A merged line can rise for
    a profile only where a flat reserve is kept over its per-day one: its line `100 − d × days_left`
    is below the kept `100 − r` while `d × days_left > r`, for `days_left` from 1 to the window's
    length in days; the core knows no window's length, so the note names each profile whose per-day
    reserve a flat one is kept over as one whose line may rise. The profiles resolved first, the write is one
    load, edit and save with no wait between them, as `set_settings` makes one, then pushed to the
    nodes and committed in the home's definition files as every settings write is (§4.4a; `_commit_defs`, §4.9); before it, the file
    as it stands is committed in the home's definition files — *settings.yml before TD-1581's migration*,
    awaited through `_commit_defs` (its lock, the one committer, §4.9), no commit where it is committed
    already — and the migration goes on only when `settings.yml` is then clean against the tree's head (`defs.clean`,
    a pure read in a thread: tracked, and no difference from HEAD),
    which is the commit that holds it as it stood (a failed commit leaves it dirty, and the tick moves
    nothing, to try again next tick, logging once (in memory, so a restart logs again) that `settings.yml` is not clean against HEAD
    after the pre-commit, the cause being `defs.commit`'s own warning in the host agent's log, and
    after a day of such ticks one note to the person says so (the day counted in memory from the first
    failed tick, reset by a clean tick or a restart); a `set_settings` landing between the steps is either read by the load or
    leaves the file dirty for a tick, so no lock is added; the tick's own *edited by hand* commit
    shares `_commit_defs`' lock, so the pre-commit may find the file committed already, under that
    message); on a home whose definitions are no git tree, it is copied beside
    it as `settings.yml.before-TD-1581` the first time, never overwritten, and a later move's restore
    point is its note's values. One
    `system` note tells the person what moved — *usage reserves are now per account: claude-code:paul
    takes week 5 (from grind-ask; grind had 1, grind-fable 3, grind-sonnet 5)* — with that commit (or
    the copy) to restore from, since a node not yet on this build and a rollback past it read
    `usage_gate:` by profile and so find no reserve and gate nothing until it is restored. A key whose
    profile no adapter here resolves (a profile only a node defines) is removed too, named in the note
    with its value, to be set again by account. So no key without a `:` stays past a tick.
  - **Names.** A profile whose name or account part — its `account`, else its name — holds a `:` is named by
    `ao doctor`'s profiles check and its reserve is refused, since its key would not split into adapter
    and account; a `.` is allowed (an email-style account), the commit message's dotted path being words
    only. `ao gate <x>` reads `<x>` as an account when it holds a `:`, else as a profile.
  **The line is computed from a reserve, never typed as a percentage.** The setting is a
  **reserve** per window label, of two shapes: a flat percent — `30` — whose line is `100 −
  reserve`; or a percent **per day** — `{per_day: 10}` — whose line is `100 − per_day × days_left`,
  where `days_left` is the whole days until the window's `resets`, today counted whole (`ceil`,
  never below 1), and the line is clamped to 0–100. A per-day reserve on a window whose reading
  carries no `resets` (§4.3 allows one) makes no line, as no reserve does. With 10 a day the weekly
  line is 30% on the reset day, 60% with four days left, 90% on the last day: **the line rises as
  the week goes**, so a team paused on a Wednesday at 60% resumes on the Thursday when the line
  moves to 70%, and one paused on the last day resumes at the reset, when the window empties. A
  window with no reserve has no line and pauses nothing; the tool's own 100% shows `limited`.
  An account billed `own` has no line at all. The gate holds a session on it only after a turn of its own failed because
  the server did not answer or refused it, reason `server`, with nothing typed at the hold and a line of its own at the resume (§4.2b
  *A server that does not answer*; TD-4319, *designed, not built*, TD-4440). The pass over the windows, below, neither
  writes, ends nor resumes such a mark: finding no line crossed, it would drop it. Only a move to
  another login, the person taking the session over, or its end clears it early.
  **A pause is a send, not a kill** (the PAUSE flag of this section's last bullet): the host agent
  submits the record's `pause_prompt` once — *pause: finish the step in hand, commit and push what
  you have, then stop and wait for a resume* — which a working session takes as its next prompt
  (§4.3: a busy session queues the text), and marks the record `gated: {profile, label, pct, line,
  since, next, resets, sent_at}` — `next` being when the line next moves or the window resets,
  whichever is sooner, `resets` the window's reset, `account` the key of the account whose reserve was read, `switched`
  whether the gate's host is switched and, on a projection, `read_at` when the window was last read (what each is for:
  §4.2 *Limited by your line*; TD-3207, built by TD-3209), `projected` where it applies (above), and `sent_at` when the pause prompt **landed**,
  as `wrapup_sent_at` is to `wrapup_at` (§4.4a): the mark is written the tick the line is crossed,
  the send is retried on every tick until it lands, and a card reads the two apart — *paused ·
  usage* once the mark exists, *· pause sent* once it landed. A session sitting on a permission or a
  question is **not typed at** — the same rule as `send`'s (§4.2) — and, unlike the stop time, the
  gate does not kill it: the mark stands and the send lands on the tick after the dialog clears.
  The wording travels on the record as `wrapup_prompt` does. While gated: the doorbell does not
  ring the session; a controller's `send` is refused at the home with the gate as the reason — read
  from the replica's `gated`, a node-owned field like `state` (§4.4a); a person's own send is not —
  `ao send` directly (a person is not a session, §9 invariant 11), from the person's own shell
  (§4.8, TD-801), or from Focus after **Take over**
  (the composer of an unattended session is closed), which makes the session interactive and out of
  the gate's reach altogether (§9 invariant 5). The card's slot reads ***paused · usage** —
  claude-code:paul week 71% ≥ 70%, line moves Thu 07:00* as *what explains a stop* (§4.5 *The card's anatomy*, row 5
  (a)), and row 5's rule stands, **one text, the first that applies**: a pending permission or
  question, a `limited` reset or a `stalled?` note wins the slot, since each needs a person and the
  pause does not, and the mark is drawn once that clears; the Focus header shows the mark whatever
  the slot shows. A mark, not a state — the session still reads `idle` in every payload, and its pill is drawn
  ***limited · 70%***, the line after the word (*working* while its own subagent or background shell runs), so a paused
  session reads as one a limit holds, whichever limit (§4.2 *Limited by your line*; TD-3207; the Queue's part built by TD-3209, the pill and the team's mark *designed, not built*, TD-3210, TD-3211); its team's header says the gate holds it (§4.5a *team card: limited mark*), and a Queue
  row whose every holder a limit holds reads *limited*, never *stalled* (§4.4 *A row's state*); work that waits on a
  paused session is never a need of the person's (rule 13 *The usage gate's pause is never a need*). **Resume** is the record's
  `resume_prompt` — *resume: carry on from where you paused* — sent once when every window of the
  profile is under its line and no sooner than `RESUME_MIN` (ten minutes) after the pause; the mark
  goes with it. A manager on the profile is paused like any worker (this section's opening
  paragraph), so a team pauses whole — a paused team is a live team, so its card keeps **Wind
  down** and **Stop now** (§4.5a), and a wind-down sent to a paused member is a person's act, lands
  as one and ends it; whether a paused manager should also *declare* is open (TD-099). The run
  window's wrap-up-then-kill is **not** used here: a pause that killed would need a start, and a
  start is a person's act, a schedule's (off by default) or rule 8's where the person set it.
  Interactive sessions are never paused and carry no line: at 100% they show `limited`. The
  reserves are the person's, per account, in the host's `settings.yml` (§5), read on every tick and
  changed by `ao gate` (§4.7) or the Settings page — on a switched host the Tools page's *keep back* field for
  each account of the home's host (§4.2b *The gauge*); the top bar's chip shows the line beside the
  number (§4.5a). A one-day change to a reserve is by hand — the reserve down, and back after the
  reset; an override that expires on its own is rejected for now (TD-101). **A metered profile**
  (§4.2a) has no quota to keep back, so its reserve is an **amount per window**, in money (`{day: "$5", week: "$20"}`) or
  in tokens (`{day: "2M tok"}`), whichever the person writes (money only where the profile has prices of its own, until
  TD-4615), read against the **account's** spend (§4.2a): the amount is the window's **100**, `pct`
  is spend over amount, and the line is 100, the amount itself. The pause is the same pause, sent when the
  account's spend reaches the line, and lifted when the window rolls (`next` is the boundary;
  nothing else moves a spent window back but a price found for tokens that were counted at an estimate, §4.2a, and the resume keeps `RESUME_MIN` as any does — a pause
  that began minutes before the roll resumes ten minutes after it began). At eight tenths of an
  amount the home files one `system` note to the person inbox — *grind-api · day $4.10 of $5* — an
  FYI, uncounted, once per window; the fraction is fixed, not a setting. Where part of the spend had no price the note
  says *about $4.10 of $5* and names the models, or says that the turns named none (§4.2a *What a metered turn costs*; *designed, not built*, TD-4615). A metered profile with no
  reserve has no line and pauses nothing, as a subscription window without one does; the chip
  still shows its spend. Every profile on one account pauses at the same spend of the same bill, the amount
  being the account's as its reserve is (*A reserve is the account's*, TD-1581).
  **Credential lapse**: a launch's pick takes no login whose state is not *signed in* (§4.9d *The logins, in
  order*, TD-2060), read fresh before the pick (§4.2b *A launch's pick reads the logins*, TD-2734), and a
  running session whose login lapses is moved to the next login (§4.9e, TD-2069). Only the send is not
  built — phase 3: running workers get a send when fresh credentials land (tdgrind's `.nudged` marker). **Stall**: `working` with
  nothing new on the screen past `STALL_AFTER` (twenty minutes, one bound for every tool) is flagged `stalled?`
  — built, §4.2 *Liveness cross-check*; sending it one prompt, then wrapping it up, is not built (phase 3). **Exit reap** (Not built — phase 3): a worker whose tool exited sits on a
  sleep; reap it and keep the run log. **Worktree reap**: a closed record's own worktree
  is reaped by its close (§4.1 *A close reaps the worktree*, TD-978), and the rest by the host agent's
  hourly sweep, which removes each registered repo's landed, clean, idle, old worktrees under
  `reap_worktrees.sh`'s five tests (§4.6 *The disk sweep*, its *worktrees* rule, TD-1945). **Stranded-work flag**:
  a session `idle`, `exited`, `stalled?` or `needs-you` with a dirty tree or unpushed commits carries
  the card's dirty / unpushed flag (§4.5 screen 1, its measure TD-080), and one that exited so gets the
  Inbox's *exited with unpushed work* row (TD-069) — the stranded-work audit, continuous. **PAUSE** and
  `on`/`off`/`off --now`: the pause and the resume are the usage gate's sends (*Usage gate*, TD-100), and
  Start, Wind down and the stop time (`ao until`) stand for `on`, `off` and `off --now` (§4.9d *Start
  and Wind down*). Only a PAUSE a person sets by hand is not built — phase 3.
- **Balance: a team over its line takes no new work**: the rule keys on exactly the numbers the
  team card and the Repo page show (§4.4 *Repo facts*), so what trips it is what a person has been
  watching. It is **off until a person sets it**: `teams.<team>.balance` (§5 `settings.yml`; the
  Settings page and `ao team balance`, §4.7), a setting and not a definition, since it is a number a
  person turns without redefining the team (ADR 2026-09-25 §5). Three lines, each optional, any one
  of them enough:
  - **`prs: n`** — the repo has more than `n` open pull requests, counted from the reading's
    `prs.open` as the card counts them: drafts included, whoever opened them;
  - **`oldest: d`** (`12h`, `2d`) — the oldest of those has been open longer than `d`;
  - **`review: true`** — the reader's queue is past its bound: the oldest pull request waiting
    at the team's techlead seat (`prs_waiting.oldest` on the seat's record, §4.9b *The reader*)
    has waited longer than the shortest `review.bound` a live member of the team carries, two
    hours where none carries one.

  **After the cut-over** (§4.9d *When it runs*, TD-1153) the rule is drawn as *Holds new work* and means
  one thing: while the mark stands the home **offers no entry that has no stage record yet** (§4.9c
  *Offer*); an entry already in a stage carries on through its stages, its merge and its questions, and
  audits and built-in seats are not held. The `review` line has no seat to read then and is dropped by
  the cut-over; `prs` and `oldest` are as above, and the team's repo is its `repo` key. Until then the
  rule is as this item says it.

  **Who reads it** is the home's tick, never the manager's round: a session's `ao repo` cannot
  see the reader's queue (§4.7), and nothing mechanical waits on a round (*Keeping a team
  running*). After every repo reading and on every tick for the queue, the home reads the
  lines for each team that has the key, the team's repo being the registry root its live
  members' records name (`repo`) — one, since a team works one repo (§4.9, TD-722), and read off
  the records because the policy, `sessionorc`'s own code, reads no definition. A team with no live member
  is not read, and a mark it carried goes: there is nobody to refuse. **A switched team is the
  exception after the cut-over** (TD-2540): its repo is its `repo` key, the registry root of that name,
  and it is read while it is started, with or without a live session, since what the mark holds back is
  the home's offer (§4.9d *Holds new work*) and a started team waiting for work holds none; a stopped one is
  offered nothing, so it is not read and a mark it carried goes, with nobody told; its `review` line is not
  read, and a `repo` the registry does not list crosses nothing. A team whose live members
  name no registry root has no repo to read, so `prs` and `oldest` cross nothing for it and only
  `review` can mark it (with `repo` empty) — never *cannot be told*, which would keep a mark
  standing for as long as the repo stays out of the registry. A crossing writes **`balance:
  {since, repo, crossed: [{line, value, limit}]}`** on the home's own `host` record under the
  team's name — the record rule 8 designs for `work_waiting`, which is `host.json` in the home,
  `{teams: {<team>: {balance}}}`, kept across a restart so a mark keeps its `since` — served with
  the `repos` reading, each checkout's reading carrying `balance: {<team>: mark}` for the marks
  whose `repo` it is, so a client and a session's `ao repo` read it there, and on the home's `host`
  read as `balance: {<team>: mark}`, every mark, one whose `repo` is empty included, which no
  checkout's reading holds: `ao team list`, `ao team balance`, the page's team card and the
  Settings page's **balance** field read both. The mark goes when no line is crossed. A crossed
  line's `value` and `limit` are open pull requests for `prs` and seconds for `oldest` and
  `review`, so a reader writes both sides alike (*oldest PR 3d, line 2d*); a mark still crossed
  keeps its `since` whatever its numbers do. **A reading that failed crosses nothing and clears
  nothing**: the mark stands as it was, as the chip's reading does.

  **What it does** is one thing: while the mark stands, **a new claim by an unattended member
  of that team is refused** — a record that is `unattended` and no seat; a seat's record is
  never refused, and a manager claims nothing — `ao progress claim TD-NNN` answers *ao-grind is
  over its line: 9 open PRs, the line is 8 (since 14:02). Take nothing new: finish, rebase or
  answer what is open of yours, then end your turn — you are told when the line clears.* The mark
  is read from the `host` record by the member's team, never from a repo's reading, since a
  `review` crossing may name no repo. It is refused in the step that would write it, as a lease
  is, and unlike a lease **`--force` does not pass it**: the line is the person's, and a session
  cannot move it. Not refused: a claim on a reference the claimer already holds (a renewal, its
  branch's derived claim included), a claim on a pull request (a PR number as the reference:
  reading or finishing one is what brings the count down), after the cut-over, a stage's
  session's claim on the one entry its lane names (its entry is already in a stage and carries on through
  it while the home offers the team no new entry, §4.9d *Holds new work*; before the cut-over a member
  whose lane is one entry is refused as any member is), `done`, `dropped` and `restart`, and
  any claim by an interactive session, a person's own included (§9 invariant 5: policies leave
  those alone). **A refused member is not out of work**: `ao progress none` is refused to it while
  the mark stands, in the same words, so a team over its line idles and never winds down on it. A
  refusal, of a claim or of `none`, is kept on the record as **`balance_refused: {at, ref}`**
  (`ref` null for `none`) — only when the member itself asked; a person's `--id` claim on its
  record is refused alike and leaves nothing to ring — so the clearing can ring it; a claim or a
  `none` taken once the mark has gone removes it. While the mark stands the idle nudge and rule 6's
  lane news pass a record carrying it by — an entry left untold is told once the line clears — and
  rule 8 holds a start back with *its repo is over its line* as a fifth bound, reading the lines
  itself against the repos the team's records name, since the mark went with the team's last live
  member. Never a pause, never a wrap-up, never a kill: work in hand goes on, which is what clears
  the line.

  **Who is told**, once per crossing and once when it clears — a mark that comes and goes
  inside ten minutes tells once, not each time: a crossing within ten minutes of the last note
  of either kind is told only once it has stood until those ten minutes are up — by `system`
  note: the team's **manager** (the controller its members share) — a standing one logs the line
  in its round — *14:02 over the line: 9 open PRs, line 8; no new claims until it clears* — and
  does nothing else, since its members are neither crashed nor finished, and a manager on call is
  not filled for it, a `note` being none of rule 3's causes; and the **person**, FYI and
  uncounted. **The techlead is asked by what already asks it**: every pull request in the reader's
  queue is an `ask` on the seat, which the tick fills for a seat whose trigger is `asks` (rule 3),
  so a crossing of `review` needs no second message, and a crossing of `prs` or `oldest` with
  nothing in the queue is not the reader's to cure. What was last told is kept beside the mark,
  **`balance_told: {state, at, since}`** on the same team entry of the `host` record (`over` or
  `clear`, when the last note was sent, the mark's `since`), so a restart of the home tells nothing
  twice; it goes ten minutes after a clearing, and at once when the team has no live member — a
  team that wound down loses its mark with nobody to tell, and neither the manager nor the person
  is sent a clearing. A switched team's mark outlives its sessions (*Who reads it*), so it is told with
  none: the person alone, where no manager is read from its records, and in the words of what the mark does
  after the cut-over — *no new entry is offered to it until it clears; entries in hand go on*, and on the
  clearing *new entries are offered to it again* (TD-2540). A switched team that stops loses its mark as one
  that wound down does, told nothing. The manager is the controller the team's unattended, non-seat members share,
  read from those that control no teammate, each address in the home's form (a node's member's is
  `id@host`); a team a person leads has none, and only the person is told. No team holds
  another (§4.9, TD-722), so this reading is one layer deep: a team in which a member leads members of its
  own tells the controller those bottom members share, which is that member and not the manager
  above it, and where two leads' members share none, only the person. When the mark goes, each
  member whose claim was refused is rung with *the line is clear again: pick as your lane says*,
  within its wake budget, and its `balance_refused` removed — an exited one's is removed with
  nothing sent.

  **What a person sees**: the team card's **over its line** note (§4.5a) and the same words
  in `ao team list` and `ao repo` — on a live team, and after the cut-over on a started switched team with
  or without a live session (TD-2540); the Repo facet's numbers are the evidence, unchanged. **The
  designer's pull requests count**: one waiting on a steer's bound is open, so a team whose
  designer holds several for a night reaches `prs` sooner, and `n` is set with that in mind;
  the default the page offers when the rule is first turned on is `prs: 10`, `oldest: 2d`,
  `review: true`. **A node's member is checked too**: a claim is a report, which its node
  forwards to the home (§4.4a), so the home refuses it against its own mark, and on the clearing
  its note lands in the home's copy of its record, and the home rings it through its node as it
  rings any idle member (§4.4a *The doorbell rings a node's session through its node*, TD-1051). A node cut off from the home refuses every report, so nothing is
  claimed unchecked. **The presets say it**: `grinder` says what a refusal *over its line* means —
  nothing new, finish what is held, end the turn, never `none`, and no branch cut for a new entry
  as a way round; `hunter`, which claims nothing, says the same of its `none`; `auditor` is a
  seat, never refused, and says nothing; and `manager`'s standing brief says such a team is neither crashed nor
  finished, that its part is one log line, and that an idle member on another host is told of the
  clearing with one send.

# What a type checker finds in this code, and what it costs (2026-12-24)

**Status:** a measurement, for TD-3470, over main at a2e2c744a.

**The answer.** basedpyright 1.40.2 at its basic level reports 3,870 errors in `src`. One shared base for the host agent's
partial classes takes that to 1,012, and none of the base's kind is left. One small helper then takes the reports of a value
that is used as if it were never `None` from 509 to 234. Counting every kind of report about `None`, the helper leaves 452.

**How it was run.** A clone, with `pdm sync -G ui -G dev` in it, vendored code left out, Python 3.12 and Linux named in the
config, four threads. Each step below was made by a script in the clone and is no part of this repo.

| step | errors | of a value used as if it were never `None` (`reportOptional*`) |
|---|---|---|
| as it stands | 3,870 | 496 |
| with the shared base | 1,012 | 509 |
| and with every `type: ignore` taken out | 978 | 523 |
| with the shared base and the helper, the ignores left in | 707 | 234 |

- **The shared base.** 2,974 of the errors were on 437 names that one partial class reads and another, or `HostAgent`, holds: 256
  methods and 181 values. With those names in one base, none of the 2,974 was left, and errors the checker could not see before
  appeared in small numbers. Taking the ignores out showed 15 names more.
- **A method can be named there without its signature.** `_walk = TickMixin._walk`, under `TYPE_CHECKING`, gives a caller in
  another class the method's real arguments and result, and a wrong argument is an error there. It was tried on a
  plain, a static and an async method and on a property.
- **The ignores.** `src` has 134 `type: ignore` comments, none read by any tool so far. With the shared base 87 excuse nothing.
- **The helper.** 130 places read a value twice: `x.get("k") if isinstance(x.get("k"), dict) else {}`. The checker cannot know
  that the second read gives what the first did, so the result may be `None` to it, and each later use is an error.
- **What is left of those** is 59 in `agent_mail.py`, 21 in `ui/app.py`, 20 in `agent_tick.py`, 76 in the rest of `sessionorc`
  and 58 in the rest of `shiftlead`. 58 of the mail's are in `_msg`, nearly all because one name, `entry`, is used for two things.

**Every kind of report about `None`**, counted later the same day over the same commit. The `reportOptional*` rules see a value that is *used*
(`x.y`, `x[k]`, `for … in x`). One that is *passed*, *returned*, *assigned* or *compared* where `None` does not fit comes under `reportArgumentType`,
`reportReturnType`, `reportAssignmentType`, `reportOperatorIssue` and a few more, and only the message says so. Two messages give no type at all:
`Expected mapping for dictionary unpack operator`, where each of the nine left is of a value whose type has `None`, and `No overloads for …`,
which nearly always stands beside an argument's error that names it. So an error is counted here when its message holds `None` or is one of
those two. The settings are the design's: no `type: ignore` obeyed, unreachable code an error.

| step | errors | about `None` | of them `reportOptional*` | the others |
|---|---|---|---|---|
| as it stands | 4,008 | 724 | 510 | 3,284 |
| with the shared base | 964 | 755 | 523 | 209 |
| with the shared base and the helper | 659 | 452 | 248 | 207 |

The shared base was made again for this, with `Any` for the few values that say no type, so its 964 is a little under the 978 above, which also
leaves out the seven unreachable places. The 452 are 66 in `agent_mail.py`, 76 in the other `agent*.py` modules but `agent_tick.py`, 32 in `agent_tick.py`, 89 in the
rest of `sessionorc`, 37 in `ui/app.py`, 46 in the rest of `ui` and 106 in the rest of `shiftlead`, on 362 lines. 37 of them are the two
messages that give no type, and in 34 more `None` is only in the type that was wanted, or inside a larger one.

**A sample of 22 `None` reports and 16 others** was read with only the few lines above each. None was plainly a fault: most are the double
read, one name used twice, or a value set under one condition and used under another that means the same.

**`tests`** would add 5,890 more reports in 826 files, 2,419 of them a test's stand-in passed as the real thing and 2,518 a
value that may be `None`.

**The time**, on a machine of 24 cores with a load of about 50: 67 to 87 s for `src`, about 175 s of processor time.
Side by side later, at a load of about 40, over the code as it stands: 69 s with four threads and 140 s with
one, the same errors from both. agent-cadence's trial had 32 s with four at a load of 23, and 105 s with one. `tests` alone took 113 s with six threads. A full precheck here takes
13.3 minutes at the median and 20.1 at the 90th percentile (`suite_slot.py usage`, 115 runs). mypy 2.5.0 took 39 s of processor time and
reported 4,351.

**What the tool's exit says**, run with `--baselinemode=lock`, no `--outputjson` and no `--threads`: 0 when the errors are the recorded ones, moved
lines included where they keep their order and indentation (below); 1 on a new one; 3 when a recorded one is gone, or the config holds a name it does not know. In `auto` it
takes the gone ones out of the record and never adds one, and writes nothing while a new error stands. `--writebaseline` records
what stands, and exits 1 the time it does. An error cured and another of the same rule at the same columns of the same file
passes as the recorded one. A file that was renamed or split loses its record, since the
record is by file.

**Code that moves inside its file** may lose its record too, since a file's errors are matched in their order, by rule and columns. Tried with four threads and `auto` on a copy: lines that shift down pass, and so does
a function moved past code with no recorded error, or past one whose error is of the same rule at the same columns. A function moved past one whose error is of the same rule at other columns gives one new error, and so
does a line that goes to another indentation as part of a function becomes one of its own. The copy is left as it was, so shrinking cannot cure it; `--writebaseline` then records the same count for each rule, and the next run passes.
On the whole of `src` with the design's settings (4,008 errors recorded), moving `edit_members` above `pool_member_name` in `shiftlead/org.py` did the same.

**With `--threads 4` the exit says less**: with a recorded error gone, `lock` prints *baselined errors changed* and exits 0.
A new error still exits 1. So a gone error is found by comparing the record, tried with four threads, with `CI` set and unset: `auto` run on a
copy left the copy byte for byte the same when nothing changed or lines moved, and changed it each time an error was cured.
Over the whole of `src`, the unchanged tree left it the same and one cured error changed it.
A warning exits 0 unless the config sets `failOnWarnings`: then a new one exits 1, with threads and without, and `--writebaseline` records one as it does an
error, after which it passes. `src` has none. A setting the tool does not know is said on stderr, and `auto` with threads exits 0. `--baselinefile` does nothing where the config has a `baselineFile`: the
run then writes the config's, so the copy is not used.

**What is read.** A file given by name is checked though `include` leaves it out; one that `exclude` names is not, a folder's or a single file's.

**What a comment can silence**, tried on a wrong argument in a small file. By default a `# type: ignore[...]` passes it whatever the
brackets name, and one on the first line passes the whole file; with `enableTypeIgnoreComments` false neither does. A
`# pyright: ignore` with no rule, or with another rule than the error's, fails. `# pyright: reportArgumentType=false` passes that rule in
the whole file, whatever the config says, from any line of its own, and so do `#pyright:` and `#   pyright:   ` before the same words. One after code on its line is an error, and
`# basedpyright:` and a capital letter are not obeyed. `# pyright: ignore[<the rule>]` is obeyed after other words and a second `#` too.

**What else can silence**, each tried on the same wrong argument. `@typing.no_type_check` on a function passes its whole body, under another name too; on a class it does not. The checker reads
nothing under `if not TYPE_CHECKING:` or in the `else` of `if TYPE_CHECKING:`, and a name `TYPE_CHECKING` the file sets itself counts as the real one. It reads nothing either in a branch for another platform or Python
version, after a call that never returns, under `if False:`, or behind an `isinstance` the types say cannot fail; `reportUnreachable` makes an error of each of these last, and of none under a plain `TYPE_CHECKING`.
Read off its module (`if not typing.TYPE_CHECKING:`, the `else` of `if typing.TYPE_CHECKING:`, `t.TYPE_CHECKING` under `import typing as t`) the name counts as the real one too. As a statement `reportUnreachable` tells of it;
`f("x") if not typing.TYPE_CHECKING else 0` and `t.TYPE_CHECKING or f("x")` pass with nothing said. Renamed at its import (`TYPE_CHECKING as TC`), the name is not taken for the real one, and the wrong argument is reported.
Over the whole of `src` that rule reports seven places, and it sees statements alone (below). `src` has no `no_type_check` and no `# pyright:` comment, and both its uses of `TYPE_CHECKING` are an `if` with no `else`.

**Inside an expression** the checker skips a part it takes as never reached, and `reportUnreachable` does not say so: an arm of a conditional expression, the right side of `and` or `or`, what a comprehension's `if` lets through, and an
`assert`'s message. Each form below was tried in a function of its own, on a wrong argument, with the design's settings.

| the test | what tells of it |
|---|---|
| `isinstance(v, int)`, `issubclass(c, int)`, with a type that says so | `reportUnnecessaryIsInstance` |
| `v is None`, `v is not None`, `n == 5 and n == 6`, a function used as a truth value | `reportUnnecessaryComparison` |
| `sys.platform`, `sys.version_info` or `os.name` compared (`import sys as system` too; `from sys import platform` is read), `TYPE_CHECKING`, a constant, a tuple, list or dict written out, and any of these under `not`, `and`, `or` | no setting |
| a `Literal` of one word, all of an enum's members, all kinds of a tagged `TypedDict`, an object that is never false, `callable`, `type(o) is O`, a call that never returns on the left, an `assert` the types say holds | no setting |

**How many there are in `src`**, over 6a01d4629, without the shared base. The two rules report 202 places in 58 files: 159 of `isinstance` and 43 of a comparison, 38 of those with `None`, many of them a task or a time
that one partial class sets and another tests, whose type the shared base will say. Then every part that could be skipped was marked, in a copy, with a numbered `reveal_type`, and the numbers that did not come back were listed: 8 of 37,517, all of them the
`else` of an `isinstance` that the first rule reports. The same marking found every silent form of the table in the small files. A reading of the syntax for the third row's tests found none in `src`. The marked copy took 50 s to check, beside 47 s for `src` itself.

**The install** is 275 MB, 202 of them its own copy of Node.

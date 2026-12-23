# What reading source costs the sessions (2026-12-23)

**Status:** a measurement, for TD-3441. It decides nothing by itself; TD-3442 repeats it once the two largest Python
files are divided.

**The answer.** Source files are about **9% of what sessions read** and 8% of what they cost. The five largest files
are 26% of the source's lines and about 30% of that reading, so about 3% of all input. They are read in proportion to
their size, no more. Halving what is read of those five would save about 1.4% of input.

**What was read.** Every flow session of this repo on this machine whose transcript was written in the 14 days to
2026-12-23, subagents counted as sessions of their own: 2,296 transcripts of three or more model calls, 5.6 billion
input tokens.

| sessions | n | source, share of input | source, share of cost | tests, share of input |
|---|---|---|---|---|
| build | 735 | 10.7% | 9.1% | 2.8% |
| design | 167 | 7.6% | 7.6% | 0.4% |
| first read | 152 | 9.8% | 10.7% | 0.1% |
| second read | 76 | 4.8% | 6.1% | 0.1% |
| fact-check | 73 | 8.9% | 10.3% | 0.2% |
| review | 738 | 4.7% | 5.7% | 0.7% |
| protected read | 254 | 5.0% | 6.1% | 0.8% |
| audit | 101 | 5.0% | 5.5% | 1.3% |
| all | 2,296 | 8.9% | 8.0% | 1.9% |

The files read most, as a share of all source reading: `ui/static/app.js` 11.8%, `ui/app.py` 9.1%, `agent_tick.py`
4.4%, `ui/inbox.py` 3.5%, `agent.py` 2.6%.

The five largest files, by lines, are `app.js` (13,935), `agent_tick.py` (10,576), `ui/app.py` (9,330), `cli.py` (8,612)
and `agent.py` (6,664). Together they are 30.1% of all source reading and 2.7% of all input.

**How it is counted.** The result of a Read of a file under `src/`, or of a shell command that prints files and names
one, is that file's, four characters to a token. It counts once for each later model call that carries it, up to the
session's next compaction or its end. Input is the three input counts of each call's usage. Cost weighs a token read
from cache at 0.1, one written to cache at 2, plain input at 1 and output at 5.

**What it cannot say.** Four characters to a token is a guess, and code often takes more tokens than that, so the
shares may be low by a fifth. A command that reads a file without naming it is missed, and one that names several has
its output split evenly between them.

**The size of the code, the same day**, at `ac0125518`, vendored code left out, against 30 days before:

| | 30 days before | 2026-12-23 | added | removed |
|---|---|---|---|---|
| source lines | 133,777 | 189,155 | 61,968 | 6,590 |
| test lines | 180,205 | 282,346 | 105,110 | 2,969 |

Added and removed compare the two ends. Files new in the 30 days hold 22,638 of the 55,378 net source lines. 583
merges touched the source: `ui/app.py` 116 of them, `cli.py` 108, `agent.py` 103, `agent_tick.py` 92 and `app.js` 81.

**The script** is [`reading_share.py`](2026-12-23-what-reading-source-costs/reading_share.py), run by hand with no
arguments on the machine that holds the transcripts. It prints the table's three share columns, the
fifteen files read most, each with its share of source reading and of all input, and the same shares for the five
largest files of the checkout it is in; no rule calls it. The window is the 14 days before the run, so a later run's
figures differ a little: one later the same day found 2,323 transcripts, every source share within 0.2 of a point of
the table's, every tests share the same, and the five largest files at 30.5% of all source reading.

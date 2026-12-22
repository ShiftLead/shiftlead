# Design synopses

One file per design, `TD-<design>.md`, written for the person: what the design does, from a high level, so they
can judge it without its minutiae (design §4.9c *The designer writes the synopsis*, §4.5 screen 6 *A design links
its synopsis*). The design text, its review record and an end-of-rounds item's detail are written for a reviewer;
this page is not. A design's Queue card and every item about it link it.

**Who writes it, and when.** Every design PR writes it: the first round's PR makes it, and each later round's PR,
a bought round's or a `Hold` revision's among them, rewrites it whole, in the present tense, so it says what the
design says at that PR's head. It is written last, after the round's fixes, and the closing fact-check reads it
with the rest of the diff: it says nothing the design does not, and leaves out none of the design's choices the
person would weigh.

## The shape

- A heading `# TD-<n>: <the entry's title>`, the title with its backticks dropped.
- Then five sections, in this order, each a few sentences or short bullets:
  - `## What it does`
  - `## The key choices, and why`
  - `## What it rules out`
  - `## What it assumes`
  - `## What you will see`
- At most 40 non-blank lines as committed, headings counted, each line wrapped at 120 columns, so it reads on one
  screen.

## What it assumes

Only what the designer took as true without being told it or able to check it, and that would change the design if
it were wrong. One bullet each: the assumption, and what changes if it is wrong. About five at most, inside the
40 lines. With none, the section says so in one line.

It does not hold what the designer could have looked up, nor a choice already under *The key choices, and why*.
Every design writes it, not only one that asks for the person's approval. A review of the design pull request names
an assumption the design makes and the section leaves out, and a bullet that is filler.

## The writing rule

A synopsis is a message to the person (design §4.10 *How a message to a person is written*), read cold:

- plain words;
- no finding id (F12), no function, file, path or line reference, no backticks;
- a ledger id (TD-1476) only where it names other work the person knows by it.

The level, in Paul's words for TD-1476: *each pool member is a separate record, so the design stays simple;
members show on the team as seats; later members carry a backup indicator; pools only on question seats, the
techlead's is a later design.*

`tests/test_synopses.py` holds every synopsis here to the shape and to the rule's checkable part: the heading's
`# TD-<n>: ` prefix (the title after it is not compared, so a retitled entry never turns it red), the five
sections in order, something written under *What it assumes*, the length and width, and no `F<n>`, backtick, `.py`, or `:<digits>` after a word holding a
`/` or ending in a file extension. A file named for an id the ledger does not hold, open or archived, fails.

A synopsis written before *What it assumes* was added may leave it out: the files named in
`tests/synopses_without_assumptions.txt`, those merged or in an open design pull request on 2026-12-22. A new
synopsis is never added to that list.

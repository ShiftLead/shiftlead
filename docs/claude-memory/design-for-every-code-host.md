---
name: design-for-every-code-host
description: "Nothing we design may work on GitHub alone: GitLab is the minimum, and Bitbucket and other common code hosts are considered in every design"
metadata:
  type: feedback
---

A design or build that touches a repo's code host (links, pull requests, checks, scanning, settings) works
on GitHub and GitLab at least, by the user's own configuration, and its design says what Bitbucket and other
common hosts get. A host with no support yet gets plain text or a clear *not checked*, never a wrong link or a
silent pass.

**Why:** Paul, 2026-12-23, on TD-2418: *"not everyone will be on github"*; and again the same day on
agent-cadence's TD-327: *"lets make sure we are not limiting our functionality to github. At a minimum gitlab
should also be supported, with design consideration for other common code repos e.g. bitbucket"*. TD-2418's
design linked GitHub and GitLab only, guessed from the repo's address; TD-327's checked GitHub alone and printed one
line on GitLab. He had to say it twice.

**How to apply:** before a design's first review, ask of each step *what does this do on GitLab, and on a host we
do not know?* Read the host from the repo's setting where there is one, not from a `github.com` in the code. A plan
or tier difference is stated, with what that host offers instead. Links are TD-3785's.
See [[design-goals-effective-non-intrusive]].

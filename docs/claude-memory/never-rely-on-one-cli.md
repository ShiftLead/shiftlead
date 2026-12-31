---
name: never-rely-on-one-cli
description: What we build may not depend on what one coding CLI happens to do; Grok, Gemini, Codex or another may run in its place
metadata:
  type: feedback
---

Paul, 2026-12-31, on agent-cadence's TD-507, where skipping a build was advised because Claude Code cleans up its own worktree locks: *"We cannot rely on claude code functionality - we could be using grok, gemini, codex, other down the road. We do need to make sure we do not break because of the individual functionality of a cli."*

**Why:** the tools under us change, and a team may run on another one. A behaviour of one CLI is not ours to count on.

**How to apply:** "the CLI already does it" is no reason to leave a thing out, unless every CLI we support does it or nothing breaks where one does not. Prefer a way that works for any tool (git, a process, a file of our own). Where a tool's own behaviour gets in the way, make sure we still work with it, and with a tool that lacks it. In a design or a recommendation, say what happens under each other tool. See [[design-for-every-code-host]], the same rule for code hosts, and [[prefer-standard-practice-before-custom-design]].

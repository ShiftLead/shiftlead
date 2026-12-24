---
name: localhost-sign-in-callback-by-hand
description: "A CLI sign-in that ends on `localhost refused to connect` in Paul's browser: the browser is on another machine, so he carries the address over with curl on kmaster"
metadata:
  type: reference
---

Paul's browser is not on kmaster. A tool whose sign-in ends on a `http://localhost:<port>/…` page (Codex, port 1455, 2026-12-22) shows him *localhost refused to connect* though the sign-in worked: the listener is on kmaster. While the tool still waits, he copies that whole address from the browser and, in his own shell on kmaster, runs `read -r U; curl -s "$U"`, pasting it at the prompt. The sign-in then completes.

**Why:** the address holds a one-time login code, so it is never pasted into a chat, and `read` keeps it out of the shell history.

**How to apply:** say this before he starts such a sign-in, or offer the tool's device-code sign-in where it has one. Related: [[bang-commands-run-as-this-session]].

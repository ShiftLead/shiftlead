---
name: long-pastes-break-in-pauls-terminal
description: A long line or an indented block Paul pastes into a terminal can arrive split, with spaces or indents lost — give a script file and one short command
metadata:
  type: feedback
---

On 2026-12-27 two heredocs from a reply, pasted by Paul on kmaster, arrived changed: an `authorized_keys` line was split in two at a
wrap and lost the space after `ssh-ed25519`, and a YAML block for `hosts.yml` lost its indent. Neither command failed. The link
stayed down, and `ao doctor nodes` simply did not list the new node.

**Why:** the damage is silent, and the files where it matters most (keys, YAML) depend on exact spaces and line ends.

**How to apply:** for anything longer than about one line of a terminal, or where indents matter, write a script on the machine, dry-run
it on copies, and give Paul one short command (`bash ~/name.sh`). Have it print what it wrote. After any paste into a config file, read the
file back before diagnosing anything else. See [[bang-commands-run-as-this-session]].

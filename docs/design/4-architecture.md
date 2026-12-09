## 4. Architecture

```
laptop browser ──https──▶ shiftlead UI (one process on the home, `shiftlead[ui]`; a pty per open
                              │  terminal: `tmux attach` ↔ xterm.js websocket; `docker exec` into a container node, §4.6)
                              ▼  Unix socket
                        home host agent (kmaster, §4.4a): the org's graph, mail, settings
                          ├─ tmux server (a system unit, User= the person: outlives the host agent and the user manager, §4.1)
                          ├─ state dir  ~/.shiftlead/sessions/<id>.json  ◀── the host agent writes, from hook events on its socket
                          ├─ run logs   ~/.shiftlead/runs/<session>-<created>.log  ◀── tmux pipe-pane, continuous
                          ├─ policies   (§6: the tick — stop time, usage gate, seats, restarts, promote)
                          └─ repos from ~/.shiftlead/repos.txt (+ agent-cadence's repos.txt, imported; §5)
                              ▲ the node→home link (ssh, or a per-node socket)
              ┌───────────────┴───────────────┐
        node host agent                  node host agent
        (a container on kmaster)         (laptop, vps … — a machine node, not yet in use)
          each with its own tmux server, state dir, run logs and stopping policies (§4.4a)
```



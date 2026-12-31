# TD-2925: ao doctor's route line asks the ports the installed UI unit names

Archives TD-2925.

`ao doctor`'s **route** line called `connect.route_line` with no ports, so it always asked the default route port (8766). On an install made with `ao service install --route-port N` it asked the wrong port and would report a lacking route that was there.

- `service.unit_ports()` reads `--port` and `--route-port` from the installed `shiftlead-ui` unit's `ExecStart`, each its default where the unit is absent or names none.
- `cmd_doctor` passes those ports to the route line.
- With `--route-port 0` there is no route listener to ask, so the line now reads *lacking: route — the UI runs no route listener*.
- §4.5b (*The ports are the defaults*) and §4.7 (**route**) now say this, and `docs/history/TD-2925.md` records the dated change.
- `ao connect` is unchanged: it still takes its own `--route-port`.

Tests: `test_service.py` covers the unit reader with no unit, an unnamed port, named ports and `=` forms, and 0. `test_connect.py` checks that the route line asks the port it is given and asks nothing at 0. `test_cli_doctor.py` checks that `ao doctor route` passes the unit's ports.

No page changed, so there is no UI check.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

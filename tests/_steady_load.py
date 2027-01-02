"""A browser script's load that a change of the machine's network cut off is made again (TD-3890, TD-3947).

Chromium ends the loads then under way in ``net::ERR_NETWORK_CHANGED``, the test's own server on 127.0.0.1
included: a page then fails to load, or loads with no ``app.js``. ``STEADY`` goes before a script's source, which
calls ``steady(pg)`` on each page; only that error is loaded again, twice at most. A load it cuts off can also be
said to be *interrupted by another navigation* to ``chrome-error://``, the browser's page for a load that failed
(TD-4929): that is loaded again too."""

STEADY = r"""
def steady(pg):
    cut, goto = [], pg.goto
    pg.on("requestfailed", lambda r: cut.append(r.url) if r.failure == "net::ERR_NETWORK_CHANGED" else None)

    def again(url, **kw):
        for left in (2, 1, 0):
            cut.clear()
            try:
                got = goto(url, **kw)
            except Exception as e:
                failed = cut or "net::ERR_NETWORK_CHANGED" in str(e) or "chrome-error://chromewebdata" in str(e)
                if not left or not failed:
                    raise
                continue
            if not cut or not left:
                return got

    pg.goto = again
"""

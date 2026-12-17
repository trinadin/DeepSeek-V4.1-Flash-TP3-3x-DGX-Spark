"""Front-door admission: hold a new generation request while the node has no room.

Why: on a unified-memory node carrying a large model and the API server, a burst of
cold long-context requests can raise the API server's and engine's working set faster
than memory is returned. The likely outcome without a gate is that the kernel kills
the model. This middleware turns that burst into bounded waits instead.

What: an ASGI middleware on the generation endpoints. When a request arrives it reads
MemAvailable from /proc/meminfo. If the reading is below DS41_ADMIT_FLOOR_MIB, the
request is held in short sleeps until room appears, or until DS41_ADMIT_MAX_WAIT_S
elapses, and then it proceeds. A held request is never refused. /health, /metrics and
paths outside the generation endpoints are never held. An unreadable /proc/meminfo
leaves the request unheld (fail-open).

The signal is a coarse low-water reading, not the recipe's Normal-zone
true-headroom measure; the boot probe uses a separate reclaimable-memory
formula.
The middleware uses it only to decide whether to delay entry into the process that is
about to allocate for the request (see docs/KNOWN-ISSUES.md).

Switch: the shipped profile sets DS41_ADMIT=1; 0 disables it. The kit's own fallback
when the variable is absent is off.
DS41_ADMIT_FLOOR_MIB=1200, DS41_ADMIT_MAX_WAIT_S=180, DS41_ADMIT_POLL_MS=250.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

ENABLED = os.environ.get("DS41_ADMIT", "0") not in ("0", "false", "no", "")
FLOOR_MIB = float(os.environ.get("DS41_ADMIT_FLOOR_MIB", "1200"))
MAX_WAIT_S = float(os.environ.get("DS41_ADMIT_MAX_WAIT_S", "180"))
POLL_S = float(os.environ.get("DS41_ADMIT_POLL_MS", "250")) / 1000.0
PATHS = ("/v1/chat/completions", "/v1/completions", "/v1/responses")
_log_last = 0.0


def _log(msg: str) -> None:
    print(f"[ds41admit] {msg}", file=sys.stderr, flush=True)


def _avail_mib() -> float:
    try:
        with open("/proc/meminfo", "rb") as f:
            for line in f:
                if line.startswith(b"MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:
        return -1.0
    return -1.0


async def _wait_for_room() -> float:
    """Return the seconds held (0 when there was room). Never raises.

    Uses await asyncio.sleep, never time.sleep: this runs on the API server's event
    loop, and a blocking sleep would freeze every other chat, /health and the metrics
    endpoint for the whole hold. A bounded, non-blocking hold is essential; the
    golden test keeps /health responsive during a hold to catch a regression.
    """
    global _log_last
    t0 = time.monotonic()
    avail = _avail_mib()
    if avail < 0 or avail >= FLOOR_MIB:
        return 0.0
    while (time.monotonic() - t0) < MAX_WAIT_S:
        await asyncio.sleep(POLL_S)
        avail = _avail_mib()
        if avail < 0 or avail >= FLOOR_MIB:
            break
    held = time.monotonic() - t0
    now = time.monotonic()
    if held >= 1.0 and (now - _log_last) > 5.0:  # global 5 s throttle, not per request
        _log_last = now
        _log(f"held a request {held * 1000:.0f} ms (avail {avail:.0f} MiB, floor {FLOOR_MIB:.0f})")
    return held


class AdmitMiddleware:
    """Pure ASGI: no request body is read, no response is touched.

    It is either added with `app.add_middleware` or, when the app's middleware stack
    has already been built (Starlette then refuses), used as a wrapper around the app.
    Attribute access is delegated in the wrapper case, so the server still sees the
    FastAPI object it expects.
    """

    def __init__(self, app):
        self.app = app

    def __getattr__(self, name):
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not ENABLED:
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if not any(path.startswith(p) for p in PATHS):
            return await self.app(scope, receive, send)
        held = await _wait_for_room()
        if held > 0:
            # tell the client's own accounting that the delay was ours, not the engine's
            scope.setdefault("state", {})["ds41_admit_held_ms"] = round(held * 1000)
        return await self.app(scope, receive, send)


def install(app):
    """Return the ASGI callable the server should serve. Never raises.

    The first form is a real middleware (cheapest, inside the stack). Starlette
    refuses `add_middleware` once the stack is built, so the fallback wraps the app.
    The log line says which form is in force and names the pid that runs it.
    """
    if not ENABLED:
        # one canonical line either way, so a gate never has to guess which state it is in
        _log(f"disarmed (DS41_ADMIT=0, pid {os.getpid()})")
        return app
    via, out = None, app
    try:
        app.add_middleware(AdmitMiddleware)
        via = "middleware"
    except Exception as exc:  # noqa: BLE001
        try:
            out = AdmitMiddleware(app)
            via = f"wrapper ({type(exc).__name__})"
        except Exception as exc2:  # noqa: BLE001
            _log(f"install FAILED: {type(exc2).__name__}: {exc2}")
            return app
    # ONE canonical line, printed by the process that calls install(): the serving
    # process when build_app runs there, and also the shape-check process when it
    # calls build_app. The wrapper's marker check reads this line and requires pid 1.
    _log(f"armed via {via} (floor {FLOOR_MIB:.0f} MiB, max wait {MAX_WAIT_S:.0f} s, pid {os.getpid()})")
    return out

#!/usr/bin/env python3
"""Prove ds41admit holds a request while room is short, and costs nothing when it is not.

The properties that matter, each one a case that can fail:
  1  install() adds the middleware to a real FastAPI app;
  2  with no room, a generation request waits (the app sees it arrive late);
  3  with room, the same request is not delayed;
  4  /health and /metrics are never delayed, even with no room;
  5  an unreadable /proc delays nothing and raises nothing (fail-open);
  6  the wait is bounded by MAX_WAIT_S (a node that may run out of memory is still
     better than one that refuses work);
  7  while a request is held, /health is still answered on time: the hold must not
     block the event loop.
"""
from __future__ import annotations

import asyncio
import os
import sys
import time

import ds41admit_boot as A

fail = 0


def say(ok: bool, what: str) -> None:
    global fail
    print(f"golden: {'PASS' if ok else 'FAIL'} {what}")
    if not ok:
        fail = 1


async def run(mw, path: str, arrived: list) -> float:
    """Send one request through the middleware; return seconds until the app saw it."""
    scope = {"type": "http", "path": path, "state": {}}
    t0 = time.monotonic()
    await mw(scope, receive=None, send=None)
    return (arrived[-1] - t0) if arrived else 0.0


async def health_during_a_hold(mw, floor_avail, delay_s: float) -> tuple[float, float]:
    """Hold one request, then time a short sleep on the same event loop.

    The sleep stands in for /health: if the hold blocked the loop's thread (time.sleep
    instead of await asyncio.sleep), the sleep could not finish until the hold ended.
    """
    A.FLOOR_MIB = 10_000_000.0        # nothing is ever "room" -> the request is held
    A.MAX_WAIT_S = delay_s
    A.POLL_S = 0.05
    A._avail_mib = lambda: floor_avail  # type: ignore[assignment]

    async def app(scope, receive, send):
        return None

    mw.app = app
    held_task = asyncio.create_task(mw({"type": "http", "path": "/v1/chat/completions", "state": {}}, None, None))
    t0 = time.monotonic()
    await asyncio.sleep(0.3)          # stands in for the /health handler running now
    slept = time.monotonic() - t0
    await held_task
    return delay_s, slept


def main() -> int:
    A.ENABLED = True
    arrived: list[float] = []

    async def noop_app(scope, receive, send):
        arrived.append(time.monotonic())

    mw = A.AdmitMiddleware(app=noop_app)

    # 1: install on a real FastAPI app
    try:
        from fastapi import FastAPI

        app = FastAPI()
        ok = A.install(app)
        say(ok and any(m.cls is A.AdmitMiddleware for m in app.user_middleware),
            "install() adds the middleware to a FastAPI app")
    except ImportError:
        print("golden: WARN fastapi is absent in this interpreter (desk run); "
              "the in-container boot runs this strict")
    except Exception as exc:  # noqa: BLE001
        say(False, f"install() on FastAPI ({exc!r})")

    # 2: thin node -> waits. The reading is injected: this case tests the decision,
    # not /proc (case 5 is the /proc failure).
    orig_avail = A._avail_mib
    A._avail_mib = lambda: 100.0
    A.FLOOR_MIB = 1200
    A.MAX_WAIT_S = 0.6
    A.POLL_S = 0.05
    late = asyncio.run(run(mw, "/v1/chat/completions", arrived))
    say(late >= 0.5, f"a generation request waits while room is short ({late:.2f} s)")

    # 6: bounded
    say(late <= 1.5, f"the wait is bounded by MAX_WAIT_S ({late:.2f} s <= 1.5)")

    # 3: room -> no delay
    A._avail_mib = lambda: 5000.0
    A.FLOOR_MIB = 1200
    quick = asyncio.run(run(mw, "/v1/chat/completions", arrived))
    say(quick < 0.2, f"with room the request is not delayed ({quick:.3f} s)")

    # 4: other paths are never delayed
    A._avail_mib = lambda: 100.0
    A.FLOOR_MIB = 1200
    A.MAX_WAIT_S = 0.3
    health = asyncio.run(run(mw, "/health", arrived))
    metrics = asyncio.run(run(mw, "/metrics", arrived))
    say(health < 0.1 and metrics < 0.1,
        f"/health and /metrics pass through while room is short ({health:.3f} s, {metrics:.3f} s)")

    # 5: fail-open on an unreadable /proc
    A._avail_mib = lambda: -1.0
    A.FLOOR_MIB = 1200
    try:
        blind = asyncio.run(run(mw, "/v1/chat/completions", arrived))
        say(blind < 0.2, f"an unreadable /proc delays nothing ({blind:.3f} s)")
    finally:
        A._avail_mib = orig_avail

    # 7 — /health must be answered DURING a hold, not after it
    held_s, health_s = asyncio.run(health_during_a_hold(A.AdmitMiddleware(None), 100.0, 1.2))
    say(health_s < 0.6,
        f"the loop stays responsive DURING a hold (a 0.30 s sleep took {health_s:.2f} s while "
        f"a {held_s:.1f} s hold ran; blocking would make it the whole hold)")

    print("golden: PASS" if fail == 0 else "golden: FAIL")
    return fail


if __name__ == "__main__":
    raise SystemExit(main())

"""Return the API server's freed pages to the kernel while it is idle.

Why: on a unified-memory box the process that grows is the API server. Each long chat
makes it build a tokenizer working set of several vectors per token; when the answer is
done those pages are freed, but glibc keeps them, and nothing hands them back until the
process exits. A day of long conversations therefore ratchets the front end by a GiB or
more against a margin of a few hundred MiB — and the out-of-memory killer takes the front
end, not the engine.

What it does: in the API server process only (pid 1 in the container), when the engine
has reported zero running requests for a few polls, call malloc_trim(0) once, measure the
RSS before and after, and write ONE line to stderr when the trim returned something. While
traffic flows it does nothing: no lock, no allocation, no request-path change. An optional
forced path trims at most every DS41_TRIM_FORCE_S seconds while at most
DS41_TRIM_FORCE_MAX_RUNNING requests are in flight, for a lane that never rests long
enough to hit the idle trigger.

Switch: DS41_TRIM=0 disables it. It is inert on an allocator without malloc_trim
(jemalloc, mimalloc): it polls and says nothing.

Cost, measured on a serving lane: a trim that returns ~100 MiB holds the allocator for
~6-21 ms (roughly 65-220 us per MiB returned). At idle that is free by construction;
beside traffic it is one decode step, at most once per forced interval.
"""
from __future__ import annotations

import ctypes
import os
import sys
import threading
import time

ENABLED = os.environ.get("DS41_TRIM", "1") not in ("0", "false", "no")
PID = os.environ.get("DS41_TRIM_PID", "1")
POLL_S = float(os.environ.get("DS41_TRIM_POLL_S", "10"))
IDLE_POLLS = int(os.environ.get("DS41_TRIM_IDLE_POLLS", "3"))
FORCE_S = float(os.environ.get("DS41_TRIM_FORCE_S", "0"))
FORCE_MAX_RUNNING = int(os.environ.get("DS41_TRIM_FORCE_MAX_RUNNING", "2"))
LOG_MIN_MIB = float(os.environ.get("DS41_TRIM_LOG_MIN_MIB", "8"))
FORCE_LOG_MIN_MIB = float(os.environ.get("DS41_TRIM_FORCE_LOG_MIN_MIB", "1"))
NO_METRIC = os.environ.get("DS41_TRIM_TEST_NO_METRIC") == "1"


def _rss_mib() -> float:
    """RSS from /proc/self/statm: no allocation, no import."""
    try:
        with open("/proc/self/statm", "rb") as f:
            pages = int(f.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except Exception:
        try:
            import resource

            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024)
        except Exception:
            return -1.0


def _running() -> int | None:
    """The engine's running-request count, read in-process from the metrics registry."""
    if NO_METRIC:
        return None
    try:
        from prometheus_client import REGISTRY

        total = 0.0
        seen = False
        for metric in REGISTRY.collect():
            for sample in metric.samples:
                if sample.name == "vllm:num_requests_running":
                    total += float(sample.value)
                    seen = True
        return int(total) if seen else None
    except Exception:
        return None


def _trim() -> tuple[float, float]:
    """malloc_trim(0) -> (MiB returned, milliseconds the lock was held)."""
    try:
        libc = ctypes.CDLL(None)
        trim = libc.malloc_trim
    except (AttributeError, OSError):
        return -1.0, 0.0
    trim.argtypes = [ctypes.c_size_t]
    trim.restype = ctypes.c_int
    before = _rss_mib()
    t0 = time.perf_counter()
    trim(0)
    ms = (time.perf_counter() - t0) * 1000.0
    after = _rss_mib()
    return before - after, ms


def _loop() -> None:
    """One thread, one job: trim when the engine is quiet, and never die of a bug."""
    quiet = 0
    last_log = 0.0
    blind = 0
    last_trim = time.time()
    while True:
        try:
            time.sleep(POLL_S)
            running = _running()
            if running is None:
                blind += 1
                if blind < 6 or time.time() - last_log <= 60:
                    continue
                running = 0
            if running > 0:
                quiet = 0
                blind = 0
                if FORCE_S > 0 and running <= FORCE_MAX_RUNNING and time.time() - last_trim >= FORCE_S:
                    freed, ms = _trim()
                    last_trim = time.time()
                    if freed >= FORCE_LOG_MIN_MIB:
                        print(
                            f"[ds41trim] forced after {FORCE_S:.0f}s beside traffic "
                            f"({running} running): malloc_trim returned {freed:.1f} MiB in "
                            f"{ms:.2f} ms (rss now {_rss_mib():.1f} MiB)",
                            file=sys.stderr, flush=True,
                        )
                continue
            quiet += 1
            if quiet < IDLE_POLLS:
                continue
            quiet = 0
            blind = 0
            freed, ms = _trim()
            last_trim = time.time()
            now = time.time()
            if freed >= LOG_MIN_MIB and now - last_log > 60:
                last_log = now
                print(
                    f"[ds41trim] idle {IDLE_POLLS * POLL_S:.0f}s: malloc_trim returned "
                    f"{freed:.1f} MiB in {ms:.2f} ms (rss now {_rss_mib():.1f} MiB)",
                    file=sys.stderr, flush=True,
                )
        except Exception:
            import traceback

            print("[ds41trim] LOOP ERROR (the trim thread continues):", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
            time.sleep(max(POLL_S, 5.0))


def _start() -> None:
    if not ENABLED:
        return
    if str(os.getpid()) != PID:
        return
    threading.Thread(target=_loop, name="ds41trim", daemon=True).start()


_start()

"""Memory layer for the reference serving stack: front-door admission and front-end trim.

Two small protections run only in PID 1 of each container (admission on the API server; trim also in the worker containers' PID 1):

* Admission holds a new generation request while MemAvailable is below the floor. It
  also reserves memory for requests already in flight, in proportion to each request's
  content length, so simultaneous large requests queue instead of relying on the
  arrival-time reading alone. The queue is FIFO and waits in short async sleeps; if
  the bounded wait expires it answers a JSON 503 (Retry-After 5) and takes no
  reservation. /health, /metrics and the model list always pass. GET /v1/admission
  reports the current queue and counters. It turns a low-memory burst into bounded
  waits instead of letting the node's guard kill the container.
* Trim calls malloc_trim(0) when the engine is idle and, at most every force interval,
  while at most a couple of requests are in flight. It returns pages glibc has freed
  but not handed back, so a long agent session does not ratchet the API server.
* Optional retention reservation (DS41_ADMIT_RETENTION_ALPHA > 0): when an admitted
  generation request finishes, a fraction of its body-based reservation is moved from
  the in-flight sum into a bounded FIFO retention ledger. Admission counts that ledger
  in addition to the floor and active reservations, so a just-finished request does not
  instantly free all of its capacity while its memory may still be retained. Oldest
  retained charges are returned when a trim or sustained idle recovery raises
  MemAvailable, and roll off when the ledger cap is needed. With alpha 0 (the default)
  the behaviour is identical to the previous own-reserve layer.
* Optional work-conserving admission (DS41_ADMIT_BACKFILL=1): the oldest waiter whose
  own reserve fits the floor, active reservations and retention ledger is admitted;
  a large request that does not fit at the head no longer blocks smaller requests
  behind it. An aged head (DS41_ADMIT_RELIEF_AFTER_S) gets priority relief at a
  bounded lower floor (DS41_ADMIT_FLOOR_RELIEF_MIB) when nothing is active, so
  fairness and progress are preserved. Both are off by default.
* Optional fairness hardening (off by default):
  DS41_ADMIT_RELIEF_ACTIVE=1 lets an aged head use relief while other requests are
  active when the reduced floor plus their reservations and the head's own still
  fit; the memory arithmetic is unchanged. DS41_ADMIT_AGED_GATE=1 stops younger
  backfills once a starved head reaches DS41_ADMIT_HEAD_GATE_S (default 1200 s)
  and could fit at the relief floor after active work drains, so backfill cannot
  keep the lane permanently busy while a large head starves. The gate releases
  when the head is admitted, when it becomes normally admissible, when it times
  out, or when available memory drops below the relief feasibility it was
  protecting.

Neither touches the engine, the scheduler, the KV pool or the tokenizer. Both are
fail-open: a broken hook or an unreadable /proc/meminfo must not stop a boot or fail a
request. It is loaded by a .pth file in the image's site-packages; only PID 1 arms it.

Switches (environment): DS41_TRIM=1, DS41_TRIM_FORCE_S=120,
DS41_TRIM_FORCE_MAX_RUNNING=2, DS41_TRIM_POLL_S=10, DS41_TRIM_IDLE_POLLS=3;
DS41_ADMIT=1, DS41_ADMIT_FLOOR_MIB=1500, DS41_ADMIT_MAX_WAIT_S=180,
DS41_ADMIT_POLL_MS=250, DS41_ADMIT_RESERVE_PER_MIB=256,
DS41_ADMIT_RESERVE_MAX_MIB=1024, DS41_ADMIT_RETENTION_ALPHA=0,
DS41_ADMIT_RETENTION_MAX_MIB=32, DS41_ADMIT_RETENTION_RECOVER_MIB=32,
DS41_ADMIT_RETENTION_IDLE_S=60, DS41_ADMIT_BACKFILL=0,
DS41_ADMIT_FLOOR_RELIEF_MIB=0, DS41_ADMIT_RELIEF_AFTER_S=300,
DS41_ADMIT_RELIEF_ACTIVE=0, DS41_ADMIT_AGED_GATE=0,
DS41_ADMIT_HEAD_GATE_S=1200,
DS41_TRIM_WAIT_S=5,
DS41_TRACE_MEM=0 (diagnostic).
DS41_LAYER_TEST=1 allows the unit test to exercise the
hook without PID 1; DS41_LAYER_NO_APP=1 skips importing vLLM in the unit test.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import threading
import time
from collections import deque

# --- switches -----------------------------------------------------------------
TRIM_ENABLED = os.environ.get("DS41_TRIM", "1") not in ("0", "false", "no", "")
TRIM_POLL_S = float(os.environ.get("DS41_TRIM_POLL_S", "10"))
TRIM_IDLE_POLLS = int(os.environ.get("DS41_TRIM_IDLE_POLLS", "3"))
TRIM_FORCE_S = float(os.environ.get("DS41_TRIM_FORCE_S", "120"))
TRIM_FORCE_MAX_RUNNING = int(os.environ.get("DS41_TRIM_FORCE_MAX_RUNNING", "2"))
TRIM_WAIT_S = float(os.environ.get("DS41_TRIM_WAIT_S", "5"))
TRIM_LOG_MIN_MIB = float(os.environ.get("DS41_TRIM_LOG_MIN_MIB", "8"))
TRIM_FORCE_LOG_MIN_MIB = float(os.environ.get("DS41_TRIM_FORCE_LOG_MIN_MIB", "1"))

ADMIT_ENABLED = os.environ.get("DS41_ADMIT", "1") not in ("0", "false", "no", "")
TRACE_MEM = os.environ.get("DS41_TRACE_MEM", "0") == "1"
ADMIT_FLOOR_MIB = float(os.environ.get("DS41_ADMIT_FLOOR_MIB", "1500"))
ADMIT_MAX_WAIT_S = float(os.environ.get("DS41_ADMIT_MAX_WAIT_S", "180"))
ADMIT_POLL_S = float(os.environ.get("DS41_ADMIT_POLL_MS", "250")) / 1000.0
ADMIT_PATHS = ("/v1/chat/completions", "/v1/completions", "/v1/responses")
ADMISSION_STATE_PATH = "/v1/admission"
# Reserve up to 256 MiB of headroom per MiB of request body, capped at 1 GiB.
# Sized from measured memory behaviour on the 64-sequence shapes.
ADMIT_RESERVE_PER_MIB = float(os.environ.get("DS41_ADMIT_RESERVE_PER_MIB", "256"))
ADMIT_RESERVE_MAX_MIB = float(os.environ.get("DS41_ADMIT_RESERVE_MAX_MIB", "1024"))
ADMIT_RETENTION_ALPHA = max(0.0, min(1.0, float(os.environ.get("DS41_ADMIT_RETENTION_ALPHA", "0"))))
ADMIT_RETENTION_MAX_MIB = max(0.0, float(os.environ.get("DS41_ADMIT_RETENTION_MAX_MIB", "32")))
ADMIT_RETENTION_RECOVER_MIB = max(1.0, float(os.environ.get("DS41_ADMIT_RETENTION_RECOVER_MIB", "32")))
ADMIT_RETENTION_IDLE_S = max(1.0, float(os.environ.get("DS41_ADMIT_RETENTION_IDLE_S", "60")))
RETENTION_ENABLED = ADMIT_RETENTION_ALPHA > 0.0 and ADMIT_RETENTION_MAX_MIB > 0.0
ADMIT_BACKFILL = os.environ.get("DS41_ADMIT_BACKFILL", "0") not in ("0", "false", "no", "")
ADMIT_FLOOR_RELIEF_MIB = max(0.0, float(os.environ.get("DS41_ADMIT_FLOOR_RELIEF_MIB", "0")))
ADMIT_RELIEF_AFTER_S = max(0.0, float(os.environ.get("DS41_ADMIT_RELIEF_AFTER_S", "300")))
RELIEF_ENABLED = ADMIT_FLOOR_RELIEF_MIB > 0.0
ADMIT_RELIEF_ACTIVE = os.environ.get("DS41_ADMIT_RELIEF_ACTIVE", "0") not in ("0", "false", "no", "")
ADMIT_AGED_GATE = os.environ.get("DS41_ADMIT_AGED_GATE", "0") not in ("0", "false", "no", "")
ADMIT_HEAD_GATE_S = max(0.0, float(os.environ.get("DS41_ADMIT_HEAD_GATE_S", "1200")))
RELIEF_SAFE_BASE_MIB = 100.0
AGED_GATE_ENABLED = ADMIT_AGED_GATE and ADMIT_BACKFILL and RELIEF_ENABLED
HEAD_GATE_S = max(ADMIT_HEAD_GATE_S, ADMIT_RELIEF_AFTER_S)

TEST = os.environ.get("DS41_LAYER_TEST") == "1"
OWNER_PID = os.environ.get("DS41_LAYER_PID", "1")
NO_APP = os.environ.get("DS41_LAYER_NO_APP") == "1"

_log_last = 0.0
_admitting_inflight_mib = 0.0
_admitting_inflight_count = 0
_admit_waiters = deque()
_admit_wait_count = 0
_admit_timeout_count = 0
_admit_backfill_count = 0
_admit_relief_count = 0
_admit_relief_active_count = 0
_admit_gate_blocks = 0
_admit_completed_count = 0
_admit_longest_wait_ms = 0.0
_trim_wait_count = 0
_last_wait_trim = 0.0
_trim_lock = threading.Lock()
_retention_lock = threading.Lock()
_retention_queue = deque()
_retention_mib = 0.0
_retention_charged_mib = 0.0
_retention_peak_mib = 0.0
_retention_retired_mib = 0.0
_retention_evicted_mib = 0.0
_retention_idle_low_mib = None
_retention_idle_rise_since = None


def _log(msg: str) -> None:
    print(f"[ds41layer] {msg}", file=sys.stderr, flush=True)


def _log_throttled(msg: str) -> None:
    global _log_last
    now = time.monotonic()
    if now - _log_last > 5.0:
        _log_last = now
        _log(msg)


# --- admission ----------------------------------------------------------------


def _avail_mib() -> float:
    try:
        with open("/proc/meminfo", "rb") as f:
            for line in f:
                if line.startswith(b"MemAvailable:"):
                    return int(line.split()[1]) / 1024.0
    except Exception:
        return -1.0
    return -1.0


def _trace_report(base, label: str) -> None:
    """Opt-in (DS41_TRACE_MEM=1) tracemalloc diff report for a cold request."""
    try:
        import tracemalloc
        snap = tracemalloc.take_snapshot()
        stats = snap.compare_to(base, "lineno")
        pos = [x for x in stats if x.size_diff > 0]
        total = sum(x.size_diff for x in pos)
        print(f"[ds41trace] {label}: +{total/1048576:.1f} MiB in {len(pos)} lines", file=sys.stderr, flush=True)
        for st in pos[:25]:
            print("[ds41trace]   %+8.1f KiB  %s" % (st.size_diff/1024.0, " | ".join(st.traceback.format())), file=sys.stderr, flush=True)
    except Exception as exc:
        print(f"[ds41trace] report failed: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def _request_content_length(scope) -> int | None:
    try:
        for key, value in scope.get("headers", []) or []:
            if key.lower() == b"content-length":
                return int(value)
    except (TypeError, ValueError):
        return None
    return None


class _AdmitWaiter:
    """One queued request: its reserve, and when it joined the FIFO."""

    __slots__ = ("reserve_mib", "enqueued", "gated")

    def __init__(self, reserve_mib: float):
        self.reserve_mib = reserve_mib
        self.enqueued = time.monotonic()
        self.gated = False


def _request_reserve_mib(scope) -> float:
    """Reserved headroom for one request, proportional to its body size.

    A missing/invalid Content-Length reserves the conservative maximum so an
    unknown-size request cannot slip through the reservation accounting.
    """
    n = _request_content_length(scope)
    if n is None:
        return ADMIT_RESERVE_MAX_MIB
    return min(ADMIT_RESERVE_MAX_MIB, max(0.0, n * ADMIT_RESERVE_PER_MIB / (1024.0 * 1024.0)))


async def _acquire_admit_slot(reserve_mib: float) -> float:
    """Wait for floor plus active/retained reservations, then register the slot.

    Returns ``(admitted, held_seconds)``. A deadline miss is a real refusal: no
    reservation is added and the caller must not pass the request to the app.
    An unreadable /proc/meminfo still fails open (immediate admission).

    With backfill enabled, the oldest waiter whose own reserve fits is chosen;
    a non-fitting head no longer blocks smaller requests behind it. After an
    aged head has waited ``ADMIT_RELIEF_AFTER_S`` it gets priority at the
    reduced relief floor if it fits there (and, when
    ``DS41_ADMIT_RELIEF_ACTIVE`` is on, even if other requests are active, as
    long as their reservations plus the head's also fit). An optional aged-head
    gate pauses younger backfills late in a starved head's wait so active work
    can drain and relief (or normal admission) can admit it. Normal decisions
    always use the unrelieved floor.
    """
    global _admitting_inflight_mib, _admitting_inflight_count
    global _admit_wait_count, _admit_timeout_count, _admit_longest_wait_ms
    global _admit_backfill_count, _admit_relief_count
    global _admit_relief_active_count, _admit_gate_blocks
    me = _AdmitWaiter(reserve_mib)
    _admit_waiters.append(me)
    t0 = time.monotonic()
    waited = False
    try:
        while True:
            avail = _avail_mib()
            now = time.monotonic()
            chosen = None
            chosen_relief = False
            chosen_backfill = False
            base = ADMIT_FLOOR_MIB + _admitting_inflight_mib + _retention_mib
            if avail >= 0.0:
                # Aged head first: let a long-waiting head use the reduced
                # relief floor before younger normal-fit waiters. With
                # RELIEF_ACTIVE the memory arithmetic still includes every
                # active reservation; only the old idle-only policy is relaxed.
                if (
                    RELIEF_ENABLED
                    and (ADMIT_RELIEF_ACTIVE or _admitting_inflight_count == 0)
                    and _admit_waiters
                ):
                    head = _admit_waiters[0]
                    if now - head.enqueued >= ADMIT_RELIEF_AFTER_S:
                        # Do not let extra relief depth push the required
                        # MemAvailable below the previous relief-100 minimum for
                        # a tiny idle head. The full configured depth is used
                        # only when the head's own reserve plus active work is
                        # at least the safe base; together the required level
                        # is never below floor - 100 + Q.
                        relief_amount = min(
                            ADMIT_FLOOR_RELIEF_MIB,
                            RELIEF_SAFE_BASE_MIB
                            + _admitting_inflight_mib
                            + head.reserve_mib,
                        )
                        relief_base = max(0.0, base - relief_amount)
                        if (
                            avail >= relief_base + head.reserve_mib
                            and avail < base + head.reserve_mib
                        ):
                            chosen = head
                            chosen_relief = True
                if chosen is None:
                    head_gate = False
                    if AGED_GATE_ENABLED and _admit_waiters:
                        gate_head = _admit_waiters[0]
                        if now - gate_head.enqueued >= HEAD_GATE_S:
                            head_normal = avail >= base + gate_head.reserve_mib
                            idle_relief_amount = min(
                                ADMIT_FLOOR_RELIEF_MIB,
                                RELIEF_SAFE_BASE_MIB + gate_head.reserve_mib,
                            )
                            relief_idle_base = max(
                                0.0, ADMIT_FLOOR_MIB - idle_relief_amount
                            )
                            head_relief_possible = (
                                avail
                                >= relief_idle_base
                                + _retention_mib
                                + gate_head.reserve_mib
                            )
                            # The head is not normally admissible now, but could
                            # be at the relief floor once active work drains.
                            # Stop newcomers from refilling the lane so it can.
                            if (not head_normal) and head_relief_possible:
                                head_gate = True
                    if head_gate:
                        if not me.gated:
                            me.gated = True
                            _admit_gate_blocks += 1
                    elif ADMIT_BACKFILL:
                        for candidate in _admit_waiters:
                            if avail >= base + candidate.reserve_mib:
                                chosen = candidate
                                chosen_backfill = chosen is not me or (
                                    bool(_admit_waiters) and _admit_waiters[0] is not chosen
                                )
                                break
                    elif _admit_waiters:
                        head = _admit_waiters[0]
                        if avail >= base + head.reserve_mib:
                            chosen = head
            if avail < 0.0 or chosen is me:
                held = time.monotonic() - t0
                active_before = _admitting_inflight_count
                _admitting_inflight_mib += reserve_mib
                _admitting_inflight_count += 1
                if chosen_relief:
                    _admit_relief_count += 1
                    if active_before > 0:
                        _admit_relief_active_count += 1
                elif chosen_backfill and ADMIT_BACKFILL:
                    _admit_backfill_count += 1
                if held >= 1.0:
                    mode = "relief" if chosen_relief else (
                        "backfill" if chosen_backfill and ADMIT_BACKFILL else "fifo"
                    )
                    _log_throttled(
                        f"held a request {held * 1000:.0f} ms "
                        f"(avail {avail:.0f} MiB, floor {ADMIT_FLOOR_MIB:.0f}, "
                        f"inflight_reserve {_admitting_inflight_mib:.0f} MiB, "
                        f"retention {_retention_mib:.0f} MiB, "
                        f"reserve {reserve_mib:.0f} MiB, mode {mode})"
                    )
                return True, held
            held = now - t0
            if held >= ADMIT_MAX_WAIT_S:
                _admit_timeout_count += 1
                _log_throttled(
                    f"admission timed out after {held * 1000:.0f} ms "
                    f"(avail {avail:.0f} MiB, floor {ADMIT_FLOOR_MIB:.0f}, "
                    f"inflight_reserve {_admitting_inflight_mib:.0f} MiB, "
                    f"retention {_retention_mib:.0f} MiB, "
                    f"reserve {reserve_mib:.0f} MiB)"
                )
                return False, held
            waited = True
            if _trim_for_waiter():
                continue
            await asyncio.sleep(ADMIT_POLL_S)
    finally:
        try:
            _admit_waiters.remove(me)
        except ValueError:
            pass
        if waited:
            _admit_wait_count += 1
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            if elapsed_ms > _admit_longest_wait_ms:
                _admit_longest_wait_ms = elapsed_ms


def _release_admit_slot(reserve_mib: float) -> None:
    global _admitting_inflight_mib, _admitting_inflight_count, _admit_completed_count
    _admitting_inflight_mib = max(0.0, _admitting_inflight_mib - reserve_mib)
    _admitting_inflight_count = max(0, _admitting_inflight_count - 1)
    _admit_completed_count += 1
    # The active charge becomes the bounded retained charge of the same request.
    # It is never charged twice: the active reservation is subtracted first.
    _retention_charge(reserve_mib)


def _retention_charge(reserve_mib: float) -> None:
    """Move alpha of a completed request's reservation into the retention ledger."""
    global _retention_mib, _retention_charged_mib, _retention_peak_mib, _retention_evicted_mib
    global _retention_idle_low_mib, _retention_idle_rise_since
    if not RETENTION_ENABLED or reserve_mib <= 0.0:
        return
    q = min(ADMIT_RETENTION_MAX_MIB, ADMIT_RETENTION_ALPHA * reserve_mib)
    if q <= 0.0:
        return
    with _retention_lock:
        before = _retention_mib
        # Keep the newest retained charge: roll the oldest entries off only by
        # the amount needed to fit, so the ledger stays at the cap. This is
        # bounded even if the host never recovers.
        while (
            _retention_queue
            and _retention_mib + q > ADMIT_RETENTION_MAX_MIB + 1e-9
        ):
            excess = _retention_mib + q - ADMIT_RETENTION_MAX_MIB
            oldest = _retention_queue.popleft()
            evicted = min(oldest, excess)
            _retention_evicted_mib += evicted
            _retention_mib = max(0.0, _retention_mib - evicted)
            residual = oldest - evicted
            if residual > 1e-9:
                _retention_queue.appendleft(residual)
        _retention_queue.append(q)
        _retention_mib += q
        _retention_charged_mib += q
        if _retention_mib > _retention_peak_mib:
            _retention_peak_mib = _retention_mib
        # A new retained charge starts a new recovery observation window.
        _retention_idle_low_mib = None
        _retention_idle_rise_since = None
        after = _retention_mib
    if before <= 0.0 and after > 0.0:
        _log_throttled(
            f"retention: reserved {q:.1f} MiB after a completed request "
            f"(retention now {after:.1f}/{ADMIT_RETENTION_MAX_MIB:.0f} MiB)"
        )


def _retention_retire(amount_mib: float, reason: str) -> float:
    """Return the oldest retained charges until amount_mib has been released."""
    global _retention_mib, _retention_retired_mib
    if not RETENTION_ENABLED or amount_mib <= 0.0 or not _retention_queue:
        return 0.0
    with _retention_lock:
        before = _retention_mib
        retired = 0.0
        remaining = amount_mib
        while _retention_queue and remaining > 1e-9:
            oldest = _retention_queue.popleft()
            take = min(oldest, remaining)
            retired += take
            remaining -= take
            residual = oldest - take
            if residual > 1e-9:
                # Keep the unspent remainder in FIFO order; recovery credit is
                # exact and never rounds an entry up past what the trim freed.
                _retention_queue.appendleft(residual)
                _retention_mib = max(0.0, _retention_mib - take)
                break
            _retention_mib = max(0.0, _retention_mib - take)
        _retention_retired_mib += retired
        after = _retention_mib
    if before > 0.0 and after <= 0.0:
        _log_throttled(
            f"retention: cleared {before:.1f} MiB ({reason}); "
            f"{retired:.1f} MiB of reservations released"
        )
    return retired


def _retention_on_trim(
    before_avail: float,
    after_avail: float,
    trim_freed: float,
    completions_changed: bool = False,
) -> float:
    """A trim that visibly raised MemAvailable releases the oldest retained reserve.

    Credit only the net rise that can be attributed to this trim: both the
    allocator's reported release and the observed MemAvailable rise must cover
    the recovery, and a request completion during the trim cancels the credit
    (its own return must not be mistaken for a trim).
    """
    if not RETENTION_ENABLED or before_avail < 0.0 or after_avail < 0.0:
        return 0.0
    if completions_changed or trim_freed <= 0.0:
        return 0.0
    rise = after_avail - before_avail
    credit = min(rise, trim_freed)
    if credit < ADMIT_RETENTION_RECOVER_MIB:
        return 0.0
    return _retention_retire(min(credit, _retention_mib), "trim")


def _retention_idle_tick(avail: float, now: float | None = None) -> float:
    """Retire the oldest retained charge after a sustained idle recovery.

    The caller guarantees the engine is idle. A recovery is a rise of at least
    ADMIT_RETENTION_RECOVER_MIB above the lowest idle reading, held for
    ADMIT_RETENTION_IDLE_S seconds. Q is frozen while requests are in flight.
    """
    global _retention_idle_low_mib, _retention_idle_rise_since
    if not RETENTION_ENABLED or avail < 0.0:
        return 0.0
    if _admitting_inflight_count > 0 or _retention_mib <= 0.0:
        _retention_idle_low_mib = None
        _retention_idle_rise_since = None
        return 0.0
    if now is None:
        now = time.monotonic()
    if (
        _retention_idle_low_mib is None
        or avail < _retention_idle_low_mib
    ):
        _retention_idle_low_mib = avail
        _retention_idle_rise_since = None
        return 0.0
    if avail >= _retention_idle_low_mib + ADMIT_RETENTION_RECOVER_MIB:
        if _retention_idle_rise_since is None:
            _retention_idle_rise_since = now
        elif now - _retention_idle_rise_since >= ADMIT_RETENTION_IDLE_S:
            credit = avail - _retention_idle_low_mib
            retired = _retention_retire(min(credit, _retention_mib), "idle rise")
            _retention_idle_low_mib = avail
            _retention_idle_rise_since = None
            return retired
    else:
        _retention_idle_rise_since = None
    return 0.0


def _retention_reset_idle() -> None:
    global _retention_idle_low_mib, _retention_idle_rise_since
    _retention_idle_low_mib = None
    _retention_idle_rise_since = None


def admission_snapshot() -> dict:
    """Small read-only view served at ADMISSION_STATE_PATH (and by tests)."""
    with _retention_lock:
        ret_mib = _retention_mib
        ret_entries = len(_retention_queue)
        ret_peak = _retention_peak_mib
        ret_retired = _retention_retired_mib
        ret_evicted = _retention_evicted_mib
        ret_charged = _retention_charged_mib
    head_wait_s = 0.0
    head_reserve_mib = 0.0
    if _admit_waiters:
        head = _admit_waiters[0]
        head_wait_s = round(max(0.0, time.monotonic() - head.enqueued), 1)
        head_reserve_mib = round(head.reserve_mib, 2)
    return {
        "enabled": ADMIT_ENABLED,
        "floor_mib": ADMIT_FLOOR_MIB,
        "reserve_per_mib": ADMIT_RESERVE_PER_MIB,
        "reserve_max_mib": ADMIT_RESERVE_MAX_MIB,
        "retention_alpha": ADMIT_RETENTION_ALPHA,
        "retention_max_mib": ADMIT_RETENTION_MAX_MIB,
        "retention_mib": round(ret_mib, 2),
        "retention_entries": ret_entries,
        "retention_peak_mib": round(ret_peak, 2),
        "retention_charged_mib": round(ret_charged, 2),
        "retention_retired_mib": round(ret_retired, 2),
        "retention_evicted_mib": round(ret_evicted, 2),
        "backfill_enabled": ADMIT_BACKFILL,
        "relief_mib": ADMIT_FLOOR_RELIEF_MIB,
        "relief_after_s": ADMIT_RELIEF_AFTER_S,
        "backfill_admits": _admit_backfill_count,
        "relief_admits": _admit_relief_count,
        "relief_active_enabled": ADMIT_RELIEF_ACTIVE,
        "relief_active_admits": _admit_relief_active_count,
        "aged_gate_enabled": AGED_GATE_ENABLED,
        "head_gate_s": HEAD_GATE_S,
        "gate_blocks": _admit_gate_blocks,
        "head_wait_s": head_wait_s,
        "head_reserve_mib": head_reserve_mib,
        "max_wait_s": ADMIT_MAX_WAIT_S,
        "poll_ms": ADMIT_POLL_S * 1000.0,
        "inflight_reserve_mib": round(_admitting_inflight_mib, 2),
        "busy_count": _admitting_inflight_count,
        "waiters": len(_admit_waiters),
        "wait_count": _admit_wait_count,
        "timeout_count": _admit_timeout_count,
        "longest_wait_ms": round(_admit_longest_wait_ms, 1),
        "wait_trim_count": _trim_wait_count,
    }


async def _send_json(send, status: int, body_obj: dict, extra_headers=()):
    body = json.dumps(body_obj, separators=(",", ":")).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    headers.extend(extra_headers)
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _wait_for_room() -> float:
    """Hold until MemAvailable reaches the floor, bounded by MAX_WAIT_S. Never raises.

    asyncio.sleep, never time.sleep: the hold must not freeze the event loop that also
    answers /health and /metrics.
    """
    t0 = time.monotonic()
    avail = _avail_mib()
    if avail < 0 or avail >= ADMIT_FLOOR_MIB:
        return 0.0
    while (time.monotonic() - t0) < ADMIT_MAX_WAIT_S:
        await asyncio.sleep(ADMIT_POLL_S)
        avail = _avail_mib()
        if avail < 0 or avail >= ADMIT_FLOOR_MIB:
            break
    held = time.monotonic() - t0
    if held >= 1.0:
        _log_throttled(
            f"held a request {held * 1000:.0f} ms "
            f"(avail {avail:.0f} MiB, floor {ADMIT_FLOOR_MIB:.0f})"
        )
    return held


class AdmitMiddleware:
    """Pure ASGI: no request body is read and no response is touched.

    Added as middleware when the app's stack is still open; otherwise it wraps the app
    and delegates attribute access so the server still sees the FastAPI object.
    """

    def __init__(self, app):
        self.app = app

    def __getattr__(self, name):
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        if path == ADMISSION_STATE_PATH:
            if scope.get("method", "GET") != "GET":
                return await _send_json(
                    send, 405, {"error": "method not allowed"},
                    [(b"allow", b"GET")],
                )
            return await _send_json(send, 200, admission_snapshot())
        if not ADMIT_ENABLED:
            return await self.app(scope, receive, send)
        if not any(path.startswith(p) for p in ADMIT_PATHS):
            return await self.app(scope, receive, send)
        reserve_mib = _request_reserve_mib(scope)
        admitted, held = await _acquire_admit_slot(reserve_mib)
        if held > 0:
            scope.setdefault("state", {})["ds41_admit_held_ms"] = round(held * 1000)
        if not admitted:
            avail = _avail_mib()
            detail = (
                f"admission timed out after {held:.1f}s: MemAvailable "
                f"{avail:.0f} MiB < floor {ADMIT_FLOOR_MIB:.0f} MiB + in-flight "
                f"reserve {_admitting_inflight_mib:.0f} MiB"
            )
            return await _send_json(
                send, 503,
                {"error": {"message": detail, "type": "admission_timeout", "code": 503}},
                [(b"retry-after", b"5")],
            )
        traced = None
        if TRACE_MEM:
            try:
                import tracemalloc
                traced = tracemalloc.take_snapshot()
            except Exception:
                traced = None
        try:
            if traced is not None:
                seen = [False]

                async def traced_send(message):
                    if message.get("type") == "http.response.start" and not seen[0]:
                        seen[0] = True
                        _trace_report(traced, "response-start")
                    await send(message)

                return await self.app(scope, receive, traced_send)
            return await self.app(scope, receive, send)
        finally:
            if traced is not None:
                _trace_report(traced, "after-response")
            _release_admit_slot(reserve_mib)


def install_admission(app):
    """Return the ASGI callable the server should serve. Never raises."""
    if TRACE_MEM:  # diagnostic only; tracemalloc.start() is required for take_snapshot()
        try:
            import tracemalloc
            tracemalloc.start(10)
        except Exception:
            pass
    if not ADMIT_ENABLED:
        _log(f"admission disarmed (DS41_ADMIT=0, pid {os.getpid()})")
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
            _log(f"admission install failed: {type(exc2).__name__}: {exc2}")
            return app
    _log(
        f"admission armed via {via} (floor {ADMIT_FLOOR_MIB:.0f} MiB, "
        f"max wait {ADMIT_MAX_WAIT_S:.0f} s, reserve {ADMIT_RESERVE_PER_MIB:.0f} "
        f"MiB/MiB max {ADMIT_RESERVE_MAX_MIB:.0f} MiB; fifo queue, timeout 503, "
        f"state {ADMISSION_STATE_PATH}, wait trim {TRIM_WAIT_S:.0f}s, "
        f"retention alpha {ADMIT_RETENTION_ALPHA:.2f} max {ADMIT_RETENTION_MAX_MIB:.0f} MiB, "
        f"backfill {'on' if ADMIT_BACKFILL else 'off'} "
        f"relief {ADMIT_FLOOR_RELIEF_MIB:.0f} MiB/{ADMIT_RELIEF_AFTER_S:.0f}s, "
        f"relief-active {'on' if ADMIT_RELIEF_ACTIVE else 'off'}, "
        f"aged-gate {'on' if AGED_GATE_ENABLED else 'off'}/{HEAD_GATE_S:.0f}s, "
        f"pid {os.getpid()})"
    )
    return out


# --- trim ---------------------------------------------------------------------


def _rss_mib() -> float:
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
    with _trim_lock:
        before = _rss_mib()
        t0 = time.perf_counter()
        trim(0)
        ms = (time.perf_counter() - t0) * 1000.0
        after = _rss_mib()
        return before - after, ms


def _trim_for_waiter() -> bool:
    """Do an immediate malloc_trim when admission has to wait for headroom.

    The background trim thread runs every TRIM_POLL_S (10 s) and forced trims
    every TRIM_FORCE_S (60 s); a waiter should not wait half a minute for the
    allocator to give back memory it already holds free. This path is
    throttled globally to one attempt per TRIM_WAIT_S (default 5 s).
    """
    global _trim_wait_count, _last_wait_trim
    if not TRIM_ENABLED or TRIM_WAIT_S <= 0:
        return False
    now = time.monotonic()
    if now - _last_wait_trim < TRIM_WAIT_S:
        return False
    _last_wait_trim = now
    before_done = _admit_completed_count
    before_avail = _avail_mib() if RETENTION_ENABLED else -1.0
    freed, ms = _trim()
    if RETENTION_ENABLED:
        _retention_on_trim(
            before_avail,
            _avail_mib(),
            freed,
            _admit_completed_count != before_done,
        )
    _trim_wait_count += 1
    if freed >= TRIM_FORCE_LOG_MIN_MIB:
        print(
            f"[ds41layer] trim: waiter-triggered, returned {freed:.1f} MiB in "
            f"{ms:.2f} ms (rss now {_rss_mib():.1f} MiB)",
            file=sys.stderr,
            flush=True,
        )
    return True


def _trim_loop() -> None:
    """One daemon thread: trim when quiet, and at most every force interval beside traffic."""
    quiet = 0
    last_log = 0.0
    blind = 0
    last_trim = time.time()
    while True:
        try:
            time.sleep(TRIM_POLL_S)
            running = _running()
            if running is None:
                blind += 1
                if blind < 6 or time.time() - last_log <= 60:
                    continue
                running = 0
            if running > 0:
                quiet = 0
                blind = 0
                _retention_reset_idle()
                if (
                    TRIM_FORCE_S > 0
                    and running <= TRIM_FORCE_MAX_RUNNING
                    and time.time() - last_trim >= TRIM_FORCE_S
                ):
                    before_done = _admit_completed_count
                    before_avail = _avail_mib() if RETENTION_ENABLED else -1.0
                    freed, ms = _trim()
                    if RETENTION_ENABLED:
                        _retention_on_trim(
                            before_avail,
                            _avail_mib(),
                            freed,
                            _admit_completed_count != before_done,
                        )
                    last_trim = time.time()
                    if freed >= TRIM_FORCE_LOG_MIN_MIB:
                        print(
                            f"[ds41layer] trim: forced after {TRIM_FORCE_S:.0f}s beside traffic "
                            f"({running} running), returned {freed:.1f} MiB in {ms:.2f} ms "
                            f"(rss now {_rss_mib():.1f} MiB)",
                            file=sys.stderr,
                            flush=True,
                        )
                continue
            if RETENTION_ENABLED:
                _retention_idle_tick(_avail_mib())
            quiet += 1
            if quiet < TRIM_IDLE_POLLS:
                continue
            quiet = 0
            blind = 0
            before_done = _admit_completed_count
            before_avail = _avail_mib() if RETENTION_ENABLED else -1.0
            freed, ms = _trim()
            if RETENTION_ENABLED:
                _retention_on_trim(
                    before_avail,
                    _avail_mib(),
                    freed,
                    _admit_completed_count != before_done,
                )
            last_trim = time.time()
            now = time.time()
            if freed >= TRIM_LOG_MIN_MIB and now - last_log > 60:
                last_log = now
                print(
                    f"[ds41layer] trim: idle {TRIM_IDLE_POLLS * TRIM_POLL_S:.0f}s, "
                    f"returned {freed:.1f} MiB in {ms:.2f} ms "
                    f"(rss now {_rss_mib():.1f} MiB)",
                    file=sys.stderr,
                    flush=True,
                )
        except Exception:
            import traceback

            print("[ds41layer] trim loop error (thread continues):", file=sys.stderr)
            traceback.print_exc(file=sys.stderr)
            sys.stderr.flush()
            time.sleep(max(TRIM_POLL_S, 5.0))


def _start_trim() -> None:
    if not TRIM_ENABLED:
        return
    _log(
        f"trim armed (pid {os.getpid()}, idle after {TRIM_IDLE_POLLS * TRIM_POLL_S:.0f}s, "
        f"force {TRIM_FORCE_S:.0f}s at <= {TRIM_FORCE_MAX_RUNNING} running)"
    )
    threading.Thread(target=_trim_loop, name="ds41trim", daemon=True).start()


# --- hook ---------------------------------------------------------------------


def patch_build_app() -> bool:
    """Wrap vllm.entrypoints.launchers.app.build_app with the admission install.

    Importing the app module here is safe: the API server imports it anyway, and the
    patch must exist before the launcher imports build_app. Only PID 1 does this.
    """
    try:
        import vllm.entrypoints.launchers.app as app_module
    except Exception as exc:  # noqa: BLE001
        if not NO_APP:
            _log(f"admission hook could not import the app module: {type(exc).__name__}: {exc}")
        return False
    original = getattr(app_module, "build_app", None)
    if original is None or getattr(original, "_ds41layer", False):
        return False

    def build_app(*args, **kwargs):
        app = original(*args, **kwargs)
        try:
            return install_admission(app) or app
        except Exception as exc:  # noqa: BLE001
            _log(f"admission install failed at build_app: {type(exc).__name__}: {exc}")
            return app

    build_app._ds41layer = True
    app_module.build_app = build_app
    return True


def _pid1_is_worker() -> bool:
    """/proc/1/cmdline role check for worker nodes.

    On the head PID 1 is `vllm serve` (API server, must stay tilelang-free).
    On worker nodes the Worker_TP process itself is container PID 1, so the old
    non-PID1 condition skipped it.  An earlier run showed ranks 1 and 2 had
    zero guard lines;
    installing directly when PID 1 is Worker_TP covers them.
    """
    try:
        with open("/proc/1/cmdline", "rb") as fh:
            return "Worker_TP" in fh.read().decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001
        return False



def _start_pid1_role_watch() -> None:
    """Install the copy guard in Worker_TP PID 1 once vLLM sets its title.

    At site-import time the worker's /proc/1/cmdline is not yet VLLM::Worker_TP
    (our post-boot check sees it, the early role check does not).  Poll briefly:
    Worker nodes become Worker_TP and install; the head API server stays `vllm serve`
    and exits the watcher without importing tilelang.  (The head worker and
    EngineCore are non-PID1 and use after-fork as before.)
    """
    import threading
    import time

    def _watch() -> None:
        for _ in range(6000):  # 120 s
            try:
                with open("/proc/1/cmdline", "rb") as fh:
                    cmd = fh.read().decode("utf-8", "ignore")
            except Exception:  # noqa: BLE001
                cmd = ""
            if "Worker_TP" in cmd:
                try:
                    import ds41engine

                    ds41engine.install()
                except Exception as exc:  # noqa: BLE001
                    _log(f"PID1 role watcher install failed: {type(exc).__name__}: {exc}")
                return
            if "vllm serve" in cmd or "api_server" in cmd:
                return
            time.sleep(0.02)

    threading.Thread(target=_watch, name="ds41-pid1-role", daemon=True).start()


def main() -> None:
    # Engine guards are per-interpreter: EngineCore is spawned and workers are
    # forked from it. Install in every non-PID1 interpreter (and TEST); the
    # API-server PID 1 does not call copy_alloc and avoids the early tilelang
    # import that cost startup memory in an earlier attempt.  On worker nodes
    # PID 1 itself is Worker_TP: install there too (role check, not PID).
    if not TEST and str(os.getpid()) == OWNER_PID:
        _start_pid1_role_watch()
    if TEST or str(os.getpid()) != OWNER_PID or _pid1_is_worker():
        try:
            import ds41engine

            ds41engine.register_after_fork()
            # EngineCore is a child of API PID 1; defer its guard install to
            # the forked worker so EngineCore never imports tilelang.  A
            # spawned worker (ppid != 1) or a Worker_TP PID 1 installs directly.
            if TEST or os.getppid() != 1 or _pid1_is_worker():
                ds41engine.install()
        except Exception as exc:  # noqa: BLE001
            _log(f"engine guards not installed: {type(exc).__name__}: {exc}")
    if not TEST and str(os.getpid()) != OWNER_PID:
        return
    if TRIM_ENABLED:
        _start_trim()
    if ADMIT_ENABLED:
        if patch_build_app():
            pass  # install_admission logs when build_app builds the app
        elif NO_APP:
            _log("admission hook skipped by DS41_LAYER_NO_APP=1")
        else:
            _log("admission hook not installed")
    else:
        _log(f"admission disarmed (DS41_ADMIT=0, pid {os.getpid()})")


main()

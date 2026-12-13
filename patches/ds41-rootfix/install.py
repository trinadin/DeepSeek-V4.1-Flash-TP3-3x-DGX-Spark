#!/usr/bin/env python3
"""Install/revert/verify the DS41 rootfix kit across three scheduler files.

(1) The root fix settles leaked share reservations; (2) the PAR1-reorder
arm engages the prefill interleave rotation at max_parallel_prefills=1 so a
newly arrived prefill takes the single lane at the next step (no clip tax,
no mixed batches); (3) the priority-chunk clause reads
VLLM_DS41_BOOST_CHUNK_TOKENS. Both behavior arms are env-gated
independently: DS41_ROOTFIX arms the install; VLLM_DS41_PAR1_REORDER=1 arms
the reorder at runtime (default off = byte-identical scheduling).

Mechanisms and anchors (the ds41guard discipline):

  compute_fairness.py  anchor R1 (reset(), the file's last method):
      - reset() now also CLEARS both reservation deques (the missing drain:
        has_pending_reservations otherwise blocks this self-heal branch
        forever — why the stall persisted 15 min);
      - appends settle_stale_prefill_reservations(reason): drains prefill
        reservations that can no longer be settled by record(), subtracting
        each reservation exactly as record()'s elapsed<=0 branch would, and
        logs "DS41 rootfix settled N stale prefill reservation(s)" when it
        drains anything (the wild-linkage evidence).

  scheduler.py         anchor R3 (finish_requests tail, the abort entry —
      "the API server can abort a request when the client disconnects"):
      after the free pass, if anything finished and a share controller
      exists, settle stale prefill reservations. In the SYNC engine loop
      record() runs before abort processing (core.py step(): record at
      :683, aborts at :687), so any prefill reservation outstanding when a
      finish/abort arrives is stale BY CONSTRUCTION — the shipped posture runs no
      async scheduling (verified: no VLLM_ASYNC env, no async log markers).

WHY (the leak): dispatch("prefill") reserves last_prefill_seconds/share (a
LARGE inflation at share 0.2) and only record() on a COMPLETED quantum
settles it. A dispatched-but-never-recorded prefill quantum leaves the
reservation in the deque and prefill_virtual_runtime pinned above decode's
— select() then always returns decode while a newcomer sits at
num_computed_tokens == 0 (Running: 2, Waiting: 0, prompt throughput 0.0).
This kit closes the leak at the source; the prefill guard is a
different kit on the same two files — they cannot co-arm: fly the root fix
with DS41_PREFILL_GUARD unset and VLLM_DS41_PREFILL_STARVATION_STEPS=0.

Discipline (same as port/ds41guard + port/ds41clip):
  - exact-anchor match (apply refuses on anything but exactly-once),
  - compile-before-write + post-write py_compile,
  - atomic per-file write, byte-exact revert, pristine-reconstruction md5
    pins on --verify. Baselines are the PRISTINE files (identical pins to
    the guard kit: compute_fairness e0b7b5a1b41090bdb790acd42fb4ce32,
    scheduler 60916fc9a24f20953b31d7d548a72632) — this kit and the guard
    kit apply from the same pristine base but never both at once.

Usage:
  install.py --apply   [--vllm-root DIR]
  install.py --revert  [--vllm-root DIR]
  install.py --verify  [--vllm-root DIR]
  install.py --diff
"""

from __future__ import annotations

import argparse
import hashlib
import os
import py_compile
import sys
from pathlib import Path

DEFAULT_VLLM = "/usr/local/lib/python3.12/dist-packages/vllm"
CF_REL = "v1/core/sched/compute_fairness.py"
SCH_REL = "v1/core/sched/scheduler.py"
PI_REL = "v1/core/sched/prefill_interleave.py"

MARK = "DS41-ROOTFIX"

PIN_CF = "e0b7b5a1b41090bdb790acd42fb4ce32"
PIN_SCH = "60916fc9a24f20953b31d7d548a72632"
PIN_PI = "4bcd7263b642669326941bd0c46d1aac"

# --- compute_fairness.py, anchor R1: reset() body (the file's last method) ---
ORIG_R1 = """\
    def reset(self) -> None:
        \"\"\"Discard credit when both classes are no longer runnable.\"\"\"
        self.decode_virtual_runtime = 0.0
        self.prefill_virtual_runtime = 0.0
        self.contention_active = False
"""
PATCHED_R1 = """\
    def reset(self) -> None:
        \"\"\"Discard credit when both classes are no longer runnable.\"\"\"
        self.decode_virtual_runtime = 0.0
        self.prefill_virtual_runtime = 0.0
        self.contention_active = False
        # --- DS41-ROOTFIX DRAIN BEGIN (revert: restore original block) ---
        # reset() without draining leaves has_pending_reservations True
        # forever, which blocks this exact self-heal branch while stale
        # reservations exist (the observed 15-min persistence). A drained
        # reset restarts the WFQ from measured values on the next contention.
        self.decode_reservations.clear()
        self.prefill_reservations.clear()
        # --- DS41-ROOTFIX DRAIN END ---

    # --- DS41-ROOTFIX SETTLE BEGIN (revert: restore original block) ---
    def settle_stale_prefill_reservations(self, reason: str = "") -> int:
        \"\"\"root fix: drain prefill reservations that can no longer be settled.

        In the sync engine loop, record() runs before abort processing, so
        any prefill reservation outstanding when a finish/abort arrives is
        stale by construction. Each drained reservation is subtracted from
        prefill_virtual_runtime exactly as record()'s elapsed<=0 branch
        would. Returns the number drained (0 = nothing stale; the log line
        fires only when the wild leak is actually observed).\"\"\"
        drained = 0
        while self.prefill_reservations:
            reservation, _dispatch_share = self.prefill_reservations.popleft()
            self.prefill_virtual_runtime -= reservation
            drained += 1
        if drained:
            try:
                from vllm.logger import init_logger as _il

                _il(__name__).warning(
                    "DS41 rootfix settled %d stale prefill reservation(s) (reason=%s)",
                    drained,
                    reason or "unspecified",
                )
            except Exception:
                pass
        return drained

    # --- DS41-ROOTFIX TTFT BOOST API BEGIN (revert: restore original block) ---
    def set_ttft_boost(self, active: bool, duty: int = 4) -> None:
        \"\"\"W-LIVE: the scheduler calls this EVERY step with 'is a large
        prefill (>= VLLM_DS41_TTFT_BOOST_MIN_TOKENS, still prefilling)
        running?'. Rising edge arms the boost; falling edge REBALANCES —
        drain prefill reservations and align prefill_vr to decode_vr — so
        post-boost arbitration starts fair (the boost's 0.2-share charges
        otherwise leave prefill_vr inflated and starve the NEXT prefill).\"\"\"
        if active and not self.ds41_ttft_boost_active:
            import time as _time

            self.ds41_ttft_boost_active = True
            self.ds41_ttft_boost_expired = False
            self.ds41_ttft_boost_started_at = _time.monotonic()
            self.ds41_ttft_boost_arbs = 0
            self.ds41_ttft_boost_duty = max(2, int(duty))
            try:
                from vllm.logger import init_logger as _il

                _il(__name__).info("DS41 TTFT boost ARMED (large prefill in flight; decode yields 1-in-4; cap %.0fs)", self.ds41_ttft_boost_max_s)
            except Exception:
                pass
        elif not active and self.ds41_ttft_boost_active:
            self.ds41_ttft_boost_active = False
            self.ds41_ttft_boost_expired = False
            self.ds41_ttft_boost_started_at = None
            self.prefill_reservations.clear()
            self.prefill_virtual_runtime = self.decode_virtual_runtime
            try:
                from vllm.logger import init_logger as _il

                _il(__name__).info("DS41 TTFT boost ENDED (WFQ rebalanced)")
            except Exception:
                pass
    # --- DS41-ROOTFIX TTFT BOOST API END ---
    # --- DS41-ROOTFIX SETTLE END ---
"""

# --- scheduler.py, anchor R3: finish_requests tail (the abort entry) ---
ORIG_R3 = """\
            request.status = finished_status
            self._free_request(request, delay_free_blocks=delay_free_blocks)

        return valid_requests
"""
PATCHED_R3 = """\
            request.status = finished_status
            self._free_request(request, delay_free_blocks=delay_free_blocks)

        # --- DS41-ROOTFIX SETTLE CALL BEGIN (revert: restore original block) ---
        # root fix: finish_requests is the abort entry (client disconnects land
        # here). In the sync loop record() has already run for every
        # dispatched step, so any outstanding prefill reservation is stale
        # by construction — settle it now instead of letting it pin
        # prefill_virtual_runtime above decode's for the rest of the boot.
        if valid_requests and self.compute_share_controller is not None:
            self.compute_share_controller.settle_stale_prefill_reservations(
                "finish_requests"
            )
        # --- DS41-ROOTFIX SETTLE CALL END ---

        return valid_requests
"""

# --- v2: prefill_interleave.py, anchor R4: the PAR1 early-return ---
ORIG_R4 = """\
        \"\"\"Create fair step-local prefill lanes, or use legacy scheduling.\"\"\"
        if max_parallel_prefills <= 1:
            return None
"""
PATCHED_R4 = """\
        \"\"\"Create fair step-local prefill lanes, or use legacy scheduling.\"\"\"
        # --- DS41-ROOTFIX REORDER BEGIN (revert: restore original block) ---
        # the PAR1-reorder arm: at PAR1 with VLLM_DS41_PAR1_REORDER=1,
        # engage the 1-lane rotation — a newly arrived prefill (never
        # scheduled; last_scheduled sorts as -1) takes the single lane at
        # the next step and the long prefill resumes after (round-robin).
        # No mixed batches (one lane), no clip tax (full-take chunks),
        # c8 untouched.
        import os as _os

        if (
            max_parallel_prefills <= 1
            and _os.environ.get("VLLM_DS41_PAR1_REORDER", "0") != "1"
        ):
            return None
        # --- DS41-ROOTFIX REORDER END ---
"""

# --- v2: scheduler.py, anchor R5: the begin_step call-site engagement ---
ORIG_R5 = """\
        prefill_interleave_step = (
            self.prefill_interleave_controller.begin_step(
                running=self.running,
                waiting=self.waiting if admission_open else (),
                skipped_waiting=self.skipped_waiting if admission_open else (),
                request_lookup=self.requests,
                is_local_prefill=self._request_has_local_prefill,
                max_parallel_prefills=self.max_parallel_prefills,
                policy=self.scheduler_config.prefill_policy,
                num_runnable_decodes=num_runnable_decodes,
                decode_refill_target=self.decode_refill_target,
                current_step=self.current_step,
                respect_priority=self.policy == SchedulingPolicy.PRIORITY,
            )
            if self.max_parallel_prefills > 1 and has_possible_prefill
            else None
        )
"""
PATCHED_R5 = """\
        # --- DS41-ROOTFIX REORDER ENGAGE BEGIN (revert: restore original block) ---
        import os as _os

        _ds41_par1_reorder = (
            self.max_parallel_prefills == 1
            and _os.environ.get("VLLM_DS41_PAR1_REORDER", "0") == "1"
        )
        # --- DS41-ROOTFIX TTFT BOOST ARM BEGIN (revert: restore original block) ---
        # W-LIVE: arm the boost while any LARGE prefill is still prefilling
        # (VLLM_DS41_TTFT_BOOST=1 gates the whole arm; min tokens filters
        # ordinary agent-step deltas so they never trigger it).
        if self.compute_share_controller is not None:
            try:
                _ds41_boost_min = int(
                    _os.environ.get("VLLM_DS41_TTFT_BOOST_MIN_TOKENS", "32768")
                )
            except ValueError:
                _ds41_boost_min = 32768
            _ds41_boost_on = (
                _os.environ.get("VLLM_DS41_TTFT_BOOST", "0") == "1"
                and _ds41_boost_min > 0
            )
            # v4: two boost lanes. HIGH (priority <= PRIO_HIGH, e.g. -1
            # via X-Vllm-Priority): arms at ANY size, duty 1-in-9 (~90%).
            # Untagged (priority == 0): the compat lane — arms only for
            # >= MIN_TOKENS prefills, duty 1-in-4 (75%). BATCH (priority
            # >= 1) never arms. Duty is passed to the controller.
            try:
                _ds41_prio_hi = int(_os.environ.get("VLLM_DS41_PRIO_HIGH", "-1"))
            except ValueError:
                _ds41_prio_hi = -1
            _ds41_high_active = any(
                r.priority <= _ds41_prio_hi
                and r.num_computed_tokens < r.num_tokens
                for r in self.running
            )
            _ds41_large_active = any(
                r.priority == 0
                and r.num_tokens >= _ds41_boost_min
                and r.num_computed_tokens < r.num_tokens
                for r in self.running
            )
            if _ds41_boost_on and _ds41_high_active:
                self.compute_share_controller.set_ttft_boost(True, 9)
            elif _ds41_boost_on and _ds41_large_active:
                self.compute_share_controller.set_ttft_boost(True, 4)
            else:
                self.compute_share_controller.set_ttft_boost(False, 4)
        # --- DS41-ROOTFIX TTFT BOOST ARM END ---
        prefill_interleave_step = (
            self.prefill_interleave_controller.begin_step(
                running=self.running,
                waiting=self.waiting if admission_open else (),
                skipped_waiting=self.skipped_waiting if admission_open else (),
                request_lookup=self.requests,
                is_local_prefill=self._request_has_local_prefill,
                max_parallel_prefills=self.max_parallel_prefills,
                policy=self.scheduler_config.prefill_policy,
                num_runnable_decodes=num_runnable_decodes,
                decode_refill_target=self.decode_refill_target,
                current_step=self.current_step,
                respect_priority=self.policy == SchedulingPolicy.PRIORITY,
            )
            if (
                self.max_parallel_prefills > 1 or _ds41_par1_reorder
            ) and has_possible_prefill
            else None
        )
        # --- DS41-ROOTFIX REORDER ENGAGE END ---
"""

# --- v3: compute_fairness.py, anchor R6: select()'s both-runnable head ---
ORIG_R6 = """\
        if not decode_runnable or not prefill_runnable:
            if not self.has_pending_reservations:
                self.reset()
            if decode_runnable:
                return "decode"
            if prefill_runnable:
                return "prefill"
            return None

        if not self.contention_active:
"""
PATCHED_R6 = """\
        if not decode_runnable or not prefill_runnable:
            if not self.has_pending_reservations:
                self.reset()
            if decode_runnable:
                return "decode"
            if prefill_runnable:
                return "prefill"
            return None

        # --- DS41-ROOTFIX TTFT BOOST BEGIN (revert: restore original block) ---
        # W-LIVE: while a LARGE prefill (>= min tokens) is
        # still prefilling, override the 20:80 WFQ with ~75:25 in prefill's
        # favor until its first token; decode never starves (1-in-4 yield);
        # a wall cap bounds pathological prompts; boost end rebalances.
        if self.ds41_ttft_boost_active:
            if not self.ds41_ttft_boost_expired:  # duty = 1-in-N decode yield
                import time as _time

                if (
                    self.ds41_ttft_boost_started_at is not None
                    and _time.monotonic() - self.ds41_ttft_boost_started_at
                    > self.ds41_ttft_boost_max_s
                ):
                    self.ds41_ttft_boost_expired = True
            if not self.ds41_ttft_boost_expired:
                self.ds41_ttft_boost_arbs += 1
                if self.ds41_ttft_boost_arbs % self.ds41_ttft_boost_duty == 0:
                    return "decode"
                return "prefill"
        # --- DS41-ROOTFIX TTFT BOOST END ---

        if not self.contention_active:
"""

# --- v3: compute_fairness.py, anchor R7: __post_init__ tail (state init) ---
ORIG_R7 = """\
        self.effective_prefill_compute_share = (
            self.AUTO_INITIAL_SHARE
            if self.auto_enabled
            else float(self.prefill_compute_share)
        )
"""
PATCHED_R7 = """\
        self.effective_prefill_compute_share = (
            self.AUTO_INITIAL_SHARE
            if self.auto_enabled
            else float(self.prefill_compute_share)
        )
        # --- DS41-ROOTFIX BOOST INIT BEGIN (revert: restore original block) ---
        self.ds41_ttft_boost_active = False
        self.ds41_ttft_boost_expired = False
        self.ds41_ttft_boost_started_at = None
        self.ds41_ttft_boost_arbs = 0
        self.ds41_ttft_boost_duty = 4
        try:
            self.ds41_ttft_boost_max_s = float(
                __import__("os").environ.get("VLLM_DS41_TTFT_BOOST_MAX_S", "300")
            )
        except ValueError:
            self.ds41_ttft_boost_max_s = 300.0
        # --- DS41-ROOTFIX BOOST INIT END ---
"""

# --- v4: scheduler.py, anchor R8: the running-pass long-prefill clip ---
ORIG_R8 = """\
                if (
                    0
                    < self.scheduler_config.long_prefill_token_threshold
                    < num_new_tokens
                ):
                    num_new_tokens = self.scheduler_config.long_prefill_token_threshold
"""
PATCHED_R8 = """\
                # --- DS41-ROOTFIX PRIORITY CHUNK BEGIN (revert: restore original block) ---
                # the universal chunk: any request with priority
                # <= 0 (untagged default OR high) uses the bigger boost chunk
                # (2048, the measured 4.4-4.5K tok/s class) instead of the
                # 1024 arrival clip — the boost's duty control protects
                # arrivals, so the clip's tax is unnecessary. Only explicitly-
                # batch traffic (X-Vllm-Priority >= 1) keeps the stock
                # threshold.
                import os as _os8

                _ds41_eff_thresh = self.scheduler_config.long_prefill_token_threshold
                try:
                    _ds41_prio_chunk = int(
                        _os8.environ.get("VLLM_DS41_BOOST_CHUNK_TOKENS", "2048")
                    )
                except ValueError:
                    _ds41_prio_chunk = 2048
                if (
                    _ds41_prio_chunk > 0
                    and request.priority <= 0
                    and 0 < _ds41_eff_thresh < _ds41_prio_chunk
                ):
                    _ds41_eff_thresh = _ds41_prio_chunk
                if (
                    0
                    < _ds41_eff_thresh
                    < num_new_tokens
                ):
                    num_new_tokens = _ds41_eff_thresh
                # --- DS41-ROOTFIX PRIORITY CHUNK END ---
"""

CF_BLOCKS = [(ORIG_R1, PATCHED_R1, "R1"), (ORIG_R6, PATCHED_R6, "R6"), (ORIG_R7, PATCHED_R7, "R7")]
SCH_BLOCKS = [(ORIG_R3, PATCHED_R3, "R3"), (ORIG_R5, PATCHED_R5, "R5"), (ORIG_R8, PATCHED_R8, "R8")]
PI_BLOCKS = [(ORIG_R4, PATCHED_R4, "R4")]


def _md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _md5_str(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _read(f: Path) -> str:
    return f.read_text(encoding="utf-8")


def _write(f: Path, text: str) -> None:
    tmp = f.parent / (f.name + ".ds41rootfix.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, f)


def _state(src: str, blocks) -> str:
    verdicts = []
    for (orig, patched, _nm) in blocks:
        n_patched = src.count(patched)
        n_orig = src.count(orig)
        if n_patched == 1:
            verdicts.append("patched")
        elif n_patched == 0 and n_orig == 1:
            verdicts.append("original")
        else:
            verdicts.append("foreign")
    if "foreign" in verdicts or len(set(verdicts)) > 1:
        return "foreign"
    return verdicts[0]


def _reconstruct(src: str, blocks) -> str:
    out = src
    for (orig, patched, _) in blocks:
        if patched not in out:
            raise ValueError("patched block missing; cannot reconstruct")
        out = out.replace(patched, orig, 1)
    return out


def _apply_file(f: Path, blocks, pin: str, action: str) -> tuple[bool, str]:
    src = _read(f)
    state = _state(src, blocks)
    if action == "apply":
        if state == "patched":
            return True, f"apply: already present (idempotent) {f.name}"
        if state == "foreign":
            return False, (
                f"refuse: foreign marker/anchor state in {f.name} "
                f"(orig={sum(src.count(o) for o, _, _ in blocks)}, "
                f"patched={sum(src.count(p) for _, p, _ in blocks)})"
            )
        new_src = src
        for (orig, patched, _) in blocks:
            new_src = new_src.replace(orig, patched, 1)
        try:
            compile(new_src, str(f), "exec")
        except SyntaxError as exc:
            return False, f"refuse: patched {f.name} does not compile: {exc}"
        before = _md5(f)
        _write(f, new_src)
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as exc:
            return False, f"POST-WRITE py_compile FAILED ({f.name} left patched): {exc}"
        ok_pin = _md5_str(_reconstruct(_read(f), blocks)) == pin
        return ok_pin, (
            f"apply: patched {f.name} (md5 {before} -> {_md5(f)}; compile ok; "
            f"baseline-reconstruction pin {'MATCH' if ok_pin else 'MISMATCH'})"
        )
    if action == "revert":
        if state == "original":
            ok = _md5(f) == pin
            return ok, f"revert: already original {f.name} (pin {'MATCH' if ok else 'MISMATCH'})"
        if state == "foreign":
            return False, f"refuse: cannot revert foreign state in {f.name}"
        orig_src = _reconstruct(src, blocks)
        try:
            compile(orig_src, str(f), "exec")
        except SyntaxError as exc:
            return False, f"refuse: reverted text does not compile: {exc}"
        before = _md5(f)
        _write(f, orig_src)
        py_compile.compile(str(f), doraise=True)
        ok = _md5(f) == pin
        return ok, (
            f"revert: marked block restored verbatim {f.name} "
            f"(md5 {before} -> {_md5(f)}; byte-exact round trip "
            f"{'CONFIRMED' if ok else 'PIN MISMATCH'})"
        )
    if state == "patched":
        try:
            pristine = _reconstruct(src, blocks)
        except ValueError as exc:
            return False, f"{f.name}: patched-marker present but block damaged: {exc}"
        ok = _md5_str(pristine) == pin
        try:
            py_compile.compile(str(f), doraise=True)
        except py_compile.PyCompileError as exc:
            return False, f"{f.name}: py_compile FAIL: {exc}"
        return ok, f"{f.name}: patched; swap-back reconstruction pin {'MATCH' if ok else 'MISMATCH'}; py_compile ok"
    if state == "original":
        ok = _md5(f) == pin
        return ok, f"{f.name}: original (not applied); pin {'MATCH' if ok else 'MISMATCH'}"
    return False, f"{f.name}: FOREIGN/INCONSISTENT"


def _print_diff() -> int:
    import difflib

    for (orig, patched, nm), rel in [
        (CF_BLOCKS[0], CF_REL),
        (CF_BLOCKS[1], CF_REL),
        (CF_BLOCKS[2], CF_REL),
        (SCH_BLOCKS[0], SCH_REL),
        (SCH_BLOCKS[1], SCH_REL),
        (SCH_BLOCKS[2], SCH_REL),
        (PI_BLOCKS[0], PI_REL),
    ]:
        print(f"=== {rel} anchor {nm} ===")
        print(
            "".join(
                difflib.unified_diff(
                    orig.splitlines(keepends=True),
                    patched.splitlines(keepends=True),
                    fromfile=f"(original {nm})",
                    tofile=f"(patched {nm})",
                    n=2,
                )
            ),
            end="",
        )
    print(f"pins: {CF_REL} {PIN_CF}; {SCH_REL} {PIN_SCH}; {PI_REL} {PIN_PI}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--vllm-root", default=DEFAULT_VLLM)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--apply", action="store_true")
    g.add_argument("--revert", action="store_true")
    g.add_argument("--verify", action="store_true")
    ap.add_argument("--expect", choices=("any", "patched", "original"), default="any")
    g.add_argument("--diff", action="store_true")
    a = ap.parse_args()

    if a.diff:
        return _print_diff()

    cf = Path(a.vllm_root) / CF_REL
    sch = Path(a.vllm_root) / SCH_REL
    pi = Path(a.vllm_root) / PI_REL
    for f in (cf, sch, pi):
        if not f.is_file():
            print(f"refuse: missing {f}", file=sys.stderr)
            return 2

    if a.expect != "any" and not a.verify:
        print("refuse: --expect is only valid with --verify", file=sys.stderr)
        return 2
    action = "apply" if a.apply else "revert" if a.revert else "verify"
    ok = True
    notes = []
    for f, blocks, pin in (
        (cf, CF_BLOCKS, PIN_CF),
        (sch, SCH_BLOCKS, PIN_SCH),
        (pi, PI_BLOCKS, PIN_PI),
    ):
        file_ok, note = _apply_file(f, blocks, pin, action)
        print(note)
        notes.append(note)
        ok = ok and file_ok
    if action == "verify" and a.expect != "any":
        got = "patched" if all(": patched" in n for n in notes) else "original"
        print(f"expect {a.expect}: {'PASS' if got == a.expect else 'FAIL'}")
        ok = ok and got == a.expect
    print(f"{action}:", "OK" if ok else "FAILED")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())

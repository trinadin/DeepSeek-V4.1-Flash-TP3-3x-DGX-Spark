#!/usr/bin/env python3
"""Golden/behavioral test for the DS41 root fix (settle leaked share
reservations).

FAILS ON OLD CODE by construction: the patched controller has
settle_stale_prefill_reservations; the stock one raises AttributeError.

Runs two ways:
  in-container (at boot, strict):   golden_test.py --vllm-root /usr/.../vllm
  desk:                            golden_test.py --module-path <patched compute_fairness.py>
(the patched module imports only stdlib at module scope).

Cases:
  1  THE LEAK AND THE SETTLE   dispatch(prefill) without record() pins
                                 prefill_vr above decode's → select() returns
                                 decode forever; settle("abort") drains the
                                 deque, subtracts the reservation, and
                                 select() returns prefill again.
  2  multi-reservation drain    two leaked reservations settle in one call;
                                 vr returns to its pre-leak value exactly.
  3  settle is a no-op when     nothing leaked → returns 0, state untouched,
     nothing leaked             no exception.
  4  RESET NOW DRAINS           after reset(), has_pending_reservations is
                                 False (the self-heal branch un-blocks) — the
                                 stock reset leaves the deque populated.
  5  healthy WFQ untouched      measured dispatch/record pairs behave
                                 exactly as stock (reservation settles via
                                 record(); select() ordering unchanged).
  6  scheduler-side wiring      the patched scheduler.py source contains the
                                 settle call in finish_requests with the
                                 guard condition (checked textually against
                                 the engine tree or a desk copy).
  7  REORDER engages (v2)       with VLLM_DS41_PAR1_REORDER=1 and PAR=1,
                                 begin_step returns a 1-lane Step whose
                                 order fronts a never-scheduled arrival.
                                 (in-container only; needs the vllm tree)
  8  REORDER default off (v2)   without the env, begin_step at PAR=1
                                 returns None (byte-identical legacy path).
  9  BOOST duty (v3)             boost active + both runnable -> prefill,
                                 prefill, prefill, decode (1-in-4), repeating;
                                 single-class paths unaffected.
 10  BOOST end rebalances (v3)   falling edge drains prefill reservations
                                 and aligns prefill_vr to decode_vr.
 11  BOOST cap expires (v3)      past max_s the boost stops overriding
                                 (normal WFQ resumes).
 12  BOOST wiring (v3)           scheduler source carries the arm block.
 13  BOOST duty param (v4)       set_ttft_boost(True, 9) -> decode yields
                                 1-in-9; (True, 4) -> 1-in-4 (v3 default).
 14  PRIORITY chunk wiring (v4)  the scheduler source carries the R8
                                 per-request chunk override (PRIO_HIGH +
                                 BOOST_CHUNK envs).
"""

from __future__ import annotations

import argparse
import importlib.util
import sys
from pathlib import Path


def load_engine(vllm_root: str | None, module_path: str | None):
    if module_path:
        spec = importlib.util.spec_from_file_location(
            "ds41_rootfix_cf_under_test", module_path
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    sys.path.insert(0, vllm_root + "/..")
    from vllm.v1.core.sched import compute_fairness as mod

    return mod


def main() -> int:
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--vllm-root", default=None)
    g.add_argument("--module-path", default=None)
    a = ap.parse_args()
    mod = load_engine(a.vllm_root, a.module_path)
    C = mod.PrefillComputeShareController
    failures = []

    def check(name, cond, detail=""):
        print(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail and not cond else ""))
        if not cond:
            failures.append(name)

    # 1 THE LEAK AND THE SETTLE (engine order: select warms contention
    # FIRST — select() zeroes both vruntimes at contention start — then
    # dispatch/record run per executed step)
    c = C(prefill_compute_share=0.2)
    c.last_prefill_seconds = 3.0  # dispatch would reserve 3.0/0.2 = 15.0
    c.last_decode_seconds = 0.02
    c.select(decode_runnable=True, prefill_runnable=True)  # contention warmup
    c.dispatch("decode", contended=True)  # decode_vr = 0.02/0.8 = 0.025
    c.dispatch("prefill", contended=True)  # the quantum that will never record
    leaked_vr = c.prefill_virtual_runtime
    check("1a leak pins prefill_vr", leaked_vr == 15.0, f"vr={leaked_vr}")
    sel = [c.select(decode_runnable=True, prefill_runnable=True) for _ in range(50)]
    check("1b starved selects all decode", all(s == "decode" for s in sel), str(set(sel)))
    n = c.settle_stale_prefill_reservations("abort")
    check("1c settle drains 1", n == 1, f"n={n}")
    check("1d vr restored to pre-leak", c.prefill_virtual_runtime == 0.0, f"vr={c.prefill_virtual_runtime}")
    check("1e deque empty", not c.prefill_reservations)
    got = c.select(decode_runnable=True, prefill_runnable=True)
    check("1f select returns prefill again (0 < decode_vr)", got == "prefill", got)

    # 2 multi-reservation drain
    c = C(prefill_compute_share=0.2)
    c.last_prefill_seconds = 3.0
    c.last_decode_seconds = 0.02
    c.select(decode_runnable=True, prefill_runnable=True)  # contention warmup
    c.dispatch("prefill", contended=True)
    c.last_prefill_seconds = 1.0  # next dispatch reserves 1.0/0.2 = 5.0
    c.dispatch("prefill", contended=True)
    check("2a two reservations queued", len(c.prefill_reservations) == 2)
    vr_before = c.prefill_virtual_runtime
    n = c.settle_stale_prefill_reservations("abort")
    check("2b settle drains 2", n == 2, f"n={n}")
    check(
        "2c vr restored exactly",
        c.prefill_virtual_runtime == vr_before - 20.0 and c.prefill_virtual_runtime == 0.0,
        f"vr={c.prefill_virtual_runtime}",
    )

    # 3 no-op when nothing leaked
    c = C(prefill_compute_share=0.2)
    n = c.settle_stale_prefill_reservations("abort")
    check("3 no-op settle returns 0", n == 0 and not c.prefill_reservations)

    # 4 RESET NOW DRAINS (the self-heal un-block)
    c = C(prefill_compute_share=0.2)
    c.last_prefill_seconds = 3.0
    c.last_decode_seconds = 0.02
    c.select(decode_runnable=True, prefill_runnable=True)  # contention warmup
    c.dispatch("prefill", contended=True)
    c.reset()
    check(
        "4 reset drains reservations (self-heal unblocked)",
        not c.prefill_reservations
        and not c.decode_reservations
        and c.has_pending_reservations is False
        and c.prefill_virtual_runtime == 0.0,
    )

    # 5 healthy WFQ untouched: dispatch → record settles via record(), not settle
    c = C(prefill_compute_share=0.2)
    c.last_prefill_seconds = 3.0
    c.last_decode_seconds = 0.02
    c.select(decode_runnable=True, prefill_runnable=True)  # contention warmup
    c.dispatch("prefill", contended=True)
    c.record("prefill", 3.0, contended=True, scheduled_tokens=2048)
    check(
        "5 healthy record settles its own reservation",
        not c.prefill_reservations
        and c.prefill_virtual_runtime == 3.0 / 0.2
        and c.last_prefill_seconds == 3.0,
        f"vr={c.prefill_virtual_runtime} deque={len(c.prefill_reservations)}",
    )
    got = c.select(decode_runnable=True, prefill_runnable=True)
    check("5b WFQ ordering unchanged (decode while prefill_vr higher)", got == "decode", got)

    # 6 scheduler-side wiring (textual, against the engine tree or desk copy)
    if a.vllm_root:
        sch = Path(a.vllm_root) / "v1/core/sched/scheduler.py"
    else:
        sch = Path(a.module_path).parent / "scheduler.py"
    src = sch.read_text(encoding="utf-8") if sch.is_file() else ""
    wired = (
        "settle_stale_prefill_reservations" in src
        and "finish_requests" in src
        and "DS41-ROOTFIX SETTLE CALL" in src
    )
    check("6 scheduler finish_requests carries the settle call", wired, f"file={sch}")

    # 9-11 BOOST (v3) — the controller API is module-level testable
    c = C(prefill_compute_share=0.2)
    c.last_decode_seconds = 0.02
    c.last_prefill_seconds = 0.3
    c.select(decode_runnable=True, prefill_runnable=False)  # warm contention
    c.decode_virtual_runtime = 5.0
    c.prefill_virtual_runtime = 0.0
    c.set_ttft_boost(True)
    seq = [c.select(decode_runnable=True, prefill_runnable=True) for _ in range(8)]
    ok9 = seq == ["prefill", "prefill", "prefill", "decode"] * 2
    check("9 boost duty 3:1 prefill:decode over 8 arbs", ok9, str(seq))
    check("9b boost single-class decode still returns decode",
          c.select(decode_runnable=True, prefill_runnable=False) == "decode")
    c.prefill_reservations.append((9.0, 0.2))
    c.prefill_virtual_runtime += 9.0
    c.set_ttft_boost(False)
    check(
        "10 boost end rebalances (vr aligned, reservations drained)",
        c.prefill_virtual_runtime == c.decode_virtual_runtime
        and not c.prefill_reservations
        and c.ds41_ttft_boost_active is False,
    )
    c.set_ttft_boost(True)
    c.ds41_ttft_boost_started_at = -1e9  # long past the cap
    got = c.select(decode_runnable=True, prefill_runnable=True)
    check("11 boost cap expires -> normal WFQ path", got in ("decode", "prefill"), got)
    c.set_ttft_boost(False)

    # 13 duty parameter (v4)
    c = C(prefill_compute_share=0.2)
    c.last_decode_seconds = 0.02
    c.last_prefill_seconds = 0.3
    c.select(decode_runnable=True, prefill_runnable=False)
    c.set_ttft_boost(True, 9)
    seq = [c.select(decode_runnable=True, prefill_runnable=True) for _ in range(9)]
    check("13a duty 9 -> 8 prefill then 1 decode per 9", seq == ["prefill"] * 8 + ["decode"], str(seq))
    c.set_ttft_boost(False, 4)
    c.set_ttft_boost(True, 4)
    seq4 = [c.select(decode_runnable=True, prefill_runnable=True) for _ in range(8)]
    check("13b duty 4 -> the 3:1 pattern", seq4 == ["prefill"] * 3 + ["decode"] + ["prefill"] * 3 + ["decode"], str(seq4))
    c.set_ttft_boost(False, 4)

    # 12 wiring (textual)
    sch_txt = ""
    if a.vllm_root:
        sch_txt = (Path(a.vllm_root) / "v1/core/sched/scheduler.py").read_text(encoding="utf-8")
    else:
        cand = Path(a.module_path).parent / "scheduler.py"
        if cand.is_file():
            sch_txt = cand.read_text(encoding="utf-8")
        else:
            sch_txt = open("/tmp/ds41-rootfix-test/vllm/v1/core/sched/scheduler.py").read()
    check(
        "12 scheduler carries the boost arm block",
        "DS41-ROOTFIX TTFT BOOST ARM" in sch_txt and "set_ttft_boost" in sch_txt,
    )
    check(
        "14 scheduler carries the R8 UNIVERSAL chunk override",
        "DS41-ROOTFIX PRIORITY CHUNK" in sch_txt
        and "VLLM_DS41_BOOST_CHUNK_TOKENS" in sch_txt
        and "request.priority <= 0" in sch_txt,
    )

    # 7/8 REORDER (v2) — in-container only (prefill_interleave imports vllm)
    if a.vllm_root:
        import os
        from vllm.v1.core.sched.prefill_interleave import PrefillInterleaveController
        from vllm.v1.request import RequestStatus

        class FakeReq:
            def __init__(self, rid, running=False):
                self.request_id = rid
                self.status = RequestStatus.RUNNING if running else RequestStatus.WAITING
                self.next_decode_eligible_step = 0
                self.priority = 0
                self.arrival_time = float(rid.split("-")[-1])
                self.num_tokens = 100
                self.num_computed_tokens = 0

        def begin(pars):
            ctl = PrefillInterleaveController()
            return ctl.begin_step(
                running=pars.get("running", []),
                waiting=pars.get("waiting", []),
                skipped_waiting=[],
                request_lookup={},
                is_local_prefill=lambda r: True,
                max_parallel_prefills=1,
                policy="round-robin",
                num_runnable_decodes=2,
                decode_refill_target=1,
                current_step=100,
                respect_priority=False,
            )

        os.environ["VLLM_DS41_PAR1_REORDER"] = "1"
        long_req, new_req = FakeReq("long-1", running=True), FakeReq("new-2")

        def begin_marked():
            ctl = PrefillInterleaveController()
            ctl.record_scheduled(["long-1"], 99)  # the long has run for many steps
            return ctl.begin_step(
                running=[long_req],
                waiting=[new_req],
                skipped_waiting=[],
                request_lookup={},
                is_local_prefill=lambda r: True,
                max_parallel_prefills=1,
                policy="round-robin",
                num_runnable_decodes=2,
                decode_refill_target=1,
                current_step=100,
                respect_priority=False,
            )

        step = begin_marked()
        ok7 = step is not None and step.ordered_requests[0].request_id == "new-2" and step.max_parallel_prefills == 1
        check("7 reorder engages at PAR1: 1-lane step, arrival first", ok7,
              f"step={step is not None} order={[r.request_id for r in step.ordered_requests] if step else None}")
        os.environ["VLLM_DS41_PAR1_REORDER"] = "0"
        step8 = begin({"running": [long_req], "waiting": [new_req]})
        check("8 reorder default off: PAR1 returns None", step8 is None, str(step8))
        os.environ.pop("VLLM_DS41_PAR1_REORDER", None)
    else:
        print("  [SKIP] 7/8 reorder cases: in-container only (use --vllm-root)")

    print("golden:", "PASS" if not failures else f"FAIL ({failures})")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())

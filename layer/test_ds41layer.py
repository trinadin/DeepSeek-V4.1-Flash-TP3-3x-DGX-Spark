#!/usr/bin/env python3
"""Unit tests for the memory layer; no vLLM, container or box required.

Run: python3 layer/test_ds41layer.py
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import types
import unittest

os.environ["DS41_LAYER_TEST"] = "1"
os.environ["DS41_TRIM"] = "0"
os.environ["DS41_ADMIT"] = "1"
os.environ["DS41_LAYER_NO_APP"] = "1"
os.environ["DS41_ADMIT_FLOOR_MIB"] = "1000"
os.environ["DS41_ADMIT_MAX_WAIT_S"] = "0.05"
os.environ["DS41_ADMIT_POLL_MS"] = "10"

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ds41layer  # noqa: E402


class FakeApp:
    def __init__(self):
        self.calls = 0
        self.middleware = []
        self.added = []

    def add_middleware(self, cls):
        self.middleware.append(cls)

    async def __call__(self, scope, receive, send):
        self.calls += 1


class NoAddApp(FakeApp):
    def add_middleware(self, cls):
        raise RuntimeError("stack already built")


def run(coro):
    return asyncio.run(coro)


def reset_retention_state(alpha=0.0, max_mib=32.0, recover_mib=32.0, idle_s=60.0):
    """Reset the retention ledger and set its test switches."""
    ds41layer._retention_queue.clear()
    ds41layer._retention_mib = 0.0
    ds41layer._retention_charged_mib = 0.0
    ds41layer._retention_peak_mib = 0.0
    ds41layer._retention_retired_mib = 0.0
    ds41layer._retention_evicted_mib = 0.0
    ds41layer._retention_idle_low_mib = None
    ds41layer._retention_idle_rise_since = None
    ds41layer.ADMIT_RETENTION_ALPHA = alpha
    ds41layer.ADMIT_RETENTION_MAX_MIB = max_mib
    ds41layer.ADMIT_RETENTION_RECOVER_MIB = recover_mib
    ds41layer.ADMIT_RETENTION_IDLE_S = idle_s
    ds41layer.RETENTION_ENABLED = alpha > 0.0 and max_mib > 0.0


def reset_scheduler_state(
    backfill=False,
    relief_mib=0.0,
    relief_after_s=300.0,
    relief_active=False,
    aged_gate=False,
    head_gate_s=1200.0,
):
    """Reset the backfill/relief/gate switches and counters."""
    ds41layer.ADMIT_BACKFILL = backfill
    ds41layer.ADMIT_FLOOR_RELIEF_MIB = relief_mib
    ds41layer.ADMIT_RELIEF_AFTER_S = relief_after_s
    ds41layer.RELIEF_ENABLED = relief_mib > 0.0
    ds41layer.ADMIT_RELIEF_ACTIVE = relief_active
    ds41layer.ADMIT_AGED_GATE = aged_gate
    ds41layer.ADMIT_HEAD_GATE_S = head_gate_s
    ds41layer.AGED_GATE_ENABLED = aged_gate and backfill and ds41layer.RELIEF_ENABLED
    ds41layer.HEAD_GATE_S = max(head_gate_s, relief_after_s)
    ds41layer._admit_backfill_count = 0
    ds41layer._admit_relief_count = 0
    ds41layer._admit_relief_active_count = 0
    ds41layer._admit_gate_blocks = 0


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.orig_avail = ds41layer._avail_mib
        self.orig_install = ds41layer.install_admission
        self.orig_retention = (
            ds41layer.ADMIT_RETENTION_ALPHA,
            ds41layer.ADMIT_RETENTION_MAX_MIB,
            ds41layer.ADMIT_RETENTION_RECOVER_MIB,
            ds41layer.ADMIT_RETENTION_IDLE_S,
            ds41layer.RETENTION_ENABLED,
        )
        self.orig_scheduler = (
            ds41layer.ADMIT_BACKFILL,
            ds41layer.ADMIT_FLOOR_RELIEF_MIB,
            ds41layer.ADMIT_RELIEF_AFTER_S,
            ds41layer.RELIEF_ENABLED,
            ds41layer.ADMIT_RELIEF_ACTIVE,
            ds41layer.ADMIT_AGED_GATE,
            ds41layer.ADMIT_HEAD_GATE_S,
            ds41layer.AGED_GATE_ENABLED,
            ds41layer.HEAD_GATE_S,
        )
        reset_retention_state()
        reset_scheduler_state()
        ds41layer._admitting_inflight_mib = 0.0
        ds41layer._admitting_inflight_count = 0
        ds41layer._admit_waiters.clear()
        ds41layer._admit_wait_count = 0
        ds41layer._admit_timeout_count = 0
        ds41layer._admit_backfill_count = 0
        ds41layer._admit_relief_count = 0
        ds41layer._admit_relief_active_count = 0
        ds41layer._admit_gate_blocks = 0
        ds41layer._admit_completed_count = 0
        ds41layer._admit_longest_wait_ms = 0.0
        ds41layer._trim_wait_count = 0
        ds41layer._last_wait_trim = 0.0

    def tearDown(self):
        ds41layer._avail_mib = self.orig_avail
        ds41layer.install_admission = self.orig_install
        ds41layer._admitting_inflight_mib = 0.0
        ds41layer._admitting_inflight_count = 0
        ds41layer._admit_waiters.clear()
        ds41layer._admit_wait_count = 0
        ds41layer._admit_timeout_count = 0
        ds41layer._admit_completed_count = 0
        ds41layer._admit_longest_wait_ms = 0.0
        ds41layer._trim_wait_count = 0
        ds41layer._last_wait_trim = 0.0
        reset_retention_state()
        reset_scheduler_state()
        (
            ds41layer.ADMIT_RETENTION_ALPHA,
            ds41layer.ADMIT_RETENTION_MAX_MIB,
            ds41layer.ADMIT_RETENTION_RECOVER_MIB,
            ds41layer.ADMIT_RETENTION_IDLE_S,
            ds41layer.RETENTION_ENABLED,
        ) = self.orig_retention
        (
            ds41layer.ADMIT_BACKFILL,
            ds41layer.ADMIT_FLOOR_RELIEF_MIB,
            ds41layer.ADMIT_RELIEF_AFTER_S,
            ds41layer.RELIEF_ENABLED,
            ds41layer.ADMIT_RELIEF_ACTIVE,
            ds41layer.ADMIT_AGED_GATE,
            ds41layer.ADMIT_HEAD_GATE_S,
            ds41layer.AGED_GATE_ENABLED,
            ds41layer.HEAD_GATE_S,
        ) = self.orig_scheduler

    def test_room_high_does_not_wait(self):
        ds41layer._avail_mib = lambda: 5000.0
        self.assertEqual(run(ds41layer._wait_for_room()), 0.0)

    def test_low_then_room_waits_and_returns(self):
        values = iter([500.0, 500.0, 2000.0])
        ds41layer._avail_mib = lambda: next(values, 2000.0)
        held = run(ds41layer._wait_for_room())
        self.assertGreaterEqual(held, 0.01)

    def test_low_forever_is_bounded(self):
        ds41layer._avail_mib = lambda: 500.0
        held = run(ds41layer._wait_for_room())
        self.assertLess(held, 0.5)
        self.assertGreaterEqual(held, 0.03)

    def test_unreadable_meminfo_fails_open(self):
        ds41layer._avail_mib = lambda: -1.0
        self.assertEqual(run(ds41layer._wait_for_room()), 0.0)
        admitted, held = run(ds41layer._acquire_admit_slot(50.0))
        self.assertTrue(admitted)
        self.assertLess(held, 0.01)
        self.assertEqual(ds41layer._admitting_inflight_mib, 50.0)
        ds41layer._release_admit_slot(50.0)

    def test_request_reserve_scales_with_body_size(self):
        scope_2m = {"type": "http", "headers": [(b"content-length", b"2097152")]}
        self.assertAlmostEqual(ds41layer._request_reserve_mib(scope_2m), 512.0)
        scope_small = {"type": "http", "headers": [(b"content-length", b"1000")]}
        self.assertLess(ds41layer._request_reserve_mib(scope_small), 1.0)
        self.assertEqual(ds41layer._request_reserve_mib({"type": "http"}), 1024.0)

    def test_second_large_request_waits_for_headroom_reservation(self):
        values = iter([1500.0, 1500.0, 2000.0, 2000.0, 2000.0])
        ds41layer._avail_mib = lambda: next(values, 2000.0)
        admitted, held = run(ds41layer._acquire_admit_slot(500.0))
        self.assertTrue(admitted)
        self.assertLess(held, 0.01)
        self.assertEqual(ds41layer._admitting_inflight_mib, 500.0)
        admitted, held = run(ds41layer._acquire_admit_slot(500.0))
        self.assertTrue(admitted)
        self.assertGreater(held, 0.01)
        self.assertEqual(ds41layer._admitting_inflight_mib, 1000.0)
        ds41layer._release_admit_slot(500.0)
        self.assertEqual(ds41layer._admitting_inflight_mib, 500.0)

    def test_slot_released_after_request_returns(self):
        ds41layer._avail_mib = lambda: 5000.0
        app = FakeApp()
        mw = ds41layer.AdmitMiddleware(app)
        scope = {"type": "http", "path": "/v1/chat/completions",
                 "headers": [(b"content-length", b"1048576")]}
        run(mw(scope, None, None))
        self.assertEqual(app.calls, 1)
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)

    def test_timeout_makes_a_503_without_reserving(self):
        ds41layer._avail_mib = lambda: 500.0
        app = FakeApp()
        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "path": "/v1/chat/completions"}
        run(ds41layer.AdmitMiddleware(app)(scope, None, send))
        self.assertEqual(app.calls, 0)
        self.assertEqual(sent[0]["status"], 503)
        self.assertEqual(dict(sent[0]["headers"])[b"retry-after"], b"5")
        body = json.loads(sent[1]["body"])
        self.assertEqual(body["error"]["type"], "admission_timeout")
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)
        self.assertEqual(ds41layer._admitting_inflight_count, 0)
        self.assertEqual(ds41layer._admit_timeout_count, 1)
        self.assertEqual(ds41layer._admit_wait_count, 1)
        self.assertGreaterEqual(ds41layer._admit_longest_wait_ms, 30.0)
        self.assertEqual(len(ds41layer._admit_waiters), 0)

    def test_fifo_waiters_and_no_barging(self):
        old_wait = ds41layer.ADMIT_MAX_WAIT_S
        ds41layer.ADMIT_MAX_WAIT_S = 1.0
        try:
            self._fifo_waiters_and_no_barging()
        finally:
            ds41layer.ADMIT_MAX_WAIT_S = old_wait

    def _fifo_waiters_and_no_barging(self):
        ds41layer._avail_mib = lambda: 1100.0
        admitted, _ = run(ds41layer._acquire_admit_slot(100.0))
        self.assertTrue(admitted)
        order = []

        async def scenario():
            async def waiter(name):
                got, _held = await ds41layer._acquire_admit_slot(100.0)
                if got:
                    order.append(name)
                return got

            first = asyncio.create_task(waiter("first"))
            await asyncio.sleep(0.02)
            second = asyncio.create_task(waiter("second"))
            await asyncio.sleep(0.04)
            self.assertEqual(order, [])
            ds41layer._release_admit_slot(100.0)
            newcomer = asyncio.create_task(waiter("newcomer"))
            await asyncio.sleep(0.05)
            self.assertEqual(order, ["first"])
            ds41layer._release_admit_slot(100.0)
            await asyncio.sleep(0.05)
            self.assertEqual(order, ["first", "second"])
            ds41layer._release_admit_slot(100.0)
            await asyncio.sleep(0.05)
            self.assertEqual(order, ["first", "second", "newcomer"])
            ds41layer._release_admit_slot(100.0)
            self.assertEqual(await asyncio.gather(first, second, newcomer), [True, True, True])

        run(scenario())
        self.assertEqual(len(ds41layer._admit_waiters), 0)
        self.assertEqual(ds41layer._admit_wait_count, 3)

    def test_own_reserve_is_counted_before_admission(self):
        # floor=1000, reserve=100: 1099 is not enough for the arrival's own 100.
        ds41layer._avail_mib = lambda: 1099.0
        admitted, _ = run(ds41layer._acquire_admit_slot(100.0))
        self.assertFalse(admitted)
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)
        ds41layer._avail_mib = lambda: 1100.0
        admitted, _ = run(ds41layer._acquire_admit_slot(100.0))
        self.assertTrue(admitted)
        self.assertEqual(ds41layer._admitting_inflight_mib, 100.0)
        ds41layer._release_admit_slot(100.0)

    def test_cancelled_waiter_is_removed(self):
        old_wait = ds41layer.ADMIT_MAX_WAIT_S
        ds41layer.ADMIT_MAX_WAIT_S = 1.0
        try:
            self._cancelled_waiter_is_removed()
        finally:
            ds41layer.ADMIT_MAX_WAIT_S = old_wait

    def _cancelled_waiter_is_removed(self):
        ds41layer._avail_mib = lambda: 1100.0
        admitted, _ = run(ds41layer._acquire_admit_slot(100.0))
        self.assertTrue(admitted)

        async def scenario():
            task = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.03)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            self.assertEqual(len(ds41layer._admit_waiters), 0)
            ds41layer._release_admit_slot(100.0)
            admitted, _ = await ds41layer._acquire_admit_slot(100.0)
            self.assertTrue(admitted)
            ds41layer._release_admit_slot(100.0)

        run(scenario())
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)
        self.assertEqual(ds41layer._admit_wait_count, 1)

    def test_waiter_triggers_trim_and_rechecks_without_sleeping(self):
        old_enabled = ds41layer.TRIM_ENABLED
        old_trim = ds41layer._trim
        calls = []
        ds41layer.TRIM_ENABLED = True
        ds41layer._avail_mib = lambda: 900.0

        def fake_trim():
            calls.append(1)
            ds41layer._avail_mib = lambda: 1100.0
            return 170.0, 2.0

        ds41layer._trim = fake_trim
        try:
            admitted, _held = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(admitted)
            self.assertEqual(len(calls), 1)
            self.assertEqual(ds41layer._trim_wait_count, 1)
            self.assertEqual(ds41layer._admitting_inflight_mib, 100.0)
            ds41layer._release_admit_slot(100.0)
        finally:
            ds41layer.TRIM_ENABLED = old_enabled
            ds41layer._trim = old_trim

    def test_waiter_trim_is_throttled(self):
        old_enabled = ds41layer.TRIM_ENABLED
        old_trim = ds41layer._trim
        calls = []
        ds41layer.TRIM_ENABLED = True
        ds41layer._avail_mib = lambda: 900.0
        ds41layer._trim = lambda: (calls.append(1), (0.0, 0.1))[1]
        try:
            admitted, _held = run(ds41layer._acquire_admit_slot(100.0))
            self.assertFalse(admitted)
            self.assertEqual(len(calls), 1)
            self.assertEqual(ds41layer._trim_wait_count, 1)
        finally:
            ds41layer.TRIM_ENABLED = old_enabled
            ds41layer._trim = old_trim

    def test_admission_state_endpoint_bypasses_queue(self):
        ds41layer._avail_mib = lambda: 5000.0
        app = FakeApp()
        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "path": "/v1/admission", "method": "GET"}
        run(ds41layer.AdmitMiddleware(app)(scope, None, send))
        self.assertEqual(app.calls, 0)
        self.assertEqual(sent[0]["status"], 200)
        body = json.loads(sent[1]["body"])
        for key in ("floor_mib", "reserve_per_mib", "reserve_max_mib",
                    "inflight_reserve_mib", "busy_count", "waiters",
                    "wait_count", "timeout_count", "longest_wait_ms",
                    "wait_trim_count"):
            self.assertIn(key, body)
        self.assertEqual(body["waiters"], 0)
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)

    def test_generation_paths_held_only_when_low(self):
        ds41layer._avail_mib = lambda: 500.0
        app = FakeApp()
        sent = []

        async def send(message):
            sent.append(message)

        mw = ds41layer.AdmitMiddleware(app)
        scope = {"type": "http", "path": "/v1/chat/completions"}
        run(mw(scope, None, send))
        self.assertEqual(app.calls, 0)
        self.assertEqual(sent[0]["status"], 503)
        self.assertIn(b"retry-after", dict(sent[0]["headers"]))
        body = json.loads(sent[1]["body"])
        self.assertEqual(body["error"]["type"], "admission_timeout")
        self.assertIn("ds41_admit_held_ms", scope["state"])

    def test_health_is_never_held(self):
        ds41layer._avail_mib = lambda: 500.0
        app = FakeApp()
        mw = ds41layer.AdmitMiddleware(app)
        scope = {"type": "http", "path": "/health"}
        run(mw(scope, None, None))
        self.assertEqual(app.calls, 1)
        self.assertNotIn("ds41_admit_held_ms", scope.get("state", {}))

    def test_install_prefers_middleware(self):
        app = FakeApp()
        out = ds41layer.install_admission(app)
        self.assertIs(out, app)
        self.assertEqual(app.middleware, [ds41layer.AdmitMiddleware])

    def test_install_wraps_when_stack_is_built(self):
        app = NoAddApp()
        out = ds41layer.install_admission(app)
        self.assertIsInstance(out, ds41layer.AdmitMiddleware)
        self.assertIs(out.app, app)

    def test_build_app_hook_wraps_once(self):
        app_mod = types.ModuleType("vllm.entrypoints.launchers.app")
        built = []

        def original_build_app(*args, **kwargs):
            app = FakeApp()
            built.append(app)
            return app

        app_mod.build_app = original_build_app
        vllm = types.ModuleType("vllm")
        entry = types.ModuleType("vllm.entrypoints")
        launchers = types.ModuleType("vllm.entrypoints.launchers")
        vllm.entrypoints = entry
        entry.launchers = launchers
        launchers.app = app_mod
        for name, mod in {
            "vllm": vllm,
            "vllm.entrypoints": entry,
            "vllm.entrypoints.launchers": launchers,
            "vllm.entrypoints.launchers.app": app_mod,
        }.items():
            sys.modules[name] = mod
        try:
            self.assertTrue(ds41layer.patch_build_app())
            self.assertFalse(ds41layer.patch_build_app())
            out = app_mod.build_app()
            self.assertEqual(len(built), 1)
            self.assertEqual(built[0].middleware, [ds41layer.AdmitMiddleware])
            self.assertIs(out, built[0])
        finally:
            for name in (
                "vllm.entrypoints.launchers.app",
                "vllm.entrypoints.launchers",
                "vllm.entrypoints",
                "vllm",
            ):
                sys.modules.pop(name, None)

    def test_disarmed_admission_passes_through(self):
        old = ds41layer.ADMIT_ENABLED
        ds41layer.ADMIT_ENABLED = False
        try:
            app = FakeApp()
            out = ds41layer.install_admission(app)
            self.assertIs(out, app)
            self.assertEqual(app.middleware, [])
        finally:
            ds41layer.ADMIT_ENABLED = old

    # --- retention reservation ---------------------------------------------------

    def _finish(self, reserve_mib):
        """Admit and finish one request with a 5000 MiB room test world."""
        old_avail = ds41layer._avail_mib
        ds41layer._avail_mib = lambda: 5000.0
        try:
            admitted, _ = run(ds41layer._acquire_admit_slot(reserve_mib))
            self.assertTrue(admitted)
            ds41layer._release_admit_slot(reserve_mib)
        finally:
            ds41layer._avail_mib = old_avail

    def test_retention_disabled_by_default_keeps_previous_behavior(self):
        self._finish(400.0)
        self.assertEqual(ds41layer._retention_mib, 0.0)
        self.assertEqual(ds41layer._retention_queue, ds41layer.deque())
        snap = ds41layer.admission_snapshot()
        self.assertEqual(snap["retention_alpha"], 0.0)
        self.assertEqual(snap["retention_mib"], 0.0)

    def test_completed_request_transfers_alpha_from_active_to_retention(self):
        reset_retention_state(alpha=0.10, max_mib=48.0)
        old_avail = ds41layer._avail_mib
        ds41layer._avail_mib = lambda: 5000.0
        try:
            admitted, _ = run(ds41layer._acquire_admit_slot(400.0))
            self.assertTrue(admitted)
            self.assertEqual(ds41layer._admitting_inflight_mib, 400.0)
            self.assertEqual(ds41layer._retention_mib, 0.0)
            ds41layer._release_admit_slot(400.0)
        finally:
            ds41layer._avail_mib = old_avail
        self.assertEqual(ds41layer._admitting_inflight_mib, 0.0)
        self.assertEqual(ds41layer._retention_mib, 40.0)
        self.assertEqual(list(ds41layer._retention_queue), [40.0])
        self.assertEqual(ds41layer.admission_snapshot()["retention_entries"], 1)

    def test_retention_is_counted_in_admission_threshold(self):
        reset_retention_state(alpha=0.10, max_mib=48.0)
        self._finish(400.0)  # Q = 40 MiB
        values = iter([1099.0, 1100.0])
        old_avail = ds41layer._avail_mib
        ds41layer._avail_mib = lambda: next(values, 2000.0)
        try:
            admitted, held = run(ds41layer._acquire_admit_slot(60.0))
            self.assertTrue(admitted)
            self.assertGreaterEqual(held, 0.0)
        finally:
            ds41layer._avail_mib = old_avail
        # 1000 floor + 40 retained + 60 new reserve = 1100; 1099 was not enough.
        self.assertEqual(ds41layer._admitting_inflight_mib, 60.0)
        ds41layer._release_admit_slot(60.0)

    def test_retention_cap_rolls_oldest_and_never_exceeds_max(self):
        reset_retention_state(alpha=0.10, max_mib=48.0)
        self._finish(240.0)  # q=24
        self._finish(240.0)  # q=24 -> Q=48
        self.assertEqual(ds41layer._retention_mib, 48.0)
        self.assertEqual(len(ds41layer._retention_queue), 2)
        self._finish(600.0)  # q=48; both old q are evicted
        self.assertEqual(ds41layer._retention_mib, 48.0)
        self.assertEqual(len(ds41layer._retention_queue), 1)
        self.assertAlmostEqual(ds41layer._retention_evicted_mib, 48.0)
        self.assertGreaterEqual(ds41layer._retention_peak_mib, 48.0)
        self.assertAlmostEqual(
            ds41layer._retention_charged_mib,
            ds41layer._retention_mib
            + ds41layer._retention_retired_mib
            + ds41layer._retention_evicted_mib,
        )

    def test_single_large_retained_charge_is_clamped_to_cap(self):
        reset_retention_state(alpha=0.10, max_mib=48.0)
        self._finish(2000.0)  # ten percent would be 200; cap is 48
        self.assertEqual(ds41layer._retention_mib, 48.0)
        self.assertEqual(list(ds41layer._retention_queue), [48.0])

    def test_cap_refills_to_limit_by_partial_eviction(self):
        reset_retention_state(alpha=0.10, max_mib=32.0)
        for _ in range(3):
            self._finish(152.61)  # q = 15.261 each
        self.assertAlmostEqual(ds41layer._retention_mib, 32.0)
        self.assertLessEqual(ds41layer._retention_mib, 32.0 + 1e-9)
        self.assertEqual(len(ds41layer._retention_queue), 3)
        self.assertAlmostEqual(ds41layer._retention_evicted_mib, 3 * 15.261 - 32.0)

    def test_failed_admission_does_not_create_retention(self):
        reset_retention_state(alpha=0.10)
        old_avail = ds41layer._avail_mib
        ds41layer._avail_mib = lambda: 500.0
        try:
            admitted, _ = run(ds41layer._acquire_admit_slot(60.0))
            self.assertFalse(admitted)
        finally:
            ds41layer._avail_mib = old_avail
        self.assertEqual(ds41layer._retention_mib, 0.0)
        self.assertEqual(ds41layer._retention_queue, ds41layer.deque())

    def test_trim_that_raises_available_retires_oldest_retention(self):
        reset_retention_state(alpha=0.10, max_mib=48.0, recover_mib=32.0)
        self._finish(200.0)  # q=20
        self._finish(200.0)  # q=20 -> Q=40
        old_trim, old_avail = ds41layer._trim, ds41layer._avail_mib
        old_enabled, old_wait, old_last = (
            ds41layer.TRIM_ENABLED,
            ds41layer.TRIM_WAIT_S,
            ds41layer._last_wait_trim,
        )
        ds41layer.TRIM_ENABLED = True
        ds41layer.TRIM_WAIT_S = 5.0
        ds41layer._last_wait_trim = 0.0
        ds41layer._avail_mib = lambda: 900.0

        def fake_trim():
            ds41layer._avail_mib = lambda: 940.0
            return 40.0, 1.0

        ds41layer._trim = fake_trim
        try:
            self.assertTrue(ds41layer._trim_for_waiter())
        finally:
            ds41layer._trim, ds41layer._avail_mib = old_trim, old_avail
            ds41layer.TRIM_ENABLED, ds41layer.TRIM_WAIT_S = old_enabled, old_wait
            ds41layer._last_wait_trim = old_last
        self.assertEqual(ds41layer._retention_mib, 0.0)
        self.assertAlmostEqual(ds41layer._retention_retired_mib, 40.0)

    def test_trim_credit_is_capped_by_observed_rise_and_trim_freed(self):
        reset_retention_state(alpha=0.10, max_mib=48.0, recover_mib=32.0)
        self._finish(200.0)  # q=20
        self._finish(200.0)  # q=20 -> Q=40
        # Allocator reports 40 but A rises only 35: retire 35, leave 5.
        self.assertAlmostEqual(ds41layer._retention_on_trim(900.0, 935.0, 40.0, False), 35.0)
        self.assertAlmostEqual(ds41layer._retention_mib, 5.0)
        # A smaller than RECOVER cannot retire even if allocator reports more.
        self.assertEqual(ds41layer._retention_on_trim(900.0, 920.0, 40.0, False), 0.0)
        # Allocator reports only 20 while A rises 40: credit is capped at 20.
        self.assertEqual(ds41layer._retention_on_trim(900.0, 940.0, 20.0, False), 0.0)
        self.assertAlmostEqual(ds41layer._retention_mib, 5.0)

    def test_trim_does_not_credit_a_concurrent_completion(self):
        reset_retention_state(alpha=0.10, max_mib=48.0, recover_mib=32.0)
        self._finish(400.0)  # q=40
        # A completion during the trim may explain the rise: no credit.
        self.assertEqual(
            ds41layer._retention_on_trim(900.0, 980.0, 40.0, True),
            0.0,
        )
        self.assertEqual(ds41layer._retention_mib, 40.0)
        # With no concurrent completion, the trim-attributable rise retires.
        self.assertAlmostEqual(
            ds41layer._retention_on_trim(900.0, 980.0, 40.0, False),
            40.0,
        )
        self.assertEqual(ds41layer._retention_mib, 0.0)

    def test_sustained_idle_recovery_retires_retention(self):
        reset_retention_state(alpha=0.10, max_mib=48.0, recover_mib=32.0, idle_s=60.0)
        self._finish(200.0)  # q=20
        self._finish(200.0)  # q=20 -> Q=40
        # A low-water read does not retire anything.
        ds41layer._retention_idle_tick(1000.0, now=0.0)
        self.assertEqual(ds41layer._retention_mib, 40.0)
        # A rise >= 32 starts the sustained-recovery clock, but 59 s is not enough.
        ds41layer._retention_idle_tick(1035.0, now=10.0)
        ds41layer._retention_idle_tick(1035.0, now=69.0)
        self.assertEqual(ds41layer._retention_mib, 40.0)
        ds41layer._retention_idle_tick(1035.0, now=70.0)
        self.assertEqual(ds41layer._retention_mib, 5.0)
        self.assertAlmostEqual(ds41layer._retention_retired_mib, 35.0)

    def test_idle_retention_is_frozen_while_request_is_in_flight(self):
        reset_retention_state(alpha=0.10, recover_mib=32.0, idle_s=60.0)
        self._finish(200.0)  # Q=20
        ds41layer._admitting_inflight_count = 1
        ds41layer._retention_idle_tick(1100.0, now=0.0)
        ds41layer._retention_idle_tick(1200.0, now=120.0)
        self.assertEqual(ds41layer._retention_mib, 20.0)
        self.assertIsNone(ds41layer._retention_idle_low_mib)
        ds41layer._admitting_inflight_count = 0

    def test_admission_snapshot_exposes_retention_ledger(self):
        reset_retention_state(alpha=0.10, max_mib=48.0)
        self._finish(400.0)
        snap = ds41layer.admission_snapshot()
        self.assertEqual(snap["retention_alpha"], 0.10)
        self.assertEqual(snap["retention_max_mib"], 48.0)
        self.assertEqual(snap["retention_mib"], 40.0)
        self.assertEqual(snap["retention_entries"], 1)
        self.assertGreaterEqual(snap["retention_peak_mib"], 40.0)
        self.assertAlmostEqual(
            snap["retention_charged_mib"],
            snap["retention_mib"]
            + snap["retention_retired_mib"]
            + snap["retention_evicted_mib"],
        )

    # --- work-conserving backfill and aged-head relief -------------------------

    def test_backfill_admits_oldest_fitting_waiter_behind_nonfitting_head(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True)
        ds41layer._avail_mib = lambda: 1300.0
        order = []

        async def scenario():
            head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.02)
            second = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.06)
            self.assertFalse(head.done())
            self.assertTrue(second.done())
            self.assertTrue((await second)[0])
            order.append("second")
            self.assertAlmostEqual(ds41layer._admitting_inflight_mib, 100.0)
            ds41layer._release_admit_slot(100.0)
            ds41layer._avail_mib = lambda: 1700.0
            self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
            order.append("head")
            ds41layer._release_admit_slot(600.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["second", "head"])
        self.assertEqual(ds41layer._admit_backfill_count, 1)
        self.assertEqual(ds41layer._admit_relief_count, 0)

    def test_backfill_disabled_keeps_head_of_line_blocking(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=False)
        ds41layer._avail_mib = lambda: 1300.0
        order = []

        async def scenario():
            head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.02)
            second = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.06)
            self.assertFalse(head.done())
            self.assertFalse(second.done())
            ds41layer._avail_mib = lambda: 1700.0
            self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
            order.append("head")
            ds41layer._release_admit_slot(600.0)
            self.assertTrue((await asyncio.wait_for(second, 1.0))[0])
            order.append("second")
            ds41layer._release_admit_slot(100.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["head", "second"])
        self.assertEqual(ds41layer._admit_backfill_count, 0)

    def test_backfill_preserves_fifo_among_fitting_waiters(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True)
        ds41layer._avail_mib = lambda: 1100.0
        order = []

        async def scenario():
            first = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.02)
            second = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.06)
            self.assertTrue(first.done())
            self.assertFalse(second.done())
            order.append("first")
            ds41layer._release_admit_slot(100.0)
            self.assertTrue((await asyncio.wait_for(second, 1.0))[0])
            order.append("second")
            ds41layer._release_admit_slot(100.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["first", "second"])

    def test_aged_head_gets_bounded_relief_when_nothing_active(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True, relief_mib=100.0, relief_after_s=0.05)
        ds41layer._avail_mib = lambda: 1550.0

        async def scenario():
            head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.02)
            self.assertFalse(head.done())
            self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
            ds41layer._release_admit_slot(600.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(ds41layer._admit_relief_count, 1)

    def test_relief_is_not_used_while_another_request_is_active(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True, relief_mib=100.0, relief_after_s=0.02)
        ds41layer._avail_mib = lambda: 5000.0
        try:
            active, _ = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(active)
            ds41layer._avail_mib = lambda: 1650.0

            async def scenario():
                head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
                await asyncio.sleep(0.08)
                self.assertFalse(head.done())  # relief would fit, but one request is active
                ds41layer._release_admit_slot(100.0)
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                ds41layer._release_admit_slot(600.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail

    def test_aged_relief_takes_priority_and_can_repeat(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True, relief_mib=100.0, relief_after_s=0.10)
        ds41layer._avail_mib = lambda: 1050.0
        order = []

        async def scenario():
            head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.01)
            second = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.01)
            small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.15)
            ds41layer._avail_mib = lambda: 1550.0
            self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
            order.append("head")
            ds41layer._release_admit_slot(600.0)
            self.assertTrue((await asyncio.wait_for(second, 1.0))[0])
            order.append("second")
            ds41layer._release_admit_slot(600.0)
            self.assertTrue((await asyncio.wait_for(small, 1.0))[0])
            order.append("small")
            ds41layer._release_admit_slot(100.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["head", "second", "small"])
        self.assertEqual(ds41layer._admit_relief_count, 2)

    def test_nonfitting_aged_head_still_backfills_to_smaller_waiter(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(backfill=True, relief_mib=100.0, relief_after_s=0.02)
        ds41layer._avail_mib = lambda: 1400.0
        order = []

        async def scenario():
            head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
            await asyncio.sleep(0.02)
            small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
            await asyncio.sleep(0.06)
            self.assertFalse(head.done())
            self.assertTrue(small.done())
            self.assertTrue((await small)[0])
            order.append("small")
            ds41layer._release_admit_slot(100.0)
            ds41layer._avail_mib = lambda: 1600.0
            self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
            order.append("head")
            ds41layer._release_admit_slot(600.0)

        try:
            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["small", "head"])
        self.assertEqual(ds41layer._admit_relief_count, 0)

    def test_relief_active_allows_aged_head_while_another_request_runs(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
        )
        try:
            ds41layer._avail_mib = lambda: 5000.0
            active, _ = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(active)
            ds41layer._avail_mib = lambda: 1550.0

            async def scenario():
                # normal: 1000 + 100 active + 500 = 1600 > 1550
                # relief: 800 + 100 active + 500 = 1400 <= 1550
                head = asyncio.create_task(ds41layer._acquire_admit_slot(500.0))
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                ds41layer._release_admit_slot(500.0)

            run(scenario())
        finally:
            ds41layer._release_admit_slot(100.0)
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(ds41layer._admit_relief_count, 1)
        self.assertEqual(ds41layer._admit_relief_active_count, 1)

    def test_relief_depth_is_clamped_to_previous_floor_for_small_idle_heads(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
        )
        try:
            ds41layer._avail_mib = lambda: 875.0

            async def scenario():
                # For a 50 MiB idle head the extra relief is clamped to
                # 100 + 50 = 150, so the required level is 1000-150+50 = 900,
                # not the 850 that unclamped relief200 would allow.
                head = asyncio.create_task(ds41layer._acquire_admit_slot(50.0))
                await asyncio.sleep(0.08)
                self.assertFalse(head.done())
                ds41layer._avail_mib = lambda: 900.0
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                ds41layer._release_admit_slot(50.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(ds41layer._admit_relief_count, 1)

    def test_idle_relief_is_not_counted_as_active_relief(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=185.0,
            relief_after_s=0.02,
            relief_active=True,
        )
        try:
            # floor=1000, head=500, relief=185: normal needs 1500, relief
            # needs 815+500=1315. Nothing else is active at admission.
            ds41layer._avail_mib = lambda: 1450.0

            async def scenario():
                head = asyncio.create_task(ds41layer._acquire_admit_slot(500.0))
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                ds41layer._release_admit_slot(500.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(ds41layer._admit_relief_count, 1)
        self.assertEqual(ds41layer._admit_relief_active_count, 0)

    def test_aged_gate_blocks_younger_backfills_until_head_admitted(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
            aged_gate=True,
            head_gate_s=0.05,
        )
        order = []
        try:
            ds41layer._avail_mib = lambda: 5000.0
            active, _ = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(active)
            ds41layer._avail_mib = lambda: 1450.0

            async def scenario():
                head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
                await asyncio.sleep(0.08)  # head aged; active keeps relief from fitting
                self.assertFalse(head.done())
                small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
                await asyncio.sleep(0.06)
                # Without the gate this small request would fit normally
                # (1000 + 100 active + 100 = 1200 <= 1450). The gate holds it.
                self.assertFalse(small.done())
                ds41layer._release_admit_slot(100.0)
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                order.append("head")
                ds41layer._release_admit_slot(600.0)
                self.assertTrue((await asyncio.wait_for(small, 1.0))[0])
                order.append("small")
                ds41layer._release_admit_slot(100.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["head", "small"])
        self.assertEqual(ds41layer._admit_relief_count, 1)
        self.assertGreaterEqual(ds41layer._admit_gate_blocks, 1)

    def test_gate_waits_for_gate_age_before_blocking_backfill(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
            aged_gate=True,
            head_gate_s=0.25,
        )
        order = []
        try:
            ds41layer._avail_mib = lambda: 5000.0
            active, _ = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(active)
            ds41layer._avail_mib = lambda: 1450.0

            async def scenario():
                head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
                await asyncio.sleep(0.06)
                small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
                self.assertTrue((await asyncio.wait_for(small, 1.0))[0])
                order.append("small")
                ds41layer._release_admit_slot(100.0)
                ds41layer._release_admit_slot(100.0)  # release the pre-held active slot
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                order.append("head")
                ds41layer._release_admit_slot(600.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["small", "head"])
        self.assertEqual(ds41layer._admit_gate_blocks, 0)

    def test_gate_releases_when_head_cannot_fit_even_at_relief(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 2.0
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
            aged_gate=True,
            head_gate_s=0.02,
        )
        order = []
        try:
            ds41layer._avail_mib = lambda: 1250.0

            async def scenario():
                # head reserve 600 needs 1400 at relief, so relief is not
                # feasible at 1250; the gate must not block a fitting small.
                head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
                await asyncio.sleep(0.06)
                small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
                self.assertTrue((await asyncio.wait_for(small, 1.0))[0])
                order.append("small")
                ds41layer._release_admit_slot(100.0)
                ds41layer._avail_mib = lambda: 1700.0
                self.assertTrue((await asyncio.wait_for(head, 1.0))[0])
                order.append("head")
                ds41layer._release_admit_slot(600.0)

            run(scenario())
        finally:
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(order, ["small", "head"])
        self.assertEqual(ds41layer._admit_gate_blocks, 0)

    def test_gate_releases_when_aged_head_times_out(self):
        old_wait, old_avail = ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib
        ds41layer.ADMIT_MAX_WAIT_S = 0.30
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=0.02,
            relief_active=True,
            aged_gate=True,
            head_gate_s=0.05,
        )
        try:
            ds41layer._avail_mib = lambda: 5000.0
            active, _ = run(ds41layer._acquire_admit_slot(100.0))
            self.assertTrue(active)
            ds41layer._avail_mib = lambda: 1450.0

            async def scenario():
                head = asyncio.create_task(ds41layer._acquire_admit_slot(600.0))
                await asyncio.sleep(0.08)
                small = asyncio.create_task(ds41layer._acquire_admit_slot(100.0))
                await asyncio.sleep(0.06)
                self.assertFalse(small.done())
                admitted, _ = await asyncio.wait_for(head, 1.0)
                self.assertFalse(admitted)  # head times out; gate must not stick
                self.assertTrue((await asyncio.wait_for(small, 1.0))[0])
                ds41layer._release_admit_slot(100.0)

            run(scenario())
        finally:
            ds41layer._release_admit_slot(100.0)
            ds41layer.ADMIT_MAX_WAIT_S, ds41layer._avail_mib = old_wait, old_avail
        self.assertEqual(ds41layer._admit_timeout_count, 1)
        self.assertGreaterEqual(ds41layer._admit_gate_blocks, 1)

    def test_scheduler_snapshot_exposes_backfill_and_relief(self):
        reset_scheduler_state(
            backfill=True,
            relief_mib=200.0,
            relief_after_s=300.0,
            relief_active=True,
            aged_gate=True,
            head_gate_s=1200.0,
        )
        snap = ds41layer.admission_snapshot()
        self.assertTrue(snap["backfill_enabled"])
        self.assertEqual(snap["relief_mib"], 200.0)
        self.assertEqual(snap["relief_after_s"], 300.0)
        self.assertEqual(snap["backfill_admits"], 0)
        self.assertEqual(snap["relief_admits"], 0)
        self.assertTrue(snap["relief_active_enabled"])
        self.assertTrue(snap["aged_gate_enabled"])
        self.assertEqual(snap["head_gate_s"], 1200.0)
        self.assertEqual(snap["relief_active_admits"], 0)
        self.assertEqual(snap["gate_blocks"], 0)
        self.assertEqual(snap["head_wait_s"], 0.0)
        self.assertEqual(snap["head_reserve_mib"], 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)

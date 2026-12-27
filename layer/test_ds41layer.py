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


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.orig_avail = ds41layer._avail_mib
        self.orig_install = ds41layer.install_admission
        ds41layer._admitting_inflight_mib = 0.0
        ds41layer._admitting_inflight_count = 0
        ds41layer._admit_waiters.clear()
        ds41layer._admit_wait_count = 0
        ds41layer._admit_timeout_count = 0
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
        ds41layer._admit_longest_wait_ms = 0.0
        ds41layer._trim_wait_count = 0
        ds41layer._last_wait_trim = 0.0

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


if __name__ == "__main__":
    unittest.main(verbosity=2)

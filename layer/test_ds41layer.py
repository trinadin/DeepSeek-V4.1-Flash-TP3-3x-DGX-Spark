#!/usr/bin/env python3
"""Unit tests for the memory layer; no vLLM, container or box required.

Run: python3 layer/test_ds41layer.py
"""
from __future__ import annotations

import asyncio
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

    def tearDown(self):
        ds41layer._avail_mib = self.orig_avail
        ds41layer.install_admission = self.orig_install
        ds41layer._admitting_inflight_mib = 0.0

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

    def test_request_reserve_scales_with_body_size(self):
        scope_2m = {"type": "http", "headers": [(b"content-length", b"2097152")]}
        self.assertAlmostEqual(ds41layer._request_reserve_mib(scope_2m), 512.0)
        scope_small = {"type": "http", "headers": [(b"content-length", b"1000")]}
        self.assertLess(ds41layer._request_reserve_mib(scope_small), 1.0)
        self.assertEqual(ds41layer._request_reserve_mib({"type": "http"}), 1024.0)

    def test_second_large_request_waits_for_headroom_reservation(self):
        ds41layer._avail_mib = lambda: 1200.0
        self.assertLess(run(ds41layer._acquire_admit_slot(500.0)), 0.01)
        self.assertEqual(ds41layer._admitting_inflight_mib, 500.0)
        self.assertGreater(run(ds41layer._acquire_admit_slot(500.0)), 0.01)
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

    def test_generation_paths_held_only_when_low(self):
        ds41layer._avail_mib = lambda: 500.0
        app = FakeApp()
        mw = ds41layer.AdmitMiddleware(app)
        scope = {"type": "http", "path": "/v1/chat/completions"}
        run(mw(scope, None, None))
        self.assertEqual(app.calls, 1)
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

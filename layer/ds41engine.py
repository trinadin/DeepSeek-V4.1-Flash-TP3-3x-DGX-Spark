"""Small model-specific engine guards for the reference stack.

Loaded by ds41layer when the arm enables them.  The first guard is for the
DSpark copy-draft kernel: the sample count can be one step wider than the
scheduled request mapping (``num_sampled`` 60 against a 58-row
``idx_mapping``), and TileLang's packed ABI requires every dynamic
``num_reqs`` tensor to have the same shape. Slice the per-request inputs to
the mapping's rows; the kernel already sizes every other input that way. The
padded count stays intact for other consumers such as sink_merge.
"""

from __future__ import annotations

import os
import sys


def _log(msg: str) -> None:
    print(f"[ds41engine] {msg}", file=sys.stderr, flush=True)


def _enabled(name: str) -> bool:
    return os.environ.get(name, "0").strip().lower() in ("1", "true", "yes", "on")


_active_logged = False


def _install_copy_slice() -> bool:
    global _active_logged
    from spark_ds41.sampling import tilelang_copy as tc

    original = getattr(tc, "copy_alloc", None)
    if original is None or getattr(original, "_ds41_sliced", False):
        return True

    def copy_alloc(
        idx_mapping,
        total_len,
        sources,
        num_sampled,
        verified,
        cut,
        int_state,
        float_state,
        chosen,
        estimates,
        alloc,
        min_match,
        lookahead,
        block,
        initial,
        indexed_upto=None,
    ):
        global _active_logged
        if not _active_logged:
            _active_logged = True
            _log(f"copy_alloc slice active pid={os.getpid()} ppid={os.getppid()}")
        n = idx_mapping.shape[0]
        if num_sampled.shape[0] != n:
            num_sampled = num_sampled[:n]
        if verified is not None and verified.shape[0] != n:
            verified = verified[:n]
        if cut is not None and cut.shape[0] != n:
            cut = cut[:n]
        return original(
            idx_mapping,
            total_len,
            sources,
            num_sampled,
            verified,
            cut,
            int_state,
            float_state,
            chosen,
            estimates,
            alloc,
            min_match,
            lookahead,
            block,
            initial,
            indexed_upto=indexed_upto,
        )

    copy_alloc._ds41_sliced = True
    tc.copy_alloc = copy_alloc
    return True


def install() -> None:
    """Install enabled engine guards; fail open (never break a boot)."""
    if not _enabled("DS41_COPY_SLICE"):
        return
    try:
        if _install_copy_slice():
            _log(f"copy_alloc row slice armed (DS41_COPY_SLICE=1) pid={os.getpid()} ppid={os.getppid()}")
    except Exception as exc:  # noqa: BLE001
        _log(f"copy_alloc row slice not installed: {type(exc).__name__}: {exc}")


_after_fork_installed = False


def _after_fork() -> None:
    global _after_fork_installed
    if _after_fork_installed:
        return
    _after_fork_installed = True
    try:
        install()
    except Exception as exc:  # noqa: BLE001
        _log(f"after-fork guard install failed: {type(exc).__name__}: {exc}")


def register_after_fork() -> None:
    """Ensure forked workers install guards in the child, not EngineCore.

    Importing input_batch/tilelang in EngineCore costs about 1 GiB on the
    head and made 5x1M marginal. The callback imports only in the worker.
    """
    try:
        os.register_at_fork(after_in_child=_after_fork)
    except Exception as exc:  # noqa: BLE001
        _log(f"at-fork guard registration failed: {type(exc).__name__}: {exc}")

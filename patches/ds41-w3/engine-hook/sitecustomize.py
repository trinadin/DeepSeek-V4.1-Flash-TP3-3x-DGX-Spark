"""engine-hook/sitecustomize.py — the DS41 W3 interpreter hook.

Imported at interpreter start via PYTHONPATH. Chains the distro's
sitecustomize, then installs the W3 runtime (loader wrap) when
DS41_W3=1. Never blocks engine start.
"""

import importlib.util as _ilu
import os
import sys

try:
    _spec = _ilu.spec_from_file_location(
        "_ds41_stock_sitecustomize", "/usr/lib/python3.12/sitecustomize.py")
    if _spec is not None and _spec.loader is not None:
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
except Exception:
    pass

if os.environ.get("DS41_W3", "") == "1":
    _here = os.path.dirname(os.path.abspath(__file__))
    _root = os.path.dirname(_here)  # the overlay root (carries ds41spec/)
    if _root not in sys.path:
        sys.path.insert(0, _root)
    try:
        import w3_runtime
        w3_runtime.install()
    except Exception as exc:  # noqa: BLE001
        # The copied kernel files read DS41_W3 at import time. Turning the env
        # off here makes them take their stock paths instead of coded paths
        # whose plane was never built (the five-file failure mode).
        os.environ["DS41_W3"] = "0"
        print(f"[ds41-w3] install FAILED (falling back to stock): {exc!r}",
              flush=True)

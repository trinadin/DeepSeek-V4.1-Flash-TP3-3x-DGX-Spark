#!/usr/bin/env python3
"""Assert ds41admit is in the REAL serving path — without a boot.

Importing the middleware is not proof: the app's middleware stack may already be
built when the server builds it, so the real check calls the server's own build_app
and asks whether the gate is attached to the resulting app. A disarmed boot proves
absence just as explicitly. The serving process still prints its own armed line at
startup; that pid-1 line remains the final proof.

Run inside the container (needs vllm + fastapi). Exit 0 only when the door is attached
(or provably absent when disarmed).
"""
from __future__ import annotations

import argparse
import os
import sys


class StubArgs:
    """Everything vLLM's build_app reads, with a plausible value."""

    root_path = ""
    disable_fastapi_docs = False
    enable_offline_docs = False
    api_server_count = 1
    served_model_name = ["main"]
    model = "/model"
    enable_served_model_name_in_apis = False
    enable_prompt_embeds = False
    enable_auto_tool_choice = True
    tool_call_parser = "deepseek_v41"
    reasoning_parser = "deepseek_v41"
    response_role = "assistant"
    chat_template = None
    chat_template_content_format = "auto"
    return_tokens_as_token_ids = False
    enable_force_include_usage = False
    enable_log_requests = False
    disable_log_stats = True
    max_log_len = None
    middleware = ()
    allowed_origins = ["*"]
    allow_credentials = False
    allowed_methods = ["*"]
    allowed_headers = ["*"]
    ssl_keyfile = None
    ssl_certfile = None
    ssl_ca_certs = None
    ssl_cert_reqs = 0
    enable_ssl_refresh = False
    uvicorn_log_level = "info"
    disable_uvicorn_access_log = False
    tokens_only = False

    def __getattr__(self, name):
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    fails = 0

    def say(ok: bool, what: str) -> None:
        nonlocal fails
        if not a.quiet or not ok:
            print(f"shape[admit]: {'PASS' if ok else 'FAIL'} {what}")
        if not ok:
            fails += 1

    try:
        from vllm.entrypoints.launchers.app import build_app
    except Exception as exc:  # noqa: BLE001
        print(f"shape[admit]: FAIL build_app is not importable ({exc!r})")
        return 1

    try:
        import ds41admit_boot as _kit
        armed = bool(_kit.ENABLED)
    except Exception:  # noqa: BLE001
        # disarmed boots never patch app.py, so the module is not installed: that IS the
        # disarmed state.
        armed = os.environ.get("DS41_ADMIT", "0") == "1"

    app = build_app(StubArgs(), ("generate",), None)
    kind = type(app).__name__
    mw = [m.cls.__name__ for m in getattr(app, "user_middleware", [])]
    attached = kind == "AdmitMiddleware" or "AdmitMiddleware" in mw
    if armed:
        say(attached, f"the door is attached to the app the server builds "
                      f"(app={kind}, middleware={mw})")
    else:
        # DS41_ADMIT=0: the proof is ABSENCE — the app must be exactly what vLLM built
        say(not attached, f"disarmed, and no door is in the app the server builds "
                          f"(app={kind}, middleware={mw})")
    say(hasattr(app, "state") or hasattr(app, "app"),
        "the app object the server gets still exposes its attributes")

    # the middleware must not swallow the whole app: the wrapped object keeps FastAPI
    inner = getattr(app, "app", None)
    say(inner is not None or kind != "AdmitMiddleware",
        "when wrapped, the FastAPI app is underneath and reachable")

    print(("shape[admit]: PASS" if armed else "shape[admit]: PASS (disarmed)")
          if fails == 0 else "shape[admit]: FAIL")
    return fails


if __name__ == "__main__":
    raise SystemExit(main())

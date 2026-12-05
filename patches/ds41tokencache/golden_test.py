#!/usr/bin/env python3
"""Golden test for the DS41-TOKENCACHE piece cache (fails closed at boot).

The hook: an `_encode_plus` override inside the wrapper class
`_DeepseekV41Tokenizer` -- the entry transformers routes every `tok(...)`
(`__call__`) and `tok.encode()` through, reached by the renderer's real
whole-prompt encode `tokenizer(prompt, **kwargs)`
(vllm/renderers/base.py:592).  The test drives the patched wrapper with the
REAL tokenizer from --model-dir through the fork's own wrapper
(DeepseekV41Tokenizer.from_pretrained) and compares stock (flag file absent)
vs cached (flag present) on the same inputs:

  1. harness-shaped conversations (system + 200 tool schemas + alternating
     assistant/tool turns) at roughly 50K, 120K and 420K tokens;
  2. every added-token string from get_added_vocab() embedded verbatim in
     user text and tool results;
  3. no-tools matrix: thinking x reasoning_effort x drop_thinking;
  4. edges: empty content, single short message, literal "<｜User｜>" inside
     message text, a prompt with no cut points at all (direct helper call);
  5. cache states: cold, warm, forced eviction, 8 concurrent threads;
  5b. LRU bound: accounted bytes never exceed the cap after many chunks;
  6. logging heartbeat: fake clock, one summary line on the call-cadence or
     the >=1-call-plus-LOG_SECONDS time rule, none before/while idle,
     LOG_SECONDS=0 disables the time rule, LOG_EVERY=1 still logs every call;
  6b. a lone surrogate in tool text: stock raises; the helper raises the
      same exception type, the state stays armed, and the next normal
      request is served from the cache;
  6c. one-shot engagement line: the first SERVED call at or over
      DS41_TOKENCACHE_LOG_FIRST_CHARS logs exactly once in the exact
      format ("DS41-TOKENCACHE serving: first call over N chars
      (chars=... tokens=...)"); nothing under the threshold, nothing on
      later larger calls, nothing on a declined call over the threshold;
  7. tripwire: one corrupted cached chunk -> stock encoding returned, state
     disabled, exactly one "DS41-TOKENCACHE mismatch" line logged;
  8. marker present; disarmed behaviour is the stock call itself;
  9. REAL PATH: the fork's own BaseRenderer._tokenize_prompt with a real
     TokenizeParams drives `tokenizer(prompt, **kwargs)` (base.py:592):
     `calls` advances by exactly one per renderer call, ids and the returned
     TokensPrompt equal stock, at 5/26/110 turns and for the agent-loop
     append shape.  Call-shape pins fail loudly if the fork's call changes;
  10. the hook is what transformers actually calls: `tok(...)` (__call__)
      and `tok.encode()` both advance `calls` by exactly one;
  11. truncation on both sides through the real path (kit == stock for
      truncation_side right and left, set and restored);
  12. decline matrix: offsets / tensors / padding / token_type_ids /
      is_split_into_words / a two-string batch / text_pair each return
      exactly stock's result and leave `calls` unchanged;
  13. backend leftover independence: a truncated stock call leaves the Rust
      backend's truncation flags enabled (set_truncation_and_padding never
      restores); a state built after it stays enabled and kit answers match
      stock in both dirty/clean directions;
  14. deep copies (multimodal processor + tokenizer pool shape): two deep
      copies of a warm kit tokenizer used alternately each serve from their
      own state (calls advance per copy), the original's counters never
      move, and all results equal stock;
  15. recursion: a re-entrant tok() call made while the helper holds a chunk
      miss declines to stock, returns stock ids, and touches no counter;
  16. truncation sweep: several max_length values on both sides, kit == stock;
  17. desk fuzz (default 300 prompts at the desk, --fuzz): harness-shaped
      conversations with real chat tags, tool-call markers, unicode, lone
      surrogates, CRLF, NBSP, a BOM and long repeated pieces, kit vs stock
      on keys AND values; the cache must stay armed throughout.

Desk escape hatch: when the real vllm package cannot be imported, pass
--desk-source (the patched deepseek_v41.py) plus --desk-tokenizer-dir,
--desk-encoding-src, --desk-renderer-src, --desk-params-src and
--desk-online-src; the renderer/params code is exec'd from ast-extracted
sources of the fork's own files (never re-typed), with a stub TokensPrompt.
The desk-path defaults are placeholders (/path/to/...): pass each one. A
copy of the fork's vllm/utils/tool_names.py beside the other desk sources
supplies the real normalize_tool_namespace; without it an identity
stand-in is written.
"""
from __future__ import annotations

import argparse
import copy
import json
import logging
import random
import shutil
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, TypeVar, cast
from typing import Sequence

SEED = 104729
WORDS = (
    "the of and to in is you that it he was for on are as with his they at be "
    "file write read list print value return token system config request server "
    "memory process thread buffer segment cache prefix encode render message "
    "tool schema param async stream delta chunk offset decode normalizer "
    "错误 处理 文件 不 存在 代码 请 重试 参数 数据 接口 返回 状态 "
).split()
HEX = "0123456789abcdef"
UNUSUAL = "‹café› naïve — résumé … § ¶ ‰ ✓ → ∑ π"
RENDER_FUNCS = ("_can_produce_offsets", "_wants_offsets", "_build_tokens_prompt",
                "_tokenize_prompt")


def make_text(rng, target_chars):
    parts, n = [], 0
    while n < target_chars:
        r = rng.random()
        if r < 0.22:
            w = "".join(rng.choice(HEX) for _ in range(rng.randint(12, 48)))
        elif r < 0.38:
            w = '{"key_%s": "val_%d", "n": %d}' % (
                "".join(rng.choice("abcdefghijklmnopqrstuvwxyz") for _ in range(6)),
                rng.randint(0, 10**6), rng.randint(0, 99))
        elif r < 0.5:
            w = "def f_%s(x):\r\n\treturn x * %d  # %s" % (
                "".join(rng.choice("abcdefghij") for _ in range(5)),
                rng.randint(1, 999), rng.choice(WORDS))
        elif r < 0.58:
            w = "错误处理：%s 不存在（代码 %d），请重试 ⚠️" % (
                rng.choice(WORDS), rng.randint(0, 9999))
        elif r < 0.64:
            w = "🚀 %s ✅ done\r\n\t• %s 🎉" % (
                rng.choice(WORDS), rng.choice(WORDS))
        elif r < 0.70:
            w = UNUSUAL + " %d " % rng.randint(0, 999)
        else:
            w = rng.choice(WORDS)
        parts.append(w)
        n += len(w) + 1
    return " ".join(parts)


def make_tools(rng, n=200):
    tools = []
    for i in range(n):
        kind = i % 4
        props = {"path": {"type": "string", "description": make_text(rng, 40)}}
        if kind >= 1:
            props["limit"] = {"type": "integer", "minimum": 0}
        if kind >= 2:
            props["tags"] = {"type": "array", "items": {"type": "string"}}
        if kind >= 3:
            props["mode"] = {"type": "string", "enum": ["a", "b", "c"]}
        tools.append({"type": "function", "function": {
            "name": "tool_%03d" % i,
            "description": make_text(rng, 60 + 20 * kind),
            "parameters": {"type": "object", "properties": props,
                           "required": ["path"] if kind else []}}})
    return tools


def make_conversation(rng, turns, nonce=""):
    msgs = [{"role": "system", "content": "You are a coding agent. " + make_text(rng, 200)}]
    for t in range(turns):
        msgs.append({"role": "user", "content": make_text(rng, rng.randint(200, 600)) + nonce})
        cid = "call_%05d" % t
        msgs.append({"role": "assistant", "reasoning_content": make_text(rng, rng.randint(300, 800)),
                     "content": make_text(rng, rng.randint(200, 500)),
                     "tool_calls": [{"id": cid, "type": "function", "function": {
                         "name": "tool_%03d" % (t % 200),
                         "arguments": json.dumps({"path": "src/%d.py" % t})}}]})
        msgs.append({"role": "tool", "tool_call_id": cid,
                     "content": make_text(rng, rng.randint(2048, 8192))})
    msgs.append({"role": "user", "content": make_text(rng, 400) + nonce})
    return msgs


def _plain(value):
    """A tensor compares as its list.  torch is installed in the image; with it,
    `return_tensors="pt"` (section 12) hands back tensors, `tensor == tensor`
    is element-wise, and `all()` over it raises -- which would exit the
    boot's self-test with a traceback on every box."""
    if type(value).__module__.split(".")[0] == "torch":
        return value.detach().cpu().tolist()
    return value


def _enc_eq(a, b) -> bool:
    """Keys AND values of two BatchEncodings must match."""
    if set(a.keys()) != set(b.keys()):
        return False
    return all(_plain(a[key]) == _plain(b[key]) for key in a.keys())


def _attempt(fn):
    try:
        return ("ok", fn())
    except Exception as exc:
        return ("exc", type(exc).__name__)


def _calls(mod, tok) -> int:
    return mod._DS41_TC_STATES.get(id(tok), {}).get("calls", 0)


class Golden:
    def __init__(self, mod, tok, flag: Path):
        self.mod = mod
        self.tok = tok
        self.flag = flag
        self.cases = 0
        self.mismatches = 0

    def arm(self, armed: bool):
        if armed:
            self.flag.write_text("1")
        else:
            self.flag.unlink(missing_ok=True)

    def reset_state(self):
        self.mod._DS41_TC_STATES.pop(id(self.tok), None)

    def run(self, name, messages, tools=None, **tkw):
        """stock (flag absent) vs cached cold vs cached warm; assert equal."""
        self.arm(False)
        stock = self.tok.apply_chat_template(messages, tools=tools, tokenize=True, **tkw)
        self.arm(True)
        self.reset_state()
        cold = self.tok.apply_chat_template(messages, tools=tools, tokenize=True, **tkw)
        warm = self.tok.apply_chat_template(messages, tools=tools, tokenize=True, **tkw)
        ok = stock == cold == warm
        if not ok:
            self.mismatches += 1
            print(f"golden: FAIL {name} stock={len(stock)} cold={len(cold)} warm={len(warm)}")
        self.cases += 1
        return stock


def _extract_from_source(src_text, class_name=None, funcs=(), assigns=()):
    """Pull the fork's own class/function/assign sources out of a file copy."""
    import ast
    tree = ast.parse(src_text)
    lines = src_text.splitlines(True)

    def _segment(node):
        """Source segment including decorator lines (ClassDef.lineno does
        not point at them)."""
        decs = [d.lineno for d in getattr(node, "decorator_list", ())]
        start = min(decs + [node.lineno]) - 1
        end = node.end_lineno
        return "".join(lines[start:end])

    out = {}
    for node in tree.body:
        if class_name and isinstance(node, ast.ClassDef) and node.name == class_name:
            out["__class__"] = _segment(node)
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)) \
                        and sub.name in funcs:
                    out[sub.name] = _segment(sub)
        elif isinstance(node, ast.Assign):
            tid = getattr(node.targets[0], "id", None)
            if tid in assigns:
                out[tid] = ast.get_source_segment(src_text, node)
    want = ({"__class__"} if class_name else set()) | set(funcs) | set(assigns)
    missing = want - set(out)
    if missing:
        raise SystemExit(
            f"golden: source of {class_name or 'module'} is missing {sorted(missing)}")
    return out


def load_renderer(desk, stub_root):
    """Drive the fork's OWN render path.

    Container: import vllm.renderers.base/params/online_renderer directly.
    Desk: exec the ast-extracted sources of BaseRenderer._tokenize_prompt and
    friends plus TokenizeParams from copies of the fork's files, with a stub
    TokensPrompt -- never a re-typed imitation.
    """
    import textwrap
    if not desk:
        from vllm.renderers.base import BaseRenderer
        from vllm.renderers.params import TokenizeParams
        from vllm.renderers.online_renderer import OnlineRenderer
        import inspect
        # raw descriptors (staticmethod stays static) so the stub binds them
        # exactly as the real class does
        funcs = {name: BaseRenderer.__dict__[name] for name in RENDER_FUNCS}
        tp_src = inspect.getsource(BaseRenderer._tokenize_prompt)
        pre_src = inspect.getsource(OnlineRenderer.preprocess_chat)
        return TokenizeParams, funcs, tp_src, pre_src
    d = stub_root / "vllm" / "desk-src"
    base_parts = _extract_from_source((d / "base.py").read_text(),
                                      "BaseRenderer", funcs=RENDER_FUNCS)

    def _desk_tokens_prompt(**kwargs):
        return dict(kwargs)

    base_ns = {"Sequence": Sequence, "TokensPrompt": _desk_tokens_prompt}
    for name in RENDER_FUNCS:
        exec(textwrap.dedent(base_parts[name]), base_ns)
    funcs = {name: base_ns[name] for name in RENDER_FUNCS}
    params_parts = _extract_from_source(
        (d / "params.py").read_text(), "TokenizeParams",
        assigns=("_S", "_PARALLEL_TO_PROMPT_TOKENS"))

    class _QuietLogger:
        def warning(self, *a, **k):
            pass

    params_ns = {
        "dataclass": dataclass, "field": field, "Any": Any, "Literal": Literal,
        "TypeVar": TypeVar, "cast": cast,
        "VLLMValidationError": type("VLLMValidationError", (Exception,), {}),
        "TokenizerLike": type("TokenizerLike", (), {}),
        "TextPrompt": type("TextPrompt", (dict,), {}),
        "TokensPrompt": type("TokensPrompt", (dict,), {}),
        "EmbedsPrompt": type("EmbedsPrompt", (dict,), {}),
        "logger": _QuietLogger(),
    }
    exec(textwrap.dedent(
        f"{params_parts['_S']}\n{params_parts['_PARALLEL_TO_PROMPT_TOKENS']}\n"
        f"{params_parts['__class__']}"), params_ns)
    tp_src = base_parts["_tokenize_prompt"]
    pre_parts = _extract_from_source((d / "online_renderer.py").read_text(),
                                     "OnlineRenderer", funcs=("preprocess_chat",))
    return params_ns["TokenizeParams"], funcs, tp_src, pre_parts["preprocess_chat"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default="/usr/local/lib/python3.12/dist-packages/vllm")
    ap.add_argument("--model-dir", default="/model")
    ap.add_argument("--desk-source", default="")
    ap.add_argument("--desk-tokenizer-dir", default="/path/to/checkpoint")
    ap.add_argument("--desk-encoding-src",
                    default="/path/to/image-layer/usr/local/lib/python3.12/"
                            "dist-packages/vllm/tokenizers/deepseek_v41_encoding.py")
    ap.add_argument("--desk-renderer-src",
                    default="/path/to/image-layer/usr/local/lib/python3.12/"
                            "dist-packages/vllm/renderers/base.py")
    ap.add_argument("--desk-params-src",
                    default="/path/to/image-layer/usr/local/lib/python3.12/"
                            "dist-packages/vllm/renderers/params.py")
    ap.add_argument("--desk-online-src",
                    default="/path/to/image-layer/usr/local/lib/python3.12/"
                            "dist-packages/vllm/renderers/online_renderer.py")
    ap.add_argument("--desk-hf-src",
                    default="/path/to/image-layer/usr/local/lib/python3.12/"
                            "dist-packages/vllm/tokenizers/hf.py",
                    help="the fork's tokenizers/hf.py, for its REAL get_cached_tokenizer "
                         "(the serving tokenizer is the Cached… copy it builds)")
    ap.add_argument("--fuzz", type=int, default=None,
                    help="fuzz prompt count (desk default 300, container 0)")
    args = ap.parse_args()
    desk = bool(args.desk_source)

    if desk:
        mod, root = load_desk(args)
    else:
        import vllm.tokenizers.deepseek_v41 as mod
        got = Path(getattr(mod, "__file__", "")).resolve()
        want = (Path(args.vllm_root) / "tokenizers" / "deepseek_v41.py").resolve()
        if got != want:
            raise SystemExit(f"golden: imported {got}, wanted {want}")
        root = None

    tok = mod.DeepseekV41Tokenizer.from_pretrained(
        args.desk_tokenizer_dir if desk else args.model_dir)
    # The object the serving process gets: from_pretrained wraps the tokenizer
    # twice — the fork's V4.1 class, then the caching copy hf.py builds. The
    # class name goes on the record; at the desk the copy must be the fork's.
    print(f"golden: tokenizer class {type(tok).__name__}", flush=True)
    if desk and Path(args.desk_hf_src or "").is_file() \
            and not type(tok).__name__.startswith("Cached"):
        raise SystemExit("golden: the desk tokenizer is not the fork's Cached… copy "
                         f"(class {type(tok).__name__}) — load_desk did not install "
                         "the real get_cached_tokenizer")
    added = tok.get_added_vocab()
    tag_ids = {t: i for t, i in added.items()
               if tok.encode(t, add_special_tokens=False) == [i]}

    TokenizeParams, rfuncs, tp_src, pre_src = load_renderer(desk, root)

    # -- call-shape pin: the fork must still make the call this kit hooks.
    co_names = rfuncs["_tokenize_prompt"].__code__.co_names
    if "get_encode_kwargs" not in co_names \
            or 'tokenizer(prompt["prompt"], **kwargs)' not in tp_src \
            or "tokenize=(" not in pre_src:
        raise SystemExit("renderer call shape changed — re-derive the hook")
    print("golden: call-shape pins ok (_tokenize_prompt base.py:592 + "
          "preprocess_chat tokenize=()")

    with tempfile.TemporaryDirectory() as td:
        flag = Path(td) / "enabled"
        mod._DS41_TC_FLAG = str(flag)
        g = Golden(mod, tok, flag)
        rng = random.Random(SEED)
        tools = make_tools(rng)

        # 1. harness-shaped conversations at three sizes (200 tool schemas
        #    floor the smallest one near ~50K tokens; long sessions land in
        #    the same few-hundred-K band)
        for turns in (5, 26, 110):
            msgs = make_conversation(rng, turns)
            stock = g.run(f"harness turns={turns}", msgs, tools=tools)
            print(f"golden: harness turns={turns} tokens={len(stock)} ok")
            if turns == 5:
                small_msgs, small_stock = msgs, stock

        # 1b. the agent-loop shape: warm prompt, then one appended turn so a
        #     single call mixes cache hits with fresh-tail misses
        g.arm(False)
        grown = small_msgs + [{"role": "user", "content": " one more question"}]
        grown_stock = tok.apply_chat_template(grown, tools=tools, tokenize=True)
        g.arm(True)
        g.reset_state()
        first = tok.apply_chat_template(small_msgs, tools=tools, tokenize=True)
        assert first == small_stock, "golden: warm-up for grown prompt failed"
        second = tok.apply_chat_template(grown, tools=tools, tokenize=True)
        if second != grown_stock:
            g.mismatches += 1
            print("golden: FAIL grown prompt (mixed hits+misses)")
        g.cases += 1
        print(f"golden: appended turn (mixed hits+misses) tokens={len(second)} ok")

        # 2. every added-token string embedded verbatim: half inside a user
        #    message, half inside a tool result (msgs[3] is call_00000's result)
        all_tokens = sorted(added)
        half = len(all_tokens) // 2
        msgs = make_conversation(rng, 6)
        msgs[1]["content"] = " ".join(all_tokens[:half]) + " " + str(msgs[1]["content"])
        msgs[3]["content"] = " ".join(all_tokens[half:]) + " " + str(msgs[3]["content"])
        stock = g.run("added-vocab saturation", msgs, tools=tools)
        print(f"golden: added-vocab x{len(all_tokens)} tokens={len(stock)} ok")

        # 3. no-tools matrix: thinking x effort x drop_thinking
        msgs = make_conversation(rng, 4)
        for thinking in (True, False):
            for effort in ("low", "high", "xhigh", "max", 50):
                for drop in (True, False):
                    g.run(f"matrix t={thinking} e={effort} d={drop}",
                          msgs, tools=None, thinking=thinking,
                          reasoning_effort=effort, drop_thinking=drop)
        print("golden: no-tools matrix 20 combos ok")

        # 4. edges
        g.run("empty content", [{"role": "user", "content": ""}])
        g.run("single short", [{"role": "user", "content": "hi"}])
        g.run("literal user tag",
              [{"role": "user", "content": "note<｜User｜>inline text"}])
        plain = "plain words only, no markers here " * 120
        g.arm(True)
        got = mod._ds41_tokencache_encode_plus(tok, plain, None,
                                               {"add_special_tokens": False})
        want = tok.encode(plain, add_special_tokens=False)
        state = mod._DS41_TC_STATES[id(tok)]
        assert got["input_ids"] == want, "golden: no-tag prompt mismatch"
        assert state["ok"], "golden: no-tag prompt disabled the cache"
        n_cuts = sum(1 for m in state["split"].finditer(plain)
                     if m.group(0) in state["tag_ids"])
        assert n_cuts == 0, f"golden: no-tag prompt had {n_cuts} cuts"
        g.cases += 1
        print("golden: edges (empty/short/literal-tag/no-cut) ok")

        # 5a. forced eviction under a tiny cap, equality preserved
        mod._DS41_TC_MAX_BYTES = 256 * 1024
        g.arm(True)
        g.reset_state()
        evictions_seen = 0
        for i in range(12):
            msgs = make_conversation(rng, 6, nonce=f" nonce-{i:02d} ")
            g.arm(False)
            stock = tok.apply_chat_template(msgs, tools=tools, tokenize=True)
            g.arm(True)
            got = tok.apply_chat_template(msgs, tools=tools, tokenize=True)
            st = mod._DS41_TC_STATES[id(tok)]
            if got != stock:
                g.mismatches += 1
                print(f"golden: FAIL eviction i={i}")
            assert st["bytes"] <= mod._DS41_TC_MAX_BYTES, (
                f"golden: LRU bound broken bytes={st['bytes']}")
            evictions_seen = max(evictions_seen, st["evictions"])
            g.cases += 1
        assert evictions_seen > 0, "golden: eviction case evicted nothing"
        mod._DS41_TC_MAX_BYTES = 128 * 1024 * 1024
        print(f"golden: forced eviction ok (evictions={evictions_seen})")

        # 5b. 8 threads on 8 conversations, each equal to stock
        convs = [make_conversation(rng, 5, nonce=f" t{i}") for i in range(8)]
        g.arm(False)
        stocks = [tok.apply_chat_template(m, tools=tools, tokenize=True) for m in convs]
        g.arm(True)
        g.reset_state()
        results = [None] * 8
        barrier = threading.Barrier(8)

        def work(i):
            barrier.wait()
            results[i] = tok.apply_chat_template(convs[i], tools=tools, tokenize=True)

        ths = [threading.Thread(target=work, args=(i,)) for i in range(8)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        for i in range(8):
            if results[i] != stocks[i]:
                g.mismatches += 1
                print(f"golden: FAIL threads i={i}")
            g.cases += 1
        print("golden: 8 concurrent threads ok")

        # 6. time heartbeat under a fake clock (rule: >=1 call since the
        #    last summary AND LOG_SECONDS elapsed; silent while idle)
        class _FakeClock:
            def __init__(self):
                self.t = 1000.0

            def monotonic(self):
                return self.t

        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        cap = Capture()
        lg = logging.getLogger("vllm.ds41.tokencache")
        lg.addHandler(cap)
        # the helper inherits its level: at desk the default WARNING would
        # swallow INFO, in-container vLLM logs at INFO -- pin it for the check
        prior_level = lg.level
        lg.setLevel(logging.INFO)
        clock = _FakeClock()
        real_time_mod = mod.time
        mod.time = clock
        mod._DS41_TC_LOG_EVERY = 10 ** 9  # cadence must never fire here
        mod._DS41_TC_LOG_SECONDS = 600
        hbeat = [{"role": "user", "content": "heartbeat probe"}]
        g.arm(True)
        g.reset_state()
        clock.t = 1000.0
        for _ in range(19):  # build + 19 calls, clock frozen: no line yet
            tok.apply_chat_template(hbeat, tokenize=True)
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 0, f"golden: heartbeat fired early: {lines}"
        clock.t += 601.0
        tok.apply_chat_template(hbeat, tokenize=True)  # call 20, 601 s: one line
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 1, f"golden: heartbeat count {len(lines)} != 1"
        for _ in range(8):  # more calls inside the 600 s window: no line
            tok.apply_chat_template(hbeat, tokenize=True)
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 1, f"golden: window calls fired: {len(lines)}"
        clock.t += 7200.0  # idle: no call, no line
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 1, f"golden: idle changed count to {len(lines)}"
        tok.apply_chat_template(hbeat, tokenize=True)  # 1 call, 7200 s: fires
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 2, f"golden: >=1-call rule did not fire: {len(lines)}"
        tok.apply_chat_template(hbeat, tokenize=True)  # inside the window: no
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 2, f"golden: extra heartbeat: {len(lines)}"
        mod._DS41_TC_LOG_SECONDS = 0  # time rule off
        for _ in range(25):
            tok.apply_chat_template(hbeat, tokenize=True)
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 2, f"golden: LOG_SECONDS=0 not disabled: {len(lines)}"
        mod._DS41_TC_LOG_EVERY = 1  # cadence: every call still works
        for _ in range(3):
            tok.apply_chat_template(hbeat, tokenize=True)
        lines = [m for m in records if "DS41-TOKENCACHE summary" in m]
        assert len(lines) == 5, f"golden: LOG_EVERY=1 count {len(lines)} != 5"
        mod.time = real_time_mod
        mod._DS41_TC_LOG_EVERY = 4096
        mod._DS41_TC_LOG_SECONDS = 600
        lg.setLevel(prior_level)
        lg.removeHandler(cap)
        g.cases += 1
        print("golden: time heartbeat ok (>=1 call + LOG_SECONDS rule)")

        # 6b. lone surrogate in tool text: stock raises; the helper must
        #     raise the same exception type, stay armed, and serve the next
        #     normal request from the cache
        surr = make_conversation(rng, 2)
        surr[3]["content"] = "tool output with a lone surrogate: \ud800 end"
        g.arm(False)
        stock_exc = None
        try:
            tok.apply_chat_template(surr, tools=tools, tokenize=True)
        except Exception as exc:
            stock_exc = type(exc)
        assert stock_exc is not None, "golden: surrogate prompt did not raise on stock"
        g.arm(True)
        g.reset_state()
        cached_exc = None
        try:
            tok.apply_chat_template(surr, tools=tools, tokenize=True)
        except Exception as exc:
            cached_exc = type(exc)
        assert cached_exc is stock_exc, (
            f"golden: surrogate raised {cached_exc}, stock raises {stock_exc}")
        st = mod._DS41_TC_STATES[id(tok)]
        assert isinstance(st, dict) and st["ok"], (
            "golden: surrogate prompt disarmed the cache")
        normal = make_conversation(rng, 3)
        g.arm(False)
        normal_stock = tok.apply_chat_template(normal, tools=tools, tokenize=True)
        g.arm(True)
        first = tok.apply_chat_template(normal, tools=tools, tokenize=True)
        assert first == normal_stock, "golden: post-surrogate cold mismatch"
        hits_before = st["chunks_hit"]
        second = tok.apply_chat_template(normal, tools=tools, tokenize=True)
        assert second == normal_stock, "golden: post-surrogate warm mismatch"
        assert st["ok"], "golden: cache disarmed after surrogate prompt"
        assert st["chunks_hit"] > hits_before and len(second) == len(normal_stock), (
            "golden: post-surrogate request not served from cache")
        g.cases += 1
        print(f"golden: lone surrogate passthrough ok (raises {stock_exc.__name__}, "
              f"cache stays armed, hits continue)")

        # 6c. one-shot engagement line: the first SERVED call at or over
        #     DS41_TOKENCACHE_LOG_FIRST_CHARS logs exactly once, in the exact
        #     format; nothing under the threshold, nothing on later larger
        #     calls, nothing on a declined call over the threshold.  (A
        #     "state built" line only proves armed, not reached: the start-up
        #     warm-up render builds the state before any request arrives.)
        mod._DS41_TC_LOG_FIRST_CHARS = 500
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        cap = Capture()
        lg = logging.getLogger("vllm.ds41.tokencache")
        lg.addHandler(cap)
        prior_level = lg.level
        lg.setLevel(logging.INFO)
        small_text = "under the threshold " * 10  # 200 chars < 500
        big_text = "over the threshold <｜User｜> " + make_text(rng, 600)
        g.arm(True)
        g.reset_state()
        tok(small_text, truncation=True, max_length=10**9, add_special_tokens=True)
        lines = [m for m in records if "DS41-TOKENCACHE serving" in m]
        assert not lines, f"golden: serving line under threshold: {lines}"
        big_res = tok(big_text, truncation=True, max_length=10**9,
                      add_special_tokens=True)
        lines = [m for m in records if "DS41-TOKENCACHE serving" in m]
        assert len(lines) == 1, f"golden: serving line count {len(lines)} != 1"
        want_line = (f"DS41-TOKENCACHE serving: first call over 500 chars "
                     f"(chars={len(big_text)} "
                     f"tokens={len(big_res['input_ids'])})")
        assert lines[0] == want_line, (
            f"golden: serving line format {lines[0]!r} != {want_line!r}")
        bigger_text = big_text + " " + make_text(rng, 400)
        tok(bigger_text, truncation=True, max_length=10**9, add_special_tokens=True)
        lines = [m for m in records if "DS41-TOKENCACHE serving" in m]
        assert len(lines) == 1, f"golden: serving line fired twice: {lines}"
        tok(big_text, truncation=True, max_length=10**9, add_special_tokens=True,
            return_offsets_mapping=True)  # declined: over threshold, no line
        lines = [m for m in records if "DS41-TOKENCACHE serving" in m]
        assert len(lines) == 1, "golden: declined call logged a serving line"
        print(f"golden: one-shot serving line ok: {lines[0]}")
        mod._DS41_TC_LOG_FIRST_CHARS = 20000
        lg.setLevel(prior_level)
        lg.removeHandler(cap)
        g.cases += 1

        # 7. tripwire: corrupt one cached chunk -> fail closed
        records = []

        class Capture(logging.Handler):
            def emit(self, record):
                records.append(record.getMessage())

        cap = Capture()
        lg = logging.getLogger("vllm.ds41.tokencache")
        lg.addHandler(cap)
        mod._DS41_TC_VERIFY = 10 ** 9
        mod._DS41_TC_VERIFY_MAXCHARS = 10 ** 9
        g.arm(True)
        g.reset_state()
        warm = tok.apply_chat_template(small_msgs, tools=tools, tokenize=True)
        assert warm == small_stock
        st = mod._DS41_TC_STATES[id(tok)]
        with mod._DS41_TC_LOCK:
            key = next(iter(st["store"]))
            st["store"][key] = [987654321]
        again = tok.apply_chat_template(small_msgs, tools=tools, tokenize=True)
        mismatch_lines = [m for m in records if "DS41-TOKENCACHE mismatch" in m]
        assert again == small_stock, "golden: tripwire did not return stock ids"
        assert st["ok"] is False, "golden: tripwire did not disable the state"
        assert len(mismatch_lines) == 1, f"golden: expected 1 mismatch line, got {mismatch_lines}"
        lg.removeHandler(cap)
        mod._DS41_TC_VERIFY = 64
        mod._DS41_TC_VERIFY_MAXCHARS = 65536
        g.cases += 1
        print("golden: tripwire fail-closed ok")

        # 8. marker present; disarmed behaviour is the stock call itself
        assert "DS41-TOKENCACHE" in Path(mod.__file__).read_text()
        g.arm(False)
        got = tok.apply_chat_template(small_msgs, tools=tools, tokenize=True)
        assert got == small_stock, "golden: disarmed path differs from stock"
        g.cases += 1

        # ---- the hook the real serving path executes ----

        # 9. real path: the fork's own _tokenize_prompt + real TokenizeParams
        params = TokenizeParams(max_total_tokens=1_048_576, max_output_tokens=16)
        got_kwargs = params.get_encode_kwargs()
        if got_kwargs != dict(truncation=True, max_length=1_048_561,
                              add_special_tokens=True):
            raise SystemExit(f"golden: get_encode_kwargs changed: {got_kwargs!r}")
        print(f"golden: get_encode_kwargs {got_kwargs} ok")

        class _StubRenderer:
            _can_produce_offsets = rfuncs["_can_produce_offsets"]
            _wants_offsets = rfuncs["_wants_offsets"]
            _build_tokens_prompt = rfuncs["_build_tokens_prompt"]
            _tokenize_prompt = rfuncs["_tokenize_prompt"]

            def __init__(self, tk):
                self._tk = tk

            def get_tokenizer(self):
                return self._tk

        renderer = _StubRenderer(tok)
        texts = {}
        for turns in (5, 26, 110):
            texts[turns] = tok.apply_chat_template(
                make_conversation(rng, turns), tools=tools, tokenize=False)
        for turns in (5, 26, 110):
            text = texts[turns]
            g.arm(False)
            stock_tp = renderer._tokenize_prompt({"prompt": text}, params)
            g.arm(True)
            g.reset_state()
            c0 = _calls(mod, tok)
            armed_tp = renderer._tokenize_prompt({"prompt": text}, params)
            if _calls(mod, tok) != c0 + 1:
                raise SystemExit(
                    f"golden: real path turns={turns}: calls advanced "
                    f"{_calls(mod, tok) - c0}, want exactly 1")
            warm_tp = renderer._tokenize_prompt({"prompt": text}, params)
            if _calls(mod, tok) != c0 + 2:
                raise SystemExit(
                    f"golden: real path turns={turns}: warm calls advanced "
                    f"{_calls(mod, tok) - c0}, want exactly 2")
            if not (dict(stock_tp) == dict(armed_tp) == dict(warm_tp)):
                g.mismatches += 1
                print(f"golden: FAIL real path turns={turns}")
            g.cases += 1
            print(f"golden: real path turns={turns} "
                  f"tokens={len(stock_tp['prompt_token_ids'])} calls=+1/call ok")

        # 9b. real-path agent-loop append shape: cold base, then the grown
        #     prompt (mixed hits+misses), one call each
        base_msgs = make_conversation(rng, 5)
        grown_msgs = base_msgs + [{"role": "user",
                                   "content": " one more question for the real path"}]
        base_text = tok.apply_chat_template(base_msgs, tools=tools, tokenize=False)
        grown_text = tok.apply_chat_template(grown_msgs, tools=tools, tokenize=False)
        g.arm(False)
        stock_base = renderer._tokenize_prompt({"prompt": base_text}, params)
        stock_grown = renderer._tokenize_prompt({"prompt": grown_text}, params)
        g.arm(True)
        g.reset_state()
        c0 = _calls(mod, tok)
        got_base = renderer._tokenize_prompt({"prompt": base_text}, params)
        got_grown = renderer._tokenize_prompt({"prompt": grown_text}, params)
        if _calls(mod, tok) != c0 + 2:
            raise SystemExit("golden: real-path append: calls did not advance by 1/call")
        if not (dict(stock_base) == dict(got_base)
                and dict(stock_grown) == dict(got_grown)):
            g.mismatches += 1
            print("golden: FAIL real-path append shape")
        g.cases += 1
        print(f"golden: real-path append shape ok "
              f"(base={len(stock_base['prompt_token_ids'])}, "
              f"grown={len(stock_grown['prompt_token_ids'])})")

        # 10. the hook is what transformers actually calls
        g.arm(True)
        g.reset_state()
        c0 = _calls(mod, tok)
        call_res = tok("hook check <｜User｜> via the call dunder",
                       truncation=True, max_length=10**9, add_special_tokens=True)
        assert _calls(mod, tok) == c0 + 1, "golden: __call__ did not reach the hook"
        enc_res = tok.encode("hook check <｜User｜> via encode", add_special_tokens=False)
        assert _calls(mod, tok) == c0 + 2, "golden: encode() did not reach the hook"
        g.arm(False)
        call_stock = tok("hook check <｜User｜> via the call dunder",
                         truncation=True, max_length=10**9, add_special_tokens=True)
        enc_stock = tok.encode("hook check <｜User｜> via encode", add_special_tokens=False)
        if not _enc_eq(call_res, call_stock) or enc_res != enc_stock:
            g.mismatches += 1
            print("golden: FAIL hook sanity (call/encode differ from stock)")
        g.cases += 1
        print("golden: tok(...) and tok.encode() both reach the hook ok")

        # 11. truncation on both sides through the real path
        cut_params = TokenizeParams(max_total_tokens=1_048_576,
                                    max_output_tokens=1_048_000)
        want_len = cut_params.get_encode_kwargs()["max_length"]
        orig_side = tok.truncation_side
        try:
            for side in ("right", "left"):
                tok.truncation_side = side
                text = texts[5]
                g.arm(False)
                stock_tp = renderer._tokenize_prompt({"prompt": text}, cut_params)
                g.arm(True)
                g.reset_state()
                armed_tp = renderer._tokenize_prompt({"prompt": text}, cut_params)
                warm_tp = renderer._tokenize_prompt({"prompt": text}, cut_params)
                n = len(stock_tp["prompt_token_ids"])
                if n != want_len or not (dict(stock_tp) == dict(armed_tp)
                                         == dict(warm_tp)):
                    g.mismatches += 1
                    print(f"golden: FAIL truncation side={side} len={n} want={want_len}")
                g.cases += 1
        finally:
            tok.truncation_side = orig_side
            g.reset_state()
        print(f"golden: truncation both sides ok (real path, max_length={want_len})")

        # 12. decline matrix: every shape returns exactly stock and counts 0
        matrix_text = "decline matrix <｜User｜> body text for the decline matrix"
        kw_base = dict(truncation=True, max_length=10**9, add_special_tokens=True)

        def decline(name, fn):
            g.arm(False)
            s_kind, s_res = _attempt(fn)
            g.arm(True)
            c0 = _calls(mod, tok)
            k_kind, k_res = _attempt(fn)
            if s_kind != k_kind or (s_kind == "ok" and not _enc_eq(s_res, k_res)):
                g.mismatches += 1
                print(f"golden: FAIL decline {name}: {s_kind} vs {k_kind}")
            if _calls(mod, tok) != c0:
                g.mismatches += 1
                print(f"golden: FAIL decline {name}: calls moved")
            g.cases += 1

        decline("return_offsets_mapping",
                lambda: tok(matrix_text, return_offsets_mapping=True, **kw_base))
        decline("return_tensors",
                lambda: tok(matrix_text, return_tensors="pt", **kw_base))
        decline("padding", lambda: tok(matrix_text, padding=True, **kw_base))
        decline("return_token_type_ids",
                lambda: tok(matrix_text, return_token_type_ids=True, **kw_base))
        decline("is_split_into_words",
                lambda: tok(matrix_text, is_split_into_words=True, **kw_base))
        decline("two-string batch",
                lambda: tok(["alpha text", "beta <｜User｜> text"], **kw_base))
        decline("text_pair", lambda: tok(matrix_text, "second sequence", **kw_base))
        print("golden: decline matrix 7/7 (stock-equal, calls unmoved)")

        # 13. backend leftover independence: a truncated stock call leaves the
        #     Rust backend's truncation flags ENABLED (set_truncation_and_padding
        #     never restores); a state built after it must stay enabled and the
        #     kit must match stock in both directions.
        cut_text = "truncate this <｜User｜> long enough body text to actually cut down"
        left_a = "leftover <｜User｜> alpha body <｜Assistant｜> beta body probe"
        left_b = "fresh <｜Assistant｜> text encoded after a truncated stock call"
        left_c = "cut <｜User｜> this one down after an untruncated stock call runs"
        g.arm(False)
        tok(cut_text, truncation=True, max_length=8, add_special_tokens=True)
        g.arm(True)
        g.reset_state()
        built_after = tok(left_a, truncation=True, max_length=10**9,
                          add_special_tokens=True)
        st = mod._DS41_TC_STATES[id(tok)]
        if not st["ok"]:
            raise SystemExit("golden: state built after a truncated stock call "
                             "disabled the kit")
        g.arm(False)
        stock_a = tok(left_a, truncation=True, max_length=10**9, add_special_tokens=True)
        g.arm(False)
        tok(cut_text, truncation=True, max_length=8, add_special_tokens=True)
        stock_b = tok(left_b, truncation=True, max_length=10**9, add_special_tokens=True)
        g.arm(True)
        kit_b = tok(left_b, truncation=True, max_length=10**9, add_special_tokens=True)
        g.arm(False)
        tok(left_b, truncation=True, max_length=10**9, add_special_tokens=True)
        stock_c = tok(left_c, truncation=True, max_length=8, add_special_tokens=True)
        g.arm(True)
        kit_c = tok(left_c, truncation=True, max_length=8, add_special_tokens=True)
        if not (_enc_eq(built_after, stock_a) and _enc_eq(stock_b, kit_b)
                and _enc_eq(stock_c, kit_c)):
            g.mismatches += 1
            print("golden: FAIL backend leftover independence")
        if not mod._DS41_TC_STATES[id(tok)]["ok"]:
            g.mismatches += 1
            print("golden: FAIL backend leftover: cache disarmed")
        g.cases += 1
        print("golden: backend leftover independence ok "
              "(build after truncated stock call stays enabled, both directions)")

        # 14. deep copies (multimodal processor + tokenizer pool shape)
        deep_text = texts[5]
        deep_kw = dict(params.get_encode_kwargs())
        g.arm(False)
        deep_stock = tok(deep_text, **deep_kw)
        g.arm(True)
        g.reset_state()
        orig_first = tok(deep_text, **deep_kw)
        if not _enc_eq(orig_first, deep_stock):
            g.mismatches += 1
            print("golden: FAIL deep copy warm-up")
        c_orig = _calls(mod, tok)
        copy1 = copy.deepcopy(tok)
        copy2 = copy.deepcopy(tok)
        r1 = copy1(deep_text, **deep_kw)  # copy1: own empty state, 0 -> 1
        r2 = copy2(deep_text, **deep_kw)  # copy2: own empty state, 0 -> 1
        r3 = copy1(deep_text, **deep_kw)  # copy1 warm, 1 -> 2
        r4 = copy2(deep_text, **deep_kw)  # copy2 warm, 1 -> 2
        if _calls(mod, tok) != c_orig:
            g.mismatches += 1
            print("golden: FAIL deep copy: original counters moved")
        for name, cp in (("copy1", copy1), ("copy2", copy2)):
            stc = mod._DS41_TC_STATES.get(id(cp))
            if stc is None or stc["calls"] != 2 or not stc["ok"]:
                g.mismatches += 1
                print(f"golden: FAIL deep copy {name}: own state not advanced")
        for label, r in (("r1", r1), ("r2", r2), ("r3", r3), ("r4", r4)):
            if not _enc_eq(r, deep_stock):
                g.mismatches += 1
                print(f"golden: FAIL deep copy {label}")
        g.cases += 1
        print("golden: deep-copy alternation ok (per-copy calls advance, "
              "original untouched, ids equal stock)")

        # 15. recursion: a re-entrant tok() call while a miss is in flight
        rec_text = "outer <｜User｜> prompt with an <｜Assistant｜> marker inside"
        g.arm(False)
        rec_stock = tok(rec_text, truncation=True, max_length=10**9,
                        add_special_tokens=True)
        g.arm(True)
        g.reset_state()
        real_stock_fn = tok._DS41_TC_STOCK_ENCODE_PLUS
        nested = []
        first_shot = [True]

        def _spying_stock(self, *a, **k):
            if first_shot[0]:
                first_shot[0] = False
                nested.append(tok(
                    "nested <｜User｜> probe while a miss is in flight",
                    truncation=True, max_length=10**9, add_special_tokens=True))
            return real_stock_fn(self, *a, **k)

        tok._DS41_TC_STOCK_ENCODE_PLUS = _spying_stock
        try:
            rec_got = tok(rec_text, truncation=True, max_length=10**9,
                          add_special_tokens=True)
        finally:
            del tok._DS41_TC_STOCK_ENCODE_PLUS
        st = mod._DS41_TC_STATES[id(tok)]
        assert st["calls"] == 1, f"golden: nested call counted ({st['calls']})"
        assert len(nested) == 1, "golden: nested call never happened"
        g.arm(False)
        nested_stock = tok("nested <｜User｜> probe while a miss is in flight",
                           truncation=True, max_length=10**9, add_special_tokens=True)
        assert _enc_eq(nested[0], nested_stock), "golden: nested call not stock ids"
        assert _enc_eq(rec_got, rec_stock), "golden: recursion outer mismatch"
        g.cases += 1
        print("golden: recursion guard ok (nested call declined to stock, "
              "no counter moved)")

        # 16. truncation sweep: several max_length values on both sides
        sweep_text = texts[5]
        orig_side = tok.truncation_side
        try:
            for side in ("right", "left"):
                tok.truncation_side = side
                for ml in (1, 5, 64, want_len, 4096, 10**9):
                    g.arm(False)
                    s_res = tok(sweep_text, truncation=True, max_length=ml,
                                add_special_tokens=True)
                    g.arm(True)
                    g.reset_state()
                    k_res = tok(sweep_text, truncation=True, max_length=ml,
                                add_special_tokens=True)
                    if not _enc_eq(s_res, k_res):
                        g.mismatches += 1
                        print(f"golden: FAIL sweep side={side} ml={ml}")
                    g.cases += 1
        finally:
            tok.truncation_side = orig_side
            g.reset_state()
        print("golden: truncation sweep 2x6 ok")

        # 17. desk fuzz: kit vs stock on keys AND values, cache stays armed
        n_fuzz = args.fuzz if args.fuzz is not None else (300 if desk else 0)
        if n_fuzz:
            frng = random.Random(SEED + 1)
            tag_pool = sorted(tag_ids)

            def fuzz_prompt():
                pieces = []
                for _ in range(frng.randint(1, 6)):
                    r = frng.random()
                    if r < 0.28:
                        base = frng.choice(list(texts.values()))
                        cut = frng.randrange(0, max(1, len(base) - 400))
                        pieces.append(base[cut:cut + frng.randint(50, 500)])
                    elif r < 0.42:
                        pieces.append(" ".join(frng.choice(tag_pool)
                                               for _ in range(frng.randint(1, 4))))
                    elif r < 0.50:
                        pieces.append(UNUSUAL)
                    elif r < 0.56:
                        pieces.append("line\r\nbreak\ttab nbsp end")
                    elif r < 0.62:
                        pieces.append("word repeat " * frng.randint(60, 800))
                    elif r < 0.68:
                        pieces.append(frng.choice(["", " ", " ", "\ufeff", "\u00a0"]))
                    elif r < 0.88:
                        pieces.append(make_text(frng, frng.randint(10, 240)))
                    else:
                        pieces.append(frng.choice(
                            ["a lone \ud800 surrogate", "tail \udfff surrogate",
                             "mixed \ud800<｜User｜> tag"]))
                return "".join(pieces)

            for i in range(n_fuzz):
                text = fuzz_prompt()
                g.arm(False)
                s_kind, s_res = _attempt(lambda t=text: tok(
                    t, truncation=True, max_length=10**9, add_special_tokens=True))
                g.arm(True)
                before = _calls(mod, tok)
                k_kind, k_res = _attempt(lambda t=text: tok(
                    t, truncation=True, max_length=10**9, add_special_tokens=True))
                after = _calls(mod, tok)
                st = mod._DS41_TC_STATES.get(id(tok))
                if s_kind != k_kind:
                    g.mismatches += 1
                    print(f"golden: FAIL fuzz {i}: stock {s_kind} vs kit {k_kind}")
                elif s_kind == "ok" and not _enc_eq(s_res, k_res):
                    g.mismatches += 1
                    print(f"golden: FAIL fuzz {i}: encoding differs "
                          f"(len={len(text)})")
                if st is None or not st["ok"]:
                    g.mismatches += 1
                    print(f"golden: FAIL fuzz {i}: cache disarmed")
                if after - before != 1:
                    g.mismatches += 1
                    print(f"golden: FAIL fuzz {i}: calls advanced {after - before}")
                g.cases += 1
                if g.mismatches > 10:
                    break
            print(f"golden: fuzz {min(i + 1, n_fuzz)}/{n_fuzz} prompts ok "
                  f"(keys+values vs stock, surrogates raise both sides, "
                  f"cache stayed armed)")

        if g.mismatches:
            print(f"tokencache golden: FAIL mismatches={g.mismatches}")
            return 2
        print(f"tokencache golden: PASS tags={len(tag_ids)}/{len(added)} "
              f"cases={g.cases} mismatches=0")
        return 0
    # (TemporaryDirectory cleaned up)


def load_desk(args):
    """Import the patched file through a minimal stub vllm package tree."""
    src = Path(args.desk_source).resolve()
    enc_src = Path(args.desk_encoding_src).resolve()
    root = Path(tempfile.mkdtemp(prefix="ds41tokencache-golden-"))
    (root / "vllm" / "entrypoints").mkdir(parents=True)
    (root / "vllm" / "utils").mkdir()
    (root / "vllm" / "tokenizers").mkdir()
    (root / "vllm" / "desk-src").mkdir()
    (root / "vllm" / "__init__.py").write_text("")
    (root / "vllm" / "entrypoints" / "__init__.py").write_text("")
    (root / "vllm" / "entrypoints" / "chat_utils.py").write_text(
        "ChatCompletionMessageParam = dict\n")
    (root / "vllm" / "utils" / "__init__.py").write_text("")
    stub_tools = Path("/path/to/image-layer/usr/local/lib/python3.12/dist-packages/vllm/utils/tool_names.py")
    if stub_tools.is_file():
        shutil.copyfile(stub_tools, root / "vllm" / "utils" / "tool_names.py")
    else:
        (root / "vllm" / "utils" / "tool_names.py").write_text(
            "def normalize_tool_namespace(tool):\n    return tool\n")
    (root / "vllm" / "tokenizers" / "__init__.py").write_text("")
    shutil.copyfile(enc_src, root / "vllm" / "tokenizers" / "deepseek_v41_encoding.py")
    hf_src = Path(getattr(args, "desk_hf_src", "") or "")
    if hf_src.is_file():
        # the fork's REAL get_cached_tokenizer (tokenizers/hf.py), cut from the
        # file copy like the renderer sources: the serving tokenizer is a copy
        # of the wrapper whose class is the dynamic CachedTokenizer built there,
        # and its deep copies rebuild through that function's __reduce__. The
        # first desk version stood an identity function in for it.
        import ast
        hf_text = hf_src.read_text()
        fn = next((n for n in ast.parse(hf_text).body
                   if isinstance(n, ast.FunctionDef) and n.name == "get_cached_tokenizer"),
                  None)
        if fn is None:
            raise SystemExit("golden: get_cached_tokenizer not found in the hf.py copy")
        cached_src = ast.get_source_segment(hf_text, fn)
        (root / "vllm" / "tokenizers" / "hf.py").write_text(
            "import contextlib\nimport copy\nHfTokenizer = object\n\n" + cached_src + "\n")
    else:
        (root / "vllm" / "tokenizers" / "hf.py").write_text(
            "HfTokenizer = object\n"
            "def get_cached_tokenizer(tokenizer):\n    return tokenizer\n")
    (root / "vllm" / "tokenizers" / "protocol.py").write_text(
        "class TokenizerLike:\n    @classmethod\n"
        "    def from_pretrained(cls, *a, **k):\n        raise NotImplementedError\n")
    # the fork's renderer/params/online files, copied as data for the desk
    # exec of the real call path (never imported from the unpacked tree)
    shutil.copyfile(args.desk_renderer_src, root / "vllm" / "desk-src" / "base.py")
    shutil.copyfile(args.desk_params_src, root / "vllm" / "desk-src" / "params.py")
    shutil.copyfile(args.desk_online_src, root / "vllm" / "desk-src" / "online_renderer.py")
    shutil.copyfile(src, root / "vllm" / "tokenizers" / "deepseek_v41.py")
    sys.path.insert(0, str(root))
    import vllm.tokenizers.deepseek_v41 as mod
    got = Path(getattr(mod, "__file__", "")).resolve()
    want = (root / "vllm" / "tokenizers" / "deepseek_v41.py").resolve()
    if got != want:
        raise SystemExit(f"golden: imported {got}, wanted {want}")
    return mod, root


if __name__ == "__main__":
    sys.exit(main())

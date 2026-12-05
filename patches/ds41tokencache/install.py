#!/usr/bin/env python3
"""Install/revert the DS41-TOKENCACHE front-end piece cache.

One model-specific source edit in vllm/tokenizers/deepseek_v41.py.  The cache
splits the rendered chat prompt at its calibrated added-token cut points and
tokenizes each text piece once, so an agent loop's re-sent history stops
paying the whole-prompt encode (a transient working set the allocator does
not hand back in full).  It changes
no engine, KV, scheduler, host or client setting; the active flag is a file, so
a single boot can run stock and armed requests.

The kit hooks the entry the real serving path executes: an `_encode_plus`
override inside `class _DeepseekV41Tokenizer`, which transformers routes
every `tok(...)` (`__call__`) and `tok.encode()` through, and which the
renderer's whole-prompt encode `tokenizer(prompt, **kwargs)`
(vllm/renderers/base.py:592) reaches on every chat request.

Usage:
  install.py --apply|--revert|--verify|--diff [--vllm-root DIR] [--model-dir DIR]
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import py_compile
import shutil
import sys
from pathlib import Path

DEFAULT_VLLM = "/usr/local/lib/python3.12/dist-packages/vllm"
DEFAULT_MODEL_DIR = "/model"
REL = "tokenizers/deepseek_v41.py"
MARK = "DS41-TOKENCACHE"
PIN_PRISTINE_MD5 = "d5044c35d61ad7a4879dc884b5bf8265"
PIN_PRISTINE_SHA = "0afb465c862ae1414f92e410bc8e0a16b918e03728d7ce254f35edbab65952f1"
PIN_PATCHED_MD5 = "aac28cee1ed8779d00e7ce0845333b87"
PIN_PATCHED_SHA = "fa5e648413f3c2243458ae9c338a1ff8ad0c4888c821f480c8dc91427a28f090"

# Insertion anchor: the tail of the wrapper's apply_chat_template (line 113
# keeps its exact stock bytes; the kit does not edit it).
ANCHOR = (
    "                return self.encode(prompt, add_special_tokens=False, "
    "**tokenizer_kwargs)\n"
    "            return prompt\n"
)

CLASS_BLOCK = '''

        # DS41-TOKENCACHE: hooks the one entry the real serving path executes.
        # The renderer tokenizes the rendered prompt with
        # tokenizer(prompt, **kwargs) (renderers/base.py:592) -> transformers
        # __call__ -> self._encode_plus(text=..., text_pair=..., **all_kwargs)
        # (tokenization_utils_base.py:2513); encode() lands in the same method
        # (tokenization_utils_base.py:2279).  The serving tokenizer is a copy
        # of this instance re-classed to a dynamic subclass of it
        # (tokenizers/hf.py get_cached_tokenizer; maybe_make_thread_pool wraps
        # it again the same way), so this override is inherited by every
        # object the prompt encode actually runs on.
        _DS41_TC_STOCK_ENCODE_PLUS = staticmethod(tokenizer.__class__._encode_plus)

        def _encode_plus(self, *args, **kwargs):
            # DS41-TOKENCACHE: one-sequence encodes the piece cache can answer
            # exactly are served from it; every other call is stock, forwarded
            # untouched.  transformers' __call__ passes text by keyword,
            # encode() positionally; both single-str shapes are served.
            if len(args) in (1, 2) and "text" not in kwargs:
                text = args[0]
                text_pair = kwargs.get("text_pair", args[1] if len(args) == 2 else None)
            elif len(args) == 0 and "text" in kwargs:
                text, text_pair = kwargs["text"], kwargs.get("text_pair")
            else:
                text, text_pair = None, None
            served = None
            if type(text) is str:
                served = _ds41_tokencache_encode_plus(
                    self, text, text_pair,
                    {key: val for key, val in kwargs.items()
                     if key != "text" and key != "text_pair"},
                )
            if served is not None:
                return served
            return super()._encode_plus(*args, **kwargs)
'''

HELPER_BLOCK = '''

# ---- DS41-TOKENCACHE (patches/ds41tokencache) ----
# Piece cache in front of the whole-prompt encode.  The kit hooks the entry
# transformers itself uses (see the override in _DeepseekV41Tokenizer above):
# the renderer tokenizes the rendered chat prompt with
# `tokenizer(prompt, truncation=True, max_length=N+1, add_special_tokens=True)`
# (vllm/renderers/base.py::_tokenize_prompt, line 592; kwargs from
# TokenizeParams.get_encode_kwargs, renderers/params.py:327-352), transformers
# 5.19 routes that through __call__ -> self._encode_plus(text=...,
# text_pair=..., **all_kwargs) (tokenization_utils_base.py:2513) and encode()
# through the same method (:2279).
#
# HF `tokenizers` splits an input string at its added-token occurrences before
# pre-tokenization/BPE and encodes the text between consecutive occurrences
# independently, so encode(prompt) equals concat(encode(chunk_0), tag_0,
# encode(chunk_1), tag_1, ...) and each chunk's ids are a pure function of the
# chunk's text.  Chat traffic is an agent loop that re-sends byte-identical
# history every turn, so caching chunk -> ids removes nearly all of the
# transient the full encode costs.
#
# Exactness is guarded by: calibrated cut points (only an added token whose
# encode is exactly its own id may cut), an identity backend normalizer, two
# build-time proofs (add_special_tokens changes nothing; the return carries
# only input_ids/attention_mask with an all-ones mask, learned and replayed),
# a sampled shadow verify that re-encodes small prompts against stock and
# permanently disables the cache on any difference, and a decline list that
# hands every shape the cache cannot answer exactly (pairs, batches, padding,
# tensors, offsets, ...) to stock before any state is touched.
#
# transformers' set_truncation_and_padding re-sets the Rust backend at the
# start of every _encode_plus, so the backend's persistent truncation/padding
# flags between calls are irrelevant to stock and to this kit -- they are not
# a build precondition (a truncated stock call leaves them enabled; an
# earlier version of this kit wrongly disabled on that).  Every stock call made here passes its
# truncation/padding strategy explicitly, which is what pins the answers.
#
# The serving path never fails because of this block: any exception falls back
# to the stock encode, and a stock failure propagates with the cache armed.
# State is per tokenizer OBJECT in a module registry keyed by id(tok), never
# an instance attribute: the serving tokenizer may be wrapped by a pool whose
# calls borrow deep copies of it (vllm/tokenizers/hf.py
# maybe_make_thread_pool), so several objects alternate and each builds its
# own small cache instead of deep-copying a 128 MiB one (the multimodal
# processor deep-copies the tokenizer too, renderers/base.py:108-112).
#
# Apache-2.0; _ds41_tc_pattern is copied from the vLLM project's
# _compile_added_tokens_pattern (vllm/tokenizers/deepseek_v41.py).
import json
import logging
import os
import re
import sys
import threading
import time
import weakref
from collections import OrderedDict

from transformers import BatchEncoding

_DS41_TC_LOG = logging.getLogger("vllm.ds41.tokencache")
_DS41_TC_LOCK = threading.Lock()
_DS41_TC_FLAG = os.environ.get("DS41_TOKENCACHE_FLAG")
_DS41_TC_MAX_BYTES = (
    max(0, int(os.environ.get("DS41_TOKENCACHE_MB", "128"))) * 1024 * 1024
)
_DS41_TC_VERIFY = max(0, int(os.environ.get("DS41_TOKENCACHE_VERIFY", "64")))
_DS41_TC_VERIFY_EVERY = max(
    1, int(os.environ.get("DS41_TOKENCACHE_VERIFY_EVERY", "128"))
)
_DS41_TC_VERIFY_MAXCHARS = max(
    0, int(os.environ.get("DS41_TOKENCACHE_VERIFY_MAXCHARS", "65536"))
)
_DS41_TC_LOG_EVERY = max(0, int(os.environ.get("DS41_TOKENCACHE_LOG_EVERY", "4096")))
_DS41_TC_LOG_SECONDS = max(
    0, int(os.environ.get("DS41_TOKENCACHE_LOG_SECONDS", "600"))
)
_DS41_TC_LOG_FIRST_CHARS = max(
    0, int(os.environ.get("DS41_TOKENCACHE_LOG_FIRST_CHARS", "20000"))
)
_DS41_TC_MISSING = object()
# Per tokenizer OBJECT; weakref.finalize drops each entry when its object is
# collected (pool copies are made and dropped under contention).
_DS41_TC_STATES = {}
_DS41_TC_LOCAL = threading.local()
# _encode_plus's own keyword names minus (text, text_pair): anything else in
# kwargs is a shape this kit does not know and declines.
_DS41_TC_KNOWN_KEYS = frozenset((
    "add_special_tokens", "padding_strategy", "truncation_strategy",
    "max_length", "stride", "is_split_into_words", "pad_to_multiple_of",
    "padding_side", "return_tensors", "return_token_type_ids",
    "return_attention_mask", "return_overflowing_tokens",
    "return_special_tokens_mask", "return_offsets_mapping",
    "return_length", "verbose", "split_special_tokens",
))


def _ds41_tc_pattern(tokens):
    """Match the longest added token at each position using shared prefixes.

    Copied from the vLLM project (Apache-2.0), upstream
    vllm/tokenizers/deepseek_v41.py::_compile_added_tokens_pattern.
    """
    if not tokens:
        return None

    trie: dict = {}
    for token in tokens:
        node = trie
        for char in token:
            node = node.setdefault(char, {})
        node[""] = {}  # End of a token, even if the node has children.

    def build(node: dict) -> str:
        branches = [
            re.escape(char) + build(child) for char, child in node.items() if char
        ]
        if not branches:
            return ""
        if "" in node:
            # Prefer a longer token before falling back to this prefix.
            return f"(?:{'|'.join(branches)})?"
        return branches[0] if len(branches) == 1 else f"(?:{'|'.join(branches)})"

    return re.compile(build(trie))


def _ds41_tc_entry_bytes(chunk, ids):
    """Conservative deterministic size of one cache entry, in bytes."""
    return sys.getsizeof(chunk) + sys.getsizeof(ids) + 28 * len(ids)


def _ds41_tc_identity_normalizer(norm):
    """True when the backend normalizer provably changes nothing.

    tokenizers 0.23 does not expose Sequence.normalizers to Python; read the
    serialized form ({"type": "Sequence", "normalizers": []}) instead, with
    the plain attribute as the forward-compatible path.
    """
    subs = getattr(norm, "normalizers", None)
    if isinstance(subs, (list, tuple)):
        return len(subs) == 0
    try:
        spec = json.loads(bytes(norm.__getstate__()).decode())
    except Exception:
        return False
    return (
        isinstance(spec, dict)
        and spec.get("type") == "Sequence"
        and spec.get("normalizers") == []
    )


def _ds41_tc_prove(tok, tag_ids):
    """Build-time proofs.  Returns (reason, learned return keys).

    Runs while the hook's recursion flag is held, so every probe below
    declines in the override and is a genuine stock encode.
    """
    tags = list(tag_ids)
    bracket = (
        tags[0] + " hello " + tags[min(1, len(tags) - 1)] + " world"
        if tags
        else "x"
    )
    # ~2K chars of mixed pieces: code, CJK, emoji, quotes, newlines.
    mixed = ("code `def f(x):\\r\\n\\treturn x * 2` value=3.14 \\u2014 caf\\u00e9 "
             "\\U0001f680 \\u9519\\u8bef\\u5904\\u7406 key:\\"val\\" <a href=\\"u\\"> "
             "&amp;</a> ") * 23
    probes = ["", "x", bracket, mixed]
    long_probe = "repeat me " * 400 + " tail"
    keys = None
    # Proof: specials add nothing -- otherwise a cached add_special_tokens
    # False concatenation could not answer add_special_tokens True calls.
    for probe in probes:
        with_added = tok(probe, truncation=True, max_length=10**9,
                         add_special_tokens=True)
        without = tok(probe, truncation=True, max_length=10**9,
                      add_special_tokens=False)
        if list(with_added["input_ids"]) != list(without["input_ids"]):
            return (f"add_special_tokens changes ids (probe {probe[:12]!r})", None)
        got_keys = tuple(with_added.keys())
        if keys is None:
            keys = got_keys
        elif got_keys != keys:
            return ("encoding keys differ between probes", None)
    # Proof: return shape -- the learned key set is replayed on every serve,
    # with attention_mask rebuilt as all ones (verified against stock here).
    for probe in probes + [long_probe]:
        enc = tok(probe, truncation=True, max_length=10**9, add_special_tokens=True)
        unknown = [key for key in enc.keys()
                   if key not in ("input_ids", "attention_mask")]
        if unknown:
            return (f"unexpected encoding keys: {unknown!r}", None)
        if "attention_mask" in enc and (
            list(enc["attention_mask"]) != [1] * len(enc["input_ids"])
        ):
            return ("attention_mask is not all ones", None)
    cut = tok(long_probe, truncation=True, max_length=8, add_special_tokens=True)
    if tuple(cut.keys()) != keys or len(cut["input_ids"]) != 8 or (
        "attention_mask" in cut and list(cut["attention_mask"]) != [1] * 8
    ):
        return ("truncated return shape unexpected", None)
    return None, keys


def _ds41_tc_build(tok):
    """Build the per-object state, or a disabled state with a reason."""
    reason = None
    tag_ids = {}
    pattern = None
    keys = ("input_ids",)
    side = getattr(tok, "truncation_side", None)
    if side not in ("right", "left"):
        reason = f"truncation_side unreadable: {side!r}"
    if reason is None:
        # Defensively read the Rust backend: a transformers version difference
        # must degrade to stock, never raise.  Its truncation/padding flags
        # are deliberately NOT a precondition (see the block header).
        backend = getattr(tok, "backend_tokenizer", None)
        if backend is None:
            backend = getattr(tok, "_tokenizer", None)
        if backend is None:
            reason = "no backend tokenizer handle"
        else:
            norm = getattr(backend, "normalizer", _DS41_TC_MISSING)
            if norm is _DS41_TC_MISSING:
                reason = "backend normalizer unreadable"
            elif norm is not None and not _ds41_tc_identity_normalizer(norm):
                reason = f"backend normalizer not identity: {norm!r}"
    if reason is None:
        try:
            added = tok.get_added_vocab()
            pattern = _ds41_tc_pattern(list(added))
            if pattern is None:
                reason = "empty added vocabulary"
            else:
                # Calibrate the cut points: a tag is an added token that
                # encodes to exactly its own id (model-vocab ids are < 128000,
                # so a 1-element list can only come from the added mapping).
                # The recursion flag is held: these are stock encodes.
                for text, tid in added.items():
                    if tok.encode(text, add_special_tokens=False) == [tid]:
                        tag_ids[text] = tid
        except Exception as exc:
            reason = f"calibration failed: {exc!r}"
    if reason is None:
        try:
            reason, keys = _ds41_tc_prove(tok, tag_ids)
        except Exception as exc:
            reason = f"proofs failed: {exc!r}"
    if reason is not None:
        _DS41_TC_LOG.warning("DS41-TOKENCACHE disabled: %s", reason)
        return {"ok": False, "reason": reason}
    armed = _DS41_TC_FLAG is None or os.path.exists(_DS41_TC_FLAG)
    _DS41_TC_LOG.info(
        "DS41-TOKENCACHE state built: tags=%d cap_mb=%d armed=%s",
        len(tag_ids), _DS41_TC_MAX_BYTES // (1024 * 1024), armed,
    )
    return {
        "ok": True, "split": pattern, "tag_ids": tag_ids,
        "keys": tuple(keys), "side": side,
        "store": OrderedDict(), "bytes": 0, "calls": 0, "chunks_hit": 0,
        "chunks_missed": 0, "tokens_hit": 0, "tokens_encoded": 0,
        "evictions": 0, "verified": 0,
        "served_logged": False,
        "calls_at_last_summary": 0, "t_last_summary": time.monotonic(),
    }


def _ds41_tc_state(tok):
    """Per-object state, built once, from the module registry.

    Never an instance attribute: pool copies and the multimodal processor's
    deep copy each get their own small state instead of copying a full one,
    and weakref.finalize drops the entry when the object is collected.
    """
    key = id(tok)
    state = _DS41_TC_STATES.get(key)
    if state is None:
        with _DS41_TC_LOCK:
            state = _DS41_TC_STATES.get(key)
            if state is None:
                try:
                    state = _ds41_tc_build(tok)
                except Exception:
                    _DS41_TC_LOG.exception("DS41-TOKENCACHE build failed")
                    state = {"ok": False, "reason": "build raised"}
                _DS41_TC_STATES[key] = state
                try:
                    weakref.finalize(tok, _DS41_TC_STATES.pop, key, None)
                except Exception:
                    pass
    return state


def _ds41_tc_serve(tok, text, kwargs, state):
    """Split at calibrated tags, serve pieces from the LRU, verify sampled."""
    chunks, tags, pos = [], [], 0
    for m in state["split"].finditer(text):
        tid = state["tag_ids"].get(m.group(0))
        if tid is None:
            continue  # non-tag added token: stays inside the text
        chunks.append(text[pos:m.start()])
        tags.append(tid)
        pos = m.end()
    chunks.append(text[pos:])

    store = state["store"]
    with _DS41_TC_LOCK:
        state["calls"] += 1
        hits, miss_idx = {}, []
        for i, chunk in enumerate(chunks):
            ids = store.get(chunk)
            if ids is None:
                miss_idx.append(i)
            else:
                store.move_to_end(chunk)
                hits[i] = ids
                state["chunks_hit"] += 1
                state["tokens_hit"] += len(ids)
    encoded = {}
    for i in miss_idx:  # encode outside the lock, through the captured stock
        encoded[i] = tok._DS41_TC_STOCK_ENCODE_PLUS(
            tok, chunks[i], add_special_tokens=False
        )["input_ids"]
    with _DS41_TC_LOCK:
        for i, ids in encoded.items():
            store[chunks[i]] = ids
            store.move_to_end(chunks[i])
            state["bytes"] += _ds41_tc_entry_bytes(chunks[i], ids)
            state["chunks_missed"] += 1
            state["tokens_encoded"] += len(ids)
        while state["bytes"] > _DS41_TC_MAX_BYTES and store:
            old_chunk, old_ids = store.popitem(last=False)
            state["bytes"] -= _ds41_tc_entry_bytes(old_chunk, old_ids)
            state["evictions"] += 1
    ids = []
    for i in range(len(chunks)):  # strict chunk order, hits and misses mixed
        piece = encoded.get(i)
        if piece is None:
            piece = hits[i]
        ids.extend(piece)
        if i < len(tags):
            ids.append(tags[i])
    max_length = kwargs.get("max_length")
    if (
        max_length is not None
        and len(ids) > max_length
        and getattr(kwargs.get("truncation_strategy"), "value",
                    kwargs.get("truncation_strategy")) == "longest_first"
    ):
        # Exact stock shape: longest_first truncates the same id list at
        # self.truncation_side, which the state read at build.
        ids = ids[:max_length] if state["side"] == "right" else ids[-max_length:]
    values = {"input_ids": ids}
    if "attention_mask" in state["keys"]:
        values["attention_mask"] = [1] * len(ids)
    out = BatchEncoding(values, None)
    verify = (
        state["calls"] <= _DS41_TC_VERIFY
        or state["calls"] % _DS41_TC_VERIFY_EVERY == 0
    ) and len(text) <= _DS41_TC_VERIFY_MAXCHARS
    if verify:
        # Tripwire, fail-closed: small prompts only, so the stock re-encode
        # here never recreates the big-prompt transient it guards against.
        stock = tok._DS41_TC_STOCK_ENCODE_PLUS(tok, text, text_pair=None, **kwargs)
        if set(stock.keys()) != set(out.keys()) or any(
            stock[key] != out[key] for key in stock.keys()
        ):
            state["ok"] = False
            _DS41_TC_LOG.error(
                "DS41-TOKENCACHE mismatch: served encoding differs from stock; "
                "cache disabled for this process"
            )
            return stock
        with _DS41_TC_LOCK:
            state["verified"] += 1
    # One-shot engagement line: the first SERVED call whose text is at least
    # DS41_TOKENCACHE_LOG_FIRST_CHARS chars.  A "state built" line only
    # proves the kit is ARMED in the process, not that requests reach it:
    # the renderer's start-up warm-up render (renderers/base.py:363, whose
    # chat params skip preprocess_chat and carry no tokenize=False) builds
    # the state at route registration, before any request has arrived.
    # This line is emitted after the ids are final (after the shadow verify,
    # when that call was verified), never on a declined or stock-fallback
    # call, once per tokenizer object, and is never allowed to raise.
    if not state["served_logged"] and len(text) >= _DS41_TC_LOG_FIRST_CHARS:
        state["served_logged"] = True
        try:
            _DS41_TC_LOG.info(
                "DS41-TOKENCACHE serving: first call over %d chars "
                "(chars=%d tokens=%d)",
                _DS41_TC_LOG_FIRST_CHARS, len(text), len(ids),
            )
        except Exception:
            pass
    # Summary line: call cadence OR a time heartbeat.  The heartbeat is
    # silent while idle (no call, no line); one call once LOG_SECONDS have
    # passed fires it, so continuous use costs at most ~144 lines a day next
    # to the engine's own one-line-per-10-s metrics, and a short measurement
    # window still shows one or two real lines.  LOG_SECONDS=0 disables the
    # time rule, LOG_EVERY=0 the call rule, LOG_EVERY=1 logs every call (desk
    # tests).  Hot path adds only one monotonic clock read and these checks.
    now = time.monotonic()
    if (
        (_DS41_TC_LOG_EVERY and state["calls"] % _DS41_TC_LOG_EVERY == 0)
        or (
            _DS41_TC_LOG_SECONDS
            and state["calls"] - state["calls_at_last_summary"] >= 1
            and now - state["t_last_summary"] >= _DS41_TC_LOG_SECONDS
        )
    ):
        state["calls_at_last_summary"] = state["calls"]
        state["t_last_summary"] = now
        _DS41_TC_LOG.info(
            "DS41-TOKENCACHE summary calls=%d chunks_hit=%d "
            "chunks_missed=%d tokens_hit=%d tokens_encoded=%d bytes=%d "
            "max_bytes=%d evictions=%d verified=%d",
            state["calls"], state["chunks_hit"], state["chunks_missed"],
            state["tokens_hit"], state["tokens_encoded"], state["bytes"],
            _DS41_TC_MAX_BYTES, state["evictions"], state["verified"],
        )
    return out


def _ds41_tokencache_encode_plus(tok, text, text_pair, kwargs):
    """Answer one single-str encode from the piece cache; None = stock.

    Every decline returns None before any state is built or logged and the
    override falls through to the stock method with its arguments untouched.
    """
    if getattr(_DS41_TC_LOCAL, "busy", False):
        return None  # re-entrant call on this thread: stock answers it
    if _DS41_TC_FLAG is not None and not os.path.exists(_DS41_TC_FLAG):
        return None  # disarmed: the flag file is checked on every call
    if type(text) is not str or text_pair is not None:
        return None
    pad = kwargs.get("padding_strategy")
    if pad is not None and pad is not False and getattr(pad, "value", pad) != "do_not_pad":
        return None
    trunc_val = getattr(kwargs.get("truncation_strategy"), "value",
                        kwargs.get("truncation_strategy"))
    if trunc_val not in (None, "do_not_truncate", "longest_first"):
        return None
    max_length = kwargs.get("max_length")
    if max_length is not None and (type(max_length) is not int or max_length <= 0):
        return None
    if trunc_val == "longest_first" and max_length is None:
        return None  # a truthy truncation strategy with max_length None declines
    if kwargs.get("stride") or kwargs.get("is_split_into_words"):
        return None
    if kwargs.get("pad_to_multiple_of") is not None:
        return None
    if kwargs.get("return_tensors") is not None:
        return None
    if kwargs.get("return_token_type_ids") is not None:
        return None
    if kwargs.get("return_attention_mask") is not None:
        return None
    for key in ("return_offsets_mapping", "return_overflowing_tokens",
                "return_special_tokens_mask", "return_length"):
        if kwargs.get(key):
            return None
    sst = kwargs.get("split_special_tokens")
    if sst is not None and (sst or sst != getattr(tok, "split_special_tokens", False)):
        return None
    if type(kwargs.get("add_special_tokens")) is not bool:
        return None
    if not _DS41_TC_KNOWN_KEYS.issuperset(kwargs):
        return None  # unknown keys: a shape the kit does not know
    state = None
    _DS41_TC_LOCAL.busy = True
    try:
        state = _ds41_tc_state(tok)
        if not state.get("ok"):
            return None
        return _ds41_tc_serve(tok, text, kwargs, state)
    except Exception:
        # Only a failure the stock path does not share is the kit's fault.
        # A prompt carrying a lone surrogate (a JSON \\udXXX escape survives
        # json.loads; surrogateescape-decoded tool output can carry one)
        # makes the Rust encoder raise on the stock path too -- latching
        # disabled there would silently disarm the cache for the rest of the
        # boot and give back the risk this kit removes.  If stock also
        # raises, propagate stock's exception and stay armed.  Partial
        # counter/store updates before the exception are harmless: counters
        # only feed the summary line, and the store only ever receives
        # complete (chunk, ids) pairs inserted under the lock, so the next
        # call recomputes whatever chunk it misses.
        try:
            stock = tok._DS41_TC_STOCK_ENCODE_PLUS(tok, text, text_pair=None, **kwargs)
        except Exception:
            raise
        if state is not None:
            state["ok"] = False  # stock succeeded where the kit failed: ours
        else:
            _DS41_TC_STATES.pop(id(tok), None)  # nothing built: retry later
        _DS41_TC_LOG.exception(
            "DS41-TOKENCACHE error: cache disabled for this process; "
            "stock encode used"
        )
        return stock
    finally:
        _DS41_TC_LOCAL.busy = False
# ---- end DS41-TOKENCACHE ----
'''


def digest(data: str) -> tuple[str, str]:
    return hashlib.md5(data.encode()).hexdigest(), hashlib.sha256(data.encode()).hexdigest()


def patched_text(pristine: str) -> str:
    if pristine.count(ANCHOR) != 1:
        raise SystemExit("install: class-body anchor not exactly-once")
    if not pristine.endswith("\n"):
        raise SystemExit("install: pristine file does not end with a newline")
    return pristine.replace(ANCHOR, ANCHOR + CLASS_BLOCK, 1) + HELPER_BLOCK


def check_model_dir(model_dir: Path) -> None:
    """The registry row that selects this wrapper must be the one in use."""
    cfg = model_dir / "config.json"
    if not cfg.is_file():
        raise SystemExit(f"install: missing {cfg}")
    try:
        model_type = json.loads(cfg.read_text()).get("model_type")
    except Exception as exc:
        raise SystemExit(f"install: unreadable {cfg}: {exc}")
    if model_type != "deepseek_v41":
        raise SystemExit(
            f"install: model_type is {model_type!r}, not 'deepseek_v41'; "
            "this patch would never run -- refusing"
        )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--revert", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--vllm-root", default=DEFAULT_VLLM)
    ap.add_argument("--model-dir", default=DEFAULT_MODEL_DIR)
    args = ap.parse_args()
    path = Path(args.vllm_root) / REL
    if not path.is_file():
        print(f"install: missing {path}", file=sys.stderr)
        return 2
    text = path.read_text()
    pristine_backup = Path(str(path) + ".ds41tokencache.orig")
    m, s = digest(text)

    if args.diff:
        if MARK in text:
            print("install: already patched; nothing to diff", file=sys.stderr)
            return 2
        print("".join(difflib.unified_diff(
            text.splitlines(True), patched_text(text).splitlines(True),
            fromfile="stock", tofile="patched")))
        return 0

    if args.apply:
        if MARK in text:
            if (m, s) != (PIN_PATCHED_MD5, PIN_PATCHED_SHA):
                print(
                    f"install: marker present but bytes are not the pinned "
                    f"patch ({m}/{s}) -- refusing",
                    file=sys.stderr,
                )
                return 2
            print("install: already patched")
        else:
            if (m, s) != (PIN_PRISTINE_MD5, PIN_PRISTINE_SHA):
                print(f"install: pristine pin mismatch {m}/{s}", file=sys.stderr)
                return 2
            check_model_dir(Path(args.model_dir))
            new = patched_text(text)
            shutil.copyfile(path, pristine_backup)
            tmp = Path(str(path) + ".ds41tokencache.tmp")
            tmp.write_text(new)
            py_compile.compile(str(tmp), doraise=True)
            tmp.replace(path)
            print("install: applied", MARK)
        text = path.read_text()
        m, s = digest(text)
        if (m, s) != (PIN_PATCHED_MD5, PIN_PATCHED_SHA):
            print(f"install: patched pin mismatch {m}/{s}", file=sys.stderr)
            return 2
        print("install: verify PASS")
        return 0

    if args.revert:
        if pristine_backup.is_file():
            shutil.copyfile(pristine_backup, path)
            print("install: reverted from backup")
        else:
            print("install: no backup; refusing to guess", file=sys.stderr)
            return 2
        return 0

    if args.verify:
        if (m, s) != (PIN_PATCHED_MD5, PIN_PATCHED_SHA):
            print(f"install: NOT PATCHED ({m}/{s})", file=sys.stderr)
            return 2
        print("install: verify PASS")
        return 0

    print("install: choose --apply|--revert|--verify|--diff", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())

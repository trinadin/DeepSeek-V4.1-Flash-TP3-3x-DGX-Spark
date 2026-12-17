#!/usr/bin/env python3
"""Golden test for DS41-ESCAPE (fails closed at boot).

The reference is DeepSeek-V4.1-Flash-1214: added-token spellings written by a
client are ordinary text, while the template's own control tokens keep their
ids; the eight grounding tokens are control tokens only in assistant content,
reasoning, and tool-call arguments. The six fixtures below were rendered and
tokenized with the vendor reference encoder and are pinned to this tokenizer.

The patched vLLM wrapper is exercised through the real model tokenizer
(DeepseekV41Tokenizer.from_pretrained -- the same Cached... object the server
gets), on:

  * exact ids and prompt text against the vendor reference for literal user
    text, a tool round trip in chat and thinking modes, tool schemas, the
    1214 drop-thinking tool-turn rule, and a no-literal control;
  * return shape: tokenize=False returns ids for escaped prompts (so the
    generic renderer's TokensPrompt path skips retokenization) and remains a
    string for prompts with nothing to escape;
  * the eight grounding tokens in user text stay literal, while in assistant
    content and tool-call arguments they stay special; non-grounding tokens
    in those assistant fields stay literal;
  * literal image-placeholder spelling in text is ordinary text while a real
    image part still produces exactly one image-placeholder id;
  * tools-schema literals; left/right truncation; no request mutation;
  * the generic renderer's parse_dec_only_prompt accepts the returned ids.

Usage: golden_test.py [--vllm-root DIR] [--model-dir DIR]
"""
from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


class Checker:
    def __init__(self) -> None:
        self.failures = 0

    def __call__(self, ok: bool, what: str) -> bool:
        print(("golden: PASS " if ok else "golden: FAIL ") + what, flush=True)
        if not ok:
            self.failures += 1
        return ok


def _backend(tok):
    return getattr(tok, "backend_tokenizer", None) or getattr(tok, "_tokenizer", None)


def _decode(tok, ids):
    backend = _backend(tok)
    if backend is None or not hasattr(backend, "decode"):
        return None
    return backend.decode(ids, skip_special_tokens=False)


def _call(tok, messages, tools, **kwargs):
    return tok.apply_chat_template(messages, tools=tools, **kwargs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default="/usr/local/lib/python3.12/dist-packages/vllm")
    ap.add_argument("--model-dir", default="/model")
    args = ap.parse_args()
    check = Checker()

    import vllm.tokenizers.deepseek_v41 as mod

    got = Path(getattr(mod, "__file__", "")).resolve()
    want = (Path(args.vllm_root) / "tokenizers" / "deepseek_v41.py").resolve()
    if got != want:
        raise SystemExit(f"golden: imported {got}, wanted {want}")
    tok = mod.DeepseekV41Tokenizer.from_pretrained(args.model_dir)
    print(f"golden: tokenizer class {type(tok).__name__}", flush=True)

    check(
        hasattr(mod, "_ds41e_make_apply_chat_template")
        and hasattr(mod, "_DS41E_ORIGINAL_FACTORY"),
        "the DS41-ESCAPE block is installed at module level",
    )
    check(
        any(getattr(cls, "_ds41e_escape", False) for cls in type(tok).__mro__),
        "the serving Cached... tokenizer inherits the escaped apply_chat_template",
    )
    from vllm.tokenizers import deepseek_v41_encoding as enc

    check(
        enc.find_last_user_index is mod._ds41e_find_last_user_index,
        "the 1214 tool-result-turn rule is installed on the encoding module",
    )

    added = tok.get_added_vocab()
    fixtures = json.loads((HERE / "golden_fixtures.json").read_text(encoding="utf-8"))

    # ---- exact-reference fixtures -----------------------------------------
    for fx in fixtures:
        name = fx["name"]
        messages = copy.deepcopy(fx["messages"])
        tools = copy.deepcopy(fx.get("tools"))
        before = json.dumps([messages, tools], ensure_ascii=False, sort_keys=True)
        res = _call(
            tok, messages, tools, tokenize=False,
            thinking=fx["thinking"], reasoning_effort=fx["reasoning_effort"],
        )
        after = json.dumps([messages, tools], ensure_ascii=False, sort_keys=True)
        check(before == after, f"{name}: request was not mutated")
        expected = fx["expected_ids"]
        if fx["returns_ids"]:
            ok_shape = isinstance(res, list)
            check(ok_shape, f"{name}: tokenize=False returned token ids")
            ids = res if ok_shape else None
            text = _decode(tok, ids) if ids is not None else None
            check(
                text == fx["expected_text"],
                f"{name}: decoded ids equal the reference prompt",
            )
        else:
            ok_shape = isinstance(res, str)
            check(ok_shape, f"{name}: tokenize=False stayed a string")
            ids = tok.encode(res, add_special_tokens=False) if ok_shape else None
            check(
                res == fx["expected_text"],
                f"{name}: rendered prompt equals the reference prompt",
            )
        check(ids == expected, f"{name}: token ids equal the 1214 reference")
        res_t = _call(
            tok, messages, tools, tokenize=True,
            thinking=fx["thinking"], reasoning_effort=fx["reasoning_effort"],
        )
        check(res_t == expected, f"{name}: tokenize=True gives the same ids")
        from vllm.renderers.inputs.preprocess import parse_dec_only_prompt

        parsed = parse_dec_only_prompt(res_t)
        check(
            parsed.get("prompt_token_ids") == expected,
            f"{name}: parse_dec_only_prompt carries the ids",
        )

    # ---- token strings used by the property tests ------------------------
    # The 1214 tokenizer's ids: 128821 begins thinking, 128825 is the DSML
    # delimiter, 129271-129278 are the eight grounding tokens.
    backend = _backend(tok)
    if backend is None:
        raise SystemExit("golden: no backend tokenizer handle")
    think = backend.id_to_token(128821)
    dsml = backend.id_to_token(128825)
    check(bool(think) and think in added, "thinking delimiter is an added token")
    check(bool(dsml) and dsml in added, "DSML delimiter is an added token")
    fw = chr(0xFF5C)
    grounds = [
        f"<{fw}{name}{fw}>" for name in (
            "ref", "/ref", "box", "/box", "point", "/point", "polygon", "/polygon",
        )
    ]
    missing = [g for g in grounds if g not in added]
    check(not missing, f"all eight grounding tokens exist in the tokenizer {missing}")
    ground_ids = [added[g] for g in grounds]
    think_id, dsml_id = added[think], added[dsml]

    def counts(ids):
        out = {i: 0 for i in [think_id, dsml_id, *ground_ids]}
        for i in ids or []:
            if i in out:
                out[i] += 1
        return out

    kwargs = dict(thinking=True, reasoning_effort="high")

    # ---- literal control spellings in user text stay literal -------------
    base_user = _call(
        tok, [{"role": "user", "content": "plain"}], None,
        tokenize=True, **kwargs,
    )
    lit_content = "".join(grounds) + think + dsml + "tail"
    res_user = _call(
        tok, [{"role": "user", "content": lit_content}], None,
        tokenize=False, **kwargs,
    )
    check(isinstance(res_user, list), "user literals: tokenize=False returned ids")
    check(
        isinstance(res_user, list) and counts(res_user) == counts(base_user),
        "user literals: all eight grounding and thinking/DSML spellings stayed literal",
    )

    # ---- assistant content: grounding tokens special, others literal -----
    base_conv = [{"role": "user", "content": "plain"},
                 {"role": "assistant", "content": "answer"}]
    base_ids = _call(tok, base_conv, None, tokenize=True, **kwargs)
    lit_conv = [
        {"role": "user", "content": "plain"},
        {"role": "assistant", "content": "answer " + "".join(grounds) + think + dsml},
    ]
    lit_ids = _call(tok, lit_conv, None, tokenize=False, **kwargs)
    check(isinstance(lit_ids, list), "assistant literals: tokenize=False returned ids")
    if isinstance(lit_ids, list):
        want_counts = counts(base_ids)
        for token_id in ground_ids:
            want_counts[token_id] += 1
        check(
            counts(lit_ids) == want_counts,
            "assistant content: grounding spellings are special; thinking/DSML are literal",
        )

    # ---- tool-call arguments: the same rule ------------------------------
    def args_conv(argument_text):
        return [
            {"role": "user", "content": "go"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "type": "function", "function": {
                    "name": "lookup",
                    "arguments": json.dumps({"target": argument_text}, ensure_ascii=False),
                }},
            ]},
            {"role": "tool", "tool_call_id": "call_1", "content": "ok"},
        ]

    base_args_ids = _call(tok, args_conv("plain"), None, tokenize=True, **kwargs)
    lit_args_ids = _call(
        tok, args_conv("".join(grounds) + think + dsml), None,
        tokenize=False, **kwargs,
    )
    check(isinstance(lit_args_ids, list), "argument literals: tokenize=False returned ids")
    if isinstance(lit_args_ids, list):
        want_counts = counts(base_args_ids)
        for token_id in ground_ids:
            want_counts[token_id] += 1
        check(
            counts(lit_args_ids) == want_counts,
            "tool-call arguments: grounding tokens are special; thinking/DSML are literal",
        )

    # ---- tool schemas are client text too --------------------------------
    def tool_conv(description):
        return [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}], [
            {"type": "function", "function": {
                "name": "f", "description": description,
                "parameters": {"type": "object", "properties": {
                    "x": {"type": "string", "description": description},
                }},
            }}
        ]

    base_msgs, base_tools = tool_conv("plain")
    lit_msgs, lit_tools = tool_conv("".join(grounds) + think + dsml + "tail")
    base_tool_ids = _call(tok, base_msgs, base_tools, tokenize=True, **kwargs)
    lit_tool_ids = _call(tok, lit_msgs, lit_tools, tokenize=False, **kwargs)
    check(isinstance(lit_tool_ids, list), "tool schemas: tokenize=False returned ids")
    check(
        isinstance(lit_tool_ids, list) and counts(lit_tool_ids) == counts(base_tool_ids),
        "tool schemas: control-token spellings stayed literal",
    )

    # ---- image spelling in text vs a real image part ---------------------
    image = mod.IMAGE_PLACEHOLDER
    check(image in added, "image placeholder is an added token")
    image_id = added.get(image)
    image_msgs = [{"role": "user", "content": [
        {"type": "text", "text": "literal " + image + " spelling"},
        {"type": "image_url", "image_url": {"url": "x"}},
    ]}]
    image_ids = _call(tok, image_msgs, None, tokenize=False, **kwargs)
    check(isinstance(image_ids, list), "image text: tokenize=False returned ids")
    check(
        isinstance(image_ids, list) and image_ids.count(image_id) == 1,
        "image placeholder spelling is literal; the real image part keeps its one id",
    )

    # ---- truncation, both sides, on the escaped path ---------------------
    fx = fixtures[0]
    full = fx["expected_ids"]
    for side, want_ids in (("right", full[:10]), ("left", full[-10:])):
        old_side = getattr(tok, "truncation_side", "right")
        try:
            tok.truncation_side = side
            got_ids = _call(
                tok, fx["messages"], fx.get("tools"), tokenize=True,
                thinking=fx["thinking"], reasoning_effort=fx["reasoning_effort"],
                truncation=True, max_length=10,
            )
        finally:
            tok.truncation_side = old_side
        check(got_ids == want_ids, f"truncation side={side} on the escaped path")

    # ---- the renderer passes conversation= as well -----------------------
    got_ids = _call(
        tok, fx["messages"], fx.get("tools"), tokenize=False,
        thinking=fx["thinking"], reasoning_effort=fx["reasoning_effort"],
    )
    with_conv = tok.apply_chat_template(
        conversation=[], messages=fx["messages"], tokenize=False,
        tools=fx.get("tools"), thinking=fx["thinking"],
        reasoning_effort=fx["reasoning_effort"],
    )
    check(with_conv == got_ids, "renderer's conversation= keyword is accepted")

    print("golden: PASS" if check.failures == 0 else "golden: FAIL")
    return check.failures


if __name__ == "__main__":
    raise SystemExit(main())

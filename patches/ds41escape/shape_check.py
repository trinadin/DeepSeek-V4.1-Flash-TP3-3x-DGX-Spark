#!/usr/bin/env python3
"""Shape check for DS41-ESCAPE against the real installed objects.

Fails closed at boot if the block is absent, the live tokenizer class did not
inherit the escaped apply_chat_template, or a literal grounding-token spelling
in user text still becomes a control id. Run with the image's python and the
model mounted (default /model).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MARK = "# ---- DS41-ESCAPE ----"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vllm-root", default="/usr/local/lib/python3.12/dist-packages/vllm")
    ap.add_argument("--model-dir", default="/model")
    args = ap.parse_args()
    fails = []

    def say(ok: bool, msg: str) -> None:
        print(("  ok   " if ok else "  FAIL ") + msg)
        if not ok:
            fails.append(msg)

    import vllm.tokenizers.deepseek_v41 as mod

    src = Path(mod.__file__).read_text()
    say(MARK in src, "DS41-ESCAPE block is in deepseek_v41.py")
    say(hasattr(mod, "_DS41E_ORIGINAL_FACTORY"), "factory wrapper is installed")
    say(hasattr(mod, "_ds41e_make_apply_chat_template"), "escape factory is defined")
    say(
        mod.get_deepseek_v41_tokenizer is not mod._DS41E_ORIGINAL_FACTORY,
        "get_deepseek_v41_tokenizer is the escape wrapper",
    )

    tok = mod.DeepseekV41Tokenizer.from_pretrained(args.model_dir)
    mro = type(tok).__mro__
    say(
        any(getattr(cls, "_ds41e_escape", False) for cls in mro),
        "live tokenizer class inherited the escaped apply_chat_template",
    )
    fn = getattr(tok.apply_chat_template, "__func__", None)
    say(
        fn is not None and "_ds41e_make_apply_chat_template" in fn.__qualname__,
        "the live bound apply_chat_template is the kit's function",
    )
    from vllm.tokenizers import deepseek_v41_encoding as enc

    say(
        enc.find_last_user_index is mod._ds41e_find_last_user_index,
        "the 1214 tool-result turn rule is installed on the encoding module",
    )

    added = tok.get_added_vocab()
    grounds = sorted(mod._DS41E_GROUNDING_TOKENS)
    say(
        all(g in added for g in grounds),
        "all eight grounding tokens are in the live added vocabulary",
    )
    say(
        all(
            tok.encode(g, add_special_tokens=False) == [added[g]] for g in grounds
        ),
        "each grounding token encodes to itself in the stock tokenizer",
    )
    # A grounding spelling in user text must stay literal, not become a control
    # id. This is the actual 1214 failure mode in miniature.
    lit = grounds[0]
    ids = tok.apply_chat_template(
        [{"role": "user", "content": "x " + lit + " y"}],
        tokenize=False,
        thinking=False,
    )
    say(isinstance(ids, list), "literal-token prompt is returned as token ids")
    say(
        isinstance(ids, list) and ids.count(added[lit]) == 0,
        "literal grounding-token spelling in user text is not a control id",
    )

    print("shape[ds41escape]: PASS" if not fails else "shape[ds41escape]: FAIL")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())

# ---- DS41-ESCAPE ----
# SPDX-License-Identifier: Apache-2.0 AND MIT
# SPDX-FileCopyrightText: Copyright contributors to the vLLM project
# SPDX-FileCopyrightText: Copyright (c) 2023 DeepSeek
#
# Literal added-token spelling for DeepSeek V4.1 chat prompts.
#
# The 1214 reference encoder tokenizes intact prompt spans: every added token
# that comes from client text is ordinary text, while the template's own
# control tokens keep their ids. This old vLLM image instead hands the whole
# rendered prompt to the tokenizer as one string, so user text or a tool result
# containing a spelling of a DSML marker, a thinking delimiter, or a tool-call
# tag becomes a control token.
#
# Port of the upstream vLLM `deepseek_v41.py` escape mechanism (Apache-2.0)
# plus the 1214 encoder's grounding-token rule (MIT, DeepSeek): a per-call
# nonce wraps each client-written added token in private-use sentinels. When
# the rendered prompt contains a sentinel, apply_chat_template tokenizes the
# prompt itself with a copy of the backend whose added vocabulary is disabled,
# splitting plain spans at real control tokens. It returns token ids even when
# the caller asked for tokenize=False: the generic renderer accepts a token
# prompt (parse_dec_only_prompt -> TokensPrompt) and so never re-tokenizes the
# sentinel text. With no sentinel the old text path is untouched.
#
# The kit deliberately leaves the client path's memory optimisations alone:
# prompts with literal control-token spellings take the local whole-prompt
# encode in exchange for exactness; prompts without one keep the tokenizer
# piece cache and the old text path exactly as before.
#
# Adapted from vLLM's tokenizers/deepseek_v41.py (Apache-2.0) and
# DeepSeek-V4.1-Flash-1214 encoding/encoding.py (MIT).
import functools as _ds41e_functools
import json as _ds41e_json
import re as _ds41e_re
import uuid as _ds41e_uuid

_DS41E_ESCAPE_OPEN = "\ue000"
_DS41E_ESCAPE_CLOSE = "\ue001"
_DS41E_GROUNDING_TOKENS = frozenset(
    {
        f"<{chr(0xFF5C)}ref{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}/ref{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}box{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}/box{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}point{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}/point{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}polygon{chr(0xFF5C)}>",
        f"<{chr(0xFF5C)}/polygon{chr(0xFF5C)}>",
    }
)


def _ds41e_compile_added_tokens_pattern(tokens):
    """Match the longest added token at each position using shared prefixes.

    vLLM upstream, tokenizers/deepseek_v41.py:_compile_added_tokens_pattern.
    """
    if not tokens:
        return None
    trie = {}
    for token in tokens:
        node = trie
        for char in token:
            node = node.setdefault(char, {})
        node[""] = {}

    def build(node):
        branches = [
            _ds41e_re.escape(char) + build(child)
            for char, child in node.items()
            if char
        ]
        if not branches:
            return ""
        if "" in node:
            return f"(?:{'|'.join(branches)})?"
        return branches[0] if len(branches) == 1 else f"(?:{'|'.join(branches)})"

    return _ds41e_re.compile(build(trie))


def _ds41e_make_escape(pattern, nonce):
    prefix = f"{_DS41E_ESCAPE_OPEN}{nonce}:"

    def escape(text):
        if text is not None and not isinstance(text, str):
            raise ValueError(
                f"DeepSeek V4.1 expects text, got {type(text).__name__}"
            )
        if pattern is None or text is None:
            return text
        return pattern.sub(
            lambda match: f"{prefix}{match.group(0)}{_DS41E_ESCAPE_CLOSE}",
            text,
        )

    return escape


def _ds41e_escape_deep(value, escape):
    if isinstance(value, dict):
        return {
            _ds41e_escape_deep(key, escape): _ds41e_escape_deep(item, escape)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_ds41e_escape_deep(item, escape) for item in value]
    return escape(value) if isinstance(value, str) else value


def _ds41e_parse_tool_call_arguments(arguments):
    """The same parsing encode_arguments_to_dsml performs, done before escaping."""
    parsed = arguments
    if not isinstance(parsed, dict):
        for _ in range(2):
            if isinstance(parsed, str):
                try:
                    parsed = _ds41e_json.loads(parsed)
                except Exception:
                    break
            else:
                break
        if not isinstance(parsed, dict):
            parsed = {"arguments": arguments}
    return parsed


def _ds41e_normalize_messages(messages, escape, escape_assistant):
    # The generic renderer's conversation has already flattened text parts with
    # '\n'. V4.1 encodes the original messages with '\n\n'. Keep the old
    # normalization here and add the escaping the reference encoder gets from
    # its _Prompt spans.
    result = [dict(copy.deepcopy(message)) for message in messages]
    for message in result:
        role = message.get("role")
        if role not in (
            "system",
            "developer",
            "user",
            "assistant",
            "tool",
            "latest_reminder",
        ):
            raise ValueError(f"Invalid role: {role}")
        if role == "developer":
            message["role"] = "system"
            role = "system"
        if "reasoning" in message:
            message["reasoning_content"] = message["reasoning"]

        # Assistant content, reasoning, and tool-call arguments keep the eight
        # grounding tokens (as the 1214 reference does); every other added token
        # written by a client is plain text.
        text_escape = escape_assistant if role == "assistant" else escape
        if "reasoning_content" in message:
            message["reasoning_content"] = text_escape(message["reasoning_content"])
        content = message.get("content")
        if isinstance(content, list):
            parts = []
            for block in content:
                part_type = block.get("type")
                if part_type in ("text", "input_text", "output_text"):
                    parts.append(text_escape(block.get("text", "")))
                elif part_type in ("image_url", "input_image", "image_pil"):
                    parts.append(IMAGE_PLACEHOLDER)
                else:
                    raise ValueError(
                        "DeepSeek V4.1 supports text and image content only; "
                        f"got {part_type!r}"
                    )
            message["content"] = "\n\n".join(parts)
        elif content is not None:
            message["content"] = text_escape(content)

        for tool_call in message.get("tool_calls") or []:
            function = tool_call["function"]
            function["name"] = escape(function.get("name"))
            function["arguments"] = _ds41e_escape_deep(
                _ds41e_parse_tool_call_arguments(function.get("arguments")),
                escape_assistant,
            )
        if "tools" in message:
            message["tools"] = _ds41e_escape_deep(message["tools"], escape)
        if "response_format" in message:
            message["response_format"] = _ds41e_escape_deep(
                message["response_format"], escape
            )
    return result


@_ds41e_functools.lru_cache(maxsize=2)
def _ds41e_plain_tokenizer(backend, vocab_size, added_count):
    # A copy of the backend without the added vocabulary, so reserved tokens in
    # client text encode as the ordinary text they spell. The same snapshot has
    # no padding/truncation: never let batch settings leak into a slice.
    data = _ds41e_json.loads(backend.to_str())
    data["added_tokens"] = []
    data["padding"] = None
    data["truncation"] = None
    return type(backend).from_str(
        _ds41e_json.dumps(data, ensure_ascii=False)
    )


def _ds41e_vocab_size(backend):
    get_size = getattr(backend, "get_vocab_size", None)
    if get_size is None:
        return 0
    try:
        return get_size(with_added_tokens=False)
    except TypeError:
        return get_size(False)


def _ds41e_tokenize_escaped(tokenizer, prompt, nonce, added_vocab, added_re):
    backend = getattr(tokenizer, "backend_tokenizer", None)
    if backend is None:
        backend = getattr(tokenizer, "_tokenizer", None)
    if backend is None:
        raise RuntimeError(
            "DeepSeek V4.1 needs a tokenizers-backed tokenizer to encode "
            "reserved tokens in text as plain text"
        )
    added_count = len(backend.get_added_tokens_decoder())
    plain = _ds41e_plain_tokenizer(backend, _ds41e_vocab_size(backend), added_count)

    sentinel_re = _ds41e_re.compile(
        _ds41e_re.escape(_DS41E_ESCAPE_OPEN + nonce + ":")
        + r"(.*?)"
        + _ds41e_re.escape(_DS41E_ESCAPE_CLOSE),
        _ds41e_re.DOTALL,
    )
    # Added tokens outside the sentinels (even split parts) are control tokens;
    # the text between them is encoded whole, as in the reference encoder.
    regions = []
    special_ids = []
    run = []
    for index, part in enumerate(sentinel_re.split(prompt)):
        if index % 2:
            run.append(part)
            continue
        pos = 0
        for match in added_re.finditer(part):
            run.append(part[pos : match.start()])
            regions.append("".join(run))
            run.clear()
            special_ids.append(added_vocab[match.group(0)])
            pos = match.end()
        run.append(part[pos:])
    regions.append("".join(run))

    encode_batch = getattr(plain, "encode_batch_fast", None)
    if encode_batch is None:
        encode_batch = plain.encode_batch
    encodings = encode_batch(regions, add_special_tokens=False)
    ids = []
    for encoding, special_id in zip(encodings, special_ids):
        ids.extend(encoding.ids)
        ids.append(special_id)
    ids.extend(encodings[-1].ids)
    return ids


def _ds41e_make_apply_chat_template(added_vocab):
    added_re = _ds41e_compile_added_tokens_pattern(list(added_vocab))
    assistant_re = _ds41e_compile_added_tokens_pattern(
        [token for token in added_vocab if token not in _DS41E_GROUNDING_TOKENS]
    )

    def _apply_chat_template(self, messages, tools=None, **kwargs):
        nonce = _ds41e_uuid.uuid4().hex
        escape = _ds41e_make_escape(added_re, nonce)
        escape_assistant = _ds41e_make_escape(assistant_re, nonce)
        conversation = _ds41e_normalize_messages(
            messages, escape, escape_assistant
        )
        if tools:
            system = (
                conversation[0]
                if conversation and conversation[0]["role"] == "system"
                else None
            )
            if system is None:
                system = {"role": "system", "content": ""}
                conversation.insert(0, system)
            system["tools"] = _ds41e_escape_deep(tools, escape)

        thinking = bool(kwargs.get("thinking") or kwargs.get("enable_thinking"))
        if "thinking" not in kwargs and "enable_thinking" not in kwargs:
            thinking = True
        effort = kwargs.get("reasoning_effort")
        if effort == "none":
            thinking = False
            effort = None
        if effort is None:
            effort = "high"
        if not (
            (type(effort) is int and 1 <= effort <= 100)
            or (
                isinstance(effort, str)
                and effort in REASONING_EFFORT_MAPPINGS
            )
        ):
            raise ValueError(
                "DeepSeek V4.1 reasoning_effort must be low, high, xhigh, max, "
                "or an integer within [1, 100] in chat_template_kwargs"
            )

        prompt = encode_messages(
            conversation,
            thinking_mode="thinking" if thinking else "chat",
            drop_thinking=kwargs.get("drop_thinking", True),
            reasoning_effort=effort,
        )
        marker = f"{_DS41E_ESCAPE_OPEN}{nonce}:"
        if marker in prompt:
            # Literal client tokens were escaped: tokenize now and hand the
            # renderer a token prompt, so this text is never tokenized again.
            ids = _ds41e_tokenize_escaped(
                self, prompt, nonce, added_vocab, added_re
            )
            tokenizer_kwargs = {
                key: kwargs[key]
                for key in ("truncation", "max_length")
                if key in kwargs
            }
            if kwargs.get("tokenize", True):
                max_length = tokenizer_kwargs.get("max_length")
                if tokenizer_kwargs.get("truncation") and max_length is not None:
                    if getattr(self, "truncation_side", "right") == "left":
                        ids = ids[max(len(ids) - max_length, 0) :]
                    else:
                        ids = ids[:max_length]
            return ids
        if kwargs.get("tokenize", True):
            tokenizer_kwargs = {
                key: kwargs[key]
                for key in ("truncation", "max_length")
                if key in kwargs
            }
            return self.encode(
                prompt, add_special_tokens=False, **tokenizer_kwargs
            )
        return prompt

    return _apply_chat_template


# The 1214 reference also changed find_last_user_index: a user message whose
# content_blocks contain only tool_result blocks does not start a new turn, so
# reasoning within the current turn is kept across a tool loop with no tools
# declaration (test_v41_drop_thinking_without_tools). The image's 2026-10-15
# encoder lacks that rule. Override the encoding module global here; both
# render_message and _drop_thinking_messages resolve it at call time. With a
# tools declaration both old and 1214 force drop_thinking off through the
# existing tools check and are already identical.
from . import deepseek_v41_encoding as _ds41e_encoding  # noqa: E402


def _ds41e_find_last_user_index(messages):
    last_user_index = -1
    for idx in range(len(messages) - 1, -1, -1):
        role = messages[idx].get("role")
        if role == "user" or (role == "system" and idx > 0):
            content_blocks = messages[idx].get("content_blocks")
            if content_blocks and not any(
                block.get("type") in ("text", "image", "image_url")
                for block in content_blocks
            ):
                continue
            last_user_index = idx
            break
    return last_user_index


_ds41e_encoding.find_last_user_index = _ds41e_find_last_user_index


# Wrap the factory after the original definitions are complete. The original
# class is created inside the factory, so this is the earliest point at which
# its apply_chat_template can be replaced without changing any pinned source.
_DS41E_ORIGINAL_FACTORY = get_deepseek_v41_tokenizer


def get_deepseek_v41_tokenizer(tokenizer):
    wrapped = _DS41E_ORIGINAL_FACTORY(tokenizer)
    cls = wrapped.__class__
    if not getattr(cls, "_ds41e_escape", False):
        cls.apply_chat_template = _ds41e_make_apply_chat_template(
            wrapped.get_added_vocab()
        )
        cls._ds41e_escape = True
    return wrapped


# ---- end DS41-ESCAPE ----

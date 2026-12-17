# ds41escape — literal added-token spelling for the V4.1 tokenizer

Env gate: `DS41_ESCAPE=1` (shipped on in this recipe). It appends a block to
`vllm/tokenizers/deepseek_v41.py` after the image's original definitions. If the
tokenizer piece cache is also armed it installs **after** that kit and accepts
its modified file.

## Why

The pinned image's V4.1 tokenizer (the `deepseek_v41` mode in the
2026-10-15 image) passes the whole rendered chat prompt to the tokenizer as one
string. An added-token spelling written by the client — a thinking delimiter, a
DSML delimiter, or one of the grounding tokens — can therefore be encoded as a
control token instead of as the text the user wrote.

The 1214 reference encoder (`deepseek-ai/DeepSeek-V4.1-Flash-1214`,
`encoding/encoding.py`) tokenizes intact spans instead. Added-token spellings
from client text stay ordinary text; the template's own control tokens keep
their ids. The eight grounding tokens remain control tokens only in assistant
content, reasoning, and tool-call arguments. The reference also skips a user
message containing only tool results when it finds the last user turn.

This kit implements those behaviors in the vLLM wrapper.

## What it changes

Nothing is spliced into existing code. The block wraps
`get_deepseek_v41_tokenizer` and replaces the dynamic tokenizer class's
`apply_chat_template`:

- plain text is tokenized with a copy of the backend that has no added
  vocabulary, so literal added-token spellings cannot become control ids;
- the template's own markers and the eight assistant-field grounding tokens are
  encoded at their real control ids;
- when a client-written added token was escaped, tokenization returns the final
  token ids even if the caller asked for `tokenize=False`. The generic renderer
  accepts a token prompt, so it does not re-tokenize the marked text;
- when no added-token spelling needs escaping, the old text path is untouched
  and ordinary prompts keep the tokenizer piece cache;
- an image content part still yields one real image placeholder while the same
  spelling in text is ordinary text.

The block also carries the 1214 `find_last_user_index` rule: a user message
whose content is only tool results does not start a new user turn, so the
reasoning header across a tool round trip remains the same with or without a
tools declaration.

## Validation

`install.py --apply` verifies the base bytes and the exact resulting bytes;
`--verify` checks the installed file. The boot also runs `shape_check.py`, which
fails closed unless the live tokenizer class inherited the escaped method, the
1214 turn rule is installed, and a literal grounding-token spelling in user text
is not a control id.

`golden_test.py` drives `DeepseekV41Tokenizer.from_pretrained` and checks six
fixtures produced by the 1214 reference encoder, exact token ids and decoded
prompt text, return shape, the assistant/tool-schema grounding rules, tools and
no-tools tool round trips, the image-placeholder case, both truncation sides,
the generic renderer's `parse_dec_only_prompt`, and request immutability. It
passes on both the pristine tokenizer and the tokenizer after the piece-cache
patch.

The pins in `install.py`:

| base | this kit's result |
|---|---|
| pristine `deepseek_v41.py` `d5044c35…` | `f3ec68be…` |
| after `patches/ds41tokencache/` `aac28cee…` | `1cbd7625…` |

## Limits

- A literal image-placeholder spelling in message content is ordinary text
  here. The reference rejects that spelling; upstream vLLM main follows this
  recipe's behavior. A real image part is still encoded as one image placeholder.
- An escaped prompt bypasses the tokenizer piece cache for that request.
  Prompts without a client-written added-token spelling are unaffected.
- The turn rule is installed in `deepseek_v41_encoding` at runtime by this kit;
  a caller that imports that module without the serving tokenizer module is
  outside the serving path.
- Client-only `content_blocks` / `wo_eos` keys are not stripped at the tokenizer
  boundary; the HTTP request schema drops them, and direct tokenizer callers are
  outside the serving path.

## License

The block is adapted from vLLM's `tokenizers/deepseek_v41.py` (Apache-2.0) and
from DeepSeek-V4.1-Flash-1214's `encoding/encoding.py` (MIT). The Apache-2.0 text
ships at [`launch/tp3-kit/overlay/LICENSE`](../../launch/tp3-kit/overlay/LICENSE),
and the DeepSeek copyright and permission notice ships at
[`LICENSE-DEEPSEEK`](LICENSE-DEEPSEEK). The MIT grant at the recipe root does
not replace those notices for the adapted portions.

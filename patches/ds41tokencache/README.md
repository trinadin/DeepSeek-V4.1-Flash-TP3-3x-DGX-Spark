# ds41tokencache — a piece cache in front of the whole-prompt encode

Every chat turn renders the conversation to text and then tokenizes it
**whole**. An agent loop re-sends its history on each turn, so a long
session asks the tokenizer to encode hundreds of thousands of tokens again
and again. The stock encode builds the complete result in the tokenizer's
native backend first, and the front-end process does not hand all of it
back. That is a ratchet: long turns can leave memory behind on the
node that has the least to spare.

This kit caches one level below that call. The tokenizer splits an input
at its added-token occurrences before pre-tokenization and encodes the text
between them independently, so

```text
encode(prompt) == concat(encode(piece 0), tag 0, encode(piece 1), tag 1, …)
```

and each piece's ids are a pure function of its text. The kit keeps
`piece → ids` in a bounded LRU (128 MiB of accounted bytes per tokenizer
object by default) and cuts the prompt only at **calibrated** points: an
added token may cut only if encoding it alone yields exactly its own id.
All 1,283 added tokens of this model's vocabulary calibrate.

It is one source edit, in `vllm/tokenizers/deepseek_v41.py`, inside the
tokenizer wrapper class: an `_encode_plus` override — the entry both
`tok(...)` and `tok.encode()` pass through, and the one the renderer's
whole-prompt encode reaches on every chat request.

## What it buys

In a two-sided comparison on fresh boots — an alternate-weights build (the
splice route in `docs/ARCHITECTURE.md`) under the concurrent-serving tier of
the speculative-decode stack, with `--long-prefill-token-threshold` at
1024, which was then a manual alternate and is now the shipped literal
threshold (root-fix R8 widens the default-priority running-pass clip to
4096, bounded by the 2048 step budget) — three sessions climbing to ~420K
tokens:

| Front-end process | Stock encode | With the cache |
|---|---|---|
| Growth at its peak | roughly half a GiB | roughly an eighth of a GiB |
| Growth kept afterwards | roughly two fifths of a GiB | roughly an eighth of a GiB, flat |

Token ids were identical to the stock encode on every prompt replayed —
several hundred in the comparison itself, every one in the quality check.
A warm session's first token arrived sooner on every session measured — by
roughly a tenth to a fifth. In the first six hours of one serving boot,
about 96–98 % of prompt tokens came from the cache. The win is the second
turn and every later one: re-sent history is served from the cache, so the
whole-prompt transient is not built again.

## How it stays exact

1. **Calibrated cuts.** The chat markers are not flagged as special tokens
   in this tokenizer, so "special tokens" is not the cut set. Every added
   token is tested at build time; only those whose standalone encode is
   exactly their own id may cut.
2. **Build proofs, fail-closed.** The backend normalizer must be absent or
   an identity; the truncation side is read from the tokenizer; special
   tokens must add nothing (so a cached concatenation can answer a call that
   asks for them); the return shape is learned from a stock call and
   replayed. If any proof fails, the cache is disabled with a logged reason.
3. **A decline list.** A call is served only in the single-string shape the
   serving path uses — no text pair, batch, padding, tensors, offsets or
   unknown arguments. Everything else is handed to the stock encode
   untouched.
4. **Shadow verification.** The first 64 calls and every 128th call
   afterwards (prompts up to 65,536 characters) are re-encoded with the
   stock call and compared on keys and values. Any difference disables the
   cache on that tokenizer object for the rest of the boot, with one
   logged line.

The serving path never fails because of the kit: disabled, disarmed,
declined, or after any exception, the answer is the stock encode.

Truncation follows the stock result exactly: with a positive maximum length
the concatenated ids are cut on the tokenizer's truncation side, the same
cut the stock backend applies.

## Apply / revert

The launcher installs the kit when `DS41_TOKENCACHE=1` (the shipped
default), after the boot gate has pinned the stock file and the checkpoint
is mounted, and before the server process imports the module. Manual use
inside the container:

```sh
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --apply
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --verify
python3 install.py --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --revert
```

The kit pins both directions and refuses anything else:

| File `vllm/tokenizers/deepseek_v41.py` | md5 | sha256 |
|---|---|---|
| Stock | `d5044c35d61ad7a4879dc884b5bf8265` | `0afb465c862ae1414f92e410bc8e0a16b918e03728d7ce254f35edbab65952f1` |
| Patched | `aac28cee1ed8779d00e7ce0845333b87` | `fa5e648413f3c2243458ae9c338a1ff8ad0c4888c821f480c8dc91427a28f090` |

`--apply` refuses a file that is neither, and a checkpoint whose
`config.json` is not this model type (the wrapper it patches would never
run there). `--revert` restores the stock bytes from the backup;
`--diff` shows the two insertions and refuses an already-patched file.

`golden_test.py` runs in the container right after the install, before the
server starts, with the real checkpoint tokenizer (`--model-dir`, default
`/model`), and drives the patched wrapper through the fork's own tokenize
path: agent-shaped conversations at roughly 50K, 120K and 420K tokens with
200 tool schemas, every added-token string embedded verbatim, cache states
cold / warm / evicted / eight threads, the LRU bound, the logging rules, a
lone-surrogate prompt, the decline list and the tripwire — stock against
cached on the same inputs. Any mismatch fails the boot.

## Knobs

| Variable | Default | Meaning |
|---|---|---|
| `DS41_TOKENCACHE` | `1` | `0` = the stock whole-prompt encode; nothing is installed |
| `DS41_TOKENCACHE_MB` | `128` | LRU cap on accounted bytes, per tokenizer object |
| `DS41_TOKENCACHE_VERIFY` | `64` | shadow-verify the first N calls |
| `DS41_TOKENCACHE_VERIFY_EVERY` | `128` | …and every Nth call afterwards |
| `DS41_TOKENCACHE_VERIFY_MAXCHARS` | `65536` | verify only prompts up to this many characters |
| `DS41_TOKENCACHE_LOG_EVERY` | `4096` | summary line every N calls (0 = off) |
| `DS41_TOKENCACHE_LOG_SECONDS` | `600` | summary heartbeat in seconds (0 = off) |
| `DS41_TOKENCACHE_FLAG` | `/tmp/ds41-tokencache.enabled` | the flag file; the cache serves only while it exists (the launcher's default — unset, the kit is always armed) |
| `DS41_TOKENCACHE_LOG_FIRST_CHARS` | `20000` | the engagement line's threshold in characters; **not forwarded by the launcher**, so it stays at the default |

The launcher creates the flag file at every boot, so a boot is armed by
default. **Deleting the file disarms the running process** — a same-boot
comparison against the stock encode, with no restart; re-create it to
re-arm.

## Reading it in the log

Nothing is written per call. Three lines matter:

- `DS41-TOKENCACHE state built: tags=… cap_mb=… armed=…` — once per
  tokenizer object. It proves the kit is armed in the process, not that
  requests reach it.
- `DS41-TOKENCACHE serving: first call over N chars (chars=… tokens=…)` —
  once, on the first served call at or above the threshold. This is the
  line that proves engagement.
- `DS41-TOKENCACHE summary calls=… chunks_hit=… chunks_missed=…
  tokens_hit=… tokens_encoded=… bytes=… max_bytes=… evictions=…
  verified=…` — every `LOG_EVERY` calls or `LOG_SECONDS` of use; silent
  while idle.

`DS41-TOKENCACHE disabled`, `… mismatch` and `… error` are one line each
per tokenizer object, which then answers with the stock encode. (The
`mismatch` and `error` lines themselves say "for this process"; a second
tokenizer object keeps its own state.)

## What it does not fix

- The retained per-request id list, held for the whole generation and
  multiplied by the requests in flight.
- A genuinely cold first request still encodes once — piecewise, so without
  the whole-prompt transient.
- Each live tokenizer object holds its own store; under contention the
  tokenizer pool's copies each get one, all bounded by `DS41_TOKENCACHE_MB`.
- Growth elsewhere. The kit removes one ratchet, not growth itself: on a
  fresh boot with the cache on, the node's margin still fell by about one
  and a half GiB in its first six hours of traffic. Keep the memory floor
  and the valve in [`docs/ARCHITECTURE.md`](../../docs/ARCHITECTURE.md),
  and watch the margin.

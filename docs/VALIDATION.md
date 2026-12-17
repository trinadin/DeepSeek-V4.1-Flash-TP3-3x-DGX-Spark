# VALIDATION — ds41-flash-tp3

Acceptance gates for the shipped (serving) profile. Run after every
fresh-container boot.

**Where each gate runs.** Gates 1–5 and gates 10–11 are plain HTTP or
`docker logs`; gates 6–8 shell out to the local `docker` binary and must
run **on the head box**, in the staged directory
(`~/ds41-flash-tp3/`), where the container actually lives:

```sh
ssh SPARK_HEAD 'cd ~/ds41-flash-tp3 && python3 tp3-kit/verify-resolved-backends.py --container ds41-flash-tp3'
```

Gate 9 is a plain HTTP call, but its command must be run **from the
recipe checkout** because it names the kit file by its checkout-relative
path (`python3 launch/tp3-kit/check-long-prompt-determinism.py …`). From
the staged directory the same file is `~/ds41-flash-tp3/tp3-kit/…`. Gate
11 greps the head's container log; run it from the head, or over `ssh`.

The kit is staged to the boxes by `ds41-flash-tp3-up stage-env`; it is
also in the recipe checkout under `launch/tp3-kit/`, which is the copy
to read but not the copy to run against a remote container.

Tool prerequisites: `jq` and `curl` for the HTTP gates, Python 3 for gate 9,
Python 3 with Pillow (`pip install pillow`) for gate 10, and Docker on the
head for gate 11. Gate 9 additionally needs the recipe checkout.

## 1. Health

```sh
curl -s -o /dev/null -w "%{http_code}" http://HEAD_IP:8600/health
# expected: 200
```

## 2. Deterministic generation (temp=0) — short prompts

Send the same prompt three times; outputs must be byte-identical:

```sh
for i in 1 2 3; do
  curl -s http://HEAD_IP:8600/v1/chat/completions \
    -H "Content-Type: application/json" \
    -d '{"model":"main","messages":[{"role":"user","content":"What is 17*23? Just the number."}],"max_tokens":30,"temperature":0}' | \
    jq -r '.choices[0].message.content'
done
# expected: identical output ×3 (e.g. "391")
```

**What this gate does not cover.** These prompts are short — they never
cross the chunked-prefill boundary. The failure mode that matters for
this model lives in the *last chunk* of a chunked prefill when that chunk
runs as a piecewise CUDA graph, so gate 9 is the one that reaches it.
Run both; this gate alone is not evidence that the long-prompt path is
correct.

**A known tie class, measured.** Pick prompts whose forced answer has no
equally-likely variant. A prompt like "reply with the single word:
received" sits on a genuine two-way tie (`received` vs `received.`) at
temp 0, and individual samples can flip between boots and between cold
and warm cache states — measured on three different postures (context
and scheduler knobs do not change it; the *proportion* of flipped
samples is small and the variants are always near-ties of the same
answer, never garbage). If this gate fails, inspect the outputs before
concluding anything: identical-flavored variants of one answer are this
documented class, not a serving defect.

## 3. Strict JSON compliance

```sh
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"main","messages":[{"role":"user","content":"Return a JSON object with key answer and value 42. Nothing else."}],"max_tokens":50,"temperature":0}' | \
  jq -r '.choices[0].message.content'
# expected: exactly {"answer":42} (reasoning stripped by parser)
```

## 4. Tool calling

```sh
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"main","messages":[{"role":"user","content":"What is 3+5? One word."}],"max_tokens":30,"temperature":0,"tools":[{"type":"function","function":{"name":"calc","description":"calculator","parameters":{"type":"object","properties":{"expr":{"type":"string"}}}}}],"tool_choice":"auto"}' | \
  jq -r '.choices[0].message.content'
# expected: a direct answer (no tool call needed for simple math); no error
```

## 5. Speed benchmark

```sh
time curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"main","messages":[{"role":"user","content":"Write a detailed paragraph about ocean currents."}],"max_tokens":250,"temperature":0}' | \
  jq '.usage.completion_tokens'
# expected: 250 tokens in a single-digit-second window. This is a smoke
#           gate, not a throughput gate; carded numbers carry the profile
#           that produced them in docs/BENCHMARKS.md.
```

## 6. KV pool (from boot log)

```sh
docker logs ds41-flash-tp3 2>&1 | grep "GPU KV cache size"
# expected: ~5.2M tokens (roughly 5.0x at a 1,048,576-token context) at
# the shipped 2048 step budget (~4.85M on the 8192 fallback), with the
# capacity overlay installed; quote the block count as the invariant (it
# is reservation-pinned — read it off your own healthy boot and hold it
# constant)
```

## 7. Image identity

```sh
# the manifest digest must be the pinned one ...
docker image inspect eugr/spark-vllm-b12x:nightly-20261015 \
  --format '{{range .RepoDigests}}{{println .}}{{end}}' \
  | grep -F 'sha256:03a956544e9f9b4b7ba91690469fbe7848bdbef29a7d2e0f5788368467bb3595'

# ... and the content identity (the layer list) must match too
docker image inspect eugr/spark-vllm-b12x:nightly-20261015 \
  --format '{{range .RootFS.Layers}}{{println .}}{{end}}' | sha256sum
# expected: 41e4f9a3005bca761eb883c6565c1a3667cfbb014d49ec3d97735c7cfe146616
```

The digest line must match on a pulled image. The layer-list hash must
hold on every box. An imported image can be content-identical while
carrying **no** `RepoDigest`: the first command prints nothing, which is
the documented imported case, not a failure; the content hash is then the
identity, and the preflight warns instead of failing. The digest proves
which manifest was pulled; the layer-list hash proves which bytes are on
disk. The engine-identity gate
(`launch/tp3-kit/engine-identity.json`) proves what executes inside
the container.

## 8. Resolved backends and the activation limit

The command line is not the behaviour: the engine chooses its dense-linear
kernel and attention backend itself. This gate
checks what it resolved to, against the contract in
`launch/tp3-kit/engine-identity.json`:

```sh
# on the head box, in the staged directory (the gate reads the LOCAL
# container, so it cannot be run against a remote one)
cd ~/ds41-flash-tp3
python3 tp3-kit/verify-resolved-backends.py --container ds41-flash-tp3
# expected: RESOLVED-BACKENDS PASS
```

It fails if the tiny-decode kill switch is off (`B12X_W4A8_TINY_DECODE` != 0 — that path drops the model's
clamped-SwiGLU limit on small-batch decode, with no error signal), if the
engine resolved a different activation limit, if the TP=3 head padding is
not in effect, if the resolved block sizes do not match the contract, or
if the all-reduce transport that actually engaged is not the one the
manifest expects.

### The all-reduce expectation

The gate asserts the transport that **actually engaged**, on every group
the engine reports, against `resolved_backends.expect.allreduce_backend`
in the manifest. On the shipped one-cable-per-pair triangle the expected
value is `PYNCCL`; with the optional sparknet layer armed it is
per-group instead (see `tp3-kit/sparknet/README.md`). Why the one-shot
collective cannot form on this fabric, and what to do when a fabric
change flips this gate, is in the Transport section of
[`docs/ARCHITECTURE.md`](ARCHITECTURE.md#transport-nccl-today-one-shot-optional). The gates certify the **unarmed** default;
if you arm sparknet, update the three manifest entries listed in the
sparknet README before treating gate 8 as a pass.

Every expectation is read from the engine's own startup log, its own
`/metrics` and its own resolved config — and the one expectation that is
about what was *requested* rather than what was resolved is read from the
container's own environment, where the launcher forwards it. A missing
marker is a **failure, not a skip**: if the engine changes what it
prints, the gate says so instead of quietly passing. Each file that
prints one of those markers is hash-pinned in
`launch/tp3-kit/engine-identity.json`, so the format cannot change under
the gate unnoticed.

Run it after the engine is up — the in-container identity gate runs
*before* it, and cannot see this.

**Posture-scoped expectation.** The manifest's `spec_decode` entry is
pinned at the shipped serving profile's `SpeculativeConfig(method='dspark',
model='/model', num_spec_tokens=3)`, matching the engine's own startup-dump
format; its `max_num_batched_tokens` entry is the shipped 2048. v1.25.0
moved the pin from 5 to 3 with the shipped depth. If you switch either
posture, read the new startup line and update `resolved_backends.expect` in
`launch/tp3-kit/engine-identity.json` (the check interpolates the expected
value into a value-bearing log marker, so a guessed string fails). Switching
posture is a gated, recorded decision, like a fabric change.

## 9. Long-prompt determinism (crosses the chunked-prefill boundary)

```sh
python3 launch/tp3-kit/check-long-prompt-determinism.py --base-url http://HEAD_IP:8600
# expected: LONG-PROMPT-DETERMINISM PASS
```

This builds a prompt of exactly `max_num_batched_tokens + 10` tokens —
the shape in which the last chunk of a chunked prefill is small enough to
run as a piecewise CUDA graph — asks for it three times, and compares the
generated **token sequence** rather than the text.

The prompt is built from token IDs taken from the engine's own tokenizer
and sent as those IDs, so the count is exact by construction; the gate
asserts the engine's own prompt count. A fresh nonce at the head of the
prompt keeps the first call genuinely cold even when the gate is run
twice against the same lane.

The first call is cold and the second and third hit the prefix cache, so
a replay divergence shows up between the first and the later ones and not
between the later ones. The decode **logprobs** are compared as well as
the token IDs: at temperature 0 a logprob shift need not change the
argmax token, so comparing tokens alone cannot see a replay drift. The
measured drift is printed on every run — record it in the FIXLOG on the
first run against a lane you are accepting, so the allowance
(`--logprob-tol`, default 0.05) can be tightened to what the lane
actually produces rather than left as a guess.

It sends a `max_num_batched_tokens + 10`-token prefill three times —
~2.1k at the shipped 2048 budget. Run it against a lane you are
accepting, not against one carrying production traffic.

## 10. Vision round-trip (skip only when LIMIT_MM=0)

Send a generated image with known content and require specific recovery:

```sh
python3 -c "from PIL import Image, ImageDraw; import base64, io; \
  img = Image.new('RGB', (300, 150), (30, 60, 200)); d = ImageDraw.Draw(img); \
  d.polygon([(40, 120), (150, 20), (260, 120)], fill=(255, 220, 0)); \
  d.rectangle([180, 90, 280, 140], fill=(220, 30, 30)); \
  buf = io.BytesIO(); img.save(buf, 'PNG'); \
  print(base64.b64encode(buf.getvalue()).decode())" > /tmp/img.b64
B64=$(cat /tmp/img.b64)
curl -s http://HEAD_IP:8600/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d "{\"model\":\"main\",\"messages\":[{\"role\":\"user\",\"content\":[{\"type\":\"image_url\",\"image_url\":{\"url\":\"data:image/png;base64,$B64\"}},{\"type\":\"text\",\"text\":\"Describe the shapes, colors and positions.\"}]}],\"max_tokens\":400,\"temperature\":0,\"chat_template_kwargs\":{\"thinking\":false}}" | \
  jq -r '.choices[0].message.content'
# expected: the description names a yellow triangle (apex up) and a red
# rectangle (lower right) on a blue background
```

## 11. Runtime kit log lines

The boot installs the post-gate runtime kits. Their install/self-check lines are
the only direct evidence that they armed; a stock boot can still pass every
HTTP gate, which is how the v1.13.0 W3 regression slipped through. Run this
after the first generation requests (the engram self-check latches on the
first plain and first spec batch):

```sh
docker logs ds41-flash-tp3 2>&1 | grep -E \
  '\[ds41-w3\] runtime installed|\[ds41-w3\] self-check PASS|\[ds41-fork\] session-prefix pin installed|\[ds41-fork\] DSpark MTP buffer skipped|\[ds41-fork\] root fix installed|\[ds41-fork\] tokenization piece cache installed|\[ds41-fork\] V4.1 literal tokenization installed|\[ds41-fork\] idle trim installed|\[ds41-fork\] front-door admission patched|\[ds41admit\] armed via .*pid 1\)|\[ds41-fork\] mHC prefill geometry installed|DS41 host engram hash self-check PASSED'
```

Expected, one per armed kit:

- `[ds41-w3] runtime installed (loader)` **and** `[ds41-w3] self-check PASS`
  — the coded-scale plane matches the stock sfb for every expert. A
  `SELF-CHECK FAIL` line is a failure even if the lane serves.
- `[ds41-fork] session-prefix pin installed`
- `[ds41-fork] DSpark MTP buffer skipped`
- `[ds41-fork] root fix installed + verify PASS (3/3 patched)`
- `[ds41-fork] tokenization piece cache installed + golden test PASS (armed:
  /tmp/ds41-tokencache.enabled)` — the piece cache is in. It proves the
  kit is armed, not that requests reach it; the engagement line,
  `DS41-TOKENCACHE serving: first call over …`, appears once a prompt of
  20K characters or more has been served.
- `[ds41-fork] V4.1 literal tokenization installed + verify PASS + golden PASS +
  shape PASS` — the literal-tokenization block is installed and the live
  tokenizer class inherited it. The installer accepts the pristine or the
  piece-cache tokenizer base; a boot exercises the base that is active, and
  the golden stage covers the 1214 tool-result turn rule.
- `[ds41-fork] idle trim installed + golden test PASS (API server only, pid
  gate)` — the idle trim is armed in the API server.
- `[ds41-fork] front-door admission patched + verify PASS + golden PASS +
  shape PASS` **and** `[ds41admit] armed via ... pid 1` — the gate is
  installed and attached to the API server that serves. A shape-check line
  from another pid is proof of the kit, not of the serving process.
- `[ds41-fork] mHC prefill geometry installed + golden test PASS
  (post-gate)` — the mHC prefill projection is using the promoted tile.
- `DS41 host engram hash self-check PASSED on a plain batch` **and** `…
  on a spec batch` (the spec line appears once DSpark has run).

A missing line means the corresponding kit did not arm. For the engram kit
with `DS41_ENGRAM_HOST_HASH_STRICT=0`, it can also mean the kit armed and
fell back after a self-check mismatch; look for `SELF-CHECK FAILED` in the
boot directory (`~/ds41-flash-tp3/boots/<timestamp>/head.log`, or the
legacy `/tmp/ds41-boot-head.log`). The shipped default is strict (a
mismatch fails the boot), so the fallback path is opt-in. With the shipped
defaults all of these are on; a deliberate `DS41_*=0` makes the corresponding
line legitimately absent.

## Pass criteria

All gates must pass. A failed gate is diagnosed forward from the
FIXLOG, never rolled back automatically.

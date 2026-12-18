---
license: mit
base_model: MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored
library_name: vllm
tags:
- serving-recipe
- vllm
- dgx-spark
- tensor-parallel
- long-context
---

# DeepSeek-V4.1-Flash at TP=3 across 3× NVIDIA DGX Spark, at 1M context

**This README describes v1.26.0.** The shipped checkpoint is the 1214 MoonMath
uncensored build of DeepSeek-V4.1-Flash-1214
(`MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored` @ `436dfd65`), an abliterated
community weights build of the upstream checkpoint. The serving profile is the
concurrent-serving posture: DSpark k=3 with `MAX_NUM_SEQS=12`, the nominal 1024
long-prefill threshold, the mHC prefill tile installed by the bootstrap, and the
front-door admission gate. The literal-tokenization escape stays enabled. The
k=5/8 form and the boost-chunk-at-1024 form remain documented alternatives, not
shipped profiles. See the
[changelog](CHANGELOG.md) and [Benchmarks](docs/BENCHMARKS.md#the-v1260-checkpoint-update).
The recipe is one topology and one serving posture, not a family of configurations.
[Architecture](docs/ARCHITECTURE.md#shipped-weights-the-1214-moonmath-build)
covers the shipped checkpoint, its upstream base and the delta-splice route.

**TL;DR** — Serve the 1214 MoonMath build of DeepSeek-V4.1-Flash (552B total,
native FP4+FP8 MoE with a 196B engram conditional-memory block)
tensor-parallel across three DGX Sparks on a 200G RoCE triangle, on a public
digest-pinned Docker image.
The shipped **serving profile** is tuned to stay up and stay interactive
under load: ~4.8 GiB KV at **1M context** (~5.1M-token pool), **DSpark k=3
with `MAX_NUM_SEQS=12`**, the **2048 deep-prefill step pair** with **two
parallel prefill slots** and the **large-prefill boost**, the **root-fix
scheduler kit**, the **mHC prefill tile**, the **front-door admission gate**,
the **MTP hidden-buffer skip**, the **literal-tokenization escape**, the
**tokenizer piece cache**, the **idle trim**, and FP8 attention internals.
A cold boot loads weights in **~32 s**. The depth/sequence pair trades
single-stream counting-style speed for concurrent-stream capacity; the depth
dial and its alternatives are in
[Architecture](docs/ARCHITECTURE.md#speculative-decode-the-shipped-default-and-the-depth-dial).
**v1.20.0** is a worker-front-end experiment documented below; it is not the
shipped posture.

**Reading the performance rows.** The last full card was measured on the **1017
checkpoint** under the previous **k=5/8, threshold-2048** profile; the cards
state the transport posture of their decode rows. v1.25.0 changed the default
depth, sequence cap and threshold, installed the mHC tile and the admission
gate; v1.26.0 changes the shipped checkpoint. Neither release adds a new full
card. The historical rows are labelled in [Benchmarks](docs/BENCHMARKS.md); the
relative depth and threshold trade-offs remain in
[Architecture](docs/ARCHITECTURE.md). A stock boot runs PYNCCL; the one-shot
transport remains an optional layer.

## The v1.20.0 front-end experiment (reverted)

The v1.20.0 topology keeps the three-box ring and adds no fourth machine. The
head runs the engine with `--enable-scale-out` and its stock chat endpoints as a
fallback; the second Spark runs two small containers beside its engine rank:

| piece | where | bound |
|---|---|---|
| render server (chat template → token ids, tokenizer piece cache, parsers) | worker | 2.5 GB memory cap |
| OpenAI bridge (chat completions ↔ token-in/token-out; one final parsed chunk) | worker | 1 GB memory cap |
| authenticating reverse proxy | head | operator-supplied; unchanged |

The render server must be started with `--enable-auto-tool-choice
--tool-call-parser deepseek_v41 --reasoning-parser deepseek_v41`; without them the
parsers leave the model's reasoning text in `content`. With a parser configured the
render server's **streaming** derender is not implemented (501); the bridge therefore
accumulates the engine's token ids and calls the **non-streaming** derender once at the
end, emitting a single `chat.completion.chunk` with `content`, `reasoning_content` and
tool calls. A streaming client works; it does not get per-token TTFT. The stream gate
must require a `delta` and reject an `error` — an error-only stream also ends in
`[DONE]`.

**Why it was tried and why it was reverted.** The head's chat API-server front end
grows across a long agent session (roughly 1.5 → 3.5 GB) and has twice reached a
head whose true headroom was near zero. Moving it off the head took that growth off
the ~1.2 GiB margin; the worker paid a bounded ~1.1 GiB and the head margin rose to
about 2.8 GiB. But the price was two regressions the lane would not keep: the
engine's non-streaming token-in prefill made a 400K prompt **3.7x** slower (514.9 s
against the head stock chat's 138.1 s) and the bridge could only emit **one final
parsed chunk**, not token-level streaming (the render server's streaming derender is
501 with a parser). The front end was therefore reverted; the stock chat on the head
is the shipped posture, and the memory work continues in place with the sparse-64
and allocator levers. The experiment's records are the v1.20.0 run log and the
head stock-chat probe; the tokenizer piece cache remains installed in both paths.

**The price, attributed.** A 400K-token chat through the bridge took **514.9 s**
(HTTP 200) on the full receipt, against **~89 s for a cold ~350K prefill** on the
pre-v1.20 profile. The bridge's own log places the time: the render is 0.8 s, the
derender 0.03 s, and the engine's non-streaming token-in call is **514.0 s**. The same
400,031-token prompt through the head's **stock chat** path takes **138.1 s** — the
token-in path is **3.7x** the stock chat path — and costs **169 MiB** of head headroom
(true headroom 2,884 → 2,715 MiB). The render, derender and transport are not the
problem; the engine's token-in prefill is. The open fix is a **hybrid bridge** that
routes long prompts to the head's stock chat and keeps short prompts on the worker; it
is not shipped here because it needs its own receipt. The 1M context works and the
short-prompt path is unchanged. Read this before choosing the topology for a
long-prompt-heavy workload.

**What v1.20.0 does not change.** The worker-front-end experiment was not a
serving-profile change. That release kept the then-shipped posture (k=5, 8
sequences, threshold 2048, stock PYNCCL with the one-shot transport as the
opt-in). The current defaults are those in `config/cluster.env`; the k=5/8 form
and the armed transport remain documented manual alternatives.

**What this recipe is — and is not.** It is a single-lane, single-model
serving recipe (one or more aliases) for three GB10 Sparks on one cable per RoCE pair. It is not
an HA deployment, a multi-tenant service, or a general-purpose batch
engine: `start` recreates the container, the image fork is pinned per
digest and must be re-audited on any change, and there is no built-in
authentication or TLS (put an authenticating proxy in front before exposing
it beyond the management LAN — see *Operations*). The 4096-token step is a
measured ceiling on this scheduler (2048 ships; see *Benchmarks*), not a starting point; the numbers are
single-boot point estimates on this hardware class, and vision counting
drifts at large batch sizes.

(b12x is the kernel lineage of these images — it prefixes their env vars,
the MoE backend and the loader; "the b12x fork" below means this image
family.)

**A published vLLM TP3 recipe on a publicly available image — three
commands to a serving lane once the boxes are staged, with acceptance
gates.** The project that
publishes the image also ships its own
`recipes/3x-spark-cluster/deepseek-v4.1-flash.yaml` for their cluster
runner; the side-by-side is in
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md), and where they differ, that
table is the reason this recipe reads the way it does. For landscape
context, the community SGLang recipe for this model reads ~51 tok/s
single-stream at 750K KV tokens and a quarter of this context; a
source-built community fork reaches a slightly larger pool on a 64 KiB-page
kernel — see [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

Prerequisites:

- three DGX Sparks wired as a full CX-7 RoCE triangle (three cables, one
  per pair, MTU 9000) plus a management LAN
- the ~510 GB checkpoint staged on every box — **~475 GiB total**: ~286 GiB
  of weight shards plus two ~95 GiB engram shards; each rank holds its ~95 GiB
  weight shard and reads its ~63 GiB engram share (the per-node table is in
  [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md))
- the digest-pinned image staged on every box
- Docker with GPU support and passwordless `sudo` for the page-cache drop on
  every box; key-based SSH between the three boxes (the wrapper uses
  `BatchMode=yes`); `hf` with network access for the one-time checkpoint pull
- roughly 1 TB free on the checkpoint filesystem for the checkpoint plus the
  b12x compile cache; the delta-splice route needs another ~160 GiB

## Quick start

Edit `config/cluster.env` first: the three box names and IPs, the
checkpoint path (`MODEL_DIR` — the path **on the boxes**; the shipped
default is a placeholder), and the two fabric selectors (`NCCL_IB_HCA`
from `ibdev2netdev`, and `NCCL_SOCKET_IFNAME`). The preflight refuses to
run while the fabric selectors still hold placeholders.

```sh
# once per box: the image (digest-pinned; a tag can move, a digest cannot)
docker pull eugr/spark-vllm-b12x@sha256:03a956544e9f9b4b7ba91690469fbe7848bdbef29a7d2e0f5788368467bb3595

# once per box: the shipped 1214 MoonMath checkpoint into MODEL_DIR. It has 48
# weight/engram shards at the root (including two ~101.5 GB Engram tables) and
# the metadata files; check the shards against the Hub's sha256 manifest before
# serving.
hf download MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored \
  --revision 436dfd65 --local-dir "$MODEL_DIR"
```

The boot gate proves the checkpoint is a complete snapshot (48 shards at
the root, engram included; the 12 engram index entries). `hf download`
does not write the completion marker — add it yourself **after** the
download has fully completed, so the gate checks your honest claim:

```sh
echo '{"complete": true}' > "$MODEL_DIR/_DOWNLOAD_COMPLETE.json"
```

Then, from any box that can SSH the other two:

```sh
./launch/ds41-flash-tp3-up preflight    # image, checkpoint, fabric, headroom
./launch/ds41-flash-tp3-up stage-env     # one stream/box: config, launcher, kits, tools, docs, KIT-MD5
# no passwordless sudo? on EVERY box, before start: sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'
./launch/ds41-flash-tp3-up start --yes --wait  # head, workers, then /health
./launch/ds41-flash-tp3-up warm          # plain + spec request + kit markers
```

`preflight` is read-only (never pulls) and checks, per box, the image's
manifest digest and RootFS content hash, the checkpoint directory, the
HCA/link/MTU/GID, GPU visibility, free disk, passwordless sudo, and an
already-running container. `stage-env` sends `config/cluster.env`,
`launch/start-tp3-fork.sh`, `launch/tp3-kit/`, every `patches/` kit,
`tools/` and `docs/` in one tar stream per box and verifies the `KIT-MD5`
manifest on arrival. The kit is the in-container
engine-identity gate: the image is patched at runtime by the bootstrap, so
the manifest digest alone cannot prove what executes — the gate asserts
the build stamp and the hashes of the engine-critical files before the
engine starts. A newer upstream nightly fails that gate until re-audited;
that is the intended adoption gate.

Two files are the load-bearing contract and worth reading before you run
anything: `launch/start-tp3-fork.sh` (what boots a box) and
`launch/tp3-kit/engine-identity.json` (what the boot is allowed to
execute). The patch kits under `patches/` are the rest of the contract:
`ds41-pin`, `ds41-w3`, `ds41-rootfix`, `ds41mtpbuf2`, `ds41tokencache`,
`ds41escape`, `ds41trim`, `ds41admit`, `ds41mhc-tile` and `engram-host-hash`
are installed by the bootstrap. The mHC tile and the front-door admission gate
are on by default (`DS41_MHC_TILE=1`, `DS41_ADMIT=1`) and each has a boot-time
golden and shape check; `DS41_MHC_TILE=0` or `DS41_ADMIT=0` disables it.

**First request** (the full acceptance suite is `docs/VALIDATION.md`):

```sh
curl http://HEAD_IP:8600/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{"model": "main", "messages": [{"role": "user", "content": "Reply with the single word: ready"}], "max_tokens": 8, "temperature": 0}'
```

Expect HTTP 200, a short completion, `finish_reason: "stop"`.

**Network exposure.** The engine binds `:8600` under `--network host` with
**no API key and no TLS**; the quick-start `curl` is a management-LAN call.
Put an authenticating reverse proxy in front before exposing it further,
and keep the workers' `TCPStore` port on the trusted network. The full
day-two runbook — logs, stop/start, security, rollback and triage — is
[`docs/OPERATIONS.md`](docs/OPERATIONS.md).

**Reading the container command without starting it:** `PRINT_CMD=1`
prints the `docker run` command the boot would run, one argument per line
plus a copy-pasteable single line, after the recipe's own pre-boot
assertions pass:

```sh
cd ~/ds41-flash-tp3
set -a; . config/cluster.env; set +a
NODE_IP=192.168.0.10 NODE_RANK=0 ROLE=head PRINT_CMD=1 bash start-tp3-fork.sh
```

This is how you check every value in `config/cluster.env` reached the
container — a knob that is read but never forwarded shows up as the
engine's default where you expected your value, a defect class this
recipe has already been bitten by (FIXLOG).

## Operations

The day-two runbook is [`docs/OPERATIONS.md`](docs/OPERATIONS.md). The short
version:

```sh
./launch/ds41-flash-tp3-up doctor          # local config + kit check, no SSH
./launch/ds41-flash-tp3-up preflight       # image, checkpoint, fabric, headroom
./launch/ds41-flash-tp3-up stage-env       # one stream per box; KIT-MD5 verified
./launch/ds41-flash-tp3-up start --yes --wait  # block until /health
./launch/ds41-flash-tp3-up status          # all three boxes, one pass
./launch/ds41-flash-tp3-up warm            # plain + spec request, then kit markers
./launch/ds41-flash-tp3-up logs head       # latest persistent boot log
./launch/ds41-flash-tp3-up stop            # workers first, then head
```

`start` drops the page cache and **removes any existing container** before
creating a fresh one. The bootstrap applies its post-gate kits inside that
container; `docker restart` is therefore not a fresh boot and can fail the
engine-identity gate. Each `start` writes a persistent boot directory,
`~/ds41-flash-tp3/boots/<UTC timestamp>/`, with `head.log`, `w1.log`,
`w2.log`, and `probe.txt` (`BOOT RESULT`, `HEADROOM GATE`); the NCCL logs
live under `logs/nccl/` and survive a stop. `status`, `logs`, and
`start --wait` are the day-two verbs. Run [`docs/VALIDATION.md`](docs/VALIDATION.md)
after every boot; gates 6–8 run on the head, in `~/ds41-flash-tp3/`; gate 11
needs Docker and the container log on the head, with no staged path.

## Stack

| Component | Pin |
|---|---|
| Image | `eugr/spark-vllm-b12x:nightly-20261015` (digest `sha256:03a956544e9f9b4b7ba91690469fbe7848bdbef29a7d2e0f5788368467bb3595`) |
| Checkpoint | `MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored` @ `436dfd65` — an abliterated build of `deepseek-ai/DeepSeek-V4.1-Flash-1214` @ `1589ebaa`; 23 of 48 shards differ from the upstream checkpoint, the other 25 and the metadata/chat-template files are byte-identical; ~510 GB / ~475 GiB in 48 shards (two ~101.5 GB Engram tables); each rank loads ~95 GiB of weights |
| vLLM | `v0.1.dev21830+g8244d1c44.d20261015` (fork build) |
| MoE backend | `B12X_MXFP4_MXFP8` (b12x, with the tiny-decode kill switch on) |
| Dense GEMM | FlashInferCutlassMxfp8LinearKernel |
| Model runner / KV layout / CUDA graphs | V2 / BLHNC / FULL_AND_PIECEWISE |
| DSpark MTP buffer | `patches/ds41mtpbuf2/` — skip the unused 80 MiB/rank allocation at the shipped 2048 step; default on (`DS41_MTPBUF2=1`) |
| Tokenizer piece cache | `patches/ds41tokencache/` — no whole-prompt re-encode on every turn; roughly an eighth of a GiB of front-end growth over three long sessions, against roughly half a GiB stock (the posture measured is in the kit's README); default on (`DS41_TOKENCACHE=1`) |
| Literal-tokenization escape | `patches/ds41escape/` — added-token spellings written by the client stay text; the eight grounding tokens stay control only in assistant content, reasoning and tool-call arguments; tool-result-only user turns follow the 1214 rule; default on (`DS41_ESCAPE=1`) |
| mHC prefill tile | `patches/ds41mhc-tile/` — promote the vendor's 4096-token tile geometry to every >=2048-token plan; installed after the boot gate; default on (`DS41_MHC_TILE=1`) |
| Front-door admission | `patches/ds41admit/` — an ASGI middleware on the generation endpoints: while `MemAvailable` at the API server is below 1,200 MiB, a new request is held in short async waits, up to 180 s, and never refused; `/health` and `/metrics` always pass; default on (`DS41_ADMIT=1`) |
| Runtime kits (bootstrap-installed) | `ds41-pin` (session pin), `ds41-w3` (coded expert scales + loader hook), `ds41-rootfix` (stale-prefill settle), `ds41mtpbuf2`, `ds41tokencache` (piece cache), `ds41escape` (literal tokenization), `ds41trim` (idle trim), `ds41admit` (front-door admission), `ds41mhc-tile` (mHC tile), `engram-host-hash`; the two-file KV-capacity overlay is installed before the boot gate |
| Optional layer | `sparknet` one-shot transport (off by default; see [Transport](docs/ARCHITECTURE.md#transport-nccl-today-one-shot-optional)); decode-throughput reference rows state when they used it armed |

## Deep dives

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — memory floor, valve and the
  tokenizer piece cache, prefill step,
  decode stack, transport, bring-up walls, hardware, engram, vision, speculative decode,
  shipped weights and the upstream base.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — served numbers, depth and concurrency,
  comparison with other recipes.
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — the exhaustive environment, the
  values to touch, and re-audit triggers.
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — day-two verbs, status/logs, switches,
  rollback, triage.
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — the 11 boot gates.
- [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) and
  [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — the current caveats and the
  symptom-to-action table.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — why this one posture and not the alternates.
- [`docs/API.md`](docs/API.md) — OpenAI-compatible request examples.
- [`docs/IMAGE.md`](docs/IMAGE.md) — the image/kernel audit and why the pin did not move.
- [`CHANGELOG.md`](CHANGELOG.md) — every shipped change.

## Credits

- The eugr/spark-vllm-b12x project (the spark-vllm-docker lineage) — the b12x images and the
  GB10-optimized kernels this recipe runs on
- DeepSeek — the model and the V4.1 reference encoder (the literal-tokenization and tool-result turn semantics; MIT, notice included with `patches/ds41escape/`)
- MoonMath-ai — the 1214 MoonMath uncensored/abliterated weights (MIT)
- The MiaAI-Lab recipe — the NCCL buffer-cap fix (their documented
  4.7 GiB → 139 MiB change is what unlocked the head node), and the
  SGLang comparison numbers
- The christopherowen/dgx-spark-networking project — the one-shot
  transport's wiring (Apache-2.0; `launch/tp3-kit/sparknet/`)

## License

MIT for the files original to this repository. The files under
`launch/tp3-kit/overlay/` are modified copies of Apache-2.0 vLLM sources
and remain Apache-2.0; the Apache-2.0 text ships at
`launch/tp3-kit/overlay/LICENSE`, and the MIT grant does not cover them.
The `patches/ds41escape/` block is adapted from vLLM's tokenizer wrapper
(Apache-2.0) and DeepSeek's reference encoder (MIT); the same Apache-2.0
text governs the vLLM-derived portions, and the DeepSeek copyright and
permission notice ships at `patches/ds41escape/LICENSE-DEEPSEEK`.

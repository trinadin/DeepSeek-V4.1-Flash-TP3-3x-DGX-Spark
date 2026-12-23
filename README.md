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

**This README describes v2.3.0.** The engine is the raw upstream vLLM 0.35
reference (`spark-ds41f:1221`, built from the pinned
[`spark-ds41f`](https://github.com/christopherowen/spark-ds41f) commit below),
not the b12x fork used by 1.x. The serving layer keeps the same MoonMath 1214
uncensored checkpoint as 1.26.0 and runs it at the full
1,048,576-token / 64-sequence / 5.27 GB-KV shape on the stock 4 KiB kernel.
Memory control is the reference's per-node memguard at **2 GiB startup / 1 GiB
steady with a 2 GiB warning line**, plus a small in-container memory layer
(front-door admission at a 2,500 MiB floor and an API-server trim forced every
60 s with a 64-running ceiling) and a host page-cache valve at a 1,400 MiB true
headroom floor; DSpark k=5 adaptive and one renderer tokenizer thread are
unchanged.

The recipe is a **configuration layer** on the reference project, not a fork:
the reference builds and supervises the image and containers; this folder adds
the lane shape, model, port, aliases, memory layer, valve and validation
record. It ran a full capability, long-context, concurrency and price battery
on three DGX Sparks; the headline is roughly **65 tok/s single-stream, 225 tok/s at four streams,
406 tok/s at eight streams, 627 at sixteen, 718 at thirty-two and 935 at
sixty-four** (thinking off); c1/c4/c8 are about 1.4× / 2.2× / 3.5× the previous
1.x b12x posture, and the 64-sequence shape is about 2.3× the 8-stream rate.
A single 1M-token decode reads about **70 tok/s** after a ~158 s cold
prefill (~6.6K prefill tok/s). Quality is unchanged. The memory validation saw
about 2.3 GiB available at the worst point of the earlier run, but the
64-sequence run is tighter: it logged six 2 GiB warning entries and four
valve drops (lowest true headroom about 660 MiB; about 1.5 GiB recovered),
with forced trims continuing at 64 running and no engine OOM or kill.

The layer stays on **standard Spark**: stock 4 KiB kernel, stock driver, no
kernel-profile, driver, swap, THP or MOK change. The reference's own stronger
memory option is its 64 KiB kernel + memory-saver path; that is host surgery
and is not used here.

## What 2.3.0 changes

- **Reference through 1221.** The engine advances to `spark-ds41f:1221` (commit `4167330a5ed427130c5c40873842bafc83b9b189`)
  with the same MoonMath 1214 checkpoint, vLLM 0.35 base and 1M context.
- **The queue-safe shape.** `--max-num-seqs` stays 64 at 1M context; the
  batch is 4096, the CUDA-graph ceiling is 64, and `--long-prefill-token-threshold`
  is 3072. Admission floor is 2500 MiB with 1800 s max wait; startup and steady
  memguard sample at 30 s. The 5.27 GB KV pool, trim, copy-slice guard and
  page-cache valve are unchanged.
- **Measured.** Three 64-sequence cards on three DGX Sparks give median
  c1/c4/c8/c16/c32/c64 of about **65 / 225 / 406 / 627 / 718 / 935 tok/s**.
  Cold prefill medians are about **8,436 / 8,318 / 7,935 tok/s** at
  64K / 420K warm / 940K cold (about +42% over the prior 1024 threshold).
  A 1M-token decode gives about **70 tok/s** with a ~158 s first token; its
  decode-only rate is slightly below the prior version but the full 1M time
  falls from ~272 s to ~165 s because prefill is much faster. Quality,
  protocol, NaN, fingerprint, memory, identity, layer and concurrency gates
  passed across the three cards. The 1M-decode and high-concurrency cells
  vary with run, so those single-point margins are descriptive rather than a
  hard threshold.
- Sections below describe earlier versions and are kept as history.

## What 2.2.1 changes

- **Copy-draft shape guard.** The DSpark copy drafter can take a one-token path
  (adaptive verification chooses a zero draft budget) where the sampling
  count is padded to the CUDA-graph row count while the request mapping has
  fewer rows. The `copy_alloc` kernel requires one shared request dimension;
  it now slices the per-request count/verified/cut inputs at that boundary.
  The padded count stays intact for the other consumers, which still expect
  it. This fixes a latent c64 crash that a fused-pass experiment happened to
  expose; the guard is installed in the workers after fork (and in worker PID
  1 through a role watcher), so the API server and EngineCore stay free of the
  early TileLang import that cost long-run memory margin.
- **Guard cadence.** The startup guard keeps its 2 GiB line and samples every
  **30 s**; the steady guard stays at **1 GiB / 2 s** with the 2 GiB warning
  line. This stops brief graph-capture dips from killing otherwise healthy
  boots.
- **Validation.** One guarded run passed all gates: c1/c4/c8
  **~70 / ~226 / ~398**, c16 **~592**, c32 **~809**, c64 **~1,053**; 1M decode
  **~73** at a ~169 s first token; V1 14/14, V2/V3 PASS, live protocol, NaN;
  4×200K 4/4, 5×1M 5/5, 16×335K 16/16; no engine OOM or memguard kill.
  Memory headroom recovered to the earlier non-guard level; the c64 shape is
  stable across three repetitions. A fused all-reduce+RMSNorm pass was
  neutral in a guarded re-test and is not carried in this recipe.
- **Unchanged.** Reference image, engine, model, 64-sequence / 6,144-batch /
  384-row graph shape, 1M context, KV pool, admission 2,500 MiB, trim 60 s /
  ceiling 64, valve 1,400 MiB, kernel/driver and one renderer thread.

## What 2.2.0 changes

- **Concurrency: 16 → 64 sequences.** The 16-sequence shortcut in the shape
  was a cloned default; the reference tp3 shape itself is sized for more. The
  recipe now serves `--max-num-seqs 64` and a sparse 17-size CUDA graph ladder
  ending at 384 rows (`c1..c64` graph). Measured: **c16 ~595, c32 ~800, c64
  ~1,050 tok/s**; c1/c4/c8 remain ~70/~225/~400 (all within about 1% of the
  16-sequence run). **64 is the bootable cap** with the 2 GiB startup guard:
  80, 96, 128 and 224-sequence attempts all dipped to about 1.5–2.1 GiB during
  startup and were stopped; a 16,384 batch attempt dipped to about 1.86 GiB.
  The batch remains 6,144.
- **Memory hardening at the cap.** The trim ceiling moves 2 → **64** and its
  forced interval 120 → **60 s**, so trims no longer stop above two running
  requests; the front-door admission floor moves 1500 → **2,000 MiB** (the 2
  GiB warning line); the head page-cache valve moves 1000 → **1,400 MiB** true
  headroom; the reference startup guard becomes **2 GiB** (it must exceed the
  1 GiB steady guard; the 64-sequence startup transient needs it). Steady
  1 GiB and the 2 GiB warning line are unchanged.
- **1M decode measured.** One clean 1M-context request (~1.04M prompt tokens
  + 512 generated, cold) gives **~70 tok/s** with **~158 s** time to first
  token. The 1M prefill rate is ~6.1K tok/s; this remains the largest gap to
  the custom 4-GPU engine compared with, for example, its ~17.4K tok/s.
- **Memory evidence.** The 64-sequence validation logged **6** 2 GiB warning
  entries and **4** valve drops (lowest true headroom ~660 MiB; ~1.6 GiB
  recovered), trims at 16 and 64 running, API RSS ~2.2 GiB, no engine OOM, no
  memguard kill. 4×200K 4/4, 5×1M 5/5, 16×335K 16/16, V1 14/14, V2/V3 PASS,
  live protocol and NaN gates all passed; no quality regression (the MMLU,
  determinism and official-suite evidence is carried from the same image and
  arguments on the earlier run).
- **Engine levers tried and not adopted.** A fused all-reduce+RMSNorm
  compilation pass was neutral-to-+1% at c1–c32; the c64 failure in that run
  was later traced to a latent copy-draft shape bug (fixed in v2.2.1), not the
  pass. A guarded re-test was neutral, so the pass is not carried. A 16,384
  batch failed startup at ~1.86 GiB. The 64-sequence/6,144-batch shape above
  remains the serving shape.
- **Unchanged.** Reference image, engine, model, KV pool (5.27 GB; 5,485,052
  tokens at 1M), 4 KiB kernel, kernel/driver, swap/THP/MOK settings, one
  renderer tokenizer thread, DSpark k=5 adaptive, container name, port and
  aliases.

## What 2.1.0 changes

- **Guard re-base.** The reference memguard moves from 3 GiB startup / 2 GiB
  steady to **3 GiB startup / 1 GiB steady with a 2 GiB warning line**. The old
  2 GiB steady line killed the lane under a four-request burst; the 1 GiB line
  is below that event and close to the 1.x true-headroom tolerance, and the
  warning line restores the early signal without a kill.
- **Memory layer restored.** The 1.x front-door admission and API-server trim
  are back as one small `.pth` site hook (`layer/`), loaded in PID 1 of each
  container: admission on the API server, trim also in the worker containers'
  PID 1. Admission holds a new generation request below its floor
  (1,500 MiB) and never refuses; `/health` and `/metrics` pass. Trim returns
  glibc-freed pages on idle and at a bounded interval beside traffic. Both are
  fail-open and add no source patch to the reference.
- **Page-cache valve restored.** The 1.x head page-cache valve
  (`tools/mem-floor-valve.sh`, `tools/vm-drop-caches`, user unit) is back: it
  drops clean cache only when true headroom is low, never process memory and
  never the engine.
- **Prune.** Unused 1.x b12x files are removed from the current tree; the 1.x
  stack remains archived at **v1.26.0**. The tree drops from 93 files to 29,
  including the restored valve and the new layer.
- **Unchanged.** The reference image, engine, model, 1M/16-sequence/5.27 GB-KV
  shape, one renderer tokenizer thread, container `ds41-flash-tp3`, port 8600
  and aliases `uncensored`, `main`, `deepseek-v4.1-flash`. No kernel, driver,
  swap, THP or MOK change.

The 2.0.0 move was the engine change: the b12x fork and its source-overlay kits
were replaced by the raw reference stack (canonical vLLM **0.35**, pinned at
`f07ca06331e1` with 24 thin seam patches, plus the reference's TileLang
kernels, DSpark implementation and memory guards). It was about 1.5× / 2.2× /
3.4× faster than the b12x release at 1 / 4 / 8 streams.

## Requirements

- Three NVIDIA DGX Spark GB10 nodes cabled as a 200G RoCE triangle.
- A stock 4 KiB kernel: **`7.0.0-1027-nvidia`**, page size 4096. The layer
  records and was validated on this release; the reference warns on a uniform
  kernel release/page mismatch and refuses a start when the three nodes differ
  in kernel or page size. A uniform other kernel, including a uniform 64 KiB
  node, is a warning on this check rather than a hard refusal, but it is not
  the validated posture.
- About 480 GiB of free disk per node, Docker with the NVIDIA runtime, and
  passwordless SSH and `sudo` from the head node. The valve runs as the serving
  user on the head and needs the user to be able to run
  `/usr/local/sbin/vm-drop-caches` without a prompt.
- The full MoonMath 1214 checkpoint at
  `{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on **every**
  node (see [`docs/OPERATIONS.md`](docs/OPERATIONS.md#model)).
- The reference project at commit
  `4167330a5ed427130c5c40873842bafc83b9b189`.
- The image is built locally from the pinned reference; no registry image is
  published.

## Quick start

Run from the reference checkout. Replace `YOURUSER` and the three host entries
in `config/nodes.json` with the site's SSH user and hostnames; the recipe's
`config/nodes.json` and `config/site.json` are editable examples.

```sh
git clone https://github.com/christopherowen/spark-ds41f.git
cd spark-ds41f
git checkout 4167330a5ed427130c5c40873842bafc83b9b189

# Stage the recipe layer over the reference's git-ignored site files and cache.
cp /path/to/ds41-flash-tp3-3x-spark/config/nodes.json config/nodes.json
cp /path/to/ds41-flash-tp3-3x-spark/config/site.json config/site.json
cp /path/to/ds41-flash-tp3-3x-spark/config/serving-reference-1m-4k.local.json config/
mkdir -p cache
cp -R /path/to/ds41-flash-tp3-3x-spark/layer cache/layer

# Head: install the page-cache valve (user unit; standard host, no kernel change).
sudo install -o root -g root -m 0755 /path/to/ds41-flash-tp3-3x-spark/tools/vm-drop-caches \
  /usr/local/sbin/vm-drop-caches
mkdir -p ~/.local/lib/ds41 ~/.config/systemd/user
install -m 0755 /path/to/ds41-flash-tp3-3x-spark/tools/mem-floor-valve.sh \
  ~/.local/lib/ds41/mem-floor-valve.sh
install -m 0644 /path/to/ds41-flash-tp3-3x-spark/tools/mem-floor-valve.service \
  ~/.config/systemd/user/mem-floor-valve.service
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now mem-floor-valve.service

# Build the image on the head, then give every node the same image and checkout.
bin/spark build prepare
bin/spark --cluster-config config/serving-reference-1m-4k.local.json build image --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster sync --apply

# The overlay removes the reference shape's benchmark requirement, so the start
# reports a qualified-config-drift warning rather than refusing. --replace
# replaces only this profile's container.
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace
```

The layer is mounted from `cache/layer` into the container; the arm points at
it explicitly, so there is no package install step. If the head does not
already allow `sudo -n /usr/local/sbin/vm-drop-caches`, add that one helper to
the user's sudoers; the valve logs a `RECLAIM FAILED` line if it cannot run.

Verify the endpoint:

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
docker logs --tail 200 ds41-flash-tp3 | grep '\[ds41layer\]'
```

`/v1/models` lists `uncensored`, `main` and `deepseek-v4.1-flash`. The
`kv_cache_size_tokens` label should read **5,485,052** and the concurrency
label about **5.23**. The `[ds41layer]` lines should show the trim and
admission arms; the `cluster start` log shows per-node `startup ... 2 GiB`,
`steady ... 1 GiB` and the `warn line 2 GiB`. In the memory-layer validation, a
warm-cache start reached `API ready` in about 80 s and `/v1/models` in
about two minutes. A cold first start compiles kernels into the JIT cache and can
take much longer; the reference warns up to about 45 minutes. Later starts
reuse the cache. The engine log carries Uvicorn's `Application startup
complete.` line and then request logs; `API ready` belongs to the `cluster
start` log.

## The served profile

| item | value |
|---|---|
| reference commit | `4167330a5ed427130c5c40873842bafc83b9b189` |
| upstream | vLLM 0.35, `f07ca06331e1`, 24 seam patches; TileLang kernels |
| image | `spark-ds41f:1221`, built locally from the reference |
| container / port | `ds41-flash-tp3` / `8600` |
| aliases | `uncensored`, `main`, `deepseek-v4.1-flash` |
| model | full MoonMath 1214 uncensored, 48-shard native checkpoint |
| context / sequences | 1,048,576 / 64 |
| KV | 5,268,045,824 bytes; 5,485,052 tokens at 1M (5.23×) |
| decode | DSpark k=5 adaptive; `--max-num-batched-tokens 4096` |
| tokenizer | `--renderer-num-workers 1` |
| kernel / guards | `7.0.0-1027-nvidia`, 4096-byte pages; 2 GiB startup / 1 GiB steady memguard, 2 GiB warning line |
| memory layer | `.pth` site hook from `cache/layer`: `DS41_ADMIT=1` (floor 2,500 MiB), `DS41_TRIM=1` (forced 60 s, ceiling 64); PID 1 only (admission on the API server, trim also in worker PID 1) |
| page-cache valve | head user unit, 1,400 MiB true-headroom floor, root helper `/usr/local/sbin/vm-drop-caches` |

The full field-by-field layer is in
[`config/serving-reference-1m-4k.local.json`](config/serving-reference-1m-4k.local.json);
the reasoning is in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) and
[`docs/DECISIONS.md`](docs/DECISIONS.md), and the memory-layer details are in
[`layer/README.md`](layer/README.md).

## Measured

A paired direct-loopback comparison on three DGX Sparks, thinking off, 200
output tokens per stream, three repetitions per cell. The previous-release
column is the 1.26.0 b12x posture re-measured in the paired baseline window;
the reference arm was measured in the same paired window; the new arm was
measured in the validation runs. The comparison is paired, not two unrelated
runs:

| cell | this release | previous b12x posture (paired baseline) | ratio |
|---|---:|---:|---:|
| 1 stream | ~65 tok/s | ~47 tok/s | ~1.4× |
| 4 streams | ~225 tok/s | ~100 tok/s | ~2.2× |
| 8 streams | ~406 tok/s | ~116 tok/s | ~3.5× |
| 16 streams | ~627 tok/s | — | — |
| 32 streams | ~718 tok/s | — | — |
| 64 streams | ~935 tok/s | — | — |

The memory-layer validation re-ran the same pair card and tracked the reference
within a few tenths of a percent (c8 about 1.00×; c4 about 1.00×; c1 about
1.00×), so the layer does not cost decode throughput. The 64-sequence
validation kept c1/c4/c8 within about 1% of that run. A single 1M-context
decode (~1.04M prompt + 512 generated, cold) measured **~70 tok/s** with
**~158 s** time to first token (~6.6K prefill tok/s) across the 64-sequence
runs. Concurrent long-context checks passed in the 64-sequence validation:
a four-request burst of ~200K-token prompts (4/4), five simultaneous full-1M
requests (5/5) and sixteen simultaneous ~335K requests (16/16), with every
needle found.
The earlier memory-layer run's available-memory trough was about **2.3 GiB**;
the 64-sequence run is tighter: **six** 2 GiB warning entries and **four**
valve tripping, the lowest true headroom about **660 MiB**, with about
**1.5 GiB** of clean cache recovered across the drops. Forced API-server
trims returned tens to hundreds of MiB per trim and continued at 16 and 64
running; admission was armed at 2,500 MiB. The engine did not OOM or get
killed; API RSS was about 2.2 GiB. Trims returned about half a gigabyte in
the earlier run; at about 0.7 GiB true headroom its valve recovered about
1.3 GiB.
Quality was unchanged: 14/14 capability checks, no refusal or empty-response
regression, MMLU-285 285/285 against the clean baseline (parity), NaN and
determinism gates clean, and the reference release test suite at **103 passed,
0 failed, 31 declared deselects** (28 upstream-declared + 3 recipe-declared).
The memory-layer validation re-ran the official suite, live protocol, V1/V2/V3,
NaN, the burst, both concurrency waves and the price cells; V4 sequential
needles, determinism and MMLU were established on the same image, model and
engine arguments in the reference adoption run and are carried by that record.

Numbers are approximate, come from a paired comparison and one validation run,
and are not a multi-seed guarantee. See [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)
and [`docs/VALIDATION.md`](docs/VALIDATION.md) for the full method and gate list.

## Operations

Stop, start and inspect with the reference CLI; the profile name is required on
every `--apply` command:

```sh
# stop
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster stop --apply

# start again
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace

# logs and engine state
docker logs --tail 200 ds41-flash-tp3
docker inspect -f '{{.State.Running}}' ds41-flash-tp3
```

The reference `cluster start` installs the per-node memory guards and waits for
API/JIT readiness. There is no automatic restore daemon in this recipe: a node
reboot or a memguard stop leaves the lane down until `cluster start` is run
again. `cluster stop` stops the engine and the guards; `--replace` is safe to
use on a repeat start. The valve is a separate user unit; it survives engine
restarts and is not stopped by `cluster stop`. See
[`docs/OPERATIONS.md`](docs/OPERATIONS.md) for troubleshooting, image rebuilds
and rollback.

## Known limits

- The image is built locally; the reference does not publish a registry image.
- The layer is config drift from the reference's qualified `tp3-triangle`
  profile and prints a qualified-config-drift warning at start. The reference's
  `--unqualified-shape` option is accepted but not needed here (the overlay
  removes the shape's benchmark requirement); the quickstart omits it.
- The 4 KiB full shape is not the reference's own qualified combination: the
  reference runs the 1M triangle on its 64 KiB + memory-saver path, and its
  4 KiB profile uses a smaller context and sequence count. The 4 KiB path here
  is the stock-Spark choice; the 64 KiB path is the reference's stronger
  alternative, not used because it requires host surgery.
- In the 64-sequence run the 2 GiB warning line fired six times and the valve
  dropped four times (lowest true headroom about 660 MiB; about 1.5 GiB
  recovered); trims continued at 16 and 64 running. No admission hold was
  logged and no engine OOM or guard kill occurred. The earlier 16-sequence
  memory-layer run did not reach the warning or admission floor (lowest
  available about 2.3 GiB). The 1 GiB steady kill and the 2 GiB warning line
  remain the guard; the valve floor is 1,400 MiB.
- One renderer tokenizer worker: raising it can raise the tokenizer memory
  peak on the five-request wave; the published validation covers one worker.
- Validation is text-only. The reference config carries its multimodal fields
  (`--limit-mm-per-prompt`), but this recipe's published gates do not re-test
  vision.
- The 1214 MoonMath checkpoint is a community abliterated build; see
  [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) for its status and for the
  single-run caveat.
- The 1.x b12x stack is archived at **v1.26.0**, not in this tree; do not mix
  its image, launcher and `cluster.env` into the 2.1.x run. The restored
  valve files are current 2.1.0 tools, not the archived b12x helpers.

See [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) for the complete list.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — the two pieces, shape,
  memory layer, valve, lifecycle and 1.x history.
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — every layer field, the
  guards, the memory layer and the valve.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — why the reference stack, why 4 KiB,
  why 1 GiB steady + 2 GiB warning, why the layer, why one worker, and what was
  not used.
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — declared gates and results.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — price, long-context, concurrency
  and headroom.
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — build, start, stop, verify,
  rollback and the valve.
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — guard kills, layer
  logs, the valve and the old 1.x files.
- [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) — limits and caveats.
- [`docs/IMAGE.md`](docs/IMAGE.md) — image provenance and content identity.
- [`docs/API.md`](docs/API.md) — endpoints, sampling, thinking and tools.
- [`docs/FIXLOG.md`](docs/FIXLOG.md) — findings and traps.
- [`layer/README.md`](layer/README.md) — memory layer, switches, mount and tests.
- [`CHANGELOG.md`](CHANGELOG.md) — version history.

## License

MIT. The reference and vLLM portions are Apache-2.0; the MoonMath 1214
checkpoint carries its own model license. See [`LICENSE`](LICENSE) and
[`docs/IMAGE.md`](docs/IMAGE.md).

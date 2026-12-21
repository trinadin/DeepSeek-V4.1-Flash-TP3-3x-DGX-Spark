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

**This README describes v2.0.0.** The engine is the raw upstream vLLM 0.35
reference (`spark-ds41f:1214`, built from the pinned
[`spark-ds41f`](https://github.com/christopherowen/spark-ds41f) commit below),
not the b12x fork used by 1.x. The serving layer keeps the same
MoonMath 1214 uncensored checkpoint as 1.26.0 and runs it at the full
1,048,576-token / 16-sequence / 5.27 GB-KV shape on the stock 4 KiB kernel,
with 3 GiB startup and 2 GiB steady memory guards on every node, DSpark k=5
adaptive, and one renderer tokenizer thread.

The recipe is a **configuration layer** on the reference project, not a fork:
the reference builds and supervises the image and containers; this folder adds
the lane shape, model, port, aliases and the validation record. It ran a full
capability, long-context, concurrency and price battery on three DGX Sparks; the
headline is roughly **70 tok/s single-stream, 225 tok/s at four streams, and
400 tok/s at eight streams** (thinking off), about **1.5× / 2.2× / 3.4×** the
previous 1.x b12x posture, with quality parity and about 2.1 GiB of headroom
left at the worst point of the validation.

## What 2.0.0 changes

- **Engine.** The b12x fork and its source-overlay kits are replaced by the raw
  reference stack: canonical upstream vLLM **0.35**, pinned at
  `f07ca06331e1` with 24 thin seam patches, plus the reference's TileLang
  kernels, DSpark implementation and memory guards.
- **Shape.** Full 1,048,576 context and 16 sequences on the 4 KiB kernel,
  `--max-num-batched-tokens 6144`, `--kv-cache-memory-bytes 5268045824`
  (5,485,052 KV tokens, 5.23× at 1M), DSpark **k=5 adaptive**, and
  `--renderer-num-workers 1`. The reference's 64 KiB + memory-saver path is not
  used.
- **Lane surface.** Container `ds41-flash-tp3`, port `8600`, aliases
  `uncensored`, `main`, `deepseek-v4.1-flash`.
- **Simpler build.** No admission middleware, idle-trim thread, tokenizer-escape
  kit or patched launcher is layered on top. Memory control is the reference's
  Linux memguard at 3 GiB startup / 2 GiB steady.
- **Unchanged.** The MoonMath 1214 checkpoint, its 1214 delta manifest and
  `tools/splice-delta.py`; the 1M context target; the same model weights.

The 1.x b12x launcher, kits, `config/cluster.env` and old helper tools stay in
the tree as history; 2.0.0 does not use them. Their references to `docs/`
pages or fix-log numbers point at the 1.26.0 versions in the repository
history; the 2.0.0 pages in this tree describe the reference stack.

## Requirements

- Three NVIDIA DGX Spark GB10 nodes cabled as a 200G RoCE triangle.
- A stock 4 KiB kernel: **`7.0.0-1027-nvidia`**, page size 4096. The layer
  records and was validated on this release; the reference warns on a uniform
  kernel release/page mismatch and refuses a start when the three nodes differ
  in kernel or page size. A uniform other kernel, including a uniform 64 KiB
  node, is a warning on this check rather than a hard refusal, but it is not
  the validated posture.
- About 480 GiB of free disk per node, Docker with the NVIDIA runtime, and
  passwordless SSH and `sudo` from the head node.
- The full MoonMath 1214 checkpoint at
  `{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on **every**
  node (see [`docs/OPERATIONS.md`](docs/OPERATIONS.md#model)).
- The reference project at commit
  `cba3ceef871fff45c754eecf157fbbf11ce24943`.
- The image is built locally from the pinned reference; no registry image is
  published.

## Quick start

Run from the reference checkout. Replace `YOURUSER` and the three host entries
in `config/nodes.json` with the site's SSH user and hostnames; the recipe's
`config/nodes.json` and `config/site.json` are editable examples.

```sh
git clone https://github.com/christopherowen/spark-ds41f.git
cd spark-ds41f
git checkout cba3ceef871fff45c754eecf157fbbf11ce24943

# Stage the recipe layer over the reference's git-ignored site files.
cp /path/to/ds41-flash-tp3-3x-spark/config/nodes.json config/nodes.json
cp /path/to/ds41-flash-tp3-3x-spark/config/site.json config/site.json
cp /path/to/ds41-flash-tp3-3x-spark/config/serving-reference-1m-4k.local.json config/

# Build the image on the head, then give every node the same image and checkout.
bin/spark build prepare
bin/spark --cluster-config config/serving-reference-1m-4k.local.json build image --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster sync --apply

# The overlay removes the reference shape's benchmark requirement, so the start
# reports a qualified-config-drift warning rather than refusing. --unqualified-shape
# is accepted and harmless but is not required for this layer. --replace replaces
# only this profile's container.
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --unqualified-shape --change-shape --replace
```

Verify the endpoint:

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
```

`/v1/models` lists `uncensored`, `main` and `deepseek-v4.1-flash`. The
`kv_cache_size_tokens` label should read **5,485,052** and the concurrency
label about **5.23**. In this validation's warm-cache start, the `cluster
start` log recorded `API ready` at about 84 s and the `/v1/models` check passed
at about 127 s. A cold first start compiles kernels into the JIT cache and can
take much longer; the reference warns up to about 45 minutes. Later starts
reuse the cache. The engine log carries Uvicorn's `Application startup
complete.` line and then request logs; `API ready` belongs to the `cluster
start` log.

## The served profile

| item | value |
|---|---|
| reference commit | `cba3ceef871fff45c754eecf157fbbf11ce24943` |
| upstream | vLLM 0.35, `f07ca06331e1`, 24 seam patches; TileLang kernels |
| image | `spark-ds41f:1214`, built locally from the reference |
| container / port | `ds41-flash-tp3` / `8600` |
| aliases | `uncensored`, `main`, `deepseek-v4.1-flash` |
| model | full MoonMath 1214 uncensored, 48-shard native checkpoint |
| context / sequences | 1,048,576 / 16 |
| KV | 5,268,045,824 bytes; 5,485,052 tokens at 1M (5.23×) |
| decode | DSpark k=5 adaptive; `--max-num-batched-tokens 6144` |
| tokenizer | `--renderer-num-workers 1` |
| kernel / guards | `7.0.0-1027-nvidia`, 4096-byte pages; 3 GiB startup / 2 GiB steady memguard |

The full field-by-field layer is in
[`config/serving-reference-1m-4k.local.json`](config/serving-reference-1m-4k.local.json);
the reasoning is in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).

## Measured

A paired direct-loopback comparison on three DGX Sparks, thinking off, 200
output tokens per stream, three repetitions per cell. The previous-release
column is the 1.26.0 b12x posture re-measured in the paired baseline window;
the new arm was measured in the 2.0.0 validation run. The comparison is
paired, not two unrelated runs:

| cell | this release | previous b12x posture (paired baseline) | ratio |
|---|---:|---:|---:|
| 1 stream | ~70 tok/s | ~47 tok/s | ~1.5× |
| 4 streams | ~225 tok/s | ~100 tok/s | ~2.2× |
| 8 streams | ~400 tok/s | ~116 tok/s | ~3.4× |

The layer tracked the reference release's own decode measurements within a
few tenths of a percent. Concurrent long-context checks passed: five simultaneous
full-1M requests (5/5) and sixteen simultaneous ~335K requests (16/16), with
all needles found. The head's available memory never fell below roughly
**2.1 GiB**; the phase readings stayed between about 3.3 and 4.0 GiB. Quality
was unchanged: 14/14 capability checks, no refusal or empty-response
regression, three 1M-token haystack needles found, MMLU-285 285/285 against the
clean baseline (parity), NaN and determinism gates clean, and the reference
release test suite at **103 passed, 0 failed, 31 declared deselects** (28
upstream-declared + 3 recipe-declared).

Numbers are approximate, come from a paired comparison (one validation run and
one paired baseline window), and are not a multi-seed guarantee. See
[`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) and
[`docs/VALIDATION.md`](docs/VALIDATION.md) for the full method and gate list.

## Operations

Stop, start and inspect with the reference CLI; the profile name is required on
every `--apply` command:

```sh
# stop
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster stop --apply

# start again
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --unqualified-shape --change-shape --replace

# logs and engine state
docker logs --tail 160 ds41-flash-tp3
docker inspect -f '{{.State.Running}}' ds41-flash-tp3
```

The reference `cluster start` installs the per-node memory guards and waits for
API/JIT readiness. There is no automatic restore daemon in this recipe: a node
reboot or a memguard stop leaves the lane down until `cluster start` is run
again. `cluster stop` stops the engine and the guards; `--replace` is safe to
use on a repeat start. See [`docs/OPERATIONS.md`](docs/OPERATIONS.md) for
troubleshooting, image rebuilds and rollback.

## Known limits

- The image is built locally; the reference does not publish a registry image.
- The layer is config drift from the reference's qualified `tp3-triangle`
  profile and prints a qualified-config-drift warning at start. The start's
  `--unqualified-shape` option is accepted and harmless here, but the overlay
  removes the shape's benchmark requirement, so it is not what makes the start
  pass.
- One 1M/16-sequence shape on three nodes only; the reference's 64 KiB
  memory-saver path is not used.
- Validation is text-only. The reference config carries its multimodal fields
  (`--limit-mm-per-prompt`), but this recipe's published gates do not re-test
  vision.
- The 1214 MoonMath checkpoint is a community abliterated build; see
  [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) for its status and for the
  single-run caveat.
- The 1.x b12x stack remains in the tree as history for comparison and
  rollback; do not mix its image, launcher and `config/cluster.env` into the
  2.0.0 run.

See [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) for the complete list.

## Documentation

| document | contents |
|---|---|
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | stack, reference pin, shape, memory guards, weights |
| [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) | every layer field and how to edit the site maps |
| [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) | price table, concurrency, headroom, method |
| [`docs/VALIDATION.md`](docs/VALIDATION.md) | complete gate table and evidence |
| [`docs/OPERATIONS.md`](docs/OPERATIONS.md) | build, start, verify, stop, rollback |
| [`docs/IMAGE.md`](docs/IMAGE.md) | upstream pins and image build provenance |
| [`docs/API.md`](docs/API.md) | endpoint, models, chat and reasoning fields |
| [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) | common failures |
| [`docs/DECISIONS.md`](docs/DECISIONS.md) | why this stack and shape |
| [`docs/FIXLOG.md`](docs/FIXLOG.md) | what changed in 2.0.0 |
| [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) | limits and caveats |

## Weights

The default checkpoint is
[`MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored`](https://huggingface.co/MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored)
(`436dfd65`): the 1214 architecture, tokenizer and quantisation, with 23 of 48
shards changed from the upstream 1214 base. Place the full snapshot in
`{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on each node.

The 1214 base remains a drop-in alternative. The recipe ships
`tools/splice-delta.py` and the 1214 delta manifest
(`tools/abliterated-delta-moonmath-1214.json`, 108 candidate tensors, 92 in the
changed shards) so an already-staged upstream base can be rebuilt into the
MoonMath checkpoint without re-downloading all 48 shards. See
[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md#weights).

## Credits and license

- The reference engine, build and benchmark project is
  [Christopher Owen's `spark-ds41f`](https://github.com/christopherowen/spark-ds41f)
  (Apache-2.0), at the commit pinned above, including the vLLM 0.35 base and
  the 1214 release.
- The model is the MoonMath community build of DeepSeek-V4.1-Flash-1214.
- The previous 1.x recipe used the
  [`eugr/spark-vllm-b12x`](https://hub.docker.com/r/eugr/spark-vllm-b12x) image
  (built by [`eugr/spark-vllm-docker`](https://github.com/eugr/spark-vllm-docker))
  and b12x kernels; 2.0.0 keeps that lineage only as comparison and history.
- The recipe itself (layer config, docs and tools) is MIT-licensed; see
  [`LICENSE`](LICENSE). Upstream components keep their own licenses.

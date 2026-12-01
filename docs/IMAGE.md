# Image and kernel audit

The recipe pins one image because the boot gate is built around its exact
engine bytes. This page records what was checked before deciding not to move
the pin.

## Current pin

`eugr/spark-vllm-b12x:nightly-20261015`,
digest `sha256:03a956544e9f9b4b7ba91690469fbe7848bdbef29a7d2e0f5788368467bb3595`.
It carries vLLM `0.1.dev21830+g8244d1c44` (0.31.0 lineage), torch 2.11 and the
b12x kernel set.

## The newer b12x tag did not move the source

A later b12x tag (`nightly-20261102`) exists, but it bakes the **same vLLM commit**
(`8244d1c44`) with newer packaging. A desk diff of the two tags found no
engine-source delta the recipe can use; the tag date is a packaging date, not
a source update. The pin therefore stays until a tag changes the vLLM commit
or the b12x kernel set.

The sibling non-b12x line ships daily; the b12x line has no tag after
`nightly-20261102`. That is a maintenance risk to watch, not yet a reason to move.

## What was checked upstream

- **vLLM 0.34** — the transferable items largely map to what this recipe
  already carries: the DSpark MTP-buffer half of #63996 is the MTPBUF2 kit;
  #65030 vision packing is small at the measured 96% image-cache hit rate;
  #65413 is an unused extensible path. Not a speed boot on its own.
- **FlashInfer SM121 wave** (late Nov to early Dec: inline-CSF defaults,
  W4A8 micro-token threshold, Bf16 GEMV streaming, SM121 MXFP8 tuning,
  lagged-TMA mHC/norm, RoCE addend fusion, a VRAM leak fix) targets this
  lane's ops, but no wheel newer than the image's was published. It is a
  source-build experiment, not a drop-in.
- **`gb10-wfe-waits`** — spin-thread parking on GB10; measured on a different
  2×TP2 workload at lower wall power and lower temperature, decode within
  noise. A power/thermal experiment, not a throughput claim.
- **GB10 allocation guard** — an `LD_PRELOAD` reserve turns the unkillable
  allocator wedge into a clean OOM. Reliability only; it does not address the
  API-server growth.
- **ForeSpark** — public vLLM scheduler code, a long-term c8+ scheduler
  project, not a flag.
- **Upstream's 3-node recipe** — see
  [`BENCHMARKS.md`](BENCHMARKS.md#upstreams-own-3-node-recipe).

## Preference rule

If a later tag bakes any of the shipped kits into the engine, the kit is
removed rather than stacked. Until then the image is pinned by digest and the
runtime kits are the only way to carry the fixes; the boot gate makes a
silent image move fail loudly.

# Decisions

## Why the reference stack instead of the b12x fork

The 1.x recipe depended on a public b12x image built on an earlier vLLM
development line, plus a set of source-overlay kits (admission, trim,
tokenizer escape, chunked-prefill controls, other patches) layered on top. The
reference project (`spark-ds41f`) moves to canonical vLLM 0.35 with TileLang
kernels, DSpark adaptive verification, a coherent memory-guard system and a
single launch schema. On the full long-context shape it was about 1.5× / 2.2× /
3.4× faster than the b12x release at 1 / 4 / 8 streams, with quality parity and
more headroom, and it removes the need to maintain the overlay kits.

## Why a layer, not a fork

The reference already owns the engine, image build, shape schema, launch
lifecycle, guards and reference tests. The recipe only needs to pin the model,
the 1M/16-sequence shape, the 4K kernel path, the guards and the external
surface. A layer keeps the upstream upgrade path direct and avoids carrying a
second copy of vLLM and its patches. The reference commit and vLLM pin are
recorded; a reader can reproduce the exact engine.

## Why the full 1M shape on the 4 KiB kernel

The reference's default 1M triangle uses the 64 KiB kernel and the memory-saver
module; its 4 KiB path is a smaller context by default. The 4 KiB kernel is the
stock DGX OS path and needs no kernel-profile or memory-saver change, so the
recipe keeps the full 1M context and 16 sequences on the stock kernel by
overriding the kernel fields and the full sizing. The cost is a tighter memory
margin, paid for with the 3 GiB startup and 2 GiB steady guards and the
one-worker tokenizer setting.

## Why one renderer tokenizer worker

On the five simultaneous 1M request wave, more than one renderer worker
exceeded the 2 GiB steady guard during tokenization. One worker bounds the
tokenizer's memory peak while keeping the decode and prefill throughput; the
price is lower tokenizer parallelism on many short prompts, which is not the
serving shape here. The concurrency gate is what fixes this setting.

## Why these aliases

`uncensored` is the first/stock name; `main` is the stable client alias carried
from earlier releases; `deepseek-v4.1-flash` is the model name used by the
reference-style probes. Keeping all three on the same checkpoint lets old
clients, generic clients and reference tools point at one deployment.

## Why the MoonMath checkpoint

The 1214 MoonMath build is an abliterated community build of the 1214
architecture; it is the default checkpoint of 1.26.0 and stays the default in
2.0.0 so the weights are not a second variable. The upstream 1214 base remains
a drop-in; the delta manifest and splice tool let a site with the base rebuild
the MoonMath checkpoint without fetching all shards.

## What was not used

- **64 KiB kernel + memory saver** — not needed on the stock 4 KiB path; the
  layer records the 4 KiB kernel and disables the memory-saver requirement.
- **admission middleware, idle trim, tokenizer escape and old chunk controls**
  — the reference stack's own memory guards and scheduler replace them; no
  source overlay is loaded.
- **a separate registry image** — none is published for the reference; the
  layer builds locally and checks content identity.
- **smaller KV pool to raise headroom** — the margin is host-available memory,
  not the KV pool; the long-context concurrency gate passed at the full pool.

# Decisions

## v2.2.1 — copy-draft shape guard and worker install

The copy-draft one-token path could pad `num_sampled` to the CUDA-graph row
count while the request mapping had fewer rows; the TileLang copy kernel
requires one request dimension. The boundary guard slices `num_sampled`,
`verified` and `cut` at `copy_alloc` only, preserving the padded count for
` sink_merge` and the other consumers. The guard is installed in workers after
fork, and the worker PID 1 installs it through a role watcher; the API server
and EngineCore stay free of the early TileLang import. The startup guard
samples every 30 s (2 GiB line); steady remains 1 GiB / 2 s. The guarded run
passed all gates including 5×1M and 16×335K; a fused all-reduce+RMSNorm pass
was neutral and is not carried. This corrects the earlier attribution of the
c64 crash to that pass.

## v2.2.0 — 64 sequences, memory hardened at the cap

The 16-sequence cap was a shortcut, not a shape limit. v2.2.0 serves 64
sequences at the same 6,144-token batch, 1M context and 5.27 GB KV pool, with a
sparse 17-size CUDA graph ladder to 384 rows. c16/c32/c64 measured about
595/800/1,050 tok/s while c1/c4/c8 stayed within about 1% of the 16-sequence
run. 64 is the bootable cap: 80–224 sequences and a 16,384 batch dipped to
about 1.5–2.1 GiB at the 2 GiB startup guard. Memory hardening at the cap:
trim ceiling 64 and forced interval 60 s, admission floor 2,000 MiB (the
warning line), valve floor 1,400 MiB, startup guard 2 GiB (it must exceed the
1 GiB steady guard; steady 1 GiB and warn 2 GiB unchanged). The 64-seq run saw
six warnings, four valve drops (lowest true ~660 MiB; ~1.5 GiB recovered),
trims at 16 and 64, API RSS ~2.2 GiB and no engine OOM or kill. A fused
all-reduce+RMSNorm pass was neutral/+1% and unstable at c64; a 16,384 batch
fails startup; both were removed. The rest of this page records the 2.1.0
memory design where it still applies; the values above supersede the old
16-sequence/1,500-floor/1,000-valve/3 GiB-startup numbers.


## Why the reference stack instead of the b12x fork

The 1.x recipe depended on a public b12x image built on an earlier vLLM
development line, plus a set of source-overlay kits (admission, trim,
tokenizer escape, chunked-prefill controls, other patches) layered on top. The
reference project (`spark-ds41f`) moves to canonical vLLM 0.35 with TileLang
kernels, DSpark adaptive verification, a coherent memory-guard system and a
single launch schema. On the full long-context shape it was about 1.5× / 2.2× /
3.4× faster than the b12x release at 1 / 4 / 8 streams, with quality parity and
more headroom, and it removes the need to maintain the overlay source kits.

## Why a layer, not a fork

The reference already owns the engine, image build, shape schema, launch
lifecycle, guards and reference tests. The recipe only needs to pin the model,
the 1M/64-sequence shape, the 4K kernel path, the guards and warning line, the
memory layer, the external surface and the valve. A layer keeps the upstream
upgrade path direct and avoids carrying a second copy of vLLM and its patches.
The reference commit and vLLM pin are recorded; a reader can reproduce the
exact engine. The memory layer is a `.pth` site hook, not a source patch.

## Why standard Spark: the 4 KiB kernel, not the reference's 64 KiB path

The reference's own 1M triangle (`tp3-triangle`) runs on a **64 KiB kernel**
with a memory-saver module, a downgraded NVIDIA driver, 64K swap, THP set to
never, a custom `min_free_kbytes` and a signed UVM module enrolled with a MOK.
That is the reference's stronger memory answer, but it is host surgery: it
changes the kernel, driver, swap/THP and firmware-key setup. This recipe stays
on **standard Spark** — stock 4 KiB `7.0.0-1027-nvidia`, driver
`580.196.07`, no memory saver, no MOK — and closes the memory gap with the
reference's non-surgery pieces and the restored 1.x engineering instead.
The reference's own 4 KiB profile is a smaller shape (shorter context, fewer
sequences, smaller KV); the full 1M/64-sequence/5.27 GB-KV combination here is
the qualification this recipe makes on the stock kernel.

## Why 2 GiB startup / 1 GiB steady + 2 GiB warning

The 2.0.0 layer used the reference's 3 GiB startup / 2 GiB steady pair. That
was calibrated to the five-1M battery, whose trough was about 2.1 GiB, not to
normal traffic: a four-request burst dropped available memory by about 0.9 GiB
in two seconds and crossed the 2 GiB line by about 50 MiB, and the guard killed
the container while the kernel and KV pool were healthy. The kill level was
about 1.95 GiB, about 52 MiB under the line. The 1.x recipe
had no 2 GiB hard kill; it tolerated a much lower true-headroom floor.

For v2.2.0 the startup guard is **2 GiB**: it must exceed the 1 GiB steady
guard, and the 64-sequence startup transient needs that floor (80–224 seqs and
a 16,384 batch dipped to about 1.5–2.1 GiB at startup). On the earlier
16-sequence shape 3 GiB was enough; the higher-concurrency shape required the
lower startup floor. The steady guard is **1 GiB**, below the four-request
event and close to the 1.x tolerance, with the reference's native **2 GiB
warning line** above it. The warning line restores the early signal the 1.x
guard had and never delays or replaces the kill. The earlier memory-layer run
trough was about 2.3 GiB; the 64-sequence run logged six 2 GiB warnings and
four valve drops (lowest true headroom about 660 MiB; about 1.5 GiB recovered)
without an engine OOM or kill.

## Why restore the 1.x memory layer and valve

The guard re-base removes the false 2 GiB kill; the layer and valve restore the
1.x behaviours that kept the API server and page cache from consuming the
margin:

- **Front-door admission** (`DS41_ADMIT=1`, floor 2,000 MiB, async waits, never
  refuses) is the 1.x pause above the guard. It sits at the 2 GiB warning line (above the
  1 GiB kill). In the earlier memory-layer validation it was armed but did not
  hold any request because available memory stayed above its floor; the
  64-sequence run crossed it (six warnings below the 2 GiB line) and
  no hold was logged. It is a safety net, not the measured fix; the earlier
  1.95 GiB low was below the 2,000 MiB floor.
- **API-server trim** (`DS41_TRIM=1`, idle 30 s, forced every 60 s at ≤64
  running) returned about 570 MiB over six forced trims in the memory-layer
  validation, at a few to about 250 MiB each and under 20 ms per call. API
  RSS was about 1.4 GiB before the tests and 1.8 GiB after concurrency; the
  post-trim readings ranged 1.5–1.9 GiB, so there was no sustained lower-RSS
  trend — the returned pages are the measured win. The old 1.x kit had
  returned about 112–115 MiB per forced trim; the mechanism is the same
  `malloc_trim(0)`.
- **Page-cache valve** (head user unit, 1,400 MiB true-headroom floor) drops
  only clean cache and reclaimable slab when true headroom is low. In the
  memory-layer validation it tripped at about 0.7 GiB true headroom and
  recovered about 1.3 GiB. It is not a kill line and it cannot reclaim process
  memory; it is the 1.x early cache-reclaim helper. A duplicate old valve unit
  was also running during the validation; the new unit made the measured drop
  and the older unit was retired afterwards.
- The layer is fail-open and runs only in PID 1 of each container. Admission
  takes effect where the API app is built (the head's API server); the trim
  also arms in the worker containers' PID 1, where it has no request metric
  and falls back to an idle trim. It adds no source patch, no engine change
  and no kernel/driver change. The valve is a standard head user unit. The
  reference's tokenizer piece cache and `MALLOC_*` environment are already in
  the image/arm and are adopted rather than reinvented.

## Why one renderer tokenizer worker

The reference's default is eight renderer tokenizer workers. On this 4 KiB
full shape, earlier tests with eight and with two workers exhausted the margin
during the five-simultaneous-1M wave (killed at roughly 1.5 GiB headroom under
the then-2 GiB guard); one worker passed the same wave at about 2.2 GiB and the
memory-layer validation held about 2.3 GiB available. One worker keeps
the tokenizer peak bounded and the price at reference parity (about 1.00× at
c1/c4/c8 in the memory-layer run), so there is no throughput gap to close by
raising it. Eight workers were not retested under the new 1 GiB guard; the
one-worker setting is retained for margin.

## Why these aliases

`uncensored` is the first/stock name; `main` is the stable client alias carried
from earlier releases; `deepseek-v4.1-flash` is the model name used by the
reference-style probes. Keeping all three on the same checkpoint lets old
clients, generic clients and reference tools point at one deployment.

## Why the MoonMath checkpoint

The 1214 MoonMath build is an abliterated community build of the 1214
architecture; it is the default checkpoint of 1.26.0 and stays the default so
the weights are not a second variable. The upstream 1214 base remains a
drop-in; the delta manifest and splice tool let a site with the base rebuild
the MoonMath checkpoint without fetching all shards.

## What was not used

- **64 KiB kernel + memory saver** — the reference's own stronger memory path,
  not used because it requires host surgery (kernel, driver, swap, THP, MOK).
- **A separate registry image** — none is published for the reference; the
  layer builds locally and checks content identity.
- **Smaller KV pool to raise headroom** — the margin is host-available memory,
  not the KV pool; the long-context concurrency gates passed at the full pool.
- **b12x source-overlay kits** — the old admission, trim, tokenizer-escape and
  chunked-prefill kits are archived at v1.26.0. Trim and admission are
  re-implemented in `layer/`; the tokenizer piece cache and `MALLOC_*` are in
  the reference stack; the old source patches are not loaded.
- **Eight renderer workers** — the reference default; retained at one for the
  memory margin and reference-parity price, as above.

# Decisions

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
the 1M/16-sequence shape, the 4K kernel path, the guards and warning line, the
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
sequences, smaller KV); the full 1M/16-sequence/5.27 GB-KV combination here is
the qualification this recipe makes on the stock kernel.

## Why 3 GiB startup / 1 GiB steady + 2 GiB warning

The 2.0.0 layer used the reference's 3 GiB startup / 2 GiB steady pair. That
was calibrated to the five-1M battery, whose trough was about 2.1 GiB, not to
normal traffic: a four-request burst dropped available memory by about 0.9 GiB
in two seconds and crossed the 2 GiB line by about 50 MiB, and the guard killed
the container while the kernel and KV pool were healthy. The kill level was
2,044,308 KiB = 1,996 MiB = 1.95 GiB, 52 MiB below the line. The 1.x recipe
had no 2 GiB hard kill; it tolerated a much lower true-headroom floor.

The startup guard stays 3 GiB: on the 4 KiB full shape, 5 GiB killed at about
4.9 GiB and 4 GiB killed at about 3.6 GiB during the earlier guard ladder; 3 GiB
passed. The steady guard moves to **1 GiB**, below the four-request event and
close to the 1.x tolerance, with the reference's native **2 GiB warning line**
above it. The warning line restores the early signal the 1.x guard had and
never delays or replaces the kill. The memory-layer validation's worst
available-memory trough was about 2.3 GiB, above the warning line; no warning
or kill was logged. True headroom dipped to about 0.7 GiB, where the valve
dropped clean cache and recovered about 1.3 GiB.

## Why restore the 1.x memory layer and valve

The guard re-base removes the false 2 GiB kill; the layer and valve restore the
1.x behaviours that kept the API server and page cache from consuming the
margin:

- **Front-door admission** (`DS41_ADMIT=1`, floor 1,500 MiB, async waits, never
  refuses) is the 1.x pause above the guard. It sits between the 1 GiB kill
  line and the 2 GiB warning line. In the memory-layer validation it was armed
  but did not hold any request because available memory stayed above its
  floor; it is a safety net, not the measured fix, and the 2.0.0 low of
  1.95 GiB would also have been above the floor.
- **API-server trim** (`DS41_TRIM=1`, idle 30 s, forced every 120 s at ≤2
  running) returned about 570 MiB over six forced trims in the memory-layer
  validation, at a few to about 250 MiB each and under 20 ms per call. API
  RSS was about 1.4 GiB before the tests and 1.8 GiB after concurrency; the
  post-trim readings ranged 1.5–1.9 GiB, so there was no sustained lower-RSS
  trend — the returned pages are the measured win. The old 1.x kit had
  returned about 112–115 MiB per forced trim; the mechanism is the same
  `malloc_trim(0)`.
- **Page-cache valve** (head user unit, 1,000 MiB true-headroom floor) drops
  only clean cache and reclaimable slab when true headroom is low. In the
  memory-layer validation it tripped at about 0.7 GiB true headroom and
  recovered about 1.3 GiB. It is not a kill line and it cannot reclaim process
  memory; it is the 1.x early cache-reclaim helper. A duplicate old valve unit
  was also running during the validation window; the new public unit made the
  measured drop and the old unit was retired afterwards.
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

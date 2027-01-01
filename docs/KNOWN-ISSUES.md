# Known issues and limits

- **No registry image.** `spark-ds41f:exp-v116-r1` is built locally from the pinned
  reference; there is no pullable digest. The build is native and can take
  time. Image IDs differ by Docker store even when content matches; use the
  reference content check.
- **Standard Spark, 4 KiB full shape.** The 4 KiB kernel (`7.0.0-1027-nvidia`,
  4096-byte pages) with the full 1M / 64-sequence / 5.27 GB-KV combination is
  not the reference's release-qualified shape: the reference runs the 1M
  triangle on its 64 KiB + memory-saver path, and its 4 KiB profile is a
  smaller context/sequence shape. This recipe keeps the full shape on the stock
  kernel; the 64 KiB path is the reference's stronger memory alternative and is
  not used because it requires host surgery (kernel, driver, swap, THP, MOK).
- **Kernel warning, not a hard exact-match gate.** The layer was validated on
  kernel `7.0.0-1027-nvidia` with 4096-byte pages. The reference warns on a
  uniform kernel release/page mismatch and refuses a start when the three
  nodes differ in kernel or page size.
- **Config drift, not a benchmarked shape.** The full 1M / 64-sequence triangle
  on the 4 KiB kernel is config drift from the reference's qualified
  `tp3-triangle` profile and prints a qualified-config-drift warning at start.
  `--unqualified-shape` is accepted and harmless, but the layer's overlay
  removes the shape's benchmark requirement, so the flag is not required for
  this layer. The reference's own release benchmark is for its default shape.
- **Three nodes only.** The layer is the three-node triangle; other reference
  shapes are not covered by this recipe's validation.
- **The available memory figure is not a promise.** In the v2.21.0 liveness
  test the sampler minimum was 2339.5 MiB for a 1024 MiB-reserve head admitted
  at A2349.2 MiB; the intended full-relief floor+Q buffer is 1247 MiB. In a
  post-release >24-hour run the lowest guard sample was about 1.58 GiB, below the 2 GiB
  warning line and above the 1400 MiB admission floor and 1 GiB kill line; it
  recovered within five minutes. In the earlier memory-layer validation the
  worst `MemAvailable` reading was about 2.3 GiB with phase readings around
  3.6–3.9 GiB; true headroom dipped to about 0.7 GiB and the valve recovered
  about 1.3 GiB. A different kernel, background load, prompt mix or tokenizer
  setting can move both. The steady guard is 1 GiB with a 2 GiB warning line;
  a guard stop kills the rank and the deployment is down until restarted. The
  warning line logs only; it does not prevent a kill.
- **Relief depth depends on retention.** The 185 MiB relief (floor 1215) leaves
  a floor+Q buffer of 1247 MiB when Q=32, but 1215 MiB when Q=0. The historical
  ~201.5 MiB drawdown would take the Q=0 minimum to about 1013 MiB, below the
  1024 MiB kill line; Q=0 is therefore an open safety risk to watch. The
  measured liveness probe ran at Q=32 (trough 2339.5 MiB).
- **The memory layer is a safety net, not a zero-cost guarantee.** Admission
  and the 2 GiB warning line are armed. In the 64-sequence run six warning
  entries and four valve drops were logged; true headroom reached about
  0.7 GiB. The trim returned about 570 MiB over six forced trims; the valve
  recovered about 1.3 GiB. In post-release mixed-size traffic over >24 hours,
  backfill admitted 341 requests and aged relief admitted one, with zero
  timeouts; one warning episode occurred and recovered without a kill. The
  layer is fail-open; a broken hook or missing metric does not stop service.
  Both backfill and idle aged relief have been live-exercised; the v2.21.0
  relief-active admission was still zero live (unit/simulation only), and the
  underlying memory drift is not reclaimed.
- **Page-cache valve is host-side and needs a helper.** It is a user unit on
  the node that runs the API server, with lingering enabled; it is not stopped
  by `cluster stop`. It needs `sudo -n /usr/local/sbin/vm-drop-caches`; a
  failed reclaim logs `RECLAIM FAILED` and keeps polling. It cannot reclaim
  process memory and is not a substitute for the guard. The head should run
  only one valve unit; a duplicate old unit was retired in the memory-layer
  validation.
- **No automatic restore.** The reference does not run an out-of-band restore
  daemon here; after a reboot or guard stop, run `cluster start` again. The
  valve survives engine restarts.
- **One renderer tokenizer worker.** Raising `--renderer-num-workers` may
  improve tokenization on many short prompts but raises the memory peak during
  five concurrent 1M requests. Eight and two workers exceeded the old 2 GiB
  guard in earlier tests; the published validation covers one worker, and eight
  workers were not retested under the new guard.
- **Single paired comparison.** The new arm was measured in one validation run;
  the previous posture and the reference arm were re-measured in the paired
  baseline window. Price, concurrency and headroom are rounded, one-site
  readings, not a multi-seed statistical study. A different prompt, transport,
  sampling or thinking setting changes the results.
- **Cold first start is long.** The memory-layer validation reached `/v1/models`
  in about two minutes on a warm cache. A cold first start compiles kernels
  into the JIT cache and can take much longer; the reference warns up to about
  45 minutes. Later starts reuse the cache.
- **Text validation only.** The reference's multimodal fields are carried
  (`--limit-mm-per-prompt {"image":67}`, `--mm-processor-cache-gb 0`), but the
  2.1.0 gates do not re-test vision.
- **MoonMath 1214 is a community abliterated build.** Its behavior on unusual
  prompts differs from the upstream 1214 base; the recipe reports quality
  parity on the capability battery, MMLU-285 and the long-context/NaN gates,
  not a universal quality guarantee. The upstream base is a drop-in
  alternative.
- **Exposure.** The reference HTTP endpoint is unauthenticated. Put it behind
  the site's own gateway if it is reachable beyond a trusted network.
- **No network relay measured.** The price and long-context numbers are direct
  loopback to port 8600; a user-facing relay or gateway adds its own transport
  cost.
- **1.x files are archived, not current.** The old b12x launcher, source kits,
  `cluster.env` and the old helper tools are archived at **v1.26.0**,
  not in the 2.1.x tree. Mixing them with the reference stack in one boot is
  not supported; see [`DECISIONS.md`](DECISIONS.md) and
  [`OPERATIONS.md`](OPERATIONS.md). The valve files in `tools/` are current
  2.1.0 restored tools, not the archived b12x helpers.
- **Reference pin drift.** The layer is pinned to one reference commit and one
  vLLM commit. Updating either is a new validation: rebuild, re-run the suite,
  capability, long-context, concurrency, headroom and price gates.
## 2.2.1 notes

- The copy-draft boundary guard fixes the latent `copy_alloc` shape failure
  seen at c64; the 64-sequence shape is stable over three repetitions and
  5×1M / 16×335K pass with no engine OOM or memguard kill.
- The startup guard sample interval is 30 s (2 GiB line); a brief graph-capture
  dip no longer kills a healthy boot. Steady stays at 1 GiB with a 2 GiB
  warning line and a 2 s sample interval.
- The 1M prefill (~6.1K tok/s versus a ~17.4K tok/s custom engine) and 1M
  decode (~73–77 tok/s) gaps remain engine/kernel differences. The fused
  all-reduce+RMSNorm pass was neutral under the guard and is not carried.

## 2.2.0 limits


- **64 sequences is the bootable cap** with the 2 GiB startup guard. 80, 96,
  128 and 224-seq attempts and a 16,384 batch all dipped to about 1.5–2.1
  GiB during startup; 64 seqs / 4,096 batch / 96 graph rows is the measured
  maximum. c64 is still rising, so higher concurrency needs less startup
  graph/model memory, not a larger request cap alone.
- **1M prefill is the remaining engine gap**: about 6.1K tok/s cold versus a
  ~17.4K tok/s custom 4-GPU engine; 1M decode is about 72–77 tok/s versus
  ~125 tok/s. Those are kernel/engine differences, not batch/pass switches
  (16,384 batch fails startup; the fused all-reduce+RMSNorm pass was neutral
  and the c64 crash attributed to it was the latent copy-draft bug fixed in
  v2.2.1).
- **Memory is tight at 64**: six 2 GiB warnings and four valve drops occurred
  in the 64-sequence run (lowest true headroom about 660 MiB); no engine OOM
  or kill. The head still has the same 1 GiB steady guard and 2 GiB warning.

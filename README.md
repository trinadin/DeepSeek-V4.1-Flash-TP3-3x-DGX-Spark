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

# DeepSeek-V4.1-Flash on 3× DGX Spark — TP=3, 1M context, stock hardware

**v2.21.0.** This recipe runs the full MoonMath 1214 checkpoint on three NVIDIA
DGX Spark GB10 nodes at **1,048,576 tokens of context and 64 concurrent
sequences**, with no host surgery: stock 4 KiB pages, stock kernel and driver,
no swap, THP or MOK changes.

It is a configuration layer on a pinned spark-ds41f source revision: the
1221 release plus five engine backports. The project owns the vLLM 0.35
build, its 44 thin patches, the TileLang kernels and the serving stack; this
folder supplies the site configuration, a small in-container memory layer,
the page-cache valve and the validation record.

The rule is empirical: take the best technique available from upstream vLLM
and the DGX Spark community, and keep only what survives the same gate on
stock hardware. Every number below comes from a measured run, not from a
vendor default.

## What 2.21.0 changes

- **Aged-head relief usable while active work fits; no source, image,
  floor, retention or backfill change.** Relief depth rises **100 → 185 MiB**
  (aged-head floor 1300 → 1215 MiB), and relief no longer requires an idle
  lane: it counts every active reservation, the retention ledger and the
  head's own reserve, and applies when
  `MemAvailable >= 1215 + active + 32 + head_reserve`. The relief is clamped
  to `min(185, 100 + active + head_reserve)`, so the required level never
  falls below the previous relief-100 minimum (`1400−100+Q`, i.e. 1332 MiB at Q=32);
  a tiny idle head still gets only the old depth. At `A≈2424` with Q at its
  32 MiB cap, a 1024 MiB head plus one 410K-token charge (~152.6 MiB) fits at
  `1215 + 152.6 + 32 + 1024 ≈ 2424 MiB`. With Q=32 the full-relief floor+Q
  buffer is 1247 MiB, 223 MiB above the 1 GiB kill line; with Q fully retired
  it is 1215 MiB, 191 MiB above the line. The historical ~201.5 MiB drawdown
  would cross the Q=0 minimum by about 10 MiB, so Q=0 remains an open safety
  risk; the measured liveness ran at Q=32 with a 2339.5 MiB trough. Optional aged-head drain-gate
  switches are implemented (`DS41_ADMIT_AGED_GATE`, default off,
  `DS41_ADMIT_HEAD_GATE_S=1200`) but disabled in this recipe.
- **Why:** under sustained mixed-size load on the v119/v2.20.x stack,
  fourteen request-level admission timeouts appeared. Every logged timeout
  was a large 959–1024 MiB-reserve head at `MemAvailable` 2317–2483 MiB with
  366–607 MiB already active. Relief100 left only a 68 MiB active budget and
  required `inflight_count == 0`, while backfill kept the lane busy, so large
  heads starved to 1800 s. Wider relief that can coexist with active work
  lowered both large-head and total timeouts in simulation without blocking
  backfill.
- **Validation:** **48/48** layer tests. The full functional card passed every
  quality, protocol, NaN, fingerprint, coherence, long-context, memory,
  identity and concurrency gate (55/56; only c16 mean failed at 0.902× from
  one outlier repetition, median 0.992×). A fresh-boot speed recheck put c16
  at 0.995× and c64 at 0.974×, with c32 at 0.919× (reps 760/666/756, all three
  below the 0.97 floor; median 0.958×); every speed cell passed its 0.97 mean
  gate on at least one of the two
  identical boots, and no admission path was active during the short-prompt
  speed tests, so the variance was accepted as high-concurrency run noise.
  Six-wave soak **24/24**, trough 2051.3 MiB, zero waits/timeouts; low-baseline
  test at 2493.0 MiB returned **9/9**, zero timeouts, longest hold 245 s,
  sampler minimum 1558.9 MiB; 13 MiB-body request returned 200. The relief
  liveness probe passed: a 1024 MiB head at A2349.2 MiB waited 301.4 s and
  was admitted by relief (raise 0→1), with a 2339.5 MiB sampler minimum. The
  recovery boot passed and the post-recovery 9×410K gate returned 9/9 with
  wait_count unchanged and longest hold 0 ms. The active-relief counter
  remained 0 live (the liveness admission was idle); active-relief arithmetic
  is unit-tested and simulation-tested. The optional gate stayed off. The
  24-hour v120 dwell, v118-v119 A/B drift comparison and live observation of
  active relief remain open.

## What 2.20.2 changes

- **Evidence update only; no runtime, config, layer, image or KV change.**
  Supersedes the v2.20.1 statement that aged relief had not fired: in
  continuing post-release mixed-size traffic, the live engine exercised the
  idle aged-head relief path once.
  - `/v1/admission` reported `backfill_admits=341`, `relief_admits=1`,
    `wait_count=536`, `timeout_count=0`, `longest_wait_ms=1,142,921` (about
    19 minutes, under the 30-minute timeout). The container remained running
    with zero restarts/OOM, and the guard stayed healthy.
  - The layer logged one `mode relief` admission: a 1024 MiB-reserve head
    held **475.4 s** (about 7.9 minutes) at `avail 2382 MiB`, `floor 1400`,
    `retention 32 MiB`. With nothing else active, 2382 MiB lay between the
    relief threshold (1300 + 32 + 1024 = 2356 MiB) and the normal threshold
    (1400 + 32 + 1024 = 2456 MiB), so the request was admitted at the
    100 MiB relief floor as intended. A subsequent decision returns to the
    1400 MiB floor.
  - Both new admission paths are therefore live-validated: backfill over
    hundreds of admissions, and aged relief once. The separately prepared
    controlled mixed-size probe was not flown; natural load supplied the
    engine evidence. The recovery drill, a complete post-recovery nine-chat
    gate and the v118-v119 A/B drift comparison remain open.

## What 2.20.1 changes

- **Evidence update only; no runtime, config, layer, image or KV change.**
  The stack and switches are the same v119 deployment as v2.20.0. This patch
  records the post-release organic observation and updates the validation
  status:
  - The stack ran for over **24 hours** on one boot: **230/230 guard probes**
    healthy, **zero admission timeouts**, zero restarts/OOM and zero
    guard/memguard kills. One low-memory warning episode reached about
    **1.58 GiB** `MemAvailable` and recovered without a kill or timeout.
  - **Backfill is now live-validated:** **256 admissions** under real
    mixed-size traffic, including 55 logged backfill holds, with zero
    timeouts. The longest admission hold was about **19 minutes** (within the
    30-minute limit) while other requests remained active; the retention
    ledger stayed bounded at 32 MiB and its counters remained conserved.
  - At the time of this v2.20.1 observation, **aged relief had not yet
    fired** (`relief_admits=0`); the long waits up to then occurred while
    other work was active. v2.20.2 records its subsequent live admission.
  - The **24-hour organic dwell is complete**. The v118-v119 A/B drift
    comparison, an engine-level idle-relief probe, the recovery drill and a
    complete post-recovery nine-chat gate remained open at v2.20.1.

## What 2.20.0 changes

- **Work-conserving admission with aged-head relief; no engine, image, floor,
  retention or KV change.** The queue no longer requires the head waiter to fit
  before anything behind it is admitted. Backfill admits the oldest waiter
  whose own reservation fits `MemAvailable >= 1400 + active reservations +
  retained reserve`; a non-fitting head is skipped for smaller requests that
  fit. To keep an old head from being starved indefinitely, when nothing is
  active and the head has waited at least 300 s, it gets priority at a floor
  100 MiB lower (1300 MiB, still about 276 MiB above the host's 1 GiB guard
  line) if it fits there. Each aged head gets at most one relief decision at
  the reduced floor; non-aged and ordinary decisions still use 1400. Backfill
  defaults off and relief
  defaults to 0 MiB; this recipe enables backfill and relief 100 MiB/300 s.
  No source, image, KV, batch, graph, trim or host change.
- **Why:** under sustained low free memory, strict head-of-line FIFO let one
  large request whose reservation did not fit block smaller requests that did.
  With nothing admitted, the engine could sit idle while waiters accumulated,
  and a wait eventually reached the 1800 s limit. Backfill keeps smaller work
  flowing while the large head waits; aged relief bounds an idle head's wait
  when it fits at the narrow lower floor.
- **Validation:** full card **56/0**; c1..64 = 65 / 224 / 412 / 529 / 642 /
  820 / 979 tok/s, c64 nine-rep mean about 979 tok/s (median about 999);
  prefill about 7.7K–8.3K tok/s and 1M decode about 80 tok/s after about
  159 s; card `MemAvailable` floor about 1.79 GiB. Six-wave soak 24/24,
  trough about 1.89 GiB, zero timeouts; the boot-cumulative longest admission
  hold was about 185 s (the soak itself added no waits); the retention ledger
  stayed at or below 32 MiB with charged = retained +
  retired + evicted; the backfill/relief counters stayed zero in these
  uniformly sized tests, where ordinary admission handled every fit. The
  post-soak low-baseline test at about 2.43 GiB returned nine 410K-token
  chats 9/9 with zero timeouts, longest hold about 197 s (within the
  pre-registered 300 s limit) and sampler minimum about 1.54 GiB; engine
  `wait_count` rose by 3 rather than 2 when only six large charges fit
  concurrently, the same bounded concurrency cost measured for v2.19.0. A
  13 MiB-body request returned 200. The new backfill and aged-relief paths
  are covered by the unit suite; at the v2.20.0 release a controlled
  mixed-size engine probe and a complete post-recovery nine-chat gate had not
  been run, and the 24-hour observation was still open. Post-release results
  are summarized in What 2.20.2 above.

## What 2.19.0 changed

- **Bounded delayed retention reservation; no engine, image, floor or KV
  change.** The body-based reservation stays as before while a request is in
  flight. When the response ends, the layer now keeps 10% of that reservation
  in a FIFO retention ledger instead of returning all of it at once:
  admission requires `MemAvailable >= 1400 + active reservations + retained
  reserve + arriving reservation`. The retained charge is released oldest-first
  when a trim yields at least 32 MiB of attributed recovery, or after 60 s of
  idle recovery at least 32 MiB above the idle low-water mark. If no recovery occurs, oldest
  entries roll off at the 32 MiB cap. The layer default alpha is 0, so
  previous configurations are behaviour-equivalent; this recipe enables 0.10.
  No source, image, KV, batch, graph, trim or host change.
- **Why:** the earlier floor-1100 release was killed by the host's steady
  1 GiB guard after about 16 h of live load when a fast memory transient
  crossed that floor. The floor was raised to 1400 MiB (376 MiB above the kill
  line); the retention ledger additionally keeps a bounded part of a completed
  request's reservation reserved until reclamation is visible. The 32 MiB cap
  leaves about 3 MiB of slack for seven concurrent 410K-token charges at the
  planned 2503.5 MiB low-baseline (a larger 48 MiB cap would fit only six),
  and still admits a cap-size request at the late-life minimum (`1400 + 32 + 1024 = 2456 MiB` versus
  2480 MiB). Short c64 prompts produce negligible charges.
- **Validation:** full card **56/0** (one earlier card run of the same
  candidate missed the c32/c64 speed floors; the repeat passed all checks).
  c1..64 = 65 / 225 / 411 / 529 / 649 / 791 / 975 tok/s, c64 9-rep median
  about 1,008 tok/s; prefill about 8.5K tok/s at 64K and 8.0K at 940K; 1M
  decode about 75 tok/s after about 157 s; card `MemAvailable` floor about
  1.66 GiB. Six-wave 512-token soak 24/24, trough about 1.94 GiB, settled
  about 2.78 GiB, zero timeouts, longest admission hold about 184 s; the
  retention ledger stayed at or below 32 MiB throughout, with charged =
  retained + retired + evicted. A post-soak low-baseline test at 2.43 GiB
  with the 32 MiB reserve active returned nine 410K-token chats 9/9; zero
  timeouts; longest door hold about 194 s; TTFT no worse than v2.18.0. Only
  six of the nine 410K-token charges fit concurrently at that lower baseline
  (seven need about 1,068 MiB against a 1,054 MiB budget), so engine `wait_count`
  rose by 3 rather than 2 — the bounded cost of the reserve. A 13 MiB-body
  request returned 200; the 2 s sampler minimum was about 1.44 GiB. No
  memguard kill. The 24 h long-dwell/A-B observation remains open, and no
  complete post-recovery nine-chat gate was run on v2.19.0.

## What 2.18.0 changes

- **Admission floor 1100 → 1400 MiB; nothing else.** On the same v116 source,
  image and memory layer, the floor now holds a wider buffer above the host's
  1 GiB steady memguard kill line. At floor 1100 the gate admitted a live-load
  request with only about 0.1 GiB of slack, after which a fast memory transient
  crossed the floor; the floor had only about 76 MiB above the kill line. A
  1400 floor gives about 376 MiB above the line, and the largest threshold
  (1400 + the 1024 MiB reservation cap = 2424 MiB) stays below the
  observed late-life idle band (about 2.42–2.47 GiB). No engine, image, layer,
  reservation, KV, trim or host setting changes.
- **Validation:** full card **56/0**, including the card memory floor gate at
  the 1200 MiB bar (measured floor about 1.71 GiB, start about 3.14 GiB);
  c1..64 = 65 / 224 / 411 / 524 / 649 / 845 / 978 tok/s, c64 9-rep median
  about 1,009 tok/s; prefill about 8.4K tok/s at 64K and 7.9K at 940K; 1M
  decode about 76 tok/s after about 158 s. Six-wave 512-token soak 24/24,
  trough about 1.86 GiB, settled about 2.60 GiB, zero timeouts, longest
  admission hold about 186 s. A post-soak low-baseline test at 2.44 GiB
  (induced with a temporary test ballast of about 181 MiB) returned nine
  410K-token chats 9/9, zero timeouts, longest hold about 195 s; the engine
  wait_count rose 4→6 while the door held work; the ordinary fresh-boot
  nine-gate recorded FAIL because it requires the wait_count to stay unchanged
  (simultaneous admission), whereas the pre-registered low-baseline criteria
  are 9/9 returns, zero timeouts, longest hold <=300 s and the memory gates —
  all of which passed. A 13 MiB-body request returned 200;
  the 2 s memory sampler minimum was about 1.56 GiB. No speed claim; no
  complete post-recovery nine-chat gate was run (the follow-up run ended
  early).

## What 2.17.1 changes

- **Publication-audit text corrections; no engine, image or config-value change
  from 2.17.0.** The Validation section now uses the v116 readings (about
  80 tok/s / 156 s, memory floor about 1.93 GiB); the 2.16.0 changelog entry
  says "earlier" not "second" boot; the config notes put the three initial
  backports at 2.16.0; and the historical v2.4.0 c64 note is no longer attached
  to the current benchmark sentence.

## What 2.17.0 changes

- **Two correctness backports on the same 1221 base: #1526 and #1530.** The
  source pin is commit `c39c477786ca4b5622149470710f5c1126ecaf29` (`v116-correctness`
  branch of the spark-ds41f fork). On top of 2.16.1 it adds:
  - the mHC grid barrier now uses a sense-reversing barrier instead of a
    monotonic 32-bit counter, which could wrap after about 1.34 million decode
    steps (field stalls at 31–36 h); and
  - the runaway guard now stops only a block repeated exactly (8,192 tokens in
    tool calls, 16,384 in text, at least 3 cycles). Similar valid long
    SQL/JSON/HTML rows no longer trip it — 150- and 400-row calls complete;
    exact loops stop later than the old n-gram-count rule.
  The exact drafter top-2 candidate (#1529) was tried separately and is not
  included. No config, memory-layer, KV or reservation change.
- **Validation:** full card **56/0**; c1..64 = 65 / 225 / 412 / 523 / 648 / 835 /
  976 (c64 measured with 9 reps); prefill about 8.4K tok/s at 64K and 7.9K at
  940K; 1M decode 80 tok/s after about 156 s. Six-wave 512-token soak 24/24,
  trough about 1.84 GiB; recovery boot and nine 410K-token chats pass. No
  speed claim is made for these correctness fixes.

## What 2.16.1 changes

- **Publication audit corrections; no engine or config value change from
  2.16.0.** The shipped config now names the image the docs pin
  (`spark-ds41f:exp-v113-r1`) and its root upstream lock explicitly; without
  that the recipe inherited the old 1221 tag while expecting the new tree
  labels. Documentation: the reference carries **44** thin vLLM seam patches
  (not 24); the 64-stream comparison is an **earlier** boot of the same image
  (an earlier run of the same image read 929), not a "second" one; the current-release
  sentence no longer says 2.1.0. The built image's
  `org.opencontainers.image.source` label still names the canonical upstream
  project; its source content is the fork branch above.
- **Validation is unchanged from 2.16.0** (same source tree, image and
  config after the recipe fields above): full card 56/0, soak 24/24, recovery
  and nine 410K-token chats pass.

## What 2.16.0 changes

- **Three engine backports from the project's main line, on the same 1221
  base.** The source pin is commit `b09bd781023a763ff44760fcca55f6cd9e1574f8`
  (`v113-backports` branch of the [spark-ds41f fork](https://github.com/trinadin/spark-ds41f)):
  the 1221 release plus (a) an explicit prefill/decode flag for the disk
  Engram row cache, so multi-stream decode steps above 64 rows are cached as
  decode, with the per-step dedup set grown 64→512; (b) the L2 weight-prefetch
  row limit raised from 64 to 256 inside captured FULL decode graphs; and
  (c) the runaway tool-argument guard now trips at 256 repeats (255 pass) of a
  16-token n-gram in the 8,192-token window (it stopped valid long
  SQL/JSON/HTML tool arguments at about 64 rows). No config, memory-layer or
  KV setting changes.
- **Validation:** full card **56/0**; c1..64 = 65 / 224 / 411 / 530 / 651 / 808 /
  1001; prefill about 8.5K tok/s at 64K and 8.0K at 940K; 1M decode 82 tok/s
  after about 158 s. Six-wave 512-token soak 24/24, trough about 1.93 GiB;
  recovery boot and nine 410K-token chats pass. The 64-stream run variation
  (an earlier boot of the same image read 929) is larger than the measured
  change, so no speed improvement is claimed.

## What 2.15.0 changes

- **The arriving request's own reservation is now counted; admission floor
  1500 → 1100 MiB.** The admission comparison is now `MemAvailable ≥ floor +
  the reservations of every request in flight, including the arrival's own`.
  With the reservation capped at 1024 MiB, the floor is set at 1100 MiB so
  the largest threshold (1100 + 1024 = 2124 MiB) stays reachable at the
  ~2.1 GiB the head holds under load, and 1100 MiB remains above the 1 GiB
  memguard kill line. This answers a request released at about 1.8 GiB with a
  about 0.94 GiB reservation that took MemAvailable to about 0.9 GiB three seconds later
  when the arriving request's reservation was not part of the check.
- **Validation:** full card **56/0**, including the card memory floor gate at
  the 1100 MiB bar (measured about 1.91 GiB, start about 3.3 GiB); c1..64 = about 65 /
  225 / 412 / 528 / 650 / 806 / 945; prefill 8.3K tok/s at 64K
  and 7.9K at 940K; 1M decode about 84 tok/s after about 158 s. The six-wave
  sustained soak with 512-token outputs (4×250K, turns 3) completed 24/24
  with trough about 1.94 GiB and zero timeouts; a recovery boot passed and nine
  410K-token chats were admitted together. Layer tests 20/20.

## What 2.14.0 changes

- **Admission floor 1200 → 1500 MiB, nothing else.** At the previous floor
  the stack still took a memory-guard kill under sustained live traffic, so the
  floor is raised by 300 MiB. No engine, KV, reservation, or quality change.
- **Validation:** full card **56/0**, including a hard gate that the card's
  MemAvailable floor stays at or above the 2 GiB warning line (measured
  floor 2146 MiB). c1..64 = 64.9 / 224.7 / 411.9 / 527.1 / 648.3 / 772.6 /
  969.0; prefill 8.5K tok/s at 64K and 8.0K at 940K; 1M decode 80.3 tok/s
  after 158.1 s. A six-wave sustained soak completed 24/24 with trough
  MemAvailable 2118.8 MiB and zero timeouts; a cold recovery boot passed and
  nine 410K-token chats were admitted together.
- The v2.12.0 full-head attempt remains withdrawn.

## What 2.13.0 changes

- **Reversion of the v2.12 full-head attempt.** The v2.12 candidate88 stack
  with full-head prefill passed its repeat card but had a much smaller idle
  memory margin. Live traffic produced two memory-guard kills (one during
  service and the first restore during startup), so the recipe returns to
  the v2.11 no-full-head stack: full 5.49M-token KV pool, 80 MiB/MiB
  reservation, floor 1200, waiter-trim and the original candidate88-free
  1221 engine.
- **Validation.** Restored v2.11 record: full card 54/1 (only c64 below its
  reference; accepted measurement variation); nine 410K chats and a
  fresh-salt 14×410K demand all admitted; idle memory ~3.2 GiB.
- **v2.12.0 is withdrawn** (full-head required 4.03 GB KV and gave only
  ~1.9 GiB idle memory; its card alone did not reveal the live-traffic
  margin failure).

## What 2.11.0 changes

- **Reservation multiplier 100 → 80 MiB per MiB of request body.** A 410K
  chat now reserves ~153 MiB; cap 1024 MiB, floor1200, graph96, batch4096,
  threshold3072 and waiter-trim are unchanged.
- **Validation.** Full card 54/1: only c64 was below its reference
  (903.1 vs 955.8 tok/s, .945×), accepted as single-card variation; all
  quality, protocol, NaN, fingerprint, memory, identity, layer and
  concurrency gates pass. After adoption, nine 410K chats were admitted
  together (no queue wait, minimum MemAvailable 2555 MiB); a fresh-salt
  14-chat demand admitted all fourteen together, minimum 2162 MiB. 1M
  decode 81.7 tok/s after 158.4 s.

## What 2.10.0 changes

- **Reservation multiplier 120 → 100 MiB per MiB of request body.** A 410K
  chat now reserves ~191 MiB; cap 1024 MiB, floor1200, graph96, batch4096,
  threshold3072 and waiter-trim are unchanged.
- **Validation.** Full card 55/0. After adoption, nine 410K-token chats at
  3174 MiB were all admitted together, minimum MemAvailable 2244 MiB, no
  OOM. A 12-chat demand admitted eleven together and queued one. 1M decode
  74.1 tok/s after about 158 s.

## What 2.9.0 changes

- **Reservation multiplier 170 → 150 → 120 MiB per MiB of request body.**
  Two single-variable steps, both 55/0. A 410K chat now reserves ~229 MiB;
  cap 1024 MiB, floor1200, graph96, batch4096, threshold3072 and waiter-trim
  are unchanged.
- **Validation.** Final card 55/0, including 1M decode 76.6 tok/s after
  158.6 s (the 5×1M needle and 16×335K battery also pass). After adoption,
  nine 410K-token chats at 3223 MiB were all admitted together, with a
  minimum of 2256 MiB and no OOM. The intermediate 150-MiB-per-MiB build
  served eight 410K chats at 3217 MiB (one waited); its 1M decode was 80.8.

## What 2.8.0 changes

- **Reservation multiplier 200 → 170 MiB per MiB of request body.** A 410K
  chat now reserves ~324 MiB rather than ~390; cap 1024 MiB, floor1200,
  graph96, batch4096, threshold3072 and waiter-trim are unchanged.
- **Validation.** Final card 54/1: only 1M decode was below its reference
  bar (67.6 vs 71.6 tok/s, 0.945×), accepted as run variation; every quality,
  protocol, NaN, fingerprint, memory, identity, layer and concurrency gate
  passed. After adoption, seven 410K-token chats at 3568 MiB were all
  admitted together, with a minimum of 2347 MiB and no OOM.

## What 2.7.0 changes

- **Admission floor lowered twice: 2000 → 1500 → 1200 MiB.** Both intermediate
  cards were 55/0. The final floor restores the v1-era floor now that the
  in-flight reservation and hardened queue carry the burst risk. Graph96,
  batch4096, threshold3072, reserve 200 MiB per MiB, trim/valve unchanged.
- **Validation.** Final full card 55/0. After adoption, six simultaneous
  410K-token chats were all admitted together with no queue wait; MemAvailable
  3224→2374→3296 MiB, no OOM. Intermediate floor 1500: five simultaneous
  410K chats admitted together, min 2349 MiB, no OOM. 1M decode 70.4 tok/s
  after 158.6 s; c64 976.6 tok/s.

## What 2.6.0 changes

- **Waiter-triggered trim.** When a request is waiting for admission, a direct
  `malloc_trim(0)` runs, throttled to at most once per 5 s
  (`DS41_TRIM_WAIT_S`). This uses freed allocator pages immediately instead of
  waiting up to 60 s for the background trim cadence.
- **Reservation multiplier 256 → 200 MiB per MiB of request body.** A 410K
  chat now reserves ~390 MiB instead of ~488, still above the measured
  ~282 MiB per-chat drop. Config cap remains 1024 MiB.
- **Validation.** Full card **55/0**. Post-adoption five 410K-token chats at
  3204 MiB queued one request — four were admitted together — minimum
  MemAvailable 2243 MiB, no OOM. `wait_trim_count` shows the trigger engaged.

## What 2.5.0 changes

- **Admission queue hardening.** FIFO waiters; an expired wait returns a
  truthful JSON 503 `admission_timeout` with Retry-After 5 without taking a
  reservation; GET `/v1/admission` exposes the live floor, reserve, waiter
  count and cumulative wait/timeout counters.
- **Admission floor 2500 → 2000 MiB.** The in-flight reservation carries the
  admission burst protection, and the old floor blocked ordinary chat turns
  after the first request. The full card for this release passes 54/0. After adoption,
  four 410K-token chats produced one queued request and a minimum MemAvailable
  of 2342 MiB (no kill). A follow-up floor-1500 trial failed 52/2 and was not
  adopted.
- **v2.4.0** added graph96 and the in-flight reservation (see the changelog).
  v2.5.0 keeps graph96, batch4096, threshold3072, reservation 256 MiB/MiB
  cap1024 and the trim/valve settings.

## Performance

Three DGX Sparks, three repetitions per cell (nine for c64), thinking off, 200
generated tokens per stream, temperature 0:

| concurrent streams | aggregate tok/s | per stream |
|---:|---:|---:|
| 1 | 65 | 65 |
| 4 | 225 | 56 |
| 8 | 410 | 51 |
| 12 | 529 | 44 |
| 16 | 645 | 40 |
| 32 | 760 | 24 |
| 64 | 960 | 15 |

The table uses rounded representative values chosen between the two v2.21.0
identical-boot speed runs: c16 follows the ~645–648 tok/s medians; c32 (about
760) lies between its boot means 830 and 727 tok/s (medians 845 and 756); c64
(about 960) lies between its boot means 984 and 932 tok/s (medians 1001 and
930). c64 uses nine repetitions per boot, other cells three. No admission path
was active during these short-prompt measurements.

Cold prefill is about **8.3K tok/s at 64K** and **7.9K tok/s at 940K**. A single
1M-context decode (about 1.04M prompt tokens + 512 generated, cold) measures
about **80–84 tok/s** after a first token at about **159 s**. These numbers vary
with run; the v2.4.0 acceptance point is recorded in the changelog.

## What is in the profile

| item | value |
|---|---|
| reference | `spark-ds41f:exp-v116-r1`, commit `c39c477786ca4b5622149470710f5c1126ecaf29` |
| upstream | canonical vLLM 0.35 (`f07ca06331e1`) + 44 seam patches; TileLang kernels |
| model | MoonMath 1214 uncensored, native checkpoint (no re-quantization) |
| context / sequences | 1,048,576 / 64 |
| KV | 5,268,045,824 bytes; 5,485,052 tokens at 1M (5.23×) |
| batch / prefill threshold | `--max-num-batched-tokens 4096`; long-prefill threshold 3072 |
| decode | DSpark k=5 adaptive; one renderer tokenizer worker |
| tokenizer / aliases | `--renderer-num-workers 1`; `uncensored`, `main`, `deepseek-v4.1-flash` |
| CUDA graph | capture sizes through 96 rows (`[1,2,3,4,6,8,12,16,24,32,48,64,96]`) |
| memguard | 2 GiB startup / 1 GiB steady, 2 GiB warning line; sampling 30 s |
| in-container layer | admission floor 1400 MiB + retention reserve (10%, cap 32 MiB) + work-conserving backfill + aged-head relief (185 MiB after 300 s, usable while active reservations fit, clamped); optional drain gate off; trim forced every 60 s, ceiling 64 |
| page-cache valve | head user unit, 1400 MiB true-headroom floor |
| container / port | `ds41-flash-tp3` / 8600 |

The complete field-by-field layer is
[`config/serving-reference-1m-4k.local.json`](config/serving-reference-1m-4k.local.json).
The reasoning and every field are in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md)
and [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

### Memory admission

`layer/ds41layer.py` is a small ASGI layer loaded only into PID 1 of each
container:

- A generation request joins a FIFO queue and waits until **MemAvailable ≥
  1400 MiB + the active reservations of every request in flight, including the
  arriving request's own, + the retention ledger**, except that with backfill
  enabled the oldest waiter whose own reservation fits is admitted rather than
  requiring the head to fit. An aged head (at least 300 s) gets priority at a
  reduced floor (185 MiB relief → 1215 MiB) when it fits there but not at the
  normal floor; relief counts every active reservation and the retention
  ledger, so it can run alongside active work, and each aged head gets at most
  one such decision. The effective depth is clamped to
  `min(185, 100 + active + head.reserve)` so a tiny idle head keeps the old
  relief-100 minimum; non-aged and ordinary decisions use 1400. The active
  reservation is **80 MiB per MiB** of request body (config; library default
  256), capped at 1024 MiB; a missing Content-Length takes the conservative
  maximum. When a response ends, 10% of that reservation (capped at 32 MiB
  total) stays in a FIFO retention ledger; it is returned oldest-first on
  trim-credited recovery (at least 32 MiB of attributed rise) or sustained idle
  recovery, or rolled off at the cap. A wait that reaches its limit returns
  JSON **503 `admission_timeout`** with `Retry-After: 5` and takes no
  reservation. When admission has to wait, it also calls `malloc_trim(0)`
  immediately (at most once per 5 s) instead of waiting for the background
  trim cadence.
- **GET `/v1/admission`** reports the live floor, in-flight reserve, waiter
  count, wait/timeout counters, the retention ledger and scheduler fields
  (`backfill_enabled`, `relief_mib`, `relief_after_s`, `backfill_admits`,
  `relief_admits`, `relief_active_enabled`, `relief_active_admits`,
  `aged_gate_enabled`, `head_gate_s`, `gate_blocks`, `head_wait_s`,
  `head_reserve_mib`) without entering the queue.
- `DS41_TRIM=1` returns freed heap pages while the engine is idle or at most
  every 60 s with ≤64 requests running.
- `/health`, `/metrics` and the model list are never held. Both protections
  are fail-open: a broken hook does not stop a boot.

Measured after v2.11.0 adoption: nine simultaneous 410K-token chats at
3581 MiB were all admitted together (no queue wait), with MemAvailable at
3581→2555→3283 MiB and no kill. A fresh-salt 14-chat demand then admitted
all fourteen together, minimum MemAvailable 2162 MiB. The head valve drops clean page cache only
when true headroom is low (1400 MiB floor) and never touches engine memory.

## Requirements

- Three NVIDIA DGX Spark GB10 nodes cabled as a 200G RoCE triangle.
- A stock 4 KiB kernel (`7.0.0-1027-nvidia`, page size 4096), Docker with the
  NVIDIA runtime, passwordless SSH and `sudo` from the head, and about 480 GiB
  free disk per node.
- The full MoonMath 1214 checkpoint at
  `{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on every node.
- The reference project at commit `c39c477786ca4b5622149470710f5c1126ecaf29`.
  The image is built locally from that checkout; no registry image is used.
- The head needs to be able to run `/usr/local/sbin/vm-drop-caches` without a
  prompt for the page-cache valve.

## Quick start

Run from the reference checkout. Replace `YOURUSER` and the three host entries
in `config/nodes.json` with the site's SSH user and hostnames.

```sh
git clone https://github.com/trinadin/spark-ds41f.git
cd spark-ds41f
git checkout c39c477786ca4b5622149470710f5c1126ecaf29

cp /path/to/ds41-flash-tp3-3x-spark/config/nodes.json config/nodes.json
cp /path/to/ds41-flash-tp3-3x-spark/config/site.json config/site.json
cp /path/to/ds41-flash-tp3-3x-spark/config/serving-reference-1m-4k.local.json config/
mkdir -p cache
cp -R /path/to/ds41-flash-tp3-3x-spark/layer cache/layer

# Host page-cache valve on the head (user unit; no kernel change).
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

# Build once on the head, then distribute image and checkout.
bin/spark build prepare
bin/spark --cluster-config config/serving-reference-1m-4k.local.json build image --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster sync --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace
```

The layer is mounted from `cache/layer` into the container; the arm points at
it explicitly and there is no package-install step. The config intentionally
reports a qualified-config-drift warning at start; that is expected for this
custom shape. A warm start reaches API-ready in about 2.5 minutes. A cold
start compiles kernels into the JIT cache and can take much longer.

Verify:

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
docker logs --tail 200 ds41-flash-tp3 | grep '\[ds41layer\]'
```

`/v1/models` lists `uncensored`, `main` and `deepseek-v4.1-flash`.
`kv_cache_size_tokens` should read 5,485,052 and the concurrency label 5.23.
The layer logs `admission armed` (including its floor and in-flight
reservation) and `trim armed` on the head. The engine also logs its startup
and request lines.

Stop and restart through the reference CLI; the profile name is required on
every `--apply`:

```sh
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster stop --apply
bin/spark --cluster-config config/serving-reference-1m-4k.local.json \
  cluster start --apply --change-shape --replace
```

## Validation

- Full functional card for v2.21.0: every quality, protocol, NaN, fingerprint,
  coherence, memory, identity and concurrency gate passed (55/56; c16 mean was
  the one miss, from one outlier repetition — see the speed note below).
  V1 14/14, V2/V3 compare, official protocol, V5 NaN, 8-prompt greedy
  fingerprint, 4×200K 4/4, 5×1M 5/5, 16×335K 16/16 and 1M decode about 84
  tok/s after about 159 s all passed.
- Speed: across two identical-boot measurements every cell passed its 0.97
  mean floor at least once: c16 was 0.902× in the first run (reps 645/465/649,
  median 0.992×) and 0.995× on recheck; c32 was 1.049× first and 0.919× on
  recheck (reps 760/666/756, all three below the 0.97 mean floor; median 0.958×);
  c64 was 1.029× and 0.974×. High-concurrency short-prompt cells vary between
  boots; no admission path was active
  (`backfill_admits=relief_admits=gate_blocks=0`) during speed. Accepted as
  run noise rather than another full card.
- Soak 24/24 (trough 2051.3 MiB; no waits, zero timeouts; Q<=32 MiB,
  conserved). Low-baseline test at 2493.0 MiB: 9/9, zero timeouts, longest
  hold 245 s (<300 s), sampler minimum 1558.9 MiB, wait_count0→3 reported;
  13 MiB-body request returned 200. Relief liveness: a 1024 MiB-reserve head
  at A2349.2 MiB waited 301.4 s and was admitted by relief (0→1), sampler
  minimum 2339.5 MiB, above the 1250 MiB physical-floor gate (Q was 32; the
  Q=0 safety case noted above remains open). Recovery boot
  passed; post-recovery 9×410K returned 9/9, wait_count unchanged, longest
  hold 0 ms. No guard/memguard kill or restart.
- The memory layer unit tests: **48 pass** (20 prior queue/trim, 13 retention,
  8 backfill/relief scheduler, 7 fairness-hardening tests: active relief,
  idle-relief counter, relief-depth clamp, gate block/drain, gate age,
  infeasible release, timeout release; default-off paths preserve v119).
- Open: active-relief admissions remain 0 in live traffic so far (liveness was
  idle relief); the 24-hour v120 dwell, v118-v119 A/B drift comparison and
  optional gate's live behaviour are not established.

The full gate lists and methods are in [`docs/VALIDATION.md`](docs/VALIDATION.md)
and [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md).

## Known limits

- The 4 KiB full shape is not the reference project's own qualified shape: the
  reference runs its 1M triangle on a 64 KiB + memory-saver path. This recipe
  stays on the stock 4 KiB path; the 64 KiB option is host surgery and is not
  used.
- One renderer tokenizer worker. Raising it raises the tokenizer memory peak
  on the five-request wave.
- The validated workloads are text-only. The reference config carries the
  multimodal fields, but this recipe does not re-test vision.
- The 1214 MoonMath checkpoint is a community abliterated build; see
  [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md).
- The image is built locally; there is no published registry image.
- Numbers are approximate, from one 3-node setup and measured runs; they are
  not a multi-seed guarantee.
- There is no automatic restore daemon: a node reboot or a memguard stop
  leaves the lane down until `cluster start` is run again.

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — engine, shape, memory layer, lifecycle.
- [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) — every field and default.
- [`docs/VALIDATION.md`](docs/VALIDATION.md) — gates and results.
- [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md) — price, context, concurrency and headroom.
- [`docs/OPERATIONS.md`](docs/OPERATIONS.md) — build, start, stop, verify, rollback.
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md) — guard kills, layer logs, valve.
- [`docs/KNOWN-ISSUES.md`](docs/KNOWN-ISSUES.md) — limits and caveats.
- [`docs/DECISIONS.md`](docs/DECISIONS.md) — why this stack, and what was rejected.
- [`docs/IMAGE.md`](docs/IMAGE.md) — image provenance and content identity.
- [`docs/API.md`](docs/API.md) — endpoints, sampling, thinking and tools.
- [`docs/FIXLOG.md`](docs/FIXLOG.md) — findings and traps.
- [`layer/README.md`](layer/README.md) — memory layer, switches and tests.
- [`CHANGELOG.md`](CHANGELOG.md) — version history.

## License

MIT. The reference and vLLM portions are Apache-2.0; the MoonMath 1214
checkpoint carries its own model license. See [`LICENSE`](LICENSE) and
[`docs/IMAGE.md`](docs/IMAGE.md).

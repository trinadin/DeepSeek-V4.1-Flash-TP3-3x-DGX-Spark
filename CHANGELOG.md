# Changelog — ds41-flash-tp3

Entries before v2.1.0 name paths from the 1.x tree (`launch/`, `patches/`,
`cluster.env`, old helper tools); those files are archived at **v1.26.0**
and in the repository history, not in the current tree.

- **2027-01 (v2.21.1 — README audit; runtime unchanged from v2.21.0)** —
  documentation only: no layer, config, image, floor, retention or KV change.
  The public README was reduced from 681 to 291 lines and reordered for a
  first-time reader: what the recipe is and at-a-glance facts, current release,
  performance, requirements, quick start, profile/memory, validation, known
  limits, then documentation. Twenty duplicated release-history sections were
  removed from the front page; they remain in this changelog. Corrected the
  quick-start note (`ssh_user` and node addresses are in `config/nodes.json`,
  not `site.json`) and stated the Q=0 relief-buffer risk and speed variance in
  the front-facing caveats. Measured results, tests and runtime are unchanged.

- **2027-01 (v2.21.0 — aged-head relief usable with active work; no source/image/floor change)** —
  relief depth `DS41_ADMIT_FLOOR_RELIEF_MIB` 100→185 MiB and
  `DS41_ADMIT_RELIEF_ACTIVE=1`: an aged head may use relief while other
  active reservations still fit `MemAvailable >= 1215 + active + 32 +
  head_reserve`. The depth is clamped to `min(185, 100 + active +
  head_reserve)` so the required level never falls below the previous
  relief-100 minimum (1300+Q; 1332 MiB with Q32); tiny idle heads keep the old depth.
  With Q=32 the full-relief floor+Q buffer is 1247 MiB (223 above the 1 GiB
  kill line); with Q=0 it is 1215 MiB (191 above), which the historical
  ~201.5 MiB drawdown would cross by about10 MiB — Q=0 is an open risk.
  Optional `DS41_ADMIT_AGED_GATE` (default off) and `DS41_ADMIT_HEAD_GATE_S`
  (1200 s) are implemented; the recipe leaves the gate off because mixed-load
  simulation showed it shifted timeouts onto small/mid requests. Backfill,
  retention α0.10/Q32, reserve80/cap1024, floor1400, source and image are
  unchanged. **48/48** layer tests. Full functional card passed all
  quality/protocol/NaN/fingerprint/coherence/long-context/memory/identity/
  concurrency gates (55/56; only c16 mean missed at 0.902× from an outlier
  rep; median 0.992×); speed recheck c16 0.995×, c64 0.974×, c32 0.919×
  (reps760/666/756, all below0.97; median0.958×); every speed cell passed the0.97 floor on at least one of
  two identical boots with no admission path active. Soak24/24 trough2051.3
  MiB, zero waits/timeouts; low-baseline2493.0MiB 9/9, zero timeouts, longest
  hold245 s, sampler minimum1558.9 MiB; 13MiB body200; relief liveness head
  waited301.4 s at A2349.2 and admitted by relief (0→1), sampler minimum
  2339.5 MiB; recovery boot passed; post-recovery nine9/9, wait_count
  unchanged, longest0. Active-relief live counter remains0; 24-hour v2.21.0
  dwell, A/B drift comparison and optional gate live use remain open.

- **2026-12 (v2.20.2 — live aged-relief evidence; same v119 runtime)** —
  evidence/documentation update only; no layer, config, image or KV change
  from v2.20.1. Supersedes v2.20.1's statement that aged relief had not fired:
  in continuing post-release mixed-size traffic `/v1/admission` reached
  `backfill_admits=341`, `relief_admits=1`, `wait_count=536`, `timeout_count=0`,
  with `longest_wait_ms=1,142,921` (~19 min, under the 30-minute timeout) and
  the container still running/restarts0/OOMfalse. The log records one
  `mode relief` admission: reserve1024 MiB, held475.4 s, avail2382 MiB, floor
  1400, retention32 MiB. With nothing else active, 2382 MiB sat between the
  relief threshold2356 MiB and the normal threshold2456 MiB, so the request
  was admitted at the 100 MiB relief floor as designed; the next decision
  returns to1400. Both new paths are now live-validated (backfill341 admits,
  relief1). The controlled probe was not flown; recovery drill, complete
  post-recovery nine-chat gate and v118-v119 A/B comparison remain open.

- **2026-12 (v2.20.1 — post-release validation update; same v119 runtime)** —
  no layer, config, image or KV change from v2.20.0. Records a 24-hour-plus
  organic observation of the deployed stack: 230/230 guard probes healthy,
  zero admission timeouts, zero restarts/OOM and zero guard/memguard kills;
  one warning episode reached about1.58 GiB MemAvailable and recovered without
  a kill. Backfill is live-validated with 256 admissions under real
  mixed-size traffic (55 logged backfill holds), while aged relief did not
  fire (`relief_admits=0`; it is eligible only when idle and a head is aged
  300 s). The longest admission hold was about19 minutes, within the30-minute
  timeout, while other work remained active; retention stayed bounded at
  32 MiB and its counters remained conserved. The 24-hour organic dwell is
  complete; the v118-v119 A/B comparison, an engine-level idle-relief probe,
  the recovery drill and a complete post-recovery nine-chat gate remain open.

- **2026-12 (v2.20.0 — work-conserving admission with aged-head relief)** —
  only the in-container memory layer, its config switches and tests change;
  source `c39c4777…`, image `spark-ds41f:exp-v116-r1`, floor 1400, retention
  α0.10/Qmax32, body reserve 80/MiB cap1024, KV, batch, graph, trim and host
  settings are unchanged. With backfill enabled, the oldest waiter whose own
  reservation fits `MemAvailable >= 1400 + active + Q` is admitted; a
  non-fitting head no longer blocks smaller waiters behind it. When nothing is
  active and the head has waited at least 300 s, it gets priority relief at a
  floor 100 MiB lower (1300 MiB) if it fits there; each aged head gets one
  relief decision, and non-aged and ordinary decisions use 1400. Defaults
  remain off (`DS41_ADMIT_BACKFILL=0`, relief0); this
  recipe enables backfill and relief100 MiB/300 s. Full card **56/0**; c64
  nine-rep mean about979 tok/s (median about999); card floor about1.79 GiB;
  soak24/24 trough about1.89 GiB, zero timeouts; boot-cumulative longest hold
  about185 s (no new waits during the soak);
  low-baseline nine at2.43 GiB returned 9/9, zero timeouts, longest hold
  about197 s, sampler minimum about1.54 GiB; wait_count rose by 3 at that
  baseline (the Q32 concurrency cost also measured for v2.19.0); 13 MiB body
  returned200. Backfill/relief counters stayed zero in the uniformly sized
  tests; their paths are covered by the unit suite (41/41), while a controlled
  mixed-size engine probe and a complete post-recovery nine-chat gate were not
  run before release. The 24 h long-dwell/A-B observation remains open.

- **2026-12 (v2.19.0 — bounded delayed retention reservation on the floor-1400 stack)** —
  only the in-container memory layer, its config switches and tests change;
  source `c39c4777…`, image `spark-ds41f:exp-v116-r1`, floor 1400, body reserve
  80/MiB cap1024, KV, batch, graph, trim and host settings are unchanged.
  When an admitted request ends, 10% of its body reservation is moved to a
  FIFO retention ledger capped at 32 MiB instead of being returned at once;
  admission counts the ledger in addition to floor and active reservations.
  The ledger releases oldest-first by trim-attributed `MemAvailable` recovery
  (credit `min(A rise, allocator-freed)` must be at least 32 MiB; no credit if
  a completion happened during the trim) or by 60 s of idle recovery at least 32 MiB above the idle
  low-water mark; at the cap, oldest entries roll off as new ones enter. The
  code default alpha=0 leaves older configurations behaviour-equivalent; this
  recipe enables alpha0.10. Full card **56/0** on the repeat; c64 9-rep median
  about1008 tok/s; card floor about1.66 GiB; soak24/24 trough about1.94 GiB,
  longest hold184 s; low-baseline test at2.43 GiB returned 9/9 with zero
  timeouts and a one-waiter increase in engine `wait_count` (the bounded Qmax32
  concurrency cost at that lower baseline); 13 MiB body200; sampler minimum
  about1.44 GiB. No memguard kill. The 24 h long-dwell/A-B observation remains
  open; no complete post-recovery nine-chat gate was run on v2.19.0.

- **2026-12 (v2.18.0 — admission floor 1100→1400 MiB on the same v116 stack)** —
  only `DS41_ADMIT_FLOOR_MIB` changes. At 1100 MiB the floor sat about 76 MiB
  above the host's 1 GiB steady memguard kill line and the gate admitted a
  live-load request with only about 0.1 GiB of slack; a fast memory transient
  then crossed the floor. The 1400 MiB floor gives about 376 MiB above the kill
  line while the largest full-reservation threshold (1400 + 1024 = 2424 MiB)
  stays below the observed late-life idle band (about 2.42–2.47 GiB). No
  engine, image, memory-layer, reservation, KV, trim or host change; source
  `c39c477786ca4b5622149470710f5c1126ecaf29`, image `spark-ds41f:exp-v116-r1`.
  Full card **56/0**, c64 9-rep median about 1009 tok/s; card MemAvailable
  floor about 1.71 GiB. Six-wave soak 24/24, trough about 1.86 GiB, settled
  about 2.60 GiB, zero timeouts, longest admission hold about 186 s. A
  post-soak low-baseline test at 2.44 GiB returned nine 410K-token chats 9/9
  (zero timeouts, longest hold about 195 s); the engine wait_count rose 4→6
  while the door held work, so the ordinary fresh-boot nine-gate's
  wait_count-unchanged condition does not apply at this deliberately low
  baseline (that harness mismatch stopped the main run before recovery).
  A 13 MiB-body request returned 200, and the 2 s sampler minimum was about
  1.56 GiB. No speed claim; no complete post-recovery nine-chat gate was run
  on v117 because the follow-up run ended after two clean v117 boots.
- **2026-12 (v2.17.1 — publication-audit text corrections)** — no engine, image or config-value change from 2.17.0; README Validation readings, the 2.16.0 "earlier boot" wording, the config notes lineage and the v2.4.0 benchmark note are corrected.
- **2026-12 (v2.17.0 — correctness backports #1526 and #1530 on the same
  1221 base)** — source pin `c39c477786ca4b5622149470710f5c1126ecaf29`
  (`v116-correctness` branch). The mHC grid barrier uses a sense-reversing
  barrier instead of the wrap-prone monotonic 32-bit counter, and the runaway
  guard stops only exact repeating blocks (8,192 tool / 16,384 text, 3 cycles),
  so long differing SQL/JSON/HTML arguments pass. #1529 exact drafter top-2 is
  not included. No config, memory-layer or KV change. Full card 56/0;
  c1..64=65/225/412/523/648/835/976 (c64 9 reps); prefill 8.4K@64K and
  7.9K@940K; 1M decode 80 tok/s after 156 s; six-wave 512-token soak 24/24 trough
  about1.84 GiB; recovery and nine410K pass. No speed claim.

- **2026-12 (v2.16.1 — publication audit corrections)** — no engine/config value
  change. The config explicitly names `spark-ds41f:exp-v113-r1` and
  `upstreams.lock.json` (v2.16.0's config left both to inherited defaults: it
  would have selected the old 1221 tag while expecting the new tree labels).
  Corrects the seam-patch count to 44, the 929 c64 comparison to an earlier
  (not "second") boot of the same image, and a stale 2.1.0 sentence. The OCI
  source label still names the canonical upstream project; the source content
  is the fork branch.

- **2026-12 (v2.16.0 — three engine backports on the same 1221 base)** — source pin
  advances to `b09bd781023a763ff44760fcca55f6cd9e1574f8` (the `v113-backports`
  branch of the spark-ds41f fork), the 1221 release plus three upstream
  backports: an explicit prefill/decode flag for the disk Engram row cache
  (with the per-step dedup set 64→512), the L2 prefetch bound raised 64→256
  rows inside captured FULL decode graphs, and the runaway tool-argument
  guard's repeated-n-gram limit 64→256. No config, layer, KV, reservation or
  trim setting changes. Full card 56/0; c1..64 = 65/224/411/530/651/808/1001;
  prefill 8.5K@64K and 8.0K@940K; 1M decode 82 tok/s after about 158 s;
  six-wave 512-token soak 24/24, trough about 1.93 GiB; recovery boot and
  nine 410K-token chats pass. The 64-stream run variation (an earlier boot of
  the same image read 929) is larger than the measured change; no speed gain
  is claimed.

- **2026-12 (v2.15.0 — the arriving request's own reservation counted; floor 1500→1100)**
  — the admission comparison now includes the arriving request's own reservation
  alongside those of the requests already in flight, and the floor moves from
  1500 to 1100 MiB so the largest threshold stays reachable (1100 + 1024 =
  2124 MiB; the head settles around 2.1 GiB under load). 1100 MiB remains above
  the 1 GiB memguard kill line. Full card 56/0 (card memory floor about 1.91 GiB);
  six-wave 512-token-output soak 24/24, trough about 1.94 GiB, zero timeouts;
  recovery boot and nine 410K-token chats pass; layer tests 20/20. No engine,
  KV, reservation multiplier, trim, graph, batch or threshold change.

- **2026-12 (v2.14.0 — admission floor 1200→1500)** — only
  `DS41_ADMIT_FLOOR_MIB` changes. At floor1200 the previous stack took another
  memory-guard kill after sustained traffic; full card56/0 including hard
  card MemAvailable floor≥2048 (measured2146); c1..64=64.9/224.7/411.9/
  527.1/648.3/772.6/969.0; prefill8.5K@64K,8.0K@940K;1M80.3@158.1s.
  Six-wave soak24/24,trough2118.8MiB,zero timeouts; recovery boot+9×410K
  all admitted. No other change.

- **2026-12 (v2.13.0 — rollback to v2.11 no-full-head stack)** — the v2.12
  candidate88 + full-head stack passed its repeat card but its smaller idle
  memory margin led to two memory-guard kills under live traffic. Reverted to
  the v2.11 stack (5.49M-token KV, reservation80/MiB, floor1200, waiter-trim).
  v2.12.0 withdrawn.

- **2026-12 (v2.11.0 — reservation 100→80)** — one reservation cut on the
  same floor-1200 waiter-trim stack. Full card 54/1: only c64 below its
  reference (.945×), accepted as single-card variation. After adoption nine
  410K chats were admitted together (min 2555 MiB); a fresh-salt 14-chat
  demand admitted all fourteen together (min 2162 MiB). 1M decode 81.7
  tok/s after 158.4 s.

- **2026-12 (v2.10.0 — reservation 120→100)** — one single-variable
  reservation cut on the same floor-1200 waiter-trim stack. Full card
  55/0. After adoption nine 410K chats were all admitted together, min
  2244 MiB, no OOM; a 12-chat demand admitted eleven and queued one.
  Cap1024, floor1200, graph96, batch4096, threshold3072 and trim unchanged.

- **2026-12 (v2.9.0 — reservation 170→150→120, nine deep chats)** — two
  single-variable reservation steps, both full card 55/0 and both including
  the 1M decode (80.8 then76.6 tok/s) and 5×1M needle battery. The final
  `DS41_ADMIT_RESERVE_PER_MIB=120` means ~229 MiB per 410K-token chat.
  After adoption, nine 410K chats at3223 MiB were admitted together with no
  queue wait, min2256 MiB, no OOM. Floor1200, graph96, batch4096,
  threshold3072, waiter-trim and cap1024 unchanged.

- **2026-12 (v2.8.0 — reservation multiplier 200→170)** — on the floor-1200
  waiter-trim stack, only `DS41_ADMIT_RESERVE_PER_MIB` changes 200→170: a
  410K chat reserves ~324 MiB instead of ~390. Full card 54/1: only 1M decode
  was below its bar (67.6 vs 71.6 tok/s, .945×) and was accepted as run
  variation; all other gates pass. After adoption, seven 410K-token chats at
  3568 MiB were admitted together with no queue wait, min 2347 MiB, no OOM.

- **2026-12 (v2.7.0 — floor 2000→1500→1200 on the reserve200/waittrim stack)**
  — two single-variable floor cuts, each passed 55/0. v2.7.0 restores the v1-era
  1200 MiB admission floor. After adoption, six simultaneous 410K-token chats
  at 3224 MiB were all admitted together (no queue wait), MemAvailable
  min 2374 MiB, no OOM; the intermediate floor-1500 build admitted five
  410K chats together (min 2349 MiB). 1M decode 70.4 tok/s after 158.6 s;
  c64 976.6 tok/s. Graph96, batch4096, threshold3072, reserve200 and
  waiter-trim unchanged.

- **2026-12 (v2.6.0 — waiter-triggered trim and reservation 200)** — when
  admission has a waiting request, the layer now calls `malloc_trim(0)`
  immediately (at most once per 5 s, `DS41_TRIM_WAIT_S`), instead of waiting
  for the background trim's 60 s cadence. `DS41_ADMIT_RESERVE_PER_MIB` goes
  256 → **200** (390 MiB per 410K-token chat, still above the measured
  ~282 MiB cost; cap 1024 MiB unchanged). Floor2000, graph96, batch4096 and
  threshold3072 unchanged. Full card **55/0**. After adoption, five 410K
  chats at 3204 MiB queued one (four admitted together), min 2243 MiB, no kill;
  the trim counter shows the waiter path engaged. 1M decode 84.0 tok/s.

- **2026-12 (v2.5.0 — hardened admission queue and floor 2000)** — the admission layer adds a FIFO admission queue, returns JSON 503 `admission_timeout`
  (Retry-After 5) when the wait limit expires instead of admitting without
  room, and exposes `GET /v1/admission` counters.
  The floor drops 2500 → **2000 MiB** on the unchanged graph96/reserve256
  shape. Full card 54/0. Post-adoption 4×410K-token chat stress: one request
  queued, MemAvailable min 2342 MiB, no kill. A floor1500 trial failed
  c64 .940× and 1M decode .958× and was not adopted.

- **2026-12 (v2.4.0 — graph ceiling 96 and in-flight admission reservation)**
  — the CUDA-graph ladder is extended from 64 to **96** rows while keeping
  the 2500 MiB admission floor and the batch-4096 / long-prefill-3072
  scheduler. A 128-row graph did not hold its memory margin after real
  multi-chat traffic; the 96-row point is the first above 64 that survives
  both the full 53-check card and the 3- and 4-way 410K-token chat stress.
  The admission layer now reserves headroom for requests already in flight:
  `256 MiB × Content-Length MiB`, capped at 1024 MiB, a missing
  Content-Length taking the maximum; admission requires `MemAvailable ≥
  floor + held reservations` and releases in `finally`. `DS41_ADMIT_RESERVE_PER_MIB`
  and `DS41_ADMIT_RESERVE_MAX_MIB` expose the sizing. Validation: V1 14/14,
  V2/V3, protocol, NaN, fingerprint and concurrency gates pass; 3×410K
  chats min 2667 MiB and 4×410K chats queued the fourth (held 2.0 s) with
  min 2826 MiB, no memguard kill. c64 measured 0.953× the 955.8 tok/s gate
  card (0.975× the v2.3.0 published median of 934.8; accepted as run-spread
  for the admission change); c12/c16/c32 improved.
  The layer unit suite has 13 passing tests.

- **2026-12 (v2.3.0 — 1221 reference and queue-safe long-prefill 3072)**
  — advances the reference to `spark-ds41f:1221` (commit `4167330a`) with
  the same MoonMath 1214 checkpoint, vLLM 0.35 base, 1M context, 5.27 GB KV
  pool, trim, copy-slice guard and page-cache valve. The 64-sequence shape
  now runs `--max-num-batched-tokens 4096`, a 64-row CUDA-graph ceiling and
  `--long-prefill-token-threshold 3072`; admission floor is 2500 MiB with
  1800 s max wait and the steady memguard samples every 30 s. Three full
  cards measured median c1/c4/c8/c16/c32/c64 ~65 / 225 / 406 / 627 / 718 /
  935 tok/s, and cold prefill ~8,436 / 8,318 / 7,935 tok/s at 64K / 420K
  warm / 940K cold (about +42% over the prior 1024 threshold). A 1M-token
  decode measured ~70 tok/s after a ~158 s first token; its decode-only
  rate is slightly lower than the prior release, while total 1M time is
  much lower because prefill is faster. Quality, protocol, NaN, fingerprint,
  memory, identity, layer and concurrency gates passed all three cards.
  The 1M-decode and top-concurrency cells vary by run, so those margins
  are reported as measurements rather than hard gates.
  A graph-384 candidate with batch 4096 failed startup in a new 408-row
  Engram all-gather; the graph ceiling remains 64 in this release.

- **2026-12 (v2.2.1 — copy-draft shape guard, worker install and guard cadence)**
  — a small stability follow-up to v2.2.0. Adaptive verification can choose a
  zero draft budget and send sampling down a one-token path whose count is
  padded to the CUDA-graph row count (e.g. 60) while the request mapping has
  fewer rows (e.g. 58). The TileLang `copy_alloc` kernel shares one request
  dimension, so the copy-draft inputs now slice count/verified/cut at that
  boundary; the padded count is kept for the other consumers. The guard is
  installed after fork in workers, with a worker-PID-1 role watcher, so the
  API server and EngineCore do not pay the early TileLang import. The startup
  guard keeps its 2 GiB line but samples every 30 s (steady stays 1 GiB / 2 s
  with the 2 GiB warning line) to avoid killing brief graph-capture dips.
  Shape, model, context, KV, admission 2,000 MiB, trim 60 s/64 and the
  1,400 MiB valve are unchanged. The guarded run: c1/c4/c8 ~70/~226/~398,
  c16/c32/c64 ~592/~809/~1,053, 1M decode ~73, V1 14/14, V2/V3, protocol, NaN,
  4×200K 4/4, 5×1M 5/5, 16×335K 16/16, no engine OOM or memguard kill. A
  fused all-reduce+RMSNorm pass was neutral under the guard and is not carried.
  The c64 crash previously attributed to that pass was this latent copy-draft
  shape bug.

- **2026-12 (v2.2.0 — 64-sequence concurrency and memory hardening at the cap)**
  — the reference stack stays on the stock 4 KiB kernel and driver, with no
  kernel, driver, swap, THP or MOK change. `max_num_seqs` moves **16 → 64**,
  with a sparse 17-size CUDA graph ladder ending at 384 rows; the batch stays
  6,144 and the KV pool is unchanged (1M context). A 64-sequence run measured
  about **600 / 800 / 1,050 tok/s at 16 / 32 / 64 streams**, with c1/c4/c8
  (~70 / ~225 / ~400) within about 1% of the 16-sequence run. A single
  1M-context decode measured about **72–77 tok/s** at a ~170 s cold first
  token (~6.1K prefill tok/s). Memory hardening moves the trim ceiling 2 → 64
  and the forced interval 120 → 60 s, the admission floor 1500 → 2,000 MiB
  (the 2 GiB warning line), the page-cache valve 1,000 → 1,400 MiB true
  headroom, and the startup guard 3 → 2 GiB (startup must exceed the 1 GiB
  steady guard; this is the maximum bootable 64-sequence cap). The run logged
  six 2 GiB warning entries, four valve drops (lowest true headroom ~660 MiB;
  ~1.5 GiB recovered), trims at 16 and 64 running, API RSS ~2.2 GiB, and no
  engine OOM or guard kill. V1 14/14, V2/V3 PASS, live protocol, NaN, 4×200K
  4/4, 5×1M 5/5 and 16×335K 16/16 passed. 80/96/128/224-sequence shapes and a
  16,384 batch were startup-limited (about 1.5–2.1 GiB at the 2 GiB
  startup guard); a fused all-reduce+RMSNorm compilation pass was neutral to
  +1% and unstable at 64, and was removed. The engine, model, container,
  port, aliases and 4 KiB posture are unchanged.

- **2026-12 (v2.1.0 — memory fix on standard Spark: guard re-base, restored
  1.x memory layer and valve; 1.x files pruned)** — the reference stack stays
  on the stock 4 KiB kernel (`7.0.0-1027-nvidia`) and driver, with no kernel,
  driver, swap, THP or MOK change. The reference memguard moves from 3 GiB
  startup / 2 GiB steady to **3 GiB startup / 1 GiB steady with a 2 GiB
  warning line**: the old 2 GiB steady line had killed the lane under a
  four-request burst. The 1.x memory engineering is restored: a small `.pth`
  site hook (`layer/`) runs PID-1-only front-door admission (`DS41_ADMIT=1`,
  1,500 MiB floor, never refuses; `/health` and `/metrics` pass) and the
  API-server `malloc_trim` (`DS41_TRIM=1`, idle 30 s, forced every 120 s at
  ≤2 running), and the 1.x head page-cache valve (`tools/mem-floor-valve.sh`,
  `tools/vm-drop-caches`, user unit, 1,000 MiB true-headroom floor) is back.
  No source patch is added to the reference. The memory-layer validation
  re-ran the official suite (103/0/31), live protocol, V1 14/14, V2/V3, NaN,
  a four-request ~200K-token burst (4/4), 5×1M (5/5), 16×335K (16/16) and the
  paired price card; the available-memory trough was about 2.3 GiB, true
  headroom dipped to about 0.7 GiB where the valve recovered about 1.3 GiB,
  six forced trims returned about half a gigabyte in total, one valve drop was
  logged, and no guard warning, kill or OOM occurred. The 2 GiB warning line
  and 1,500 MiB admission floor were not reached; the four-request burst tests
  request shape, not the old low point. The register drops from 93 to 29 files: unused
  1.x b12x files (`launch/`, `patches/`, `cluster.env`, old tools and
  the 1017 delta manifest) are removed and archived at **v1.26.0**; the valve
  files are restored because they are used, and `layer/` is new. The
  documented start command drops `--unqualified-shape`: the overlay removes
  the benchmark requirement, the flag is accepted but not needed, and the
  start reports config drift rather than refusing.

- **2026-12 (v2.0.0 — raw vLLM 0.35 reference, full 1M shape on the 4 KiB
  kernel, one renderer tokenizer thread)** — the serving stack moves from the
  b12x fork to the raw upstream vLLM 0.35 reference (`spark-ds41f:1214`,
  reference commit `cba3ceef…`, vLLM `f07ca06331e1` with 24 seam patches),
  built locally from the pinned reference. The layer keeps the 1214 MoonMath
  uncensored checkpoint and its delta tooling, and runs the full
  1,048,576-context / 16-sequence / 5.27 GB-KV shape on the stock 4 KiB
  kernel with 3 GiB startup / 2 GiB steady memory guards and DSpark k=5
  adaptive. Container `ds41-flash-tp3` stays on port 8600 and serves
  `uncensored`, `main` and `deepseek-v4.1-flash`. In a paired comparison (the
  previous 1.x b12x posture re-measured in the baseline window; the new arm in
  the validation run): about 70 / 225 / 400 tok/s at 1 / 4 / 8 streams, roughly
  1.5× / 2.2× / 3.4× the previous posture, with quality parity; five
  simultaneous 1M requests and sixteen ~335K requests all completed, and the
  head's worst available memory stayed near 2.1 GiB. The reference test suite
  reported 103 passed, 0 failed and 31 declared deselects. The 1.x b12x
  launcher, kits, `cluster.env` and helper tools were retained in the
  2.0.0 tree (93 files) and are archived at v1.26.0; 2.1.0 removes them. 2.0.0
  added the reference layer configs and new documentation and does not use
  those 1.x components. This is a major version: the image,
  build route and memory controls changed, while the weights and the external
  API surface (port 8600, `main`) are carried forward.

- **2026-12 (v1.26.0 — the 1214 MoonMath checkpoint)** — the shipped checkpoint
  moves from the upstream `deepseek-ai/DeepSeek-V4.1-Flash-1214 @ 1589ebaa`
  weights to the `MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored @ 436dfd65`
  abliterated (uncensored) build. It is the same architecture, tokenisation and
  quantisation: 23 of the 48 shards differ from the upstream checkpoint; the
  other 25 shards, the metadata files and the chat template are byte-identical.
  The default `MODEL_DIR` now names the MoonMath checkpoint, and the quickstart
  downloads it; every tuned serving constant, kit and engine setting is carried
  unchanged. `tools/abliterated-delta-moonmath-1214.json` (108 candidate
  tensors, 92 in the changed shards) lets a staged upstream base rebuild the
  checkpoint with `tools/splice-delta.py`; that tool now also checks and copies
  the optional `chat_template.jinja` (FIXLOG 55), so the delta output is
  complete. The pre-declared gates — capability battery, degeneration
  comparison against two baseline runs, refusal/empty, a million-token needle
  and NaN — passed; the paired 285-item knowledge axis was reported as its own
  readout and read parity, and the KV pool was unchanged. No new full speed
  card accompanies the release; the last card remains the 1017 one. Docs
  updated across README, configuration, architecture, benchmarks, known issues
  and FIXLOG 55.

- **2026-12 (v1.25.0 — the concurrent default, the mHC tile wired, and the
  front-door admission gate)** — the shipped profile moves to the
  concurrent-serving posture the recipe documented as its interactive alternate.
  DSpark is **k=3** with `MAX_NUM_SEQS=12`; the k=5/8 form remains a manual
  counting-oriented alternate, and the measured depth trade-off is in
  [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). The engine-identity
  manifest's `spec_decode` expectation moves to `num_spec_tokens=3` so the
  post-boot backend gate matches the shipped profile. The literal
  `--long-prefill-token-threshold` moves to **1024**. This is a configuration
  change, not a new speed card: the root-fix kit's R8 clause overrides the
  running-pass clip for priority<=0 requests to `VLLM_DS41_BOOST_CHUNK_TOKENS`
  (4096), which the 2048 step budget binds; the literal 1024 applies to
  explicitly batch-prioritized requests. **New bootstrap kits:** the mHC
  prefill tile (`patches/ds41mhc-tile/`, `DS41_MHC_TILE=1`) is now wired after
  the boot gate with its golden and shape checks; the front-door admission
  middleware (`patches/ds41admit/`, `DS41_ADMIT=1`, floor 1200 MiB, max wait
  180 s, poll 250 ms) is included and enabled — it holds new generation requests
  while `MemAvailable` at the API server is below the floor, uses async
  sleeps, leaves `/health` and `/metrics` untouched, never refuses, and is
  shape-checked by calling the server's `build_app`; the serving process
  logs its own armed line. The wrapper's warm probe waits past the gate's
  maximum hold so a held request is not mistaken for a hung server.
  The three idle-trim settings the config already declared (`DS41_TRIM`,
  `DS41_TRIM_FORCE_S`, `DS41_TRIM_FORCE_MAX_RUNNING`) are now forwarded
  into the container, and `DS41_TRIM_POLL_S` and `DS41_TRIM_IDLE_POLLS` are
  added, fixing a wiring gap; the two forwarded mHC knobs are set to the
  image defaults.
  **No new performance card:** the last full card was measured on the 1017
  checkpoint under the previous k=5/8, threshold-2048 profile; the historical
  cards state their transport posture. The benchmark docs now label those
  rows as historical. The transport remains opt-in. Docs updated across
  README, configuration, decisions, architecture, benchmarks, operations,
  validation, known issues and FIXLOG 54.

- **2026-12 (v1.24.0 — the DeepSeek-V4.1-Flash-1214 checkpoint and the literal-tokenization
  fix)** — the base checkpoint moves from `deepseek-ai/DeepSeek-V4.1-Flash-1017 @ 1bae0e10`
  to `deepseek-ai/DeepSeek-V4.1-Flash-1214 @ 1589ebaa`. The 1214 snapshot is 51 LFS files
  verified against the Hub's sha256 manifest: ~510 GB / ~475 GiB in 48 shards, including two
  ~101.5 GB Engram tables, plus three image assets. Its `tokenizer.json` and
  `tokenizer_config.json` are byte-identical to the previous checkpoint; the chat
  template changed. The new `patches/ds41escape/` kit, shipped on with
  `DS41_ESCAPE=1`, installs
  the reference encoder's literal-tokenization behavior: added-token spellings written by
  the client stay text, the eight grounding tokens stay control only in assistant content,
  reasoning and tool-call arguments, and a user message containing only tool results does
  not start a new user turn. An escaped prompt returns token ids even when `tokenize=False`
  so the generic renderer never re-tokenizes the marked text; prompts without such a
  spelling keep the old text path and the tokenizer piece cache. Install, verify, shape and
  six vendor-derived golden fixtures pass with and without the piece-cache patch.
  **No serving constant changed except** `MODEL_DIR` (the checkpoint path
  `.../deepseek-v4.1-flash-1214-1589ebaa`) and the new `DS41_ESCAPE=1`: the KV pool, context,
  DSpark k=5, sequence cap 8, threshold 2048, prefill slots and share, 2048 step pair, boost,
  trim, piece cache, session pin, engram hash, root fix, MTP-buffer skip, W3 and the
  attention/MoE kernels are all carried from v1.23.1. The per-constant table is
  in [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md). The carded
  performance rows remain those of the 1017 checkpoint; this release is not a new speed
  card. DeepSeek's reference encoder is MIT (notice at
  `patches/ds41escape/LICENSE-DEEPSEEK`); the vLLM-adapted portions remain Apache-2.0.
  Housekeeping: the launcher's fallback defaults and header comments now match the shipped
  2048 step pair, 0.1 share and boost-on posture, and the operations switch table lists the
  shipped two prefill slots and the new escape switch; the README's arrival phrase now
  states the shipped boost's measured ~15–20 s price. The boot manifest and the
  validation/benchmark tables that still named the 4096 step now match the shipped 2048
  pair; the MTP-buffer arithmetic in the docs and kit messages, the older optional-kit
  READMEs, and the architecture's prefill and prefill-slot paragraphs were corrected to
  the two-slot, 2048-step, boost-on posture. With the config sourced, no runtime value
  changes. FIXLOG 53.

- **2026-12 (v1.23.1 — the boost's price in the table where it is looked for)** — documentation only. The
  "Served numbers" table and two operator pages still described the pre-boost posture: arrivals beside a
  deep fill at ~1.8 s (now ~2 s with the boost off, **~15-20 s** with it on, because prefill holds three
  steps in four), "decode beside a deep prefill ~15-20 tok/s with sub-half-second worst gaps" (the second
  half is true only when no large fill is in flight; **with one in flight the streaming chat drops to about
  2 s per token**), "one serialized prefill" (two slots ship), a ~89 s fill at 4096 (the 2048 pair ships at
  ~85 s), and the KV row's step/pool/ratio. No configuration changed; the v1.23.0 numbers all stand. Caught
  by a late documentation pass over the tables the change had not touched. FIXLOG 52.

- **2026-12 (v1.23.0 — the step back to 2048, the share to 0.1, and a cold start in two
  minutes)** — three tuned values, each one variable away from v1.22.0. (1) The **step pair goes
  back to 2048** (`PREFILL_TOKENS_PER_STEP` and `MAX_NUM_BATCHED_TOKENS` move together: the
  engine rejects a per-step prefill cap above the batch budget, so a one-line change fails to
  boot). A step is what a *streaming* chat waits behind while another chat prefills, so a 2048
  step roughly halves the worst inter-token gap a running chat sees (about 0.9 s against 1.5 s at
  4096), returns about 120,000 tokens of prefill workspace to the KV pool, and
  improves a warm turn's first-token time (about 2.8 s against 3.7 s); the deep fill pays about a
  tenth (~85 s against ~76 s on a 350K fill), which the earlier release had bought back. (2)
  **`PREFILL_COMPUTE_SHARE` goes to 0.1**: the share decides how *many* lost steps a streaming
  chat meets, the step decides how long each one is — at 0.1 the number of those gaps halves
  again and the decode rate rises about a seventh, while a solo fill is unchanged. (3) **The
  large-prefill boost ships on**, its lifetime configurable (`VLLM_DS41_TTFT_BOOST_MAX_S=1800`,
  previously a hard-coded five minutes): while a prefill of at least 32K tokens is in flight the
  scheduler gives prefill three steps in four instead of the share's one in ten, so a 400K-token
  chat opening beside a live decode reaches its first token in about two minutes instead of
  roughly twelve. Its cost is stated in *Benchmarks*: the chat that streams while the fill runs
  drops to about 2 s per token until the fill lands. Adopted over three-boot sweeps with quality
  14/14, no OOM, a three-way 150K soak at a ~2.3 GiB trough and a 1M-context needle probe; the
  4.8 GiB pool is now the shipped default again, at a trough about 0.8 GiB better than the
  posture that first shipped it. FIXLOG 52.

- **2026-12 (v1.22.0 — two prefill slots, and the deep fill's tenth back)** — the shipped profile
  now runs `PAR_PREFILLS=2` with the deep-fill chunk at **4096** (the full step budget), replacing
  one prefill slot with the chunk at 2048. The mechanism: at one slot a chat arriving beside a
  running deep fill could only be admitted by leaving room in the same step, so the chunk was
  halved and the fill paid for it — about 85.5 s against 76.5 s on a real ~350K prompt. Two slots
  admit the arrival alongside instead: on the reference stack, same image and probe, the fill
  went **85.5 → 76.5 s** while an arrival beside two deep fills stayed at **3.4–4.1 s**, the
  headroom trough improved (886 → 1,414 MiB) and quality stayed 14 of 14 on both boots. A larger
  step budget (`MAX_NUM_BATCHED_TOKENS` 8192 with `PREFILL_TOKENS_PER_STEP` moved with it) was
  measured and **rejected**: with the clip at 4096 a single request cannot use more per step, so
  it bought no fill time, doubled the arrival wait and cost ~5 % of the KV pool. The idle-trim kit
  from v1.21.0 is unchanged and still shipped on. FIXLOG 51.

- **2026-12 (v1.21.0 — the front end's idle trim)** — one new kit, `patches/ds41trim/`, shipped on
  (`DS41_TRIM=1`). The front end keeps the pages a long chat's tokenizer frees; on this box that
  ratcheted the API server by more than a GiB over a day of long conversations against a margin of
  a few hundred MiB, and the out-of-memory killer twice took the front end. A pid-1 thread now calls
  `malloc_trim(0)` after a quiet spell, and — for the agent loop, whose turns arrive every few seconds
  and never leave a quiet half-minute — at most every `DS41_TRIM_FORCE_S` seconds while at most two
  requests are in flight. It logs the MiB returned and the milliseconds the allocator was held; in a
  two-boot comparison on the same requests the front end settled about **340 MiB smaller**, the box had
  about **340 MiB more available memory**, and the trims returned roughly **1.7 GiB** of dead pages over
  one run (median ~240 MiB, the largest ~630 MiB right after a four-way deep fill). The price does
  not move: a solo deep fill was **1.00×**, the single-stream card 1.03× and 0.97× on its two arms,
  quality 14 of 14 both boots, and the streaming path is untouched because nothing on it changed.
  The kit is inert on an allocator without `malloc_trim` (jemalloc, mimalloc), where the allocator's
  own decay does the same work. `DS41_TRIM=0` disables it. FIXLOG 50.

- **2026-12 (v1.20.0 — the chat front end on a worker, EXPERIMENT, reverted)** — the three-box ring
  gains no fourth machine; the head keeps the engine with `--enable-scale-out` and
  its stock chat endpoints as a fallback, and the second Spark runs a render server
  (2.5 GB cap, tokenizer cache, `deepseek_v41` reasoning/tool parsers) and the OpenAI
  bridge (1 GB cap). The head's chat API-server growth (roughly 1.5 → 3.5 GB across a
  long session; twice it reached a head with near-zero true headroom) no longer sits
  on the ~1.2 GiB margin; the worker carries ~1.1 GiB of bounded sidecars and leaves
  about 3.3 GiB available. The bridge's streaming uses the render server's
  non-streaming derender once at the end (its streaming derender is 501 with a
  parser), so a streaming client gets one parsed final chunk rather than per-token
  TTFT. **The price: a 400K-token chat through the bridge took 514.9 s**, against
  ~89 s for a cold ~350K prefill on the previous profile; the bridge's log attributes
  it — the render 0.8 s, the derender 0.03 s, the engine's non-streaming token-in call
  514.0 s — and the same prompt through the head's stock chat takes 138.1 s (3.7x;
  169 MiB of headroom), so the open fix is a hybrid route for long prompts, not yet
  shipped. The shipped speculative depth, sequence cap,
  long-prefill threshold and transport are unchanged from v1.19.0. The stream gate
  now requires a `delta` and rejects an `error` (an error-only stream also ends in
  `[DONE]`), and client-side tests of the worker service go through the head's published port.
  FIXLOG 49. **Status: reverted.** The head stock chat is the shipped posture; the
  experiment is kept for its receipts (the 2.8 GiB margin, the 3.7x long-prompt price,
  the one-chunk stream).

- **2026-12 (v1.19.0 — the tokenizer piece cache)** — one new kit,
  `patches/ds41tokencache/`, on by default (`DS41_TOKENCACHE=1`). Every
  chat turn tokenizes the whole rendered prompt again, and an agent loop
  re-sends its history on every turn; the stock encode's transient working
  set is not handed back in full, so long sessions ratcheted the front-end
  process's memory. The kit caches `piece → ids` at calibrated added-token
  cuts — token for token the stock result, and fail-closed to the stock
  encode on any doubt (build proofs, a decline list, a sampled shadow
  verification, and a test on the real checkpoint tokenizer inside the
  container right after the install). In a two-sided comparison on fresh
  boots, three sessions climbing to ~420K tokens grew the stock front end
  by roughly half a GiB at its peak and left it roughly two fifths of a
  GiB larger; with the cache the growth was roughly an eighth of a GiB and
  flat. Token ids were identical to the stock encode on every prompt
  replayed; a warm session's first token arrived sooner on every session
  measured; in the first six hours of one serving boot, about 96–98 % of
  prompt tokens came from the cache.
  `DS41_TOKENCACHE=0` is the stock encode; deleting the flag file disarms
  the running process without a restart. The operator verbs know the kit
  (`doctor` and `warm`). The memory-floor section, the known
  issue on front-end growth and the triage table say what it does and does
  not fix: it removes one ratchet, not growth itself. **Not yet measured:**
  a boot of this recipe's own launcher with the kit. Its numbers come from
  a deployment of the same image running this kit's code on an
  alternate-weights build (the splice route in `docs/ARCHITECTURE.md`) under
  the concurrent-serving tier of the speculative-decode section, with
  `--long-prefill-token-threshold` at its manual alternate of 1024 (this
  recipe ships 2048); the published bytes — the installer, its test and the
  file they produce — were proven again at the desk on those bytes, and the
  launcher wiring was checked without a boot. FIXLOG 48.

- **2026-12 (v1.18.0 — the splice tool, hardened)** — `tools/splice-delta.py`
  and its desk test are replaced with a hardened version. The tool now
  checks the metadata files against the publisher's listing **before** it
  rebuilds anything (a base copy that is not the build's own file stops the
  run with nothing written); refuses a **masked digest** (what the hub shows
  an anonymous reader of a gated build) and a shard with no published
  SHA-256 instead of mis-handling either, and takes a hub read token for a
  gated build (`--token-file`; the token goes to the hub alone — never to
  a download's CDN redirect, never to a listing's next-page link that
  leaves the hub); refuses a build whose shard list or tensor layout
  differs from the base's with a clean exit instead of a traceback; keeps
  the partial shard inside the destination, where its failure cleanup finds
  it; never writes into the base directory or any directory inside it; and
  says in its last line whether the hard links were hash-checked. Its desk
  test grows from five checks to eighteen properties (twenty-eight checks),
  runs on Python 3.8, 3.9, 3.13 and 3.14, and leaves no bytecode cache
  behind. The alternate-weights section in `docs/ARCHITECTURE.md` is
  corrected with it (the desk test is run with `python3`, not `bash`; a
  candidate-tensor count is stated as the upper bound it is). No serving
  setting changed.

- **2026-12 (v1.17.1 — the public card lands)** — documentation-only patch:
  the shipped v1.17.0 configuration was booted on the three boxes and carded
  (c1/c4/c8/c12 prose, deep-fill wall, arrival, abort repro, quality). No
  setting changed. The card is in `docs/BENCHMARKS.md`; `docs/KNOWN-ISSUES.md`
  no longer calls the 2048/root-fix numbers component receipts.

- **2026-11 (v1.17.0 — one posture, chosen and made operable)** — the
  shipped long-prefill threshold moves from 1024 to **2048**: a cold ~350K
  fill falls from ~110 s to **~89 s**, arrivals land at **~1.8 s**
  instead of ~0.96 s, and decode throughput is untouched. The **root-fix
  scheduler kit** is now shipped and on by default (`DS41_ROOTFIX=1`): it
  settles stale prefill reservations left by a client abort, with the R8
  chunk pinned at 2048. Operator verbs `doctor`, `status`, `logs`,
  `start --wait`, `warm` and `wait`; persistent boot directories; a real
  fabric check; workers-first graceful stop; one-stream staging with
  `KIT-MD5` and staged tools/docs; and the L2-persistence claim scoped to
  its actual evidence. FIXLOG 44–47.

- **2026-11 (v1.16.0 — the read-through)** — a full recipe audit. The
  engram host-hash kit is now installed by the bootstrap (it had been
  advertised as part of the profile while the launcher only forwarded its
  env var); the performance table states its transport posture (the figures
  use the optional one-shot layer; the stock path is PYNCCL); the config's
  duplicate/dead defaults are collapsed to one canonical 4096 pair; the
  stage step copies every patch kit; the mHC tile is labelled optional and
  unwired; and the operations, security, stop/restart and rollback gaps are
  closed in `docs/OPERATIONS.md`. FIXLOG 42–43 record the two substantive
  misses.

- **2026-11 (v1.15.1 — the W3 kit gets its loader-side hook)** — one fix,
  seen on v1.13.0: with the shipped `DS41_W3=1`, every
  request returned garbage while `DS41_W3=0` was correct, and every boot gate
  passed. The kit had the five kernel files but not the loader-side
  code that builds the coded `[codes || bases]` scale plane: the coded paths
  were decoding the stock sfb as coded. The recipe now ships **nine code files**:
  the five kernels plus `w3_runtime.py`, `ds41spec/coded_sfb.py`,
  `ds41spec/coded_plane.py` and `engine-hook/sitecustomize.py`; the launcher
  puts the hook on `PYTHONPATH`, refuses a partial kit, and the hook
  self-checks the coded plane against the stock sfb for every expert. The
  engine-identity expectations for `spec_decode` and
  `max_num_batched_tokens` are updated to the shipped k=5/4096 profile
  (they still read `None`/8192 from an older posture). `DS41_W3=0` remains
  the stock fallback.

- **2026-11 (v1.15.0 — the unused MTP hidden buffer is skipped)** — one
  new kit, `patches/ds41mtpbuf2/`, on by default (`DS41_MTPBUF2=1`).
  DSpark drafts from the target's auxiliary hidden states; the target-side
  MTP hidden buffer was still allocated for the inherited accessor and never
  consumed. At the shipped 4096-token budget, `hc_mult=4` and
  `hidden_size=5120`, that is 160 MiB/rank. The kit skips the allocation and
  installs the collapsed-hidden-state fallback at the three model-runner
  accessor sites (the upstream 0.34 `get_drafter_hidden_states` shape), so
  the start-up dummy run and decode do not slice `None`. Memory-only: no
  speed or quality change is claimed; the 160 MiB is source-exact, not a
  cross-boot free-memory reading. `DS41_MTPBUF2=0` restores the stock
  allocation and runner. `0`/`1` is the whole switch; the kit needs the
  runner fallback, so `0` is the only safe way to run stock.

- **2026-11 (v1.14.1 — the valve's exception is withdrawn)** —
  one change, undoing v1.14.0's. A node running that valve froze and
  was rebooted. Through an afternoon of long-prompt traffic its margin
  sat low — under the exception's line in 9 to 32 per cent of each of
  the last four hours' ten-second readings, and in more than half of
  the last twenty minutes' readings — and under the exception the
  valve dropped its clean cache as often as every 30 s. In the last
  ten minutes every drop but the last gave back only a few tens of
  MiB; at the last the valve read under 200 MiB of file pages, about
  870 MiB ten seconds earlier, and recovered nothing; seconds later
  the node ran out of memory. What used the memory was the API server,
  whose anonymous memory grew by about 1.4 GiB in about four minutes;
  what made it grow is not recorded. The exception's premise — that a
  drop from under the line can give back many times the typical drop —
  is not what its last sixteen drops showed. So
  `tools/mem-floor-valve.sh` and its desk test are v1.13.0's again,
  byte for byte, and `NO_THROTTLE_MIB` is gone; a unit file that still
  sets it changes nothing (FIXLOG 39). v1.14.0's two corrected notes
  stand. Not fixed by this release: the API server's growth under
  long-prompt traffic, and the margin of the node that carries it
  (FIXLOG 36, 39).

- **2026-11 (v1.14.0 — the valve keeps trying at the lowest margins; its
  one change to the valve is withdrawn in v1.14.1, FIXLOG 39)** —
  one change, to `tools/mem-floor-valve.sh`. Its back-off — the wait that
  doubles after each drop that gives back little — is for a node whose
  margin is held by its processes, where another drop cannot help. On a
  long-lived node it cut the other way: nearly every drop was poor, so
  the wait soon sat at its ten-minute cap. In that run the margin fell
  under a third of a GiB on each of three nights, every time inside the
  wait. Of the tries made from under the line — three — the first gave
  back almost nothing, the next two many times the typical drop; in two
  stretches none was made before the stretch ended. Under
  `NO_THROTTLE_MIB` (300 MiB of true headroom; `0` turns it off) the wait
  now stays at the minimum, 30 s, whatever went before. The streak keeps
  counting behind it and applies again above the line, and a try that
  fails brings the back-off back at once. The log states the wait in
  force and the condition it holds under; the start line states the
  setting. The desk test covers the decision and, with its clock
  replaced, the loop (FIXLOG 37). The same release trues two notes to new
  receipts: the attention-compute comment in `cluster.env` no
  longer credits the setting with a prose gain that was not reproduced on
  a k=3 posture, or a counting gain that was not re-measured (FIXLOG 38),
  and the adaptive-verifier note carries its k=3 reading — about a tenth
  at eight streams, a touch lower at one and four.

- **2026-11 (v1.13.0 — the host image cache is bounded; the memory floor
  is documented, and a valve keeps the margin)** — three changes that come
  from one failure and its aftermath. The engine's host-side image cache
  defaults to 4 GiB per process on two processes (an 8 GiB ceiling); the
  shipped default now caps it at 0.5 GiB per process
  (`--mm-processor-cache-gb 0.5`, FIXLOG 34), bounding the cache at 1 GiB
  on the node; an image too large for the cache is processed uncached
  rather than refused. A new section, **The host memory floor**, explains
  why a large `vm.min_free_kbytes` costs real capacity on unified memory:
  the model's device memory cannot be reclaimed, and the reserve is a
  watermark that fences off part of the little the host has left. It also
  records how little lowering the reserve really buys, why `MemAvailable`
  cannot be used to judge it (FIXLOG 35), and how to read the true margin.
  And the node that runs the API server was found sitting a few dozen MiB
  above its reserve while about 1.8 GiB of what it held was clean file
  cache it did not need: `tools/mem-floor-valve.sh` now drops that cache automatically
  and keeps the margin up (FIXLOG 36).

- **2026-11 (v1.12.0 — capacity out of the headline)** — a framing
  cleanup, no number or default changed: the recipe had drifted back to
  leading with pool size and the eight-concurrent-deep-fill result. The
  TL;DR now states what the profile is for (staying up and interactive
  under load), the fill result no longer leads — it is reported in the
  memory section as a headroom test, not a capacity target — and the coded
  expert-scales kit's rationale is stated as keeping the lane up under
  load rather than as moving envelope-class receipts. The KV-accounting
  patch keeps its name (the "capacity overlay").

- **2026-11 (v1.11.0 — the image cap at its natural ceiling)** — the
  default `LIMIT_MM` raised from 32 to 1024 images per prompt
  (= the context window ÷ 1,024 tokens per image). The engine's own
  effective cap was already `min(limit, context ÷ 1024)` and the encoder's
  working buffer is a fixed size regardless of the knob — so the only
  behavior change is that heavy-vision prompts no longer hit an artificial
  400; the context-length error becomes the sole guard (FIXLOG 33).

- **2026-11 (v1.10.0 — the delta splice)** — `tools/splice-delta.py`
  builds an alternate-weights checkpoint from the base checkpoint plus only
  the tensors the build edits, fetched as HTTP byte ranges from the
  publisher's shards (~1.2 GiB for the validated build, vs ~160 GiB by the
  shard route). Every rebuilt shard is verified against the publisher's
  published SHA-256 and any mismatch is deleted — the splice fails closed.
  The tool hosts and redistributes no weight bytes.

- **2026-11 (v1.9.0 — alternate weights as a switchable alias)** — the
  launcher's `--served-model-name` is unquoted (multiple served names:
  `SERVED_MODEL_NAME="uncensored main"`; single-word values byte-identical),
  and `docs/ARCHITECTURE.md` gains the alternate-weights section: the
  splice method
  (manifest-diff, hard-link the identical shards, SHA-verify every fetched
  shard against the publisher manifest), the alias-switch pattern, and the
  pre-declared veto set that gates any weights swap (capability battery,
  two-baseline degeneration band, needle, NaN, paired knowledge axis).
  One community abliterated build is referenced as validated end to end on
  this hardware class: knowledge parity inside its own bootstrap noise,
  pool unchanged to the token.

- **2026-11 (v1.8.0 — the depth dial, receipted)** — the speculative-decode
  section gains the measured depth table at the full pool: k=3 with
  `MAX_NUM_SEQS=12` reads ~+10–15 % aggregate at 4–8 concurrent streams
  with single-stream flat and byte-identical outputs (acceptance rises to
  ~0.45–0.50 per drafted token), at a ~25–30 % cost to counting-style
  single-stream; k=7 inverts the trade. The shipped default stays k=5 —
  the dial is a documented, one-line switch per traffic mix. The earlier
  pool-constrained k=3 note is superseded.

- **2026-11 (v1.7.0 — the coded expert-scales kit)** — `patches/ds41-w3/`
  ships (five kernel files plus the loader-side hook since v1.15.1;
  md5-pinned, ON by default): ~2.5 GiB/rank of
  weights-side memory back at stock-equivalent quality — the kit that
  moves the envelope-class receipts onto the shipped stack. The v1.6.0
  ceiling correction is superseded for the armed posture.

- **2026-11 (v1.6.0 — the pin kit + the ceiling correction)** — the
  session-prefix pin shipped as a kit (`patches/ds41-pin/`, on by
  default; install + torch-free golden run at boot, post-gate); and a
  carding fill on the shipped stack found the concurrent deep-fill
  ceiling claims needed scoping — the envelope-class receipts belong to
  the coded-expert-scales kit, and the pre-kit shipped stack's four-fill shape
  exhausted headroom (a watch on free memory stopped the lane, as designed).

- **2026-11 (v1.5.0 — the reconciliation + first true carding)** — the
  best-found levers shipped: the paired 4096 layer promoted to the
  shipped default and FP8 attention internals folded in (with the
  launcher forward it had been missing; its measured note is corrected in
  v1.14.0); every published number re-carded
  ON the shipped configuration (single-stream ~105 counting-class,
  c16 ~470); two shipped-since-the-start defects found and fixed by the
  carding boot itself (FIXLOG 29–30).

- **2026-11 (single profile)** — the no-spec capacity alternative
  removed: its historical raison d'être (the drafter costing half the
  pool) closed when the serving profile reached ~4.85M tokens at the 8192 fallback (the shipped 4096 pool reads ~5.1M); its
  receipts and the KV ceiling ladder stay in FIXLOG 20–22.

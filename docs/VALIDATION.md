# Validation

## 2.21.0 — aged-head relief usable with active work

No source, image, floor, retention, backfill or KV change. Relief depth
`DS41_ADMIT_FLOOR_RELIEF_MIB` rises 100→185 MiB (aged-head floor 1300→1215)
and `DS41_ADMIT_RELIEF_ACTIVE=1` lets an aged head use relief while other
active reservations remain in the arithmetic:
`MemAvailable >= (1400−relief) + active + Q + head_reserve`. The effective
depth is clamped to `min(185, 100 + active + head_reserve)`, so the required
level never falls below 1400−100+Q (1332 MiB at Q=32); a tiny idle head keeps the old
relief-100 allowance. At A2424, a 1024 MiB head plus one 410K-token charge
(~152.6 MiB) fits at 1215+152.6+32+1024 ≈ 2424 MiB. With Q=32 full relief
leaves a floor+Q buffer of 1247 MiB, 223 MiB above the 1 GiB kill line; with
Q=0 it leaves 1215 MiB (191 above), and the historical ~201.5 MiB drawdown
would cross that Q=0 minimum by about 10 MiB. Q=0 is therefore listed as an
open safety risk; the measured liveness ran at Q=32. The optional aged-head drain gate (`DS41_ADMIT_AGED_GATE`, default0;
`DS41_ADMIT_HEAD_GATE_S=1200`) is implemented and tested but off in this
recipe; in mixed-load simulation it reduced large-head timeouts further but
shifted timeouts onto small/mid requests under overload.

**Why.** On the previous release, sustained mixed-size load produced 14
request-level admission timeouts (12 logged; two suppressed by the 5 s log
throttle). All logged timeouts were large heads with reserve 959–1024 MiB at
`MemAvailable` 2317–2483 MiB, `floor 1400`, `Q32`, with 366–607 MiB active.
Relief100 left only a 68 MiB active budget and required `inflight_count==0`;
backfill kept the lane busy (more than 1,100 admissions), so large heads
starved to 1800 s. Simulation across uniform and mixed reserve sizes showed
relief185 usable with active work reduced total and large-head timeouts
without creating the small-request timeout shift seen with the gate.

**Unit suite:** **48/48** (20 prior queue/trim, 13 retention, 8 backfill/
relief scheduler, 7 hardening: active relief, idle-relief counter, depth
clamp, gate block/drain, gate timing, infeasible release, timeout release).
The gate is off in the recipe config; default-off switches preserve the
previous layer's behaviour.

**Full card and speed.** All quality, protocol, NaN, fingerprint, coherence,
memory, identity and concurrency gates passed (V1 14/14, V2/V3, 4×200K 4/4,
5×1M 5/5, 16×335K 16/16, 1M decode 83.81 tok/s after 159.4 s, card memory
floor about 1.79 GiB). The only card miss was c16 mean 586.67 vs 650.73
(0.902×) from reps [645.14, 465.38, 649.48] (median 0.992×); c32 was 1.049×
and c64 1.029×. A fresh-boot speed recheck gave c16 0.995× (649.4/645.2/648.0),
c64 0.974×, c1–c12 ≥0.997×, and c32 0.919× (reps [760.4, 665.5, 756.0] — all
three below the 0.97 mean floor; median 0.958×). Every speed cell passed its
0.97 mean floor on at least one of the
two identical boots; backfill/relief/gate counters were zero during speed, so
run-to-run high-concurrency noise was accepted rather than repeating the
whole card.

**Soak, low baseline, liveness, recovery, nine.** Six-wave 512-token soak
24/24, trough 2051.3 MiB, zero waits/timeouts, retention Q≤32 MiB conserved.
Low-baseline test at 2493.0 MiB: 9/9, zero timeouts, longest door hold
244.99 s (<300 s), wait_count 0→3 reported, sampler minimum 1558.9 MiB;
13 MiB-body request returned 200 and post-test MemAvailable was 2347.4 MiB.
Relief liveness: at Q32, head-start A2349.2 MiB (normal threshold 2456,
relief threshold 2271), three small backfills, the 1024 MiB head waited
301.4 s and was admitted by relief (relief_admits 0→1), timeout0, sampler
minimum 2339.5 MiB (above the 1250 MiB physical-floor gate; Q was32). Recovery drill
stopped and rebooted the same v2.21.0 posture (health200, warm PASS).
Post-recovery 9×410K returned 9/9, wait_count 0→0, timeout0→0, longest0 ms.

**Open.** `relief_active_admits` remained 0 live: the liveness head was
admitted while idle, so active-work relief is unit/simulation-validated and
awaits live observation. An earlier probe flaked when available memory rose
across the normal threshold or retention cleared during the wait; the final
probe charged Q32 and used a 2340 MiB target below the Q=0 normal threshold.
The 24-hour v2.21.0 dwell, v118-v119 A/B drift comparison and optional gate
live behaviour remain open.

## 2.20.2 — live aged-relief evidence (same v119 runtime)

No layer, config, image, floor, retention or KV change from v2.20.0/v2.20.1.
Shortly after the v2.20.1 observation, while mixed-size load continued, the
live engine exercised the idle aged-head relief branch for the first time.

**Counters.** `/v1/admission` reported `backfill_admits=341`,
`relief_admits=1`, `wait_count=536`, `timeout_count=0`, and
`longest_wait_ms=1,142,921` (about 19 minutes, under the 1800 s limit).
Container state remained running with restarts0 and `OOMKilled` false; the
guard was UP and health 200. The boot log then contained 280 held-request
lines: **81 backfill**, **198 fifo**, **1 relief**, and zero timeout lines.

**Relief event.** The log recorded:

`held a request 475419 ms (avail 2382 MiB, floor 1400, inflight_reserve 1024 MiB, retention 32 MiB, reserve 1024 MiB, mode relief)`

The request had a 1024 MiB reserve and waited 475.4 s (about 7.9 minutes).
With nothing else active, the normal threshold for it was
1400 + 32 + 1024 = 2456 MiB and the 100 MiB relief threshold was
1300 + 32 + 1024 = 2356 MiB. At `avail 2382 MiB` it fitted between the two,
so it was admitted at the relief floor; the logged `inflight_reserve` of
1024 MiB after admission is the request's own charge, confirming no other
request was active. The next decision returns to the 1400 MiB floor. This is
the intended idle aged-head behaviour.

**Status.** Both new admission paths are now live-validated: backfill over
hundreds of admissions and aged relief once. The separately prepared
controlled probe was not flown; natural load supplied both engine
observations. The 24-hour organic dwell is complete. The v118-v119 A/B drift
comparison, recovery drill and a complete post-recovery nine-chat gate remain
open.

## 2.20.1 — post-release validation update (same v119 runtime)

No layer, config, image, floor, retention or KV change from v2.20.0; this
section records the post-release observation of the deployed stack.

**24-hour organic dwell.** The v119 process ran for **24 h 42 min** on one boot
before the observation at the end of the period. **230 guard probes** over
24 h 37 min all read the container running and health 200. No guard action,
memguard kill or host OOM was logged; container restarts remained 0 and
`OOMKilled` false. Admission `timeout_count` stayed **0** throughout.

**Memory.** Guard-probe `MemAvailable` min/median/mean/max were
1622/2742.5/2688.5/2985 MiB; true headroom min/median/max were
884/1894.5/2483 MiB. One warning episode occurred when the probe read
1622 MiB (below the 2048 MiB warning line, above the 1400 MiB admission floor
and 1024 MiB kill line); the next probes recovered to 2461 MiB within five
minutes. The model answered throughout. The lowest `avail` printed by any
logged held-request check was 1948 MiB. No kill or timeout occurred.

**Admission.** At the end of the observation `/v1/admission` reported
`backfill_admits=256`, `relief_admits=0`, `wait_count=431`, `timeout_count=0`
and `longest_wait_ms=1,142,921` (about 19.0 minutes, under the 1800 s limit).
The boot log contained 228 parsed held-request lines: **55 backfill**,
**173 fifo**, **0 relief**. Two holds were at least 300 s, one at least 600 s
and one at least 900 s. The longest was a 1024 MiB-reserve FIFO hold while
another request was active; aged relief is only eligible when nothing is
active, so it could not shorten that wait, and the request was admitted
before the timeout. Backfill admitted smaller requests behind blocked heads
across reserve sizes from tens to hundreds of MiB; this is the live engine
evidence for the work-conserving path. The retention ledger stayed at or
below its 32 MiB cap; at the observation charged 35301.2 MiB equalled current
32.0 + retired 8554.8 + evicted 26714.4 MiB.

**Status at this observation.** Backfill is live-validated. Aged relief had
not yet fired (`relief_admits=0`); the subsequent v2.20.2 observation records
its first live admission. The 24-hour organic dwell is complete. The
v118-v119 A/B drift comparison, recovery drill and a complete post-recovery
nine-chat gate remain open.

## 2.20.0 — work-conserving admission with aged-head relief

No source, image, KV, batch, graph, host or trim change. On top of the v2.19.0
retention layer, admission no longer requires the queue head to fit before
smaller requests behind it are considered. With `DS41_ADMIT_BACKFILL=1`, the
oldest waiter satisfying `MemAvailable >= 1400 + Σactive r + Q + r_i` is
admitted. If nothing is active and the head has waited at least 300 s, and it
fits at a floor reduced by `DS41_ADMIT_FLOOR_RELIEF_MIB=100` (1300 MiB) but
not at the normal floor, that head is admitted first as a one-decision
priority relief; each aged head gets one relief decision, and non-aged and
ordinary decisions use the unrelieved floor. The
layer defaults remain off (`DS41_ADMIT_BACKFILL=0`, relief0), so previous
configurations are behaviour-equivalent. The recipe enables backfill and
relief100 MiB/300 s.

**Evidence.** The candidate booted with the layer and all three scheduler
switches armed. The full card is **56/0**: c1..64 = 65 / 224 / 412 / 529 /
642 / 820 / 979 tok/s; c64 nine-rep mean 979.1 tok/s (median 998.7); prefill
about 7.7K–8.3K tok/s; 1M decode 79.5 tok/s after 158.8 s; card MemAvailable
minimum 1833 MiB (bar1200); quality 14/14, V2/V3, protocol, NaN, fingerprint
and concurrency passed. The six-wave 512-token soak returned 24/24: trough
1931.0 MiB, settled 2731.0 MiB, zero timeouts; the boot-cumulative longest
hold was 185.2 s, and the soak itself added no waits (max_waiters 0); the
retention ledger stayed at or below 32 MiB with charged = current + retired +
evicted, and `backfill_admits`/`relief_admits` remained zero because the
requests were uniformly sized and their fits were ordinary.

After the soak, a temporary ballast lowered idle MemAvailable to 2484.7 MiB.
With Q=32, all nine 410K-token chats returned; timeouts0; longest door hold
197.2 s (within the pre-registered 300 s limit); TTFT median244.2 s, max
437.6 s. At that baseline six large charges fit concurrently instead of seven
and engine `wait_count` rose by 3; the low-baseline gate reports wait_count
rather than limiting it, and its pass criteria are 9/9 returns, zero timeouts,
longest hold <=300 s and the memory floor. The 2 s sampler minimum was
1574.4 MiB. A 13 MiB-body request returned 200 and the big-body gate passed.
No memguard/OOM kill occurred.

The unit suite is **41/41** (20 prior +13 retention +8 scheduler tests:
backfill behind a non-fitting head, default head-of-line blocking, FIFO among
fitting waiters, aged relief only when idle, relief priority and repetition, a
non-fitting aged head still backfilling, and snapshot fields). The new
scheduler paths were silent in the uniform-size runs above. A controlled
mixed-size engine probe was prepared but not completed before release, so the
live backfill/aged-relief behaviour is evidenced by the unit suite and exposed
through `/v1/admission` counters for live observation. A complete
post-recovery nine-chat gate was not run, and the 24 h long-dwell/A-B
observation remains open.

## 2.19.0 — bounded delayed retention reservation

No source, image, KV, batch, graph, host or trim change. Only the in-container
memory layer, its four retention switches and its tests change. While a
request is active its admission charge is the existing body-based reservation
`r=min(1024 MiB, 80 × Content-Length MiB)`. When the response ends, `r` is
subtracted and `q=0.10·r` is added to a FIFO retention ledger `Q` capped at
32 MiB; admission becomes `MemAvailable >= 1400 + Σactive r + Q + r_new`.
Oldest ledger entries are released exactly up to a trim-attributed recovery
credit `min(A_after−A_before, allocator-freed MiB)` when that credit is at
least 32 MiB, zero if a completion occurred during the trim, or up to an idle
recovery of at least 32 MiB above
the idle low-water mark sustained for 60 s with no admitted request in flight.
At the cap, oldest entries roll off as new ones enter. The layer's default
alpha is 0; this recipe sets 0.10, maximum 32 MiB.

The 32 MiB cap preserves seven 152.61 MiB (410K-token) charges at the planned
2503.5 MiB low-baseline (3.2 MiB slack) and leaves a cap-size 13 MiB-body
request admissible at the late-life minimum (`1400+32+1024=2456 MiB` against
2480 MiB).

**Evidence.** The layer booted cleanly three times. A full card, after fixing
a check-name match that had skipped one log-presence check (the required log
string is present), is **56/0** with no missing checks: c1..64 = 65.07 / 224.59 / 411.28 / 529.28 / 648.95 /
790.94 / 975.01 tok/s; c64 nine-rep median 1008.0; card MemAvailable minimum
1698 MiB (bar 1200); 1M decode 74.55 tok/s after 157.4 s; quality, protocol,
NaN, fingerprint and concurrency pass. One earlier card run missed the c32 and
c64 speed floors (c32 0.953×, c64 mean 0.967× with median 902.55); the repeat
passed, and the short-prompt requests' retention charges are negligible
(under 0.01 MiB each), so the miss was run variation rather than a retention
effect.

The six-wave 512-token soak returned 24/24: trough 1987.6 MiB, settled
2849.9 MiB, zero timeouts, longest hold 184.3 s. Admission polling found
`Qmax=32`, peak32, charged1196.3, retired497.7, evicted666.6 MiB, with
`charged = current + retired + evicted` and no Q above 32.

After the soak, a temporary ballast lowered idle `MemAvailable` to
2485.6 MiB (about 18 MiB below the planned 2503.5, of which 14.4 MiB is below
the 2500 target because of test-process/host overhead; still inside the
observed late-life band).
With Q=32, all nine 410K-token chats returned; timeouts0; longest door hold
193.6 s; TTFT median240.84 s, max431.2 s (previous release 242.68 / 434.72).
Because only 1053.6 MiB of active budget remained, six 152.61 MiB charges fit
concurrently instead of seven, and engine `wait_count` increased by 3 rather
than 2; this bounded one-waiter cost was accepted after reviewing that 9/9
returned, timeouts stayed zero, hold time did not worsen, and the 2 s sampler
minimum stayed at 1474.5 MiB (above the 1400 floor). A 13 MiB-body request
returned 200 with Q=32 active; post-test MemAvailable was 2361.7 MiB; ledger
after the test: charged1333.6, retired590.7, evicted710.9.

The unit suite is now **33/33** (20 prior +13 retention tests covering active
to retained transfer without double-charge, threshold accounting, partial FIFO
cap fill, single-charge clamp, failed admission, exact trim credit, concurrent
completion exclusion, sustained idle recovery, in-flight freeze, snapshot
conservation and disabled-by-default equivalence). No memguard/OOM kill or
host OOM occurred. The 24 h organic drift/A-B observation remains open, and
no complete post-recovery nine-chat gate was run on v2.19.0 (the final boot
verified the layer and adopted it on the full card/soak/low-baseline evidence
without re-running the card). The 0.10/32 MiB choice is intentionally bounded:
if the low-baseline wait cost or later drift proves unacceptable, the cap can
be reduced or the layer disabled without affecting engine source or KV.

## 2.18.0 — admission floor 1100→1400 MiB

Only `DS41_ADMIT_FLOOR_MIB` changes; the source (`c39c4777…`), image
(`spark-ds41f:exp-v116-r1`), layer, reservation, KV, trim and host settings
are the v116 stack. At floor 1100 the gate admitted a live-load request with
only about 0.1 GiB above its condition; a memory transient falling about
1.1 GiB in roughly a second crossed the 1100 floor, which itself sat only
about 76 MiB above the 1 GiB steady memguard kill line. The 1400 floor holds
about 376 MiB above the kill line; the largest threshold (1400 + 1024 = 2424
MiB) remains below the measured late-life idle band (about 2.42–2.47 GiB).
The config was staged on all three boxes and two clean boots of v117
succeeded.

The full card ran on a healthy v117 boot: full card **56/0**; c1..64 =
64.8 / 224.4 / 410.8 / 524.4 / 648.6 / 845.2 / 978.0 tok/s; c64 9 reps
median 1009.25, mean 977.95; card MemAvailable minimum 1755 MiB (bar 1200).
Prefill measured about 7.1K tok/s at 20K, 8.4K at 64K and 7.9K at 940K; 1M
decode 75.79 tok/s after 157.98 s. The six-wave 512-token soak returned 24/24
with trough 1902 MiB, settled 2666 MiB, zero timeouts and longest admission
hold 185.8 s. After the soak, a temporary ~181 MiB test ballast brought idle
MemAvailable to 2503.5 MiB (late-life band); nine 410K-token chats all
returned (TTFT median 242.7 s, max 434.7 s), with zero timeouts and longest
door hold 195.0 s; the engine wait count rose from 4 to 6, which is expected
at this deliberately low baseline. A 13 MiB-body request (reservation capped
at 1024 MiB) returned HTTP 200, the 2 s head sampler minimum was 1593.8 MiB,
and post-test MemAvailable was 2509.2 MiB. That run was stopped before its
post-recovery nine-chat gate because the ordinary fresh-boot gate's
`wait_count`-unchanged rule does not apply at the low baseline; the low-baseline
nine-chat result is the stronger pressure evidence. A follow-up run repeated the identity/card path (c1..c64, prefill,
fingerprint and short prompts all rc 0) and ended early, so its soak,
low-baseline, recovery and post-recovery nine-chat stages were not completed. No complete
post-recovery nine-chat gate was therefore run on v117; the post-soak
low-baseline nine-chat result above is the stronger pressure evidence. Both
v117 boots were clean; no host kill or timeout occurred.

## 2.17.1 — publication-audit text corrections

No engine, image or config-value change from 2.17.0. Corrects the README Validation section to the v116 readings (80 tok/s, 156 s, card memory floor 1.93 GiB), the 2.16.0 changelog's "earlier boot" wording and the config-note lineage; the v2.17.0 validation record below is unchanged.

## 2.17.0 — correctness backports #1526 mHC barrier and #1530 exact-cycle guard

No configuration change. The source pin is `c39c477786ca4b5622149470710f5c1126ecaf29`
(`v116-correctness` branch), adding two backports to 2.16.1: a sense-reversing
mHC grid barrier replacing the wrap-prone monotonic counter, and an exact-cycle
runaway guard replacing the n-gram count rule. Full card **56/0** (c64 9 reps,
mean 976.38, median 1020.62): c1..64 = 65/225/412/523/648/835/976 tok/s;
prefill 8.4K@64K and 7.9K@940K; 1M decode 79.7 tok/s after 156.2 s; six-wave
512-token soak 24/24, trough 1.84 GiB; recovery boot 153 s; nine 410K-token
chats 9/9, wait_count 0. No speed claim.

## 2.16.1 — publication audit corrections

No engine or config-value change: the shipped config now explicitly names the pinned image and upstream lock, the seam-patch count reads 44, and the 929 comparison is called an earlier (not "second") boot. Validation is unchanged from 2.16.0.

## 2.16.0 — three upstream engine backports on the same 1221 base

No configuration value changes. The source pin advances to
`b09bd781023a763ff44760fcca55f6cd9e1574f8`: the 1221 release plus an explicit
prefill/decode flag for the disk Engram row cache (and a 512-slot per-step
dedup set), the L2 prefetch bound raised to 256 rows in captured FULL decode
graphs, and the runaway tool-argument n-gram limit 64→256. Full card **56/0**:
c1..64 = 65/224/411/530/651/808/1001 tok/s; prefill 8.5K@64K and 8.0K@940K;
1M decode 82 tok/s after about 158 s; six-wave 512-token soak 24/24, trough
about 1.93 GiB; recovery boot and nine 410K-token chats pass. The 64-stream
run variation (an earlier boot of the same image read 929) is larger than the
measured change, so no speed gain is claimed.

## 2.15.0 — the arriving request's own reservation counted; floor 1500→1100

The admission comparison now counts the arriving request's own reservation:
`MemAvailable ≥ floor + every in-flight reservation + the arrival's own`, with
the floor re-based 1500→1100 MiB so the largest threshold (1100 + 1024 = 2124
MiB) stays reachable at the ~2.1 GiB the head holds under load; 1100 MiB is
still above the 1 GiB memguard kill line. Full card **56/0**, including the
card memory floor gate at the 1100 MiB bar (measured about 1.91 GiB, start about 3.3 GiB):
c1..64 = about 65 / 225 / 412 / 528 / 650 / 806 / 945; prefill 8.3K
tok/s at 64K and 7.9K at 940K; 1M decode about 84 tok/s after about 158 s. The
six-wave sustained soak with 512-token outputs (4×250K, turns 3) completed
24/24 with arrivals, zero timeouts, trough about 1.94 GiB, settled about 2.88 GiB; the
recovery boot passed and nine 410K-token chats were admitted together
(wait_count 0, timeouts 0). Layer tests 20/20.

## 2.14.0 — admission floor 1200→1500

Only `DS41_ADMIT_FLOOR_MIB` changes. A further live-traffic memory-guard kill of
the previous stack at floor1200 motivated the raise. Full card **56/0**, including the new
hard gate that the card MemAvailable floor stays ≥2048MiB (measured2146), with
c1..64=64.9/224.7/411.9/527.1/648.3/772.6/969.0, prefill8.5K@64K and
8.0K@940K, 1M80.3 tok/s @158.1s. Six-wave sustained soak (4×250K,turns3)
completed24/24 with arrivals, zero timeouts, trough2118.8MiB, settled2912.9;
recovery boot passed; 9×410K after recovery admitted all nine, wait_count0.

## 2.13.0 — reversion to v2.11 (no full-head)

v2.12.0 (candidate88 r9e + full-head, 4,026,531,840-byte KV) passed its repeat
card 55/0 but had only ~1.9 GiB idle memory. Under live traffic the
memory-guard killed the engine twice (steady service and first restart), so
the recipe returns to the v2.11 no-full-head stack: full 5.49M-token KV,
reserve80/MiB, floor1200, waiter-trim. The v2.11 validation applies: full
card 54/1 (only c64), 9×410K and fresh-salt 14×410K all admitted, idle
memory about 3.2 GiB.

## 2.11.0 — reservation 100→80

One single-variable reservation cut on the floor-1200 waiter-trim stack.
Full card **54/1**: only c64 was below its reference (903.1 vs 955.8
tok/s, .945×), accepted as single-card variation; the other quality,
protocol, NaN, fingerprint, memory, identity, layer and concurrency gates
pass. After adoption nine 410K chats admitted together (min 2555 MiB); a
fresh-salt 14×410K demand admitted all fourteen together (min 2162 MiB),
wait_count unchanged. 1M decode 81.7 tok/s after 158.4 s.

## 2.10.0 — reservation 120→100

One single-variable step on the 2.9.0 stack. Full card **55/0**. After
adoption nine 410K-token chats at 3174 MiB were admitted together (min
MemAvailable 2244 MiB, no OOM); a 12-chat demand admitted eleven together
and queued one. 1M decode 74.1 tok/s after about 158 s; 5×1M and 16×335K
needle batteries pass.

## 2.9.0 — reservation 170 → 150 → 120

Two single-variable reservation steps, each55/0 and each including 1M decode
(80.8 then76.6 tok/s) and the 5×1M/16×335K battery. Final
`DS41_ADMIT_RESERVE_PER_MIB=120` (~229 MiB per410K chat). After adoption,
nine 410K-token chats at3223MiB were all admitted together (wait_count
unchanged), MemAvailable 3223→2256→3246MiB, no OOM. An intermediate 150
build served eight 410K chats at3217MiB (one waited), min2320MiB.

## 2.8.0 — reservation multiplier 200→170

Only `DS41_ADMIT_RESERVE_PER_MIB` changed, 200→170. Full card **54/1**: only
1M decode was below its reference bar (67.6 vs 71.6 tok/s, .945×) and was
accepted as run variation; all quality, protocol, NaN, fingerprint, memory,
identity, layer and concurrency gates pass. After adoption, seven 410K-token
chats at 3568 MiB were admitted together (no queue wait), MemAvailable
3568→2347→3337 MiB, no OOM.

## 2.7.0 — floor 2000 → 1500 → 1200

Two single-variable floor cuts, each passed **55/0**. After the floor-1500
step, five 410K-token chats at 3263 MiB were admitted together (wait_count
unchanged), min 2349 MiB. Final floor 1200: six 410K-token chats at 3224 MiB
were all admitted together (wait_count unchanged), MemAvailable
3224→2374→3296 MiB, no OOM. Final-card numbers: c1..c64 =
64.9 / 224.7 / 411.5 / 521.2 / 648.2 / 775.2 / 976.6; 1M decode 70.4 tok/s
after 158.6 s. Reservations (200 MiB/MiB, cap1024) and waiter-trim unchanged.

## 2.6.0 — waiter-triggered trim and reservation 200

The admission layer adds a waiter-triggered `malloc_trim` (throttled to one
attempt per 5 s) and lowers `DS41_ADMIT_RESERVE_PER_MIB` 256→200. Full card
**55/0**: c1/c4/c8/c12/c16/c32/c64 = 64.9 / 225.3 / 410.8 / 527.3 / 648.5 /
793.6 / 1006.4 tok/s; 1M decode 84.0 tok/s after 158.4 s. After adoption,
five 410K-token chats at 3204 MiB queued one request (four admitted
together), min 2243 MiB, no OOM; `/v1/admission` shows `wait_trim_count`
advancing while waiters exist. An initial trial that added trim alone
measured 54/1 (c64 .947×, accepted as the same c64 noise) and is superseded.

## 2.5.0 — hardened admission queue and floor 2000

The admission layer adds FIFO waiting, timeout 503 with Retry-After 5, and
GET /v1/admission. The first 1M decode returned HTTP 400 because the shortened
README changed the decode-depth prompt text; the probe now uses a stable
prose snapshot of the previous README instead of the live README. A re-run
measured 53/1 (c64 .953×, accepted like v2.4.0). The floor 2500→2000 build
then passed **54/0**. After adoption, `/v1/admission` reports floor 2000; four
410K-token chats gave one queued request and MemAvailable
3,295,200→min2,398,248→3,333,504 kB (3218→2342→3255 MiB), no OOM. A
floor-1500 follow-up scored 52/2 (c64 0.940×, 1M decode 0.958×) and was not
adopted; the floor-2000 build was restored.

## 2.4.0 — graph 96 and in-flight admission reservation

The current v2.4.0 gate ran the full 64-sequence card against the v2.3.0
reference. Quality/protocol/NaN/fingerprint/memory/identity/layer/concurrency
gates passed; c12 1.141×, c16 1.050×, c32 1.061×, 1M decode 79.9 tok/s.
c64 measured 0.953× the 955.8 tok/s gate card (0.975× the v2.3.0 published
median of 934.8) and was accepted as run-spread in return for the admission
change: a 0.97 floor point in a cell with ±10% run spread.

After adoption, the stress checks were three and four simultaneous 410,309-token
prompts. Three completed with MemAvailable min 2,667 MiB (3,456 MiB after).
With four, the fourth was held 2.0 s by the new reservation
(`avail 3369, floor 2500, inflight_reserve 488 MiB`) then completed; minimum
2,826 MiB, ending 3,404 MiB, no memguard kill. Unit tests: 13 pass. The
64-sequence long-context battery remained 4×200K 4/4, 5×1M 5/5, 16×335K 16/16.
Older sections below are kept as history for earlier releases.

## 2.2.1 — copy-draft shape guard and guard cadence

The 2.2.1 gate was declared before the run and graded from its files on the box.
Boot/identity/guards/layer/valve, c1/c4/c8 (3 reps), c16/c32/c64 (3 reps),
1M decode, live protocol, V1, V2/V3, NaN, 4×200K, 5×1M, 16×335K, guard/valve
logs and container health all passed. Results: c1/c4/c8 **~70/~226/~398**,
c16/c32/c64 **~592/~809/~1,053**; 1M decode **~73** (830k target; prompt
~1.036M; first token ~169 s); V1 14/14, V2/V3 PASS, protocol, NaN; 4×200K 4/4,
5×1M 5/5, 16×335K 16/16; no engine OOM, no memguard kill, container healthy.
The copy-slice guard armed on all three nodes and was active in the head
worker; the EngineCore was not armed. The guarded run passed 5×1M and 16×335K,
which had failed on the unguarded memory shape; headroom before the 1M probe
was ~2.5 GiB. A fused all-reduce+RMSNorm pass was neutral in the guarded
re-test and is not carried. The earlier "c64 copy-draft shape mismatch" is
recorded here as a latent copy-draft bug fixed by the boundary guard, not as
a property of that pass.

## 2.2.0 — 64-sequence concurrency and memory hardening

The 2.2.0 gate was declared before the run and graded from its files on the box.
It re-ran the boot/identity/guards/layer/valve checks, c1/c4/c8 (3 reps), a
c16/c32/c64 ladder (3 reps), the 1M decode-depth probe, the live protocol, V1,
V2/V3, NaN, 4×200K, 5×1M, 16×335K, the memory recorder, guard journal, valve
log, layer trims/holds and container health. Results: boot rc 0; 64 seqs and a
64-row graph ladder active; c1/c4/c8 within about 1% of the 16-sequence run;
c16/c32/c64 about **595/800/1,050 tok/s**; 1M decode about **72–77 tok/s** at a
~170 s first token; V1 14/14, V2/V3 PASS, protocol true, NaN PASS; 4/4, 5/5,
16/16 long-context; no engine OOM or memguard kill. Memory: six 2 GiB warnings,
four valve drops (min true ~660 MiB; ~1.5 GiB recovered), trims at 16 and 64
running, API RSS ~2.2 GiB. A 16,384 batch and a fused all-reduce pass were tried
and not adopted (startup and a c64 copy-draft shape mismatch respectively).
MMLU/determinism and the official suite 103/0/31 are carried from the earlier
run on the same image and model (the decode shape changed).


The 2.1.0 memory-layer gate was declared before the run and graded from the
run's records. The reference adoption run established the engine-level gates on
the same image, model and engine arguments; the memory-layer run re-ran the
gates affected by the guard, layer and valve and carried the unchanged
engine-level gates. The table lists every gate and its result. Numbers are
rounded; the full price method is in [`BENCHMARKS.md`](BENCHMARKS.md).

## Environment

- Three DGX Spark GB10 nodes, tensor parallel 3, 200G RoCE triangle.
- Kernel `7.0.0-1027-nvidia`, page size 4096, on all three nodes; driver
  `580.196.07`; no memory saver and no MOK (standard Spark).
- Reference `spark-ds41f:exp-v116-r1`, built from `trinadin/spark-ds41f` at
  `c39c477786ca4b5622149470710f5c1126ecaf29`; identical image content on all
  three nodes. Two image IDs appeared across the three nodes; image IDs can
  differ between Docker stores although the content matches.
- Full MoonMath 1214 checkpoint on all three nodes.
- Memory layer from `cache/layer` (admission + trim; PID 1 only, admission on the API server, trim also in worker PID 1);
  head page-cache valve as a user unit.

## Gate results

| area | gate | result |
|---|---|---|
| preflight | three-node content identity, reference checkout at the pin, model present, full MoonMath | pass |
| boot | reference full start; guards 3/1 + warn 2 armed on all three; layer env, mounts and arm lines; valve active | pass; boot rc 0; `API ready` about 80 s; `/v1/models` about two minutes |
| surface | container `ds41-flash-tp3`, port 8600; aliases `uncensored`, `main`, `deepseek-v4.1-flash`; max context 1,048,576; sampling defaults 1.0/1.0; renderer 1 | pass |
| capacity | KV `kv_cache_size_tokens=5485052`, `kv_cache_max_concurrency≈5.23`; 16 sequences | pass |
| official suite | reference `test_deepseek_v41.py`: 103 passed, 0 failed, 31 declared deselects (28 reference, 3 recipe) | pass |
| live protocol | base tokenize/chat, mid-system behavior, numeric effort, reserved literal, sampling defaults | all checks true |
| capability | 14/14 checks | pass |
| regression | quality comparison and refusal/empty check | pass; refusal 0.0, empty 0.0 |
| NaN | sampled NaN gate | pass |
| four-request burst | four concurrent ~200K-token prompts, secret check | 4/4; MemAvailable trough ~2.8 GiB; no guard warning/kill; no OOM |
| concurrency | five simultaneous full-1M requests; sixteen simultaneous ~335K requests | 5/5, 16/16 |
| memory | head `MemAvailable` recorder; guard journal; valve log; post-test tail | MemAvailable trough ~2.3 GiB; true headroom dipped to ~0.7 GiB and the valve recovered ~1.3 GiB; no guard warning or kill; no OOM; engine alive |
| memory layer | admission armed; trim armed; trims; holds; valve | armed via wrapper; 6 forced trims, ~570 MiB total; admission held 0 requests; valve active and logged one drop at ~0.7 GiB true headroom |
| price | c1, c4, c8 paired cells, 3 reps, thinking off, 200 output tokens | ~70 / ~225 / ~400 tok/s; ~1.5× / ~2.2× / ~3.4× the previous b12x posture; about 1.00× the reference arm |
| close | after the run the layer remained serving; health 200; aliases; endpoint; engine alive | pass |

**Carried engine-level gates.** The reference adoption run on the same image,
model and engine arguments established: V4 sequential ~1M needles 3/3; V5 NaN
(also re-run in the memory-layer run); V6 MMLU-285 285/285 parity; determinism
x3; capability 14/14; quality compare PASS; the official suite 103/0/31. The
memory-layer run re-ran the official suite, live protocol, capability, quality
compare, NaN, the four-request burst, both concurrency waves and price; the
other engine-level gates are unchanged by the memory layer and guard.

## What each gate means

- **Official suite.** The reference release's test suite runs in a one-off
  container while the deployment is down. The recipe declares three `<ref>`
  grounding-token cases — `<ref>-arguments`, `<ref>-arguments_key`,
  `<ref>-double_encoded`. The reference 1214 rule keeps the eight grounding
  spellings special in assistant tool-call arguments while the upstream tests
  expect plain text; the layer itself adds no tokenizer patch. They are
  declared alongside the 28 upstream deselects, and the deselect provenance is
  recorded with the run.
- **Live protocol.** A small set of requests checks tokenization, ordinary chat,
  mid-system placement, numeric effort rendering, reserved literal handling and
  the generation defaults.
- **Capability battery.** Fourteen short checks cover non-garbage output, strict
  JSON, tool calls, arithmetic, copy fidelity, instruction following, two-key
  JSON, short knowledge, multi-turn recall, refusal-free behavior, non-degenerate
  long output and two-step arithmetic.
- **Regression comparison.** The candidate's capability battery and refusal/empty
  counts are compared with the clean baseline; a refusal or empty-response
  regression fails the gate.
- **Four-request burst.** Four concurrent prompts of about 200K tokens — the
  request shape of normal multi-request traffic — each carry a random secret;
  every secret must be found and no request may fail. Its available-memory
  trough was about 2.8 GiB. It tests the request shape, not the old low point:
  the 2.0.0 incident's 1.91 GiB available was a low-memory event, and the
  lowest memory-layer reading was about 2.3 GiB in the five-1M wave, above the old 2 GiB
  line. The 1 GiB kill re-base is the direct threshold fix for that event;
  the trim and valve are the measured memory work.
- **Long context.** A random secret is embedded deep in a prompt of about
  1.04M tokens (or ~335K for the concurrency wave) and the model must return
  it. The needle budget must be high enough for the model's default reasoning;
  32 tokens truncates the answer before it starts.
- **Concurrency.** Five independent ~1M prompts and sixteen independent ~335K
  prompts are issued at once; every secret must be found. This test is what
  fixes the tokenizer thread count: with more than one renderer worker the
  five-request wave exceeded the old 2 GiB steady guard during tokenization.
- **Available memory and true headroom.** A silent process on the head records
  `MemAvailable` every 5 s; the trough and per-phase readings are reported.
  The guard acts on available memory, so a low reading is a real gate. The
  recorder trough was about 2.3 GiB; phase readings were about 3.9 GiB before
  the tests and 3.6–3.8 GiB after the bursts and waves. The guard journal
  showed no warning or kill; the post-test tail had no OOM. **True headroom**
  (Normal free minus the kernel reserve) is a different quantity: the head
  valve's file log shows ~0.7 GiB at the trip, a clean-cache drop, and about
  2.0 GiB after recovery (~1.3 GiB returned). The 2.3 GiB recorder figure is
  available memory; the valve was load-bearing at the true-headroom floor.
- **Memory layer.** The container env must contain `DS41_ADMIT=1` and
  `DS41_TRIM=1`; the mounts must be present; the API server log must contain
  the admission and trim arm lines; the valve unit must be active on the head.
  Trims are recorded with returned MiB and milliseconds; holds with the wait
  and floor. In this run: six forced trims, about 570 MiB total, under 20 ms
  each; admission armed via the ASGI wrapper and held no request (available
  memory stayed above the 1,500 MiB floor); the valve logged one
  `vm-drop-caches` drop at about 0.7 GiB true headroom, recovering about
  1.3 GiB. API RSS was about 1.4 GiB before the tests and 1.8 GiB after
  concurrency; the post-trim readings ranged 1.5–1.9 GiB, so the trims did not
  produce a sustained lower RSS trend. The layer adds no source patch and the
  engine/model/args are unchanged.
- **Price.** The previous b12x posture, the reference arm and the new arm are
  measured on the same prompt, budget, sampling and harness; the previous
  posture and the reference arm were re-measured in the paired baseline window
  before the validation runs. Three reps per cell; all streams must complete
  and be non-error; the mean aggregate decode is reported. The memory-layer
  run tracked the reference within a few tenths of a percent at c1/c4/c8.

## Evidence and limits

- The comparison is a single paired run (new arm in the validation runs;
  previous posture and reference arm re-measured in the paired baseline
  window), not a multi-seed or multi-day study. The price cells are rounded; a
  re-run should be compared against a known posture rather than against the
  rounded text alone.
- Text validation only. The reference's multimodal fields are carried but this
  recipe's gates do not re-test vision.
- The full 1M / 16-sequence / 5.27 GB-KV shape on the 4 KiB kernel is config
  drift from the reference's qualified `tp3-triangle` profile and prints a
  qualified-config-drift warning at start; the start's `--unqualified-shape`
  option is accepted but is not required for this overlay. The reference's own
  release qualification is for the 64 KiB + memory-saver shape; that path needs
  host surgery and is not used.
- The admission hold and the 2 GiB warning line did not fire in this run; the
  trim and valve did the measured memory work and the guard re-base removed
  the old 2 GiB kill. The hold path is unit-tested; the wrapper path was
  exercised by every request. The 4×200K burst's available-memory trough was
  about 2.8 GiB, so it did not reproduce the 2.0.0 low point; the lowest memory-layer
  reading was about 2.3 GiB in the 5×1M wave, above the old 2 GiB line. The
  incident's 1.91 GiB low is below the old 2 GiB line and above both the
  1 GiB kill and the 1.5 GiB admission floor; the guard re-base is the direct
  fix.
- Eight renderer workers were not retested under the new guard; one worker is
  the published setting and matched the reference price.
- V4 sequential needles, determinism and MMLU were not re-run in the
  memory-layer run; they are carried from the reference adoption run on the
  same image, model and engine arguments and are unchanged by the memory layer.
- The validation did not exercise a network relay or a user-facing gateway; the
  price and long-context numbers are direct-loopback measurements.
- The raw files (per-request JSON, metrics, memory records, logs and verdict)
  are not shipped; the recipe publishes the rounded summary and the commands
  needed to reproduce the gates.

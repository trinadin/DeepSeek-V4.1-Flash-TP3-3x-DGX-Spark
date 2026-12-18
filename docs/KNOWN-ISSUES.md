# Known issues

Current, honest caveats. None of these is a reason the lane is down; they are
the things a reader should know before treating a number as a promise.

## The last full card predates the shipped profile and checkpoint

The last full card was measured on the 1017 checkpoint under the pre-v1.25.0
profile (DSpark k=5, `MAX_NUM_SEQS=8`, threshold 2048); its rows are in
[`BENCHMARKS.md`](BENCHMARKS.md#public-stack-card-2026-12). v1.24.0 moved the
base checkpoint to 1214, v1.25.0 changed the depth, sequence cap and threshold
and installs the mHC tile and admission gate, and v1.26.0 moved the shipped
checkpoint to its MoonMath build. None presents a new full card. On that card
c12 was below c8 because the then-shipped cap of 8 queued four streams; that
was a property of that card's sequence cap, not a regression. The long-prefill
choice is now governed by the root fix's R8 clause; see [Decisions](DECISIONS.md).

## The API server can grow on a long-lived lane

The engine's API-server process has been observed at ~1.2 GiB after heavy
aborted long-prompt traffic, and at ~5.2 GiB on a node with ~300 MiB
reclaimable (FIXLOG 39). The engine keeps serving but the head's margin is
gone. **One cause is now a recipe kit:** the whole-prompt re-encode on
every turn, removed by `patches/ds41tokencache/` (FIXLOG 48) — on fresh
boots the front end's growth over three long sessions fell from roughly
half a GiB to roughly an eighth (measured on an alternate-weights build
under the concurrent-serving tier, with `--long-prefill-token-threshold`
at 1024, its alternate in the carded profile; the last card's profile used
2048, and v1.25.0 records 1024 with the R8 override). **The rest is
upstream-side growth, not a recipe kit.** With the cache on, a fresh boot's
margin still fell by about one and a half GiB in its first six hours of
traffic. Mitigation for a long-lived lane remains a restart at a quiet
point. The shipped profile also installs the idle trim and the front-door
admission gate; the trim returns freed pages and the gate delays entry while
`MemAvailable` is low, but neither removes the upstream growth.

## The literal-tokenization fix has deliberate limits

`patches/ds41escape/` restores the 1214 reference encoder's treatment of
client-written added-token spellings and the tool-result-only user turn. Two
differences remain. A literal image-placeholder spelling in message text is
ordinary text here while a real image part keeps its image token — the
reference rejects that spelling, while upstream vLLM main follows this
behavior. An escaped prompt also bypasses the tokenizer piece cache for that
request; ordinary prompts are unaffected. See
[`patches/ds41escape/README.md`](../patches/ds41escape/README.md) for the
complete limits and pins.

## Vision counting drifts at large batch sizes

Images are packed efficiently (96% image-cache hits in the carded runs), but
vision counting accuracy drifts when the batch is large. Keep vision requests
to modest batches when the count matters; text-only serving is unaffected.

## The front-door gate's low-water signal is not true headroom

`MemAvailable` can read 0 while `MemFree` is several GiB and the kernel is
still handing memory out. The memory-floor valve's true headroom is
Normal-zone `(pages free - min) × 4 KiB` from `/proc/zoneinfo`, while the boot
and preflight probes use
`MemFree + SReclaimable + (Active(file)+Inactive(file)-Unevictable)`.
The shipped front-door admission gate deliberately uses `MemAvailable` only
as a coarse trigger: while it is below the 1200 MiB floor, a new generation
request waits in a bounded loop with a 250 ms async poll for at most 180 s and is never
refused; `/health` and `/metrics` pass untouched, and an unreadable
`/proc/meminfo` delays nothing. The wait does not make the reading a headroom
measure, and on a kernel where the reading is 0 while memory is available
the gate can delay requests unnecessarily. Set `DS41_ADMIT=0` to disable it;
the boot shape check then proves the middleware absent.

## `/health` is liveness only

HTTP 200 means the listener is up and the engine answered its health probe,
not that generation works. `warm` sends one plain and one spec-shaped
request and checks the kit markers; `VALIDATION` 2/3/9 are the real
generation gates.

## `docker restart` is not a fresh boot

The runtime kits patch files inside the container's writable layer. A
`docker restart` keeps them, so it is not equivalent to `stop` + `start`;
use the wrapper's `start` for a fresh boot. This can show up as an
engine-identity gate failure after a restart.

## The L2 persistence set-aside is not a measured receipt

The prefetcher is worth ~5%; the 12 MB persisting-L2 set-aside was later read
as inert and was never A/B'd. It remains shipped as a small option; do not
count it as a gain.

## Manual alternates are not profiles

Changing the threshold, boost chunk, depth/sequence pair, mHC tile, sparknet
or adaptive verification is a hand-edit and a container recreation. There is
no `DS41_PROFILE` switch; the recipe deliberately has one shipped posture.

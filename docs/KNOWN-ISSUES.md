# Known issues

Current, honest caveats. None of these is a reason the lane is down; they are
the things a reader should know before treating a number as a promise.

## The public long-prefill and root-fix changes are carded

The **2048 threshold** and the **root fix** were shipped in `v1.17.0` and
carded on the published stack in 2026-12: a fresh boot of the clean
checkpoint measured the deep-fill wall, the arrival beside it, c1/c4/c8/c12
prose decode, the quality battery, the abort repro, and the root fix's
settle lines. The results are in
[`BENCHMARKS.md`](BENCHMARKS.md#public-stack-card-2026-12); the headline
numbers in the README are consistent with that boot. The c12 class is below
c8 because the shipped `MAX_NUM_SEQS=8` queues four streams; that is a
property of the shipped sequence cap, not a regression. The default remains
2048: the trade is better than 1024 for the stated posture.

## The API server can grow on a long-lived lane

The engine's API-server process has been observed at ~1.2 GiB after heavy
aborted long-prompt traffic, and at ~5.2 GiB on a node with ~300 MiB
reclaimable (FIXLOG 39). The engine keeps serving but the head's margin is
gone. **One cause is now a recipe kit:** the whole-prompt re-encode on
every turn, removed by `patches/ds41tokencache/` (FIXLOG 48) — on fresh
boots the front end's growth over three long sessions fell from roughly
half a GiB to roughly an eighth (measured on an alternate-weights build
under the concurrent-serving tier, with `--long-prefill-token-threshold`
at its manual alternate of 1024; this recipe ships 2048). **The rest is
upstream-side growth, not a recipe kit.** With the cache on, a fresh boot's
margin still fell by about one and a half GiB in its first six hours of
traffic. Mitigation is still a planned restart at a quiet point.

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

## `MemAvailable` is not usable on these boxes

It reads 0 while `MemFree` is ~3 GiB and the kernel is handing memory out.
Use `MemFree + SReclaimable + (Active(file)+Inactive(file)-Unevictable)` as
the recipe's tools do; do not add an admission gate on `MemAvailable`.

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

Changing the threshold, k=3/12, sparknet or adaptive verification is a
hand-edit and a container recreation. There is no `DS41_PROFILE` switch; the
recipe deliberately has one shipped posture.

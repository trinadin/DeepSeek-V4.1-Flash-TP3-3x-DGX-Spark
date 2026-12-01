# Known issues

Current, honest caveats. None of these is a reason the lane is down; they are
the things a reader should know before treating a number as a promise.

## The public long-prefill and root-fix changes await their end-to-end card

The **2048 threshold** and the **root fix** are shipped in `v1.17.0`. Their
component evidence is recorded (the threshold's fill/arrival trade and the
root fix's golden test), but this recipe's next boot is the full
end-to-end card of the pair: deep-fill wall, arrival, c1/c4/c8/c12, quality,
the abort repro, and one mixed prefill+decode step (the desk golden covers the
pure-prefill path). Treat the numbers in the README's TL;DR as the
component receipts until that card lands. The default remains 2048 because
the trade is strictly better than 1024 for the stated posture; it is not
waiting on a boot to be selectable.

## The API server can grow on a long-lived lane

The engine's API-server process has been observed at ~1.2 GiB after heavy
aborted long-prompt traffic, and at ~5.2 GiB on a node with ~300 MiB
reclaimable (FIXLOG 39). The engine keeps serving but the head's margin is
gone. Mitigation is a planned restart at a quiet point; this is a known
upstream-side growth, not a recipe kit.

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

# Decisions — why this one posture

The recipe ships **one** serving posture. This page records the choices that
are easy to second-guess, and the alternate that remains a manual edit.

## The long-prefill threshold is 2048

The admission clip is monotonic and the recipe picks the middle:

| threshold | cold ~350K fill | arrival beside it | what it is for |
|---|---:|---:|---|
| 0 (unclipped) | ~76 s | the whole fill | batch/deep work with no arrivals |
| **2048 (shipped)** | **~85 s** | **~1.8 s** (~15–20 s at the shipped boost) | the balanced default |
| 1024 | ~110 s | ~1 s | arrival-sensitive chat |

The 2048 point gives up ~0.8 s of arrival latency against 1024 and takes
~20% off the deep-fill wall, with no change to decode throughput, quality or
memory. The 0 and 1024 rows are the earlier serialized-prefill
measurements; the shipped profile has two prefill slots and the boost, so
re-measure before adopting an alternate. The alternates are documented in
[`ARCHITECTURE.md`](ARCHITECTURE.md); they are **manual edits, not profiles**.

## DSpark k=5 and `MAX_NUM_SEQS=8` stay the default

k=3 with 12 sequences buys ~10–15% more aggregate at 4–8 streams and ~500
tok/s at 12, but costs ~25–30% on counting-class single-stream. The default
is the interactive single-stream posture; the k=3/12 form is a documented
alternate, not a second shipped mode.

## The root fix is on

The stale-prefill reservation class is a real long-session failure mode: a
client disconnect during a deep prefill could leave a short request unable
to win a turn for minutes while the lane looked healthy. The kit is inert on
healthy traffic and one `DS41_ROOTFIX=0` away from stock. Its R8 input is
pinned at 4096 above the 2048 step budget, so the clause is inert in the
shipped posture.

## No API key, no TLS in the process

The engine listens on a management LAN under `--network host`. The recipe
keeps the listener simple and puts authentication/TLS in a reverse proxy when
exposure goes beyond that LAN. The wrappers and validation assume direct
access; a built-in key would require every gate, client example and curl to
carry it, for a service that is already expected to sit behind a proxy.

## Sparknet is optional and off

The one-shot transport is a real decode gain when armed, but it needs a
self-built fenced NCCL `.so` and a per-pair topology step. The default boot
must work on stock PYNCCL; the transport is an opt-in arm, documented in
[`ARCHITECTURE.md`](ARCHITECTURE.md).

## mHC is manual and not launcher-wired

The tile is a real ~1.9× projection gain at a 2048/8192 plan capacity. The
vendor geometry is selected only at exactly a 4096 plan; at the shipped 2048
step the fallback tile runs, so this kit would change the shipped tile if
installed. It remains an optional, launcher-unwired manual kit; wiring it into
the shipped profile would be a serving change and needs its own validation.

## Adaptive verification is off

It passed its gates but pays a memory cost and gains only at c8 (~+11%);
single-stream and memory are the shipped priorities. Off by default.

## The indexer logits budget stays at the engine default

`VLLM_SPARSE_INDEXER_MAX_LOGITS_MB=512` is the image default, not a lane-only
delta. 1024 was validated but reverted for headroom; leave it alone unless
your context/posture is different.

## KV is 4.8 GiB at the 2048 step

The pool is sized to keep the box interactive under a large reservation, not
to maximize token count. The step budget is the memory lever; the KV
reservation and the step budget are a pair.

## The image is digest-pinned

The tag can move; the digest cannot. The boot gate then pins the
engine-critical files, because runtime kits patch the image after the pull.
A newer nightly is not adopted until the gate and the carding pass.

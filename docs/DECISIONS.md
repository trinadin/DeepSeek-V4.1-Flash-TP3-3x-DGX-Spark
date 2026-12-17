# Decisions — why this one posture

The recipe ships **one** serving posture. This page records the choices that
are easy to second-guess, and the alternate that remains a manual edit.

## The long-prefill clip is set by the root-fix R8 clause

The shipped profile records `--long-prefill-token-threshold 1024`. The
root-fix kit's R8 priority-chunk clause raises the running-pass clip for
requests at priority<=0 (the default untagged request and higher) to
`VLLM_DS41_BOOST_CHUNK_TOKENS` (4096); the 2048 step budget then bounds it.
The literal 1024 binds explicitly batch-prioritized requests
(`X-Vllm-Priority >= 1`). To make the 1024 clip bind for ordinary traffic,
set the boost chunk to 1024; that is a different serving posture and needs
its own measurements. The earlier one-slot threshold comparison (the
2048-vs-1024 table) predates the two-slot, boost-on, R8 stack and is kept in
[Benchmarks](BENCHMARKS.md) only as history.

## DSpark k=3 with 12 sequences is the default

The shipped profile pairs DSpark k=3 with `MAX_NUM_SEQS=12`. In the
depth-dial measurements the pair buys roughly 10–15% more aggregate at 4–8
concurrent streams and holds single-stream prose about flat, while counting-
or repetition-style single-stream work loses roughly a quarter to a third.
That is the trade this recipe takes; k=5 with 8 sequences is the documented
counting-oriented alternate, not a second shipped mode. See
[Architecture](ARCHITECTURE.md#speculative-decode-the-shipped-default-and-the-depth-dial).

## The root fix is on

The stale-prefill reservation class is a real long-session failure mode: a
client disconnect during a deep prefill could leave a short request unable
to win a turn for minutes while the lane looked healthy. Its R8
priority-chunk input is 4096; with the 2048 step budget, the running-pass
clip for default-priority requests is the step budget rather than the
literal 1024 threshold (see above). Apart from that threshold interaction,
the settle path is inert on healthy traffic; `DS41_ROOTFIX=0` is the stock
scheduler.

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

## The mHC prefill tile is wired on

The kit changes only the mHC prefill projection's tiling; at the shipped
2048 step the fallback tile otherwise runs. v1.25.0 installs the kit after
the boot gate with `DS41_MHC_TILE=1`; the golden test runs the image's own
tuning predicates with the expected patched state, and the shape check
requires the patched state. Set `DS41_MHC_TILE=0` to run the stock fallback.
The projection-only measurement is recorded in the kit's README. The older
"manual only" status was true through v1.24.0; it is not current.

## The front-door admission gate is on

A new generation request is held while the API server's `MemAvailable` is
below 1200 MiB, polled every 250 ms in async sleeps, up to 180 s, and then
admitted. It never refuses, does not delay `/health` or `/metrics`, and
fails open if `/proc/meminfo` is unreadable. The shipped profile sets
`DS41_ADMIT=1`; set `DS41_ADMIT=0` to leave the stock app and prove the
middleware absent. `MemAvailable` is used only as a coarse low-water
trigger; the valve's true headroom is the Normal-zone free-minus-min reading,
and the boot probe uses its own reclaimable-memory formula. This gate is
distinct from the scheduler's long-prefill admission threshold.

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

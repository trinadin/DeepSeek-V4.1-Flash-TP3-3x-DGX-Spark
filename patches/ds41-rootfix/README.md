# ds41-rootfix — settle stale prefill reservations

A small scheduler fix for the failure mode where a client disconnects
mid-prefill and the next short request can sit at `num_computed_tokens == 0`
for a long time. It is part of the shipped posture (`DS41_ROOTFIX=1`).

## What it does

The scheduler's compute-share controller reserves a slot for a dispatched
prefill and only settles it when the quantum completes. If the request is
aborted before that completion, the reservation can remain outstanding:
`has_pending_reservations` then blocks the controller's normal self-heal, and
a later arrival never wins a prefill turn. The observed class persisted for
about fifteen minutes.

The kit makes anchored edits across three scheduler files on the pinned image:

- `vllm/v1/core/sched/compute_fairness.py` — `reset()` clears both
  reservation deques, and a new `settle_stale_prefill_reservations(reason)`
  drains reservations that can no longer be settled, subtracting each exactly
  as the healthy `record()` path would.
- `vllm/v1/core/sched/scheduler.py` — the `finish_requests` tail settles
  stale prefill reservations when a request finishes or aborts. In the
  synchronous engine loop `record()` has already run before abort processing,
  so an outstanding prefill reservation at this point is stale by
  construction.

It also carries the priority-chunk clause. At the shipped posture the
relevant env is already explicit:

```sh
DS41_ROOTFIX=1
VLLM_DS41_BOOST_CHUNK_TOKENS=4096
```

The shipped profile records a 1024 long-prefill threshold with a 4096 boost
chunk. R8 raises the running-pass clip for priority<=0 requests to 4096;
the 2048 step budget then bounds it, so the literal 1024 binds explicitly
batch-prioritized requests. To make the literal 1024 bind for ordinary
traffic, set `VLLM_DS41_BOOST_CHUNK_TOKENS=1024` and re-measure. The kit's
own fallback, when the variable is unset, stays 2048. See the comments in
`config/cluster.env`.

The other carried clauses are not enabled by this kit:
`VLLM_DS41_PAR1_REORDER` stays off in the shipped posture, and
`VLLM_DS41_TTFT_BOOST` ships on by the recipe's config since v1.23.0 (its
in-code default remains `0`).
Do not apply another scheduler-side kit over the same files.

## Install, verify, revert

The launcher mounts this directory at `/kit-rootfix` and runs the installer
after the boot gate and before `exec vllm serve` (a fresh container only).
To run it by hand:

```sh
python3 /kit-rootfix/install.py \
  --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --apply

python3 /kit-rootfix/install.py \
  --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --verify --expect patched
# every file line says "patched"; the final line says "verify: OK"

python3 /kit-rootfix/install.py \
  --vllm-root /usr/local/lib/python3.12/dist-packages/vllm --revert
```

The installer is exact-anchor (each anchor must occur once), compiles before
and after writing, writes atomically, and pins the pristine bytes. `--verify`
on an unpatched tree reports `original`; pass `--expect patched` (what the
launcher does) to make that a failure.

## Golden test

`golden_test.py` is torch-free and runs on a desk:

```sh
python3 golden_test.py --vllm-root /path/to/vllm
```

It fails on the stock module (no settle method) and passes on the patched
module. In-container it exercises the leak, multi-drain, reset-drain,
no-op, healthy-WFQ, scheduler wiring and reorder cases. The launcher runs it after applying (the text checks assert the patched
scheduler markers).

## What this is not

- It is not a throughput or quality change. Its R8 priority-chunk clause
  works with the long-prefill threshold as described above; the settle path
  does nothing on healthy traffic.
- It does not require a restart; a fresh container is required because the
  module is imported at startup.
- It does not replace the memory-floor valve, the session-prefix pin, or the
  scheduler's decode-aware policy.
- The desk golden covers the pure-prefill path; the first boot after a change
  should include one mixed prefill+decode step beside the abort repro.

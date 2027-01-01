# Troubleshooting

Start with the reference's own diagnostics: `bin/spark doctor` for the site,
image and model, and `bin/spark --cluster-config <profile> doctor --live` for a
running deployment. Read the start plan and the last engine log lines before
changing a setting.

## Kernel or page-size warning/refusal

The layer records `7.0.0-1027-nvidia` with 4096-byte pages on all three nodes.
The reference warns on a uniform kernel release/page mismatch and refuses a
start when the nodes differ in kernel or page size. Check all three:

```sh
uname -r
getconf PAGESIZE
```

Do not edit the recorded release to silence the warning unless the new kernel
has been checked across the triangle. A uniform 64 KiB node is a warning on
this check, not a hard refusal, but it is the 64 KiB/memory-saver path, not
this layer's validated 4 KiB path.

## Model missing or wrong path

The model must be a full native snapshot at
`{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath` on every node.
`bin/spark doctor --live` warns when the model or a required file is absent.
`{home}` is the SSH user's home from `config/nodes.json`; a different user or a
different snapshot name fails the mount or the first serve argument.

## Image missing or content mismatch

The local build creates `spark-ds41f:exp-v116-r1`; it is not pulled from a registry. If
a node lacks the image, run `build image --apply` on the head and `cluster sync
--apply`. A content mismatch across nodes is a real failure: rebuild or re-sync
rather than using an image from a different reference commit or a different
build. Image IDs can differ across nodes while content matches; trust the
reference's content check, not the local ID.

## Start refuses because an engine is live

`cluster start` refuses to change the shape of a running engine unless
`--change-shape` is passed, and refuses to replace a container with a different
name. Use the profile that started the running engine for `cluster stop`, then
start the layer. `--replace` replaces only the profile's own container; another
name serving on the GPUs is reported and must be stopped by its own profile.

## Port 8600 is busy

Stop the deployment with the layer profile, then start it again. A stale
container from a previous name can hold the port; `docker ps` shows it and
`docker logs` identifies it. Do not run two engines on one head.

## Memory layer did not arm

Expected in the API server log:

```text
[ds41layer] admission armed ...
[ds41layer] trim armed ...
```

If either is missing, check that `cache/layer` is present on the node and the
container has the mounts `/opt/ds41-layer` and
`/usr/local/lib/python3.14/dist-packages/ds41layer.pth`, and that the arm has
`DS41_ADMIT=1`/`DS41_TRIM=1` in `container.environment`. The layer is not staged
automatically: copy `layer/` to `cache/layer` before the first start (and again
when the recipe changes). A `.pth` import error prints a Python site warning
and the layer does not arm; the container still serves, so read the startup log
rather than `/health` alone. The layer is fail-open by design; a start without
the layer lines is not the qualified posture. The worker containers' PID 1
arms the trim too; only the head builds the API app and logs admission armed.

If `admission armed via wrapper` appears, that is expected: the reference's
`sagemaker_standards_bootstrap` has already built the middleware stack, so the
layer wraps the ASGI app instead of adding middleware. Requests pass through
the wrapper.

## Guard kills on load

The **1 GiB steady guard** acts on host-available memory, with a **2 GiB warning
line**; the startup guard is 2 GiB. A memory-pressure kill is usually the
tokenizer or the API server, not the KV pool. The old 2 GiB steady guard was
too high for a normal four-request burst and killed the lane at about 1.95 GiB
available, about 52 MiB under the line; 2.1.0 re-based it to 1 GiB and
restored the 1.x admission, trim and valve. If a rank is killed:

1. Read the node's memguard journal for the threshold and time. A kill reads
   `killing ds41-flash-tp3 during steady: MemAvailable ... below ...`; a
   warning is logged only and does not kill.
2. Read the container log for `[ds41layer]` trim/hold lines and the valve log
   on the head. If a trim returned little and no valve drop was logged, the
   margin is held by process memory rather than clean cache. Available memory
   and true headroom are different readings: the guard acts on available
   memory, the valve on true headroom; the validation's available-memory trough
   was about 2.3 GiB while true headroom dipped to about 0.7 GiB and the valve
   recovered about 1.3 GiB.
3. Check the head/worker headroom and whether a four-request or larger burst
   was in flight. Restart with the same profile; do not lower the KV pool for
   a host-memory margin (the same measurement at two pool sizes), and do not
   raise the guard beyond the memory layer's protection without a new measurement.
4. The guard is per-node and independent; a guard stop on any node makes the
   rank exit and `/health` fail. `cluster start` reinstalls the guards.

## A request never answers or is cut short

- A 1M prompt needs a `max_tokens` large enough for the model's reasoning plus
  the answer; 32 tokens often ends inside the thinking block. The answer may be
  in `reasoning` rather than `content` when thinking is on.
- A request that arrives when MemAvailable is below the admission floor
  (1400 MiB) — or below the floor plus the active reservations in flight,
  including the arrival's own, plus the bounded retention ledger — is queued in
  the event loop; the oldest waiter whose own reserve fits is admitted even if
  the head does not fit. Each head aged 300 s gets one priority relief decision
  at a floor up to 185 MiB lower (1215 MiB), usable while active reservations
  still fit the same accounting; the depth is clamped for small idle heads. At
  1800 s without room the
  layer answers JSON 503 `admission_timeout` with `Retry-After: 5` and adds no
  reservation. Each admitted chat request reserves 80 MiB per MiB of request
  body (capped at 1024 MiB; missing Content-Length takes the maximum). When a
  request waits, the layer also calls malloc_trim directly, at most once per
  5 s. The layer logs `held a request ... ms` (throttled) with the in-flight
  reserve, its own reservation and the mode (`fifo`, `backfill` or `relief`).
  `/health` and `/metrics` answer during the hold; GET `/v1/admission` shows
  the live waiters, cumulative wait/timeout counters and scheduler counters.
  A very long hold is a signal that the node is under memory pressure; see
  the guard section.
- `/health` can answer while a rank is dead after a guard stop; check
  `docker inspect` and the engine log.
- A prompt over 1,048,576 tokens fails at admission; the concurrency test uses
  five full-1M requests and sixteen ~335K requests, not sixteen full-1M ones.
- A failed start may leave some ranks running; stop with the profile and start
  again rather than launching a second engine.

## Valve not dropping / reclaim failures

The head valve logs its start line and any drop to the user journal and its own
log. Check `systemctl --user is-active mem-floor-valve.service` as the serving
user and read the valve log. A `RECLAIM FAILED` line means
`/usr/local/sbin/vm-drop-caches` is missing, not executable, or not allowed
under `sudo -n`; test it by hand. A drop that recovers less than the valve's
minimum doubles the wait, up to the maximum gap; it does not drop on every
poll. The valve is a cache helper: if the true-headroom margin is held by
process memory, the drop cannot recover it and the layer/admission/guard ladder
is what protects the lane.

## Image build

The build is native and runs on the head; allow time for it. `build prepare`
resolves the pinned source; `build image --apply` builds; `cluster sync
--apply` distributes the image and checkout. A failed build leaves the old
image in place; do not mix old and new content across nodes. The reference
setup guide carries the build prerequisites and current disk requirement.

## Old 1.x files

If a command mentions `start-tp3-fork.sh`, `cluster.env` or
`ds41-flash-tp3-up`, it belongs to the 1.x b12x path. The 2.1.x deployment uses
`bin/spark` and `config/serving-reference-1m-4k.local.json`. Running the old
launcher beside the reference stack is a second engine on the same GPUs; use
one stack at a time. The restored `tools/mem-floor-valve.sh`,
`tools/vm-drop-caches`, `tools/mem-floor-valve.service` and
`tools/test-mem-floor-valve.sh` are current 2.1.0 files, not the archived 1.x
helpers.

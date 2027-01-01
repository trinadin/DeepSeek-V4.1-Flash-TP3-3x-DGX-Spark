# Memory layer

Small runtime protections for the reference serving stack, loaded by a
`.pth` site hook in each container (the head's API server and the worker
containers). They close the gap between the reference's steady memguard and
normal request bursts without changing the engine, scheduler, KV pool or
tokenizer. A small engine guard is installed in the workers after fork (and in
the worker containers' PID 1 through a role watcher).

| file | role |
|---|---|
| `ds41layer.py` | front-door admission and API-server `malloc_trim`; engine-guard install and worker-PID-1 role watcher |
| `ds41engine.py` | DSpark copy-draft `copy_alloc` boundary slice guard; after-fork install |
| `ds41layer.pth` | adds `/opt/ds41-layer` to the Python path and imports the module at site startup |
| `test_ds41layer.py` | unit tests for the hook and admission logic; needs no container, GPU or vLLM |
| `test_ds41engine.py` | unit tests for the copy-slice guard; no container, GPU or vLLM |

## What runs

- **Front-door admission** (`DS41_ADMIT=1`, default on). A new generation
  request (`/v1/chat/completions`, `/v1/completions`, `/v1/responses`) joins a
  FIFO waiter queue and polls until `MemAvailable` is at least
  `DS41_ADMIT_FLOOR_MIB` plus the reservations of every request in flight,
  including the arriving request's own, or until `DS41_ADMIT_MAX_WAIT_S` expires. On expiry the request gets
  a JSON **503 `admission_timeout`** with `Retry-After: 5` and adds no
  reservation. Each admitted request reserves
  `DS41_ADMIT_RESERVE_PER_MIB` MiB per MiB of `Content-Length` (this recipe
  configures 80; library default 256), capped at `DS41_ADMIT_RESERVE_MAX_MIB`;
  a missing Content-Length uses the maximum.
  `_admitting_inflight_mib` is incremented atomically after the wait and
  released in `finally`; a cancelled waiter removes its queue token. `/health`,
  `/metrics` and the model list are never held. The wait is in the event loop
  (`asyncio.sleep`), not a blocking sleep. **GET `/v1/admission`** bypasses the
  queue and returns the floor/reservation settings, current `waiters`,
  `inflight_reserve_mib`, `busy_count`, cumulative `wait_count`/`timeout_count`
  and `longest_wait_ms`, plus the retention fields (`retention_alpha`,
  `retention_max_mib`, `retention_mib`, `retention_entries`,
  `retention_peak_mib`, `retention_charged_mib`, `retention_retired_mib`,
  `retention_evicted_mib`) and the scheduler fields (`backfill_enabled`,
  `relief_mib`, `relief_after_s`, `backfill_admits`, `relief_admits`,
  `relief_active_enabled`, `relief_active_admits`, `aged_gate_enabled`,
  `head_gate_s`, `gate_blocks`, `head_wait_s`, `head_reserve_mib`).
- **Work-conserving backfill and aged-head relief** (`DS41_ADMIT_BACKFILL`,
  default 0 = off; this recipe sets 1; `DS41_ADMIT_FLOOR_RELIEF_MIB`, default
  0; this recipe sets 185; `DS41_ADMIT_RELIEF_AFTER_S`, default 300;
  `DS41_ADMIT_RELIEF_ACTIVE`, default 0; this recipe sets 1). With backfill
  on, the oldest waiter whose own reservation fits the floor, active
  reservations and retention ledger is admitted; a non-fitting head no longer
  blocks smaller requests behind it. A head aged at least the relief age gets
  one priority relief decision at a floor reduced by the relief amount if it
  fits there but not at the normal floor. With `RELIEF_ACTIVE` on, this does
  not require an idle lane: every active reservation and the ledger remain in
  the arithmetic. The depth is clamped to
  `min(relief, 100 + active + head.reserve)` so a small idle head keeps the
  old relief-100 minimum; large heads and requests that can share the reduced
  floor get the full benefit. The admission log records the request's own
  reserve and mode (`fifo`, `backfill` or `relief`).
- **Optional aged-head drain gate** (`DS41_ADMIT_AGED_GATE`, default 0;
  `DS41_ADMIT_HEAD_GATE_S`, default 1200; requires backfill and relief). Once
  the head is aged, not normal-fit and relief-feasible after active work
  drains, younger backfills pause until the head is admitted, becomes
  normal-fit, times out, or A falls below relief feasibility. This recipe
  leaves the gate off because mixed-load simulation showed it shifted
  timeouts onto small/mid requests under overload.
- **Retention reservation** (`DS41_ADMIT_RETENTION_ALPHA`, default 0 = off;
  this recipe sets 0.10, maximum 32 MiB). While a request is in flight its
  body-based reservation is the active charge. When the response ends, the
  active reservation is subtracted and `alpha` of it enters a FIFO retention
  ledger; the same request is never charged both at once. Admission requires
  `MemAvailable >= floor + active reservations + retained ledger + arriving
  reservation`. Oldest entries are released up to
  `min(MemAvailable rise, allocator-freed MiB)` after a trim when that credit
  is at least `DS41_ADMIT_RETENTION_RECOVER_MIB` (zero credit if a completion
  counter changed during that trim), or up to the rise above the
  idle low-water mark after `DS41_ADMIT_RETENTION_IDLE_S` seconds with the
  engine idle and no admitted request in flight. If no recovery occurs, old
  entries roll off partially or fully as needed to fit the newest charge; the
  ledger never exceeds its cap. The ledger is conserved:
  `retention_charged_mib = retention_mib + retention_retired_mib +
  retention_evicted_mib`.
- **Waiter-triggered trim** (`DS41_TRIM_WAIT_S=5`, default on when trim is
  enabled). When a generation request is waiting for the floor or in-flight
  reservations, `_trim_for_waiter()` calls the same `malloc_trim(0)` directly,
  at most once per 5 s, then rechecks room in the same loop. The background
  trim thread below is unchanged.
- **API-server trim** (`DS41_TRIM=1`, default on). A daemon thread calls
  `malloc_trim(0)` when the engine has been idle for a quiet spell, and at most
  once per `DS41_TRIM_FORCE_S` while few requests are running. It returns pages
  glibc has freed but not given back to the kernel. A no-op on allocators
  without `malloc_trim`.
- **Copy-draft boundary slice** (`DS41_COPY_SLICE=1`, default on). Adaptive
  verification can choose a zero draft budget and send sampling down a
  one-token path whose count is padded to the CUDA-graph row count (e.g. 60)
  while the request mapping has fewer rows (e.g. 58). TileLang's
  `copy_alloc` kernel shares one request dimension, so the guard slices the
  count, verified and cut inputs at that boundary. The padded count is kept
  for the other consumers (they still expect it). The guard is installed by
  `os.register_at_fork` in forked workers; a role watcher in worker PID 1
  installs it once vLLM sets `Worker_TP`, while the head API server and
  EngineCore stay free of the early TileLang import.
- Admission and trim run only in PID 1 of each container. Admission takes
  effect where the API app is built (the head's API server); the trim also
  arms in the worker containers' PID 1, where it has no request metric and
  falls back to an idle trim. Renderer/worker child processes load the module
  but do nothing. All are fail-open: a broken hook, missing `malloc_trim`,
  unreadable `/proc/meminfo` or unavailable metrics cannot stop a boot or cause
  a refusal. One log line each at arm time, then one line per logged trim or
  held request; idle trims and trims below the log thresholds are silent, and
  hold lines are throttled.

## Mount

The recipe's configuration mounts the layer from the reference checkout's
git-ignored `cache/layer` directory:

```
{checkout}/cache/layer                          -> /opt/ds41-layer                       (ro)
{checkout}/cache/layer/ds41layer.pth            -> /usr/local/lib/python3.14/dist-packages/ds41layer.pth (ro)
```

Copy the layer files (including `ds41engine.py`) into `cache/layer` before
starting. The directory mount makes the engine module importable from
`ds41layer.py`. The Python path is the one in
the pinned image; change it only if the image's Python minor version changes.

## Environment

| variable | default | meaning |
|---|---|---|
| `DS41_ADMIT` | `1` | front-door admission on/off |
| `DS41_ADMIT_FLOOR_MIB` | `1500` | hold new generation requests below this MemAvailable (MiB); the recipe config sets 1,400 |
| `DS41_ADMIT_MAX_WAIT_S` | `180` | longest hold; on expiry answer JSON 503 with `Retry-After: 5` and hold no reservation; the recipe config sets 1,800 |
| `DS41_ADMIT_POLL_MS` | `250` | poll interval while held |
| `DS41_ADMIT_RESERVE_PER_MIB` | `256` | MiB of headroom reserved per MiB of request body while admitted; this recipe sets `80` |
| `DS41_ADMIT_RESERVE_MAX_MIB` | `1024` | ceiling for one request reservation; also the missing-Content-Length fallback |
| `DS41_ADMIT_RETENTION_ALPHA` | `0` | fraction of a completed request's active reservation moved to the FIFO retention ledger; this recipe sets `0.10` (0 disables) |
| `DS41_ADMIT_RETENTION_MAX_MIB` | `32` | ceiling for the whole retention ledger; this recipe leaves it `32` |
| `DS41_ADMIT_RETENTION_RECOVER_MIB` | `32` | minimum MemAvailable rise (MiB) credited to a trim or sustained idle recovery before retained charges are retired |
| `DS41_ADMIT_RETENTION_IDLE_S` | `60` | seconds an idle rise above low-water must be sustained before idle recovery retires the oldest retained charges |
| `DS41_ADMIT_BACKFILL` | `0` | admit the oldest fitting waiter behind a non-fitting head; this recipe sets `1` |
| `DS41_ADMIT_FLOOR_RELIEF_MIB` | `0` | maximum floor reduction (MiB) for an aged head's priority relief; this recipe sets `185` (floor 1,215) |
| `DS41_ADMIT_RELIEF_AFTER_S` | `300` | minimum head wait before priority relief is eligible |
| `DS41_ADMIT_RELIEF_ACTIVE` | `0` | allow relief while active reservations still fit the same accounting; this recipe sets `1` |
| `DS41_ADMIT_AGED_GATE` | `0` | pause younger backfills once a starved head is aged and relief-feasible after active work drains; this recipe leaves it off |
| `DS41_ADMIT_HEAD_GATE_S` | `1200` | head age at which the optional gate can engage (never before the relief age) |
| `DS41_TRIM` | `1` | API-server trim on/off |
| `DS41_TRIM_FORCE_S` | `120` | forced trim interval while at most `DS41_TRIM_FORCE_MAX_RUNNING` requests run; this recipe sets `60` |
| `DS41_TRIM_FORCE_MAX_RUNNING` | `2` | running-request ceiling for a forced trim; this recipe sets `64` |
| `DS41_TRIM_POLL_S` | `10` | trim thread poll interval |
| `DS41_TRIM_WAIT_S` | `5` | when admission is waiting, allow one immediate malloc_trim attempt per this interval |
| `DS41_TRIM_IDLE_POLLS` | `3` | quiet polls before an idle trim |
| `DS41_COPY_SLICE` | `1` | enable the copy-draft boundary slice guard (recipe config sets 1) |
| `DS41_TRIM_LOG_MIN_MIB` | `8` | minimum idle trim return worth a log line |
| `DS41_TRIM_FORCE_LOG_MIN_MIB` | `1` | minimum forced trim return worth a log line |

The code defaults are 1,500 MiB / 180 s (trim defaults 120 s / running ceiling 2; this recipe sets 60 / 64). The recipe config overrides them to 1,400 MiB / 1,800 s. Reservation defaults are 256 MiB/MiB capped at 1024 MiB (this recipe sets 80). Retention is off by default (`alpha=0`); this recipe enables `alpha=0.10` with a 32 MiB cap, 32 MiB recovery threshold and 60 s idle sustain. Backfill is off by default and relief defaults to 0 MiB; this recipe enables backfill, relief 185 MiB after 300 s, and relief-active, with the gate off. Lower
`DS41_ADMIT_FLOOR_MIB` only above the steady memguard line; the floor is a
pause, not a kill. The 64-sequence run logged six 2 GiB warnings and four
valve drops while trims continued at 16 and 64 running; no OOM or kill.

## Test

```
python3 layer/test_ds41layer.py
python3 layer/test_ds41engine.py
```

The layer tests set `DS41_LAYER_TEST=1` and `DS41_LAYER_NO_APP=1`, so they
exercise the middleware and hook without importing vLLM or starting a thread.
The layer suite has 48 tests, including the backfill, active-relief, depth-clamp
and optional gate cases, plus the disabled-by-default equivalence path.
The engine test fakes the TileLang copy kernel and checks the 60-vs-58 shape,
the untouched matching/None cases and idempotent install.

## Observed behaviour

The layer is deliberately small. In the memory-layer validation it armed both
paths and added no measurable cost to the paired single/four/eight-stream
decode comparisons; the trim lines report returned MiB and milliseconds. Six
forced trims returned about half a gigabyte in total; admission held no
request and the 2 GiB warning line was not reached. The larger measured parts
of the memory fix were the reference memguard's 1 GiB steady / 2 GiB warning
setting and the head valve, which tripped at about 0.7 GiB true headroom and
recovered about 1.3 GiB; the layer adds a pause before a burst and returns
freed pages during a long session. See [`../docs/ARCHITECTURE.md`](../docs/ARCHITECTURE.md),
[`../docs/CONFIGURATION.md`](../docs/CONFIGURATION.md) and
[`../docs/VALIDATION.md`](../docs/VALIDATION.md).

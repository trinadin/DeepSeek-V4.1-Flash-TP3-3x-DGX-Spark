# Memory layer

Two small runtime protections for the reference serving stack, loaded by a
`.pth` site hook in PID 1 of each container (the head's API server and the
worker containers). They close the gap between the reference's steady memguard
and normal request bursts without changing the engine, scheduler, KV pool or
tokenizer.

| file | role |
|---|---|
| `ds41layer.py` | front-door admission and API-server `malloc_trim` |
| `ds41layer.pth` | adds `/opt/ds41-layer` to the Python path and imports the module at site startup |
| `test_ds41layer.py` | unit tests for the hook and admission logic; needs no container, GPU or vLLM |

## What runs

- **Front-door admission** (`DS41_ADMIT=1`, default on). When free memory is
  below `DS41_ADMIT_FLOOR_MIB`, a new generation request (`/v1/chat/completions`,
  `/v1/completions`, `/v1/responses`) waits in short async sleeps until the
  floor is reached or `DS41_ADMIT_MAX_WAIT_S` expires. It never refuses a
  request; `/health`, `/metrics` and the model list are never held. The wait is
  in the event loop (`asyncio.sleep`), not a blocking sleep.
- **API-server trim** (`DS41_TRIM=1`, default on). A daemon thread calls
  `malloc_trim(0)` when the engine has been idle for a quiet spell, and at most
  once per `DS41_TRIM_FORCE_S` while few requests are running. It returns pages
  glibc has freed but not given back to the kernel. A no-op on allocators
  without `malloc_trim`.
- Both arms run only in PID 1 of each container. Admission takes effect where
  the API app is built (the head's API server); the trim also arms in the
  worker containers' PID 1, where it has no request metric and falls back to an
  idle trim. Renderer/worker child processes load the module but do nothing.
  Both are fail-open: a broken hook, missing `malloc_trim`, unreadable
  `/proc/meminfo` or unavailable metrics cannot stop a boot or cause a
  refusal. One log line each at arm time, then one line per logged trim or
  held request; idle trims and trims below the log thresholds are silent, and
  hold lines are throttled.

## Mount

The recipe's configuration mounts the layer from the reference checkout's
git-ignored `cache/layer` directory:

```
{checkout}/cache/layer                          -> /opt/ds41-layer                       (ro)
{checkout}/cache/layer/ds41layer.pth            -> /usr/local/lib/python3.14/dist-packages/ds41layer.pth (ro)
```

Copy the pair into `cache/layer` before starting. The Python path is the one in
the pinned image; change it only if the image's Python minor version changes.

## Environment

| variable | default | meaning |
|---|---|---|
| `DS41_ADMIT` | `1` | front-door admission on/off |
| `DS41_ADMIT_FLOOR_MIB` | `2000` | hold new generation requests below this MemAvailable (MiB); the recipe config sets 2,000 |
| `DS41_ADMIT_MAX_WAIT_S` | `180` | longest hold; the request then proceeds even below the floor |
| `DS41_ADMIT_POLL_MS` | `250` | poll interval while held |
| `DS41_TRIM` | `1` | API-server trim on/off |
| `DS41_TRIM_FORCE_S` | `60` | forced trim interval while at most `DS41_TRIM_FORCE_MAX_RUNNING` requests run |
| `DS41_TRIM_FORCE_MAX_RUNNING` | `64` | running-request ceiling for a forced trim |
| `DS41_TRIM_POLL_S` | `10` | trim thread poll interval |
| `DS41_TRIM_IDLE_POLLS` | `3` | quiet polls before an idle trim |
| `DS41_TRIM_LOG_MIN_MIB` | `8` | minimum idle trim return worth a log line |
| `DS41_TRIM_FORCE_LOG_MIN_MIB` | `1` | minimum forced trim return worth a log line |

The code defaults match the recipe env (2,000 / 60 / 64). Lower
`DS41_ADMIT_FLOOR_MIB` only above the steady memguard line; the floor is a
pause, not a kill. The 64-sequence run logged six 2 GiB warnings and four
valve drops while trims continued at 16 and 64 running; no OOM or kill.

## Test

```
python3 layer/test_ds41layer.py
```

The tests set `DS41_LAYER_TEST=1` and `DS41_LAYER_NO_APP=1`, so they exercise
the middleware and hook without importing vLLM or starting a thread.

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

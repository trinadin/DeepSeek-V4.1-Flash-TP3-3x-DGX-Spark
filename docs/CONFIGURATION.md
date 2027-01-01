# Configuration

The recipe contributes three config files, a memory layer and a host valve:

| file | role |
|---|---|
| `config/nodes.json` | the three-node site map: SSH user, management names/addresses, management interfaces, RoCE HCAs and link subnets |
| `config/site.json` | the default shape (`tp3-triangle`) and the site-wide fan-control switch |
| `config/serving-reference-1m-4k.local.json` | the serving layer; extends the reference's `config/cluster.json` and `tp3-triangle` |
| `layer/` | `.pth` site hook for front-door admission and API-server trim (mounted into the container) |
| `tools/mem-floor-valve.sh`, `tools/vm-drop-caches`, `tools/mem-floor-valve.service` | the head page-cache valve and its root helper |

The reference reads the configs by name. `bin/spark` commands that act on the
site take the profile explicitly before the subcommand:

```sh
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster start --apply ...
```

Copy `layer/` to the reference checkout's git-ignored `cache/layer` before
starting; the arm mounts it at `/opt/ds41-layer` and
`/usr/local/lib/python3.14/dist-packages/ds41layer.pth`. See
[`../layer/README.md`](../layer/README.md) for the layer switches.

## Site map (`nodes.json`)

The example uses placeholders:

- `ssh_user`: `YOURUSER` — replace with the account that owns the model, can
  SSH to all three nodes without a prompt and has passwordless `sudo`.
- `name`: `spark-head`, `spark-a`, `spark-b` — replace with names resolvable
  from the head, or use the management addresses.
- `management_ip`: `192.168.0.10`, `.11`, `.12` — replace with the site's
  addresses for the three nodes.
- `head`: `true` on the first node only.
- `management_interface`: `enP7s7` — the interface that carries the management
  addresses.
- `rank`: 0, 1, 2.
- `roce_peer_hcas` and `roce_subnets`: the directed RoCE map. The example follows
  the three-node triangle: each rank has two HCAs, one per peer, with three
  point-to-point links (one shared subnet per link). `rocep1s0f0` and
  `rocep1s0f1` are the two RoCE devices on each node; `10.77.x.0/24` are
  placeholders for the link addressing. Replace them with the site's actual
  devices and link subnets; the reference's `sparknet topology discover` (or
  the reference's topology/site commands) can derive a node map from the
  cabling.

The reference's `bin/spark doctor` reports mismatches before a boot; fix the map
rather than forcing a start. All three nodes must agree on the management
interface, kernel and page size, and the image content.

## Shape and site (`site.json`)

```json
{
  "shape": "tp3-triangle",
  "set": {"host": {"fan_control": false}}
}
```

The shape name selects the reference's triangle topology. `fan_control` is set
to `false` because not every host runs the reference's fan-floor control; the
reference skips the fan checks when false. The layer's `extends.config` points
at `config/cluster.json` and `extends.shape` at `tp3-triangle`, so it inherits
the reference's transport, NCCL and scheduler defaults and overrides only the
fields listed below.

## Serving layer (`serving-reference-1m-4k.local.json`)

| section | value | why |
|---|---|---|
| `model` | `v41-flash-1214-moonmath` | selects the model entry |
| `models.v41-flash-1214-moonmath.hub` | `{home}/models` | `{home}` is the SSH user's home on each node; the reference mounts it as `/hub` in the container |
| `snapshot` | `deepseek-v4.1-flash-1214-uncensored-moonmath` | directory name under `{home}/models` on every node |
| `sizing.max_model_len` | 1048576 | full 1M context |
| `sizing.max_num_seqs` | 64 | 64 concurrent sequences (the bootable cap at the 2 GiB startup guard) |
| `sizing.max_num_batched_tokens` | 4096 | batch step for prefill/decode balance |
| `sizing.kv_cache_memory_bytes` | 5268045824 | KV budget; the engine reports 5,485,052 tokens |
| `sizing.prefix_cache_retention_interval` | 512 | retained prompt-cache prefix |
| `host.memguard_gib` | **1** | steady kill line on each node |
| `host.memguard_warn_gib` | **2** | steady warning line; reports only, never kills |
| `host.startup_memguard_gib` | **2** | startup guard on each node |
| `host.startup_memguard_interval_seconds` | 30 | startup-guard sample interval (short graph-capture dips are not kills) |
| `host.memguard_interval_seconds` | 30 | steady-guard sample interval |
| `host.kernel.release` | `7.0.0-1027-nvidia` | validated stock 4 KiB kernel |
| `host.kernel.page_size` | 4096 | page size |
| `host.kernel.memory_saver_required` | false | the layer uses the 4 KiB path, not the 64 KiB memory saver |
| `container.name` | `ds41-flash-tp3` | container name; matches the API examples and logs |
| `container.mounts` | `cache` rw, `cache/layer` at `/opt/ds41-layer` ro, `cache/layer/ds41layer.pth` into site-packages ro | the reference's base `/cache` mount plus the memory layer and its `.pth` |
| `environment` | `DS41_ADMIT=1`, `DS41_ADMIT_FLOOR_MIB=1400`, `DS41_ADMIT_RESERVE_PER_MIB=80`, `DS41_ADMIT_MAX_WAIT_S=1800`, `DS41_ADMIT_POLL_MS=250`, `DS41_ADMIT_RETENTION_ALPHA=0.1`, `DS41_ADMIT_RETENTION_MAX_MIB=32`, `DS41_ADMIT_RETENTION_RECOVER_MIB=32`, `DS41_ADMIT_RETENTION_IDLE_S=60`, `DS41_ADMIT_BACKFILL=1`, `DS41_ADMIT_FLOOR_RELIEF_MIB=185`, `DS41_ADMIT_RELIEF_AFTER_S=300`, `DS41_ADMIT_RELIEF_ACTIVE=1`, `DS41_ADMIT_AGED_GATE=0`, `DS41_ADMIT_HEAD_GATE_S=1200`, `DS41_TRIM=1`, `DS41_TRIM_FORCE_S=60`, `DS41_TRIM_FORCE_MAX_RUNNING=64`, `DS41_TRIM_POLL_S=10`, `DS41_TRIM_IDLE_POLLS=3`, `DS41_COPY_SLICE=1` | memory-layer switches; see `layer/README.md` |
| `deployment.ready_url` | `http://127.0.0.1:8600/v1/models` | readiness target used by the reference |
| `serve_args` | see below | complete launch arguments |

### Serve arguments

The complete list is in the layer file. The parts a reader is most likely to
change:

- `--served-model-name uncensored main deepseek-v4.1-flash` — the three IDs
  returned by `/v1/models`. The first is the stock name; `main` is the stable
  alias for clients; `deepseek-v4.1-flash` is the model name carried from
  earlier releases. Keep the same order unless the clients change.
- `--port 8600` — the serving port; if it changes, update `deployment.ready_url`
  and every client URL.
- `--max-model-len 1048576`, `--max-num-seqs 64`, a sparse 13-size `cudagraph_capture_sizes` ladder ending at 96 rows,
  `--max-num-batched-tokens 4096`, `--long-prefill-token-threshold 3072`, `--kv-cache-memory-bytes 5268045824`,
  `--max-parallel-prefills 1` — the shape.
- `--speculative-config` — DSpark k=5 adaptive verification.
- `--renderer-num-workers 1` — the tokenizer thread setting. Raising it lets
  tokenization run in parallel but raises the memory peak on concurrent 1M
  requests; the earlier multi-worker tests exceeded the old 2 GiB steady guard
  on the five-request wave. One worker keeps the peak bounded and the decode
  and prefill throughput at reference parity.
- `--limit-mm-per-prompt {"image":67}` and `--mm-processor-cache-gb 0` — the
  reference's multimodal fields. Text validation does not exercise vision.
- `--override-generation-config {"temperature":1.0,"top_p":1.0}` — the default
  sampling carried by the reference launch.

## Changing the model

The layer mounts `{home}/models` at `/hub` and the first serve argument names the
snapshot. To switch to another 1214 build:

1. Put the full snapshot under `{home}/models/<new-snapshot>` on all three
   nodes.
2. Change `models.<name>.snapshot` and the first `serve_args` entry (and the
   `sizing`/`serve_args` fields if the new checkpoint needs a different shape).
3. Restart with the profile and `--change-shape --replace` if the command
   changed.

The checkpoint must stay on every node; the reference's container mount is
per-node, not a network share.

## Kernel, guards and memory

The layer records and was validated on kernel `7.0.0-1027-nvidia` with
4096-byte pages on all three nodes. The reference warns on a uniform kernel
release/page mismatch and refuses a start when the nodes differ in kernel or
page size. Do not edit the recorded release to silence the warning unless the
new kernel has been checked on all three nodes; a uniform 64 KiB node is a
warning on this check, not a hard refusal, but it is not the validated path.

The guard values are host-available memory floors enforced by the reference's
per-node memguard units. The startup guard is **2 GiB** for the 64-sequence 4 KiB shape; it must exceed
the steady guard, and the 64-sequence startup transient needs this floor
(80–224 sequences and a 16,384 batch dipped to about 1.5–2.1 GiB). The steady
guard is **1 GiB** with a **2 GiB warning line**. The old 2 GiB steady line killed the lane under a
normal four-request burst; the 1 GiB line is below that event and close to the
1.x true-headroom tolerance, while the warning line restores an early signal
without a kill. The validation's `MemAvailable` trough was about 2.3 GiB,
above the warning line; the 64-sequence run is tighter (six warnings, four drops,
lowest true headroom about 0.66 GiB, about 1.5 GiB recovered). The admission floor is 1,400 MiB with a 1800 s maximum wait; the admission check also holds the reservations of the requests in flight, including the arriving request's own (see Memory layer).

The kernel, guards, warning line and memory layer are independent controls:
lowering the KV pool does not raise the memory margin. The reference's 64 KiB
kernel + memory-saver path has more headroom but needs a different kernel,
driver, swap, THP and MOK setup; it is not used because this recipe stays on
standard Spark.

## Memory layer

The arm sets the layer switches explicitly. The layer code's built-in defaults are 1,500 MiB / 180 s; the arm overrides them to 1,400 MiB / 1,800 s (trim 60 s / ceiling 64). The reservation default is 256 MiB per MiB of request body (capped at 1024 MiB); this arm sets `DS41_ADMIT_RESERVE_PER_MIB=80`. In short:

- `DS41_ADMIT=1`, floor `1400 MiB`, max wait 1800 s, poll 250 ms. A request
  joins a FIFO queue and is admitted when `MemAvailable ≥ floor + every
  in-flight reservation + the retention ledger + the arriving request's own`.
  Each admitted chat request reserves `80 MiB × Content-Length MiB`, capped at
  1024 MiB; a missing Content-Length takes the maximum. When the response ends
  the active reservation is replaced by the retention charge (`alpha=0`
  releases it immediately). On wait-limit expiry the middleware returns JSON
  503 `admission_timeout` with `Retry-After: 5` and adds no reservation. The
  hold uses `asyncio.sleep` in the event loop; `/health`, `/metrics` and the
  model list are never held. `GET /v1/admission` reports the current queue,
  cumulative wait/timeout counters, retention fields and scheduler fields
  (`backfill_enabled`, `relief_mib`, `relief_after_s`, `backfill_admits`,
  `relief_admits`, `relief_active_enabled`, `relief_active_admits`,
  `aged_gate_enabled`, `head_gate_s`, `gate_blocks`, `head_wait_s`,
  `head_reserve_mib`).
- `DS41_ADMIT_BACKFILL=1`, `DS41_ADMIT_FLOOR_RELIEF_MIB=185`,
  `DS41_ADMIT_RELIEF_AFTER_S=300`, `DS41_ADMIT_RELIEF_ACTIVE=1`: the layer
  admits the oldest waiter whose own reservation fits the floor, active
  reservations and retention ledger, so a large non-fitting head no longer
  blocks smaller waiters behind it. An aged head (≥300 s) may use relief at a
  floor reduced by up to 185 MiB (1215 MiB) while other active reservations
  are present, as long as `MemAvailable >= 1215 + active + Q + head_reserve`.
  The effective depth is clamped to `min(185, 100 + active + head_reserve)`,
  so a tiny idle head keeps the old relief-100 minimum; each aged head gets
  one relief decision and ordinary decisions use 1400. Backfill and relief
  default off, leaving the strict FIFO path available.
- Optional aged-head drain gate (`DS41_ADMIT_AGED_GATE=1`,
  `DS41_ADMIT_HEAD_GATE_S=1200`): once the head is aged, not normal-fit and
  relief-feasible after active work drains, younger backfills pause so active
  work can drain; releases on normal fit, relief, timeout or when A falls
  below relief feasibility. This recipe leaves it `0` (off).
- `DS41_ADMIT_RETENTION_ALPHA=0.1`, `..._MAX_MIB=32`, `..._RECOVER_MIB=32`,
  `..._IDLE_S=60`: when an admitted response ends, `alpha` of its body
  reservation (10%, so a 410K-token chat with a ~1.9 MiB body leaves about
  15.3 MiB) moves from the active sum into a FIFO retention ledger; the charge
  is capped at 32 MiB. Admission uses `MemAvailable >= floor + active
  reservations + ledger + arriving reservation`. Oldest entries are released
  up to `min(MemAvailable rise, allocator-freed MiB)` on a trim when that
  credit is at least 32 MiB (zero credit if a completion happened during the
  trim), or up to the rise above idle
  low-water after 60 s with the engine idle and no admitted request in flight.
  If no recovery occurs, the oldest entries roll off at the cap. The layer
  default `alpha=0` disables all retention mutations; it is enabled here.
- `DS41_TRIM=1`, idle after 30 s (3 × 10 s polls), forced every 60 s while at
  most 64 requests run. When admission has a waiting request it also calls
  `malloc_trim(0)` directly, throttled to one attempt per 5 s
  (`DS41_TRIM_WAIT_S`). It is a no-op on allocators without `malloc_trim`.
- The layer runs in PID 1 of each container: admission takes effect where the
  API app is built (the head's API server); the trim also arms in the worker
  containers' PID 1, where it has no request metric and falls back to idle.
  It is fail-open and adds no source patch. `layer/README.md` lists every
  switch, the mount paths and the unit test.

## Page-cache valve

The valve is a head user unit, independent of the reference's guard units. It
reads true headroom (Normal-zone free pages minus the kernel reserve) every
10 s and, below `FLOOR_MIB=1400`, asks `/usr/local/sbin/vm-drop-caches` to drop
clean file cache and reclaimable slab. It never touches process memory, and a
drop that recovers little backs off rather than repeating every poll. Its desk
test is `tools/test-mem-floor-valve.sh` (188 checks). Install it as the serving
user on the node that runs the API server, with lingering enabled; the
quickstart has the commands. Add a drop-in rather than editing the installed
unit:

```ini
[Service]
Environment=FLOOR_MIB=1400
```

The valve is the only host-side addition beyond the reference's own memguard
units. It needs the user to run `/usr/local/sbin/vm-drop-caches` under
`sudo -n`; if that fails, the valve logs `RECLAIM FAILED` and keeps polling.

## One variable at a time

The validation changed one new variable per step (full shape, then guards,
then tokenizer threads, then the memory layer and guard re-base). Keep a
change to one of these when re-testing; changing the shape, the guard and the
tokenizer settings together makes a failure ambiguous.

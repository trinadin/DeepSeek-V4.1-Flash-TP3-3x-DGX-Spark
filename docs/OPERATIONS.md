# OPERATIONS — ds41-flash-tp3

The runbook for a lane that is already booted. The README covers the
architecture and the boot; this file covers the day-two questions.

## Where the boot stands

Every `start` writes a persistent boot directory on each box:

```
~/ds41-flash-tp3/boots/<UTC timestamp>/
  head.log   w1.log   w2.log   probe.txt
```

`probe.txt` carries `RAM-PROBE FINAL`, `HEADROOM GATE` and `BOOT RESULT`.
The same boot directory survives a `stop`; `status` and `logs` find the
latest one automatically. The legacy `/tmp/ds41-boot-*.log` paths exist
only for a direct `bash start-tp3-fork.sh` run outside the wrapper.

NCCL writes to `~/ds41-flash-tp3/logs/nccl/nccl-rank{0,1,2}.log` through a
host bind, so the transport evidence also survives a stop. `docker logs
ds41-flash-tp3` is the current container's stdout; `docker exec
ds41-flash-tp3 env` is the resolved environment.

## The verbs

```sh
./launch/ds41-flash-tp3-up doctor          # local config + kits, no SSH
./launch/ds41-flash-tp3-up preflight       # image, checkpoint, fabric, headroom
./launch/ds41-flash-tp3-up stage-env       # one stream per box; KIT-MD5 verified
./launch/ds41-flash-tp3-up start --yes --wait
./launch/ds41-flash-tp3-up status          # all three boxes, one pass
./launch/ds41-flash-tp3-up logs head       # latest persistent boot log
./launch/ds41-flash-tp3-up logs w1 --follow
./launch/ds41-flash-tp3-up health          # liveness only
./launch/ds41-flash-tp3-up health --deep   # + plain/spec request + kit markers
./launch/ds41-flash-tp3-up warm            # same warm-up without the health line
./launch/ds41-flash-tp3-up stop            # workers first, then the head
```

`start` is destructive by design: it drops the page cache, removes any
existing `ds41-flash-tp3` container on each box, then creates a fresh one.
The bootstrap applies its post-gate kits inside that container's writable
layer; `docker restart` is **not** a fresh boot and can fail the
engine-identity gate because the patched files no longer match the stock
pins. `start --wait` blocks until `/health` returns 200 or the container
exits, then exits non-zero on failure.

`health --deep` and `warm` send generation requests, so they can wait behind
the front-door admission gate for up to its 180 s maximum hold before
generating; the wrapper allows 300 s per probe. A long wait there is the
gate delaying entry, not a hung listener (`/health` is never held).

## Security

- The engine listens on **`:8600` with no API key or TLS**, under
  `--network host`. Treat it as a management-LAN service. If it must be
  reachable beyond that LAN, put an authenticating reverse proxy in front
  and expose only the proxy.
- `/health`, `/v1/models`, `/metrics` and the inference endpoints share that
  listener. The recipe's validation assumes direct access; the proxy is an
  operator addition, not part of the boot.
- The container runs with `--security-opt seccomp=unconfined` (io_uring),
  `--ipc host` and `IPC_LOCK`; this is required by the b12x loader and the
  disk-table reader.
- No secret is stored in this repository. Site-specific values live in
  `config/cluster.env`.

## Switches and rollback

Every runtime overlay is one variable. A container recreation picks up the
new value; there is no in-place hot switch.

| Switch | Shipped | Rollback / effect |
|---|---|---|
| `DS41_W3` | `1` | `0` = stock MoE kernel files; the coded expert-scales kit is off. Costs the documented ~2.5 GiB/rank of weights-side memory. |
| `DS41_ROOTFIX` | `1` | `0` = stock scheduler; the stale-prefill settle is off. |
| `VLLM_DS41_BOOST_CHUNK_TOKENS` | `4096` | Root-fix R8 threshold input. It is deliberately left at 4096 while the step budget is 2048, so the effective step is bounded by the budget; R8 also sets the priority<=0 running-pass clip to this value. The literal threshold is 1024 and binds explicitly batch-prioritized requests. To make the literal 1024 bind for ordinary traffic, set this clip to 1024 and re-measure. Raise it with the budget if the fill-first step pair is used. |
| `DS41_MTPBUF2` | `1` | `0` = stock MTP hidden-buffer allocation and runner. |
| `DS41_TOKENCACHE` | `1` | `0` = the stock whole-prompt encode; nothing is installed. Deleting the flag file (`/tmp/ds41-tokencache.enabled` in the container) disarms the running process without a restart. |
| `DS41_ESCAPE` | `1` | `0` = the stock whole-prompt tokenize; the literal-tokenization block is not installed. With the piece cache on, the kit is installed after it; see `patches/ds41escape/README.md`. |
| `DS41_MHC_TILE` | `1` | `0` = stock fallback mHC prefill tile. `1` installs the kit after the boot gate, then runs its patched-state golden test and shape check. |
| `B12X_MHC_PREFILL_FINALIZE_THREADS` / `B12X_MHC_PDL` | `256` / `0` | Image-level mHC knobs forwarded at the image defaults; independent of the tile switch. |
| `DS41_ADMIT` | `1` | `0` = stock API app; the bootstrap's shape check proves the middleware absent. `DS41_ADMIT_FLOOR_MIB=1200`, `DS41_ADMIT_MAX_WAIT_S=180`, `DS41_ADMIT_POLL_MS=250`: it holds new generation requests while the API server's `MemAvailable` is below the floor, never refuses, leaves `/health` and `/metrics` untouched, and fails open on an unreadable `/proc/meminfo`. |
| `DS41_TRIM` | `1` | `0` = idle trim not installed. `DS41_TRIM_FORCE_S=120`, `DS41_TRIM_FORCE_MAX_RUNNING=2`, `DS41_TRIM_POLL_S=10` and `DS41_TRIM_IDLE_POLLS=3` are forwarded; set `DS41_TRIM_FORCE_S=0` for idle-only trim. |
| `DS41_PIN` | `1` | `0` = stock block recycling; the session-prefix pin is off. |
| `DS41_ENGRAM_HOST_HASH` | `1` | `0` = stock GPU hash + D2H + event-sync path. |
| `DS41_ENGRAM_HOST_HASH_STRICT` | `1` | `0` = self-check mismatch falls back to native; `1` fails the boot loudly. |
| `VLLM_MXFP8_LINEAR_BACKEND` | `auto` | `cutlass` = stock LM-head kernel. |
| `LOAD_FORMAT` | `b12x` | `safetensors` = conservative loader (slower, more page cache). |
| `B12X_AUTOTUNE` | `0` | `1` = per-shape tuning (slower boots, arena risk under memory pressure). |
| `PAR_PREFILLS` | `2` | two prefill slots; `1` is the serialized fallback and changes the decode mixing. |
| `VLLM_ENABLE_ROCE_ALLREDUCE` + `SPARKNET_ROCE_TOPOLOGY` | unset | set both to arm the optional one-shot transport; one without the other is refused. The fenced NCCL `.so` is optional at boot and warns when absent. |

`DS41_PIN`, `DS41_ROOTFIX`, `DS41_W3`, `DS41_TOKENCACHE`, `DS41_ESCAPE`,
`DS41_ENGRAM_HOST_HASH`, `DS41_MTPBUF2`, `DS41_TRIM`, `DS41_ADMIT` and
`DS41_MHC_TILE` are read by the bootstrap; the remaining switches are read
by the serving process.

The KV reservation (`KV_CACHE_MEMORY_BYTES`) and the step budget
(`MAX_NUM_BATCHED_TOKENS` / `PREFILL_TOKENS_PER_STEP`) are a pair: change
them together, then recreate the container and take a new memory-floor
reading.

## Monitoring and triage

- `/metrics` carries the scheduler counters: `num_requests_running`,
  `num_requests_waiting`, spec-decode acceptance, and the KV usage gauges.
  A rising waiting count with a flat running count is admission pressure,
  not a crash.
- `/health` returning 200 is only liveness; it does not prove generation.
  `warm` (or `health --deep`) sends one plain and one spec-shaped request
  and then checks the kit log lines; VALIDATION 2/3/9 are the deeper
  generation checks.
- `docker logs ds41-flash-tp3` carries the engine log. The bootstrap prints
  one line per kit it armed; `[ds41-w3] self-check PASS` is the coded-scale
  plane's log line, `[ds41-fork] root fix installed` is the scheduler kit,
  `[ds41-fork] front-door admission patched ...` and `[ds41admit] armed via
  ( ... pid 1)` show the gate in the serving process, and the engram kit
  prints its plain/spec self-check lines on first use. A hold that lasts at
  least one second logs `[ds41admit] held a request ...`; the line is
  throttled globally to at most one every five seconds. Held requests do
  not appear in the engine's waiting count because they have not entered
  the engine.
- NCCL's own log is `logs/nccl/nccl-rank{0,1,2}.log` on the host (`/var/log/nccl`
  in the container), so it survives a stop.
- Slow SSH or a slow shell on a serving box is host memory pressure, not a
  networking mystery. Read the host floor before opening more connections.
- If the engine is gone, read the boot directory's last `BOOT RESULT` and
  the container's tail; the failure classes are in `docs/FIXLOG.md` and
  `docs/TROUBLESHOOTING.md`.

## Capacity and limits

- The pool is sized for a large KV reservation at 1M context, not for the
  largest possible token count. `MAX_NUM_SEQS` caps live sequences (12
  shipped); the
  pool depth is not a promise of that many simultaneous streams at full
  context.
- The 4096-token step budget is a **ceiling** on this scheduler (2048 ships; 4096 is the
  fill-first alternative). A step of
  8192 makes a waiting chat wait the whole prefill; a step of 16384
  OOM-killed workers during compilation.
- On the last full card's 2048 step pair, deep prefills were **~85 s** (cold
  ~350K). Arrivals beside them were **~2 s with the boost off and ~15–20 s
  at the shipped boost**, which holds prefill three steps in four while a
  >=32K fill is in flight; the streaming chat paid about 2 s per token
  meanwhile. Those rows predate v1.25.0 and are not re-cast for its changed
  depth and gate. The literal threshold is now 1024 with R8 governing the
  default-priority clip; the unclipped 0 point was ~76 s but arrivals wait
  the whole fill.
  A resumed 1M-context session pays its own prompt prefill before it decodes.
- A new generation request can be held at the API server's front door for
  up to 180 s while `MemAvailable` is below 1200 MiB. It is a bounded delay,
  not a refusal; `/health` still answers. See [Known issues](KNOWN-ISSUES.md).
- Vision adds host image-cache memory; the shipped cap is 0.5 GiB per
  process. A very large image is processed without caching, never refused.
- The full checkpoint is ~510 GB per box; the b12x compile cache and the
  persistent caches add disk. Stage with room for both plus logs.

## First 30 minutes

1. `doctor` → local config and kits green.
2. `preflight` → one green line per box; it now checks the HCA/link/MTU/GID,
   GPU, disk, sudo and an already-running container as well as the image,
   checkpoint and headroom.
3. `stage-env` → one stream per box, `KIT-MD5` verified, tools/docs staged.
4. `start --yes --wait` → blocks on `/health`; read the boot directory's
   `BOOT RESULT`.
5. `warm` → plain + spec request, then the kit install/self-check markers; `READY` is the
   gate.
6. Run `docs/VALIDATION.md` gates 1–11.
7. Read the memory floor and set the reserve/valve if this node carries the
   API server.
8. Record the values you changed; a fresh container is the only way back to
   stock.

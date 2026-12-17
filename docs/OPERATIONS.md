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
| `VLLM_DS41_BOOST_CHUNK_TOKENS` | `4096` | Root-fix R8 input: the most prefill tokens one step may take. It is deliberately left at 4096 while the step budget is 2048, so the budget binds and the clip never does; raise it with the budget if the fill-first step pair is used. With a 1024 long-prefill threshold, set the clip to 1024 too — otherwise R8 widens the effective threshold up to the step budget. |
| `DS41_MTPBUF2` | `1` | `0` = stock MTP hidden-buffer allocation and runner. |
| `DS41_TOKENCACHE` | `1` | `0` = the stock whole-prompt encode; nothing is installed. Deleting the flag file (`/tmp/ds41-tokencache.enabled` in the container) disarms the running process without a restart. |
| `DS41_ESCAPE` | `1` | `0` = the stock whole-prompt tokenize; the literal-tokenization block is not installed. With the piece cache on, the kit is installed after it; see `patches/ds41escape/README.md`. |
| `DS41_PIN` | `1` | `0` = stock block recycling; the session-prefix pin is off. |
| `DS41_ENGRAM_HOST_HASH` | `1` | `0` = stock GPU hash + D2H + event-sync path. |
| `DS41_ENGRAM_HOST_HASH_STRICT` | `1` | `0` = self-check mismatch falls back to native; `1` fails the boot loudly. |
| `VLLM_MXFP8_LINEAR_BACKEND` | `auto` | `cutlass` = stock LM-head kernel. |
| `LOAD_FORMAT` | `b12x` | `safetensors` = conservative loader (slower, more page cache). |
| `B12X_AUTOTUNE` | `0` | `1` = per-shape tuning (slower boots, arena risk under memory pressure). |
| `PAR_PREFILLS` | `2` | two prefill slots; `1` is the serialized fallback and changes the decode mixing. |
| `VLLM_ENABLE_ROCE_ALLREDUCE` + `SPARKNET_ROCE_TOPOLOGY` | unset | set both to arm the optional one-shot transport; one without the other is refused. The fenced NCCL `.so` is optional at boot and warns when absent. |

`DS41_PIN`, `DS41_ROOTFIX`, `DS41_W3`, `DS41_TOKENCACHE`, `DS41_ESCAPE`,
`DS41_ENGRAM_HOST_HASH`, `DS41_MTPBUF2` and `DS41_TRIM` are read by the
bootstrap; the
remaining switches are read by the engine.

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
  and the engram kit prints its plain/spec self-check lines on first use.
- NCCL's own log is `logs/nccl/nccl-rank{0,1,2}.log` on the host (`/var/log/nccl`
  in the container), so it survives a stop.
- Slow SSH or a slow shell on a serving box is host memory pressure, not a
  networking mystery. Read the host floor before opening more connections.
- If the engine is gone, read the boot directory's last `BOOT RESULT` and
  the container's tail; the failure classes are in `docs/FIXLOG.md` and
  `docs/TROUBLESHOOTING.md`.

## Capacity and limits

- The pool is sized for a large KV reservation at 1M context, not for the
  largest possible token count. `MAX_NUM_SEQS` caps live sequences; the
  pool depth is not a promise of that many simultaneous streams at full
  context.
- The 4096-token step budget is a **ceiling** on this scheduler (2048 ships; 4096 is the
  fill-first alternative). A step of
  8192 makes a waiting chat wait the whole prefill; a step of 16384
  OOM-killed workers during compilation.
- Deep prefills at the shipped 2048 step pair are **~85 s** (cold ~350K).
  Arrivals beside them are **~2 s with the boost off and ~15–20 s at the
  shipped boost**, which holds prefill three steps in four while a >=32K
  fill is in flight — that is what buys a 400K cold start in about two
  minutes, and the streaming chat pays about 2 s per token meanwhile. The
  1024 threshold alternate is ~110 s / ~0.96 s; the unclipped 0 point is
  ~76 s but arrivals wait the whole fill.
  A resumed 1M-context session pays its own prompt prefill before it decodes.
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

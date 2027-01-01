# Architecture

## The two pieces

1. **The reference engine and image build** —
   [`trinadin/spark-ds41f`](https://github.com/trinadin/spark-ds41f)
   at commit `c39c477786ca4b5622149470710f5c1126ecaf29`. It supplies the
   `bin/spark` CLI, the `config/cluster.json` shape definitions, the pinned
   vLLM 0.35 source, the TileLang kernels, the DSpark implementation, the
   Docker image build, the per-node memory guards and the tested launch
   lifecycle. This pin is a five-backport revision of the 1221 release
   (`christopherowen/spark-ds41f` at `4167330a`); the backports are described
   in the README and CHANGELOG.
2. **This recipe layer** — `config/serving-reference-1m-4k.local.json`,
   `config/nodes.json`, `config/site.json`, `layer/`, the valve in `tools/`
   and the validation record. It extends the reference's `tp3-triangle`
   definition with the model, the full 1M shape, the 4 KiB kernel setting, the
   guards and warning line, the memory layer, the lane surface and the
   tokenizer setting. It copies no reference source and does not fork it.

## Upstream pins

| piece | pin |
|---|---|
| reference project | `trinadin/spark-ds41f` at `c39c477786ca4b5622149470710f5c1126ecaf29` |
| upstream vLLM | canonical `vllm-project/vllm` 0.35, `f07ca06331e1`, with 44 thin seam patches |
| reference release | `spark-ds41f:exp-v116-r1` |
| kernel | `7.0.0-1027-nvidia`, 4096-byte pages |
| base model | `MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored`, revision `436dfd65` |

The reference is Apache-2.0; the vLLM portions are Apache-2.0; the recipe layer
and its documents are MIT. See [`IMAGE.md`](IMAGE.md) for build provenance.

## Shape

The layer starts from the reference's `tp3-triangle` shape and overrides the
parts that define this serving posture:

- **Topology** — three DGX Spark GB10 nodes, tensor parallel 3, 200 Gb/s RoCE
  triangle, one 1M-context model across the three ranks. `config/nodes.json`
  carries the directed RoCE peer map: each rank reaches the other two over one
  HCA per peer.
- **Context and batch** — `max_model_len 1048576`, `max_num_seqs 64`,
  `max_num_batched_tokens 4096`, `--max-parallel-prefills 1`.
- **KV** — 5,268,045,824 bytes of KV budget, which the engine reports as
  **5,485,052 tokens**, 5.23× a full 1M request. Prompt-cache retention is 512
  tokens.
- **Decode** — DSpark with five speculative tokens, tensor-parallel draft 3,
  adaptive verification enabled. The adaptive row-cost parameters are the
  reference's values.
- **Kernel and guards** — the stock 4 KiB kernel path instead of the 64 KiB +
  memory-saver path: the layer sets the kernel release, page size 4096 and
  `memory_saver_required: false`. On each node the reference installs a 2 GiB
  startup memguard and a 1 GiB steady memguard with a 2 GiB warning line. The
  2 GiB steady line of 2.0.0 was too high for normal four-request bursts; the
  1 GiB steady / 2 GiB warning pair keeps a kill line below a normal burst and
  an early warning line where the old guard used to kill.
- **Memory layer** — `layer/` is a `.pth`-loaded site hook in PID 1 of each
  container: admission on the API server, trim also in the worker containers'
  PID 1. It restores the front-door admission (floor 1,400 MiB, waiter
  queue), adds an in-flight reservation (80 MiB per MiB of request body in
  this recipe; capped at 1024 MiB), and on completion moves 10% of that
  reservation into a FIFO retention ledger capped at 32 MiB; admission counts
  floor, active reservations, the retained ledger and the arriving request.
  The ledger is returned oldest-first on recovery with at least 32 MiB of
  trim-attributed rise or sustained idle recovery, or rolled at its cap. With
  backfill enabled, the oldest waiter whose own reservation fits is admitted
  even if the queue head does not fit. An aged head (≥300 s) may use relief at
  a floor reduced by up to 185 MiB (1215 MiB) while active reservations still
  fit the same accounting; the depth is clamped so a tiny idle head keeps the
  previous relief-100 minimum. Each aged head gets at most one relief decision;
  an optional aged-head drain gate is implemented but off. It returns a
  JSON 503 with Retry-After 5 when the wait limit expires, and runs the
  API-server `malloc_trim` (idle 30 s, forced every 60 s while at most 64
  requests run, plus an immediate attempt when admission has a waiter,
  throttled to 5 s). `GET /v1/admission` exposes its counters, retention
  fields and scheduler fields. It
  adds no source patch, no engine change and no host change; it is fail-open.
- **Page-cache valve** — the 1.x head user unit (`tools/mem-floor-valve.sh`,
  `tools/vm-drop-caches`) drops clean file cache when true headroom falls
  below 1,400 MiB. It never touches process memory or the engine. In the
  memory-layer validation it tripped at about 0.7 GiB true headroom and
  recovered about 1.3 GiB; the recorder's ~2.3 GiB figure is `MemAvailable`,
  not true headroom.
- **Tokenizer** — `--renderer-num-workers 1`. On five concurrent 1M requests,
  the multi-worker tokenizer's memory peak exceeded the old 2 GiB steady guard;
  one worker bounds that peak while keeping the decode and prefill gates.
- **Surface** — container `ds41-flash-tp3`, port `8600`, aliases `uncensored`,
  `main`, `deepseek-v4.1-flash`, and the reference's `/v1/models` and
  `/metrics` endpoints.

The complete list of overrides is the layer JSON; the reference supplies
everything else in `config/cluster.json`, including the serve-argument schema,
DSpark settings, scheduler and cache options, and image labels.

## Memory and lifecycle

`cluster start` installs the guards before launching a rank, waits for the API
and JIT, then switches every node to its steady guard. A guard stop kills the
rank; because the recipe carries no automatic restore daemon, the operator
re-runs `cluster start` after a reboot or guard stop. `cluster stop` stops both
the container and the guards; the valve is a separate user unit and is not
stopped by `cluster stop`. The guards act on host-visible available memory,
not on the KV pool or a CPU cgroup.

The memory controls form a ladder, from early action to the kill line:

1. **Valve** — true headroom below 1,400 MiB: drop clean page cache (only
   reclaimable cache; never process memory). It tripped at about 0.7 GiB in
   the validation and recovered about 1.3 GiB.
2. **Warning line** — MemAvailable below 2 GiB: the memguard logs an early
   warning only; it does not kill.
3. **Admission + retention** — MemAvailable below 1,400 MiB or below the floor
   plus all in-flight reservations (including the arriving request's own) and
   the bounded retention ledger: queue a new generation request. The oldest
   fitting waiter is admitted (backfill), so a large non-fitting head does not
   idle the engine. An aged head (≥300 s) may use relief at a 1,215 MiB floor
   while active reservations fit the same accounting (depth up to 185 MiB,
   clamped for small idle heads). At the 1800 s cap a waiter answers JSON 503
   `admission_timeout` with `Retry-After: 5`. It never holds `/health` or
   `/metrics`.
4. **Trim** — during quiet or low-traffic spells, return glibc-freed pages to
   the kernel; six forced trims returned about half a gigabyte in total in the
   memory-layer validation.
5. **Steady guard** — MemAvailable below 1 GiB: kill the rank. This is the last
   resort, below the warning and admission lines. The 2.0.0 kill was at
   1.95 GiB under the old 2 GiB line.

## Weights

The default checkpoint is the full MoonMath 1214 uncensored build: 48 native
shards in the DeepSeek-V4.1-Flash-1214 architecture, tokenizer and quantisation,
with 23 shards different from the upstream 1214 checkpoint. It is staged as a
normal directory on each node:

```text
{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath
```

The upstream base is a drop-in alternative. The recipe retains the 1214 delta
manifest (`tools/abliterated-delta-moonmath-1214.json`: 108 candidate tensors,
92 in the changed shards) and `tools/splice-delta.py`, which rebuilds the
MoonMath build from an already-staged upstream base by fetching only the
changed tensor ranges and verifying every rebuilt shard. `tools/test_splice_delta.py`
runs the synthetic proof of the tool without network or weights:

```sh
python3 tools/test_splice_delta.py
```

## 1.x history

The previous major release used the `eugr/spark-vllm-b12x:nightly-20261015`
image (an earlier vLLM development build) and a source-overlay set of kits:
admission middleware, idle trim, tokenizer escape, chunked-prefill controls and
other patches. Those files remain under `launch/`, `patches/` and
`cluster.env` in the **v1.26.0** archive; 2.1.0 removes them from the
current tree. The 2.1.x run uses the reference stack and the layer configs
above; the old launcher and source kits are not loaded. The two 1.x mechanisms
that are still used (trim and admission) are compactly re-implemented in
`layer/ds41layer.py`; the valve files are restored from 1.x into `tools/`
because they are used again. The v1.26.0 files refer to the 1.26.0
`docs/ARCHITECTURE.md`, `docs/FIXLOG.md` and `docs/KNOWN-ISSUES.md`; those
pages are archived at v1.26.0, while the same-named pages in this tree describe
2.1.x.

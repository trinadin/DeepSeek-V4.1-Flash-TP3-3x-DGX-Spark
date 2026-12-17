# Configuration and re-audit — ds41-flash-tp3

The exhaustive launch environment, the values a reader is most likely to touch, and the triggers that force a re-audit.

## Configuration

`config/cluster.env` is the exhaustive launch environment. Below are the
shipped values a reader is most likely to touch; every other value in the
file is either plumbing or a documented fallback. The bootstrap installs
the runtime kits (pin, W3, root fix, MTPBUF2, the tokenizer piece cache,
the literal-tokenization escape, engram, and the idle trim) and the
capacity overlay; it does not install the optional mHC tile.

```sh
# Cluster (EDIT THESE)
SPARK_HEAD="spark-head.local"; SPARK_A="spark-a.local"; SPARK_B="spark-b.local"
HEAD_IP="192.168.0.10"; WORKER_A_IP="192.168.0.11"; WORKER_B_IP="192.168.0.12"

# Fabric (EDIT THESE — the preflight refuses the placeholders)
NCCL_IB_HCA="EDIT_ME_ROCE_PORT_PAIR"      # from ibdev2netdev
NCCL_SOCKET_IFNAME="EDIT_ME_MGMT_IF"

# Image pin (the digest is what the preflight asserts)
IMAGE="eugr/spark-vllm-b12x:nightly-20261015"
IMAGE_DIGEST="sha256:03a956544e9f9b4b7ba91690469fbe7848bdbef29a7d2e0f5788368467bb3595"
IMAGE_CONTENT_SHA256="41e4f9a3005bca761eb883c6565c1a3667cfbb014d49ec3d97735c7cfe146616"

KV_CACHE_MEMORY_BYTES=4.8g         # the serving profile's ~4.8 GiB pin
GMU=0.85
CTX=1048576
MODEL_DIR="/home/YOURUSER/models/deepseek-v4.1-flash-1214-1589ebaa"
SPEC_CFG='{"method":"dspark","num_speculative_tokens":5,"draft_tensor_parallel_size":3,"draft_sample_method":"greedy","rejection_sample_method":"block"}'
PAR_PREFILLS=2                     # two prefill slots: a chat arriving beside a deep
                                   # fill prefills alongside it (v1.22.0, FIXLOG 51)
PREFILL_COMPUTE_SHARE=0.1          # decode-under-prefill share (FIXLOG 16):
                                   # how MANY lost steps a decoding chat meets
PREFILL_TOKENS_PER_STEP=2048       # the shipped deep-prefill layer (paired with
                                   # the budget below): how LONG each one is
VLLM_DS41_TTFT_BOOST=1             # large-prefill boost: a cold deep start owns
VLLM_DS41_TTFT_BOOST_MAX_S=1800    # three steps in four for up to half an hour
EXTRA_SERVE_ARGS='--long-prefill-token-threshold 2048 --mm-processor-cache-gb 0.5'
                                   # the arrival clip; the 1024 alternative is
                                   # documented in the prefill section. Host
                                   # image cache bounded at 0.5 GiB/process
                                   # (FIXLOG 34)
B12X_AUTOTUNE=0                    # heuristic cubin plans; see the decode-stack section

MAX_NUM_SEQS=8                     # 16 extends the serving aggregate ladder
MAX_NUM_BATCHED_TOKENS=2048        # the step budget — the MEMORY lever and the
                                   # granule of a deep fill (this section's pairing
                                   # note + FIXLOG 27); do NOT raise — 16384
                                   # OOM-killed both workers in the compile phase
                                   # (FIXLOG 9)
DS41_MTPBUF2=1                     # skip the unused DSpark MTP hidden buffer
                                   # (80 MiB/rank at the 2048 step; patches/ds41mtpbuf2/)
DS41_TOKENCACHE=1                  # tokenizer piece cache: no whole-prompt
                                   # re-encode each turn (patches/ds41tokencache/)
DS41_ESCAPE=1                      # literal added-token spelling + the 1214
                                   # tool-result turn rule (patches/ds41escape/)
DS41_TRIM=1                        # idle trim: the API server hands back the
                                   # pages a long chat's tokenizer freed
                                   # (patches/ds41trim/); 0 = stock allocator
DS41_TRIM_FORCE_S=120              # 0 = trim only after a quiet spell; >0 also
                                   # trims at most this often beside traffic
DS41_TRIM_FORCE_MAX_RUNNING=2      # ... while at most this many requests run
DS41_W3=1                          # coded expert scales + loader hook
                                   # (patches/ds41-w3/); 0 = stock kernels
DS41_PIN=1                         # session-prefix pin (patches/ds41-pin/);
                                   # 0 = stock recycling
DS41_ROOTFIX=1                     # settle stale prefill reservations
                                   # (patches/ds41-rootfix/); 0 = stock scheduler
VLLM_DS41_BOOST_CHUNK_TOKENS=4096  # root-fix R8 input: the most tokens of a
                                   # deep fill one step may take. Kept at 4096 while
                                   # the 2048 step budget binds (v1.23.0). The clip
                                   # and the step budget were both 4096 in v1.22.0
                                   # (FIXLOG 51); the step budget returned to 2048
                                   # in v1.23.0.
DS41_ENGRAM_HOST_HASH=1            # host-side engram hash; the launcher
                                   # installs patches/engram-host-hash/ after
                                   # the boot gate; 0 = stock GPU hash path
DS41_ENGRAM_HOST_HASH_STRICT=1     # first-boot self-check mismatch fails loud
VLLM_MXFP8_LINEAR_BACKEND=auto     # b12x LM-head kernel; cutlass = stock
VLLM_DS41_ATTENTION_COMPUTE=auto   # every carded figure uses auto
BLOCK_SIZE=256                     # the sparse-SWA backend's preferred size
LIMIT_MM='{"image": 1024}'         # the natural ceiling — the context window is the only image limit (0 = text-only, the ViT tower stubs)

LOAD_FORMAT=b12x                   # ~32 s load; safetensors = conservative fallback
ENGRAM_CONFIG='{"cpu_offload":false,"table_memory":"disk"}'
MOE_BACKEND=b12x                   # with B12X_W4A8_TINY_DECODE=0 (the clamp kill switch)
PORT=8600; TP=3; SERVED_MODEL_NAME=main   # served names (one or more since v1.9.0); wall 5

# NCCL (the critical caps — wall 1)
NCCL_BUFFSIZE=1048576; NCCL_LL128_BUFFSIZE=262144
NCCL_PROTO="^LL128"; NCCL_MAX_NCHANNELS=8

PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True,garbage_collection_threshold:0.6
                                                   # ~1.9 GB at the then-shipped
                                                   # 5 GB posture (historical
                                                   # measurement; FIXLOG 8)
TOOL_CALL_PARSER=deepseek_v41; REASONING_PARSER=deepseek_v41
```

The 4096 fill-first form is a commented block in the same file —
switch blocks whole, never line by line. A historical no-spec capacity form (5 GB KV, parallel prefills)
and its records are in FIXLOG 20–22; on the current stack the
serving profile's pool is within ~5% of it, so it is no longer shipped as
a profile.

**`BLOCK_SIZE=256` note:** it is the sparse-SWA backend's own preferred
size, pinned explicitly. The engine logs the scheduler LCM (256) while
`/metrics` reports 128 — the minimum across prefix-cacheable KV groups
(this model's sliding-window group is 128). Not a mistake; gate 8 checks
the requested value from the container's environment, the logged LCM, and
the metric label.

**Concurrency figures are pool depth**, not simultaneous streams:
`MAX_NUM_SEQS` caps live sequences; the ~4.9× figure describes how
many full-length requests fit the pool.

Three settings that matter as much are not in this file, because they
belong to the nodes rather than to the launch: the memory reserve
(`vm.min_free_kbytes`, at 256 MiB when the valve's floor was measured), the
valve that keeps the margin above it, and `vm.swappiness` — see [The host memory floor](ARCHITECTURE.md#the-host-memory-floor-vmmin_free_kbytes).

## The v1.24.0 checkpoint update

The v1.24.0 change is the checkpoint and the tokenizer behavior. No tuned
serving constant was re-derived for the 1214 checkpoint. The table gives every
value-bearing serving and engine constant in `config/cluster.env`; the
site-specific deployment variables listed below are also unchanged.

| constant | v1.23.1 | v1.24.0 | status |
|---|---|---|---|
| `MODEL_DIR` | `/home/YOURUSER/models/deepseek-v4.1-flash-1017-1bae0e10` | `/home/YOURUSER/models/deepseek-v4.1-flash-1214-1589ebaa` | **changed** |
| `DS41_ESCAPE` | absent (stock tokenizer) | `1` | **new** |
| `CTX` | `1048576` | same | carried |
| `GMU` | `0.85` | same | carried |
| `KV_CACHE_MEMORY_BYTES` | `4.8g` | same | carried |
| `BLOCK_SIZE` | `256` | same | carried |
| `LOAD_FORMAT` | `b12x` | same | carried |
| `ENGRAM_CONFIG` | `{"cpu_offload":false,"table_memory":"disk"}` | same | carried |
| `PAR_PREFILLS` | `2` | same | carried |
| `SPEC_CFG` | DSpark `num_speculative_tokens` 5, TP 3, greedy/block | same | carried |
| `SPEC_CFG_DEFAULT` | DSpark k=5, TP 3, greedy/block | same | carried |
| `MAX_NUM_SEQS` | `8` | same | carried |
| `PREFILL_COMPUTE_SHARE` | `0.1` | same | carried |
| `PREFILL_TOKENS_PER_STEP` | `2048` | same | carried |
| `MAX_NUM_BATCHED_TOKENS` | `2048` | same | carried |
| `PREFILL_POLICY` | `decode-aware` | same | carried |
| `EXTRA_SERVE_ARGS` | `--long-prefill-token-threshold 2048 --mm-processor-cache-gb 0.5` | same | carried |
| `LIMIT_MM` | `{"image": 1024}` | same | carried |
| `LIMIT_MM_DEFAULT` | `{"image": 1024}` | same | carried |
| `SERVED_MODEL_NAME` | `main` | same | carried |
| `VLLM_DS41_TTFT_BOOST` | `1` | same | carried |
| `VLLM_DS41_TTFT_BOOST_MIN_TOKENS` | `32768` | same | carried |
| `VLLM_DS41_TTFT_BOOST_MAX_S` | `1800` | same | carried |
| `VLLM_DS41_BOOST_CHUNK_TOKENS` | `4096` | same | carried |
| `VLLM_DS41_ATTENTION_COMPUTE` | `auto` | same | carried |
| `VLLM_DS41_L2_PREFETCH` | `1` | same | carried |
| `VLLM_L2_PREFETCH_GRID` | `4` | same | carried |
| `VLLM_GLM53_L2_PREFETCH_PERSIST_MB` | `12` | same | carried |
| `VLLM_MXFP8_LINEAR_BACKEND` | `auto` | same | carried |
| `MOE_BACKEND` | `b12x` | same | carried |
| `B12X_AUTOTUNE` | `0` | same | carried |
| `B12X_W4A8_TINY_DECODE` | `0` | same | carried |
| `B12X_DIRECT_ROUTING_MAX_ROUTED_ROWS` | empty | same | carried |
| `B12X_PERSISTENT_CACHE` | `1` | same | carried |
| `DS41_ENGRAM_HOST_HASH` | `1` | same | carried |
| `DS41_ENGRAM_HOST_HASH_STRICT` | `1` | same | carried |
| `DS41_ROOTFIX` | `1` | same | carried |
| `DS41_MTPBUF2` | `1` | same | carried |
| `DS41_TOKENCACHE` | `1` | same | carried |
| `DS41_TRIM` | `1` | same | carried |
| `DS41_TRIM_FORCE_S` | `120` | same | carried |
| `DS41_TRIM_FORCE_MAX_RUNNING` | `2` | same | carried |
| `DS41_PIN` | `1` | same | carried |
| `VLLM_DS41_PIN_TTL_S` | `1800` | same | carried |
| `VLLM_DS41_PIN_MAX_BLOCKS` | `6500` | same | carried |
| `VLLM_DS41_PIN_PRIO_MAX` | `1` | same | carried |
| `DS41_W3` | `1` | same | carried |
| `NCCL_BUFFSIZE` | `1048576` | same | carried |
| `NCCL_LL128_BUFFSIZE` | `262144` | same | carried |
| `NCCL_PROTO` | `^LL128` | same | carried |
| `NCCL_MAX_NCHANNELS` | `8` | same | carried |
| `PYTORCH_CUDA_ALLOC_CONF` | `expandable_segments:True,garbage_collection_threshold:0.6` | same | carried |
| `TOOL_CALL_PARSER` | `deepseek_v41` | same | carried |
| `REASONING_PARSER` | `deepseek_v41` | same | carried |

The deployment variables (`IMAGE`, `IMAGE_DIGEST`, `IMAGE_CONTENT_SHA256`,
`SPARK_HEAD`/`SPARK_A`/`SPARK_B`, their three LAN addresses,
`CONTAINER_NAME`, `PORT`, `TP`, `NCCL_IB_HCA`, `NCCL_SOCKET_IFNAME`,
`SECURITY_OPTS`) are also unchanged. The optional `patches/ds41mhc-tile/` kit
remains manual and not wired.

The 1214 checkpoint adds no new serving constant. Its `tokenizer.json` and
`tokenizer_config.json` are byte-identical to 1017's; its chat template
changed. The reference encoder's literal-tokenization and last-user-turn
behavior now ships as the appended block installed by `patches/ds41escape/`;
see that kit's README for its pins and limits.

**Performance card.** The carded rows in the README and
[Benchmarks](BENCHMARKS.md) were measured on the 1017 checkpoint. They are
not re-measured for the 1214 checkpoint in this release, and the v1.24.0
change does not claim them as 1214 results.

## Re-audit triggers

- **A new upstream image** — the engine-identity gate refuses any image
  whose build stamp or engine-critical hashes differ. Re-audit, then
  re-pin.
- **A new upstream image, for the kits that pin their target file** —
  `patches/ds41tokencache/` pins the stock bytes of
  `vllm/tokenizers/deepseek_v41.py`; `patches/ds41escape/` pins both the
  stock and piece-cache bases of the same file. On a changed file the
  installer refuses and the boot stops at the kit. `DS41_TOKENCACHE=0` and
  `DS41_ESCAPE=0` boot the stock tokenizer until the pins are re-derived.
- **A rebase that touches TP=3** — upstream vLLM rejects TP=3 for this
  model outright (64 heads do not divide by 3); the head padding this
  recipe depends on is fork-local.
- **A 3-node TP mesh is an off-recommended shape** — upstream has a
  documented failure mode where ranks sit in a collective that never
  completes, no NCCL error, nodes idle (vLLM issue #46097, 4× Spark
  mesh). Worth knowing before debugging a hang.
- **Upstream moves worth watching** (not adopting): the DeepSeek-V4
  batch-invariance series is still open upstream — this recipe does not
  claim the property (gate 9 measures single-request repeat/cache
  invariance, not batch composition); the NVFP4-KV path and the
  ModelOpt quantisation path each change what the recipe **is** (a
  different KV layout; a different checkpoint) — both are re-audits, not
  upgrades.

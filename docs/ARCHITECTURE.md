# Architecture

## The two pieces

1. **The reference engine and image build** —
   [`christopherowen/spark-ds41f`](https://github.com/christopherowen/spark-ds41f)
   at commit `cba3ceef871fff45c754eecf157fbbf11ce24943`. It supplies the
   `bin/spark` CLI, the `config/cluster.json` shape definitions, the pinned
   vLLM 0.35 source, the TileLang kernels, the DSpark implementation, the
   Docker image build, the per-node memory guards and the tested launch
   lifecycle.
2. **This recipe layer** — `config/serving-reference-1m-4k.local.json`,
   `config/nodes.json`, `config/site.json` and the validation record. It
   extends the reference's `tp3-triangle` definition with the model, the full
   1M shape, the 4 KiB kernel setting, the guards, the lane surface and the
   tokenizer setting. It copies no reference source and does not fork it.

## Upstream pins

| piece | pin |
|---|---|
| reference project | `christopherowen/spark-ds41f` at `cba3ceef871fff45c754eecf157fbbf11ce24943` |
| upstream vLLM | canonical `vllm-project/vllm` 0.35, `f07ca06331e1`, with 24 thin seam patches |
| reference release | `spark-ds41f:1214` |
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
- **Context and batch** — `max_model_len 1048576`, `max_num_seqs 16`,
  `max_num_batched_tokens 6144`, `--max-parallel-prefills 1`.
- **KV** — 5,268,045,824 bytes of KV budget, which the engine reports as
  **5,485,052 tokens**, 5.23× a full 1M request. Prompt-cache retention is 512
  tokens.
- **Decode** — DSpark with five speculative tokens, tensor-parallel draft 3,
  adaptive verification enabled. The adaptive row-cost parameters are the
  reference's values.
- **Kernel and guards** — the stock 4 KiB kernel path instead of the 64 KiB +
  memory-saver path: the layer sets the kernel release, page size 4096 and
  `memory_saver_required: false`. On each node the reference installs a 3 GiB
  startup memguard and a 2 GiB steady memguard.
- **Tokenizer** — `--renderer-num-workers 1`. On five concurrent 1M requests,
  the multi-worker tokenizer's memory peak exceeded the 2 GiB steady guard; one
  worker bounds that peak while keeping the decode and prefill gates.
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
the container and the guards. The guards act on host-visible available memory,
not on the KV pool or a CPU cgroup; the 2 GiB steady line is the margin that
matters for the long-context load.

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
other patches. Those files remain under `launch/`, `config/cluster.env` and
`tools/` for history and comparison. The 2.0.0 run uses the reference stack
and the three layer configs above; the old launcher and kits are not loaded.
The 1.x files refer to the 1.x `docs/ARCHITECTURE.md`, `docs/FIXLOG.md` and
`docs/KNOWN-ISSUES.md`; those 1.26.0 pages are in the repository history, while
the same-named pages in this tree describe 2.0.0.

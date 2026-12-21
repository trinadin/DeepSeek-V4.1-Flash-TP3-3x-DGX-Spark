# Configuration

Three layer files are copied into the reference checkout's `config/` directory:

| file | role |
|---|---|
| `config/nodes.json` | the three-node site map: SSH user, management names/addresses, management interfaces, RoCE HCAs and link subnets |
| `config/site.json` | the default shape (`tp3-triangle`) and the site-wide fan-control switch |
| `config/serving-reference-1m-4k.local.json` | the serving layer; extends the reference's `config/cluster.json` and `tp3-triangle` |

The reference reads these by name. `bin/spark` commands that act on the site
take the profile explicitly before the subcommand:

```sh
bin/spark --cluster-config config/serving-reference-1m-4k.local.json cluster start --apply ...
```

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
| `sizing.max_num_seqs` | 16 | 16 concurrent sequences |
| `sizing.max_num_batched_tokens` | 6144 | batch step for prefill/decode balance |
| `sizing.kv_cache_memory_bytes` | 5268045824 | KV budget; the engine reports 5,485,052 tokens |
| `sizing.prefix_cache_retention_interval` | 512 | retained prompt-cache prefix |
| `host.memguard_gib` | 2 | steady guard on each node |
| `host.startup_memguard_gib` | 3 | startup guard on each node |
| `host.kernel.release` | `7.0.0-1027-nvidia` | validated stock 4 KiB kernel |
| `host.kernel.page_size` | 4096 | page size |
| `host.kernel.memory_saver_required` | false | the layer uses the 4 KiB path, not the 64 KiB memory saver |
| `container.name` | `ds41-flash-tp3` | container name; matches the API examples and logs |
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
- `--max-model-len 1048576`, `--max-num-seqs 16`,
  `--max-num-batched-tokens 6144`, `--kv-cache-memory-bytes 5268045824`,
  `--max-parallel-prefills 1` — the shape.
- `--speculative-config` — DSpark k=5 adaptive verification.
- `--renderer-num-workers 1` — the tokenizer thread setting. Raising it lets
  tokenization run in parallel but raises the memory peak on concurrent 1M
  requests; the 2 GiB steady guard was not sufficient with more than one worker
  on the five-request test.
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

The two guard values are host-available memory floors enforced by the
reference's per-node memguard units. The steady 2 GiB floor is the value that
passed the five 1M and sixteen ~335K concurrency tests. The kernel, guards and
KV budget are independent controls: lowering the KV pool does not raise the
memory margin.

## One variable at a time

The validation in [`VALIDATION.md`](VALIDATION.md) changed one new variable per
step (full shape, then guards, then tokenizer threads). Keep a change to one of
these when re-testing; changing the shape, the guard and the tokenizer settings
together makes a failure ambiguous.

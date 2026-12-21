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

The local build creates `spark-ds41f:1214`; it is not pulled from a registry. If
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

## Guard kills on load

The 2 GiB steady guard acts on host-available memory. A memory-pressure kill is
usually the tokenizer or the API server, not the KV pool. The five 1M request
wave showed that more than one renderer tokenizer worker can push memory past
the guard while the requests are being tokenized; the layer therefore uses one
worker. If a guard kills a rank, check the node's memguard journal for the
threshold and the time, stop the deployment, and restart with the same profile.
Lowering the KV pool is not the lever for the margin (the same measurement at
two pool sizes); the guard line is about host memory.

## A request never answers or is cut short

- A 1M prompt needs a `max_tokens` large enough for the model's reasoning plus
  the answer; 32 tokens often ends inside the thinking block. The answer may be
  in `reasoning` rather than `content` when thinking is on.
- `/health` can answer while a rank is dead after a guard stop; check
  `docker inspect` and the engine log.
- A prompt over 1,048,576 tokens fails at admission; the concurrency test uses
  five full-1M requests and sixteen ~335K requests, not sixteen full-1M ones.
- A failed start may leave some ranks running; stop with the profile and start
  again rather than launching a second engine.

## Image build

The build is native and runs on the head; allow time for it. `build prepare`
resolves the pinned source; `build image --apply` builds; `cluster sync
--apply` distributes the image and checkout. A failed build leaves the old
image in place; do not mix old and new content across nodes. The reference
setup guide carries the build prerequisites and current disk requirement.

## Old 1.x files

If a command mentions `start-tp3-fork.sh`, `config/cluster.env` or
`ds41-flash-tp3-up`, it belongs to the 1.x b12x path. The 2.0.0 deployment uses
`bin/spark` and `config/serving-reference-1m-4k.local.json`. Running the old
launcher beside the reference stack is a second engine on the same GPUs; use
one stack at a time.

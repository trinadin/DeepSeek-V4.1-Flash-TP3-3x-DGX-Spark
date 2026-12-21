# Operations

The reference `bin/spark` CLI owns the lifecycle. Every command that changes a
node requires the layer profile before the subcommand:

```sh
PROFILE=config/serving-reference-1m-4k.local.json
bin/spark --cluster-config "$PROFILE" cluster start --apply ...
```

## Model

Place the full MoonMath 1214 checkpoint at the same path on all three nodes:

```text
{home}/models/deepseek-v4.1-flash-1214-uncensored-moonmath
```

`{home}` is the SSH user's home from `config/nodes.json`. The reference mounts
`{home}/models` at `/hub` inside the container; the first serve argument names
`/hub/deepseek-v4.1-flash-1214-uncensored-moonmath`. The snapshot must be a
native 48-shard directory, not a single file or a partial download.

The 1.26.0 delta route remains available: with the upstream 1214 base already
under `{home}/models` and `tools/splice-delta.py` plus
`tools/abliterated-delta-moonmath-1214.json`, rebuild the MoonMath checkpoint
without fetching all 48 shards. See [`ARCHITECTURE.md`](ARCHITECTURE.md#weights).

## Build

The image is built locally from the pinned reference; none is published to a
registry.

```sh
bin/spark build prepare
bin/spark --cluster-config "$PROFILE" build image --apply
bin/spark --cluster-config "$PROFILE" cluster sync --apply
```

`build prepare` prepares the source/build context under the reference's ignored
build directory. `build image --apply` builds on the head; `cluster sync
--apply` gives every node the same image content and checkout. The first build
takes time (native build); subsequent starts reuse the image. If the image is
already present with the same content on all three nodes, only the start step
is needed.

## Start

```sh
bin/spark --cluster-config "$PROFILE" \
  cluster start --apply --unqualified-shape --change-shape --replace
```

- The layer's overlay removes the reference shape's benchmark requirement, so
  the start reports a qualified-config-drift warning rather than refusing.
  `--unqualified-shape` is accepted and harmless here but is not required for
  this layer.
- `--change-shape` allows the start to replace a running engine whose shape
  differs; `--replace` replaces the profile's own stopped container. Both are
  safe on a fresh start.
- `cluster start` checks the kernel, fabric, cabling, image, model and guards,
  installs the startup memguard on each node, launches the three ranks, waits
  for API/JIT readiness and switches to the steady guards. In the validation's
  warm-cache start, `API ready` appeared at about 84 s and `/v1/models` passed
  at about 127 s. A cold first start compiles kernels into the JIT cache and
  can take much longer (the reference warns up to about 45 minutes); later
  starts reuse the cache.
- Do not start a second profile while this one is running. The reference's
  `--replace` replaces only the container with the same name; another shape
  keeps the GPU and is reported as an existing serving container.

## Verify

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
docker logs --tail 160 ds41-flash-tp3
docker inspect -f '{{.State.Running}}' ds41-flash-tp3
```

Expected: health 200; `/v1/models` contains `uncensored`, `main` and
`deepseek-v4.1-flash`; `kv_cache_size_tokens="5485052"`;
`kv_cache_max_concurrency` about 5.23; container running. `cluster start`
prints the `API ready` and `cluster ready` lines and the per-node memguard
lines (`startup ... 3 GiB`, `steady ... 2 GiB`); the engine's own log carries
Uvicorn's `Application startup complete.` line followed by request logs, not
an `API ready` line.

A warm-up request is useful before measuring: a short chat and one long prompt
of several thousand tokens confirm both the short and chunked-prefill paths
and leave the engine ready for clients.

## Stop

```sh
bin/spark --cluster-config "$PROFILE" cluster stop --apply
```

This stops the engine container and the per-node guards. It is safe to stop a
stopped deployment; the reference reports absent nodes individually. To restart after
a stop, run the start command again (include `--replace` so a stopped container
is replaced).

## Reboots and guards

The reference installs a 3 GiB startup guard and a 2 GiB steady guard on every
node. A guard stop kills the rank; the recipe has no automatic restore daemon,
so after a node reboot, a guard stop or a manual stop, run `cluster start`
again. The guards are systemd units on the nodes; `cluster stop` tears them
down, `cluster start` installs them fresh.

If a node reboots, verify the image content, kernel and model on all three
nodes before restarting. A partial start leaves some ranks running; use
`cluster stop --apply` and start again rather than launching a second engine.

## Image rebuild and upgrade

After changing the reference pin or the layer's image-related settings:

1. Stop the running layer.
2. Update the reference checkout to the new pinned commit.
3. Rebuild (`build prepare`, `build image --apply`) and sync (`cluster sync
   --apply`).
4. Copy the layer configs again if the recipe changed them.
5. Start with `--change-shape --replace` and re-verify.

Do not mix an old image on one node with a new image on the others. The
reference preflight checks content identity across all three nodes and refuses
a mismatch.

## Rollback

The previous major release (1.26.0) is the b12x stack in the same tree:
`config/cluster.env`, `launch/` and the old tools. To return to it, stop the
2.0.0 layer, follow the 1.x quick start in the 1.26.0 README (available in the
repository history) and start its launcher. The two stacks use different
images, launchers and memory controls; do not run both at once. The model
weights are shared, so the checkpoint directory does not need to change.

For a rollback within 2.0.0 (for example, to a previous layer JSON), restore
the previous `config/serving-reference-1m-4k.local.json`, run `cluster stop`,
then start with `--change-shape --replace`.

## Logs and state

The reference puts the container logs on each node's Docker log; `cluster
start` prints its own plan and readiness lines to the terminal. The engine's
`/metrics` is the source of truth for KV capacity, concurrency and request
counts. `/health` only says the API process is up; a guard that kills a rank
makes `/health` fail after the fact, so check `docker inspect` and the node's
memguard journal when a request fails.

## Old 1.x files

`launch/`, `config/cluster.env` and the old helper tools under `tools/` are the
1.x b12x path. They are kept for history and comparison; 2.0.0 does not invoke
them. When in doubt, use the reference CLI and the three layer configs listed
in [`CONFIGURATION.md`](CONFIGURATION.md).

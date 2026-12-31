# Operations

The reference `bin/spark` CLI owns the lifecycle. Every command that changes a
node requires the layer profile before the subcommand:

```sh
PROFILE=config/serving-reference-1m-4k.local.json
bin/spark --cluster-config "$PROFILE" cluster start --apply ...
```

The memory layer is mounted from `cache/layer`; the valve is a separate head
user unit. Neither changes the start/stop commands.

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

Before a first start, copy `layer/` to the reference checkout's `cache/layer`:

```sh
mkdir -p cache
cp -R /path/to/ds41-flash-tp3-3x-spark/layer cache/layer
```

The arm mounts `cache/layer` at `/opt/ds41-layer` and
`cache/layer/ds41layer.pth` at
`/usr/local/lib/python3.14/dist-packages/ds41layer.pth`. `cache/` is
git-ignored by the reference; the files survive a `git clean -fd` of `config/`.

## Valve (head only)

Install the page-cache valve as the serving user on the head; it is a user
unit, not a kernel/driver change. The helper is a narrow root script.

```sh
sudo install -o root -g root -m 0755 tools/vm-drop-caches /usr/local/sbin/vm-drop-caches
mkdir -p ~/.local/lib/ds41 ~/.config/systemd/user
install -m 0755 tools/mem-floor-valve.sh ~/.local/lib/ds41/mem-floor-valve.sh
install -m 0644 tools/mem-floor-valve.service ~/.config/systemd/user/mem-floor-valve.service
sudo loginctl enable-linger "$USER"
systemctl --user daemon-reload
systemctl --user enable --now mem-floor-valve.service
systemctl --user is-active mem-floor-valve.service
```

The unit reads true headroom (Normal-zone free pages minus the kernel reserve)
and, below `FLOOR_MIB=1400`, calls the helper under `sudo -n`. The serving user
needs permission to run `/usr/local/sbin/vm-drop-caches` without a prompt; if
it is missing, the valve logs `RECLAIM FAILED` and keeps polling. Change the
floor with a drop-in (not by editing the installed unit):

```ini
[Service]
Environment=FLOOR_MIB=1400
```

The valve is independent of the reference's guard units: `cluster stop` does
not stop it. Its log is the user journal plus the valve's own log; the desk
test is `tools/test-mem-floor-valve.sh`.

## Start

```sh
bin/spark --cluster-config "$PROFILE" \
  cluster start --apply --change-shape --replace
```

- The layer's overlay removes the reference shape's benchmark requirement, so
  the start reports a qualified-config-drift warning rather than refusing. The
  reference's `--unqualified-shape` option is accepted but not needed for this
  layer; the quickstart omits it.
- `--change-shape` allows the start to replace a running engine whose shape
  differs; `--replace` replaces the profile's own stopped container. Both are
  safe on a fresh start.
- `cluster start` checks the kernel, fabric, cabling, image, model and guards,
  installs the **2 GiB startup** memguard on each node, launches the three
  ranks, waits for API/JIT readiness and switches to the **1 GiB steady**
  guard with the **2 GiB warning line**. In the memory-layer validation,
  `API ready` appeared at about 80 s and `/v1/models` passed at about two
  minutes on a warm cache. A cold first start compiles kernels into the JIT cache
  and can take much longer (the reference warns up to about 45 minutes); later
  starts reuse the cache.
- Do not start a second profile while this one is running. The reference's
  `--replace` replaces only the container with the same name; another shape
  keeps the GPU and is reported as an existing serving container.

## Verify

```sh
curl -s http://spark-head:8600/health
curl -s http://spark-head:8600/v1/models
curl -s http://spark-head:8600/metrics | grep -E 'kv_cache_size_tokens|kv_cache_max_concurrency'
docker logs --tail 300 ds41-flash-tp3 | grep -E '\[ds41layer\]|Application startup complete'
docker inspect -f '{{.State.Running}}' ds41-flash-tp3
systemctl --user is-active mem-floor-valve.service   # head, serving user
```

Expected: health 200; `/v1/models` contains `uncensored`, `main` and
`deepseek-v4.1-flash`; `kv_cache_size_tokens="5485052"`;
`kv_cache_max_concurrency` about 5.23; container running; the container log
shows `[ds41layer] admission armed` and `[ds41layer] trim armed`; the valve unit
is active on the head. `cluster start` prints the `API ready` and
`cluster ready` lines and the per-node memguard lines: `startup ... 2 GiB`,
`steady ... 1 GiB`, `warn line 2 GiB`. The engine's own log carries Uvicorn's
`Application startup complete.` line followed by request logs, not an
`API ready` line.

A warm-up request is useful before measuring: a short chat and one long prompt
of several thousand tokens confirm both the short and chunked-prefill paths
and leave the engine ready for clients.

## Stop

```sh
bin/spark --cluster-config "$PROFILE" cluster stop --apply
```

This stops the engine container and the per-node guards. It is safe to stop a
stopped deployment; the reference reports absent nodes individually. The valve
is a separate user unit and keeps running. To restart after a stop, run the
start command again (include `--replace` so a stopped container is replaced).

## Reboots and guards

The reference installs a 2 GiB startup guard and a 1 GiB steady guard with a
2 GiB warning line on every node. A guard stop kills the rank; the recipe has
no automatic restore daemon, so after a node reboot, a guard stop or a manual
stop, run `cluster start` again. The guards are systemd units on the nodes;
`cluster stop` tears them down, `cluster start` installs them fresh. The valve
is a user unit and needs lingering enabled so it survives logout; it is not
torn down by `cluster stop`.

If a node reboots, verify the image content, kernel and model on all three
nodes before restarting. A partial start leaves some ranks running; use
`cluster stop --apply` and start again rather than launching a second engine.

## Memory signals

Each node's memguard journal is the authority for guard events. A kill line
reads `killing ds41-flash-tp3 during steady: MemAvailable ... below ...`; the
warn line is logged only and never replaces the kill. The API server log
(`docker logs ds41-flash-tp3`) carries the layer lines:

- `[ds41layer] admission armed ...` once at startup, with the floor and wait;
- `[ds41layer] trim armed ...` once at startup, with idle/force settings;
- `[ds41layer] trim: forced after ... returned ... MiB in ... ms` and
  `[ds41layer] trim: idle ...` when a trim returns above its log threshold;
- `[ds41layer] held a request ... ms` when admission pauses a request,
  including its own reserve and the admission mode (`fifo`, `backfill` or
  `relief`); throttled to one line per 5 s. `GET /v1/admission` also exposes
  `backfill_admits` and `relief_admits`.

The head valve logs its drops to the user journal and its own log; a drop line
records true headroom before/after and the recovered MiB. Normal operation is
silent: the valve only logs when it drops, and the layer logs only at arm,
trim or hold events.

## Image rebuild and upgrade

After changing the reference pin or the layer's image-related settings:

1. Stop the running layer.
2. Update the reference checkout to the new pinned commit.
3. Rebuild (`build prepare`, `build image --apply`) and sync (`cluster sync
   --apply`).
4. Copy the layer configs and `layer/` again if the recipe changed them.
5. Start with `--change-shape --replace` and re-verify.

Do not mix an old image on one node with a new image on the others. The
reference preflight checks content identity across all three nodes and refuses
a mismatch.

## Rollback

The previous major release (1.26.0) is the b12x stack, archived at the
**v1.26.0** tag/release: its `cluster.env`, `launch/`, `patches/` and
old tools are in that archive, not in the current tree. To return to it, stop
the 2.1.x layer, check out v1.26.0 (or its tree), follow the 1.26.0 README and
start its launcher. The two stacks use different images, launchers and memory
controls; do not run both at once. The model weights are shared, so the
checkpoint directory does not need to change.

For a rollback within 2.1.x (for example, to the 2.0.0 layer JSON), restore the
previous `config/serving-reference-1m-4k.local.json`, put the previous layer
state in `cache/layer` (or remove the layer mounts for a 2.0.0 rollback), run
`cluster stop`, then start with `--change-shape --replace`. The valve can stay
running; it is independent.

## Logs and state

The reference puts the container logs on each node's Docker log; `cluster
start` prints its own plan and readiness lines to the terminal. The engine's
`/metrics` is the source of truth for KV capacity, concurrency and request
counts. `/health` only says the API process is up; a guard that kills a rank
makes `/health` fail after the fact, so check `docker inspect` and the node's
memguard journal when a request fails. The layer's own lines and the valve log
are the first places to look for memory holds, trims and cache drops.

## Old 1.x files

`launch/`, `patches/`, `cluster.env` and the old helper tools are the
1.x b12x path, archived at **v1.26.0**; they are not in the current tree and
2.1.x does not invoke them. The restored `tools/mem-floor-valve.sh`,
`tools/vm-drop-caches`, `tools/mem-floor-valve.service` and
`tools/test-mem-floor-valve.sh` are current 2.1.0 files. When in doubt, use the
reference CLI, the three layer configs listed in [`CONFIGURATION.md`](CONFIGURATION.md),
`layer/`, and the head valve.

# FIXLOG — 2.1.0

Findings from the 2.1.0 memory fix and the reference move. The 1.x fix log is
in the repository's 1.x history (archived at v1.26.0); this file records the
changes and traps specific to the reference stack and the memory layer.

1. **A 2 GiB steady guard kills normal bursts.** The reference stack at 3/2 was
   calibrated to the five-1M battery (trough about 2.1 GiB). A four-request
   burst dropped available memory by about 0.9 GiB in two seconds and crossed
   the 2 GiB line by about 50 MiB; the guard killed the container while the
   kernel and KV pool were healthy. The kill level was 1,996 MiB (1.95 GiB),
   52 MiB below the 2 GiB line. The fix is 3 GiB startup / **1 GiB steady**
   with a **2 GiB warning line**, not a bigger KV or a restart. Check the
   memguard journal for `killing ... during steady` when a rank disappears.
2. **The 1.x memory engineering is still needed.** The reference stack has no
   in-container admission or trim; its 64 KiB + memory-saver path is the
   reference's stronger memory answer but requires host surgery. On standard
   Spark, restore the 1.x front door and trim in `layer/` and the head valve.
   The memory-layer validation measured: about 570 MiB returned over six forced
   trims; post-trim API RSS readings 1.5–1.9 GiB (1.8 GiB after concurrency,
   not a sustained fall); the valve tripped at about 0.7 GiB true headroom and
   recovered about 1.3 GiB; worst available-memory trough about 2.3 GiB; no
   guard warning, kill or OOM. The 2 GiB warning line and 1,500 MiB admission
   floor were not reached.
3. **The `.pth` hook is a site hook, not a source patch.** `layer/ds41layer.pth`
   adds `/opt/ds41-layer` and imports the module at Python site startup. The
   module arms in PID 1 of each container: admission is effective where the
   API app is built (the head), the trim also arms in the worker containers'
   PID 1, patches `vllm.entrypoints.launchers.app.build_app`, starts the trim
   thread, and is fail-open. The launcher's `api_server.entry.py` imports `build_app` from
   that module, so the patch must happen at site startup, before the entry
   module loads. It does: tested in the image and confirmed by the
   `[ds41layer] admission armed` line in the API server log.
4. **Admission is a wrapper, not middleware, on this reference app.** The
   reference's `build_app` calls `sagemaker_standards_bootstrap`, which has
   already built the middleware stack; `app.add_middleware` then raises
   `RuntimeError`. The layer catches that and wraps the returned ASGI app while
   delegating attribute access. All requests (health, models, metrics, protocol,
   quality, price, burst, 5×1M, 16×335K) passed through the wrapper; the hold
   path is unit-tested. Log line: `admission armed via wrapper`.
5. **Admission never refuses.** The hold is `await asyncio.sleep` in the event
   loop, not a blocking sleep; `/health`, `/metrics` and the model list pass
   immediately. The floor is 1,500 MiB, above the 1 GiB kill line and below the
   2 GiB warning line; max wait 180 s. In the memory-layer validation it did
   not hold any request because available memory stayed above the floor; the
   the 2.0.0 low of 1.95 GiB would also have been above the floor. It is a safety
   net, not the measured fix.
6. **The trim needs the running-request count.** `vllm:num_requests_running` is
   read from the in-process Prometheus registry. The trim runs when idle for
   30 s or at most once per 120 s while at most two requests are running; the
   returned MiB and milliseconds are logged. `malloc_trim` is a no-op on
   allocators without it. Six forced trims in the validation returned about
   a few to about 250 MiB each, under 20 ms; the old 1.x kit returned about
   112–115 MiB per forced trim.
7. **The page-cache valve is not a guard.** It reads true headroom (Normal
   free minus min reserve), drops clean cache and reclaimable slab only, and
   never touches process memory. It is a head user unit with lingering; it is
   not stopped by `cluster stop`. In the validation the canonical new unit
   logged one drop at about 0.7 GiB true headroom and recovered about 1.3 GiB;
   its desk test is 188 checks. It needs `sudo -n /usr/local/sbin/vm-drop-caches`;
   a failed reclaim is logged as `RECLAIM FAILED` and the valve keeps polling.
   A duplicate old valve unit (`ds41-mem-floor.service`) was also running
   during the validation window; the new unit made the measured drop and the
   old unit was retired after the window.
8. **One renderer tokenizer thread.** With eight or two renderer workers, the
   earlier five-1M wave exceeded the old 2 GiB guard (killed at about 1.5 GiB
   headroom); one worker passed. The memory-layer validation with one
   worker held about 2.3 GiB available-memory trough and tracked the reference
   price within a few tenths of a percent. Eight workers were not retested under the new
   1 GiB guard; one worker is retained for margin. The flag must be in
   `serve_args`; a sizing-block setting alone was not enough.
9. **Full 1M on the 4 KiB kernel.** The reference's `tp3-triangle` default uses
   the 64 KiB kernel and memory saver. The layer overrides the kernel release,
   page size and memory-saver flag and sets the full 1M/16-sequence sizing; the
   kernel release is recorded as `7.0.0-1027-nvidia` with 4096-byte pages.
10. **The reasoning field is `reasoning`.** The reference returns thinking in
    `reasoning` (not `reasoning_content`); a client reading only the latter may
    treat a thinking-on response as empty. Streaming emits reasoning deltas
    before content.
11. **A 32-token needle answer ends inside thinking.** Long-context needle
    probes need a `max_tokens` large enough for the default reasoning plus the
    answer; 32 tokens truncated the answer before it started. The recipe's
    needles use 128 tokens at the prompt threshold.
12. **Image IDs differ across nodes; content does not.** A locally built image
    carries different IDs per Docker store. The content check compares the root
    layer list, runtime config and vLLM tree; an image-ID difference alone is
    not a content difference.
13. **Clean reference checkout.** Build and start require a clean reference
    checkout; copying configs from macOS can leave AppleDouble `._*` files in
    `config/`. Use `COPYFILE_DISABLE=1` for the copy or remove the `._*` files;
    the reference's clean-repo check is strict.
14. **Shape changes and the running engine.** `cluster start` treats a shape
    change as a refusal unless `--change-shape` is passed; `--replace` only
    replaces the profile's own container. A different serving container on the
    GPUs is reported and must be stopped by its own profile.
15. **Config drift, not a benchmarked shape.** The layer's overlay removes the
    reference shape's benchmark requirement, so a start reports a
    qualified-config-drift warning rather than refusing. `--unqualified-shape`
    is accepted and harmless here, but it is not required for this layer. It
    does not mean the engine is untested; it means the shape is not the
    reference's release-qualified default (which is the 64 KiB path).
16. **The valve and layer must actually be active after a start.** A qualified
    start must show the container env `DS41_ADMIT=1`/`DS41_TRIM=1`, the layer
    mounts, the `admission armed` and `trim armed` log lines, and memguard
    active on all three nodes; a start that silently loses the layer is not
    qualified. The valve is a separate user unit and must be checked with
    `systemctl --user is-active mem-floor-valve`; in the validation a duplicate
    old unit was also running and is now retired.
17. **1.x files prune.** 2.1.0 removes the unused b12x `launch/`, `patches/`,
    `cluster.env`, old helper tools and the 1017 delta manifest; the
    valve files are restored because they are used, and `layer/` is new. The
    1.x stack is archived at v1.26.0. Do not mix the archived 1.x launcher or
    b12x image with the reference stack.
18. **Memory-layer logs are startup lines.** `[ds41layer] admission armed`,
    `[ds41layer] trim armed` are emitted once at API-server startup; trims and
    held requests are logged as they happen (trim only above a return
    threshold). Read the container log with enough tail to include the startup
    lines; the layer's startup lines are early in the API server log.

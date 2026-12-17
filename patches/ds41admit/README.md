# ds41admit — hold a new generation request at the door while the node has no room

**The problem.** On a unified-memory node carrying a large model and the API server,
a burst of cold long-context requests can raise the API server's and engine's working
set faster than memory is returned. The node is better off delaying the next request
than being killed while holding work it cannot complete.

**What it does.** An ASGI middleware on the generation endpoints. When a request
arrives it reads `MemAvailable` from `/proc/meminfo`. If the reading is below
`DS41_ADMIT_FLOOR_MIB`, the request is held — in 250 ms asynchronous sleeps — until
room appears, up to `DS41_ADMIT_MAX_WAIT_S`. A held request waits and is
**never refused**; when the wait runs out it proceeds anyway. The middleware
imposes no request ordering or capacity limit; each held request waits
independently. `/health`, `/metrics`,
the model list and other non-generation paths always pass through. An unreadable
`/proc/meminfo` delays nothing.

**What it does not touch.** The engine, the scheduler, the KV pool, the tokenizer,
the stream. It decides *when* a generation request enters the process that is about
to allocate for it.

**Cost when there is room.** One `/proc/meminfo` read per generation request; no
lock and no added delay.

**Switch.** The shipped profile sets `DS41_ADMIT=1`; `0` disables it and the
bootstrap then proves the middleware is absent from the app the server builds. The
kit's own fallback with the variable unset is off. `DS41_ADMIT_FLOOR_MIB=1200`,
`DS41_ADMIT_MAX_WAIT_S=180`, `DS41_ADMIT_POLL_MS=250`.

**Signal and limits.** `MemAvailable` is a coarse low-water reading, not the
recipe's true-headroom metric. The memory-floor valve reads true headroom as
Normal-zone `(pages free - min) × 4 KiB` from `/proc/zoneinfo`; the boot and
preflight probes use a separate reclaimable-memory formula (see
`../../docs/KNOWN-ISSUES.md`). This middleware uses `MemAvailable` only to
decide whether to delay entry. If your kernel's `/proc/meminfo` reports a
value that is not useful for that decision, set `DS41_ADMIT=0`.

**Install and tests.** The bootstrap copies `ds41admit_boot.py` into the image's
site-packages and runs `install.py --apply`, which appends a block to
`vllm/entrypoints/launchers/app.py` that wraps `build_app`. `install.py --verify`
checks that the hook is present and that `build_app` is wrapped.
`golden_test.py` tests the middleware's decisions, its bounded wait and event-loop
responsiveness; `shape_check.py` calls the image's real `build_app` and fails unless
the gate is attached to the app the server builds (or, when disarmed, unless it is
provably absent). The launcher mounts the kit even when disarmed so that absence can
be checked.

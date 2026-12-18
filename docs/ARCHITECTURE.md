# Architecture — ds41-flash-tp3

How the three boxes spend memory, prefill, decode and transport, and where the walls are. The README is the quick start; this is the long form.

## The host memory floor: `vm.min_free_kbytes`

On unified memory the model's ~95 GiB **per rank** (its TP shard) is device
memory: it is not counted in any process, cannot be reclaimed and cannot be
swapped. Everything else
on the box (the engine's own host-side state, the container runtime, sshd,
systemd) shares what is left — a dozen GiB or so on this hardware, nearly
all of it in use once the engine is warm. **`vm.min_free_kbytes` fences off
the last part of what is left.** It is a watermark, not an allocation: the
pages stay "free", but ordinary allocations are not allowed below it. The
reserve exists so that atomic and other high-priority allocations still
succeed when the box is full — and on this hardware, where there is so
little left, a generous one costs real capacity.

The reserve is split across zones and becomes each zone's `min` watermark,
below which normal allocations cannot go. With the reserve set to 1 GiB, a
head that showed about 1.2 GiB as free had only about 0.2 GiB that an
ordinary allocation could reach. It sat just above its reserve line while
ordinary allocations were already failing, and each OOM kill freed almost
nothing: the memory that showed as "free" was out of reach.

Lowering the reserve to 256 MiB moves that fence down by about three
quarters of a GiB, and **no more than that**. That is how much further an
ordinary allocation can go before the kernel refuses it. Almost none of it
shows as free memory: page cache is reclaimable, so it promptly fills
whatever the kernel stops holding back and gives way again when something
needs it. Two readings are easy to misread:

- `MemAvailable` reads far higher afterwards (it jumped by about 2 GiB on
  one serving boot). That is arithmetic, not memory: the kernel subtracts
  each zone's `high` watermark from free pages and credits page cache only
  above the `low` watermark, so lowering the reserve raises the reading on
  its own. It misleads the other way too — see the note under
  Hardware, where it reads zero while GiB are free. The front-door admission
  gate (below) uses this reading only as a coarse low-water trigger for
  delaying a new request, never as a headroom measure.
- The free memory sitting above the new fence rose by only a few tens of
  MiB on that same boot, because page cache took the rest.

To judge what a node can still take, compare `pages free` with `min`;
never by a `MemAvailable` jump. To read the true margin on a serving box:

```sh
awk '/^Node 0, zone +Normal/{z=1; next} z && /^Node 0, zone/{exit}
     z && /pages free/ && !/^ *nr_free/ {f=$3}
     z && /^ +min +[0-9]/ && !/ratio/ {m=$2}
     END {if (f == "" || m == "") exit
          printf "free %d MiB, reserve line %d MiB, above the reserve %d MiB\n",
                 f*4/1024, m*4/1024, (f-m)*4/1024}' /proc/zoneinfo
```

It prints nothing if it cannot find the Normal zone. The values in
`/proc/zoneinfo` are 4 KiB pages on these boxes, and the snippet reads the
Normal zone, where ordinary allocations live. **"Above the reserve" is how
much an ordinary allocation can take without waiting for reclaim.** It is
not a fixed number. The kernel lets page cache fill memory down to its
`low` watermark, so on a node whose cache is full it sits only a little
above `min` — roughly an eighth to a quarter of a GiB on these boxes at
this reserve — and it is higher soon after cache has been dropped; the
workers on this recipe read well over 1 GiB. A single low reading is not a
fault.

The failure state is the reading at zero and staying there, with no clean
file pages left to reclaim: then any request that needs memory can fail to
allocate. That is how it failed on the node this was measured on: the
kernel was not swapping (`vm.swappiness` was 0, and the swap devices the
node has went unused), so it killed processes instead. This recipe does not
set swappiness. With swapping enabled the same squeeze is expected to show
up as stalls first; that posture has not been measured, and neither has the
valve below in it.

Page cache takes three numbers, all in `/proc/meminfo`, and no arithmetic
on them says exactly what a drop will recover:

```sh
awk -F: '$1=="Active(file)" {af=$2} $1=="Inactive(file)" {i=$2} $1=="Shmem" {s=$2} $1=="Mapped" {m=$2}
     END {if (af == "" || i == "" || s == "" || m == "") exit
          printf "clean file pages %d MiB, mapped in total %d MiB, shared memory %d MiB\n",
                 (af+i)/1024, m/1024, s/1024}' /proc/meminfo
```

- **Clean file pages** (`Active(file)` + `Inactive(file)`) are copies of
  data that exists on disk. The kernel can reclaim every one of them.
- **Shared memory** (`Shmem`) exists only in memory. It is not in the
  file-page figures at all — it is swap-backed and sits on the anonymous
  lists — so nothing but swap reclaims it.
- **Mapped** counts the pages processes have mapped into their address
  spaces, file pages and shared memory together. A *drop* cannot evict a
  file page that a process has mapped — a shared library in use, for
  example — though the kernel still reclaims it under pressure. The kernel
  does not say how much of `Mapped` is file pages, which is why the amount
  a drop will free cannot be computed from these three.

So read the margin together with the first number, knowing that a drop may
free only a small part of it. An upper bound on what a drop can free is the
file pages minus (`Mapped` − shared memory), which is the least that can be
mapped file pages. With the valve running, that came to about 70–110 MiB on
the node measured, and drops gave back tens of MiB each — about 60 in the
one measured this way. A margin that is low while the node holds GiB of
clean file pages is not the failure state; it is holding a cushion it is
not using, and the part a drop can free is the unmapped part. The kernel
reclaims that cache only when an allocation presses against the watermark,
so each request that needs memory pays the reclaim itself, under pressure,
and there is no room for a burst. On this recipe the node that runs the API
server lives there: it carries the API server and the engine core on top of
its own model rank, about 1.5–2 GiB more host memory than the others. Under
ordinary chat traffic it was reading a few dozen MiB above the reserve
while holding about 1.8 GiB a drop could free, accumulated over a day. One
drop — made by hand, before the valve existed — took the margin from about
0.1 GiB to about 1.8 GiB with the lane serving. What accumulates in that
cache is ordinary file output — logs and telemetry — not model data: with
`LOAD_FORMAT=b12x` the loader and the memory-table reader open their files
`O_DIRECT` (the conservative safetensors fallback does go through the page
cache), and the engine's own shared segments are shared memory.

A reserve is too high when it fences off most of what the node has left,
as 1 GiB did on the head above. `pages free` sitting close to `min` is not
by itself that sign, since it happens at any setting once the cache is
full. Every available-memory figure elsewhere in this recipe was read with
the reserve at 1 GiB. The reserve is read with `sysctl vm.min_free_kbytes`
and lowered live with `sudo sysctl -w vm.min_free_kbytes=262144`. **Make it
survive a reboot** on every box (the valve's floor assumes this reserve):

```sh
echo 'vm.min_free_kbytes=262144' | sudo tee /etc/sysctl.d/60-ds41-min-free.conf
sudo sysctl --system
```

Without the file the live setting reverts on the next boot and the valve
runs against a 1 GiB reserve. When two files set it, the later file name
wins. Raising it again is one command
too, but do that with the lane idle: a higher reserve fences off memory
that a loaded node is already using. The 1 GiB the nodes this was measured
on ran with was not a kernel default — the kernel's own default on this
hardware class is a few tens of MiB. The valve below was measured with the reserve at
256 MiB — on an idle lane and under ordinary chat traffic, not under a deep
fill, and not through a boot.

Any test or gate with an abort floor on free memory needs re-basing: it
reads about three quarters of a GiB lower at 256 MiB whenever memory is
pressed down to the fence. The launcher's boot probe does not. During the
load it samples `MemFree + SReclaimable + file pages − Unevictable` — a
total the reserve does not change, since it counts the free pages and the
cache together — and when the container exits (or after 45 minutes) prints
one advisory line, `HEADROOM GATE`, comparing its lowest sample with a
fixed line of about 1.9 GiB. Nothing acts on that verdict. On its last run
the lowest sample came in at a little more than twice that line. It is a
different quantity from the margin above — larger, and shared memory is no
part of it — so read it as a check on the load, not as the node's margin
afterwards.

### A valve that keeps the margin

When the cause is clean file cache, the state above needs no restart and
no setting: dropping it returns the margin at once.
`tools/mem-floor-valve.sh` does that automatically, so the margin does not
settle there. Every 10 s it reads the margin. Under 1,000 MiB, it asks the
kernel to drop clean cache and reads the margin again. It does not try to
predict what a drop will recover — the kernel does not report that. After
a drop that gives back less than 128 MiB it doubles the wait before the
next one, from 30 s up to 10 minutes; after one that gives back more, the
next follows as soon as 30 s later. A node whose margin is held by its
processes, not by cache, therefore sees at most one drop every ten
minutes, and every attempt says in the log what it gave back.

Leaving it running beside the engine was measured — in one installation,
on a node that was not swapping (`vm.swappiness=0`). A drop cannot reach
the model: the weights are in device memory, with `LOAD_FORMAT=b12x` the
loader and the table reader bypass the page cache, and the engine's shared
segments are shared memory. In one controlled drop — about 1 GiB of file
data read into the cache first, then dropped, with requests sent immediately
afterwards — the engine's processes took no major page faults
from the drop itself and a single 4 KiB page over the requests that
followed, and a 200-token generation took roughly the same time before and
after (within about ten percent, the size of the run-to-run spread). On a
node that swaps, treat the valve as unmeasured. Three rules keep it from
doing harm:

- **It never drops blind.** A margin it cannot read waits — and the valve
  says so, once, in its log.
- **It says what happened.** When a drop gives back little it writes `LOW`
  to its log and waits longer. It cannot create memory: a margin held by
  what the processes themselves have is not something a drop gives back,
  nor is one a growing process is eating (FIXLOG 39).
- **It does not trip on a healthy node.** With the margin at or over the
  floor it does nothing.

What it did on the node it was measured on: the margin had sat at a few
dozen MiB above the reserve; with the valve it held about 1.1–1.6 GiB when
idle, and under a burst of test requests it stayed above about 0.5 GiB.
The idle figure fell over one evening, from about 1.6 to about 1.1 GiB, as
the engine kept memory from real traffic — which a drop does not return.
Two limits: the floor was chosen against the idle margin and is not tuned
beyond that, and the valve has not been measured under a deep fill or
through a boot.

Install it on the node that runs the API server, as the user that runs the
engine, from a checkout of this recipe (the launcher does not stage
`tools/`):

```sh
# the helper: root-owned. The sudoers rule below lets sudo run exactly this, nothing else.
sudo install -o root -g root -m 0755 tools/vm-drop-caches /usr/local/sbin/vm-drop-caches
f="$(mktemp)"          # a private file: under a predictable name in /tmp another user could swap it
printf '%s ALL=(root) NOPASSWD: /usr/local/sbin/vm-drop-caches\n' "$USER" > "$f"
sudo visudo -cf "$f" &&
  sudo install -o root -g root -m 0440 "$f" /etc/sudoers.d/ds41-vm-drop-caches
rm -f "$f"

# the valve: a user unit
mkdir -p ~/.local/lib/ds41 ~/.config/systemd/user
install -m 0755 tools/mem-floor-valve.sh ~/.local/lib/ds41/
install -m 0644 tools/mem-floor-valve.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now mem-floor-valve.service

# a user's units stop when that user's last login ends, unless lingering is
# on: without this the valve dies the moment you log out
sudo loginctl enable-linger "$USER"
```

That rule covers the valve only. Both launchers try to drop the page cache
themselves before the load, and neither asks for the helper's command:

- `ds41-flash-tp3-up start` runs, on every box, `sudo -n sh -c 'echo 3 >
  /proc/sys/vm/drop_caches'` — with no `sync` — and prints `WARN: could not
  drop the page cache (passwordless sudo required)` on your terminal when
  it cannot.
- The per-box launcher it starts then runs `sudo -n sh -c 'sync; echo 3 >
  /proc/sys/vm/drop_caches'`, and when that fails writes `drop_caches
  SKIPPED` into `/tmp/ds41-boot-head.log`, `…-w1.log` and `…-w2.log` on the
  boxes.

sudo matches a command string exactly, so a rule for one of them does not
cover the other, and neither is covered by the helper's rule. Without
passwordless sudo for those commands the launchers go on booting, so drop
the cache yourself first: on every box, before `ds41-flash-tp3-up start`,
run `sudo sh -c 'sync; echo 3 > /proc/sys/vm/drop_caches'`.

To verify it:

```sh
sudo -n -l /usr/local/sbin/vm-drop-caches      # must list the helper: the grant took
~/.local/lib/ds41/mem-floor-valve.sh --status
#   true headroom 1300 MiB (floor 1000); clean file pages 940 MiB, mapped in total 1690 MiB, shared memory 820 MiB -> WAIT:headroom-ok
systemctl --user is-active mem-floor-valve.service
tail -3 ~/.local/state/ds41/mem-floor.log
```

`--status` prints one reading and what a valve whose wait is open would
decide; it does not know when the running valve last dropped. In the log,
every attempt is a `TRY` line, written before the drop, then a `RECLAIM`
line saying what it gave back — and, when that was little, a `LOW` line. A
helper that fails writes `RECLAIM FAILED`, carrying the
helper's exit code and the first line of its error output, and the valve
then waits as it does after a poor drop: after fixing a missing grant,
restart the unit, or wait up to ten minutes for the next try.
`mem-floor.csv` beside the log holds every reading (about half a megabyte a
day); nothing rotates either file. The settings are environment variables
listed at the top of the script. To change the floor, add a drop-in and
restart the unit — a drop-in takes effect only then, and it needs its own
section header:

```sh
systemctl --user edit mem-floor-valve.service
# in the editor, enter exactly these two lines, save, and close:
#   [Service]
#   Environment=FLOOR_MIB=1500
systemctl --user restart mem-floor-valve.service
```

Three things can stop the valve, and each shows in one place. If it cannot
create its state directory, or cannot write its log — at start or later —
or cannot write its CSV at start, it stops at once with the reason on its
standard error; `systemctl --user status mem-floor-valve.service` shows it.
After five starts in five minutes the unit gives up: fix the cause, then
`systemctl --user reset-failed mem-floor-valve.service` and start it again.
(A CSV that becomes unwritable later costs only the curve: the valve keeps
going and says so once in its log.) If the helper never returns,
the readings stop with it, and the log ends with a `TRY` line that has no
result; `systemctl --user restart mem-floor-valve.service` resumes it. If
the margin cannot be read at all, nothing is dropped, and the log gets one
`UNREADABLE` line — and a `READABLE` line once it can be read again.

To remove the valve: `systemctl --user disable --now
mem-floor-valve.service`, then delete
`~/.config/systemd/user/mem-floor-valve.service`, the drop-in directory if
you made one (`~/.config/systemd/user/mem-floor-valve.service.d/`) and
`~/.local/lib/ds41/`, run `systemctl --user daemon-reload`, and delete
`~/.local/state/ds41/`. If nothing else on the node needs them, also run
`sudo loginctl disable-linger "$USER"`, and remove the sudoers rule
(`/etc/sudoers.d/ds41-vm-drop-caches`) and the helper
(`/usr/local/sbin/vm-drop-caches`). The desk test needs no box and no
privileges (it does need `perl`) — `bash tools/test-mem-floor-valve.sh` — and
is safe to run on a serving node.

### The front-door admission gate

The valve works on the host margin after pages have been freed; the
front-door gate acts earlier, on arrival. `patches/ds41admit/` installs an
ASGI middleware into the API server's own app (by wrapping `build_app`), so
it sees a new generation request before the API server allocates its
tokenizer and prompt state. While `MemAvailable` is below 1200 MiB it holds
the request in 250 ms async sleeps, for at most 180 s, then admits it. It
never refuses, does not delay `/health` or `/metrics`, leaves the engine and
the KV pool alone, and fails open if `/proc/meminfo` is unreadable. The
shipped profile sets `DS41_ADMIT=1`; set it to 0 for the stock app, and the
boot shape check then proves the middleware absent. The kit's golden test
checks the decision cases and that `/health` still responds during a hold.
The low-water reading is used only as a trigger. True headroom is the
Normal-zone `(pages free - min) × 4 KiB` margin defined above; the boot
probe uses its own reclaimable-memory formula. `MemAvailable` can read zero
while memory is free (see [Known issues](KNOWN-ISSUES.md)).

### The front end's ratchet: the tokenizer piece cache

The reserve and the valve manage the margin; neither stops a process from
eating it. One that did is the front end's own work. Every chat turn
tokenizes the whole rendered prompt again, and an agent loop re-sends its
history on every turn. The stock encode builds the complete result in the
tokenizer's native backend first, and the process does not hand all of it
back: a ratchet that steps with each long turn, on the node with the least to spare.

`patches/ds41tokencache/` (on by default, `DS41_TOKENCACHE=1`) puts a bounded
piece cache in front of that call. The tokenizer splits an input at its
added-token occurrences and encodes the text between them independently, so
each piece's ids are a pure function of its text; the kit caches them and
cuts only at calibrated points. In a two-sided comparison on fresh boots,
three sessions climbing to ~420K tokens grew the stock front end by roughly
half a GiB at its peak and left it roughly two fifths of a GiB larger; with
the cache the growth was roughly an eighth of a GiB and flat, token ids were
identical to the stock encode on every prompt replayed, and a warm session's
first token arrived sooner on every session measured. In the first six
hours of one serving boot, about 96–98 % of prompt tokens came from the
cache.
Those figures come from a deployment of the same image on an
alternate-weights build (the splice route) under the concurrent-serving
tier, with `--long-prefill-token-threshold` at 1024, which was then a manual alternate
(the last card's profile used 2048; v1.25.0 records 1024 with the R8
override).

The kit fails closed to the stock encode on any doubt — build proofs, a
decline list, a sampled shadow verification — and logs nothing per call.
[`patches/ds41tokencache/README.md`](../patches/ds41tokencache/README.md) has
the mechanism, the knobs and the log lines.

It removes one ratchet, not growth itself: with the cache on, a fresh boot's
margin still fell by about one and a half GiB in its first six hours of
traffic. Keep the reserve and the valve, and watch the margin (FIXLOG 48).

### The 1214 literal-tokenization behavior

The 1214 reference encoder does not tokenize the whole rendered prompt as one
string. It tokenizes intact spans: added-token spellings written by the client
— in user text, tool results, tool schemas and similar fields — stay ordinary
text, while the template's own markers keep their control ids. The eight
grounding tokens remain control tokens only in assistant content, reasoning
and tool-call arguments. The reference also skips a user message whose content
is only tool results when it finds the last user turn.

The image's 2026-10-15 V4.1 tokenizer port predates that behavior and tokenizes
the whole rendered prompt, so a client-written added-token spelling can become
a control id. `patches/ds41escape/` (on by default, `DS41_ESCAPE=1`) appends a
block to `vllm/tokenizers/deepseek_v41.py` after the tokenizer piece cache when
both are armed. If a prompt contains a client-written spelling, it is
tokenized locally with a copy of the backend whose added vocabulary is cleared
and returned as token ids even when the caller asked for `tokenize=False`; the
generic renderer then takes its token-prompt path and does not re-tokenize the
text. Prompts without such a spelling keep the old text path, including the
piece cache when it is armed. A literal image-placeholder spelling in text is
text here while a real image part keeps its image token, a deliberate
deviation from the reference that matches upstream vLLM main. The kit README
records the pins, the vendor-derived golden fixtures and the remaining limits.

## The prefill step budget is the memory lever

The knob that controls the prefill **memory** transient is not the chunk
size — it is `MAX_NUM_BATCHED_TOKENS`, the scheduler's per-step token
budget. The engine fills that budget with whatever prefills are runnable:
two 4096-token chunks build the **same 8192-token step workspace** as four
2048-token chunks — that is the 8192 fallback; the shipped 2048 cap uses a
quarter of it, and the documented fill-first 4096 form uses half (a
~1–1.5 GiB class draw on host available memory at the 8192 fallback,
transient, in the first seconds of concurrent cold prefills). Lowering the
KV reservation does not touch it; on a
loaded box, that transient is what reaches kernel-OOM territory (FIXLOG
27).

The layer is the step budget itself. The shipped 2048 pair (v1.23.0)
roughly halves the worst inter-token gap a streaming chat sees beside
another chat's prefill, against the 4096 form (about 0.9 s against 1.5 s),
returns about 120,000 tokens of workspace to the KV pool, and costs about a
tenth of the deep-fill speed (~85 s against ~76 s on a 350K fill; see
Benchmarks). Concurrent cold prefills share the smaller step, and the
smaller budget scales the transient down with it. The 4096 form was measured
(on the coded-expert-scales kit) with four concurrent ~350K cold fills:
worst-moment available memory held a **~0.6–0.8 GiB band** on a fresh
boot, and again — same band, same completion count, same aggregate rate —
on a memory-drained boot immediately after. That was the shipped form
before v1.23.0; it is now the documented fill-first alternative (the 2048
pair is the live block in `config/cluster.env`; the 4096 fill-first pair
is commented).

How far that margin goes was checked at the box's worst shapes — as a
headroom test, not a capacity target. **With the coded expert-scales kit
armed (`patches/ds41-w3/` — shipped, and ON by default since v1.7.0),
eight concurrent deep fills — the sequence cap saturated — complete end
to end without approaching the kernel-OOM line, and a maximum-context
request keeps interactive decode beside them at sub-second gaps.** With
`DS41_W3=0` (stock kernel files), the margin is materially thinner: four
concurrent deep fills exhausted headroom, and a watch on free memory
stopped the lane. This recipe does not chase the envelope: the pool is sized so
the box has room to stay interactive. Pushing the reservation higher
buys little usable capacity, because the fill-time memory trough is
what binds on this stack, not pool occupancy (FIXLOG 20). Card your own
margin with a fill test of your own before promising co-tenants anything.
The shipped 2048 pair halves the 4096 transient. The last full card's
cold-fill wall was ~85 s on a 350K fill (see Benchmarks); v1.25.0 does not
re-card that wall for its changed default. The older threshold sweep
(2048/1024/0 at ~89/110/76 s) is FIXLOG 44.
Long-context retrieval was re-verified at full depth on this geometry
(3/3 at the context limit).

Since v1.25.0 the shipped profile also installs `patches/ds41mhc-tile/`.
At the 2048 step the mHC prefill projection then uses the vendor tile
geometry the engine otherwise selects only at 4096; numerics, dtype and the
split-FP32 residual contract are unchanged. The bootstrap applies it after
the image-identity gate; the kit's golden test and shape check gate the
boot. `DS41_MHC_TILE=0` restores the stock fallback.

### One posture, documented alternates

The recipe ships **one** posture; nothing here is a profile switch. If your
traffic differs, change the one knob and restart:

- **`VLLM_DS41_BOOST_CHUNK_TOKENS=1024`** — makes the literal 1024
  long-prefill threshold bind for default-priority traffic. The shipped
  profile keeps the chunk at 4096, so the root fix's R8 clause widens the
  running-pass clip and the 2048 step budget bounds it (see the config
  comments). The earlier serialized-prefill measurements (~1 s arrivals for
  ~110 s fills) were on a different stack; re-measure before adopting.
- **`--long-prefill-token-threshold 0`** — the unclipped alternate. The
  earlier serialized-prefill measurement was the fastest deep fill (~76 s);
  an arrival beside a fill waits for it. Re-measure on the shipped profile.
- **DSpark k=5 + `MAX_NUM_SEQS=8`** — the counting-oriented alternate: it
  raises counting- or repetition-style single-stream speed and gives up
  aggregate at 4–8 concurrent streams against the shipped k=3/12 pair. Set
  the two fields together in `SPEC_CFG`/`MAX_NUM_SEQS`; the root fix stays
  on. The depth dial above carries the measured trade.
- **Adaptive verification** and **sparknet** remain documented optional
  arms, not shipped defaults.

The shipped R8 input is `VLLM_DS41_BOOST_CHUNK_TOKENS=4096`; it is the root
fix's priority-chunk input, not a second threshold. The 2048 step budget
binds, so the clip does not.

Also budget-relevant: `MAX_NUM_BATCHED_TOKENS` is the knob whose
**raising** has killed worker ranks outright — 16384 OOM-killed both
workers during the b12x compile phase (FIXLOG 9), and any raise re-pays
kernel compilation on the next boot. Treat it as a memory knob first and
a speed knob second.

## The decode-step stack (all measured and kept, all one-line undo)

The single-stream figures are the b12x MoE backend plus
four additions, landed and A/B-measured one variable at a time:

1. **The LM-head kernel** — the engine hard-codes the `cutlass` MXFP8
   GEMV for linear heads; the image ships a b12x warp-MMA kernel ~2.1×
   faster at the decode shape with bit-identical output
   (`VLLM_MXFP8_LINEAR_BACKEND=auto`, +~6%).
2. **L2 behaviour** — the indexer's prefetcher stays ON (disabling was
   ~−5%); a 12 MB persisting-L2 set-aside is shipped as a small optional
   (`VLLM_GLM53_L2_PREFETCH_PERSIST_MB=12`; the GLM prefix is the upstream
   module's env name, reused by the DS4.1 prefetcher); its own contribution
   was never isolated (FIXLOG 47), so do not count it as a receipt.
3. **The b12x loader** — a boot win: ~32 s loads (vs ~190 s safetensors).
4. **The persistent compile cache** — ~60 s off every cold start after
   the first.

Each is a launcher line or a kit overlay; removing the line restores the
prior behaviour. Keep `B12X_AUTOTUNE=0` and the FlashInfer autotune off:
the b12x tuning arena self-budgets at **half of free memory and
pre-allocates it**, so on this unified-memory kernel nothing fails to
allocate and everything else starves — a full-race boot wedged every box
at the SSH layer. With autotune off, plans fall back to validated
heuristic cubins at decode parity; the cost is a one-time cold-prefill
penalty of a few percent per new document (prefix-cache hits — the bulk
of real traffic — unaffected).

## Transport: NCCL today, one-shot optional

The stock TP all-reduce rides NCCL over the triangle, with buffer caps
that matter (wall 1). The image's own one-shot RoCE collective
(`B12X_ROCENANTE`) cannot form on this fabric — it demands both RoCE
rails of a link, and the supported three-cable triangle uses one cable
per pair (NVIDIA's cluster guidance: "only one cable per link"). The
engine logs the failed connect and falls through to `PYNCCL` silently;
the gate asserts the engaged transport so the fallback is never silent
(VALIDATION 8).

`tp3-kit/sparknet/` ships an **optional layer** (per-peer-HCA-map
one-shot transport, Apache-2.0 wiring, fenced-NCCL build recipe)
measured at **~+5% single-stream and +12–15% two-stream aggregate**, no
memory cost. **The decode-throughput rows of the served-numbers table were
measured with the layer armed**; a stock boot runs the `PYNCCL` path and
lands roughly those deltas subtracted. The launcher refuses a half-armed boot. See
`launch/tp3-kit/sparknet/README.md` — including its GID-index trap
(`SPARKNET_ROCE_GID_INDEX=2` on boxes whose firmware carries the IPv4
GID at index 2 only) and the NCCL send-path fence patch it builds at
version parity.

## The bring-up: six walls and their fixes

Each is documented so you don't have to rediscover them. The full
symptom → root cause → fix table, including defects found in this
recipe's own scripts, is `docs/FIXLOG.md`.

### 1. NCCL connection buffers pin 4.7 GiB of host RAM

Default NCCL buffer sizing on a 3-node RoCE ring reserves ~4.7 GiB of
**pinned, unreclaimable** host memory per node. Fix (cut to 139 MiB):

```sh
NCCL_BUFFSIZE=1048576        # 1 MiB (default 4 MiB)
NCCL_LL128_BUFFSIZE=262144   # 256 KiB
NCCL_PROTO="^LL128"
NCCL_MAX_NCHANNELS=8
```

### 2. Engram tables stage ~31 GiB per rank in host memory

The 196B-parameter engram block ships two ~94.5 GiB table shards (~189
GiB **per node**; each rank reads its ~63 GiB share from local NVMe).
Without explicit configuration the loader stages ~31 GiB of rows into host
memory beside the ~95 GiB weight shard. The single setting that makes V4.1 bootable at TP3
on this hardware:

```sh
--engram-config '{"cpu_offload":false,"table_memory":"disk"}'
```

### 3. Weight loading: b12x ships (~32 s); safetensors is the fallback

The b12x O_DIRECT loader loads this checkpoint ~6× faster than
safetensors mmap with identical pool and decode; the historical
bring-up OOM (pinned bounce buffers adding 10–16 GiB during load) no
longer reproduces on this posture. On a smaller-memory configuration
that class of failure returns — the conservative fallback is
`--load-format safetensors` (kernel-evictable page cache, ~6× slower,
unconditionally safe).

### 4. The startup free-memory check

The fork checks available GPU memory at startup against gmu × total; a
busy head node fails the 0.92 default. gmu 0.85 ships, and both launchers
try to drop the page cache before the load. That is best-effort — it needs
passwordless sudo for the command — and what to do without it is under
*A valve that keeps the margin*.

### 5. Vocabulary divisibility at TP3

The vocabulary (129,280) does not divide by 3. The fork's runtime TP3
padding handles attention heads, o_groups and drafter experts, so the
checkpoint is the natural pull, and the lane served a single name
(`main`) through v1.8.0 — since v1.9.0 the recipe may serve multiple names
(`SERVED_MODEL_NAME="uncensored main"`); single-name values are unchanged.
The name-assertion that fired during bring-up is not present in the
pinned build.

### 6. io_uring requires seccomp=unconfined in Docker

The b12x I/O layer uses io_uring, which Docker's default seccomp profile
blocks: `--security-opt seccomp=unconfined`.

## Hardware

Three NVIDIA DGX Spark (GB10, 121.69 GiB unified CPU/GPU memory each) as
a full CX-7 RoCE triangle (one /24 per pair, one cable per pair, 200G,
MTU 9000) plus a management LAN.

Per-node memory budget:

| Component | Size (per node) |
|---|---|
| Model weights (this rank's TP shard) | 95.4 GiB |
| DSpark drafter | ~3 GiB |
| KV cache | ~4.8 GiB reservation |
| NCCL buffers (capped) | 0.14 GiB |
| CUDA context + framework | ~4 GiB |
| Compile/CUDA-graph arenas | ~2 GiB |
| Host OS + daemons | ~8 GiB |
| Unallocated remainder (page cache + headroom) | ~4.4 GiB |

This table is arithmetic, not a measurement — once the weights are
resident, the measured free memory on a loaded box can sit far below it
and moves with the page cache: observed readings range from tens of MiB
to a few GiB, and loads have been OOM-killed at the low end. Treat
headroom as a budget to measure: the launchers try to drop page cache
before the load (*The startup free-memory check*), and the boot probe
samples the minimum **reclaimable**
headroom across the whole boot and prints it (`MemAvailable` alone can
read zero on this unified-memory kernel even when memory is available).
If a boot is killed, the kernel log says so (`journalctl -k | grep -i
"killed process"`); the fix is freeing page cache before the load, not
lowering gmu. Under **serving** load, the transient that matters is the
prefill step budget — see its section.

## Engram on NVMe

The two ~94.5 GiB engram table shards (189 GiB per node) stay on each node's local NVMe and
are read on demand (`table_memory:disk`) — the same posture as upstream's
own three-node recipe. Auto-prefetch is arithmetically unavailable for
this checkpoint: the engine's precondition is that the checkpoint fits
inside 90% of memory available at load time, and ~510 GB never fits
inside 90% of ~121 GiB. If a smaller checkpoint ever exists, that
arithmetic changes; the prefetch question does not.

One cost of disk tables is addressed by the shipped kit at
**`patches/engram-host-hash/`** (part of the serving profile,
`DS41_ENGRAM_HOST_HASH=1`): the stock path runs a GPU hash → D2H →
**event synchronize** every decode step (~8% of worker wall-time, growing
under memory pressure). The kit computes the same 24 row-ids per token on
the host — bit-identical to the engine's own reference oracle by
construction — and stages them straight into the pinned buffers (share
drops to ~2%), guarded by a per-boot self-check. The shipped posture sets
`DS41_ENGRAM_HOST_HASH_STRICT=1`, so a mismatch fails the boot loudly; set it
to 0 to fall back to the native path instead.

## Vision: built in, one flag

The checkpoint carries a 32-layer ViT tower, and the fork ships the
matching image processor (constructed from the model config — no
`preprocessor_config.json`). The tower is built unconditionally; serving
it is one flag: `LIMIT_MM='{"image": 1024}'` (0 = text-only, tower
stubbed). Since v1.11.0 the default is the engine's natural ceiling —
1024 = the context window ÷ 1,024 tokens per image — so the context
length, not an image counter, is the only limit; the encoder's working
buffer is a fixed size regardless of this value.
Verified live: exact shape/color/position recovery through the
OpenAI-compatible endpoint; a 12-image ordered identification 12/12 in
~4 s; a full 32-image batch in ~4 s (~185 tokens per image after
downsampling). Text decode speed and the KV pool unchanged. Two caveats:
vision requests emit a short run of invisible completion tokens before
the answer — give `max_tokens ≥ ~200`; and per-image identification stays
strong at the limit while aggregate counting drifts (a 32-image batch
counted as 30).

**A second host-memory cost: the image cache.** The engine also keeps a
host-side cache of processed images, keyed by the image's content, so the
same image is not processed twice. It is not tied to a conversation:
compacting or ending a chat does not free it; an entry leaves when newer
images push it out or the process restarts. The cache defaults to **4 GiB
per process**, on both the API server and the engine core — up to 8 GiB of
host memory on the node that has the least to spare. The shipped default
caps it at **0.5 GiB per process** (`--mm-processor-cache-gb 0.5` in
`EXTRA_SERVE_ARGS`), bounding the cache at 1 GiB on the node. How many
images that holds depends on their resolution; an image too large for the
cache is processed without caching, never refused. The cost of the cap is
that an identical image re-sent after it has been evicted is processed
again instead of served from the cache.

## Speculative decode: the shipped default and the depth dial

DSpark k=3 with `MAX_NUM_SEQS=12` ships on the serving profile. The measured
facts that shaped the depth choice:

- **The drafter is cheap and correct** (~3 GiB/rank, loads in seconds);
  it buys **~2× single-stream for a smaller pool** — the early
  capacity rejection was a pool verdict, not a stability one (the gap
  has since closed — see [Configuration](CONFIGURATION.md)).
- **The 8-stream ceiling was the scheduler, not the drafter**: with two
  parallel prefills the engine interleaves prefill chunks into decode
  steps and the spec path pays for the mixing. Serializing prefills
  (`PAR_PREFILLS=1`, one prefill slot) was the earlier serving tier that
  kept decode batches pure (FIXLOG 19, 28); since v1.22.0 the shipped
  profile runs two prefill slots, with the 0.1 share and v1.23.0's
  large-prefill boost. See Benchmarks for the last full card and the
  profile that produced it.
- **The unused MTP hidden buffer is not allocated.** DSpark drafts from the
  target's auxiliary hidden states, so the target-side MTP hidden buffer —
  `max_num_batched_tokens × hc_mult × hidden_size`, **80 MiB/rank** at the
  shipped 2048-token budget — is never read. `patches/ds41mtpbuf2/` skips the
  allocation and gives the model runner the collapsed-hidden-state fallback at
  the three accessor sites (otherwise the start-up dummy run would slice
  `None`). It is memory-only: no speed or quality change is claimed or expected.
- **Stale prefill reservations are settled after an abort.** The
  compute-share controller reserves a slot when a prefill is dispatched and
  settles it only when the quantum completes; a client disconnect before that
  could leave the reservation in place, pin prefill's virtual runtime above
  decode's, and leave a later short request unable to win a turn. The
  `patches/ds41-rootfix/` kit drains the reservation in `reset()` and at the
  `finish_requests` abort path, and logs when it actually settles one. Its
  R8 priority-chunk clause also sets the running-pass clip (see above);
  otherwise it is inert on healthy traffic. `DS41_ROOTFIX=0` is the stock
  scheduler.
- **The adaptive verifier is burst-only on this hardware**: its
  workspace is elastic and pins idle free memory near ~1.5 GB at every
  pool size tried. Kernel-side draft levers moved 8-stream only a few
  percent; per-batch depths + serialization compose but drop the
  deep-prefill trough under the floor, so the shipped profile is the
  plain k=3 drafter with two parallel prefill slots and 12 sequences. The
  adaptive field was measured both ways in one run on that k=3/12 posture
  with the root-fix kit in place (R8 sets the priority-chunk clip to 4096;
  the 2048 step budget bounds it), as the one field
  `enable_adaptive_verification` in `SPEC_CFG`: about a tenth more aggregate at
  eight streams, a touch lower at one and four (inside the run's own
  scatter); warm deep-prefill walls and the gaps between tokens during a
  fill unchanged; draft acceptance a few percent lower; quality gates
  clean. With the field on, the engram host-hash kit declines spec steps,
  so the reading includes that fallback. It still costs memory: on four
  concurrent deep prefills the node's available memory bottoms about half
  a GiB lower than on boots without it, the same shape in other runs.
  Its known hazard — the workspace holding memory after idle — did not
  show in one reading: after ten idle minutes on that boot the true
  headroom still read about 1 GiB; that was read once, not through a long
  session. A gain that shows only at eight streams does not justify that
  on a long-lived node.

**The depth dial, measured at the full pool (v1.8.0)** — `k` trades the
counting class against concurrent prose, and both ends are receipted on
this hardware class (greedy, identical prompts, three repetitions each,
aggregate across concurrent streams; bands, not single-point claims):

| depth | single-stream prose | 4–8 concurrent streams | counting-style single-stream |
|---|---|---|---|
| k=3 (+ `MAX_NUM_SEQS=12`) — **shipped** | ~flat vs k=5 | **~+10–15 % aggregate** | ~−25–30 % |
| k=5 (baseline) | baseline | baseline | baseline |
| k=7 | ~−15 % | ~−15 % | ~+15 % |

The depth ladder below was measured before the one-shot transport layer;
read it as **ratios**, not as absolute levels. The k=3 row's properties worth
knowing before switching:

- **Outputs are unchanged by construction**: greedy decoding with
  block-rejection acceptance reproduces byte-identical text across
  depths — verified across single- and multi-stream captures (the
  acceptance-rejection contract is exact, not approximate).
- **Acceptance rises as depth falls** (~0.45–0.50 accepted per drafted
  token at k=3 vs ~0.33 at k=5 on prose), which is why single-stream
  holds flat while the concurrent aggregate climbs.
- **The trade is real**: counting- and repetition-style single-stream
  work (enumerate, transcribe) loses roughly a quarter to a third at
  k=3. The shipped profile picks k=3/12 for concurrent chats and agent
  churn; for counting- or repetition-heavy single-stream work, k=5/8 is
  the documented alternate, and k=7 is the other end of the dial.
- Raising `MAX_NUM_SEQS` to 12 with k=3 showed **zero preemptions**
  across the churn battery and no memory-regression (the pool figure is
  unchanged to the token).

The shipped profile is this tier: `num_speculative_tokens=3` in `SPEC_CFG`
and `MAX_NUM_SEQS=12` in `config/cluster.env`. To return to the
counting-oriented tier, set k=5 and 8 sequences; everything else applies
unchanged. The earlier k=3 note (a 3.0 GiB middle tier, FIXLOG
21/22) described the pool-constrained era; the full-pool dial above
supersedes it.

## Shipped weights: the 1214 MoonMath build

The shipped checkpoint is
`MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored` @ `436dfd65` — an
abliterated (uncensored) community build of
`deepseek-ai/DeepSeek-V4.1-Flash-1214` @ `1589ebaa`. The two share the
architecture, quantisation, tokenizer, chat template and metadata. They
differ in 23 of the 48 shards and are otherwise the same model, so every
tuned serving constant, kit and boot gate applies unchanged. The upstream base
remains a drop-in alternative: pointing `MODEL_DIR` at it (or back at this
build) and rebooting is the whole switch; nothing is deleted.

**Splice, don't copy.** Diff the build's published shard manifest against
the base checkpoint's: 23 of 48 shards differ, the other 25 are
byte-identical and can be hard-linked from the already-staged base
(zero extra bytes). The config, index, tokenizer, tokenizer config and chat
template are byte-identical too. Verify every fetched shard against its
published SHA-256 and every metadata/chat-template file against the
publisher's published digest (a git blob SHA-1 for these non-LFS files)
before trusting it — never a local checksum file alone.

**The delta splice: the edited tensors only (~1.2 GiB instead of
~160 GiB).** The edit is small at the tensor level: 108 candidate tensors
in the manifest, 92 of them in the 23 shards whose layers changed — the
refusal direction projected out of two projections (the attention output
projection and the shared-expert down projection) across 23 layers. One
layer's tensors per shard *file*, so the edit sits across 23 of the 48 files
— which is why the shard route costs ~160 GiB. `tools/splice-delta.py` takes
the other route:

- it reads the tensor list for the build from
  `tools/abliterated-delta-moonmath-1214.json` (the 1017 manifest remains at
  `tools/abliterated-delta-moonmath.json`),
- fetches **only those tensors' byte ranges** from the publisher's shard
  files over HTTP range requests (no whole shard is downloaded — this tool
  hosts and redistributes no weight bytes),
- writes them into rebuilt copies of the base shards — the build's own
  shard header byte-for-byte, the base's data with the edited ranges
  replaced (the two layouts are asserted identical per shard first),
- **verifies every rebuilt shard against the publisher's published
  SHA-256** and deletes any mismatch, so an incomplete tensor list fails
  closed instead of producing a checkpoint that silently differs from the
  publisher's,
- refuses what it cannot verify — a **masked digest** (what the hub shows
  an anonymous reader of a gated build), a shard with no published SHA-256,
  a build with shards or a tensor layout the base does not have — and never
  writes into the base directory or any directory inside it,
- checks the metadata files and chat template against the publisher's
  listing **before it rebuilds anything** — a base copy that is not the
  build's own file stops the run with nothing written — then hash-checks and
  hard-links the 25 identical shards (zero extra bytes), copies those files,
  and writes a provenance marker.

```sh
python3 tools/splice-delta.py --base-dir /path/to/deepseek-v4.1-flash-1214 \
    --manifest tools/abliterated-delta-moonmath-1214.json
# -> a sibling directory: all 48 shards, the metadata files and the chat
#    template, plus _SPLICE_SOURCE.json; any other published file is absent.
#    Add _DOWNLOAD_COMPLETE.json as the Quickstart says before serving.
#    If a metadata file in the base is not the build's own, the tool refuses
#    before it rebuilds anything. (The build is public. For a gated one:
#    request access, `hf auth login`, then add --token-file
#    ~/.cache/huggingface/token — the token goes to the hub alone.)
```

Over a hundred times less download than the shard route, at the cost of
~160 GiB of local disk for the rebuilt shards. The tool's desk test —
`python3 tools/test_splice_delta.py`, synthetic shards and no network —
covers its bit-exactness and fail-closed properties, including the verified
copy of the optional chat template, and runs on Python 3.8, 3.9, 3.13 and
3.14. The result is the same checkpoint either way — serve it exactly as
described above.

**Gate the swap, don't trust the card.** A weights change is the one class
where a benchmark cannot catch the failure. The acceptance set for this
build was declared before its first boot: the capability battery (14/14), a
quality-degeneration comparison against **two** baseline runs of the
incumbent, refusal/empty rates, a million-token needle retrieval, a NaN
check, and a **paired** knowledge axis (285 fixed MMLU items, letter-only,
bootstrap CI) reported against the incumbent's own run on the same items.
The build passed the capability, quality-degeneration, refusal/empty,
needle and NaN gates; its knowledge accuracy was at parity (the bootstrap
interval included zero), and the KV pool was unchanged. No new full speed
card was run.

**Names and switching.** The shipped profile serves one API name, `main`;
the weights in `MODEL_DIR` are what distinguish the builds. The launcher
also accepts a space-separated `SERVED_MODEL_NAME` list (since v1.9.0), so an
operator who wants a second explicit name can add it; that is a naming
choice, not part of the weight switch. One boot changes between the upstream
base and the MoonMath build; nothing is deleted.

The validated build is
`MoonMath-ai/DeepSeek-V4.1-Flash-1214-uncensored` @ `436dfd65` — an external
community build, MIT, used here as weights input only.

# Can Burnout 3 be statically recompiled to native code? — measured, 2026-10-08

A feasibility measurement, not an opinion piece: [PS2Recomp](https://github.com/ran-j/PS2Recomp)
(commit of 2026-10-05) was built and run against this project's three Burnout 3 ELFs to find out
where it actually breaks. Numbers below are from that run, on Arch Linux / GCC 16.2 / 8 threads.

Short version: **the Emotion Engine side is a solved problem for this game; the rendering side and
the indirect-call explosion are not.** For a 60 fps racer, the unsolved parts are exactly the parts
that decide the frame rate.

## What was done

```sh
# tools (built clean, no patches needed)
cmake -S . -B out/build -G Ninja -DCMAKE_BUILD_TYPE=Release
cmake --build out/build --target ps2_analyzer ps2_recomp

# function map out of the already-analysed Ghidra program (B3 is stripped, so this is
# PS2Recomp's "preferred workflow" rather than its symbol-based fallback)
analyzeHeadless ~/b3_ghidra B3proj -process SLUS_210.50.elf -noanalysis \
  -scriptPath <ps2recomp>/ps2xRecomp/tools/ghidra \
  -postScript ExportPS2Functions.java b3.toml b3_map.csv

ps2_recomp b3.toml          # -> 71,109 .cpp files, 887 MB, exit 0
```

## What worked — better than expected

| | |
|---|---|
| Ghidra export on a stripped retail ELF | **7,776 functions**, 63,332 code labels, 71,108 CSV records |
| EE kernel wrappers auto-identified by pattern | **58** (`SetGsCrt`, thread/semaphore, `sceSifSetDma`, …) |
| Recompile | completed, exit 0 |
| Generated C++ | 71,109 files · 887 MB · **~10.2M lines** |
| Does it compile? | yes for ordinary functions, ~5.4 s each at `-O2 -msse4.1` |

**EE instruction coverage for Burnout 3 is effectively complete.** The run logs 4,494
`unhandled-instruction` errors, which looks alarming until you look at them:

- **2,383 (53%)** decode words whose bytes are printable ASCII — `0x7461642e` is `".dat"`,
  `0x756c6f76` is `"volu"`. These are strings that Ghidra mislabelled as functions.
- The remaining **2,111** all sit inside just **4** synthetic functions
  (`entry_004b9238`, `entry_004ca498`, `entry_004dd7e0`, `entry_004e2118`), spanning
  `0x4B9560..0x4E2664` — the data tail of the image, which ends at `0x4E2680`.
- **Zero unhandled instructions anywhere in the real code region.** MMI (128-bit SIMD) and VU0
  macro-mode instructions in B3's EE stream are all translated.

So the Ghidra function map needs curating, which is ordinary work, not a wall.

**Burnout 3 also has no overlay problem**, contrary to what the earlier notes in
`BURNOUT3_EATRAX_HANDOFF.md` imply by calling `0x3Fxxxx` an "overlay". `readelf` shows a single
`PT_LOAD`, `FileSiz 0x3E2680`, `MemSiz 0x1DCEA00` — all code is resident in the image and the large
MemSiz is just BSS (which is where the EATRAX object at `0x1E7A888` lives). Nothing is swapped in
from the disc, which is why patching `0x3Fxxxx` in the ELF works at all.

## Where it actually breaks

### 1. Indirect control flow — the dominant problem

| | |
|---|---|
| `control-flow` warnings | **5,524** |
| distinct unresolved `JR`/`JALR` sites | **4,076** |
| addresses promoted to runtime-dispatchable entries | **494,550** |

RenderWare is C++ and vtable-heavy, so most calls in this engine are indirect. The recompiler
cannot resolve them statically, so it promotes nearly half a million addresses to entry points and
routes those calls through `runtime->lookupFunction(0x...)`. Every virtual call becomes a table
lookup instead of a direct call — a correctness risk wherever the map is wrong, and the main
performance tax on the part that *is* native.

### 2. The output is not practically buildable as-is

The dispatch explosion produces single translation units that no compiler will chew through:

| Source file | Size |
|---|---|
| `FUN_0014d410_0x14d410.cpp` | **132.7 MB** |
| `FUN_0015e640_0x15e640.cpp` | 75.4 MB |
| `FUN_0015e710_0x15e710.cpp` | 75.4 MB |
| `register_functions.cpp` | 54.6 MB |
| `FUN_003fc640_0x3fc640.cpp` | 14.3 MB |

The 14.3 MB one **did not finish in 9 minutes** at `-O2`. The other four are 5–9× larger.
Meanwhile the 71,104 ordinary files at ~5.4 s each come to roughly **107 CPU-hours**, about
**13 h wall clock on 8 threads** — before the pathological ones, which need to be fixed upstream
rather than waited out.

### 3. Rendering stays emulated — this is the one that matters for frame rate

The recompiled EE code is native C++, but the graphics path is not:

- `ps2xRuntime/src/lib/vu/ps2_vu1_core.cpp`, `ps2_vu1_upper.cpp`, `ps2_vu1_lower.cpp` — VU1 is a
  **runtime interpreter**, not recompiled code.
- `ps2xRuntime/src/lib/ps2_vif1_interpreter.cpp` — VIF1 likewise.
- `runtime/gs/gs_frontend.h` — the GS gets a frontend, i.e. the same job a PS2 emulator's renderer
  does.

PS2Recomp's own README states the limitation plainly: *"Performance is very bad for VU and GS."*

Burnout 3's geometry pipeline runs as VU1 microcode and its fill rate is GS-bound. Making the EE
native does not move either. **"Native performance" here means native game logic with an emulated
renderer** — and the renderer is where a 60 fps racer spends its budget.

### 4. The translation is literal, not optimised

Every instruction writes the guest PC, because the generated functions are re-entrant via a
`switch (ctx->pc)` dispatch at the top:

```c
// 0x3fbb08: 0x90c20054  lbu  $v0, 0x54($a2)
ctx->pc = 0x3fbb08u;
SET_GPR_ZE32(ctx, 2, (uint8_t)READ8(ADD32(GPR_U32(ctx, 6), 84)));
```

(That is `FUN_003fbb00` — the EA TRAX metadata reader this project patches.) The compiler removes
some of this, but the stores feeding the re-entry switch are observable and have to stay. It is
C++ that imitates the EE one instruction at a time, not code a compiler could optimise as a whole.

### 5. The Android runner is per-game, not "bring your own ISO"

`android/` is a real Gradle + NDK app, and there is a `vita/` target too. But the guest ELF is
fixed at **build** time via the `ps2xBootElf` Gradle property (`PS2X_DEFAULT_BOOT_ELF`), so the
shape is *one APK built from one game's code* — not an app that opens a dump the user supplies.
That is also where the legal weight sits: the shipped binary contains code derived from the game,
which is a different thing from reading a user's own disc image at runtime the way this
project's injector does.

## Verdict

The toolchain is real, actively developed, and handled a stripped retail ELF further than expected
— the EE translation for Burnout 3 is essentially done today. But the remaining work is *the
tool's* work: static resolution of indirect calls, splitting the dispatch explosion into buildable
units, a VU1 recompiler instead of an interpreter, and a real GS backend. That is upstream compiler
and graphics engineering, not the surgical binary work this repository is built around, and none of
it gets Burnout 3 above 60 fps by itself — a fixed-timestep engine needs its simulation decoupled
from its renderer for that, which is a separate piece of engine surgery.

Useful things to do with this result, in order of leverage:

1. **Send the numbers upstream.** A full-size retail game with a complete EE translation and a
   494k-entry indirect-dispatch blowup is exactly the kind of case the project needs; the four
   bogus data "functions" are also a reproducible Ghidra-export curation bug.
2. **Re-measure in 6–12 months.** Everything here is one `ps2_recomp b3.toml` away from being
   re-run, and the moving parts are all upstream.
3. **Spend the effort where it pays now**: the PAL discs run at 50 Hz, and this repo already has
   the per-disc profiles, ELF patching and CRC-neutralisation needed to go after that.

## Reproducing

Nothing here needs game data in the repository. Extract the ELFs as
[`research/pal/README.md`](pal/README.md) describes, point `b3.toml` at one, and run
`ps2_recomp b3.toml`. The log analysis used in this write-up:

```sh
# split real unsupported instructions from data mislabelled as code
grep unhandled-instruction recomp.log | \
  grep -oP 'raw=0x\K[0-9a-f]+' | \
  python3 -c "import sys;ws=[int(l,16) for l in sys.stdin];\
print(sum(1 for w in ws if sum(1 for s in (0,8,16,24) if 32<=((w>>s)&0xFF)<127)>=3),'de',len(ws),'son texto ASCII')"
```

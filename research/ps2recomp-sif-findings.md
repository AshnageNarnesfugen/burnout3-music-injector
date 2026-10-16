# Burnout 3 on PS2Recomp: where the boot stalls, and why — 2026-10-16

Follow-up to [`ps2recomp-burnout3.md`](ps2recomp-burnout3.md). That write-up measured the toolchain
statically. This one is from a **build that runs on real hardware**: an Android arm64 APK with the
whole recompiled game inside, executing on an AYN Thor (Snapdragon 8 Gen 2, Android 13).

Short version: the recompiled EE code runs. It stalls in the SIF handshake before anything is
drawn, because the IOP side of the SIF transport is not implemented. Every address below is from
`SLUS_210.50` (NTSC-U, game CRC `BEBF8793`).

## The build (for reproduction)

| | |
|---|---|
| APK | 196 MB · `.text` **178.30 MB** of ARM64 · `.bss` 10.58 MB |
| Translation units | 71,154 compiled, 0 failures |
| Device | AYN Thor, arm64-v8a, Android 13 |
| Graphics path | raylib `PLATFORM_ANDROID` / `GRAPHICS_API_OPENGL_ES2`, `gs_cpu_backend.cpp` |

Three build notes that may be worth upstreaming regardless of the SIF issue:

1. **`register_functions.cpp` is not compilable as emitted.** For this game it was 54 MB holding
   696,043 assignments in a single constructor body; clang had not finished it after 11 minutes at
   `-O0`. Splitting the body into 48 functions in 48 translation units, with a base file that
   defines the table and calls them, compiles in 199 s total. Worth emitting in chunks directly.
2. **A precompiled header is worth 5–7×** on the generated sources: ~2.3 s → ~0.4 s per file, which
   is the difference between a 46-hour and an 8-hour build for a game this size.
3. **The runner's own `src/runner/register_functions.cpp` stub silently wins the link.** It defines
   an empty 4,194,304-slot table, which satisfies `g_ps2RecompiledFunctionTable*` on its own, so
   linking the generated code as a static archive pulled in *nothing*: `.text` came out 24 bytes
   larger than a runtime-only build and the APK ran with an empty dispatch table. Generated code has
   to replace that file rather than be linked alongside it.

## What runs

```
Loading segment: 0x100000 - 0x1ecea00 (filesz: 0x3e2680, memsz: 0x1dcea00)
Registered code region: 100000 - 4e2680
ELF file loaded successfully. Entry point: 0x100008
Starting execution at address 0x100008
[sceSifGetReg] reg=0x80000000 value=0x0  pc=0x10e2cc
[sceSifGetReg] reg=0x4        value=0x20000 pc=0x10e320
[sceSifSetReg] reg=0x80000001 value=0x4e3f98 pc=0x10e354
[sceSifSetDma:CALL] list=0x1fffe50 count=1
[sceSifSetDma:DESC] i=0 src=0x4e3f80 dst=0x0 size=0x14 attr=0x44
[run:tick] tick=120 pc=0x10e9e0 ra=0x10e9e0 ... activeThreads=1 dma=0 gif=0 gsw=0 vif=0
```

The EE kernel initialises, the vsync scheduler ticks cleanly at 60 Hz, and the game reaches its SIF
setup. Then `pc` never leaves `0x10e9e0`.

## Where it stalls

```asm
0x10E9D8  jal   0x10E0D8          ; a0 = 0
0x10E9DC  move  a0, zero
0x10E9E0  beq   v0, zero, 0x10E9D8
```

`0x10E0D8` is a three-instruction getter:

```asm
0x10E0D8  lui   v0, 0x4E
0x10E0DC  sll   a0, a0, 2
0x10E0E0  addiu v0, v0, 16704      ; 0x4E4140
0x10E0E4  addu  a0, a0, v0
0x10E0E8  jr    ra
0x10E0EC  lw    v0, 0(a0)          ; return *(u32*)(0x4E4140 + i*4)
```

So the game spins on `while (*(u32*)0x4E4140 == 0)`.

**Nothing in the EE image ever writes that word.** The matching setter at `0x10E0F0` has no
callers, and no store anywhere in the image targets that displacement. The address is in BSS (the
file ends at `0x4E2680`), and it sits **+0x1A8** into the structure the game publishes to the IOP
via `sceSifSetReg(0x80000001, 0x4E3F98)`. It is written by the IOP DMA-ing into EE RAM. That never
happens.

## Why it never happens

### 1. The SIFCMD destination is never published

`sceSifGetReg(0x80000000)` returns 0, because `g_sifRegs` starts empty and nothing seeds it. The
game uses that value as the DMA destination, so the descriptor carries `dst=0`, and
`sceSifSetDma` rejects it at:

```cpp
if (!runtime || !canAccessEeRange(rdram, xfer.src, sizeBytes)
             || !runtime->isIopMemoryRange(xfer.dest, sizeBytes))
{ ok = false; break; }
```

`isIopMemoryRange(0, 0x14)` is false, so the function returns 0 before the copy, before
`notifyTransfer`, and before the interrupt dispatch. Hence `dma=0` on every tick.

### 2. The IOP never answers

`IopRpcBridge::onSifTransfer` is a deliberate no-op — the comment explains that mirroring IOP
bytes to an equal-numbered EE address would alias two address spaces. So even with a valid
destination, nothing parses the EE's command packet or produces a reply.

`dispatchSifCmdImport` does not cover this: it serves *IOP code* calling `sceSifSendCmd`, not
packets arriving from the EE.

### 3. What already works, and is worth knowing

Half the chain is implemented:

- `sceSifSetDma` already calls `PS2IopTransport::notifyTransfer(...)` in both phases, and already
  ends with `ps2_syscalls::dispatchDmacHandlersForCause(rdram, runtime, 5u)` — DMAC cause 5 is SIF0.
- `EeScheduler::addIrqHandler` / `dispatchIrq` already store and invoke EE handlers by cause.
- The game registers its SIF0 handler itself, so there is somebody to deliver to:

```asm
0x10E290  lui   a1, 0x11
0x10E2A0  addiu a0, zero, 5         ; cause 5 = SIF0
0x10E2A4  addiu a1, a1, -6520       ; handler = 0x10E688
0x10E2A8  jal   0x10BB30            ; AddDmacHandler
```

## The protocol the game expects

From the handler at `0x10E688` (the standard `sceSifCmdIntHandler` shape):

```asm
0x10E698  addiu s1, v1, 16280      ; s1 = 0x4E3F98
0x10E6A0  lw    a3, 16280(v1)      ; a3 = *(u32*)0x4E3F98  -> receive buffer pointer
0x10E6A4  lbu   v0, 0(a3)          ; byte 0 = number of 16-byte blocks queued
0x10E6AC  beq   a1, zero, 0x10E7BC ; zero -> nothing to do, return
0x10E6D0  sb    zero, 0(a3)        ; consume the count
0x10E6E0  lq / sq                  ; copy that many 16-byte blocks to a stack buffer
0x10E704  lw    v1, 8(sp)          ; +8 of the packet = command id
0x10E708  bgez  v1, 0x10E75C       ; bit 31 set = system command, clear = game command
0x10E71C  lw    a0, 16(s1)         ; 0x4E3FA8
```

So the queue is: **a count byte, then that many 16-byte `SifCmdHeader` packets, with the command id
at offset +8 and bit 31 selecting the system table.** The receive buffer pointer at `0x4E3F98` is
initialised by the game itself (its only writer is `0x10E1A8`), so the IOP side does not have to
publish it — only fill the buffer, set the count byte, and raise cause 5.

## What implementing this actually involves

Getting past this one poll needs, on the IOP side: a SIFCMD receive path, the destination published
in SIF register `0x80000000` so the existing gate accepts the packet, a parser for the init commands
the EE sends, and a reply DMA'd into the EE's published structure.

But the poll is a door, not the building. Burnout 3 loads **everything** over SIF RPC — disc file
reads, memory card, pads, SPU2 audio — and each is an IOP RPC server that has to answer before a
frame is drawn. And behind all of that, `gs_cpu_backend.cpp` means the Graphics Synthesizer is
rasterised on the CPU, with VU1 and VIF1 as interpreters, for a 60 Hz fill-rate-bound racer.

For reference, the only other Burnout 3 native-port effort ([sp00nznet/burnout3](https://github.com/sp00nznet/burnout3),
Xbox build via xboxrecomp) is past this class of problem and reports menus at ~14 fps and races at
2–4 fps on a desktop GPU.

## Update: the handshake was one missing link, and it is fixed

The diagnosis above was right about *where* and wrong about *why*, in a way worth recording.

`sceSifSetDma` does **not** reject the SIFCMD packet. `isIopMemoryRange(0, 0x14)` returns true,
because IOP RAM starts at address zero -- so `dest=0` is a legitimate IOP address, the copy runs,
`notifyTransfer` fires in both phases, and `dispatchDmacHandlersForCause(..., 5u)` raises SIF0.
The whole chain was already in place. What was missing was only the reply: with
`IopRpcBridge::onSifTransfer` a no-op, the EE's handler reads the queue count byte through
`*(u32*)subAddr`, finds zero, and returns.

The fix (see [`ps2recomp-sif-handshake.patch`](ps2recomp-sif-handshake.patch), 51 lines in
`sceSifSetDma`) has the IOP report itself up, the way the hardware does: after a transfer carrying a
SIFCMD descriptor, write the ready word into the structure the EE itself published through SIF
register `0x80000001` immediately before sending, then let the existing dispatch raise SIF0.
Nothing is hardcoded about the game except the field displacement.

On device:

```
[sif] IOP ready: wrote=1 at EE 0x4e4140 (sub=0x4e3f98)
[run:tick] tick=1440 pc=0x10f0f0 ...
```

The boot loop is gone -- `pc` left `0x10E9E0` and advanced about 1,800 bytes into SIF init.

### The next wall is the same shape

It now blocks at `0x10F0F0`:

```asm
0x10F0E8  jal 0x10BE60      ; WaitSema, a0 = [s1+8]
0x10F0F0  jal 0x10BE30      ; DeleteSema, a0 = [s1+8]
```

(`0x10BE60`/`0x10BE30` are `WaitSema`/`DeleteSema` in the Ghidra-exported stub list.) The game is
waiting on a semaphore nothing ever signals, with `activeThreads=1`. On hardware that signal comes
from the IOP completing the request the EE just sent -- so this is the same structural gap one layer
up: the IOP accepts work and never reports finishing it.

That is the shape of the remaining distance. Each handshake step clears and exposes the next, and
they all terminate in the same place: there is no IOP service answering. The `+0x1A8` write proves
the transport and interrupt plumbing is sound; what has to be built is the services themselves.

## Conclusion

The CPU half of a PS2 static recompilation is real and works, for a full retail game, on a phone:
71,154 translated functions linked into one `.so`, loading the game's own ELF and executing its EE
code correctly through kernel init and into SIF setup. The missing half is the IOP service layer,
and that is the project's own roadmap rather than anything game-specific.

Nothing here required game data in the repository. The ELF is extracted from the user's own disc at
build time and read from the device at run time.

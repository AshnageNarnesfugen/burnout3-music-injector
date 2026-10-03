# PAL reverse-engineering tools

How the PAL disc profiles in [`core/portable_iso.py`](../../core/portable_iso.py) were derived, and
how to re-derive or re-check them (e.g. when adding NTSC-J, SLPM-65719).

Also here: `SLES-52585_elf_code_cave.pnach` / `SLES-52584_elf_code_cave.pnach` — Nahelam's code-cave
relocations, bundled so a >44 build needs no separate download.

## Getting the ELFs

```bash
mkdir -p elf
for i in "USA.iso:/SLUS_210.50" "Europe.iso:/SLES_525.85" "Australia.iso:/SLES_525.84"; do
  xorriso -osirrox on -indev "${i%%:*}" -extract "${i#*:}" "elf/$(basename ${i#*:})"
done
export B3_ELF_DIR=$PWD/elf     # the tools default to ./elf
```

## The tools

| Script | What it does |
|---|---|
| `mips.py` | A small MIPS/R5900 disassembler plus **register-agnostic** signature matching. PAL rebuilds use different register allocations *and* different global addresses, so matching compares instruction *shapes* (opcode, shift amount, branch displacement) and only then ranks candidates by how many immediates also agree. |
| `derive_pal.py` | Derives the per-track play-location sites (`formA`/`formB` accessors, `bb00`, `navcount`, `load_sync_*`). |
| `derive_save.py` | Derives the memory-card serialize/deserialize hooks **and each disc's save-blob layout**. |
| `verify_iso.py` | Re-reads a *built* ISO and re-checks every patch against the disc profile. `python3 verify_iso.py out.iso:50` |

## Why the result is trustworthy without a disassembler in the loop

Each step either reproduces a value already proven in-game on NTSC, or is cross-checked against
something independent:

1. **The play-loc global and the load-sync hook** come from one pattern that occurs exactly once per
   ELF: two back-to-back `lui rX,hi / jal applier / addiu rX,rX,lo` triples building the same address
   with *different* call targets. Run on NTSC it returns `0x4F5040` and `0x421034` — the values already
   shipping — so the same run on PAL is the same question, asked the same way.
2. **The accessor pairs** are enumerated exhaustively (every `lui`+`addiu/ori` that builds the
   address). All three discs yield **13 form-B and 325 form-A pairs, in the same order, with the same
   destination register at every index**, so NTSC's chosen sites map by index. The 8 form-B sites NTSC
   deliberately leaves alone (the sync/scheduler/helper ones — relocating them would split-brain the
   radio subsystem) come out as exactly the list recorded during the original NTSC research.
3. **The save-blob layout is not assumed.** Each disc states it in literal immediates: `ori at,zero,0xE350`
   (play-loc area), `ori at,zero,0xE390` + `addiu rX,zero,1180` (career-slot table), `sltiu rX,rY,15442`
   (checksum length). All three discs come out **identical**, as do the savebuf registers (`s3`
   serialize, `s2` deserialize) and both hooked instruction words. The serialize loop is told apart
   from the load-validation loop (same shape) by whether it *stores* the sum or compares it.
4. **The 0x3FBB00 rewrite reads its registers from the original instructions** rather than assuming
   NTSC's allocation, and asserts the two following instructions it must not disturb.
5. **Regression-tested**: building the same 45-track ISO with the committed baseline and with the
   generalized code leaves the NTSC ELF **byte-identical** (0 words changed), while the PAL ELFs change
   in exactly the 102 words the new patches account for.

What none of this can tell you is whether the game *likes* it — only PCSX2/hardware can. See the
in-game test list in the commit that introduced PAL persistence.

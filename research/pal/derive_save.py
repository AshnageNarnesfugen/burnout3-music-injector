#!/usr/bin/env python3
"""Derive the memory-card save hooks AND the save-blob layout for each disc, from the ELF itself.

Nothing here is assumed from NTSC: the serialize checksum loop, the deserialize play-loc loop and
the career-slot table all carry their constants as literal immediates, so every disc states its own
layout. The NTSC run reproduces the values already hardcoded in core/portable_iso.py, which is what
validates the method for the two PAL discs.
"""
import json, os
import mips
from mips import Elf, dis, show, op, rs, rt, rd, sa, fn, imm, simm

DISCS = ["SLUS_210.50", "SLES_525.85", "SLES_525.84"]
ELFDIR = os.environ.get("B3_ELF_DIR", "elf")
E = {d: Elf(os.path.join(ELFDIR, d)) for d in DISCS}


def find_checksum_loop(e):
    """serialize: `addiu aX,rBUF,28` then a word-sum loop ending in `sltiu rX,rY,NWORDS`.

    Returns (hook_va, orig_word, buf_reg, nwords, loop_va).
    """
    hits = []
    for va in range(0x100100, e.va_end - 64, 4):
        w = e.words(va, 7)
        # sll rA,rCnt,2 ; addu rA,rBase,rA ; addiu rCnt,rCnt,1 ; lw rV,0(rA) ; sltiu rX,rCnt,N ; bne ; addu rSum,rSum,rV
        if not (op(w[0]) == 0 and fn(w[0]) == 0 and sa(w[0]) == 2):            continue
        if not (op(w[1]) == 0 and fn(w[1]) == 0x21):                           continue
        if not (op(w[2]) == 9 and simm(w[2]) == 1):                            continue
        if not (op(w[3]) == 0x23 and imm(w[3]) == 0):                          continue
        if not (op(w[4]) == 0x0B and imm(w[4]) > 0x1000):                      continue   # sltiu, big N
        if not (op(w[5]) == 5):                                                continue   # bne
        if not (op(w[6]) == 0 and fn(w[6]) == 0x21):                           continue
        nwords = imm(w[4])
        base_reg = rs(w[1])
        sum_reg = rd(w[6])
        # The same loop shape serves BOTH the save (stores the sum) and the load validation
        # (loads it and compares). Only the storing one is the serialize we hook.
        tail = e.words(va + 28, 4)
        if not any(op(t) == 0x2B and rt(t) == sum_reg for t in tail):
            continue
        # walk back for `addiu <base_reg>, rBUF, 28`
        hook = None
        for k in range(1, 8):
            ww = e.w(va - k * 4)
            if op(ww) == 9 and rt(ww) == base_reg and simm(ww) == 28:
                hook = va - k * 4
                break
        if hook is None:
            continue
        hits.append((hook, e.w(hook), rs(e.w(hook)), nwords, va))
    assert len(hits) == 1, f"expected 1 serialize checksum loop, got {len(hits)}"
    return hits[0]


def find_playloc_load(e):
    """deserialize: `ori at,zero,OFF` ; `addu rV,rBUF,at` ; a 22-iteration 2-byte copy loop ;
    then `lbu rT,44(rV)` (the first DJ field) = our hook.

    Returns (hook_va, orig_word, buf_reg, playloc_off, ploc_global).
    """
    hits = []
    for va in range(0x100100, e.va_end - 0x100, 4):
        w = e.words(va, 8)
        if not (op(w[0]) == 0x0D and rs(w[0]) == 0 and rt(w[0]) == 1):          continue  # ori at,zero,OFF
        if not (op(w[1]) == 15):                                                continue  # lui rPloc,hi
        if not (op(w[2]) == 0 and fn(w[2]) == 0x21 and rt(w[2]) == 1):          continue  # addu rV,rBUF,at
        if not (op(w[3]) == 9):                                                 continue  # addiu rPloc,rPloc,lo
        if not (op(w[4]) == 9 and rs(w[4]) == 0 and simm(w[4]) == 22):          continue  # addiu rCnt,zero,22
        off = imm(w[0])
        buf_reg = rs(w[2])
        rv = rd(w[2])
        ploc = (imm(w[1]) << 16) + simm(w[3])
        # the hook is the first `lbu rT,44(rV)` within a couple of dozen instructions
        hook = None
        for k in range(5, 24):
            ww = e.w(va + k * 4)
            if op(ww) == 0x24 and rs(ww) == rv and imm(ww) == 44:
                hook = va + k * 4
                break
        if hook is None:
            continue
        hits.append((hook, e.w(hook), buf_reg, off, ploc))
    assert len(hits) == 1, f"expected 1 play-loc load site, got {len(hits)}"
    return hits[0]


def find_slot_table(e, near):
    """`addiu rX,zero,SLOTSIZE` next to `ori at,zero,SLOTS_OFF` (the career-slot table walk)."""
    hits = []
    for va in range(near - 0x400, near + 0x800, 4):
        w, w2 = e.w(va), e.w(va + 4)
        if op(w) == 9 and rs(w) == 0 and 512 < simm(w) < 4096 \
           and op(w2) == 0x0D and rs(w2) == 0 and rt(w2) == 1:
            hits.append((simm(w), imm(w2), va))
    assert len(hits) >= 1, "career-slot table constants not found"
    return hits[0]


out = {}
for d in DISCS:
    e = E[d]
    s_hook, s_orig, s_reg, nwords, loop = find_checksum_loop(e)
    d_hook, d_orig, d_reg, pl_off, ploc = find_playloc_load(e)
    slot_size, slots_off, slot_va = find_slot_table(e, loop)
    cks_off = 28 + nwords * 4
    # the >44 extras go in slot 0's reserved window: record ofs 721..896 (Ghidra: max direct ref 720,
    # 0xFF footer starts at 896). Keep NTSC's exact placement: marker at 724, data at 728.
    magic_off = slots_off + 724
    data_off = slots_off + 728
    out[d] = {
        "save_ser_hook": s_hook, "save_ser_orig": s_orig, "ser_buf_reg": s_reg,
        "save_des_hook": d_hook, "save_des_orig": d_orig, "des_buf_reg": d_reg,
        "ploc_global": ploc, "playloc_off": pl_off, "slots_off": slots_off,
        "slot_size": slot_size, "checksum_words": nwords, "checksum_off": cks_off,
        "save_extras_magic_off": magic_off, "save_extras_data_off": data_off,
    }
    print(f"=== {d} ===")
    print(f"  serialize   hook 0x{s_hook:X}  orig {s_orig:08X}  ({dis(s_orig,s_hook)})  "
          f"savebuf reg = {mips.REG[s_reg]}")
    print(f"  deserialize hook 0x{d_hook:X}  orig {d_orig:08X}  ({dis(d_orig,d_hook)})  "
          f"savebuf reg = {mips.REG[d_reg]}")
    print(f"  play-loc global 0x{ploc:X} | play-loc area @buf+0x{pl_off:X} | "
          f"career slots @buf+0x{slots_off:X}, {slot_size} B each")
    print(f"  checksum: {nwords} words from buf+0x1C -> stored @buf+0x{cks_off:X}")
    print(f"  extras:   marker @buf+0x{magic_off:X}, {0} data @buf+0x{data_off:X}")

# ─── validate the method on NTSC against the values already shipped ─────
n = out["SLUS_210.50"]
expect = {"save_ser_hook": 0x421CCC, "save_ser_orig": 0x2665001C, "ser_buf_reg": 19,
          "save_des_hook": 0x421914, "save_des_orig": 0x904A002C, "des_buf_reg": 18,
          "ploc_global": 0x4F5040, "save_extras_magic_off": 0xE664,
          "save_extras_data_off": 0xE668, "checksum_off": 0xF164}
bad = {k: (hex(n[k]), hex(v)) for k, v in expect.items() if n[k] != v}
print("\nNTSC cross-check against the shipped constants:",
      "ALL MATCH" if not bad else f"MISMATCH {bad}")
assert not bad, bad
json.dump(out, open("pal_save.json", "w"), indent=1)

print("\n--- PAL serialize hook context ---")
for d in DISCS[1:]:
    print(f"  {d}:")
    print(show(E[d], out[d]["save_ser_hook"] - 8, 10, mark={out[d]["save_ser_hook"]}))
print("\n--- PAL deserialize hook context ---")
for d in DISCS[1:]:
    print(f"  {d}:")
    print(show(E[d], out[d]["save_des_hook"] - 16, 10, mark={out[d]["save_des_hook"]}))

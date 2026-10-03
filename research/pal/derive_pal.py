#!/usr/bin/env python3
"""Derive the PAL `ploc` patch sites from the NTSC ones, with verification at every step.

Method
------
1. PLOC base + the load-sync hook come from a distinctive pattern that occurs ONCE per ELF:
   two back-to-back [lui rX,hi ; jal helper ; addiu rX,rX,lo] triples building the same address.
2. The play-loc accessor pairs (lui + addiu/ori building PLOC, or PLOC-0x7000 for "form A") are
   enumerated in every ELF. The three discs yield identical counts with identical registers at
   identical positions, so NTSC's chosen subset maps by INDEX — no guessing.
3. Everything else is located by the register-agnostic shape of its context, with the search
   window narrowed by the nearest already-mapped anchor, and then VERIFIED against the exact
   instruction form the patch code requires. A site that can't be verified is reported, not
   guessed.
"""
import json, os
import mips
from mips import Elf, dis, show, op, rs, rt, rd, sa, fn, imm, simm

DISCS = ["SLUS_210.50", "SLES_525.85", "SLES_525.84"]
ELFDIR = os.environ.get("B3_ELF_DIR", "elf")
E = {d: Elf(os.path.join(ELFDIR, d)) for d in DISCS}

# NTSC ground truth (core/portable_iso.py DISC_PROFILES["SLUS_210.50"])
NT_FORMB = [(0x3FCA34, 0x3FCA3C), (0x4218E0, 0x4218E8), (0x421B2C, 0x421B34),
            (0x45C198, 0x45C1A0), (0x45C70C, 0x45C714)]
NT_FORMA = [(0x3FCC2C, 0x3FCC38), (0x431480, 0x431484), (0x431524, 0x43152C)]
NT_BB00 = (0x3FBB10, 0x3FBB14, 0x3FBB1C, 0x3FBB20)
NT_NAV = [0x431194, 0x431684]
NT_PLOC = 0x4F5040


def find_ploc_and_loadhook(e):
    """The one site that builds the play-loc global twice in a row around two helper calls."""
    found = []
    for va in range(0x100100, e.va_end - 32, 4):
        w = e.words(va, 6)
        if op(w[0]) != 15 or op(w[1]) != 3 or op(w[2]) != 9: continue
        if op(w[3]) != 15 or op(w[4]) != 3 or op(w[5]) != 9: continue
        r = rt(w[0])
        if not (rt(w[2]) == r and rs(w[2]) == r and rt(w[3]) == r
                and rt(w[5]) == r and rs(w[5]) == r): continue
        if imm(w[0]) != imm(w[3]) or imm(w[2]) != imm(w[5]): continue
        addr = (imm(w[0]) << 16) + simm(w[2])
        if not (0x4F0000 <= addr < 0x500000):      # the play-loc/radio global lives here
            continue
        t1 = ((va & 0xF0000000) | ((w[1] & 0x3FFFFFF) << 2))
        t2 = ((va & 0xF0000000) | ((w[4] & 0x3FFFFFF) << 2))
        if t1 == t2:        # the profile-load pair calls TWO different appliers; a doubled call
            continue        # to the same helper (e.g. the 0x4F6xxx pair) is a different thing
        found.append({"ploc": addr, "hook": va + 16,   # the 2nd jal (the one we hijack)
                      "tail": ((va & 0xF0000000) | ((w[4] & 0x3FFFFFF) << 2))})
    assert len(found) == 1, f"expected 1 play-loc load site, got {len(found)}"
    return found[0]


def accessor_pairs(e, target, lookahead=10):
    out = []
    for va in range(0x100100, e.va_end - 64, 4):
        w = e.w(va)
        if op(w) != 15: continue
        r, hi = rt(w), imm(w)
        for k in range(1, lookahead + 1):
            w2 = e.w(va + k * 4)
            if op(w2) in (9, 13) and rs(w2) == r:
                val = (hi << 16) + (simm(w2) if op(w2) == 9 else imm(w2))
                if val == target:
                    out.append((va, va + k * 4, rt(w2)))
                break
            if op(w2) == 15 and rt(w2) == r:
                break
    return out


# ─── 1) PLOC base, load hook/tail ────────────────────────────────────────
base = {d: find_ploc_and_loadhook(E[d]) for d in DISCS}
assert base["SLUS_210.50"]["ploc"] == NT_PLOC, "NTSC play-loc base mismatch"
assert base["SLUS_210.50"]["hook"] == 0x421034, "NTSC load hook mismatch"
assert base["SLUS_210.50"]["tail"] == 0x21B4E0, "NTSC load tail mismatch"
print("1) play-loc global + load-sync hook  (NTSC values reproduced => method validated)")
for d in DISCS:
    b = base[d]
    print(f"   {d}: PLOC=0x{b['ploc']:X}  load_sync_hook=0x{b['hook']:X}  tail=0x{b['tail']:X}")

# ─── 2) accessor pairs, mapped by index ──────────────────────────────────
acc = {}
for d in DISCS:
    p = base[d]["ploc"]
    acc[d] = {"formB": accessor_pairs(E[d], p), "formA": accessor_pairs(E[d], p - 0x7000)}

ref = acc["SLUS_210.50"]
for d in DISCS[1:]:
    for key in ("formB", "formA"):
        a, b = ref[key], acc[d][key]
        assert len(a) == len(b), f"{d} {key}: {len(a)} vs {len(b)} pairs"
        for i, (x, y) in enumerate(zip(a, b)):
            assert x[2] == y[2], f"{d} {key}[{i}]: register {mips.REG[x[2]]} vs {mips.REG[y[2]]}"
print(f"\n2) accessor pairs: formB {len(ref['formB'])}, formA {len(ref['formA'])} on ALL discs, "
      "same register at every index => index mapping is sound")

idxB = [next(i for i, p in enumerate(ref["formB"]) if p[0] == lui) for lui, _ in NT_FORMB]
idxA = [next(i for i, p in enumerate(ref["formA"]) if p[0] == lui) for lui, _ in NT_FORMA]
print(f"   NTSC relocates formB indices {idxB} of {len(ref['formB'])} "
      f"(the other 8 are the sync/scheduler/helper sites and MUST stay)")
print(f"   NTSC relocates formA indices {idxA} of {len(ref['formA'])}")

PAL = {}
for d in DISCS[1:]:
    PAL[d] = {
        "ploc_base": base[d]["ploc"],
        "formB": [(acc[d]["formB"][i][0], acc[d]["formB"][i][1]) for i in idxB],
        "formA": [(acc[d]["formA"][i][0], acc[d]["formA"][i][1]) for i in idxA],
        "load_sync_hook": base[d]["hook"],
        "load_sync_tail": base[d]["tail"],
    }

# ─── 3) context-located sites, window-narrowed by the nearest anchor ─────
def anchors(d):
    """NTSC VA -> PAL VA for everything already mapped on disc d."""
    m = {}
    for key, idx in (("formB", idxB), ("formA", idxA)):
        for (nl, nlo), i in zip(NT_FORMB if key == "formB" else NT_FORMA, idx):
            m[nl] = acc[d][key][i][0]
            m[nlo] = acc[d][key][i][1]
    m[0x421034] = base[d]["hook"]
    return m


def mapped(d, va, window=0x900, ctx=14):
    """Locate NTSC `va` on disc d, searching near (va + the nearest anchor's delta)."""
    a = anchors(d)
    near = min(a, key=lambda k: abs(k - va))
    delta = a[near] - near
    guess = va + delta
    src, dst = E["SLUS_210.50"], E[d]
    lo_ctx = mips.sig(src, va - ctx * 4, ctx * 2 + 1, mips.shape_loose)
    st_ctx = mips.sig(src, va - ctx * 4, ctx * 2 + 1, mips.shape)
    scored = []
    for start in mips.find_sig(dst, lo_ctx, guess - window, guess + window, f=mips.shape_loose):
        got = mips.sig(dst, start, ctx * 2 + 1, mips.shape)
        scored.append((sum(1 for x, y in zip(st_ctx, got) if x == y), start + ctx * 4))
    if not scored:
        return None, f"no match near 0x{guess:X} (delta 0x{delta:X} from anchor 0x{near:X})"
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] == scored[1][0]:
        return None, "ambiguous: " + ", ".join(f"0x{v:X}" for _, v in scored[:3])
    return scored[0][1], f"delta 0x{scored[0][1]-va:X}, score {scored[0][0]}/{ctx*2+1}"


print("\n3) context-located sites (verified against the required instruction form)")
FORMS = {
    "nav": lambda w: op(w) == 0x23 and imm(w) == 4,                       # lw rX,4(rY)
    "bb0": lambda w: w == 0,                                              # nop (free slot)
    "bb1": lambda w: op(w) == 0 and fn(w) == 0 and sa(w) == 1,            # sll rD,rT,1
    "bb2": lambda w: op(w) == 0 and fn(w) == 0x21,                        # addu rD,rS,rT
    "bb3": lambda w: op(w) == 0x23 and imm(w) == 76,                      # lw rV,76(rCtrl)
}
for d in DISCS[1:]:
    print(f"  -- {d} --")
    nav = []
    for va in NT_NAV:
        p, info = mapped(d, va)
        ok = p is not None and FORMS["nav"](E[d].w(p))
        print(f"     navcount {va:X} -> {('0x%X' % p) if p else 'FAIL'}  "
              f"{dis(E[d].w(p), p) if p else info}  {'OK' if ok else '** CHECK **'}")
        nav.append(p if ok else None)
    PAL[d]["navcount"] = nav

    bb = []
    for va, form in zip(NT_BB00, ("bb0", "bb1", "bb2", "bb3")):
        p, info = mapped(d, va)
        ok = p is not None and FORMS[form](E[d].w(p))
        print(f"     bb00 {va:X} -> {('0x%X' % p) if p else 'FAIL'}  "
              f"{dis(E[d].w(p), p) if p else info}  {'OK' if ok else '** CHECK **'}")
        bb.append(p if ok else None)
    PAL[d]["bb00"] = bb
    if all(bb):
        print(f"     PAL context around bb00:")
        print(show(E[d], bb[0] - 16, 14, mark=set(bb)))

json.dump(PAL, open("pal_ploc.json", "w"), indent=1)
print("\n-> pal_ploc.json")

#!/usr/bin/env python3
"""Minimal MIPS/R5900 helpers for mapping NTSC Burnout 3 patch sites onto the PAL ELFs.

ELF mapping (all three discs use the same single PT_LOAD): VA 0x00100000 -> file 0x100.
"""
import struct

SEG_VA, SEG_FO = 0x00100000, 0x100

REG = ["zero","at","v0","v1","a0","a1","a2","a3","t0","t1","t2","t3","t4","t5","t6","t7",
       "s0","s1","s2","s3","s4","s5","s6","s7","t8","t9","k0","k1","gp","sp","fp","ra"]


class Elf:
    def __init__(self, path):
        self.path = path
        self.data = open(path, "rb").read()

    def fo(self, va):
        return SEG_FO + (va - SEG_VA)

    def w(self, va):
        return struct.unpack_from("<I", self.data, self.fo(va))[0]

    def words(self, va, n):
        return [self.w(va + i * 4) for i in range(n)]

    @property
    def va_end(self):
        return SEG_VA + len(self.data) - SEG_FO


# ─── decode ──────────────────────────────────────────────────────────────
def op(w):      return w >> 26
def rs(w):      return (w >> 21) & 31
def rt(w):      return (w >> 16) & 31
def rd(w):      return (w >> 11) & 31
def sa(w):      return (w >> 6) & 31
def fn(w):      return w & 63
def imm(w):     return w & 0xFFFF
def simm(w):    return imm(w) - 0x10000 if imm(w) & 0x8000 else imm(w)


def dis(w, va=0):
    """Disassemble the subset that appears in the sites we patch. Unknown -> raw hex."""
    o = op(w)
    if w == 0:
        return "nop"
    if o == 0:
        f = fn(w)
        t = {0x20:"add",0x21:"addu",0x22:"sub",0x23:"subu",0x24:"and",0x25:"or",
             0x26:"xor",0x27:"nor",0x2A:"slt",0x2B:"sltu",
             0x2C:"dadd",0x2D:"daddu",0x2E:"dsub",0x2F:"dsubu"}.get(f)
        if t:
            if f == 0x2D and rt(w) == 0:   return f"move {REG[rd(w)]},{REG[rs(w)]}"
            if f == 0x2D and rs(w) == 0:   return f"move {REG[rd(w)]},{REG[rt(w)]}"
            return f"{t} {REG[rd(w)]},{REG[rs(w)]},{REG[rt(w)]}"
        if f == 0x00: return f"sll {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x02: return f"srl {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x03: return f"sra {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x04: return f"sllv {REG[rd(w)]},{REG[rt(w)]},{REG[rs(w)]}"
        if f == 0x38: return f"dsll {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x3A: return f"dsrl {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x3B: return f"dsra {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x3C: return f"dsll32 {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x3F: return f"dsra32 {REG[rd(w)]},{REG[rt(w)]},{sa(w)}"
        if f == 0x08: return f"jr {REG[rs(w)]}"
        if f == 0x09: return f"jalr {REG[rd(w)]},{REG[rs(w)]}"
        if f == 0x10: return f"mfhi {REG[rd(w)]}"
        if f == 0x12: return f"mflo {REG[rd(w)]}"
        if f == 0x18: return f"mult {REG[rd(w)]},{REG[rs(w)]},{REG[rt(w)]}"
        if f == 0x1A: return f"div {REG[rs(w)]},{REG[rt(w)]}"
        if f == 0x1B: return f"divu {REG[rs(w)]},{REG[rt(w)]}"
        return f".word 0x{w:08X} (special fn 0x{f:02X})"
    if o == 1:
        t = {0:"bltz",1:"bgez",16:"bltzal",17:"bgezal"}.get(rt(w), f"regimm{rt(w)}")
        return f"{t} {REG[rs(w)]},0x{va + 4 + simm(w)*4:X}"
    if o == 2:  return f"j 0x{((va & 0xF0000000) | ((w & 0x3FFFFFF) << 2)):X}"
    if o == 3:  return f"jal 0x{((va & 0xF0000000) | ((w & 0x3FFFFFF) << 2)):X}"
    if o in (4, 5):
        t = "beq" if o == 4 else "bne"
        return f"{t} {REG[rs(w)]},{REG[rt(w)]},0x{va + 4 + simm(w)*4:X}"
    if o in (6, 7):
        t = "blez" if o == 6 else "bgtz"
        return f"{t} {REG[rs(w)]},0x{va + 4 + simm(w)*4:X}"
    names = {8:"addi",9:"addiu",10:"slti",11:"sltiu",12:"andi",13:"ori",14:"xori"}
    if o in names:
        return f"{names[o]} {REG[rt(w)]},{REG[rs(w)]},{simm(w) if o in (8,9,10,11) else f'0x{imm(w):X}'}"
    if o == 15: return f"lui {REG[rt(w)]},0x{imm(w):X}"
    mem = {0x20:"lb",0x21:"lh",0x23:"lw",0x24:"lbu",0x25:"lhu",0x27:"lwu",
           0x28:"sb",0x29:"sh",0x2B:"sw",0x37:"ld",0x3F:"sd"}
    if o in mem:
        return f"{mem[o]} {REG[rt(w)]},{simm(w)}({REG[rs(w)]})"
    if o == 0x1C and fn(w) == 0x18:
        return f"mult1 {REG[rd(w)]},{REG[rs(w)]},{REG[rt(w)]}"
    if o == 0x1C and fn(w) == 0x1B:
        return f"divu1 {REG[rs(w)]},{REG[rt(w)]}"
    if o == 0x1C and fn(w) == 0x12:
        return f"mflo1 {REG[rd(w)]}"
    return f".word 0x{w:08X} (op 0x{o:02X})"


def show(elf, va, n, mark=()):
    out = []
    for i in range(n):
        a = va + i * 4
        w = elf.w(a)
        flag = " <<<" if a in mark else ""
        out.append(f"  0x{a:06X}  {w:08X}  {dis(w, a)}{flag}")
    return "\n".join(out)


# ─── signature matching (register-agnostic) ──────────────────────────────
def shape(w):
    """A register-insensitive fingerprint of an instruction: opcode/function + immediate
    (or shift amount). PAL rebuilds use different register allocations than NTSC, so
    exact-word matching fails while this shape survives."""
    o = op(w)
    if o == 0:
        f = fn(w)
        if f in (0x00, 0x02, 0x03, 0x38, 0x3A, 0x3B, 0x3C, 0x3F):   # shifts: amount matters
            return ("sp", f, sa(w))
        return ("sp", f)
    if o in (2, 3):                           # j/jal: target is absolute -> ignore
        return ("j", o)
    if o in (1, 4, 5, 6, 7):                  # branches: keep the displacement
        return ("br", o, rt(w) if o == 1 else 0, simm(w))
    if o == 15:
        return ("lui",)                       # the hi half differs if the target moved
    return ("i", o, imm(w))


def shape_loose(w):
    """Opcode-level fingerprint: survives both a different register allocation AND a different
    immediate (PAL globals live at other addresses, so every lui/addiu/lw immediate can differ)."""
    o = op(w)
    if o == 0:
        f = fn(w)
        if f in (0x00, 0x02, 0x03, 0x38, 0x3A, 0x3B, 0x3C, 0x3F):
            return ("sp", f, sa(w))
        return ("sp", f)
    if o in (2, 3):
        return ("j", o)
    if o in (1, 4, 5, 6, 7):                  # branch displacement is position-independent
        return ("br", o, rt(w) if o == 1 else 0, simm(w))
    return ("i", o)


def sig(elf, va, n, f=shape):
    return tuple(f(elf.w(va + i * 4)) for i in range(n))


def find_sig(elf, signature, lo_va, hi_va, step=4, f=shape):
    """Every VA in [lo_va, hi_va) whose instruction shapes match `signature`."""
    hits = []
    n = len(signature)
    for va in range(lo_va, hi_va, step):
        try:
            if sig(elf, va, n, f) == signature:
                hits.append(va)
        except Exception:
            break
    return hits


def locate(src, dst, va, ctx=14, window=0x6000, min_margin=2):
    """Map a patch site from the NTSC ELF (src) onto the PAL ELF (dst).

    Two-tier matching: the candidate must match the whole context on LOOSE shapes (opcode only,
    so a shifted global or a different register can't break it), and candidates are then ranked by
    how many instructions also match on STRICT shapes (opcode + immediate). The winner must beat
    the runner-up by `min_margin` strict hits, so a near-miss never passes silently.

    Returns (pal_va, detail) or (None, reason).
    """
    lo_ctx = sig(src, va - ctx * 4, ctx * 2 + 1, shape_loose)
    st_ctx = sig(src, va - ctx * 4, ctx * 2 + 1, shape)
    lo = max(SEG_VA, va - window)
    hi = min(dst.va_end - (ctx * 2 + 2) * 4, va + window)
    scored = []
    for start in find_sig(dst, lo_ctx, lo, hi, f=shape_loose):
        got = sig(dst, start, ctx * 2 + 1, shape)
        score = sum(1 for a, b in zip(st_ctx, got) if a == b)
        scored.append((score, start + ctx * 4))
    if not scored:
        return None, "no loose match"
    scored.sort(reverse=True)
    if len(scored) > 1 and scored[0][0] - scored[1][0] < min_margin:
        return None, (f"ambiguous: " +
                      ", ".join(f"0x{v:X}(score {s})" for s, v in scored[:4]))
    return scored[0][1], f"score {scored[0][0]}/{ctx*2+1}" + (
        f", runner-up {scored[1][0]}" if len(scored) > 1 else ", unique")

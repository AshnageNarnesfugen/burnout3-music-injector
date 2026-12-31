#!/usr/bin/env python3
"""Independently verify a built portable ISO: re-read the disc and check every play-loc patch.

This does NOT trust the builder — it pulls the ELF back out of the finished ISO and re-derives what
should be there from the disc profile.
"""
import functools, operator, os, struct, sys, array

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mips
from core import portable_iso as pi
from core import eatrax as ee


def verify(iso_path, expect_n):
    buf = bytearray(open(iso_path, "rb").read())
    disc, prof = pi._detect_profile(buf)
    srec, slba, ssz = pi.find_record(buf, prof["elf"])
    eoff = slba * 2048
    elf = bytes(buf[eoff:eoff + ssz])
    e = type("E", (), {"data": elf, "fo": lambda s, va: mips.SEG_FO + (va - mips.SEG_VA),
                       "w": lambda s, va: struct.unpack_from("<I", elf, mips.SEG_FO + (va - mips.SEG_VA))[0]})()
    def w(va): return e.w(va)
    ok, fail = [], []
    def chk(cond, msg):
        (ok if cond else fail).append(msg)

    print(f"\n=== {os.path.basename(iso_path)} — {disc} ({prof['region']}) ===")

    # 1) ELF XOR-CRC must still be the disc's own value
    n4 = ssz - (ssz % 4)
    words = array.array("I"); words.frombytes(elf[:n4])
    crc = functools.reduce(operator.xor, words, 0) & 0xFFFFFFFF
    chk(crc == prof["crc"], f"ELF XOR-CRC {crc:08X} == disc CRC {prof['crc']:08X}")

    # 2) track count + metadata base
    chk(w(prof["count_va"]) == expect_n, f"track count @0x{prof['count_va']:X} == {expect_n}")
    chk(w(prof["baseptr_va"]) == pi.CAVE, f"metadata baseptr == CAVE 0x{pi.CAVE:X}")

    p = prof["ploc"]
    if not p:
        print("  (this profile has no play-loc block)")
    else:
        def jtarget(va):
            ww = w(va)
            return (va & 0xF0000000) | ((ww & 0x3FFFFFF) << 2)
        PLOC = pi.CAVE + (pi.PLOC_CAVE_OFF_BIG if expect_n > 176 else pi.PLOC_CAVE_OFF)
        # 3) every accessor now builds the cave-resident array
        for lui, lo in p["formB"]:
            got = (mips.imm(w(lui)) << 16) + mips.simm(w(lo))
            chk(got == PLOC, f"form-B 0x{lui:X} -> 0x{got:X} (want cave PLOC 0x{PLOC:X})")
        for lui, lo in p["formA"]:
            got = (mips.imm(w(lui)) << 16) + mips.simm(w(lo))
            chk(got == PLOC - p["formA_delta"],
                f"form-A 0x{lui:X} -> 0x{got:X} (want 0x{PLOC - p['formA_delta']:X})")
        # 4) PLOC baked to 0x0F (= every context) for all N
        baked = elf[e.fo(PLOC):e.fo(PLOC) + expect_n]
        chk(set(baked) == {0x0F}, f"cave PLOC[0..{expect_n-1}] all 0x0F")
        # 5) bb00 now builds CAVE instead of loading ctrl[76]
        bb = p["bb00"]
        chk(mips.op(w(bb[0])) == 15 and mips.imm(w(bb[0])) == (pi.CAVE >> 16),
            f"bb00 lui = hi(CAVE)")
        chk(mips.op(w(bb[3])) == 0x0D and mips.imm(w(bb[3])) == (pi.CAVE & 0xFFFF),
            f"bb00 ori = lo(CAVE)")
        # 6) nav row-count hardcoded to N
        for va in p["navcount"]:
            chk(mips.op(w(va)) == 9 and mips.simm(w(va)) == expect_n, f"nav count 0x{va:X} = li {expect_n}")
        ms = pi.CAVE + pi.METASYNC_CAVE_OFF
        chk(mips.op(w(p["load_sync_hook"])) == 3 and jtarget(p["load_sync_hook"]) == ms,
            f"load-sync hook 0x{p['load_sync_hook']:X} -> jal stub 0x{ms:X}")
        # the menu-enter sync: hook replaced by `j stub`, stub returns to hook+8 restoring the sp adjust
        mh = p.get("menu_enter_hook")
        if mh:
            ms2 = pi.CAVE + pi.MENUSYNC_CAVE_OFF
            chk(mips.op(w(mh)) == 2 and jtarget(mh) == ms2,
                f"menu-enter hook 0x{mh:X} -> j stub 0x{ms2:X}")
            last = next((ms2 + k * 4 for k in range(40) if mips.op(w(ms2 + k * 4)) == 2), None)
            chk(last is not None and jtarget(last) == p["menu_enter_tail"],
                f"menu-enter stub tail-jumps to 0x{p['menu_enter_tail']:X}")
            chk(last is not None and w(last + 4) == p["menu_enter_orig"],
                f"menu-enter stub restores the replaced instruction ({p['menu_enter_orig']:08X})")
        if expect_n > 44:
            sser, sdes = pi.CAVE + pi.SERSTUB_CAVE_OFF, pi.CAVE + pi.DESSTUB_CAVE_OFF
            chk(mips.op(w(p["save_ser_hook"])) == 2 and jtarget(p["save_ser_hook"]) == sser,
                f"serialize hook 0x{p['save_ser_hook']:X} -> j stub 0x{sser:X}")
            chk(mips.op(w(p["save_des_hook"])) == 2 and jtarget(p["save_des_hook"]) == sdes,
                f"deserialize hook 0x{p['save_des_hook']:X} -> j stub 0x{sdes:X}")
            # each stub must end with `j <tail>` + the ORIGINAL instruction it replaced
            for name, stub, tail, orig in (("ser", sser, p["save_ser_tail"], p["save_ser_orig"]),
                                           ("des", sdes, p["save_des_tail"], p["save_des_orig"])):
                last_j = None
                for k in range(40):
                    if mips.op(w(stub + k * 4)) == 2:
                        last_j = stub + k * 4
                        break
                chk(last_j is not None and jtarget(last_j) == tail,
                    f"{name} stub tail-jumps to 0x{tail:X}")
                chk(last_j is not None and w(last_j + 4) == orig,
                    f"{name} stub restores the replaced instruction ({orig:08X})")
            # the packed window must land inside the career slot's reserved hole (721..896)
            rec = pi.SAVE_EXTRAS_DATA_OFF - 0xE390
            npack = (expect_n - 44 + 1) // 2
            chk(721 <= rec and rec + npack <= 896,
                f"packed extras at career-record ofs {rec}..{rec+npack} inside the free 721..896 window")

    for m in ok:   print(f"  OK    {m}")
    for m in fail: print(f"  FAIL  {m}")
    print(f"  -> {len(ok)} checks passed, {len(fail)} failed")
    return not fail


if __name__ == "__main__":
    allok = True
    for a in sys.argv[1:]:
        path, n = a.rsplit(":", 1)
        allok &= verify(path, int(n))
    print("\nALL GOOD" if allok else "\nSOMETHING FAILED")
    sys.exit(0 if allok else 1)

#!/usr/bin/env python3
"""Build a PORTABLE Burnout 3 ISO with custom music baked in (self-contained).

Burnout 3 reads its loose disc files by FIXED LBA — re-authoring the whole ISO
(xorriso/genisoimage) moves every file and black-screens. EXCEPT: the EA-TRAX RWS
files are opened BY PATH (proven in PCSX2 — relocating _EATRAX0 to the disc end and
zeroing the old copy still plays tracks 1-22). So the trick is:

  keep EVERY original file byte-identical at its original LBA, and surgically
  relocate ONLY the (enlarged) EATRAX files to the end of the disc, patching just
  their ISO9660 directory records (extent LBA + size, LE & BE) and the PVD size.

Result: full-length custom tracks in a self-contained ISO that boots anywhere
(PCSX2, Android AetherSX2/NetherSX2, real PS2) with no cheats.
"""
import os, sys, struct, tempfile, shutil

from core import eatrax as ee

HERE = os.path.dirname(os.path.abspath(__file__))            # core/
ROOT = os.path.dirname(HERE)                                 # repo root
# In a PyInstaller build the bundled data root is sys._MEIPASS; research/ is bundled there.
_DATA = getattr(sys, "_MEIPASS", ROOT)


def find_record(buf, path):
    """Return (record_offset, extent_lba, size) of an ISO9660 path like /TRACKS/_EATRAX0.RWS."""
    parts = [p for p in path.strip("/").split("/")]
    pvd = 16 * 2048; rec = pvd + 156
    lba = struct.unpack_from("<I", buf, rec + 2)[0]; size = struct.unpack_from("<I", buf, rec + 10)[0]
    off_rec = None
    for name in parts:
        target = name.upper(); base = lba * 2048; end = base + size; off = base; found = None
        while off < end:
            rl = buf[off]
            if rl == 0:                                   # padding -> next sector
                off = ((off // 2048) + 1) * 2048; continue
            idlen = buf[off + 32]
            ident = buf[off + 33:off + 33 + idlen].decode("ascii", "replace")
            if ident.split(";")[0].upper() == target:
                found = off; break
            off += rl
        if found is None:
            raise RuntimeError("path not found: " + name)
        off_rec = found
        lba = struct.unpack_from("<I", buf, found + 2)[0]; size = struct.unpack_from("<I", buf, found + 10)[0]
    return off_rec, lba, size

def relocate(buf, rec_off, new_data, log=print):
    """Zero the file's old extent, append new_data at disc end, patch record (LBA+size, LE&BE) + PVD."""
    old_lba = struct.unpack_from("<I", buf, rec_off + 2)[0]
    old_sz = struct.unpack_from("<I", buf, rec_off + 10)[0]
    o = old_lba * 2048
    buf[o:o + old_sz] = b"\x00" * old_sz                  # orphan the old copy
    if len(buf) % 2048:
        buf += b"\x00" * (2048 - len(buf) % 2048)
    new_lba = len(buf) // 2048
    buf += new_data
    if len(buf) % 2048:
        buf += b"\x00" * (2048 - len(buf) % 2048)
    struct.pack_into("<I", buf, rec_off + 2, new_lba);  struct.pack_into(">I", buf, rec_off + 6, new_lba)
    struct.pack_into("<I", buf, rec_off + 10, len(new_data)); struct.pack_into(">I", buf, rec_off + 14, len(new_data))
    pvd = 16 * 2048; tot = len(buf) // 2048
    struct.pack_into("<I", buf, pvd + 80, tot); struct.pack_into(">I", buf, pvd + 84, tot)
    log(f"  relocated LBA {old_lba}->{new_lba}, size {old_sz}->{len(new_data)} ; volume now {tot} sectors")
    return new_lba

TRACKS_PER_FILE = 22
MAX_FILES = 10             # digit chars '0'..'9' -> 10 _EATRAX files -> hard ceiling 220 tracks
CAVE = 0x0016B4F0          # Nahelam code cave (frees ~188KB at the SAME VA on NTSC and PAL); metadata lives here.
# Per-track play-ORDER array relocation target (obj[13] overflows the obj for >44 tracks). Two verified-free
# gaps in the EATRAX obj (mapped via PCSX2 savestates, identical in stock & expanded builds):
#   obj+0x208..0x2CA (194 B)  -> fits <=176 tracks (the long-proven target; kept byte-identical)
#   obj+0x318..0x19FA (5.8 KB) -> used for >176 tracks (live game data sits at obj+0x2CA..0x318)
ORDER_OFF = 0x208
ORDER_OFF_BIG = 0x318
PLOC_CAVE_OFF = 0x1160     # PLOC copy at CAVE+0x1160 (<=176; metadata N*24+comp stays below it)
PLOC_CAVE_OFF_BIG = 0x2000 # >176: metadata grows past 0x1160, so PLOC moves up (220*24+0x40 = 0x14E0 < 0x2000)
DIGITS_CAVE_OFF_BIG = 0x2800  # >176: digit table in the cave on ALL profiles (NTSC's 0x4CEA78 fits only 8 chars)
NUMSTUB_CAVE_OFF = 0x3000  # >99: the track-number formatter stub lives at CAVE+0x3000 (see _numstub_words)
METASYNC_CAVE_OFF = 0x3200 # >44: after the profile load, re-sync each cave metadata word5 from the loaded
                           # PLOC so the menu's metadata->PLOC rebuild doesn't clobber restored play-loc settings.
# >44 SAVE EXTENSION (persist tracks 45..N): the memory-card profile blob is fully packed + 32-bit-sum
# checksummed, but the 1180-byte career "slot" record has a reserved window (offset 721..896) that no code
# accesses (verified in Ghidra: max direct ref = ofs 720) and that is zero in every slot. The >44 play-locs are
# NIBBLE-PACKED (2/byte -> 88 B) there, behind a version marker, written just before the serialize checksum loop
# (so the global checksum stays valid) and restored right after the play-loc load. These offsets are NOT an NTSC
# assumption: research/pal/derive_save.py reads each disc's own layout out of the code and all three agree.
SERSTUB_CAVE_OFF = 0x3400  # serialize hook stub: pack cave PLOC[44..N-1] -> savebuf slot-reserved window
DESSTUB_CAVE_OFF = 0x3500  # deserialize hook stub: unpack it back into cave PLOC[44..N-1]
MENUSYNC_CAVE_OFF = 0x3600 # >44: same sync loop, run when the EA Trax menu is ENTERED. The cave metadata is
                           # the menu's working copy and PLOC is the committed state: the game only ever
                           # refreshes the copy when the menu is LEFT (confirm writes PLOC<-copy, cancel writes
                           # copy<-PLOC), so after a reboot the first open rendered the BAKED copy (every track
                           # "all") even though the restored PLOC was correct — and merely leaving and
                           # re-entering fixed it. Syncing on entry too makes the first open correct; it is a
                           # no-op after any normal exit.
SAVE_EXTRAS_MAGIC_OFF = 0xE664  # savebuf offset of the 4-byte version marker (slot0 reserved window)
SAVE_EXTRAS_DATA_OFF  = 0xE668  # savebuf offset of the 88 packed bytes (ofs 728..816, inside 721..896)
SAVE_EXTRAS_MAGIC = 0xB3B3B3B3

# ─── Per-disc expansion profiles ─────────────────────────────────────────
# The EATRAX construct copies the global baseptr into obj[0xB4]; the game RESETS that global at runtime, so
# the >44 path patches the construct itself to force obj[0xB4]=CAVE. The cave is at the same VA on all three
# discs; the EATRAX metadata (DATA) shifted +0x310 and the menu/construct CODE shifted ~+0x420 on PAL.
#
# All three discs now carry the FULL per-track play-location chain, persistence included. The PAL `ploc`
# sites were derived from the NTSC ones and verified instruction-by-instruction (research/pal/derive_pal.py):
#   * the play-loc global is found by the one site that builds it twice around two applier calls, which
#     yields the global AND the load-sync hook/tail in one shot;
#   * all 13 form-B and 325 form-A accessor pairs exist on every disc, in the same order with the same
#     register at every index, so NTSC's chosen 5+3 menu sites map by INDEX (the other 8 form-B sites are
#     the sync/scheduler/helper ones and MUST keep using the game's own global);
#   * the save-blob layout is literal in the code on each disc and comes out IDENTICAL on all three
#     (play-locs @buf+0xE350, career slots @buf+0xE390 of 1180 B, 15442 checksum words @buf+0xF164), as do
#     the savebuf registers and both hooked instruction words;
#   * the 0x3FBB00 function is byte-identical on PAL, and its registers are re-derived from the original
#     instructions anyway, so the rewrite can't inherit an NTSC-only assumption.
# NOTE: the radio DJ is silent in EVERY >44 build, PAL included, so PLOC is NOT what mutes it — the earlier
# reason for leaving PAL's PLOC alone was falsified. (See memory: burnout-pal-iso, eatrax-dj-playloc-tradeoff.)
DISC_PROFILES = {
    "SLUS_210.50": {   # NTSC-U (USA), game CRC BEBF8793
        "region": "NTSC-U", "elf": "/SLUS_210.50", "globalus": ["/DATA/GLOBALUS.BIN"], "crc": 0xBEBF8793,
        "cave_pnach": os.path.join("research", "elf_code_cave.pnach"),
        "meta_va": 0x4A5600, "count_va": 0x4A5A24, "baseptr_va": 0x4A5A6C,
        "hook_vas": [0x3FBCD0, 0x3FC38C], "digits_va": 0x4CEA78,
        "construct_lui": 0x3FCDC8, "construct_ori": 0x3FCDD0,
        "order_accessors": [0x3F3A0C, 0x3FB8DC, 0x3FB914, 0x3FB968, 0x3FB978, 0x3FB97C, 0x3FB980,
                            0x3FBED0, 0x3FBF7C, 0x3FBFD0, 0x3FBFE0, 0x3FBFE4, 0x3FBFE8],
        "ploc": {   # the full menu fix (PLOC reloc + 0x3FBB00 metadata-base rework + nav-count + persistence)
            "formB": [(0x3FCA34, 0x3FCA3C), (0x4218E0, 0x4218E8), (0x421B2C, 0x421B34),
                      (0x45C198, 0x45C1A0), (0x45C70C, 0x45C714)],
            "formA": [(0x3FCC2C, 0x3FCC38), (0x431480, 0x431484), (0x431524, 0x43152C)],
            "bb00": (0x3FBB10, 0x3FBB14, 0x3FBB1C, 0x3FBB20),
            "navcount": [0x431194, 0x431684],
            # persistence: the profile-load caller applies the loaded radio struct via two calls; hijack the 2nd
            # (jal 0x21B4E0) to first re-sync the cave metadata from the loaded PLOC, then tail-call the original.
            "load_sync_hook": 0x421034, "load_sync_tail": 0x21B4E0,
            # >44 save extension: hijack the serialize just before its checksum loop (was `addiu a1,s3,28`) and the
            # deserialize just after the 44-entry play-loc load (was `lbu t2,44(v0)`) to pack/unpack the extras.
            # Both hooked words are byte-identical on all three discs; only the addresses differ.
            "save_ser_hook": 0x421CCC, "save_ser_tail": 0x421CD4, "save_ser_orig": 0x2665001C,  # addiu a1,s3,28
            "save_des_hook": 0x421914, "save_des_tail": 0x42191C, "save_des_orig": 0x904A002C,  # lbu t2,44(v0)
            # the register holding the save buffer at each hook (serialize s3, deserialize s2). The
            # serialize one is cross-checked against save_ser_orig's rs field at patch time.
            # EA Trax screen enter (its prologue `addiu sp,sp,-64`) — see MENUSYNC_CAVE_OFF
            "menu_enter_hook": 0x431D80, "menu_enter_tail": 0x431D88, "menu_enter_orig": 0x27BDFFC0,
            "save_buf_regs": (19, 18), "formA_delta": 0x7000,
        },
        # >99 track-number display fix: the list renderer's jal to the int->UTF16 converter, the converter,
        # and the empty-row clear path's row*6 computation (sll,addu,sll) that must become row*8
        "render_num_jal": 0x4311BC, "num_converter": 0x2137F0,
        "render_num_clear": (0x43136C, 0x431374, 0x43137C), "num_stub_regs": (17, 18),   # s1=row, s2=widget
    },
    "SLES_525.85": {   # PAL (Europe, Fr/De/It), game CRC CE49B0DE
        "region": "PAL (Fr/De/It)", "elf": "/SLES_525.85",
        "globalus": ["/DATA/GLOBALFR.BIN", "/DATA/GLOBALGE.BIN", "/DATA/GLOBALIT.BIN"], "crc": 0xCE49B0DE,
        "cave_pnach": os.path.join("research", "pal", "SLES-52585_elf_code_cave.pnach"),
        "meta_va": 0x4A5910, "count_va": 0x4A5D34, "baseptr_va": 0x4A5D7C,
        "hook_vas": [0x3FC0F0, 0x3FC7AC], "digits_va": CAVE + 0x1800,   # digit table in the cave (0x16CCF0)
        "construct_lui": 0x3FD1E8, "construct_ori": 0x3FD1F0,
        "order_accessors": [0x3F3D7C, 0x3FBC60, 0x3FBC98, 0x3FBCEC, 0x3FBCFC, 0x3FBD00, 0x3FBD04,
                            0x3FC2F0, 0x3FC39C, 0x3FC3F0, 0x3FC400, 0x3FC404, 0x3FC408],
        "ploc": {   # derived from NTSC + verified per instruction; play-loc global 0x4F54C0
            "formB": [(0x3FCE54, 0x3FCE5C), (0x421D00, 0x421D08), (0x421F4C, 0x421F54),
                      (0x45C4D8, 0x45C4E0), (0x45CA4C, 0x45CA54)],
            "formA": [(0x3FD04C, 0x3FD058), (0x4318F0, 0x4318F4), (0x431994, 0x43199C)],
            "bb00": (0x3FBF30, 0x3FBF34, 0x3FBF3C, 0x3FBF40),
            "navcount": [0x4315D4, 0x431AF4],
            "load_sync_hook": 0x421454, "load_sync_tail": 0x21B4E0,
            "save_ser_hook": 0x4220EC, "save_ser_tail": 0x4220F0, "save_ser_orig": 0x2665001C,
            "save_des_hook": 0x421D34, "save_des_tail": 0x421D38, "save_des_orig": 0x904A002C,
            # EA Trax screen enter (its prologue `addiu sp,sp,-64`) — see MENUSYNC_CAVE_OFF
            "menu_enter_hook": 0x4321F0, "menu_enter_tail": 0x4321F8, "menu_enter_orig": 0x27BDFFC0,
            "save_buf_regs": (19, 18), "formA_delta": 0x7000,
        },
        # >99 number fix (row=s2, widget=s3 on PAL). Sites re-verified against the ELF in v16.0
        # (context matches NTSC exactly); still not exercised in-game by a >99 PAL build.
        "render_num_jal": 0x4315FC, "num_converter": 0x2137F0,
        "render_num_clear": (0x4317CC, 0x4317D4, 0x4317DC), "num_stub_regs": (18, 19),
    },
    "SLES_525.84": {   # PAL (Europe/Australia, En/Es/Nl/Sv), game CRC 75BECC18. Sibling of 525.85:
                       # same cave/DATA scheme, but the menu/construct CODE is shifted -0x10 and DATA +0x180.
        "region": "PAL (En/Es/Nl/Sv)", "elf": "/SLES_525.84",
        "globalus": ["/DATA/GLOBALEN.BIN", "/DATA/GLOBALSP.BIN", "/DATA/GLOBALDU.BIN", "/DATA/GLOBALSW.BIN"],
        "crc": 0x75BECC18, "cave_pnach": os.path.join("research", "pal", "SLES-52584_elf_code_cave.pnach"),
        "meta_va": 0x4A5A90, "count_va": 0x4A5EB4, "baseptr_va": 0x4A5EFC,
        "hook_vas": [0x3FC0E0, 0x3FC79C], "digits_va": CAVE + 0x1800,
        "construct_lui": 0x3FD1D8, "construct_ori": 0x3FD1E0,
        "order_accessors": [0x3F3D6C, 0x3FBC50, 0x3FBC88, 0x3FBCDC, 0x3FBCEC, 0x3FBCF0, 0x3FBCF4,
                            0x3FC2E0, 0x3FC38C, 0x3FC3E0, 0x3FC3F0, 0x3FC3F4, 0x3FC3F8],
        "ploc": {   # derived from NTSC + verified per instruction; play-loc global 0x4F55C0
            "formB": [(0x3FCE44, 0x3FCE4C), (0x421CF0, 0x421CF8), (0x421F3C, 0x421F44),
                      (0x45C648, 0x45C650), (0x45CBBC, 0x45CBC4)],
            "formA": [(0x3FD03C, 0x3FD048), (0x4318E0, 0x4318E4), (0x431984, 0x43198C)],
            "bb00": (0x3FBF20, 0x3FBF24, 0x3FBF2C, 0x3FBF30),
            "navcount": [0x4315C4, 0x431AE4],
            "load_sync_hook": 0x421444, "load_sync_tail": 0x21B4D0,
            "save_ser_hook": 0x4220DC, "save_ser_tail": 0x4220E0, "save_ser_orig": 0x2665001C,
            "save_des_hook": 0x421D24, "save_des_tail": 0x421D28, "save_des_orig": 0x904A002C,
            # EA Trax screen enter (its prologue `addiu sp,sp,-64`) — see MENUSYNC_CAVE_OFF
            "menu_enter_hook": 0x4321E0, "menu_enter_tail": 0x4321E8, "menu_enter_orig": 0x27BDFFC0,
            "save_buf_regs": (19, 18), "formA_delta": 0x7000,
        },
        # >99 number fix (row=s2, widget=s3 on PAL). Sites re-verified against the ELF in v16.0
        # (context matches NTSC exactly); still not exercised in-game by a >99 PAL build.
        "render_num_jal": 0x4315EC, "num_converter": 0x2137E0,
        "render_num_clear": (0x4317BC, 0x4317C4, 0x4317CC), "num_stub_regs": (18, 19),
    },
}

def append_data(buf, data):
    """Append data at the disc end (sector-aligned), bump PVD volume size, return its LBA."""
    if len(buf) % 2048: buf += b"\x00" * (2048 - len(buf) % 2048)
    lba = len(buf) // 2048
    buf += data
    if len(buf) % 2048: buf += b"\x00" * (2048 - len(buf) % 2048)
    pvd = 16 * 2048; tot = len(buf) // 2048
    struct.pack_into("<I", buf, pvd + 80, tot); struct.pack_into(">I", buf, pvd + 84, tot)
    return lba

def add_dir_record(buf, dir_path, fname_ver, file_lba, file_size, log=print):
    """Insert a NEW file's ISO9660 directory record in SORTED position (the game's lookup needs
    records ordered by identifier) and re-emit the extent respecting sector boundaries. In-place
    (no extent growth) — fits while the result stays within the directory's allocated sectors."""
    drec, dlba, dsize = find_record(buf, dir_path)
    base = dlba * 2048
    alloc = ((dsize + 2047) // 2048) * 2048
    # read existing records in order
    recs = []; off = base; end = base + dsize
    while off < end:
        rl = buf[off]
        if rl == 0: off = ((off // 2048) + 1) * 2048; continue
        recs.append(bytes(buf[off:off + rl])); off += rl
    # build the new record
    name = fname_ver.encode("ascii")
    rl = 33 + len(name)
    if rl % 2: rl += 1
    rec = bytearray(rl); rec[0] = rl
    struct.pack_into("<I", rec, 2, file_lba); struct.pack_into(">I", rec, 6, file_lba)
    struct.pack_into("<I", rec, 10, file_size); struct.pack_into(">I", rec, 14, file_size)
    rec[18:25] = buf[drec + 18:drec + 25]
    rec[25] = 0
    struct.pack_into("<H", rec, 28, 1); struct.pack_into(">H", rec, 30, 1)
    rec[32] = len(name); rec[33:33 + len(name)] = name
    new_rec = bytes(rec)
    # keep '.' and '..' first; insert the new record among the (already sorted) others by identifier
    dots, others = recs[:2], recs[2:]
    newkey = new_rec[33:33 + new_rec[32]]
    ins = len(others)
    for i, r in enumerate(others):
        if r[33:33 + r[32]] > newkey: ins = i; break
    others.insert(ins, new_rec)
    ordered = dots + others
    # re-emit with sector-boundary padding (a record may not span a 2048 boundary)
    out = bytearray()
    for r in ordered:
        if (len(out) % 2048) + len(r) > 2048:
            out += b"\x00" * (2048 - len(out) % 2048)
        out += r
    newsize = len(out)
    if newsize > alloc:
        raise RuntimeError(f"{dir_path}: needs {newsize} > allocated {alloc}; directory growth not implemented")
    buf[base:base + alloc] = bytes(out) + b"\x00" * (alloc - newsize)
    struct.pack_into("<I", buf, drec + 10, newsize); struct.pack_into(">I", buf, drec + 14, newsize)
    struct.pack_into("<I", buf, base + 10, newsize); struct.pack_into(">I", buf, base + 14, newsize)
    log(f"  + /{dir_path.strip('/')}/{fname_ver} @LBA{file_lba} ({file_size}B), sorted pos {ins+2}/{len(ordered)}; dir {dsize}->{newsize}")

def _metasync_words(ploc, metaw5, n, tail, delay_word=0x00000000):
    """The cave stub that copies the committed play-locs into the menu's working copy:
    `for i in 0..n-1: meta[i].w5 = (meta[i].w5 & ~0xF) | PLOC[i]`, then `j tail` with `delay_word`
    in the delay slot (the caller uses that to restore whatever instruction the hook replaced).
    Touches only at/t0/t1/t2/t4/t5 — all caller-saved, so no hook site needs to spill anything."""
    Z, AT, T0, T1, T2, T4, T5 = 0, 1, 8, 9, 10, 12, 13
    def _hi(a): return (a + 0x8000) >> 16
    return [
        0x24000000 | (Z<<21)  | (T0<<16) | (n & 0xFFFF),          # addiu t0,zero,N     (loop count)
        0x3C000000 | (T1<<16) | (_hi(ploc) & 0xFFFF),             # lui   t1,hi(PLOC)
        0x24000000 | (T1<<21) | (T1<<16) | (ploc & 0xFFFF),       # addiu t1,t1,lo      (t1=&PLOC[0])
        0x3C000000 | (T2<<16) | (_hi(metaw5) & 0xFFFF),           # lui   t2,hi(metaw5)
        0x24000000 | (T2<<21) | (T2<<16) | (metaw5 & 0xFFFF),     # addiu t2,t2,lo      (t2=&meta[0].w5)
        0x24000000 | (Z<<21)  | (AT<<16) | 0xFFF0,                # addiu at,zero,-16   (mask ~0xF)
        0x90000000 | (T1<<21) | (T4<<16),                         # lbu   t4,0(t1)      loop: PLOC[i]
        0x8C000000 | (T2<<21) | (T5<<16),                         # lw    t5,0(t2)      meta.w5
        0x30000000 | (T4<<21) | (T4<<16) | 0x000F,                # andi  t4,t4,0xF
        (T5<<21) | (AT<<16) | (T5<<11) | 0x24,                    # and   t5,t5,at
        (T5<<21) | (T4<<16) | (T5<<11) | 0x25,                    # or    t5,t5,t4
        0xAC000000 | (T2<<21) | (T5<<16),                         # sw    t5,0(t2)
        0x24000000 | (T0<<21) | (T0<<16) | 0xFFFF,                # addiu t0,t0,-1
        0x24000000 | (T1<<21) | (T1<<16) | 1,                     # addiu t1,t1,1
        0x14000000 | (T0<<21) | (Z<<16)  | 0xFFF7,                # bne   t0,zero,loop  (-9)
        0x24000000 | (T2<<21) | (T2<<16) | 24,                    # addiu t2,t2,24      (delay slot)
        0x08000000 | ((tail >> 2) & 0x3FFFFFF),                   # j     tail
        delay_word,                                               # (delay slot)
    ]


def _hook_words(digits_va):
    """The 9 digit-hook instructions, with the digit-table address baked into words 6,7 (lui at,hi; addiu at,lo)."""
    h = list(ee.HOOK)
    h[6] = 0x3C010000 | (((digits_va + 0x8000) >> 16) & 0xFFFF)   # lui  at,hi
    h[7] = 0x24210000 | (digits_va & 0xFFFF)                      # addiu at,at,lo  -> at = digits_va
    return h


def _detect_profile(buf):
    """Identify the disc (NTSC-U / PAL) by which game ELF its filesystem contains."""
    for key, prof in DISC_PROFILES.items():
        try:
            find_record(buf, prof["elf"]); return key, prof
        except RuntimeError:
            pass
    raise RuntimeError("Unrecognized Burnout 3 disc — expected NTSC-U (SLUS_210.50) or PAL (SLES_525.85). "
                       "PAL/JP variants other than SLES-52585 aren't profiled yet.")


def build_portable_iso(clean_iso, out_iso, slots, log=print, progress=None, cave_pnach=None):
    """Bake a portable Burnout 3 ISO (self-contained) — up to MAX_FILES*TRACKS_PER_FILE (220) tracks.
    Auto-detects NTSC-U vs PAL.

    slots[g] = None (keep original game track) or {'song','title','artist','album'} (custom, full-length).
    <=44: rename in place via globalus only (ELF untouched, the disc's game CRC preserved).
    >44 : bake the whole EA-TRAX expansion into the ELF (cave + hook + count + metadata + construct + the
          order-array relocation) and XOR-compensate so the game CRC stays the disc's original. Needs the
          disc's [ELF Code Cave] pnach (bundled per region).
    Everything else stays byte-identical at its original LBA, so the disc still boots."""
    slots = list(slots)
    N = len(slots)
    custom = [g for g, s in enumerate(slots) if s and s.get("song")]
    if not custom:
        raise RuntimeError("Assign at least one song (every slot is still the original)")
    has_exp = max(custom) >= 44                          # any track beyond the original 44 -> expansion mode
    log(f"reading clean ISO ({os.path.getsize(clean_iso)} bytes)... {N} slots, {len(custom)} custom"
        + (" (EXPANSION: +tracks)" if has_exp else ""))
    if progress: progress("Reading ISO...")
    buf = bytearray(open(clean_iso, "rb").read())
    disc, prof = _detect_profile(buf)
    log(f"  disc: {disc} — {prof['region']}")
    if cave_pnach is None:
        cave_pnach = os.path.join(_DATA, prof["cave_pnach"])   # bundled with the tool (no separate download)

    # 1) AUDIO — group custom songs per _EATRAXf
    files = {}
    for g in custom:
        files.setdefault(g // TRACKS_PER_FILE, {})[g % TRACKS_PER_FILE] = slots[g]["song"]
    tmp = tempfile.mkdtemp(prefix="piso_")
    try:
        # snapshot the CLEAN _EATRAX1 as the template for new files BEFORE anything is rebuilt —
        # the rebuilt file's track sizes can fall outside _find_table's plausibility window
        _, l1, s1 = find_record(buf, "/TRACKS/_EATRAX1.RWS")
        template1 = bytes(buf[l1 * 2048:l1 * 2048 + s1])
        for f in sorted(files):                          # existing files 0/1: rebuild full-length + relocate
            if f >= 2: continue
            if progress: progress(f"Encoding _EATRAX{f}.RWS...")
            rec, lba, sz = find_record(buf, f"/TRACKS/_EATRAX{f}.RWS")
            base = bytes(buf[lba * 2048:lba * 2048 + sz])
            log(f"_EATRAX{f}.RWS: base {sz} B, replacing locals {sorted(files[f])}")
            relocate(buf, rec, ee._build_eatrax_file(base, files[f], tmp, log), log)
        for f in sorted(files):                          # new files >=2: build from the clean template + add record
            if f < 2: continue
            if progress: progress(f"Encoding _EATRAX{f}.RWS (new)...")
            new = ee._build_eatrax_file(template1, files[f], tmp, log)
            lba = append_data(buf, new)
            add_dir_record(buf, "/TRACKS", f"_EATRAX{f}.RWS;1", lba, len(new), log)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    # 2+3) NAMES + METADATA
    srec, slba, ssz = find_record(buf, prof["elf"])
    eoff = slba * 2048
    meta_fo = ee._fo(prof["meta_va"])
    if progress: progress("Rebuilding names (GLOBALUS)...")
    if not has_exp:
        # Rename WITHOUT touching the ELF: overwrite each custom track's ORIGINAL globalus string ids in
        # place (the unmodified ELF metadata keeps pointing at them). PCSX2 computes the game CRC by XOR-ing
        # every ELF word, so baking new ids into the ELF would change the CRC and PCSX2 would drop Burnout 3's
        # graphics fixes (black sky / over-bloom). Keeping the ELF byte-identical preserves the disc's CRC ->
        # visuals stay correct. PAL keeps one name table per language, so apply the same overrides to all.
        overrides = {}
        for g in custom:
            tid, aid, rid = struct.unpack_from("<III", buf, eoff + meta_fo + g * 24 + 8)  # title, album, artist ids
            s = slots[g]
            overrides[tid], overrides[rid], overrides[aid] = ee.romanize_song(
                s.get("title", ""), s.get("artist", ""), s.get("album", ""))
        for gpath in prof["globalus"]:
            grec, glba, gsz = find_record(buf, gpath)
            orig_glob = bytes(buf[glba * 2048:glba * 2048 + gsz])
            relocate(buf, grec, ee.globalus_overwrite(orig_glob, overrides, log), log)
        log(f"  renamed {len(custom)} track(s) via {len(prof['globalus'])} globalus table(s) — ELF untouched, CRC preserved")
    else:
        # >44: bake the EA-TRAX expansion into the ISO's ELF. The metadata lives in the freed cave (the game
        # reverts the baseptr global at runtime, so the construct is patched to force obj[0xB4]=CAVE). All
        # baked, then CRC-neutralised so PCSX2 keeps the disc's graphics fixes.
        if not (cave_pnach and os.path.isfile(cave_pnach)):
            raise RuntimeError(f"A +44 portable ISO needs this disc's [ELF Code Cave] pnach "
                               f"({os.path.basename(prof['cave_pnach'])}) — it frees the region the metadata "
                               f"lives in. Expected (bundled) at: {cave_pnach}")
        # NAMES: append the romanized strings to every (per-language) globalus table
        strings = []
        for g in custom:
            s = slots[g]
            title, artist, album = ee.romanize_song(s.get("title", ""), s.get("artist", ""), s.get("album", ""))
            strings += [title, album, artist]
        base_id = None
        for gpath in prof["globalus"]:
            grec, glba, gsz = find_record(buf, gpath)
            orig_glob = bytes(buf[glba * 2048:glba * 2048 + gsz])
            gtmp = tempfile.mktemp(prefix="glob_", suffix=".bin")
            open(gtmp, "wb").write(orig_glob)
            if os.path.exists(gtmp + ".orig"): os.remove(gtmp + ".orig")
            base_id = ee._rebuild_globalus(gtmp, strings, log)     # same count across langs -> same base_id
            new_glob = open(gtmp, "rb").read()
            for p in (gtmp, gtmp + ".orig"):
                if os.path.exists(p): os.remove(p)
            relocate(buf, grec, new_glob, log)
        # (a) bake the [ELF Code Cave] relocation -> frees CAVE for the metadata array
        import re as _re, array, functools, operator
        nc = 0
        for line in open(cave_pnach):
            m = _re.match(r'patch=[01],EE,([0-9A-Fa-f]{8}),extended,([0-9A-Fa-f]{8})', line)
            if m:
                struct.pack_into("<I", buf, eoff + ee._fo(int(m.group(1), 16) & 0x0FFFFFFF), int(m.group(2), 16)); nc += 1
        log(f"  baked {nc} [ELF Code Cave] patches (frees 0x{CAVE:X})")
        # (b) digit hook — the digit-table address is baked into the hook words. For >176 tracks the digit
        # table moves into the cave on EVERY profile (NTSC's native 0x4CEA78 spot fits only 8 chars before
        # clobbering the ".rws" string); <=176 keeps each profile's proven location.
        num_files = (N - 1) // TRACKS_PER_FILE + 1
        if num_files > MAX_FILES:
            raise RuntimeError(f"{N} tracks needs {num_files} _eatrax files; the digit routing caps at "
                               f"{MAX_FILES} files ({MAX_FILES * TRACKS_PER_FILE} tracks)")
        dv = (CAVE + DIGITS_CAVE_OFF_BIG) if N > 176 else prof["digits_va"]
        hook = _hook_words(dv)
        for vbase in prof["hook_vas"]:
            for k, wv in enumerate(hook):
                struct.pack_into("<I", buf, eoff + ee._fo(vbase + k * 4), wv)
        # (c) digit chars 0..num_files-1
        n_words = (num_files + 1) // 2
        digs = b"".join(bytes([0x30 + d, 0]) for d in range(n_words * 2))
        buf[eoff + ee._fo(dv):eoff + ee._fo(dv) + len(digs)] = digs
        # (d) count + baseptr + metadata array @ CAVE
        struct.pack_into("<I", buf, eoff + ee._fo(prof["count_va"]), N)
        struct.pack_into("<I", buf, eoff + ee._fo(prof["baseptr_va"]), CAVE)
        orig = [list(struct.unpack_from("<IIIIII", buf, eoff + ee._fo(prof["meta_va"] + i * 24))) for i in range(44)]
        ci = 0
        for g in range(N):
            ent = eoff + ee._fo(CAVE) + g * 24
            if slots[g] and slots[g].get("song"):
                b = base_id + ci * 3; ci += 1
                struct.pack_into("<IIIIII", buf, ent, g, 0, b, b + 1, b + 2, 0x0F)
            else:
                e = orig[g]; struct.pack_into("<IIIIII", buf, ent, g, 0, e[2], e[3], e[4], 0x0F)
        # (e) patch the EA-TRAX construct so obj[0xB4]=CAVE (bypass the runtime-reverted baseptr global)
        struct.pack_into("<I", buf, eoff + ee._fo(prof["construct_lui"]), 0x3C020000 | (CAVE >> 16))    # lui $v0,hi
        struct.pack_into("<I", buf, eoff + ee._fo(prof["construct_ori"]), 0x34450000 | (CAVE & 0xFFFF))  # ori $a1,$v0,lo
        log(f"  baked hook + count={N} + metadata @0x{CAVE:X} + construct patch (obj[0xB4]->CAVE)")
        # (e2) PER-TRACK PLAY-LOCATION / anti-crash fixes. The EATRAX obj is laid out for 44 tracks: the per-track
        # play-ORDER array at obj[13] (1 byte/track) OVERFLOWS, for >44 tracks, into the obj's other state — a
        # word-array @obj[88] whose elements include obj[104]/obj[108] (the menu control block + its row count).
        # The obj is built at INIT, so that clobber corrupts state at boot -> loading hang (and the menu crash /
        # infinite list / gameplay crash on a music-change event). The clean root fix: relocate the ORDER ARRAY
        # itself to a free gap in the obj (obj+0x208), so nothing else is touched. (See eatrax-menu-list-playloc.)
        def _patchw(va, word): struct.pack_into("<I", buf, eoff + ee._fo(va), word & 0xFFFFFFFF)
        def _getw(va): return struct.unpack_from("<I", buf, eoff + ee._fo(va))[0]
        order_off = ORDER_OFF_BIG if N > 176 else ORDER_OFF      # the 0x208 gap only holds 194 bytes
        for va in prof["order_accessors"]:                       # the 13 obj[13] accessors (init/shuffle/search/play)
            w = _getw(va); assert (w & 0xFFFF) == 13, f"0x{va:X} not an obj[13] accessor"
            _patchw(va, (w & 0xFFFF0000) | order_off)
        # The remaining NTSC menu patches (PLOC reloc + 0x3FBB00 metadata-base rework + nav-count hardcode) are
        # NOT needed on PAL — relocating the order array alone keeps obj[88..108] intact there. (The DJ is mute
        # on PAL too despite PLOC being untouched, so that is NOT a reason to skip them. See
        # eatrax-dj-playloc-tradeoff.)
        if prof["ploc"]:
            p = prof["ploc"]
            # PLOC (per-track play-loc setting array @0x4F5040, BSS sized for 44): relocate every accessor to a
            # cave-resident copy sized for N and bake it 0x0F (=ALL). form-B accessors load 0x4F5040 directly;
            # form-A load 0x4EE040 then +0x7000.
            PLOC = CAVE + (PLOC_CAVE_OFF_BIG if N > 176 else PLOC_CAVE_OFF)
            def _reloc_addr(lui_va, lo_va, addr):                # rewrite a lui/addiu address pair, keep regs
                _patchw(lui_va, (_getw(lui_va) & 0xFFFF0000) | (((addr + 0x8000) >> 16) & 0xFFFF))
                _patchw(lo_va,  (_getw(lo_va)  & 0xFFFF0000) | (addr & 0xFFFF))
            fa_delta = p["formA_delta"]                      # form-A loads base, then adds this
            for lui_va, lo_va in p["formB"]:
                assert (_getw(lo_va) >> 26) == 9, f"form-B lo 0x{lo_va:X} is not an addiu"
                _reloc_addr(lui_va, lo_va, PLOC)                               # form-B: base = PLOC
            for lui_va, lo_va in p["formA"]:
                assert (_getw(lo_va) >> 26) == 9, f"form-A lo 0x{lo_va:X} is not an addiu"
                _reloc_addr(lui_va, lo_va, PLOC - fa_delta)                    # form-A: base+delta = PLOC
            for i in range(N): buf[eoff + ee._fo(PLOC) + i] = 0x0F                       # bake PLOC = ALL
            # 0x3FBB00 (list per-track metadata copy) reads ctrl[76], reverted to the 44-entry table at runtime
            # -> garbage for extras. Rework so a1 = CAVE + track*24.
            # The four slots are: a free nop, `sll rS,rTrack,1`, `addu rX,rS,rTrack` and
            # `lw rV,76(rCtrl)`, followed by two instructions we must NOT touch (`sll rX,rX,3` and
            # `addu rTrack,rV,rX`). Rewiring = build CAVE in rV (the register the lw fed) and route the
            # doubling through rX so those two still compute CAVE + track*24. Registers come from the
            # original words, so no disc inherits NTSC's allocation.
            bb = p["bb00"]
            w0, w1, w2, w3 = (_getw(v) for v in bb)
            w4, w5 = _getw(bb[3] + 4), _getw(bb[3] + 8)
            assert w0 == 0, f"bb00[0] 0x{bb[0]:X}: expected a free nop, got {w0:08X}"
            assert (w1 >> 26) == 0 and (w1 & 63) == 0 and ((w1 >> 6) & 31) == 1, f"bb00[1] {w1:08X} not sll<<1"
            assert (w2 >> 26) == 0 and (w2 & 63) == 0x21, f"bb00[2] {w2:08X} not addu"
            assert (w3 >> 26) == 0x23 and (w3 & 0xFFFF) == 76, f"bb00[3] {w3:08X} not lw _,76(_)"
            rS, rTrack = (w1 >> 11) & 31, (w1 >> 16) & 31
            rX, rV = (w2 >> 11) & 31, (w3 >> 16) & 31
            assert ((w2 >> 21) & 31, (w2 >> 16) & 31) == (rS, rTrack), f"bb00[2] {w2:08X} operands"
            assert (w4 >> 26) == 0 and (w4 & 63) == 0 and ((w4 >> 6) & 31) == 3 \
                   and ((w4 >> 16) & 31) == rX and ((w4 >> 11) & 31) == rX, f"after bb00: {w4:08X} not sll rX,rX,3"
            assert (w5 >> 26) == 0 and (w5 & 63) == 0x21 and ((w5 >> 21) & 31) == rV \
                   and ((w5 >> 16) & 31) == rX, f"after bb00: {w5:08X} not addu _,rV,rX"
            _patchw(bb[0], 0x3C000000 | (rV << 16) | (CAVE >> 16))                    # lui rV,hi (was nop)
            _patchw(bb[1], (rTrack << 16) | (rX << 11) | (1 << 6))                    # sll rX,rTrack,1
            _patchw(bb[2], (rX << 21) | (rTrack << 16) | (rX << 11) | 0x21)           # addu rX,rX,rTrack
            _patchw(bb[3], 0x34000000 | (rV << 21) | (rV << 16) | (CAVE & 0xFFFF))    # ori rV,rV,lo (was the lw)
            for va in p["navcount"]:                             # nav row-count = obj[108] -> hardcode to N
                _patchw(va, 0x24030000 | (N & 0xFFFF))           # li $v1,N
            # PERSISTENCE FIX: the menu rebuilds PLOC from the cave metadata word5 (via 0x3FBB00) every time it
            # opens; that metadata is baked 0x0F and the profile load restores only PLOC (not the metadata), so
            # restored play-loc settings were clobbered back to ALL on the next menu open. Fix: right after the
            # load applies the radio struct, run a cave stub that re-syncs each metadata word5 low nibble from the
            # just-loaded PLOC, then tail-calls the original apply. (User-verified: settings now persist.)
            hook = p.get("load_sync_hook")
            if hook:
                stub = CAVE + METASYNC_CAVE_OFF; tail = p["load_sync_tail"]; metaw5 = CAVE + 20
                words = _metasync_words(PLOC, metaw5, N, tail)
                for k, wv in enumerate(words): _patchw(stub + k * 4, wv)
                orig = _getw(hook)
                assert orig == (0x0C000000 | ((tail >> 2) & 0x3FFFFFF)), f"load hook 0x{hook:X}: {orig:08X}"
                _patchw(hook, 0x0C000000 | ((stub >> 2) & 0x3FFFFFF))        # jal STUB (was jal tail)
            # FIRST-OPEN FIX: run the same sync when the EA Trax screen is ENTERED, so the very first open
            # after a reboot shows the restored settings instead of the baked "all" copy. The hook replaces
            # the entry's `addiu sp,sp,-64`; the instruction after it runs as the j's delay slot (harmless,
            # it was going to run anyway) and the stub returns to hook+8 with the sp adjust in ITS delay
            # slot, so the prologue ends up doing the same work in the same order.
            mhook = p.get("menu_enter_hook")
            if mhook:
                mstub = CAVE + MENUSYNC_CAVE_OFF
                morig = _getw(mhook)
                assert morig == p["menu_enter_orig"], \
                    f"menu-enter hook 0x{mhook:X}: {morig:08X} != {p['menu_enter_orig']:08X}"
                for k, wv in enumerate(_metasync_words(PLOC, CAVE + 20, N, p["menu_enter_tail"], morig)):
                    _patchw(mstub + k * 4, wv)
                _patchw(mhook, 0x08000000 | ((mstub >> 2) & 0x3FFFFFF))      # j STUB (was the sp adjust)
            # >44 SAVE EXTENSION: persist tracks 45..N by nibble-packing their play-locs into the career slot's
            # reserved window (Ghidra-verified unused; see SAVE_EXTRAS_* constants). Two cave stubs, gated behind a
            # version marker so pre-existing saves (no marker) keep tracks 45+ at the baked default (ALL), not OFF.
            if N > 44 and p.get("save_ser_hook"):
                Z, AT, V0, A1, T2, T4, T5, T6, T7, T8, T9 = 0, 1, 2, 5, 10, 12, 13, 14, 15, 24, 25
                SER_BUF, DES_BUF = p["save_buf_regs"]      # registers holding the save buffer at each hook
                assert ((p["save_ser_orig"] >> 21) & 31) == SER_BUF, \
                    "serialize hook's base register disagrees with save_buf_regs"
                pl44 = PLOC + 44                                  # &cave PLOC[44]
                hi, lo = (pl44 + 0x8000) >> 16, pl44 & 0xFFFF
                mhi, mlo = SAVE_EXTRAS_MAGIC >> 16, SAVE_EXTRAS_MAGIC & 0xFFFF
                npack = (N - 44 + 1) // 2                         # bytes needed (2 play-locs/byte)
                def _a(rt, rs, i):  return 0x24000000 | (rs<<21) | (rt<<16) | (i & 0xFFFF)   # addiu
                def _lui(rt, i):    return 0x3C000000 | (rt<<16) | (i & 0xFFFF)
                def _ori(rt, rs, i):return 0x34000000 | (rs<<21) | (rt<<16) | (i & 0xFFFF)
                def _lw(rt, rs, o): return 0x8C000000 | (rs<<21) | (rt<<16) | (o & 0xFFFF)
                def _sw(rt, rs, o): return 0xAC000000 | (rs<<21) | (rt<<16) | (o & 0xFFFF)
                def _lbu(rt, rs, o):return 0x90000000 | (rs<<21) | (rt<<16) | (o & 0xFFFF)
                def _sb(rt, rs, o): return 0xA0000000 | (rs<<21) | (rt<<16) | (o & 0xFFFF)
                def _andi(rt,rs,i): return 0x30000000 | (rs<<21) | (rt<<16) | (i & 0xFFFF)
                def _sll(rd,rt,sh): return (rt<<16) | (rd<<11) | (sh<<6)
                def _srl(rd,rt,sh): return (rt<<16) | (rd<<11) | (sh<<6) | 0x02
                def _or(rd,rs,rt):  return (rs<<21) | (rt<<16) | (rd<<11) | 0x25
                def _bne(rs,rt,off):return 0x14000000 | (rs<<21) | (rt<<16) | (off & 0xFFFF)
                def _j(t):          return 0x08000000 | ((t >> 2) & 0x3FFFFFF)
                # 0xE664/0xE668 exceed a signed imm16, so build via two positive addends (0x7000 + 0x76xx).
                m_a, m_b = 0x7000, SAVE_EXTRAS_MAGIC_OFF - 0x7000
                ser_hook, ser_tail = p["save_ser_hook"], p["save_ser_tail"]
                des_hook, des_tail = p["save_des_hook"], p["save_des_tail"]
                # SERIALIZE stub: write marker @savebuf+MAGIC_OFF, pack PLOC[44..] into DATA_OFF, restore the
                # replaced `addiu a1,s3,28`, tail to the checksum loop (which then sums the extras -> valid CRC).
                ser = [
                    _a(T9,SER_BUF,m_a), _a(T9,T9,m_b),                        # t9 = savebuf + MAGIC_OFF
                    _lui(T6,mhi), _ori(T6,T6,mlo), _sw(T6,T9,0),              # [t9] = MAGIC
                    _lui(T8,hi), _a(T8,T8,lo),                                # t8 = &PLOC[44]
                    _a(T9,T9,4),                                             # t9 = s3 + DATA_OFF
                    _a(T7,Z,npack),
                    _lbu(T6,T8,0), _lbu(T5,T8,1), _andi(T6,T6,0xF), _andi(T5,T5,0xF),
                    _sll(T5,T5,4), _or(T6,T6,T5), _sb(T6,T9,0),               # packed = lo | (hi<<4)
                    _a(T8,T8,2), _a(T9,T9,1), _a(T7,T7,-1), _bne(T7,Z,-11), 0,
                    _j(ser_tail), p["save_ser_orig"],
                ]
                # DESERIALIZE stub: if marker present, unpack DATA_OFF back into PLOC[44..]; else leave the baked
                # default. Restore the replaced `lbu t2,44(v0)` and continue the DJ-field loads.
                des = [
                    _a(T8,DES_BUF,m_a), _a(T8,T8,m_b), _lw(T6,T8,0),          # t8 = savebuf + MAGIC_OFF
                    _lui(T5,mhi), _ori(T5,T5,mlo), _bne(T6,T5,15), _a(T8,T8,4),   # if != MAGIC -> skip (to _j)
                    _lui(T9,hi), _a(T9,T9,lo), _a(T7,Z,npack),
                    _lbu(T6,T8,0), _andi(T4,T6,0xF), _sb(T4,T9,0), _srl(T6,T6,4), _andi(T6,T6,0xF), _sb(T6,T9,1),
                    _a(T8,T8,1), _a(T9,T9,2), _a(T7,T7,-1), _bne(T7,Z,-10), 0,
                    _j(des_tail), p["save_des_orig"],
                ]
                sser, sdes = CAVE + SERSTUB_CAVE_OFF, CAVE + DESSTUB_CAVE_OFF
                assert _getw(ser_hook) == p["save_ser_orig"], f"ser hook 0x{ser_hook:X}: {_getw(ser_hook):08X}"
                assert _getw(des_hook) == p["save_des_orig"], f"des hook 0x{des_hook:X}: {_getw(des_hook):08X}"
                for k, wv in enumerate(ser): _patchw(sser + k*4, wv)
                for k, wv in enumerate(des): _patchw(sdes + k*4, wv)
                _patchw(ser_hook, _j(sser)); _patchw(des_hook, _j(sdes))
            log(f"  per-track fixes: order-array(13) + PLOC reloc+bake + metadata->CAVE + nav-count={N} + save-sync"
                + (" + >44-persist" if N > 44 else ""))
        else:
            log("  per-track fix: order-array(13) relocated (this profile has no play-loc block)")
        # (e3) >99 TRACK-NUMBER DISPLAY fix. The list widget stores each visible row's number in a
        # 3-UTF16-char buffer (widget+4+row*6): 3-digit numbers leave no room for the terminator, so
        # the null lands in the neighbour buffer and gets overwritten -> numbers render run-on
        # ("100101"). Fix: a cave stub replaces the renderer's jal to the int->UTF16 converter; it
        # computes a stride-8 buffer (widget+4+row*8, "220\0" fits), keeps the on-screen text element
        # pointing at it (rewrites element[row].string_ptr at widget+0x68+row*0x50 every fill), and
        # tail-jumps to the converter. RAM-mapped via savestates; see memory eatrax-menu-list-playloc.
        if N > 99 and prof.get("render_num_jal"):
            stub_va = CAVE + NUMSTUB_CAVE_OFF
            conv = prof["num_converter"]
            row, wid = prof["num_stub_regs"]                  # (visible-row reg, widget reg) at the jal site
            stub = [
                (row << 16) | (2 << 11) | (3 << 6),           # sll  v0,row,3     ; row*8
                (wid << 21) | (2 << 16) | (2 << 11) | 0x21,   # addu v0,wid,v0
                0x24440004,                                   # addiu a0,v0,4     ; a0 = widget+4+row*8
                (row << 16) | (3 << 11) | (4 << 6),           # sll  v1,row,4
                (row << 16) | (1 << 11) | (6 << 6),           # sll  at,row,6
                0x00611821,                                   # addu v1,v1,at     ; row*80
                (wid << 21) | (3 << 16) | (3 << 11) | 0x21,   # addu v1,wid,v1
                0xAC640068,                                   # sw   a0,0x68(v1)  ; element.string_ptr = a0
                0x08000000 | ((conv >> 2) & 0x3FFFFFF),       # j    converter (tail-call, ra intact)
                0x00000000,                                   # nop (delay)
            ]
            for k, wv in enumerate(stub):
                _patchw(stub_va + k * 4, wv)
            _patchw(prof["render_num_jal"], 0x0C000000 | ((stub_va >> 2) & 0x3FFFFFF))
            # the empty-row CLEAR path nulls the number buffer with the old row*6 stride — make it row*8
            # (sll rX,s1,1 ; addu ; sll rX,rX,1  ->  sll rX,s1,3 ; nop ; nop), else the null truncates the
            # neighbour ("220"->"22") and the phantom last row shows a stale number
            c_sll1, c_addu, c_sll2 = prof["render_num_clear"]
            w1 = _getw(c_sll1)
            assert (w1 & 0xFC00003F) == 0 and ((w1 >> 6) & 31) == 1, f"0x{c_sll1:X} not a sll<<1"
            _patchw(c_sll1, (w1 & ~0x7C0) | (3 << 6))     # same regs, shift 1 -> 3
            _patchw(c_addu, 0); _patchw(c_sll2, 0)        # drop the *3 and the second <<1
            log(f"  >99 number fix: renderer jal -> stub @0x{stub_va:X} + empty-row clear restrided")
        elif N > 99:
            log("  ⚠ >99 tracks on this disc profile: 3-digit list numbers will render run-on (fix not derived)")
        # (f) CRC-NEUTRAL: keep the ELF XOR-CRC at the disc's value so PCSX2 keeps Burnout 3's graphics fixes.
        n4 = ssz - (ssz % 4)
        words = array.array("I"); words.frombytes(bytes(buf[eoff:eoff + n4]))   # host is little-endian (x86)
        cur = functools.reduce(operator.xor, words, 0) & 0xFFFFFFFF
        comp = eoff + ee._fo(CAVE) + N * 24 + 0x40                              # free word in the freed cave hole
        struct.pack_into("<I", buf, comp,
                         struct.unpack_from("<I", buf, comp)[0] ^ (cur ^ prof["crc"]))
        log(f"  CRC-neutral: ELF XOR-CRC {cur:08X} -> {prof['crc']:08X} (graphics fixes survive)")

    if progress: progress("Writing ISO...")
    open(out_iso, "wb").write(buf)
    log(f"wrote {out_iso} ({len(buf)} bytes, {N} tracks, {len(custom)} custom)")
    return {"out": out_iso, "custom": len(custom), "files": sorted(files), "size": len(buf), "count": N,
            "expansion": has_exp, "disc": disc, "region": prof["region"]}

if __name__ == "__main__":
    # CLI test (run as a module from the repo root):  python -m core.portable_iso clean.iso out.iso
    #   slot:song.flac[:Title:Artist:Album] ...   (>44 needs CAVE_PNACH env)
    clean, out = sys.argv[1], sys.argv[2]
    slots = [None] * 44
    for spec in sys.argv[3:]:
        parts = spec.split(":")
        idx = int(parts[0]); song = parts[1]
        ti = parts[2] if len(parts) > 2 else os.path.splitext(os.path.basename(song))[0]
        ar = parts[3] if len(parts) > 3 else ""
        al = parts[4] if len(parts) > 4 else ""
        while len(slots) <= idx: slots.append(None)        # grow for +tracks
        slots[idx] = {"song": song, "title": ti, "artist": ar, "album": al}
    build_portable_iso(clean, out, slots, cave_pnach=os.environ.get("CAVE_PNACH"))

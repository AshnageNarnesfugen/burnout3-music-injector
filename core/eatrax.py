"""EA-TRAX helpers shared by the portable ISO builder (core/portable_iso.py): the
digit=track/22 hook constants + ELF segment math, romanization, full-length RWS (.RWS)
building, and GLOBALUS string-table rebuild/overwrite.

(The old HostFS path — build_soundtrack + the [HostFS]/[EATRAX expansion] pnach — was
removed once the portable ISO learned to bake the whole expansion into the disc;
see core/portable_iso.py.)
"""
import os, struct, subprocess, shutil, importlib.util

from core.constants import AUDIO_RESAMPLE_FILTER, LOUDNORM_TARGET
from core.audio import _loudnorm_filter, _loudnorm_measure
from core.psx_adpcm import encode_psx_adpcm_sized, adpcm_slot_duration
from core.rws import parse_rws_tracks

# ---- constants (all verified) ----
SEG_VA, SEG_FO = 0x00100000, 0x100
HOOK_VAS = [0x003FBCD0, 0x003FC38C]                  # the digit block in both Prepare funcs
HOOK = [0x8E0200D8, 0x24010016, 0x0041001B, 0x00001012, 0xAE0200E0,
        0x00024040, 0x3C01004D, 0x2421EA78, 0x00284021]   # digit = track/22 ; &digit[track/22]
DIGITS_VA = 0x004CEA78
COUNT_VA = 0x004A5A24
BASEPTR_VA = 0x004A5A6C
META_VA = 0x004A5600
TRACKS_PER_FILE = 22

# repo root (one level up from core/) — research/romanize.py lives there
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _fo(va): return SEG_FO + (va - SEG_VA)

# ---- romanization (research/romanize.py) ----
# romanize.py ships as a data file, so PyInstaller can't see what it imports: name it here or the
# executables lack it.
import difflib, functools, glob, json, re, shutil, subprocess, unicodedata  # noqa: F401,E402
_rz = None
def _romanizer():
    global _rz
    if _rz is None:
        p = os.path.join(_ROOT, "research", "romanize.py")
        spec = importlib.util.spec_from_file_location("romanize", p)
        _rz = importlib.util.module_from_spec(spec); spec.loader.exec_module(_rz)
    return _rz

def romanize(text):
    return _romanizer().romanize(text) if text else ""

def romanize_song(title, artist="", album="", japanese=False):
    """(title, artist, album) romanized together, so kana in one field settles that the kanji in
    the others are Japanese and not Chinese."""
    return _romanizer().romanize_song(title or "", artist or "", album or "", japanese)

def is_japanese(*texts):
    return _romanizer().is_japanese(*texts)

# ---- RWS helpers ----
_ENTRY, _SW, _OW = 32, 24, 28
def _find_table(hdr, hsize):
    he = 24 + hsize
    for scan in range(24, he - 32, 4):
        cs = struct.unpack_from("<I", hdr, scan)[0]; co = struct.unpack_from("<I", hdr, scan + 4)[0]
        if co == 0 and 500000 < cs < 50000000:
            e0 = scan - _SW
            if e0 < 24: continue
            e1s = struct.unpack_from("<I", hdr, e0 + _ENTRY + _SW)[0]
            e1o = struct.unpack_from("<I", hdr, e0 + _ENTRY + _OW)[0]
            if e1o == cs and 500000 < e1s < 50000000:
                return e0
    raise RuntimeError("RWS track table not found")

def _encode_full(song, tmp, tag, log):
    raw = os.path.join(tmp, f"{tag}.raw")
    loud = _loudnorm_filter(LOUDNORM_TARGET, _loudnorm_measure(song, LOUDNORM_TARGET))
    r = subprocess.run(["ffmpeg", "-y", "-i", song, "-af", f"{loud},{AUDIO_RESAMPLE_FILTER}",
                        "-f", "s16le", "-acodec", "pcm_s16le", "-ar", "32000", "-ac", "2", raw],
                       capture_output=True, text=True)
    if r.returncode != 0 or not os.path.isfile(raw) or os.path.getsize(raw) == 0:
        raise RuntimeError(f"ffmpeg failed for {song}")
    pcm = open(raw, "rb").read()
    n_per_ch = (len(pcm) // 2) // 2
    size = ((n_per_ch + 7167) // 7168) * 8192        # full song, superblock-aligned (no truncation)
    return encode_psx_adpcm_sized(pcm, size), size

def _build_eatrax_file(base, songs_by_local, tmp, log):
    """Return a full-length _eatraxN.rws: base structure, chosen local slots replaced."""
    hsize = struct.unpack_from("<I", base, 16)[0]
    tracks, _, _ = parse_rws_tracks(base)
    n = len(tracks)
    hdr = bytearray(base[:24 + hsize])
    ft = _find_table(hdr, hsize)
    audio = []
    for i in range(n):
        if i in songs_by_local:
            a, sz = _encode_full(songs_by_local[i], tmp, f"t{i}", log)
            log(f"    local {i}: {os.path.basename(songs_by_local[i])} -> {sz//1024}KB (~{adpcm_slot_duration(sz):.0f}s, full)")
            audio.append(a)
        else:
            off, sz = tracks[i]; audio.append(base[off:off + sz])
    cum = 0
    for i in range(n):
        eo = ft + i * _ENTRY
        struct.pack_into("<I", hdr, eo + _SW, len(audio[i]))
        struct.pack_into("<I", hdr, eo + _OW, cum); cum += len(audio[i])
    struct.pack_into("<I", hdr, 4, hsize + 12 + 12 + cum)
    out = bytearray(hdr) + struct.pack("<III", 0x080F, cum, 0x1C020009)
    for a in audio:
        out += a
    return bytes(out)

# ---- GLOBALUS string-table extension ----
def _rebuild_globalus(path, new_strings, log):
    """Extend the pointer table IN PLACE (the strings that its growth would clobber are moved to
    appended copies and their entries repointed); header count is bumped, table offset unchanged.

    Why in place: the SLES-52584 engine reads the pointer table at its ORIGINAL position and
    ignores the header's table offset (relocating the table showed mid-string garbage for every
    new id in-game), while NTSC/SLES-52585 follow the header. Growing the table where it already
    lives (with the header still pointing at it) satisfies both. Idempotent: rebuilds from a
    pristine backup each call. Returns the first new string id."""
    backup = path + ".orig"
    if not os.path.exists(backup):
        shutil.copy2(path, backup)
    g = bytearray(open(backup, "rb").read())          # always start from pristine
    count = struct.unpack_from("<I", g, 8)[0]
    tbl = struct.unpack_from("<I", g, 0xC)[0]
    tbl_end = tbl + count * 4
    zone_end = tbl_end + len(new_strings) * 4         # the table's new footprint
    def str_end(o):                                    # end of the UTF-16 string at o (incl. terminator)
        e = o
        while e < len(g) - 1 and not (g[e] == 0 and g[e + 1] == 0):
            e += 2
        return e + 2
    append = bytearray()
    if len(g) % 2:                                     # keep UTF-16 alignment for appended strings
        append += b"\x00"
    # 1) move every string whose data starts inside the new table footprint; repoint ALL entries
    #    sharing that offset (strings can be aliased by several ids)
    offs = [struct.unpack_from("<I", g, tbl + i * 4)[0] for i in range(count)]
    moved = {}                                         # old offset -> new offset
    for o in sorted({o for o in offs if tbl_end <= o < zone_end}):
        moved[o] = len(g) + len(append)
        append += g[o:str_end(o)]
    for i, o in enumerate(offs):
        if o in moved:
            struct.pack_into("<I", g, tbl + i * 4, moved[o])
    # 2) new table entries right after the old table, pointing at the appended new strings
    for j, s in enumerate(new_strings):
        struct.pack_into("<I", g, tbl_end + j * 4, len(g) + len(append))
        append += s.encode("utf-16-le") + b"\x00\x00"
    # 3) header: bump count; table offset stays where every engine already looks
    total = count + len(new_strings)
    struct.pack_into("<I", g, 8, total)
    out = bytes(g) + bytes(append)
    open(path, "wb").write(out)
    log(f"  globalus extended in place: +{len(new_strings)} ids ({count}..{total-1}), "
        f"{len(moved)} early strings moved, {len(out)} bytes")
    return count

def globalus_overwrite(g_bytes, overrides, log=print):
    """Return new globalus bytes that REPLACE the text of specific existing string ids (overrides =
    {string_id: text}), keeping the count unchanged. Appends each new string at the end and repoints
    only that id's table entry. Lets the portable ISO rename tracks WITHOUT editing the ELF metadata,
    so the game CRC stays BEBF8793 and PCSX2's per-game graphics fixes still apply."""
    g = bytearray(g_bytes)
    count = struct.unpack_from("<I", g, 8)[0]
    tbl = struct.unpack_from("<I", g, 0xC)[0]
    add = bytearray(); base = len(g)
    for i, t in overrides.items():
        if not (0 <= i < count):
            continue
        struct.pack_into("<I", g, tbl + i * 4, base + len(add))   # repoint id -> appended string
        add += t.encode("utf-16-le") + b"\x00\x00"
    log(f"  globalus: overwrote {len(overrides)} string id(s) in place (count {count} unchanged, ELF untouched)")
    return bytes(g) + bytes(add)

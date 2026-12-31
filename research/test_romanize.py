#!/usr/bin/env python3
"""python3 research/test_romanize.py — needs pykakasi and uconv."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import romanize as r

JA = "凛として時雨"
CASES = [
    # (title, artist, album) -> title
    (("鮮やかな殺人", JA, "#4"), "Azayaka na Satsujin"), (("テレキャスターの真実", JA, "#4"), "Telecaster no Shinjitsu"),
    (("ターボチャージャーON", JA, ""), "Turbocharger ON"), (("CRAZY感情STYLE", JA, ""), "CRAZY Kanjou STYLE"),
    (("傍観", JA, ""), "Boukan"), (("傍観", "Ling tosite sigure", ""), "Boukan"),
    (("TK in the 夕景", JA, ""), "TK in the Yuukei"), (("感覚UFO", "", ""), "Kankaku UFO"),
    (("秋の気配のアルペジオ", JA, ""), "Aki no Kehai no Arpeggio"),
    (("ラストダンスレボリューション", JA, ""), "Last Dance Revolution"), (("シークレットＧ", JA, ""), "Secret G"),
    (("1/fの感触", JA, ""), "1/f no Kanshoku"), (("at 赤坂BLITZ (Live)", JA, ""), "at Akasaka BLITZ (Live)"),
    # both spellings in the tag: keep one, but never lose real information
    (("誰我為 - Tagatame", JA, ""), "Tagatame"), (("Namida no Tabiji (涙の旅路)", JA, ""), "Namida no Tabiji"),
    (("傍観 - Live", JA, ""), "Boukan - Live"), (("夕景 (Remix)", JA, ""), "Yuukei (Remix)"),
    # not Japanese: as before
    (("七里香", "周杰倫", "七里香"), "qi li xiang"), (("浅秘楼", "", ""), "qian mi lou"),
    (("봄날", "방탄소년단", ""), "bomnal"), (("Группа крови", "Кино", ""), "Gruppa krovi"),
    (("Café", "Beyoncé", ""), "Cafe"), (("  odd  ASCII", "", ""), "odd ASCII"), (("", "", ""), ""),
]
bad = 0
for song, want in CASES:
    got = r.romanize_song(*song)[0]
    if got != want or not got.isascii():
        bad += 1; print(f"FAIL {song} -> {got!r}, expected {want!r}")
for got, want in ((r.romanize_song("x", "TK from " + JA)[1], "TK from Ling tosite sigure"),
                  (r.romanize_song("片恋", "X", japanese=True)[0][:2] != "pi", True),
                  (r.romanize("夕景"), "xi jing"), (r.romanize("夕景", lang="ja"), "Yuukei"), (r.romanize("傍観"), "Boukan"),
                  (r.romanize_song("x", "TK from Ling Tosite Sigure")[1], "TK from Ling tosite sigure")):
    if got != want: bad += 1; print(f"FAIL {got!r}, expected {want!r}")
print(f"{len(CASES) + 6 - bad} ok, {bad} failed"); sys.exit(bool(bad))

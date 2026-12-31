#!/usr/bin/env python3
"""
Romanize foreign text (any script) to plain ASCII — for the Burnout 3 EA TRAX
display, whose NTSC-U font only has Latin/ASCII glyphs.

Engines (best available is used automatically):
  - pykakasi   : proper Hepburn for Japanese (kanji+kana). Optional: `pip install pykakasi`.
  - ICU/uconv  : any script -> Latin -> ASCII (Japanese kana, Chinese pinyin, Korean,
                 Cyrillic, Greek, Arabic, ...). Zero-install (Arch `icu` package).

Kanji alone don't say whether a text is Japanese or Chinese (傍観 is "Boukan" or "bang guan"),
so the language is decided from ALL the song's fields: see romanize_song(). Loanwords, official
spellings and readings the engine gets wrong live in romanize_words.json, next to this file.

Usage:
  romanize.py "鮮やかな殺人"            -> Azayaka na Satsujin
  romanize.py --ja "傍観"               -> Boukan
  romanize.py "周杰倫"                  -> zhou jie lun
  echo "방탄소년단" | romanize.py       -> bangtansonyeondan
"""
import difflib, functools, json, os, re, shutil, subprocess, sys, unicodedata

_HAS_UCONV = shutil.which("uconv") is not None

_KANA = "\u3041-\u3096\u309d\u309e\u30a1-\u30fa\u30fc-\u30fe"
_HAN = "\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\u3005-\u3007"
_JA_RUN = re.compile(f"[{_KANA}{_HAN}]+")
_KATAKANA_RUN = re.compile("[\u30a1-\u30fa\u30fc]+")
_PARTICLES = {"no", "na", "ni", "wo", "o", "wa", "ga", "to", "de", "mo", "he", "e", "ka", "ya", "yo",
              "kara", "made", "yori", "te"}


def _icu(text: str) -> str:
    if not _HAS_UCONV:
        # last-resort: drop non-ASCII
        return text.encode("ascii", "ignore").decode()
    r = subprocess.run(["uconv", "-f", "utf-8", "-t", "utf-8", "-x", "Any-Latin; Latin-ASCII"],
                       input=text, capture_output=True, text=True, encoding="utf-8")
    return r.stdout if r.returncode == 0 else text

def _ensure_pykakasi_path():
    """pykakasi lives in an isolated venv (Arch blocks system pip). Add it to sys.path."""
    import glob
    venv = os.path.expanduser("~/.local/share/burnout-romanize-venv")
    for sp in glob.glob(os.path.join(venv, "lib", "python*", "site-packages")):
        if sp not in sys.path:
            sys.path.append(sp)

@functools.lru_cache(maxsize=None)
def _kakasi():
    for attempt in range(2):
        try:
            import pykakasi
            return pykakasi.kakasi()
        except Exception:
            if attempt == 0:
                _ensure_pykakasi_path()
    return None

@functools.lru_cache(maxsize=None)
def _words():
    """(phrases, katakana) from romanize_words.json; a missing or broken file is not fatal."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "romanize_words.json")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return dict(data.get("phrases", {})), dict(data.get("katakana", {}))
    except (OSError, ValueError, AttributeError) as e:
        sys.stderr.write(f"[romanize] {path}: {e}\n")
        return {}, {}

def _in_charset(char: str, *charsets) -> bool:
    for charset in charsets:
        try:
            char.encode(charset)
            return True
        except UnicodeEncodeError:
            pass
    return False

def _only_japanese(char: str) -> bool:
    """Kanji forms only Japanese uses (覚, 気, 桜): in its standard charset but in neither Chinese one."""
    return _in_charset(char, "shift_jis") and not _in_charset(char, "gb2312", "big5")

def is_japanese(*texts) -> bool:
    """True if any of the texts shows it is Japanese: kana, a Japanese-only kanji form, or a
    known Japanese name (in either spelling) from the word list."""
    whole = unicodedata.normalize("NFKC", " ".join(t for t in texts if t))
    if re.search(f"[{_KANA}]", whole) or any(_only_japanese(c) for c in re.findall(f"[{_HAN}]", whole)):
        return True
    low = whole.lower()
    return any(k in whole or (" " in v and v.lower() in low) for k, v in _words()[0].items())

def _split_loanwords(run: str):
    """A katakana run as loanwords ("ラストダンス" -> "Last Dance"), or None if any part is unknown."""
    table = _words()[1]
    best = {0: []}                                     # position -> fewest words that reach it
    for i in range(len(run)):
        if i not in best:
            continue
        for word, latin in table.items():
            if run.startswith(word, i):
                j = i + len(word)
                if j not in best or len(best[i]) + 1 < len(best[j]):
                    best[j] = best[i] + [latin]
    return " ".join(best[len(run)]) if best.get(len(run)) else None

def _cap(word: str) -> str:
    return word if word in _PARTICLES else word[:1].upper() + word[1:]

def _japanese_run(run: str) -> str:
    """Hepburn for a run of kana/kanji, with title-style capitals (particles stay lowercase)."""
    out = []
    pos = 0
    for m in _KATAKANA_RUN.finditer(run):              # loanwords first: the engine can't know them
        latin = _split_loanwords(m.group())
        if latin:
            out += [_hepburn(run[pos:m.start()]), latin]
            pos = m.end()
    out.append(_hepburn(run[pos:]))
    return " ".join(p for p in out if p)

def _hepburn(text: str) -> str:
    if not text:
        return ""
    engine = _kakasi()
    if engine is None:
        return _icu(text)
    return " ".join(_cap(seg["hepburn"].strip()) for seg in engine.convert(text) if seg["hepburn"].strip())

def _japanese(text: str) -> str:
    """Romanize the Japanese parts of a mixed text; everything else is left for ICU."""
    phrases = _words()[0]
    pattern = "|".join(re.escape(k) for k in sorted(phrases, key=len, reverse=True))
    out = []
    for piece in (re.split(f"({pattern})", text) if pattern else [text]):
        if piece in phrases:
            out.append(f" {phrases[piece]} ")
        else:
            out.append(_JA_RUN.sub(lambda m: f" {_japanese_run(m.group())} ", piece))
    result = re.sub(r"\s+", " ", "".join(out)).strip()
    return result[:1].upper() + result[1:] if _JA_RUN.match(text) else result

def _alike(a: str, b: str) -> bool:
    a, b = (re.sub(r"[^a-z0-9]", "", s.lower()) for s in (a, b))
    return bool(a and b) and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.55

def _drop_duplicate(text: str, ja: bool) -> str:
    """Tags often carry both spellings: "誰我為 - Tagatame", "Namida no Tabiji (涙の旅路)".
    Keep the Latin one, but only if it really is the same title ("傍観 - Live" stays whole)."""
    foreign = lambda s: any(c.isalpha() and ord(c) > 0x24f for c in s)
    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", text)
    if m and not foreign(m[1]) and foreign(m[2]) and _alike(m[1], _convert(m[2], ja)):
        return m[1]
    for m in re.finditer(r"\s+-\s+", text):
        left, right = text[:m.start()], text[m.end():]
        if foreign(left) and right and not foreign(right) and _alike(_convert(left, ja), right):
            return right
    return text

def _convert(text: str, ja: bool) -> str:
    if ja:
        text = _japanese(text)
    return text if text.isascii() else _icu(text)

def romanize(text: str, title_case: bool = False, lang: str = None) -> str:
    """Return an ASCII romanization. Already-ASCII text is returned unchanged.
    lang='ja' forces Japanese readings; by default they are used only if the text itself proves
    to be Japanese. Everything else goes through ICU (Chinese pinyin, Korean, Cyrillic, ...).
    To romanize a song prefer romanize_song(), which can tell from its other fields."""
    if not text or text.isascii():
        out = text or ""
    else:
        text = unicodedata.normalize("NFKC", text)     # full-width letters, half-width kana
        text = text.replace("\u30fb", " ")               # the middle dot separates words
        ja = lang == "ja" or (lang is None and is_japanese(text))
        out = _convert(_drop_duplicate(text, ja), ja)
    out = re.sub(r"\s+", " ", out).strip()
    if not (text or "").isascii():
        out = re.sub(r"([(\[]) +", r"\1", re.sub(r" +([)\],.!?:;])", r"\1", out))
    out = out.encode("ascii", "ignore").decode()       # guarantee pure ASCII
    return out.title() if title_case else out

def romanize_song(title: str, artist: str = "", album: str = "", japanese: bool = False):
    """(title, artist, album) romanized with one shared language decision: kana in any of the
    fields makes the kanji of all of them Japanese. `japanese` adds what the caller already knows
    (e.g. another song by the same artist is Japanese)."""
    lang = "ja" if japanese or is_japanese(title, artist, album) else "other"
    title, artist, album = (romanize(t, lang=lang) for t in (title, artist, album))
    for name in _words()[0].values():                  # one spelling per artist, whatever the tag's capitals
        if " " in name:
            artist = re.sub(rf"\b{re.escape(name)}\b", lambda m: name, artist, flags=re.I)
    return title, artist, album

def engine() -> str:
    if _kakasi():
        return "pykakasi + ICU"
    return "ICU/uconv" if _HAS_UCONV else "ascii-strip (no uconv!)"

if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a not in ("--title", "--ja")]
    text = " ".join(args) if args else sys.stdin.read()
    sys.stderr.write(f"[engine: {engine()}]\n")
    print(romanize(text, title_case="--title" in sys.argv, lang="ja" if "--ja" in sys.argv else None))

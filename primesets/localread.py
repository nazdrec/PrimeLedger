"""Reading the inventory tiles with the program itself: no AI service, nothing leaves the computer.

What it reads is one screen, «Инвентарь → Продать»: a grid of tiles, under every picture a caption
in the game's own font, in the corner a tick in a circle with a number after it.  How:

  1. continuity.grid finds where the tiles stand;
  2. a caption is cleaned by the colour of its letters (found on the screenshot itself) and cut
     into its lines;
  3. the lines are read by a letter recogniser:
     - the one packed into the program (ppocr.py: the PaddleOCR text-line model, for the Russian
       client) reads every line on its own, with only the letters the catalogue's names use;
     - the one that is a part of Windows (winocr.py) gets the lines laid out on a plain white
       page -- it reads the other game languages, and for the Russian client it is the second
       opinion on the captions the packed one left in doubt;
  4. every word that came back is pulled to the nearest word of the catalogue, and only an exact
     catalogue name is accepted -- a letter recogniser returns letters, not a caption that is
     "usually right as a whole", so no word is guessed from the others;
  5. the number in the corner is found by its shape (the circle with the tick, the digits after
     it) and every digit is compared with the ten digit shapes (digitshapes.py).

Whatever was not read cleanly is not guessed: the tile goes to the review step with a `doubt`
mark, where the user sees it next to its picture.  The worst mistake a recogniser makes on clean
pictures is silence -- a whole word dropped, «Чертёж:» at the start of a caption above all -- so
after the reading every line is checked: is all its ink covered by the words that came back?

Measured on real screenshots of the Russian client (the author's twelve batches at 2560x1440 and a
friend's screenshots at 1920x1080, copies at other sizes): see the tests and the project notes.
Other interface themes and game languages go through the same steps but were not measured on real
screenshots: more tiles may ask for a look.
"""
from __future__ import annotations

import difflib
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from . import continuity, digitshapes, ppocr, settings, shots, winocr
from .i18n import tr
from .matching import BLUEPRINT_TOKENS, PRIME_TOKENS, Matcher, normalize
from .providers import ProviderError

log = logging.getLogger("primesets")

ID = "local"
FATAL = ("no_ocr", "no_language", "no_pillow", "unsupported")      # no point in trying the next screenshot
LANGS = ("ru", "en", "de", "fr", "pl")      # scripts the word matching was written for (Chinese has no spaces between words)

CAPTION_TOP = 0.58          # a caption never climbs higher than this share of the tile
LINE_PITCH = 0.113          # the lines of a caption stand this share of the tile apart
DESCENDER = 0.04            # the tails of «р», «у», «д» hang no further than this share of the tile below their line
BASE_PITCH = 0.1095         # from the baseline of one line of a caption to the next (0.108-0.111 at 1440 and at 1080 lines)
PITCH_SLACK = 0.012
MAX_LINES = 4
INK_DIST = 40               # how far from the letter colour a pixel may be and still be ink (at 256-pixel tiles)
PAGE_TILE = 512             # on the page a caption is as large as if its tile were this many pixels wide
PAGE_MARGIN = 60
ROW_GAP = 46
# Rows that all start at one left edge make the recogniser drop a short first word now and then;
# with the rows starting at different places it does not.
INDENTS = (0, 170, 60, 230, 110, 290, 30, 200)
PAGE_MAX_HEIGHT = 8000      # the recogniser takes pictures up to 10000 pixels a side
WORD_PAD = 6                # a word covers the ink this far beyond its box
UNREAD = 40                 # this many columns of a row's ink covered by no word: something was not read
# A caption that was not read cleanly is read again in another way.  The recogniser's slips -- a
# dropped word, a split one -- depend on how the page is laid out and on the size of the letters:
# what it drops from a caption drawn as one row it reads when the lines stand one under another as
# on the tile, and the other way round.  (how the caption is drawn, how much larger than the first time)
ATTEMPTS = (("row", 1.0), ("block", 1.0), ("row", 1.25), ("block", 1.3), ("row", 0.85))
# The packed recogniser reads every line of a caption on its own; a line it did not read cleanly is
# read again drawn at another size (how much larger than the first time).
LINE_ATTEMPTS = (1.0, 1.25, 1.3, 0.85)
# It reads small letters well but now and then runs two words together («ЛавосПрайм»): every word of
# a caption starts with a capital letter, so a capital after a small letter starts a new word.
GLUED = re.compile(r"(?<=[a-zа-яёß-ÿ])(?=[A-ZА-ЯЁÀ-Þ])")
# Who reads, for measuring (the program never sets it): "paddle" -- only the packed recogniser,
# "windows" -- only the one of Windows; unset -- the packed one, with Windows as the second opinion.
ENGINE_ENV = "PRIMESETS_OCR"


def _engine_mode() -> str:
    return (os.environ.get(ENGINE_ENV) or "").strip().lower()
ROW_WHOLE = 0.93            # a row is whole when this share of the tile's height is visible
CUT_ROW_MIN = 0.50          # the top row cut by the edge of the list is read when at least this much of it is seen
# A place of the grid with no tile in it (after the last part of the list) is smooth: the brightness of
# its middle varies by 2-3 units, of the plainest real tile by 14 (measured on 1800 tiles).
EMPTY_PLACE = 8.0

SNAP = 0.72                 # a word this close to a catalogue word is that word...
SNAP_LEAD = 0.07            # ...if no other catalogue word is nearly as close
MERGED = 0.84               # two or three pieces glued together must be closer than that
SURE = 0.80                 # a name with a word pulled from further away than this is shown to the user
MAX_RANK = 40
# Every line of a caption stands in the middle of its tile.  The words read on a line of the friend's 1920x1080
# screenshots stood within 0.027 of the tile from it (1426 lines); a lost «Чертёж:» would move them 0.13 off,
# a lost word of three letters about 0.09.  Ink beside words that stand in the middle is the item's picture.
CENTRE_SLACK = 0.035
SIDE_INK = 0.03             # less ink than this share of the tile beside a line is a speck, not a lost word

RING_WIDTH = (0.085, 0.14)  # the circle with the tick, as a share of the tile
RING_SHAPE = (0.85, 1.18)   # its width to its height
RING_ZONE = (0.27, 0.18)    # the circle never reaches further right and further down than this share of the tile
CORNER_AGAIN = (1.5, 2.0)   # a corner whose badge was not understood is looked at again with the colour net this much wider
# The circle is a ring: its ink covers 0.27-0.32 of its box (at 1440 and at 1080 lines); the small figure of a
# built part, whose pieces run together on a small screen, is solid: 0.42-0.46.
SOLID = 0.37
DIGIT_FAR = 0.16            # a digit further from its shape than this is not trusted...
DIGIT_LEAD = 0.02           # ...nor one that is nearly as close to another shape
# (2675 digits of real screenshots: the furthest right one was 0.14 from its shape, the smallest lead was 0.025)

# The Russian recogniser sometimes answers in Latin letters that look like the Cyrillic ones («XaDDOV» for «Харроу»).
LOOKALIKE = str.maketrans("abcdehkmnoprtuvxy306", "авсренкмпоргтиухузоб")
BLUEPRINT_SHOWN = {"чертеж": "Чертёж"}      # the game's own spelling of the word where the market spells it differently

_status_lock = threading.Lock()
_status_cache: Dict[str, Any] = {"at": 0.0, "key": None, "value": None}
STATUS_TTL = 30.0


class LocalError(ProviderError):
    """Why the built-in reading cannot be used or could not read a picture.

    no_ocr | no_language | no_pillow | unsupported   -- cannot be used on this computer / for this game language
    not_grid | no_captions | failed    -- this picture could not be read
    """


# --------------------------------------------------------------------------- can it be used here?
def status(force: bool = False) -> Dict[str, Any]:
    """The built-in reading in the shape of a connection's status (see providers.Provider.status)."""
    lang = settings.game_language()
    with _status_lock:
        fresh = time.monotonic() - _status_cache["at"] < STATUS_TTL
        if not force and fresh and _status_cache["key"] == lang and _status_cache["value"] is not None:
            return dict(_status_cache["value"])
    st: Dict[str, Any] = {"id": ID, "kind": "local", "ready": False, "reason": "", "error": "", "model": "",
                          "models": [], "pillow": shots.have_pillow(), "language": lang, "installed": [], "tag": "",
                          "engine": "", "packed": False}
    mode = _engine_mode()
    if not st["pillow"]:
        st["reason"] = "no_pillow"
    elif lang not in LANGS:
        st["reason"] = "unsupported"
    else:
        st["packed"] = mode != "windows" and ppocr.available(lang)
        if winocr.WINDOWS and mode != "paddle":
            st["installed"] = winocr.languages()
            st["tag"] = winocr.pick(lang, st["installed"]) or "" if st["installed"] else ""
        if st["packed"]:
            st["ready"], st["engine"] = True, "paddle"
        elif st["tag"]:
            st["ready"], st["engine"] = True, "windows"
        elif not st["installed"]:
            st["reason"] = "no_ocr"
        else:
            st["reason"] = "no_language"
    with _status_lock:
        _status_cache.update({"at": time.monotonic(), "key": lang, "value": dict(st)})
    return st


def chosen() -> str:
    """Who reads the prime parts: "local" (this module) or "ai" (the connection chosen in the settings).

    The user's choice from the settings; while nothing is chosen -- this module wherever it can work.
    """
    want = settings.parts_reader()
    if want in ("local", "ai"):
        return want
    return "local" if status()["ready"] else "ai"


def not_ready(st: Dict[str, Any]) -> LocalError:
    reason = st.get("reason") or "failed"
    text = {
        "no_ocr": tr("Встроенное чтение работает через распознавание текста Windows, а на этом компьютере его нет. "
                     "Выберите в настройках чтение через подключение ИИ."),
        "no_pillow": tr("Для встроенного чтения нужна библиотека Pillow: выполните «pip install Pillow» "
                        "или пользуйтесь готовым exe."),
        "no_language": tr("В Windows не установлено распознавание текста для языка игры. Добавьте этот язык в "
                          "«Параметры → Время и язык → Язык и регион» либо выберите в настройках чтение через подключение ИИ."),
        "unsupported": tr("Встроенное чтение не понимает китайский клиент игры: в подписях нет пробелов между словами. "
                          "Выберите в настройках чтение через подключение ИИ."),
    }.get(reason) or st.get("error") or tr("Встроенное чтение сейчас недоступно")
    return LocalError(text, reason)


# --------------------------------------------------------------------------- from a caption to a catalogue part
class Captions:
    """What the recogniser printed -> a part of the catalogue, by rules stricter than matching.Matcher."""

    def __init__(self, catalog: Dict[str, Any]):
        self.matcher = Matcher(catalog)
        words = set(BLUEPRINT_TOKENS)
        for key in self.matcher._exact:
            words.update(key.split())
        for key in self.matcher._set_exact:
            words.update(key.split())
        self.words = sorted(words)
        self.known = set(words)
        self.cyrillic = any("а" <= w[:1] <= "я" for w in words)
        self.prime = next((w for w in ("прайм", "prime") if w in words), "prime")
        self.titles = {slug: st.get("title_game") or st.get("title") or "" for slug, st in catalog["sets"].items()}
        self._memo: Dict[str, Tuple[Optional[str], float]] = {}
        self._lock = threading.Lock()
        self._lines: Dict[str, Any] = {}

    def alphabet(self) -> Set[str]:
        """The letters the names of the catalogue are written with (both cases), the digits and the signs of a caption.

        A Russian client writes its captions in Russian letters only: Latin ones are left out, so that the
        packed recogniser never answers with a Latin twin of a Russian letter.
        """
        seen: Set[str] = set()
        for part in self.matcher.parts.values():
            seen.update(part.get("game") or part.get("name") or "")
        for title in self.titles.values():
            seen.update(title)
        letters = {ch for ch in seen if ch.isalpha()}
        if self.cyrillic:
            letters = {ch for ch in letters if not ("a" <= ch.lower() <= "z")}
        return {c for ch in letters for c in (ch.lower(), ch.upper())} | set("0123456789:-[]()&.,'")

    def line_reader(self, lang: str) -> Any:
        """The packed recogniser for this catalogue (made once): ppocr.Reader."""
        with self._lock:
            if lang not in self._lines:
                self._lines[lang] = ppocr.Reader(lang, self.alphabet())
            return self._lines[lang]

    def snap(self, token: str) -> Tuple[Optional[str], float]:
        """The catalogue word this token stands for and how close it is; (None, best) when unsure."""
        with self._lock:
            if token in self._memo:
                return self._memo[token]
        if token in self.known:
            out: Tuple[Optional[str], float] = (token, 1.0)
        else:
            sm = difflib.SequenceMatcher(autojunk=False)
            sm.set_seq2(token)
            scored = []
            for word in self.words:
                sm.set_seq1(word)
                if sm.real_quick_ratio() < 0.6 or sm.quick_ratio() < 0.6:
                    continue
                scored.append((sm.ratio(), word))
            scored.sort(reverse=True)
            if scored and scored[0][0] >= SNAP and (len(scored) == 1 or scored[0][0] - scored[1][0] >= SNAP_LEAD):
                out = (scored[0][1], scored[0][0])
            else:
                out = (None, scored[0][0] if scored else 0.0)
        with self._lock:
            self._memo[token] = out
        return out

    def is_word(self, token: str) -> bool:
        """Does a token the recogniser printed hold a word of the catalogue (and is not a scrap of the picture)?"""
        return any(self.snap(piece)[0] for piece in normalize(token).split())

    def is_blueprint(self, token: str) -> bool:
        """Does a token the recogniser printed start with the word «blueprint»?"""
        pieces = normalize(token).split()
        return bool(pieces) and self.snap(pieces[0])[0] in BLUEPRINT_TOKENS

    def caption(self, slug: str, blueprint: bool, lead: bool) -> str:
        """The caption of a part that was read for sure, spelled as the catalogue spells its words.

        The recogniser's own letters («Чептеж Акцельтра Прайм. ствол») are an intermediate result: once
        every word is known, the list of what was read shows the words themselves.  The word «blueprint»
        stands where it was read: before the name (the Russian client) or after it (the English one).
        """
        part = self.matcher.parts.get(slug) or {}
        full = part.get("game") or part.get("name") or ""
        words = full.replace("(", " ").replace(")", " ").split()
        base = " ".join(w for w in words if normalize(w) not in BLUEPRINT_TOKENS).strip(" :-")
        if not base:
            return full
        if not blueprint:
            return base
        word = next((w.strip(":") for w in words if normalize(w) in BLUEPRINT_TOKENS), "")
        if not word:
            return full
        word = BLUEPRINT_SHOWN.get(normalize(word), word)
        return f"{word}: {base}" if lead else f"{base} {word}"

    def read(self, caption: str) -> Dict[str, Any]:
        """-> {"kind", "slug", "blueprint", "lead", "rank", "weakest", "leftovers", "sure"}

        `lead`: the word «blueprint» came first.

        kind: "part"    -- a part of the catalogue (sure=False: the name fits, but not cleanly);
              "item"    -- a whole built item with its rank («Фрагор Прайм [30]»); `slug` is its set;
              "unknown" -- words of the catalogue that make no name of it;
              "other"   -- nothing of the catalogue: not a prime part.
        """
        tokens = normalize(caption).split()
        rank: Optional[int] = None
        if len(tokens) >= 2 and tokens[-1].isdigit() and len(tokens[-1]) <= 2 and int(tokens[-1]) <= MAX_RANK:
            rank = int(tokens[-1])                      # «… [30]»: decided below whether it really is a rank
            tokens = tokens[:-1]
        if self.cyrillic:
            tokens = [tok if self.snap(tok)[0] else tok.translate(LOOKALIKE) for tok in tokens]
        words: List[str] = []
        weakest = 1.0
        leftovers: List[str] = []
        i = 0
        while i < len(tokens):
            best: Optional[Tuple[str, float, int]] = None
            word, score = self.snap(tokens[i])
            if word and score == 1.0:
                best = (word, score, 1)
            else:
                for span in (3, 2):                     # «Г лефа», «Сари н а»: the pieces of one word
                    if i + span <= len(tokens):
                        joined = "".join(tokens[i:i + span])
                        glued, gscore = self.snap(joined)
                        # The pieces of one word make that word, not a longer one: «ч еж валькирия» is not
                        # «валькирия» -- it is a misread word in front of it (there «Чертёж» was lost).
                        if (glued and gscore >= MERGED and abs(len(joined) - len(glued)) <= 1
                                and (best is None or gscore > best[1])):
                            best = (glued, gscore, span)
                if best is None and word:
                    best = (word, score, 1)
            if best is None:
                leftovers.append(tokens[i])
                i += 1
                continue
            words.append(best[0])
            weakest = min(weakest, best[1])
            i += best[2]
        # Every name of the catalogue holds the word «Прайм».  A caption without it and with exactly one
        # word that fitted nothing has that word misread: nothing else can stand there.
        guessed_prime = False
        if words and not (set(words) & PRIME_TOKENS) and len(leftovers) == 1:
            place = tokens.index(leftovers[0])
            before = sum(1 for tok in tokens[:place] if tok not in leftovers)
            words.insert(min(before, len(words)), self.prime)
            leftovers = []
            guessed_prime = True
        blueprint = any(w in BLUEPRINT_TOKENS for w in words)
        key = " ".join(w for w in words if w not in BLUEPRINT_TOKENS)
        junk = [tok for tok in leftovers if sum(ch.isalnum() for ch in tok) >= 2]
        clean = not junk and weakest >= SURE and not guessed_prime
        out: Dict[str, Any] = {"kind": "other", "slug": None, "blueprint": blueprint, "rank": None, "weakest": weakest,
                               "lead": bool(words) and words[0] in BLUEPRINT_TOKENS, "leftovers": leftovers, "sure": False}
        if rank is not None and not blueprint and key in self.matcher._set_exact:
            out.update({"kind": "item", "slug": self.matcher._set_exact[key], "rank": rank, "sure": clean})
            return out
        if rank is not None:
            junk.append(str(rank))                      # a number at the end of a part's caption: not read cleanly
            clean = False
        slug = self.matcher._exact.get(key) or self.matcher._bag.get(" ".join(sorted(key.split()))) if key else None
        if slug:
            out.update({"kind": "part", "slug": slug, "sure": clean})
        elif any(w not in BLUEPRINT_TOKENS for w in words):
            out["kind"] = "unknown"
        return out


# --------------------------------------------------------------------------- the picture: ink, lines, rows
def _text_colour(im: Any, grid: Dict[str, Any]) -> Tuple[int, int, int]:
    """The colour of the captions, found on the screenshot itself (interface themes differ).

    The last line of every caption stands on the floor of its tile, so the lowest strip of a tile
    holds the plate of the tile and letters, and little else.  The colour most of its pixels have is
    the plate; of the pixels that differ from it most, the colour most of them share is the letters.
    (On a large screen that is the plain colour of a letter's stroke; on a small one a stroke is
    thinner than a pixel and never reaches it -- then it is the nearest the letters come to it.)
    """
    cols, rows = grid["cols"], grid["rows"]
    tile = cols[0][1] - cols[0][0]
    coarse = [v & 0xF8 for v in range(256)] * 3
    seen: Dict[Tuple[int, int, int], int] = {}
    for (y0, y1) in rows:
        if y1 - y0 < 0.3 * tile:
            continue
        for (x0, x1) in cols:
            strip = im.crop((x0, max(y0, y1 - round(0.15 * tile)), x1, y1)).point(coarse)
            for count, colour in strip.getcolors(strip.size[0] * strip.size[1]) or []:
                seen[colour] = seen.get(colour, 0) + count
    if not seen:
        return (188, 172, 116)
    plate = max(seen, key=lambda c: seen[c])

    def apart(colour: Tuple[int, int, int]) -> int:
        return max(abs(a - b) for a, b in zip(colour, plate))

    marked = sorted(((apart(c), n, c) for c, n in seen.items() if apart(c) >= 48), reverse=True)
    if not marked:
        return (188, 172, 116)
    quota = 0.3 * sum(n for _d, n, _c in marked)
    far: Dict[Tuple[int, int, int], int] = {}
    for _d, n, colour in marked:
        far[colour] = n
        quota -= n
        if quota <= 0:
            break

    def weight(colour: Tuple[int, int, int]) -> float:
        near = 0
        for i in range(3):
            for step in (-8, 8):
                other = list(colour)
                other[i] += step
                near += far.get(tuple(other), 0)
        return far[colour] + 0.5 * near

    best = max(far, key=weight)
    return (best[0] + 4, best[1] + 4, best[2] + 4)


def _ink_dist(tile: int) -> int:
    """Thin letters of a small screen never reach their full colour: the smaller the tile, the wider the net."""
    if tile >= 256:
        return INK_DIST
    return min(110, round(INK_DIST * (256 / max(1, tile)) ** 1.5))


def _ink(piece: Any, colour: Tuple[int, int, int], dist: int) -> Any:
    """Letters dark on white: 0 where a pixel has the letter colour, 255 from `dist` away from it."""
    from PIL import Image, ImageChops
    diff = None
    for channel, value in zip(piece.split(), colour):
        d = ImageChops.difference(channel, Image.new("L", piece.size, value))
        diff = d if diff is None else ImageChops.lighter(diff, d)
    return diff.point([min(255, v * 255 // dist) for v in range(256)])


_HARD = [255 if v < 128 else 0 for v in range(256)]


def _profile(mask: Any, across: bool) -> List[int]:
    """How many ink pixels every row (across=False) or every column (across=True) of the mask holds."""
    from PIL import Image
    w, h = mask.size
    hard = mask.point(_HARD)
    if across:
        return [round(v * h / 255) for v in hard.resize((w, 1), Image.BOX).tobytes()]
    return [round(v * w / 255) for v in hard.resize((1, h), Image.BOX).tobytes()]


def _runs(values: List[int], least: int, join: int) -> List[Tuple[int, int]]:
    """Stretches where the profile reaches `least`, glued together across gaps of up to `join`."""
    out: List[List[int]] = []
    for i, v in enumerate(values):
        if v >= least:
            if out and i - out[-1][1] <= join:
                out[-1][1] = i + 1
            else:
                out.append([i, i + 1])
    return [(a, b) for a, b in out]


def _caption_lines(mask: Any, tile: int) -> List[Tuple[int, int, int, int]]:
    """The lines of a caption, top to bottom, as boxes inside the mask.

    The caption stands on the floor of the tile, its lines one line pitch apart.  Rows of ink are
    grouped into bands; the dots of «ё» and the breve of «й» are glued to the letters under them; a
    band too tall for one line is cut at the thinnest row near every pitch; a band that is not
    centred like a caption line, or stands too far above the caption, ends the search.
    """
    w, h = mask.size
    pitch = LINE_PITCH * tile
    rows = _profile(mask, False)
    reach = max(2, round(DESCENDER * tile))

    def hang(end: int, stop: int) -> int:
        """The rows under a line down to which a descender goes on: on a small screen the stem of «р» or «у»
        is one pixel wide, and rows that hold one pixel of ink are not rows of a band."""
        y = end
        while y < stop and y - end < reach and rows[y] >= 1:
            y += 1
        return y

    bands: List[Tuple[int, int]] = []
    for a, b in _runs(rows, 2, 0):
        if bands:
            pa, pb = bands[-1]
            if hang(pb, a) >= a and b - a < 0.045 * tile and b - pb <= reach:
                bands[-1] = (pa, b)                 # the lower end of a descender, cut off by its thin stem
                continue
            if a - pb <= max(2, round(0.016 * tile)) and pb - pa < 0.045 * tile:
                bands[-1] = (pa, b)                 # the dots of «ё», the breve of «й»: on the letters under them
                continue
            bands[-1] = (pa, hang(pb, a))
        bands.append((a, b))
    if bands:
        bands[-1] = (bands[-1][0], hang(bands[-1][1], h))
    cut: List[Tuple[int, int]] = []
    for a, b in bands:
        if b - a < 0.05 * tile:
            continue                                # a speck
        n = max(1, round((b - a) / pitch)) if b - a > 0.145 * tile else 1
        edges = [a]
        for k in range(1, n):
            guess = a + (b - a) * k / n
            lo, hi = max(a + 1, int(guess - 0.03 * tile)), min(b - 1, int(guess + 0.03 * tile) + 1)
            edges.append(min(range(lo, hi), key=lambda y: rows[y]) if hi > lo else int(guess))
        edges.append(b)
        cut.extend((edges[i], edges[i + 1]) for i in range(n))
    lines: List[Tuple[int, int, int, int]] = []
    for a, b in reversed(cut):
        if lines and lines[0][1] - b > 0.06 * tile:
            break                                   # too far above the caption: this is the picture
        cols = _runs(_profile(mask.crop((0, a, w, b)), True), 1, int(0.12 * tile))
        if not cols:
            continue
        xa, xb = max(cols, key=lambda c: c[1] - c[0])
        lettered = any(0.10 <= fill <= 0.45 for fill in (_fill(mask, (xa, a, xb, b), False), _fill(mask, (xa, a, xb, b), True)))
        if xb - xa < 0.08 * tile or abs((xa + xb) / 2 - w / 2) > 0.1 * tile or not lettered:
            if lines:
                break
            continue
        if lines:
            # The lines of a caption stand one line pitch apart, to a pixel.  Ink above the caption at another
            # distance that does not even look like letters on a line is the picture of the item.
            off = abs(_baseline(mask, lines[0]) - _baseline(mask, (xa, a, xb, b)) - BASE_PITCH * tile)
            if off > PITCH_SLACK * tile and _letters(mask, (xa, a, xb, b), tile) < 3:
                break
        lines.insert(0, (xa, a, xb, b))
        if len(lines) == MAX_LINES:
            break
    return lines


def _fill(mask: Any, box: Tuple[int, int, int, int], body: bool) -> float:
    """How much of a line's box is ink (0.10-0.45 for letters).

    body: count only the dense middle of the line.  The nearly empty rows over and under it -- the tails
    of the letters of the line above, specks of the picture taken for the dots of «ё» -- thin the letters
    out (at 1080 lines «Прайм» under «Чертёж: Оберон» came to 0.09 with them); without them a short line
    of small letters comes out denser than in its whole box («Приёмник» at 720 lines: 0.45).
    """
    from PIL import Image
    xa, a, xb, b = box
    if body:
        rows = _profile(mask.crop(box), False)
        top = max(rows) or 1
        dense = [i for i, v in enumerate(rows) if v >= 0.35 * top]
        if dense:
            a, b = a + dense[0], a + dense[-1] + 1
    return sum(mask.crop((xa, a, xb, b)).point(_HARD).resize((1, 1), Image.BOX).tobytes()) / 255


def _baseline(mask: Any, box: Tuple[int, int, int, int]) -> int:
    """The row the letters of a line stand on: the last row of the dense middle of the line."""
    xa, a, xb, b = box
    rows = _profile(mask.crop((xa, a, xb, b)), False)
    top = max(rows) or 1
    return a + max(i for i, v in enumerate(rows) if v >= 0.35 * top) + 1


def _letters(mask: Any, box: Tuple[int, int, int, int], tile: int) -> int:
    """How many pieces of ink in the box are of a letter's size and stand on the line's baseline."""
    xa, a, xb, b = box
    base = _baseline(mask, box) - a
    slack = max(1, round(0.012 * tile))
    return sum(1 for x0, y0, x1, y1 in _blobs(mask.crop(box))
               if 0.03 * tile <= y1 - y0 <= 0.1 * tile and x1 - x0 <= 0.2 * tile and abs(y1 - base) <= slack)


def _as_row(mask: Any, found: List[Tuple[int, int, int, int]], tile: int) -> Tuple[Any, List[Tuple[int, int, int, int]]]:
    """The lines of one caption side by side: one line of text standing on a common baseline.

    -> (the picture, the boxes of its lines of text inside it: here the one row).
    """
    from PIL import Image
    parts = []
    for xa, a, xb, b in found:
        piece = mask.crop((max(0, xa - 2), a, min(mask.size[0], xb + 2), b))
        rows = _profile(piece, False)
        top = max(rows) or 1
        base = max(i for i, v in enumerate(rows) if v >= 0.35 * top) + 1     # below it only the tails of letters
        parts.append((piece, base))
    above = max(base for _piece, base in parts)
    below = max(piece.size[1] - base for piece, base in parts)
    gap = round(0.09 * tile)
    row = Image.new("L", (sum(piece.size[0] for piece, _b in parts) + gap * (len(parts) - 1), above + below), 255)
    x = 0
    for piece, base in parts:
        row.paste(piece, (x, above - base))
        x += piece.size[0] + gap
    return row, [(0, 0, row.size[0], row.size[1])]


def _block_left(found: List[Tuple[int, int, int, int]]) -> int:
    """Where the picture of _as_block starts in the mask."""
    return max(0, min(xa for xa, _a, _xb, _b in found) - 2)


def _as_block(mask: Any, found: List[Tuple[int, int, int, int]]) -> Tuple[Any, List[Tuple[int, int, int, int]]]:
    """The lines of one caption as they stand on the tile, one under another, and nothing but them.

    -> (the picture, the boxes of its lines of text inside it, top to bottom).
    """
    from PIL import Image
    left = _block_left(found)
    right = min(mask.size[0], max(xb for _xa, _a, xb, _b in found) + 2)
    top, bottom = found[0][1], found[-1][3]
    block = Image.new("L", (right - left, bottom - top), 255)
    lines = []
    for xa, a, xb, b in found:
        x0, x1 = max(0, xa - 2), min(mask.size[0], xb + 2)
        block.paste(mask.crop((x0, a, x1, b)), (x0 - left, a - top))
        lines.append((x0 - left, a - top, x1 - x0, b - a))
    return block, lines


# --------------------------------------------------------------------------- the number in the corner
def _blobs(box: Any) -> List[Tuple[int, int, int, int]]:
    """Connected pieces of ink as (x0, y0, x1, y1), left to right."""
    w, h = box.size
    data = box.tobytes()
    seen = bytearray(w * h)
    out = []
    for start in range(w * h):
        if data[start] >= 128 or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        x0 = x1 = start % w
        y0 = y1 = start // w
        while stack:
            p = stack.pop()
            x, y = p % w, p // w
            x0, x1, y0, y1 = min(x0, x), max(x1, x), min(y0, y), max(y1, y)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < w and 0 <= ny < h:
                        q = ny * w + nx
                        if data[q] < 128 and not seen[q]:
                            seen[q] = 1
                            stack.append(q)
        out.append((x0, y0, x1 + 1, y1 + 1))
    return sorted(out)


def _filled(box: Any, b: Tuple[int, int, int, int]) -> float:
    """The share of the piece's box its ink covers."""
    from PIL import Image
    return sum(box.crop(b).point(_HARD).resize((1, 1), Image.BOX).tobytes()) / 255


def _thin(box: Any, b: Tuple[int, int, int, int], tile: int) -> bool:
    """Is this piece of ink a stroke -- a line or an arc -- and not a solid shape (the small figure of a built part)?"""
    if min(b[2] - b[0], b[3] - b[1]) <= 0.03 * tile:
        return True
    return _filled(box, b) <= 0.4


def _corner_number(box: Any, tile: int) -> Tuple[Optional[List[Tuple[int, int, int, int]]], bool]:
    """(the digit boxes that follow the circled tick, or None; does the corner look like a badge that was not understood?)

    The circle is about a ninth of the tile wide and as tall as it is wide; the digits stand to its
    right, a little lower than its top and a little shorter.  Anything else in the corner -- the
    small figure of an already built part, pieces of the picture -- does not fit that pattern.
    """
    found = _blobs(box)
    ring = None
    odd = False
    for b in found:
        bw, bh = b[2] - b[0], b[3] - b[1]
        near = b[0] < 0.2 * tile and b[1] < 0.12 * tile
        if near and RING_WIDTH[0] * tile <= bw <= RING_WIDTH[1] * tile and RING_SHAPE[0] <= bw / bh <= RING_SHAPE[1]:
            ring = b
            break
        if near and bw >= 0.07 * tile and 0.07 * tile <= bh <= 0.17 * tile and _filled(box, b) < SOLID:
            # Nearly a circle, or a circle run together with a digit: better ask.  (A solid shape there is the
            # small figure of a part that is already built: on a small screen its pieces run together.)
            odd = True
    if ring is None:
        if not odd:
            # The circle may have come apart into arcs (a stretched or blurred picture): pieces that together
            # take just the place and the size of the circle are a circle that was not understood.
            pieces = [b for b in found if b[2] <= RING_ZONE[0] * tile and b[3] <= RING_ZONE[1] * tile
                      and max(b[2] - b[0], b[3] - b[1]) >= 0.03 * tile]
            if len(pieces) >= 2 and all(_thin(box, b, tile) for b in pieces):
                bw = max(b[2] for b in pieces) - min(b[0] for b in pieces)
                bh = max(b[3] for b in pieces) - min(b[1] for b in pieces)
                odd = RING_WIDTH[0] * tile <= bw <= RING_WIDTH[1] * tile and RING_SHAPE[0] <= bw / bh <= RING_SHAPE[1]
        return None, odd
    size = ring[3] - ring[1]
    digits: List[Tuple[int, int, int, int]] = []
    edge = ring[2]
    for b in found:
        if b[0] < ring[2]:
            continue
        bw, bh = b[2] - b[0], b[3] - b[1]
        if b[0] - edge > 0.5 * size:
            break                                   # too far from the previous sign: no longer the number
        if not (0.5 * size <= bh <= 0.95 * size) or bw > 0.62 * size:
            continue
        if b[1] < ring[1] - 1 or b[3] > ring[3] + 1:
            continue
        digits.append(b)
        edge = b[2]
    return (digits or None), (not digits)           # a circle with nothing after it is odd too


def _digit(glyph: Any) -> Tuple[str, float, float]:
    """(the digit this picture shows, how far it is from that digit's shape, the lead over the next shape)."""
    from PIL import Image
    w, h = glyph.size
    width, height = digitshapes.WIDTH, digitshapes.HEIGHT
    nw = max(1, min(width, round(w * height / max(1, h))))
    canvas = Image.new("L", (width, height), 255)
    canvas.paste(glyph.resize((nw, height), Image.LANCZOS), ((width - nw) // 2, 0))
    mine = canvas.tobytes()
    scored = sorted((sum(abs(a - b) for a, b in zip(mine, shape)) / (width * height * 255), ch)
                    for ch, shape in digitshapes.SHAPES.items())
    return scored[0][1], scored[0][0], scored[1][0] - scored[0][0]


def read_number(corner: Any, tile: int) -> Tuple[Optional[int], bool]:
    """(the number in the cleaned corner of a tile, or None when there is none; is the answer unsure?)"""
    boxes, odd = _corner_number(corner, tile)
    if not boxes:
        return None, odd
    if len(boxes) > 4:
        return None, True
    text = ""
    unsure = False
    for b in boxes:
        ch, far, lead = _digit(corner.crop(b))
        text += ch
        if far > DIGIT_FAR or lead < DIGIT_LEAD:
            unsure = True
    number = int(text)
    if number < 1 or text.startswith("0"):
        return None, True
    return number, unsure


# --------------------------------------------------------------------------- one screenshot
def _uncovered(columns: List[int], words: List[winocr.Word], x0: int) -> List[int]:
    """The columns of a row's ink (counted from x0) that no returned word covers."""
    covered = bytearray(len(columns))
    for _text, x, _y, w, _h in words:
        a, b = max(0, int(x) - x0 - WORD_PAD), min(len(covered), int(x + w) - x0 + WORD_PAD)
        for i in range(a, b):
            covered[i] = 1
    return [i for i, v in enumerate(columns) if v and not covered[i]]


def _unread(columns: List[int], words: List[winocr.Word], x0: int) -> int:
    """How many columns of a row's ink no returned word covers."""
    return len(_uncovered(columns, words, x0))


def _centred(words: List[winocr.Word], columns: List[int], x0: int, middle: float, tile: float,
             captions: "Captions") -> Optional[Tuple[List[winocr.Word], int]]:
    """A line whose words stand in the middle of the tile: -> (its words without the scraps beside them, its unread ink).

    A caption's line is centred on its tile, so words of the catalogue that stand in the middle have
    lost nothing at their ends: a lost word would have moved them off.  Ink beside them on one side is
    the item's picture, and the scraps the recogniser printed there (a letter or two) go with it.  None
    when that cannot be said: no word of the catalogue on the line, words off the middle, or ink on
    both sides (two lost words could balance each other).  `x0`, `middle`, `tile` -- in the line's pixels.
    """
    real = [w for w in words if captions.is_word(w[0])]
    if not real:
        return None
    a, b = min(w[1] for w in real), max(w[1] + w[3] for w in real)
    if abs((a + b) / 2 - middle) > CENTRE_SLACK * tile:
        return None
    kept = [w for w in words
            if w in real or a <= w[1] + w[3] / 2 <= b or sum(ch.isalnum() for ch in w[0]) > 2]
    left = right = inside = 0
    for i in _uncovered(columns, kept, x0):
        if x0 + i < a - WORD_PAD:
            left += 1
        elif x0 + i >= b + WORD_PAD:
            right += 1
        else:
            inside += 1
    speck = max(2, SIDE_INK * tile)
    if left > speck and right > speck:
        return None
    return kept, inside


def _picture_above(rows: List[List[Any]], captions: "Captions") -> None:
    """Lines above a caption that starts with the word «blueprint» are the item's picture: nothing of it stands there.

    rows: [words, unread] of every line, top to bottom; changed in place.  The Russian caption of a
    blueprint begins with «Чертёж:», so above that word no letter of the caption can be.
    """
    first = next((n for n, (words, _unread) in enumerate(rows) if any(captions.is_word(w[0]) for w in words)), None)
    if not first:
        return
    lead = next(w for w in rows[first][0] if captions.is_word(w[0]))
    if rows[first][0][0] is lead and captions.is_blueprint(lead[0]):
        for n in range(first):
            rows[n] = [[], 0]


def _read_pieces(pieces: List[Tuple[Any, List[Tuple[int, int, int, int]]]], scale: float, tag: str,
                 turn: int = 0) -> List[Tuple[str, int]]:
    """The text of every caption and how much of its ink stayed unread; captions go to the recogniser page by page.

    A piece is a caption's picture with the boxes of its lines of text.  `scale` is how much larger
    than on the screenshot it is drawn; `turn` shifts the pattern of the indents, so that a caption
    read for the second time does not stand where it stood.
    """
    from PIL import Image
    big = []
    for picture, lines in pieces:
        size = (max(1, round(picture.size[0] * scale)), max(1, round(picture.size[1] * scale)))
        kx, ky = size[0] / picture.size[0], size[1] / picture.size[1]
        big.append((picture.resize(size, Image.LANCZOS),
                    [(round(x * kx), round(y * ky), max(1, round(w * kx)), max(1, round(h * ky))) for x, y, w, h in lines]))
    out: List[Tuple[str, int]] = []
    start = 0
    while start < len(big):
        end, height = start, PAGE_MARGIN * 2
        while end < len(big) and (end == start or height + big[end][0].size[1] + ROW_GAP <= PAGE_MAX_HEIGHT):
            height += big[end][0].size[1] + ROW_GAP
            end += 1
        chunk = big[start:end]
        width = PAGE_MARGIN * 2 + max(INDENTS) + max(picture.size[0] for picture, _lines in chunk)
        page = Image.new("L", (width, height), 255)
        places = []
        y = PAGE_MARGIN
        for n, (picture, _lines) in enumerate(chunk):
            x = PAGE_MARGIN + INDENTS[(start + n + turn * 3) % len(INDENTS)]
            page.paste(picture, (x, y))
            places.append((x, y))
            y += picture.size[1] + ROW_GAP
        try:
            answer = winocr.read(page.tobytes(), page.size[0], page.size[1], tag)
        except winocr.OcrError as exc:
            code = {"unavailable": "no_ocr", "language": "no_language"}.get(exc.code, "failed")
            raise LocalError(tr("Распознавание текста Windows не сработало: {0}", str(exc)), code)
        words = [word for line in answer for word in line]
        for (picture, lines), (px, py) in zip(chunk, places):
            mine = [word for word in words
                    if py - 12 <= word[2] + word[4] / 2 <= py + picture.size[1] + 12
                    and px - 20 <= word[1] + word[3] / 2 <= px + picture.size[0] + 20]
            by_line: List[List[winocr.Word]] = [[] for _ in lines]
            for word in mine:                           # a word belongs to the line of text its middle is nearest to
                middle = word[2] + word[4] / 2 - py
                nearest = min(range(len(lines)), key=lambda i: abs(lines[i][1] + lines[i][3] / 2 - middle))
                by_line[nearest].append(word)
            text, unread = [], 0
            for (lx, ly, lw, lh), found in zip(lines, by_line):
                found.sort(key=lambda word: word[1])
                text.extend(word[0] for word in found)
                unread += _unread(_profile(picture.crop((lx, ly, lx + lw, ly + lh)), True), found, px + lx)
            out.append((" ".join(text), unread))
        start = end
    return out


def _read_lines(pieces: List[Tuple[Any, List[Tuple[int, int, int, int]]]], scale: float, reader: Any,
                tile: int, middles: Optional[List[float]] = None,
                captions: Optional["Captions"] = None) -> List[Tuple[str, int]]:
    """The text of every caption and how much of its ink stayed unread, read by the packed recogniser line by line.

    A piece is a caption's picture with the boxes of its lines (the lines as they stand on the tile).
    A line in which the recogniser saw no letter at all and whose ink does not look like letters on a
    line is a piece of the item's picture above the caption: its ink is not counted as unread.  With
    the middles of the tiles in the pictures and the catalogue, the item's picture is told from lost
    words by two more rules (_centred, _picture_above).
    """
    from PIL import Image
    out: List[Tuple[str, int]] = []
    for n, (picture, lines) in enumerate(pieces):
        size = (max(1, round(picture.size[0] * scale)), max(1, round(picture.size[1] * scale)))
        kx, ky = size[0] / picture.size[0], size[1] / picture.size[1]
        big = picture.resize(size, Image.LANCZOS)
        rows: List[List[Any]] = []
        for x, y, w, h in lines:
            box = (round(x * kx), round(y * ky), max(1, round(w * kx)), max(1, round(h * ky)))
            crop = big.crop((box[0], box[1], box[0] + box[2], box[1] + box[3]))
            try:
                found = ppocr.words(reader.read(crop))
            except ppocr.OcrError as exc:
                raise LocalError(tr("Встроенный распознаватель текста не сработал: {0}", str(exc)), "failed")
            boxed: List[winocr.Word] = [(word, box[0] + a, box[1], b - a, box[3]) for word, a, b in found]
            columns = _profile(crop, True)
            missed = _unread(columns, boxed, box[0])
            if not boxed and _letters(crop, (0, 0, crop.size[0], crop.size[1]), tile * kx) < 3:  # type: ignore[arg-type]
                missed = 0
            elif middles is not None and captions is not None:
                settled = _centred(boxed, columns, box[0], middles[n] * kx, tile * kx, captions)
                if settled is not None:
                    boxed, missed = settled
            rows.append([boxed, missed])
        if captions is not None:
            _picture_above(rows, captions)
        text = [word[0] for words, _missed in rows for word in words]
        out.append((GLUED.sub(" ", " ".join(text)), sum(missed for _words, missed in rows)))
    return out


def _agrees(first: Dict[str, Any], second: Dict[str, Any]) -> bool:
    """Does the second opinion name the same thing the first reading took the caption for (if it took it for anything)?"""
    if first["kind"] in ("part", "item") and first["slug"]:
        return second["slug"] == first["slug"] and second["kind"] == first["kind"] and second["blueprint"] == first["blueprint"]
    return True


def _clean(got: Dict[str, Any], text: str, gap: bool) -> bool:
    """Was a caption read so that nothing about it has to be asked?"""
    if gap:
        return False
    if got["kind"] in ("part", "item"):
        return bool(got["sure"])
    return got["kind"] == "other" and bool(text.strip())


def read_shot(path: Path, captions: Captions, tag: str, debug: Optional[List[Dict[str, Any]]] = None,
              lines: Any = "auto") -> Dict[str, Any]:
    """Read one screenshot of the inventory: -> {"screen", "items", "notes", "seconds"} like a model's answer.

    Every item also says where its tile stands (`row`, `col` -- exact here, the grid is measured), which
    part the reader took it for (`guess`, a slug) and whether the user should look at it (`doubt`:
    "caption", "count" or "caption+count").

    `tag`: the language of the Windows recogniser ("" -- not used); `lines`: the packed recogniser
    (ppocr.Reader), None -- not used, "auto" -- the one for the catalogue's letters where it can work.
    """
    if lines == "auto":
        lines = None
        if _engine_mode() != "windows" and captions.cyrillic and ppocr.available("ru"):
            try:
                lines = captions.line_reader("ru")
            except ppocr.OcrError as exc:
                log.warning("the packed recogniser is not used: %s", exc)
        if _engine_mode() == "paddle":
            tag = ""
    if lines is None and not tag:
        raise not_ready({"reason": "no_ocr"})
    from PIL import Image, ImageStat
    started = time.time()
    grid = continuity.grid(path) if continuity.available() else None
    if not grid or not grid["rows"] or not grid["cols"]:
        raise LocalError(tr("Это не список плиток «Инвентарь → Продать»: встроенное чтение понимает только его. "
                            "Другие экраны читает подключение ИИ — его можно выбрать в настройках."), "not_grid")
    try:
        with Image.open(path) as opened:
            im = opened.convert("RGB")
    except Exception as exc:
        raise LocalError(tr("Не удалось открыть картинку: {0}", str(exc)), "failed")
    cols, rows = grid["cols"], grid["rows"]
    tile = cols[0][1] - cols[0][0]
    if tile < 40:
        raise LocalError(tr("Плитки на снимке слишком мелкие, чтобы прочитать подписи."), "failed")
    colour = _text_colour(im, grid)
    dist = _ink_dist(tile)
    tiles: List[Dict[str, Any]] = []
    pieces: List[Any] = []
    for r, (y0, y1) in enumerate(rows):
        seen = (y1 - y0) / tile
        whole = seen >= ROW_WHOLE
        top_cut = r == 0 and not whole
        if not whole and (not top_cut or seen < CUT_ROW_MIN):
            continue            # the row cut by the lower edge is whole on the next screenshot; of a deeply cut top row too little is left
        for c, (x0, x1) in enumerate(cols):
            entry: Dict[str, Any] = {"row": r + 1, "col": c + 1, "top_cut": top_cut, "piece": None, "number": None,
                                     "number_unsure": False, "text": "", "unread": 0}
            cy0 = max(y0, y1 - int(tile * (1 - CAPTION_TOP))) if top_cut else y0 + int(tile * CAPTION_TOP)
            mask = _ink(im.crop((max(0, x0 - 8), cy0, min(im.size[0], x1 + 8), min(im.size[1], y1 + 8))), colour, dist)
            found = _caption_lines(mask, tile)
            if found:
                entry["piece"] = len(pieces)
                pieces.append({"row": _as_row(mask, found, tile), "block": _as_block(mask, found),
                               # the middle of the tile in the picture of the block
                               "middle": (x0 + x1) / 2 - max(0, x0 - 8) - _block_left(found)})
            if not top_cut:
                corner = im.crop((x0, y0, x0 + int(tile * 0.55), min(y1, y0 + int(tile * 0.24))))
                entry["number"], entry["number_unsure"] = read_number(_ink(corner, colour, dist), tile)
                if entry["number"] is None and entry["number_unsure"]:
                    # A badge that was not understood.  On a picture that was stretched or blurred the thin circle
                    # falls apart into pieces; a wider net for the colour puts it together again.
                    for wider in CORNER_AGAIN:
                        number, unsure = read_number(_ink(corner, colour, round(dist * wider)), tile)
                        if number is not None and not unsure:
                            entry["number"], entry["number_unsure"] = number, False
                            break
            if not found:                           # nothing written here: an empty place, or a tile whose caption was not found?
                box = (x0 + tile // 8, max(y0, y1 - tile) + tile // 8, x1 - tile // 8, y1 - int(tile * 0.45))
                if box[2] - box[0] > 4 and box[3] - box[1] > 4:         # (of a row cut by the edge too little may be left)
                    entry["tile"] = ImageStat.Stat(im.crop(box).convert("L")).stddev[0] >= EMPTY_PLACE
            tiles.append(entry)
    if not pieces:
        if not any(entry.get("tile") for entry in tiles):
            return {"screen": "inventory", "items": [], "notes": "", "seconds": round(time.time() - started, 2)}
        raise LocalError(tr("На снимке не нашлось подписей плиток. Если это список «Инвентарь → Продать», "
                            "прочитайте его через подключение ИИ (выбирается в настройках)."), "no_captions")
    # 512 / 256 = 2: the size the cutting and the recogniser were tuned on.  The measured tile wobbles by a
    # pixel or two from screenshot to screenshot, so the scale is rounded: the same letters, the same size.
    scale = max(0.5, round(PAGE_TILE / tile * 20) / 20)
    texts: List[Tuple[str, int]] = [("", 0)] * len(pieces)
    readings: List[Dict[str, Any]] = [captions.read("")] * len(pieces)
    gaps = [False] * len(pieces)
    tries = [0] * len(pieces)

    def unsettled(i: int) -> bool:
        return not _clean(readings[i], texts[i][0], gaps[i]) and bool(texts[i][0].strip() or gaps[i])

    if lines is not None:
        for turn, factor in enumerate(LINE_ATTEMPTS):
            again = list(range(len(pieces))) if turn == 0 else [i for i in range(len(pieces)) if unsettled(i)]
            if not again:
                break
            for i, (text, unread) in zip(again, _read_lines([pieces[i]["block"] for i in again], scale * factor, lines, tile,
                                                            [pieces[i]["middle"] for i in again], captions)):
                got, gap = captions.read(text), unread > UNREAD * factor
                tries[i] += 1
                if turn == 0 or _clean(got, text, gap):
                    texts[i], readings[i], gaps[i] = (text, unread), got, gap
    if tag:
        # Alone, the recogniser of Windows reads everything; after the packed one it is the second opinion on the
        # captions left in doubt, and its reading is taken only when it is clean and names what the first did.
        first = lines is None
        for turn, (shape, factor) in enumerate(ATTEMPTS):
            again = (list(range(len(pieces))) if first and turn == 0
                     else [i for i in range(len(pieces)) if unsettled(i)])
            if not again:
                break
            for i, (text, unread) in zip(again, _read_pieces([pieces[i][shape] for i in again], scale * factor, tag, turn)):
                got, gap = captions.read(text), unread > UNREAD * factor
                tries[i] += 1
                if (first and turn == 0) or (_clean(got, text, gap) and (first or _agrees(readings[i], got))):
                    texts[i], readings[i], gaps[i] = (text, unread), got, gap
    # In the list of prime parts every tile is a part: a caption that looks like nothing of the catalogue
    # among captions that are parts is a caption that was read wrongly, not a foreign item.
    parts_seen = sum(1 for got in readings if got["kind"] in ("part", "unknown"))
    foreign = sum(1 for got in readings if got["kind"] == "other")
    trust_foreign = foreign > parts_seen
    items: List[Dict[str, Any]] = []
    for entry in tiles:
        if entry["piece"] is None:
            if debug is not None:
                debug.append(dict(entry, reading=None))
            if entry.get("tile"):                   # a tile is there, its caption was not found: the user must see it
                items.append(_item(entry, "?", None, None, "caption"))
            continue            # an empty place at the end of the list
        text, unread = texts[entry["piece"]]
        entry["text"], entry["unread"] = text, unread
        got, gap = readings[entry["piece"]], gaps[entry["piece"]]
        if debug is not None:
            debug.append(dict(entry, reading=got, tries=tries[entry["piece"]]))
        if got["kind"] == "other" and not gap and trust_foreign:
            if text.strip():
                items.append(_item(entry, text, None, got["blueprint"], ""))    # not a prime part: listed as read, counted as nothing
            continue
        if got["kind"] == "other" and not gap and not text.strip():
            continue            # a speck taken for a caption
        if got["kind"] == "item" and got["sure"] and not gap:
            # a built item with its rank: a mark of mastery, not a part -- under its name from the catalogue
            item = _item(entry, captions.titles.get(got["slug"]) or text, None, False, "")
            item["rank"] = got["rank"]
            items.append(item)
            continue
        doubts = []
        if got["kind"] != "part" or not got["sure"] or gap:
            doubts.append("caption")
        if entry["number_unsure"]:
            doubts.append("count")
        slug = got["slug"] if got["kind"] == "part" else None
        blueprint: Optional[bool] = got["blueprint"]
        if "caption" in doubts:
            if not blueprint:
                blueprint = None    # the word may be among what was not read
        elif slug:
            text = captions.caption(slug, bool(blueprint), got["lead"]) or text     # read for sure: the words themselves
        items.append(_item(entry, text or "?", slug, blueprint, "+".join(doubts)))
    return {"screen": "inventory", "items": items, "notes": "", "seconds": round(time.time() - started, 2)}


def _item(entry: Dict[str, Any], text: str, slug: Optional[str], blueprint: Optional[bool], doubt: str) -> Dict[str, Any]:
    number = entry["number"]
    return {"name": " ".join(text.split()), "rank": None, "count": number or 1,
            "count_visible": number is not None and not entry["top_cut"], "cut_top": bool(entry["top_cut"]),
            "blueprint_word": blueprint, "mastered_label": None, "owned_label": None,
            "row": entry["row"], "col": entry["col"], "guess": slug, "doubt": doubt}


class Reader:
    """The built-in reading for one run over a batch of screenshots."""

    def __init__(self, catalog: Dict[str, Any]):
        st = status(force=True)
        if not st["ready"]:
            raise not_ready(st)
        self.tag = st["tag"]
        self.captions = Captions(catalog)
        self.lines: Any = None
        if st["engine"] == "paddle":
            try:
                self.lines = self.captions.line_reader(st["language"])
            except ppocr.OcrError as exc:
                if not self.tag:
                    raise LocalError(tr("Встроенный распознаватель текста не сработал: {0}", str(exc)), "no_ocr")
                log.warning("the packed recogniser is not used, Windows reads alone: %s", exc)

    def read(self, path: Path) -> Dict[str, Any]:
        return read_shot(path, self.captions, self.tag, lines=self.lines)

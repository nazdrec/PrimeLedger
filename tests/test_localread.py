"""Offline tests of the built-in reading of the prime parts (version 1.3): the rules that turn what
the letter recogniser printed into a part of the catalogue, the number in the corner of a tile, the
doubtful tiles on the review step, the choice of who reads.  No network, no real inventory and no
real screenshots: the screen is drawn here.

    python -m unittest discover -s tests -v
"""
from __future__ import annotations

import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_core  # noqa: F401  (first: it points the app at throw-away folders)
from test_core import make_catalog

from primesets import (continuity, digitshapes, inventory, localread, mastery, ppocr, recognize, server,  # noqa: E402
                       settings, shots, winocr)
from primesets.matching import Matcher  # noqa: E402

RUSSIAN = winocr.pick("ru") if shots.have_pillow() else None        # the tag of the Russian recogniser, if Windows has one
PACKED = shots.have_pillow() and ppocr.available("ru")              # the recogniser packed into the program can run here


def clean():
    for f in (inventory.config.INVENTORY_FILE, mastery.MASTERY_FILE, settings.SETTINGS_FILE):
        if f.exists():
            f.unlink()
    settings._cache.update({"mtime": None, "data": None})
    localread._status_cache.update({"at": 0.0, "key": None, "value": None})
    recognize.forget_pending()


# --------------------------------------------------------------------------- from a caption to a part
class CaptionRules(unittest.TestCase):
    """What the recogniser printed -> a part of the catalogue, or a question to the user: never a guess."""

    def setUp(self):
        self.cap = localread.Captions(make_catalog())

    def read(self, text):
        got = self.cap.read(text)
        return got["kind"], got["slug"], got["blueprint"], got["sure"]

    def test_a_caption_of_the_catalogue_is_its_part(self):
        self.assertEqual(self.read("Чертёж: Мираж Прайм: Система"), ("part", "mirage_prime_systems_blueprint", True, True))
        self.assertEqual(self.read("Васто Прайм: Ствол"), ("part", "vasto_prime_barrel", False, True))
        self.assertEqual(self.read("Чертёж. Аквасто Прайм"), ("part", "akvasto_prime_blueprint", True, True))

    def test_the_word_blueprint_is_reported_as_seen(self):
        # the same part without the word is a built component: the reader says what it saw, the import decides
        self.assertEqual(self.read("Мираж Прайм: Система"), ("part", "mirage_prime_systems_blueprint", False, True))

    def test_a_slightly_misread_word_is_pulled_to_the_catalogue(self):
        self.assertEqual(self.read("Васто Прайм: Приёмнк"), ("part", "vasto_prime_receiver", False, True))
        self.assertEqual(self.read("Чеотёж: Мираж Поайм: Каокас"), ("part", "mirage_prime_chassis_blueprint", True, True))

    def test_latin_letters_that_look_like_cyrillic_are_read_as_cyrillic(self):
        self.assertEqual(self.read("Bacтo Прaйм: Cтвoл")[:2], ("part", "vasto_prime_barrel"))

    def test_a_word_split_into_pieces_is_put_together(self):
        self.assertEqual(self.read("Мир аж Прайм: Система"), ("part", "mirage_prime_systems_blueprint", False, True))
        self.assertEqual(self.read("Чер тёж: Мираж Прайм"), ("part", "mirage_prime_blueprint", True, True))

    def test_a_name_that_did_not_come_out_cleanly_is_not_sure(self):
        for text in ("Васто Прайм: Ствол щзх",       # something else was printed next to the name
                     "Васто Пшх: Ствол",             # the word «Прайм» had to be guessed
                     "Васто Прайм: Ств",             # a word pulled from far away
                     "Васто Прайм: Ствол 7"):        # a number where no number belongs
            kind, slug, _bp, sure = self.read(text)
            self.assertEqual((kind, slug, sure), ("part", "vasto_prime_barrel", False), text)

    def test_words_of_the_catalogue_that_make_no_name_are_unknown(self):
        self.assertEqual(self.read("Мираж Прайм: Ствол")[:2], ("unknown", None))

    def test_a_built_item_with_its_rank_is_not_a_part(self):
        got = self.cap.read("Васто Прайм [30]")
        self.assertEqual((got["kind"], got["slug"], got["rank"], got["sure"]), ("item", "vasto_prime_set", 30, True))
        self.assertEqual(self.cap.titles["vasto_prime_set"], "Васто Прайм")

    def test_a_sure_caption_is_shown_in_the_catalogue_s_spelling(self):
        # the list of what was read shows the words, not the recogniser's letters («Чептеж Мираж Прайм. Каокас»)
        for text, shown in (("Чептеж Мираж Прайм. Каокас", "Чертёж: Мираж Прайм: Каркас"),
                            ("Чертеж ] Л Мираж Прайм", "Чертёж: Мираж Прайм"),
                            ("Мираж Прайм Каркас", "Мираж Прайм: Каркас"),          # a built component: no «Чертёж»
                            ("васто прайм. ствол", "Васто Прайм: Ствол"),
                            ("Vasto Prime Blueprint", "Васто Прайм Чертёж")):       # the word stands where it was read
            got = self.cap.read(text)
            self.assertTrue(got["sure"], text)
            self.assertEqual(self.cap.caption(got["slug"], got["blueprint"], got["lead"]), shown, text)

    def test_what_is_not_of_the_catalogue_is_something_else(self):
        for text in ("Форма", "Катализатор Орокин", "", "•"):
            self.assertEqual(self.read(text)[:2], ("other", None), text)


# --------------------------------------------------------------------------- the number in the corner
def digit_picture(ch, height):
    """A digit drawn with the reader's own shape of it, `height` pixels tall: ink dark on white."""
    from PIL import Image
    shape = Image.frombytes("L", (digitshapes.WIDTH, digitshapes.HEIGHT), digitshapes.SHAPES[ch])
    inked = [x for x in range(digitshapes.WIDTH) if min(shape.crop((x, 0, x + 1, digitshapes.HEIGHT)).tobytes()) < 128]
    glyph = shape.crop((inked[0], 0, inked[-1] + 1, digitshapes.HEIGHT))
    return glyph.resize((max(1, round(glyph.size[0] * height / digitshapes.HEIGHT)), height), Image.LANCZOS)


def badge(draw, paste, x, y, number, ink):
    """The circled tick of a tile and the number after it, as the sell screen shows them (a tile of 256 pixels)."""
    draw.ellipse((x + 24, y + 8, x + 53, y + 37), outline=ink, width=2)
    draw.line((x + 31, y + 23, x + 36, y + 28, x + 46, y + 16), fill=ink, width=2)
    gx = x + 66
    for ch in str(number):
        glyph = digit_picture(ch, 21)
        paste(glyph, (gx, y + 13))
        gx += glyph.size[0] + 3


@unittest.skipUnless(shots.have_pillow(), "needs Pillow")
class CornerNumbers(unittest.TestCase):
    TILE = 256

    def corner(self, number=None, ring=True, broken=False):
        from PIL import Image, ImageDraw
        box = Image.new("L", (int(self.TILE * 0.55), int(self.TILE * 0.24)), 255)
        d = ImageDraw.Draw(box)
        if ring and number is not None:
            badge(d, lambda glyph, at: box.paste(glyph, at), 0, 0, number, 0)
        elif ring:
            d.ellipse((24, 8, 53, 37), outline=0, width=2)
        if broken:                                   # the circle fell apart: two arcs instead of a ring
            d.rectangle((36, 0, 41, 60), fill=255)
        return box

    def test_the_ten_shapes_are_there(self):
        self.assertEqual(sorted(digitshapes.SHAPES), list("0123456789"))
        for ch, shape in digitshapes.SHAPES.items():
            self.assertEqual(len(shape), digitshapes.WIDTH * digitshapes.HEIGHT, ch)

    def test_every_digit_is_told_from_the_others(self):
        for ch in "0123456789":
            got, far, lead = localread._digit(digit_picture(ch, 21))
            self.assertEqual(got, ch)
            self.assertLess(far, localread.DIGIT_FAR, ch)
            self.assertGreater(lead, localread.DIGIT_LEAD, ch)

    def test_a_number_after_the_circled_tick_is_read(self):
        for number in (2, 3, 7, 10, 14, 28, 35, 69, 104):
            self.assertEqual(localread.read_number(self.corner(number), self.TILE), (number, False), number)

    def test_no_badge_means_no_number_and_no_question(self):
        self.assertEqual(localread.read_number(self.corner(ring=False), self.TILE), (None, False))

    def test_a_badge_that_was_not_understood_is_a_question_not_a_one(self):
        self.assertEqual(localread.read_number(self.corner(), self.TILE), (None, True))                # a circle, nothing after it
        self.assertEqual(localread.read_number(self.corner(7, broken=True), self.TILE), (None, True))  # pieces of a circle


# --------------------------------------------------------------------------- a drawn screen, read from end to end
INK = (188, 172, 116)           # the colour of the captions and of the badge
TILE, STEP_X, STEP_Y, LEFT, TOP = 256, 277, 296, 100, 266


def draw_sell_screen(rows):
    """«Инвентарь → Продать» as the reader needs it: rows of (caption, number or None); None -- an empty place."""
    from PIL import Image, ImageDraw, ImageFont
    rng = random.Random(11)
    font = ImageFont.truetype("arial.ttf", 23)
    img = Image.new("RGB", (2560, 1440), (14, 14, 14))
    d = ImageDraw.Draw(img)

    def paste(glyph, at):
        img.paste(Image.new("RGB", glyph.size, INK), at, glyph.point([255 - v for v in range(256)]))

    for r, row in enumerate(rows):
        y = TOP + r * STEP_Y
        for c, tile in enumerate(row):
            if tile is None:
                continue
            caption, number = tile
            x = LEFT + c * STEP_X
            d.rectangle((x, y, x + TILE - 1, y + TILE - 1), fill=(26, 26, 28))
            for _ in range(9):                       # the "picture" of the item: grey shapes
                x0, y0 = x + rng.randint(16, 160), y + rng.randint(16, 120)
                shade = rng.randint(90, 230)
                d.rectangle((x0, y0, x0 + rng.randint(16, 80), y0 + rng.randint(12, 60)), fill=(shade, shade, min(255, shade + 20)))
            lines, cur = [], ""
            for word in caption.split():             # the caption: centred lines standing on the floor of the tile
                trial = (cur + " " + word).strip()
                if cur and font.getlength(trial) > TILE - 24:
                    lines.append(cur)
                    cur = word
                else:
                    cur = trial
            for i, text in enumerate(reversed(lines + [cur])):
                d.text((x + (TILE - font.getlength(text)) / 2, y + TILE - 14 - i * 29), text, font=font, fill=INK, anchor="ls")
            if number is not None:
                badge(d, paste, x, y, number, INK)
    return img


def drawn_grid(rows):
    return {"cols": [(LEFT + c * STEP_X, LEFT + c * STEP_X + TILE) for c in range(6)],
            "rows": [(TOP + r * STEP_Y, TOP + r * STEP_Y + TILE) for r in range(rows)], "size": (2560, 1440)}


class DrawnScreen:
    """The whole reading of one screen.  The place of the tiles is given: finding it is continuity.py's job.

    Run twice (the classes below): by the recogniser packed into the program and by the one of Windows.
    """

    @classmethod
    def read(cls, path, captions):
        raise NotImplementedError

    WANT = {    # (row, column): (caption, number in the corner, the part it is, is the word «Чертёж» there)
        (1, 1): ("Чертёж: Мираж Прайм", None, "mirage_prime_blueprint", True),
        (1, 2): ("Чертёж: Мираж Прайм: Каркас", 2, "mirage_prime_chassis_blueprint", True),
        (1, 3): ("Чертёж: Мираж Прайм: Нейрооптика", 3, "mirage_prime_neuroptics_blueprint", True),
        (1, 4): ("Чертёж: Мираж Прайм: Система", 14, "mirage_prime_systems_blueprint", True),
        (1, 5): ("Чертёж: Акстилетто Прайм", 5, "akstiletto_prime_blueprint", True),
        (1, 6): ("Акстилетто Прайм: Ствол", None, "akstiletto_prime_barrel", False),
        (2, 1): ("Акстилетто Прайм: Приёмник", 7, "akstiletto_prime_receiver", False),
        (2, 2): ("Акстилетто Прайм: Связь", 28, "akstiletto_prime_link", False),
        (2, 3): ("Чертёж: Васто Прайм", None, "vasto_prime_blueprint", True),
        (2, 4): ("Васто Прайм: Ствол", 9, "vasto_prime_barrel", False),
        (2, 5): ("Васто Прайм: Приёмник", 10, "vasto_prime_receiver", False),
        (2, 6): ("Чертёж: Аквасто Прайм", 6, "akvasto_prime_blueprint", True),
        (3, 1): ("Аквасто Прайм: Связь", None, "akvasto_prime_link", False),
        (3, 2): ("Каваса Прайм: Лента", 4, "kavasa_prime_band", False),
        (3, 4): ("Мираж Прайм: Каркас", 2, "mirage_prime_chassis_blueprint", False),      # a built component
    }

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        rows = [[None] * 6 for _ in range(3)]
        for (r, c), (caption, number, _slug, _bp) in cls.WANT.items():
            rows[r - 1][c - 1] = (caption, number)
        rows[2][2] = ("Васто Прайм [30]", None)                  # a built weapon with its rank
        cls.path = Path(cls.tmp.name) / "sell.png"
        draw_sell_screen(rows).save(cls.path)
        cls.cat = make_catalog()
        with mock.patch.object(continuity, "grid", return_value=drawn_grid(3)):
            cls.answer = cls.read(cls.path, localread.Captions(cls.cat))
        cls.items = {(it["row"], it["col"]): it for it in cls.answer["items"]}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_tile_is_either_read_right_or_asked_about(self):
        self.assertEqual(self.answer["screen"], "inventory")
        sure = 0
        for place, (caption, number, slug, blueprint) in self.WANT.items():
            item = self.items.get(place)
            self.assertIsNotNone(item, f"the tile {place} «{caption}» is missing from the answer")
            if "caption" not in item["doubt"]:
                self.assertEqual((item["guess"], item["blueprint_word"]), (slug, blueprint), caption)
                self.assertEqual(item["name"], caption)         # shown as written, not as the recogniser spelled it
                sure += 1
            if "count" not in item["doubt"]:
                self.assertEqual((item["count"], item["count_visible"]), (number or 1, number is not None), caption)
        self.assertGreaterEqual(sure, len(self.WANT) - 2, "the drawn captions are clean: nearly all must be read without a question")

    def test_empty_places_give_nothing(self):
        self.assertEqual(sorted(set(self.items) - set(self.WANT)), [(3, 3)])

    def test_a_built_item_becomes_a_mark_of_mastery_under_its_catalogue_name(self):
        item = self.items[(3, 3)]
        self.assertEqual((item["name"], item["rank"], item["guess"], item["doubt"]), ("Васто Прайм", 30, None, ""))
        combined = recognize.combine([dict(self.answer, shot="sell.png")], self.cat)
        self.assertEqual([(m["name"], m["mastered"], m["owned"]) for m in combined["mastery"]], [("Васто Прайм", True, True)])

    def test_the_answer_goes_through_the_same_import_as_a_model_s(self):
        combined = recognize.combine([dict(self.answer, shot="sell.png")], self.cat)
        report = inventory.import_entries(combined["parts"], self.cat, mode="replace", dry_run=True)
        counts = {m["slug"]: m["count"] for m in report["matched"]}
        asked = {tuple(r["pos"]) for r in report["review"] if r.get("pos")}
        for place, (caption, number, slug, blueprint) in self.WANT.items():
            if place in asked or place == (3, 4):
                continue
            self.assertEqual(counts.get(slug), number or 1, caption)
        # «Мираж Прайм: Каркас» without the word is the built component: it adds nothing to the blueprints
        self.assertEqual(counts.get("mirage_prime_chassis_blueprint"), 2)
        built = [row for row in report["skipped"] if row.get("pos") == [3, 4]]
        self.assertTrue((3, 4) in asked or (built and built[0]["status"] == "built"))

    def test_a_picture_without_the_grid_is_refused(self):
        from PIL import Image
        plain = Path(self.tmp.name) / "plain.png"
        Image.new("RGB", (1280, 720), (20, 20, 20)).save(plain)
        with self.assertRaises(localread.LocalError) as caught:
            self.read(plain, localread.Captions(self.cat))
        self.assertEqual(caught.exception.code, "not_grid")

    def test_a_tile_whose_caption_was_not_found_is_shown_to_the_user(self):
        # the caption in a colour of its own, unlike all the others: the reader finds no letters under the picture
        from PIL import ImageDraw
        img = draw_sell_screen([[("Васто Прайм: Ствол", 2), ("Чертёж: Васто Прайм", 3), ("Васто Прайм: Приёмник", None)]])
        ImageDraw.Draw(img).rectangle((LEFT + STEP_X, TOP + 150, LEFT + STEP_X + TILE - 1, TOP + TILE - 1), fill=(26, 26, 28))
        path = Path(self.tmp.name) / "wiped.png"
        img.save(path)
        with mock.patch.object(continuity, "grid", return_value=drawn_grid(1)):
            answer = self.read(path, localread.Captions(self.cat))
        items = {(it["row"], it["col"]): it for it in answer["items"]}
        self.assertEqual(sorted(items), [(1, 1), (1, 2), (1, 3)])
        self.assertEqual((items[(1, 2)]["guess"], items[(1, 2)]["doubt"]), (None, "caption"))


@unittest.skipUnless(PACKED, "needs Pillow and the packed recogniser (onnxruntime)")
class DrawnScreenPacked(DrawnScreen, unittest.TestCase):
    @classmethod
    def read(cls, path, captions):
        return localread.read_shot(path, captions, "", lines=captions.line_reader("ru"))


@unittest.skipUnless(RUSSIAN, "needs Pillow and the Russian text recogniser of Windows")
class DrawnScreenWindows(DrawnScreen, unittest.TestCase):
    @classmethod
    def read(cls, path, captions):
        return localread.read_shot(path, captions, RUSSIAN, lines=None)


# --------------------------------------------------------------------------- the recogniser packed into the program
class PackedRecogniser(unittest.TestCase):
    def test_the_letters_of_the_model_are_read_from_its_own_file(self):
        yml = "\n".join(["PostProcess:", "  name: CTCLabelDecode", "  character_dict:", "  - '!'", "  - ''''", "  - $",
                         "  - \\", "  - а", "  - Ё", "Other: 1"])
        self.assertEqual(ppocr.read_dictionary(yml), ["!", "'", "$", "\\", "а", "Ё"])

    @unittest.skipUnless(ppocr.model_dir("ru"), "the model is not in primesets/models")
    def test_the_packed_model_is_complete(self):
        folder = ppocr.model_dir("ru")
        letters = ppocr.read_dictionary((folder / "inference.yml").read_text(encoding="utf-8"))
        self.assertGreater(len(letters), 100)
        self.assertTrue({"Ч", "ё", "й", "Ъ", ":", "1"} <= set(letters))
        self.assertTrue((folder / "LICENSE.txt").is_file() and (folder / "SOURCE.txt").is_file())
        self.assertIsNone(ppocr.model_dir("de"))            # only the Russian client has a packed model

    def test_greedy_decoding_drops_blanks_repeats_and_letters_that_are_not_allowed(self):
        # classes: 0 blank, 1 «a» (Latin), 2 «а», 3 «б», 4 space; steps: a а _ а а _ б  б (space) б
        rows = [[0, .9, .1, 0, 0], [0, .2, .8, 0, 0], [.9, 0, .1, 0, 0], [0, 0, .7, .3, 0], [0, 0, .6, .4, 0],
                [.8, .1, .1, 0, 0], [0, 0, 0, 1, 0], [0, 0, 0, .9, .1], [0, 0, 0, 0, 1], [0, 0, 0, 1, 0]]
        flat = [v for row in rows for v in row]
        self.assertEqual([k for k, _t, _p in ppocr.decode(flat, 10, 5, [0, 1, 2, 3, 4])], [1, 2, 2, 3, 4, 3])
        got = ppocr.decode(flat, 10, 5, [0, 2, 3, 4])       # the Latin twin is not a letter of the caption
        self.assertEqual([(k, t) for k, t, _p in got], [(2, 0), (2, 3), (3, 6), (4, 8), (3, 9)])
        self.assertAlmostEqual(got[0][2], 0.1, places=5)

    def test_words_are_cut_at_the_spaces_with_their_places(self):
        chars = [("Ч", 0, 10, 1), ("е", 10, 20, 1), (":", 20, 25, 1), (" ", 25, 30, 1), ("А", 40, 50, 1), (" ", 50, 60, 1)]
        self.assertEqual(ppocr.words(chars), [("Че:", 0, 25), ("А", 40, 50)])

    def test_a_russian_catalogue_allows_russian_letters_only(self):
        alphabet = localread.Captions(make_catalog()).alphabet()
        self.assertTrue({"М", "м", "Ч", "ё", "Ё", ":", "7"} <= alphabet)
        self.assertFalse({ch for ch in alphabet if "a" <= ch.lower() <= "z"})

    def test_words_run_together_are_parted_at_the_capital_letter(self):
        self.assertEqual(localread.GLUED.sub(" ", "Чертёж: ЛавосПрайм:Нейрооптика"), "Чертёж: Лавос Прайм:Нейрооптика")
        self.assertEqual(localread.GLUED.sub(" ", "Чертёж: Мираж Прайм"), "Чертёж: Мираж Прайм")

    def test_the_second_opinion_is_taken_only_when_it_names_the_same_part(self):
        cap = localread.Captions(make_catalog())
        first = cap.read("Чертёж: Мираж Прайм: Систем")              # the first reading took it for this part
        self.assertTrue(localread._agrees(first, cap.read("Чертёж: Мираж Прайм: Система")))
        self.assertFalse(localread._agrees(first, cap.read("Мираж Прайм: Система")))           # the word lost
        self.assertFalse(localread._agrees(first, cap.read("Чертёж: Мираж Прайм: Каркас")))    # another part
        self.assertTrue(localread._agrees(cap.read("щзх"), cap.read("Васто Прайм: Ствол")))     # the first took it for nothing

    def test_without_the_runtime_the_packed_recogniser_is_simply_not_there(self):
        with mock.patch.object(ppocr, "_runtime", None), mock.patch.object(ppocr, "_runtime_error", None), \
                mock.patch.dict(os.environ, {"PRIMESETS_ORT_DLL": str(Path(tempfile.gettempdir()) / "no-such.dll")}):
            self.assertFalse(ppocr.available("ru"))
            with self.assertRaises(ppocr.OcrError) as caught:
                ppocr.runtime()
            self.assertEqual(caught.exception.code, "unavailable")

    @unittest.skipUnless(PACKED, "needs Pillow and the packed recogniser (onnxruntime)")
    def test_a_line_of_a_caption_is_read(self):
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype("arial.ttf", 30)
        line = Image.new("L", (360, 40), 255)
        ImageDraw.Draw(line).text((4, 32), "Чертёж: Мираж Прайм", font=font, fill=0, anchor="ls")
        reader = localread.Captions(make_catalog()).line_reader("ru")
        got = ppocr.words(reader.read(line))
        self.assertEqual([w for w, _a, _b in got], ["Чертёж:", "Мираж", "Прайм"])
        self.assertTrue(all(0 <= a < b <= 360 for _w, a, b in got))
        self.assertTrue(got[0][2] < got[1][1] and got[1][2] < got[2][1])     # the words stand in order, apart


# --------------------------------------------------------------------------- the item's picture on a caption
def ink(*spans, width=200):
    """The columns of a line's ink: 1 in the spans (from, to)."""
    return [1 if any(a <= x < b for a, b in spans) else 0 for x in range(width)]


def word(text, a, b):
    return (text, a, 0, b - a, 20)


class PictureOnCaption(unittest.TestCase):
    """The item's picture on a caption is told from a lost word (_centred, _picture_above, _fill): a line of 200
    pixels, the middle of the tile at 100, the tile 200 wide."""

    def setUp(self):
        self.cap = localread.Captions(make_catalog())

    def centred(self, words, columns):
        return localread._centred(words, columns, 0, 100, 200, self.cap)

    def test_ink_beside_words_in_the_middle_is_the_picture(self):
        words = [word("м", 10, 18), word("Мираж", 50, 95), word("Прайм", 105, 150)]
        got = self.centred(words, ink((10, 18), (50, 95), (105, 150)))
        self.assertEqual(got, ([words[1], words[2]], 0))            # the scrap goes, nothing is unread

    def test_words_moved_off_the_middle_have_lost_a_word(self):
        # «Чертёж:» at 50-95 was not read: «Прайм» alone stands off the middle
        self.assertIsNone(self.centred([word("Прайм", 105, 150)], ink((50, 95), (105, 150))))

    def test_ink_on_both_sides_is_not_explained_away(self):
        words = [word("Мираж", 55, 95), word("Прайм", 105, 145)]
        self.assertIsNone(self.centred(words, ink((10, 30), (55, 95), (105, 145), (170, 190))))
        # a speck on one side does not count as ink there
        self.assertEqual(self.centred(words, ink((10, 30), (55, 95), (105, 145), (170, 172)))[1], 0)

    def test_a_line_without_a_word_of_the_catalogue_is_left_as_it_is(self):
        self.assertIsNone(self.centred([word("м", 90, 110)], ink((60, 140))))

    def test_a_gap_between_words_stays_unread(self):
        words = [word("Мираж", 30, 70), word("Прайм", 130, 170)]           # something between them was not read
        self.assertEqual(self.centred(words, ink((30, 70), (85, 115), (130, 170)))[1], 30)

    def test_lines_above_a_blueprint_s_caption_are_the_picture(self):
        rows = [[[word(".", 60, 64), word("м", 70, 78)], 150],
                [[word("Чертёж:", 40, 100), word("Мираж", 108, 160)], 3],
                [[word("Прайм:", 50, 100), word("Система", 108, 150)], 0]]
        localread._picture_above(rows, self.cap)
        self.assertEqual(rows[0], [[], 0])
        self.assertEqual(len(rows[1][0]), 2)

    def test_above_any_other_caption_a_lost_blueprint_word_may_stand(self):
        rows = [[[word("м", 70, 78)], 150], [[word("Мираж", 50, 100), word("Прайм:", 108, 160)], 0],
                [[word("Система", 60, 140)], 0]]
        localread._picture_above(rows, self.cap)
        self.assertEqual(rows[0][1], 150)
        # a scrap before the word «Чертёж» on its own line: that line is not the caption's first for sure
        rows = [[[word("м", 70, 78)], 150], [[word("г", 10, 20), word("Чертёж:", 40, 100), word("Мираж", 108, 160)], 9]]
        localread._picture_above(rows, self.cap)
        self.assertEqual(rows[0][1], 150)

    @unittest.skipUnless(shots.have_pillow(), "needs Pillow")
    def test_the_rows_over_and_under_a_line_do_not_thin_its_letters(self):
        from PIL import Image, ImageDraw
        mask = Image.new("L", (100, 40), 255)
        d = ImageDraw.Draw(mask)
        for x in range(0, 100, 4):                                  # the body of the line: half of it ink
            d.rectangle((x, 20, x + 1, 31), fill=0)
        for x in range(0, 100, 25):                                 # tails of the line above, specks of the picture
            d.point((x, 2), fill=0)
            d.point((x, 9), fill=0)
        whole, body = localread._fill(mask, (0, 0, 100, 40), False), localread._fill(mask, (0, 0, 100, 40), True)
        self.assertLess(whole, 0.2)
        self.assertAlmostEqual(body, 0.5, delta=0.02)


# --------------------------------------------------------------------------- doubtful tiles on the review step
class DoubtsOnReview(unittest.TestCase):
    """What the reader was not sure of reaches the user, and only that."""

    def setUp(self):
        clean()
        self.cat = make_catalog()

    def tearDown(self):
        clean()

    def entry(self, name, **more):
        return {"name": name, "count": 1, "blueprint": False, "count_known": True, "shot": "a.png", **more}

    def report(self, *entries):
        return inventory.import_entries(list(entries), self.cat, mode="merge", dry_run=True)

    def test_a_sure_guess_is_taken_without_a_question(self):
        rep = self.report(self.entry("Васто Поайм: ствол", guess="vasto_prime_barrel", count=3, pos=[1, 1]))
        self.assertEqual([(m["slug"], m["count"]) for m in rep["matched"]], [("vasto_prime_barrel", 3)])
        self.assertEqual(rep["review"], [])

    def test_the_guess_obeys_the_blueprint_rule(self):
        # the caption had no «Чертёж»: a built component -- as with a model's reading, it is not counted
        rep = self.report(self.entry("Мираж Прайм: Каркас", guess="mirage_prime_chassis_blueprint", count=2))
        self.assertEqual(rep["matched"], [])
        self.assertEqual([(row["status"], row["slug"]) for row in rep["skipped"]], [("built", "mirage_prime_chassis_blueprint")])
        self.assertEqual(rep["review"], [])
        rep = self.report(self.entry("Чертёж: Мираж Прайм: Каркас", guess="mirage_prime_chassis_blueprint", blueprint=True))
        self.assertEqual([m["slug"] for m in rep["matched"]], ["mirage_prime_chassis_blueprint"])

    def test_a_doubtful_caption_is_shown_with_what_it_was_taken_for(self):
        rep = self.report(self.entry("Миоаж Поайм Каокас", guess="mirage_prime_chassis_blueprint", blueprint=None,
                                     doubt="caption", count=4, pos=[2, 3]))
        self.assertEqual([(m["slug"], m["count"]) for m in rep["matched"]], [("mirage_prime_chassis_blueprint", 4)])
        line, = rep["review"]
        self.assertEqual((line["kind"], line["slug"], line["count"], line["pos"], line["unsure"]),
                         ("check", "mirage_prime_chassis_blueprint", 4, [2, 3], True))
        self.assertIn("сверьте с плиткой", line["note"])

    def test_a_caption_that_gave_no_part_is_never_dropped_in_silence(self):
        # two different tiles came out as «?»: two questions, not one
        rep = self.report(self.entry("?", blueprint=None, doubt="caption", pos=[1, 4]),
                          self.entry("?", blueprint=None, doubt="caption", pos=[2, 5]),
                          self.entry("Форма", pos=[3, 1]))
        self.assertEqual(rep["matched"], [])
        asked = [r for r in rep["review"] if r.get("unsure")]
        self.assertEqual([(r["kind"], r["pos"]) for r in asked], [("unmatched", [1, 4]), ("unmatched", [2, 5])])

    def test_a_built_part_with_a_doubtful_caption_is_asked_about_too(self):
        # «Чертёж» may be among what was not read: "built" is a verdict for a caption that was read
        rep = self.report(self.entry("Мираж Прайм Каркас щзх", guess="mirage_prime_chassis_blueprint", blueprint=False,
                                     doubt="caption", pos=[1, 1]))
        line, = rep["review"]
        self.assertEqual((line["kind"], line["suggestions"][0]["slug"]), ("unmatched", "mirage_prime_chassis_blueprint"))

    def test_a_doubtful_number_is_a_question_about_the_number_only(self):
        rep = self.report(self.entry("Васто Прайм: Ствол", guess="vasto_prime_barrel", doubt="count", count=8, pos=[1, 2]))
        line, = rep["review"]
        self.assertEqual((line["kind"], line["count"]), ("check", 8))
        self.assertIn("проверьте количество", line["note"])
        self.assertNotIn("сверьте с плиткой", line["note"])
        # ...and of a built component nobody asks how many there are
        rep = self.report(self.entry("Мираж Прайм: Каркас", guess="mirage_prime_chassis_blueprint", doubt="count", count=8))
        self.assertEqual(rep["review"], [])

    def test_the_user_s_answers_settle_the_doubts_one_by_one(self):
        job = recognize.Job([], self.cat)
        job.cleanup()
        job._enter_review({"parts": [
            self.entry("Васто Поайм", blueprint=None, doubt="caption+count", count=5, pos=[1, 1]),
            self.entry("Аквасто Прайм: Связь", guess="akvasto_prime_link", doubt="count", count=3, pos=[1, 2])],
            "mastery": [], "notes": [], "dropped_negative_marks": 0, "screens": ["inventory"]})

        def review():
            return job.snapshot()["reports"]["merge"]["review"]

        self.assertEqual(sorted(r["kind"] for r in review()), ["check", "unmatched"])
        job.fix(0, slug="vasto_prime_barrel")                    # the user named the part...
        first = next(r for r in review() if r["entry"] == 0)
        self.assertEqual((first["kind"], first["slug"]), ("check", "vasto_prime_barrel"))
        self.assertIn("проверьте количество", first["note"])    # ...the number is still in question
        self.assertNotIn("сверьте с плиткой", first["note"])
        job.fix(0, count=6)
        job.fix(1, slug="akvasto_prime_link", count=3)           # «Верно»
        self.assertEqual(review(), [])
        self.assertEqual({m["item"]: m["count"] for m in job.snapshot()["reports"]["merge"]["matched"]},
                         {"Васто Прайм: Ствол": 6, "Аквасто Прайм: Связь": 3})

    def test_a_part_known_by_its_slug_gets_the_same_verdict_as_by_its_name(self):
        matcher = Matcher(self.cat)
        for name, slug, blueprint in (("Чертёж: Мираж Прайм: Система", "mirage_prime_systems_blueprint", True),
                                      ("Мираж Прайм: Система", "mirage_prime_systems_blueprint", False),
                                      ("Васто Прайм: Ствол", "vasto_prime_barrel", False)):
            by_name, by_slug = matcher.match(name, blueprint), matcher.judge(slug, blueprint)
            self.assertEqual((by_slug.status, by_slug.slug, by_slug.note), (by_name.status, by_name.slug, by_name.note), name)
        self.assertEqual(matcher.judge("no_such_part", True).status, "unmatched")


# --------------------------------------------------------------------------- who reads
class FakeReader:
    """Stands in for localread.Reader: canned answers by file name."""

    answers: dict = {}

    def __init__(self, catalog):
        self.catalog = catalog

    def read(self, path):
        got = self.answers[Path(path).name]
        if isinstance(got, Exception):
            raise got
        return {"screen": "inventory", "notes": "", "seconds": 0.1, "items": [dict(it) for it in got]}


def tile(name, row, col, count=1, guess=None, blueprint=False, doubt=""):
    return {"name": name, "rank": None, "count": count, "count_visible": count > 1, "cut_top": False,
            "blueprint_word": blueprint, "mastered_label": None, "owned_label": None, "row": row, "col": col,
            "guess": guess, "doubt": doubt}


class ReaderChoice(unittest.TestCase):
    def setUp(self):
        clean()
        self.cat = make_catalog()
        self.inbox = shots.config.SCREENSHOT_DIR
        shutil.rmtree(self.inbox, ignore_errors=True)
        self.inbox.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.inbox, ignore_errors=True)
        clean()

    def ready(self, on=True, reason="no_ocr"):
        st = {"id": "local", "kind": "local", "ready": on, "reason": "" if on else reason, "error": "", "model": "",
              "models": [], "pillow": True, "language": "ru", "installed": ["ru"] if on else [], "tag": "ru" if on else "",
              "engine": "windows" if on else "", "packed": False}
        return mock.patch.object(localread, "status", lambda force=False: dict(st))

    def test_the_setting_is_kept_and_checked(self):
        self.assertEqual(settings.parts_reader(), "")
        for value in ("ai", "local", ""):
            settings.save({"parts_reader": value})
            self.assertEqual(settings.parts_reader(), value)
        settings.save({"parts_reader": "hal9000"})
        self.assertEqual(settings.parts_reader(), "")

    def test_the_built_in_reading_is_the_default_where_it_can_work(self):
        with self.ready(True):
            self.assertEqual(localread.chosen(), "local")
            settings.save({"parts_reader": "ai"})
            self.assertEqual(localread.chosen(), "ai")
        settings.save({"parts_reader": ""})
        with self.ready(False):
            self.assertEqual(localread.chosen(), "ai")           # nothing chosen and it cannot work: the connection reads
            settings.save({"parts_reader": "local"})
            self.assertEqual(localread.chosen(), "local")        # chosen by the user: the dialog says why it cannot

    def test_the_status_names_the_reason(self):
        no_packed = mock.patch.object(ppocr, "available", lambda lang: False)
        with mock.patch.object(winocr, "WINDOWS", False), no_packed:
            self.assertEqual(localread.status(force=True)["reason"], "no_pillow" if not shots.have_pillow() else "no_ocr")
        if not shots.have_pillow():
            return
        with mock.patch.object(winocr, "WINDOWS", True), mock.patch.object(winocr, "languages", lambda: ["en-US"]), no_packed:
            settings.save({"game_language": "ru", "language": "ru"})
            self.assertEqual(localread.status(force=True)["reason"], "no_language")
            settings.save({"game_language": "en"})
            st = localread.status(force=True)
            self.assertEqual((st["ready"], st["tag"], st["engine"]), (True, "en-US", "windows"))
            settings.save({"game_language": "zh"})
            self.assertEqual(localread.status(force=True)["reason"], "unsupported")
        # the packed recogniser reads the Russian client without anything of Windows; other languages still need Windows
        with mock.patch.object(winocr, "WINDOWS", False), mock.patch.object(ppocr, "available", lambda lang: lang == "ru"):
            settings.save({"game_language": "ru"})
            st = localread.status(force=True)
            self.assertEqual((st["ready"], st["engine"], st["tag"]), (True, "paddle", ""))
            settings.save({"game_language": "en"})
            self.assertEqual(localread.status(force=True)["reason"], "no_ocr")
        for reason in ("no_ocr", "no_language", "no_pillow", "unsupported"):
            self.assertEqual(localread.not_ready({"reason": reason}).code, reason)

    def test_the_recogniser_language_is_picked_by_its_tag(self):
        have = ["en-US", "ru", "de-DE", "zh-Hans-CN"]
        self.assertEqual([winocr.pick(lang, have) for lang in ("ru", "en", "de", "fr", "zh")], ["ru", "en-US", "de-DE", None, "zh-Hans-CN"])
        self.assertIsNone(winocr.pick("zh", ["zh-Hant-TW"]))     # the game's Chinese client is the simplified one
        self.assertIsNone(winocr.pick("ru", []))
        self.assertIsInstance(winocr.languages(), list)

    def job(self, answers):
        names = sorted(answers)
        for name in names:
            (self.inbox / name).write_bytes(test_core.Recognition.tiny_png())
        FakeReader.answers = answers
        job = recognize.Job([self.inbox / name for name in names], self.cat)
        with mock.patch.object(localread, "chosen", lambda: "local"), mock.patch.object(localread, "Reader", FakeReader):
            job.run()
        return job

    def test_a_batch_read_by_the_program_itself(self):
        job = self.job({
            "a.png": [tile("Васто Поайм: ствол", 1, 1, count=2, guess="vasto_prime_barrel"),
                      tile("Чертёж: Васто Прайм", 1, 2, guess="vasto_prime_blueprint", blueprint=True),
                      tile("Аквасто Поайм свзь", 1, 3, count=4, guess="akvasto_prime_link", doubt="caption")],
            "b.png": localread.LocalError("not the sell screen", "not_grid"),
        })
        snap = job.snapshot()
        self.assertEqual((snap["state"], snap["reader"]), ("review", "local"))
        self.assertEqual({f["name"]: f["state"] for f in snap["files"]}, {"a.png": "done", "b.png": "error"})
        rep = snap["reports"]["merge"]
        self.assertEqual({m["item"]: m["count"] for m in rep["matched"]},
                         {"Васто Прайм: Ствол": 2, "Васто Прайм (Чертеж)": 1, "Аквасто Прайм: Связь": 4})
        self.assertEqual([(r["kind"], r["pos"]) for r in rep["review"]], [("check", [1, 3])])
        job.fix(2, slug="akvasto_prime_link", count=4)
        job.apply("merge")
        self.assertEqual(inventory.load()["items"], {"akvasto_prime_link": 4, "vasto_prime_barrel": 2, "vasto_prime_blueprint": 1})

    def test_a_reading_that_cannot_work_stops_the_batch_with_its_reason(self):
        job = self.job({"a.png": localread.LocalError("no recogniser", "no_ocr"), "b.png": [], "c.png": []})
        snap = job.snapshot()
        self.assertEqual((snap["state"], snap["error_code"]), ("error", "no_ocr"))

    def test_a_reading_survives_a_restart_with_its_reader(self):
        job = self.job({"a.png": [tile("Васто Прайм: Ствол", 1, 1, guess="vasto_prime_barrel", doubt="count", count=3)]})
        self.assertEqual(job.snapshot()["state"], "review")
        back = recognize.restore_pending(self.cat)
        self.assertIsNotNone(back)
        snap = back.snapshot()
        self.assertEqual((snap["reader"], [r["kind"] for r in snap["reports"]["merge"]["review"]]), ("local", ["check"]))

    def test_the_page_is_told_who_reads_and_the_choice_is_checked(self):
        state = server.AppState.__new__(server.AppState)        # the two methods used here need none of its machinery
        with self.ready(True):
            payload = server.settings_payload()
            self.assertEqual((payload["parts_reader"], payload["parts_reader_now"], payload["local"]["ready"]), ("", "local", True))
        with self.assertRaises(ValueError):
            server.change_settings(state, {"parts_reader": "hal9000"})
        with self.ready(False, "no_language"):
            out = server.change_settings(state, {"parts_reader": "local"})
            self.assertEqual((out["parts_reader"], out["parts_reader_now"], out["local"]["reason"]), ("local", "local", "no_language"))
            out = server.change_settings(state, {"parts_reader": ""})
            self.assertEqual((out["parts_reader"], out["parts_reader_now"]), ("", "ai"))


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
import os
import sys
import tempfile

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from berea.app import BereaApp, display_width
from berea.books import make_bcv, parse_range
from berea.crypto import (
    DEFAULT_SCRYPT_P,
    DEFAULT_SCRYPT_R,
    SALT_LEN,
    InvalidPassphraseError,
    atomic_write_vault,
    decrypt_vault_with_passphrase,
    derive_key,
    encrypt_vault,
)
from berea.db import StudyDB
from berea.editor import TextEditor
from berea.scholar import expand_morphology, greek_to_translit, match_english_word_to_orig


def test_books():
    assert parse_range("Rom 8:1-11") == (45008001, 45008011, "Romans 8:1-11")
    assert parse_range("Gen 1:1-2:3")[:2] == (1001001, 1002003)
    assert parse_range("Jude 5-10")[:2] == (65001005, 65001010)
    assert parse_range("Rom 0") is None
    assert parse_range("Rom 8:0") is None
    assert parse_range("Rom 8:1000") is None


def test_db_overlaps_and_defaults():
    db = StudyDB()
    assert db.get_setting("auto_lock_minutes") == "180"
    db.create_note("Ezekiel 1:1-14", 26001001, 26001014, title="First", body="alpha")
    db.create_note("Ezekiel 1:21-28", 26001021, 26001028, title="Tail", body="beta")
    db.create_note("Ezekiel 1:10-12", 26001010, 26001012, title="Faces", body="gamma")
    n_full = db.create_note("Ezekiel 1", 26001001, 26001999, title="Whole", body="delta")

    view_bcvs = [make_bcv(26, 1, v) for v in range(7, 22)]
    hits = db.notes_for_range(26001007, 26001021, verse_bcvs=view_bcvs)
    assert [(h["title"], h["_relation"], h["_overlap_count"]) for h in hits] == [
        ("Faces", "inside", 3),
        ("Whole", "contains", 15),
        ("First", "partial", 8),
        ("Tail", "partial", 1),
    ]

    ch_bcvs = [make_bcv(26, 1, v) for v in range(1, 29)]
    ch_hits = db.notes_for_range(26001001, 26001028, verse_bcvs=ch_bcvs, is_full_chapter=True)
    assert ch_hits[0]["id"] == n_full["id"] and ch_hits[0]["_relation"] == "exact"

    dots = db.annotated_bcvs_in_range(26001007, 26001021, view_bcvs)
    assert dots[26001010] == 3 and dots[26001021] == 2

    db.create_note("Romans 8:1", 45008001, 45008001, title="İman", body="grace")
    assert len(db.list_notes("iman")) == 1

    # Round-trip export/import preserves notes
    blob = db.export_to_bytes()
    db2 = StudyDB()
    db2.load_from_bytes(blob)
    assert len(db2.list_notes()) == 5
    db.close()
    db2.close()


def test_crypto():
    salt = os.urandom(SALT_LEN)
    kdf = {"n": 2 ** 14, "r": DEFAULT_SCRYPT_R, "p": DEFAULT_SCRYPT_P}
    key = derive_key("test-passphrase", salt, **kdf)
    enc = encrypt_vault(b"secret-payload", key, salt, kdf)
    plain, _, _, _ = decrypt_vault_with_passphrase(enc, "test-passphrase")
    assert plain == b"secret-payload"
    try:
        decrypt_vault_with_passphrase(enc, "wrong-passphrase")
        raise AssertionError("Expected InvalidPassphraseError")
    except InvalidPassphraseError:
        pass
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "vault.enc")
        atomic_write_vault(p, enc)
        assert open(p, "rb").read() == enc
        atomic_write_vault(p, enc + b"x")
        assert os.path.isfile(p + ".bak")


def test_editor_and_ui_helpers():
    ed = TextEditor("Intro")
    ed.insert_char(" ")
    ed.insert_text_block("quote\nline2")
    assert ed.get_text() == "Intro quote\nline2"
    assert ed.undo() is True
    assert ed.get_text() == "Intro "
    assert ed.redo() is True
    assert ed.get_text() == "Intro quote\nline2"

    assert display_width("abc") == 3
    assert display_width("e\u0301") == 1
    assert display_width("中文") == 4

    app = BereaApp()
    lines = app._format_lexicon_lines(
        "1) to be 1a) (Qal) 1a1) x 1a2b) y 1a2b1) z 1a2b2) w", 72
    )
    assert any(l.startswith("        1a2b1)") for l in lines)
    assert any(l.startswith("        1a2b2)") for l in lines)


def test_scholar_helpers():
    assert greek_to_translit("λόγος") == "logos"
    assert greek_to_translit("αὐτοῦ,") == "autou"
    assert expand_morphology("P-GSM") == "Personal Pronoun · Genitive Singular Masculine"
    assert expand_morphology("P-1NS") == "Personal Pronoun · 1p Nominative Singular"
    assert expand_morphology("PREP") == "Preposition"
    assert expand_morphology("CONJ") == "Conjunction"
    assert expand_morphology("ADV") == "Adverb"
    assert expand_morphology("PRT-N") == "Particle (Negative)"
    assert expand_morphology("D-NSM") == "Demonstrative Pronoun · Nominative Singular Masculine"
    assert expand_morphology("C-GPM") == "Reciprocal Pronoun · Genitive Plural Masculine"
    assert expand_morphology("F-3GSM") == "Reflexive Pronoun · 3p Genitive Singular Masculine"
    assert expand_morphology("S-1SNSM") == "Possessive Pronoun · 1p Sg Nominative Singular Masculine"
    assert expand_morphology("V-2AAI-3S") == "Verb · 2nd Aorist Active Indicative · 3p Singular"
    assert "Verb" in expand_morphology("V-PAI-3S")
    assert "Noun" in expand_morphology("HNcmsa")
    words = [
        {"eng_ctx": "In the beginning", "gloss": "beginning"},
        {"eng_ctx": "God", "gloss": "God"},
    ]
    assert match_english_word_to_orig(words, "God", 2, 5) == 1


def test_turkish_support():
    from berea.books import format_range
    from berea.setup_data import _parse_turkish_json

    assert parse_range("Yuhanna 4:1-42")[:2] == (43004001, 43004042)
    assert parse_range("1. Korintliler 13:1-13")[:2] == (46013001, 46013013)
    assert parse_range("İbraniler 11:1")[:2] == (58011001, 58011001)
    assert parse_range("Hezekiel 1:1-14")[:2] == (26001001, 26001014)
    assert format_range(43004001, 43004042, lang="tr") == "Yuhanna 4:1-42"

    db = StudyDB()
    en_n = db.create_note("John 4:1-42", 43004001, 43004042, title="EN note", body="Grace", notebook="LSB")
    tr_n = db.create_note("Yuhanna 4:1-42", 43004001, 43004042, title="TR notu", body="Lütuf", notebook="TR")
    assert len(db.list_notes(notebook="LSB")) == 1
    assert len(db.list_notes(notebook="TR")) == 1
    assert db.list_notes(notebook="LSB")[0]["id"] == en_n["id"]
    assert db.list_notes(notebook="TR")[0]["id"] == tr_n["id"]
    assert db.count_notes("LSB") == 1 and db.count_notes("TR") == 1

    blob = db.export_to_bytes()
    db2 = StudyDB()
    db2.load_from_bytes(blob)
    assert db2.list_notes(notebook="LSB")[0]["title"] == "EN note"
    assert db2.list_notes(notebook="TR")[0]["title"] == "TR notu"

    md = db2.export_markdown()
    assert "# Berea Bible Study Notes (LSB)" in md
    assert "# Berea Kutsal Kitap Notları (TR)" in md
    db.close()
    db2.close()

    gb = {"books": [{"nr": 43, "chapters": [{"chapter": 3, "verses": [{"verse": 16, "text": "Tanrı dünyayı"}]}]}]}
    assert _parse_turkish_json(gb) == [("TR", 43003016, 43, 3, 16, "Tanrı dünyayı")]
    tb = [{"abbrev": "gn", "chapters": [["Başlangıçta"]]}]
    assert _parse_turkish_json(tb) == [("TR", 1001001, 1, 1, 1, "Başlangıçta")]
    bl = [{"book": 19, "chapter": 23, "verse": 1, "text": "RAB çobanımdır"}]
    assert _parse_turkish_json(bl) == [("TR", 19023001, 19, 23, 1, "RAB çobanımdır")]


if __name__ == "__main__":
    test_books()
    test_db_overlaps_and_defaults()
    test_crypto()
    test_editor_and_ui_helpers()
    test_scholar_helpers()
    test_turkish_support()
    from berea.setup_data import _parse_turntb_osis_imp
    from berea.scholar import match_turkish_word_to_orig_group
    sample_imp = (
        "$$$Genesis 1:1\n"
        '<div type="x-milestone" sID="pv1"/><title>Dünyanın Yaratılışı</title>'
        '<note n="" type="crossReference"><reference type="annotateRef">1:1</reference> '
        '<reference>Yu.1:1-3; İbr.11:3</reference></note> '
        "Başlangıçta Tanrı<index index=\"Glossary\" level1=\"Tanrı\"/> göğü ve yeri yarattı.\n"
        "$$$John 4:1\n"
        "<title>İsa ile Samiriyeli Kadın</title>Ferisiler, İsa'nın Yahya'dan duydular.\n"
        "$$$John 4:2\n"
        "<title>İsa ile Samiriyeli Kadın</title>Ferisiler, İsa'nın Yahya'dan duydular.\n"
    )
    vs, hs, fns, xrs = _parse_turntb_osis_imp(sample_imp)
    assert len(vs) == 3 and "Tanrı" in vs[0][5] and "index" not in vs[0][5]
    assert len(hs) == 2 and hs[0][2] == "Dünyanın Yaratılışı" and hs[1][2] == "İsa ile Samiriyeli Kadın"
    assert len(xrs) == 2 and xrs[0][2:4] == (43001001, 43001003) and xrs[1][2:4] == (58011003, 58011003)

    wv = [
        (0, [{"eng_ctx": "Pharisees", "gloss": "Pharisee"}, {"eng_ctx": "Jesus", "gloss": "Jesus"}]),
        (2, [{"eng_ctx": "Judea", "gloss": "Judea"}, {"eng_ctx": "Galilee", "gloss": "Galilee"}]),
    ]
    assert match_turkish_word_to_orig_group(wv, "İsa'nın", 1, 10) == (0, 1)
    assert match_turkish_word_to_orig_group(wv, "Celile'ye", 9, 10) == (2, 1)

    # Regression: trailing <title> after verse 4:42 prose must attach to 4:43 (trailing_heading_test)
    imp_trail = (
        "$$$John 4:42\n"
        "Bunlar kadına biliyoruz dedi.<title>Bir Memurun Oğlu İyileştiriliyor</title>\n"
        "$$$John 4:43\n"
        "Bu iki günden sonra İsa oradan ayrılıp Celile'ye gitti.\n"
    )
    _vs, _hs, _fns, _xrs = _parse_turntb_osis_imp(imp_trail)
    assert _hs == [("TR", 43004043, "Bir Memurun Oğlu İyileştiriliyor")], f"Bad trailing heading: {_hs}"

    print("All Berea smoke tests PASSED!")

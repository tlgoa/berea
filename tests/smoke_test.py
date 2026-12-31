#!/usr/bin/env python3
import json
import os
import re
import sys
import tempfile
import zlib

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)

from berea.app import BereaApp, display_width
from berea.books import format_range, make_bcv, parse_range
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
from berea.scholar import (
    expand_morphology,
    greek_to_translit,
    match_english_word_to_orig,
    match_turkish_word_to_orig_group,
)
from berea.setup_data import (
    _parse_osis_xml_file,
    _parse_turkish_json,
    _parse_turntb_osis_imp,
)


def test_books():
    assert parse_range("Rom 8:1-11") == (45008001, 45008011, "Romans 8:1-11")
    assert parse_range("Gen 1:1-2:3")[:2] == (1001001, 1002003)
    assert parse_range("Jude 5-10")[:2] == (65001005, 65001010)
    assert parse_range("Yuhanna 4:1-42")[:2] == (43004001, 43004042)
    assert parse_range("1. Korintliler 13:1-13")[:2] == (46013001, 46013013)
    assert parse_range("İbraniler 11:1")[:2] == (58011001, 58011001)
    assert format_range(43004001, 43004042, lang="tr") == "Yuhanna 4:1-42"
    assert parse_range("Rom 0") is None
    assert parse_range("Rom 8:0") is None
    assert parse_range("Rom 8:1000") is None


def test_db_overlaps_and_legacy_merge():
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
    db.close()

    # Verify lossless migration from legacy schema v2 (separate notes + notes_tr -> unified notes)
    legacy_v2 = {
        "schema": 2,
        "settings": {"auto_lock_minutes": "180"},
        "notes": [
            {
                "id": "en1",
                "passage_ref": "John 4:1-42",
                "start_bcv": 43004001,
                "end_bcv": 43004042,
                "created_at": "2026-12-20T10:00:00",
                "updated_at": "2026-12-20T10:00:00",
                "title": "EN Study",
                "body": "Living water",
                "study_type": "",
                "tags": "",
            }
        ],
        "notes_tr": [
            {
                "id": "tr1",
                "passage_ref": "Yuhanna 4:1-42",
                "start_bcv": 43004001,
                "end_bcv": 43004042,
                "created_at": "2026-12-29T10:00:00",
                "updated_at": "2026-12-29T10:00:00",
                "title": "TR Çalışma",
                "body": "Yaşam suyu",
                "study_type": "",
                "tags": "",
            }
        ],
    }
    blob_v2 = zlib.compress(json.dumps(legacy_v2).encode("utf-8"))
    db_mig = StudyDB()
    db_mig.load_from_bytes(blob_v2)
    assert db_mig.merged_legacy_tr == 1
    assert db_mig.count_notes() == 2
    out_v3 = json.loads(zlib.decompress(db_mig.export_to_bytes()).decode("utf-8"))
    assert out_v3["schema"] == 3 and "notes_tr" not in out_v3 and len(out_v3["notes"]) == 2
    md = db_mig.export_markdown()
    assert "EN Study" in md and "TR Çalışma" in md
    db_mig.close()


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


def test_scholar_and_importers():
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
    assert expand_morphology("V-RPP-GSN") == "Verb · Perfect Passive Participle · Genitive Singular Neuter"
    eph37_mock = [
        {"strongs": "G2316", "eng_ctx": "of God", "gloss": "God", "morph": "N-GSM"},
        {"strongs": "G5485", "eng_ctx": "grace", "gloss": "grace", "morph": "N-GSF"},
    ]
    # Even with noisy SimAlign tag G2316, literal word "grace" MUST pick G5485!
    assert match_english_word_to_orig(eph37_mock, "grace", 14, 25, hint_strongs=["G2316"]) == 1
    efe39_mock = [
        {"strongs": "G3622", "eng_ctx": "administration", "gloss": "management", "morph": "N-NSF"},
        {"strongs": "G0613", "eng_ctx": "hidden", "gloss": "to conceal", "morph": "V-RPP-GSN"},
    ]
    assert match_turkish_word_to_orig_group([(0, efe39_mock)], "gizli", 10, 20) == (0, 1)
    assert "Verb" in expand_morphology("V-PAI-3S")
    assert "Noun" in expand_morphology("HNcmsa")

    words = [
        {"eng_ctx": "In the beginning", "gloss": "beginning"},
        {"eng_ctx": "God", "gloss": "God"},
    ]
    assert match_english_word_to_orig(words, "God", 2, 5) == 1

    wv = [
        (0, [{"eng_ctx": "Pharisees", "gloss": "Pharisee"}, {"eng_ctx": "Jesus", "gloss": "Jesus"}]),
        (2, [{"eng_ctx": "Judea", "gloss": "Judea"}, {"eng_ctx": "Galilee", "gloss": "Galilee"}]),
    ]
    assert match_turkish_word_to_orig_group(wv, "İsa'nın", 1, 10) == (0, 1)
    assert match_turkish_word_to_orig_group(wv, "Celile'ye", 9, 10) == (2, 1)

    # TurNTB trailing heading shift regression test
    imp_trail = (
        "$$$John 4:42\n"
        "Bunlar kadına biliyoruz dedi.<title>Bir Memurun Oğlu İyileştiriliyor</title>\n"
        "$$$John 4:43\n"
        "Bu iki günden sonra İsa oradan ayrılıp Celile'ye gitti.\n"
    )
    _vs, _hs, _fns, _xrs = _parse_turntb_osis_imp(imp_trail)
    assert _hs == [("TR", 43004043, "Bir Memurun Oğlu İyileştiriliyor")]

    # Generic custom JSON importer (nested testament -> book -> chapter -> verse)
    assert parse_range("4 Maccabees 18:19")[:2] == (83018019, 83018019)
    assert parse_range("Sir 1:1-5")[:2] == (71001001, 71001005)
    sample_xml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<osis xmlns="http://www.bibletechnologies.net/2003/OSIS/namespace">'
        '<osisText osisIDWork="NRSVue" xml:lang="en">'
        '<header><work osisWork="NRSVue"><title>NRSVue</title></work></header>'
        '<div type="book" osisID="John"><chapter osisID="John.1">'
        '<title type="section">The Word Became Flesh</title>'
        '<verse osisID="John.1.1">In the <w lemma="strong:G0746">beginning</w> was the <w lemma="strong:G3056">Word</w>'
        '<note n="a" type="study">Or <hi type="italic">Logos</hi></note>'
        '<note type="crossReference"><reference osisRef="Gen.1.1">Genesis 1:1</reference></note>.</verse>'
        '</chapter></div>'
        '<div type="book" osisID="4Macc"><chapter osisID="4Macc.18">'
        '<verse osisID="4Macc.18.19">The <divineName>Lord</divineName> lives.</verse>'
        '</chapter></div></osisText></osis>'
    )
    with tempfile.NamedTemporaryFile("w", suffix=".xml", delete=False, encoding="utf-8") as tf:
        tf.write(sample_xml)
        txp = tf.name
    try:
        ovs, ohs, ofns, oxrs, osts = _parse_osis_xml_file(txp, code="NRSVUE", lang="en")
    finally:
        os.unlink(txp)
    assert len(ovs) == 2 and "LORD" in ovs[1][5]
    assert ohs == [("NRSVUE", 43001001, "The Word Became Flesh")]
    assert ofns == [("NRSVUE", 43001001, "Or Logos")]
    assert oxrs[0][:4] == ("NRSVUE", 43001001, 1001001, 1001001)
    assert ("NRSVUE", 43001001, 2, "G0746") in osts and ("NRSVUE", 43001001, 5, "G3056") in osts

    gb = {"books": [{"nr": 43, "chapters": [{"chapter": 3, "verses": [{"verse": 16, "text": "Tanrı dünyayı"}]}]}]}
    assert _parse_turkish_json(gb) == [("TR", 43003016, 43, 3, 16, "Tanrı dünyayı")]


if __name__ == "__main__":
    test_books()
    test_db_overlaps_and_legacy_merge()
    test_crypto()
    test_editor_and_ui_helpers()
    test_scholar_and_importers()
    from berea.setup_data import _clean_net_symbols
    assert _clean_net_symbols("Ì66c,75 Ë13 Ï") == "P66c,75 f13 Maj"
    # Base Strongs matching (H3068 <-> H3068G)
    assert re.sub(r"^([GH]\d+).*", r"\1", re.sub(r"^([GH])0*(\d+)", r"\1\2", "H3068G")) == "H3068"
    print("All Berea smoke tests PASSED!")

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
    assert db.get_setting("auto_lock_minutes") == "0"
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


if __name__ == "__main__":
    test_books()
    test_db_overlaps_and_defaults()
    test_crypto()
    test_editor_and_ui_helpers()
    test_scholar_helpers()
    print("All Berea smoke tests PASSED!")

import curses
import locale
import os
import re
import shlex
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import termios
import textwrap
import time
import unicodedata
from datetime import datetime
from typing import Dict, List, Optional, Tuple

from .books import format_bcv, format_range, make_bcv, parse_range, split_bcv
from .crypto import (
    DEFAULT_SCRYPT_N,
    DEFAULT_SCRYPT_P,
    DEFAULT_SCRYPT_R,
    SALT_LEN,
    CorruptVaultError,
    InvalidPassphraseError,
    atomic_write_vault,
    decrypt_vault_with_passphrase,
    derive_key,
    encrypt_vault,
    passphrase_strength,
    zero_bytearray,
)
from .db import STUDY_TYPES, StudyDB, word_count
from .editor import TextEditor
from .langtools import LanguageAssistant, tr_lower
from .scholar import (
    ScholarStore,
    expand_morphology,
    match_english_word_to_orig,
    match_turkish_word_to_orig_group,
    translate_gloss_to_tr,
)

def _default_berea_dir() -> str:
    env_dir = os.environ.get("BEREA_DATA_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return os.path.join(os.path.expanduser(xdg), "berea")
    return os.path.expanduser("~/.local/share/berea")


BEREA_DIR = _default_berea_dir()
VAULT_PATH = os.path.join(BEREA_DIR, "vault.enc")


def char_display_width(ch: str) -> int:
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("F", "W"):
        return 2
    return 1


def display_width(text: str) -> int:
    if not text:
        return 0
    if text.isascii():
        return len(text)
    return sum(char_display_width(ch) for ch in text)


def truncate_display(text: str, max_cols: int) -> str:
    if max_cols <= 0:
        return ""
    out: List[str] = []
    width = 0
    for ch in text:
        cw = char_display_width(ch)
        if width + cw > max_cols:
            break
        out.append(ch)
        width += cw
    return "".join(out)


def wipe_terminal_scrollback() -> None:
    try:
        sys.stdout.write("\033[3J\033[H\033[2J")
        sys.stdout.flush()
    except Exception:
        pass


class BereaApp:
    def __init__(self, vault_path: str = VAULT_PATH, session_auto_lock: Optional[int] = None) -> None:
        self.vault_path = vault_path
        self.session_auto_lock = session_auto_lock
        self.db: Optional[StudyDB] = None
        self.scholar = ScholarStore()
        self.key: Optional[bytearray] = None
        self.salt: bytes = b""
        self.kdf_params: Dict[str, int] = {
            "n": DEFAULT_SCRYPT_N,
            "r": DEFAULT_SCRYPT_R,
            "p": DEFAULT_SCRYPT_P,
        }

        self.state = "LOCKED"  # SETUP | LOCKED | WORKSPACE
        self.focus = "SCRIPTURE"  # SCRIPTURE | NOTES | WRITE
        self.layout_mode = "SPLIT"  # SPLIT | FOCUS_NOTES | FOCUS_SCRIPTURE
        self.running = True

        # Scripture state
        self.start_bcv: int = 45_008_001
        self.end_bcv: int = 45_008_011
        self.active_trans: str = "LSB"
        self.passage_ref: str = "Romans 8:1-11"
        self.verses: List[dict] = []
        self.headings: Dict[int, str] = {}
        self.footnotes: Dict[int, List[str]] = {}
        self.selected_verse_idx: int = 0
        self.scripture_scroll: int = 0
        self._manual_scroll: bool = False
        self._last_scripture_max_scroll: int = 0
        self.annotated_bcvs: Dict[int, int] = {}
        self._verse_groups: List[Tuple[int, int]] = []
        self._tr_gloss_cache: Dict[str, str] = {}

        # Toggles on left pane
        self.show_headings: bool = True
        self.show_footnotes: bool = True
        self.hide_verse_nums: bool = False
        self.selected_word_idx: int = -1
        self.drawer_mode: str = "OFF"  # OFF | LEXICON | XREF
        self.drawer_words: List[dict] = []
        self.drawer_word_idx: int = 0
        self.drawer_xrefs: List[dict] = []
        self.drawer_xref_idx: int = 0
        self.drawer_scroll: int = 0

        # Notes state
        self.passage_notes: List[dict] = []
        self.note_idx: int = 0
        self.current_note: Optional[dict] = None
        self.draft_title: str = ""
        self.draft_type: str = ""
        self.editor = TextEditor("")
        self.lang = LanguageAssistant()
        self._comp_state: Optional[Tuple[int, int, str, List[str], int]] = None

        # Timers & UI
        self.last_activity: float = time.monotonic()
        self.last_edit: float = 0.0
        self.toast_msg: str = ""
        self.toast_until: float = 0.0
        self._needs_render: bool = True
        self._last_clock_min: str = ""
        self._desired_beam: bool = False
        self._last_cursor_pref: str = ""
        self._signal_exit: bool = False
        self._lock_warned: bool = False

        # Auth state
        self.pw_buf: str = ""
        self.pw_confirm_buf: str = ""
        self.setup_step: int = 0
        self.lock_message: str = ""
        self.failed_attempts: int = 0
        self.cooldown_until: float = 0.0

        # Colors
        self.c_normal = 0
        self.c_muted = 0
        self.c_accent = 0
        self.c_warm = 0
        self.c_select = 0
        self.c_alert = 0
        self.c_title = 0
        self.stdscr = None

    # ---- Cursor Styling ----

    def _cursor_pref(self) -> str:
        if self.db:
            return self.db.get_setting("cursor_style", "blinking_beam")
        return "blinking_beam"

    def _emit_cursor_style(self, writing: bool, force: bool = False) -> None:
        pref = self._cursor_pref()
        if not force and writing == self._desired_beam and (not writing or pref == self._last_cursor_pref):
            return
        try:
            if not writing:
                sys.stdout.write("\033[0 q\033]50;CursorShape=0\x07")
                sys.stdout.flush()
                return
            if pref == "steady_beam":
                seq = "\033[6 q\033[?12l\033]50;CursorShape=1\x07\033]50;BlinkingCursorEnabled=0\x07"
            elif pref == "steady_block":
                seq = "\033[2 q\033[?12l\033]50;CursorShape=0\x07\033]50;BlinkingCursorEnabled=0\x07"
            elif pref == "blinking_block":
                seq = "\033[1 q\033[?12h\033]50;CursorShape=0\x07\033]50;BlinkingCursorEnabled=1\x07"
            else:
                seq = "\033[5 q\033[?12h\033]50;CursorShape=1\x07\033]50;BlinkingCursorEnabled=1\x07"
            sys.stdout.write(seq)
            sys.stdout.flush()
            self._last_cursor_pref = pref
        except Exception:
            pass

    # ---- Persistence & Security ----

    def _set_toast(self, msg: str, seconds: float = 2.6) -> None:
        self.toast_msg = msg
        self.toast_until = time.monotonic() + seconds
        self._needs_render = True

    def _save_active_note_to_db(self) -> None:
        if not self.db:
            return
        body = self.editor.get_text()
        if self.current_note is None:
            # Only create DB record if user actually wrote something or set heading/type
            if not (body.strip() or self.draft_title.strip() or self.draft_type):
                self.editor.dirty = False
                return
            created = self.db.create_note(
                passage_ref=self.passage_ref,
                start_bcv=self.start_bcv,
                end_bcv=self.end_bcv,
                title=self.draft_title,
                body=body,
                study_type=self.draft_type,
            )
            self.current_note = created
            self.editor.dirty = False
            self.lang.learn_from_texts([body, self.draft_title])
        elif self.editor.dirty:
            updated = self.db.update_note(
                self.current_note["id"],
                body,
                title=self.draft_title,
                study_type=self.draft_type,
            )
            if updated:
                self.current_note = updated
            self.editor.dirty = False
            self.lang.learn_from_texts([body, self.draft_title])

    def _persist_vault(self) -> bool:
        if not self.db or not self.key:
            return False
        self._save_active_note_to_db()
        self.db.set_setting("last_start_bcv", str(self.start_bcv))
        self.db.set_setting("last_end_bcv", str(self.end_bcv))
        self.db.set_setting("last_ref", self.passage_ref)
        self.db.set_setting("last_trans", self.active_trans)
        payload = self.db.export_to_bytes()
        blob = encrypt_vault(payload, self.key, self.salt, self.kdf_params)
        atomic_write_vault(self.vault_path, blob)
        return True

    def _refresh_annotated_bcvs(self) -> None:
        if not self.db or not self.verses:
            self.annotated_bcvs = {}
            return
        self.annotated_bcvs = self.db.annotated_bcvs_in_range(
            self.start_bcv, self.end_bcv, [v["bcv"] for v in self.verses]
        )

    def _lock_vault(self, reason: str = "Vault locked.") -> None:
        try:
            if self.db and self.key:
                self._persist_vault()
        except Exception:
            pass
        if self.db:
            self.db.close()
            self.db = None
        if self.key:
            zero_bytearray(self.key)
            self.key = None
        self.passage_notes = []
        self.annotated_bcvs = {}
        self.current_note = None
        self.draft_title = ""
        self.draft_type = ""
        self.editor.set_text("")
        self._comp_state = None
        self.pw_buf = ""
        self._lock_warned = False
        self.state = "LOCKED"
        self.lock_message = reason
        self._emit_cursor_style(False, force=True)
        wipe_terminal_scrollback()

    def _unlock_with_passphrase(self, passphrase: str) -> None:
        with open(self.vault_path, "rb") as f:
            blob = f.read()
        plaintext, key, salt, kdf_params = decrypt_vault_with_passphrase(blob, passphrase)
        db = StudyDB()
        try:
            db.load_from_bytes(plaintext)
        except Exception:
            db.close()
            zero_bytearray(key)
            raise CorruptVaultError("Vault payload could not be parsed.")
        self.db = db
        self.key = key
        self.salt = salt
        self.kdf_params = kdf_params
        self.failed_attempts = 0
        self.cooldown_until = 0.0
        self.lock_message = ""
        self.state = "WORKSPACE"
        self._post_unlock_open()

    def _create_new_vault(self, passphrase: str) -> None:
        salt = os.urandom(SALT_LEN)
        kdf_params = {"n": DEFAULT_SCRYPT_N, "r": DEFAULT_SCRYPT_R, "p": DEFAULT_SCRYPT_P}
        key = derive_key(passphrase, salt, **kdf_params)
        db = StudyDB()
        self.db = db
        self.key = key
        self.salt = salt
        self.kdf_params = kdf_params
        self._persist_vault()
        self.state = "WORKSPACE"
        self._post_unlock_open()
        self._set_toast("Encrypted Berea vault created.", 3.5)

    def _post_unlock_open(self) -> None:
        assert self.db is not None
        all_notes = self.db.list_notes()
        self.lang.learn_from_texts([f"{n['title']} {n['body']}" for n in all_notes])
        saved_trans = self.db.get_setting("last_trans", "LSB").upper()
        self.active_trans = saved_trans if self.scholar.has_translation(saved_trans) else "LSB"
        sb = int(self.db.get_setting("last_start_bcv", "45008001"))
        eb = int(self.db.get_setting("last_end_bcv", "45008011"))
        ref = self.db.get_setting("last_ref", format_range(sb, eb, lang=self._trans_lang()))
        self._load_passage(sb, eb, ref)
        if self.db.merged_legacy_tr > 0:
            self._persist_vault()
            self._set_toast(f"Merged {self.db.merged_legacy_tr} legacy TR note(s) into unified vault!", 4.5)
        has_bible, _, _, has_lex, _ = self.scholar.status_summary()
        if has_bible and not has_lex:
            self._set_toast("Tip: run 'berea --setup' for Greek/Hebrew lexicon & headings", 4.5)

    # ---- Passage & Note Loading ----

    def _trans_lang(self) -> str:
        return self.scholar.translation_lang(self.active_trans)

    def _switch_translation(self) -> None:
        avail = self.scholar.available_translations()
        if len(avail) <= 1:
            self._set_toast("Add translations with --setup-tr or --add-trans", 3.5)
            return
        cur_i = avail.index(self.active_trans) if self.active_trans in avail else 0
        target = avail[(cur_i + 1) % len(avail)]
        if self.db:
            self._persist_vault()
        cur_bcv = None
        if self.verses and 0 <= self.selected_verse_idx < len(self.verses):
            cur_bcv = self.verses[self.selected_verse_idx]["bcv"]
        keep_note_id = self.current_note["id"] if self.current_note else None
        self.active_trans = target
        self._load_passage(
            self.start_bcv,
            self.end_bcv,
            focus_bcv=cur_bcv,
            select_note_id=keep_note_id,
        )
        if self.db:
            self._persist_vault()
        tname = self.scholar.translation_name(target)
        self._set_toast(f"Translation: {target} · {tname}", 2.4)

    def _load_passage(
        self,
        start_bcv: int,
        end_bcv: int,
        label: Optional[str] = None,
        focus_bcv: Optional[int] = None,
        select_note_id: Optional[str] = None,
    ) -> None:
        if self.db and (self.editor.dirty or (self.current_note is None and self.editor.get_text().strip())):
            self._persist_vault()

        lang = self._trans_lang()
        self.verses = self.scholar.get_verses(start_bcv, end_bcv, trans=self.active_trans)
        if self.verses:
            real_start = self.verses[0]["bcv"]
            real_end = self.verses[-1]["bcv"]
            self.start_bcv = real_start
            self.end_bcv = real_end
            self.passage_ref = label or format_range(real_start, real_end, lang=lang)
        else:
            self.start_bcv = start_bcv
            self.end_bcv = end_bcv
            self.passage_ref = label or format_range(start_bcv, end_bcv, lang=lang)

        self.headings = self.scholar.get_headings(
            self.start_bcv, self.end_bcv, trans=self.active_trans
        )
        self.footnotes = self.scholar.get_footnotes(
            self.start_bcv, self.end_bcv, trans=self.active_trans
        )
        self._verse_groups = []
        self.scripture_scroll = 0
        self._manual_scroll = False
        self._last_scripture_max_scroll = 0
        self.selected_verse_idx = 0
        self.selected_word_idx = -1
        if focus_bcv and self.verses:
            for i, v in enumerate(self.verses):
                if v["bcv"] >= focus_bcv:
                    self.selected_verse_idx = i
                    break
        self._refresh_drawer_data()
        self._load_notes_for_current_passage(select_note_id=select_note_id)

    def _load_notes_for_current_passage(self, select_note_id: Optional[str] = None) -> None:
        if not self.db:
            return
        verse_bcvs = [v["bcv"] for v in self.verses]
        full_ch = self.scholar.is_full_chapter(
            self.start_bcv, self.end_bcv, trans=self.active_trans
        )
        self.passage_notes = self.db.notes_for_range(
            self.start_bcv,
            self.end_bcv,
            verse_bcvs=verse_bcvs,
            is_full_chapter=full_ch,
            lang=self._trans_lang(),
        )
        self._refresh_annotated_bcvs()
        self.note_idx = 0
        if select_note_id:
            for i, n in enumerate(self.passage_notes):
                if n["id"] == select_note_id:
                    self.note_idx = i
                    break
        if self.passage_notes:
            self._activate_note(self.passage_notes[self.note_idx])
        else:
            self.current_note = None
            self.draft_title = ""
            self.draft_type = ""
            self.editor.set_text("", reset_cursor=True)
            self._comp_state = None

    def _activate_note(self, note: dict) -> None:
        self.current_note = note
        self.draft_title = note.get("title", "")
        self.draft_type = note.get("study_type", "")
        self.editor.set_text(note.get("body", ""), reset_cursor=True)
        self._comp_state = None

    def _start_new_note_for_passage(self) -> None:
        if not self.db:
            return
        self._persist_vault()
        created = self.db.create_note(
            passage_ref=self.passage_ref,
            start_bcv=self.start_bcv,
            end_bcv=self.end_bcv,
            title="",
            body="",
            study_type="",
        )
        self._persist_vault()
        self._load_notes_for_current_passage(select_note_id=created["id"])
        self.focus = "WRITE"
        self._set_toast(f"New study note on {self.passage_ref}")

    def _refresh_drawer_data(self) -> None:
        self.drawer_scroll = 0
        if not self.verses or self.selected_verse_idx >= len(self.verses):
            self.drawer_words = []
            self.drawer_xrefs = []
            return
        bcv = self.verses[self.selected_verse_idx]["bcv"]
        if self.drawer_mode == "LEXICON":
            self.drawer_words = self.scholar.get_words_for_verse(bcv)
            self.drawer_word_idx = min(self.drawer_word_idx, max(0, len(self.drawer_words) - 1))
        elif self.drawer_mode == "XREF":
            self.drawer_xrefs = self.scholar.get_cross_refs(bcv, trans=self.active_trans)
            self.drawer_xref_idx = min(self.drawer_xref_idx, max(0, len(self.drawer_xrefs) - 1))

    # ---- Colors & Safe Drawing ----

    def _init_colors(self) -> None:
        curses.start_color()
        try:
            curses.use_default_colors()
            bg = -1
        except curses.error:
            bg = curses.COLOR_BLACK

        if curses.COLORS >= 256:
            curses.init_pair(1, 252, bg)
            curses.init_pair(2, 243, bg)
            curses.init_pair(3, 108, bg)
            curses.init_pair(4, 180, bg)
            curses.init_pair(5, 255, 237)
            curses.init_pair(6, 203, bg)
            curses.init_pair(7, 110, bg)
        else:
            curses.init_pair(1, curses.COLOR_WHITE, bg)
            curses.init_pair(2, curses.COLOR_WHITE, bg)
            curses.init_pair(3, curses.COLOR_GREEN, bg)
            curses.init_pair(4, curses.COLOR_YELLOW, bg)
            curses.init_pair(5, curses.COLOR_BLACK, curses.COLOR_WHITE)
            curses.init_pair(6, curses.COLOR_RED, bg)
            curses.init_pair(7, curses.COLOR_CYAN, bg)

        self.c_normal = curses.color_pair(1)
        self.c_muted = curses.color_pair(2) | (curses.A_DIM if curses.COLORS < 256 else 0)
        self.c_accent = curses.color_pair(3)
        self.c_warm = curses.color_pair(4)
        self.c_select = curses.color_pair(5) | curses.A_BOLD
        self.c_alert = curses.color_pair(6)
        self.c_title = curses.color_pair(7) | curses.A_BOLD

    def _safe_add(self, win, y: int, x: int, text: str, attr: int = 0) -> None:
        h, w = win.getmaxyx()
        if y < 0 or y >= h or x >= w:
            return
        if x < 0:
            text = text[-x:]
            x = 0
        avail = w - x
        if y == h - 1:
            avail = max(0, avail - 1)
        clipped = truncate_display(text, avail)
        if not clipped:
            return
        try:
            win.addstr(y, x, clipped, attr)
        except curses.error:
            pass

    # ---- Main Loop ----

    def run(self, stdscr) -> None:
        self.stdscr = stdscr
        curses.curs_set(1)
        stdscr.keypad(True)
        stdscr.timeout(500)
        self._init_colors()

        self.state = "LOCKED" if os.path.exists(self.vault_path) else "SETUP"

        while self.running and not self._signal_exit:
            self._tick_timers()
            if self._needs_render:
                self._render()
                self._needs_render = False
            try:
                ch = stdscr.get_wch()
            except curses.error:
                continue

            self.last_activity = time.monotonic()
            self._lock_warned = False
            self._needs_render = True

            if ch == curses.KEY_RESIZE:
                if hasattr(curses, "update_lines_cols"):
                    curses.update_lines_cols()
                continue

            if self.state == "SETUP":
                self._handle_setup_key(ch)
            elif self.state == "LOCKED":
                self._handle_lock_key(ch)
            elif self.state == "WORKSPACE":
                self._handle_workspace_key(ch)

    def _tick_timers(self) -> None:
        now = time.monotonic()
        if self.toast_msg and now >= self.toast_until:
            self.toast_msg = ""
            self._needs_render = True
        clock_min = datetime.now().strftime("%H:%M")
        if self.state == "LOCKED" and clock_min != self._last_clock_min:
            self._last_clock_min = clock_min
            self._needs_render = True

        if self.state == "WORKSPACE" and self.db:
            if self.editor.dirty and (now - self.last_edit) >= 10.0:
                self._persist_vault()
                self._set_toast("autosaved", 1.4)

            if self.session_auto_lock is not None:
                lock_mins = max(0, int(self.session_auto_lock))
            else:
                try:
                    lock_mins = int(self.db.get_setting("auto_lock_minutes", "180"))
                except ValueError:
                    lock_mins = 180
            if lock_mins > 0:
                idle_s = now - self.last_activity
                limit_s = lock_mins * 60
                if limit_s >= 60 and idle_s >= limit_s - 60 and idle_s < limit_s and not self._lock_warned:
                    self._lock_warned = True
                    self._set_toast(
                        "Auto-lock in 60s · press any key (Ctrl+P to disable)", 6.0
                    )
                elif idle_s >= limit_s:
                    self._lock_vault(f"Locked after {lock_mins}m inactivity.")
                    self._needs_render = True

    # ---- Rendering ----

    def _render(self) -> None:
        stdscr = self.stdscr
        stdscr.erase()
        beam = False
        if self.state == "SETUP":
            self._render_setup()
        elif self.state == "LOCKED":
            self._render_lock()
        else:
            beam = self._render_workspace()
        stdscr.refresh()
        if beam != self._desired_beam or (beam and self._cursor_pref() != self._last_cursor_pref):
            self._emit_cursor_style(beam)
        self._desired_beam = beam

    def _render_setup(self) -> None:
        h, w = self.stdscr.getmaxyx()
        curses.curs_set(1)
        box_w = min(56, max(30, w - 6))
        start_x = max(2, (w - box_w) // 2)
        cy = max(2, h // 2 - 6)

        self._safe_add(self.stdscr, cy, start_x, "b e r e a", self.c_title)
        self._safe_add(
            self.stdscr,
            cy + 1,
            start_x,
            "Minimalist encrypted Bible study · LSB + Hebrew/Greek",
            self.c_muted,
        )
        self._safe_add(self.stdscr, cy + 2, start_x, "─" * box_w, self.c_muted)
        self._safe_add(self.stdscr, cy + 4, start_x, f"Vault: {self.vault_path}", self.c_muted)

        label = "Create master passphrase:" if self.setup_step == 0 else "Confirm master passphrase:"
        buf = self.pw_buf if self.setup_step == 0 else self.pw_confirm_buf
        self._safe_add(self.stdscr, cy + 6, start_x, label, self.c_normal)
        masked = "•" * len(buf)
        self._safe_add(self.stdscr, cy + 7, start_x, f"> {masked}", self.c_accent)

        if self.setup_step == 0 and buf:
            strength, score = passphrase_strength(buf)
            bar = "■" * (score + 1) + "□" * (4 - score)
            self._safe_add(
                self.stdscr,
                cy + 9,
                start_x,
                f"Strength: {bar}  {strength}",
                self.c_alert if score < 2 else self.c_accent,
            )
        if self.lock_message:
            self._safe_add(self.stdscr, cy + 10, start_x, self.lock_message, self.c_alert)
        self._safe_add(self.stdscr, h - 2, start_x, "[Enter] continue   [Esc] quit", self.c_muted)
        try:
            self.stdscr.move(cy + 7, min(w - 2, start_x + 2 + len(masked)))
        except curses.error:
            pass

    def _handle_setup_key(self, ch) -> None:
        if ch == "\x1b":
            self.running = False
            return
        if ch in (curses.KEY_ENTER, "\n", "\r"):
            if self.setup_step == 0:
                if len(self.pw_buf) < 4:
                    self.lock_message = "Use at least 4 characters (8+ recommended)."
                    return
                self.lock_message = ""
                self.setup_step = 1
            else:
                if self.pw_confirm_buf != self.pw_buf:
                    self.lock_message = "Passphrases did not match. Try again."
                    self.pw_buf = ""
                    self.pw_confirm_buf = ""
                    self.setup_step = 0
                    return
                pw = self.pw_buf
                self.pw_buf = ""
                self.pw_confirm_buf = ""
                self.setup_step = 0
                self._create_new_vault(pw)
            return

        target = self.pw_buf if self.setup_step == 0 else self.pw_confirm_buf
        if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            target = target[:-1]
        elif ch == "\x15":
            target = ""
        elif isinstance(ch, str) and ch.isprintable():
            target += ch
        if self.setup_step == 0:
            self.pw_buf = target
        else:
            self.pw_confirm_buf = target

    def _render_lock(self) -> None:
        h, w = self.stdscr.getmaxyx()
        curses.curs_set(1)
        box_w = min(50, max(28, w - 6))
        start_x = max(2, (w - box_w) // 2)
        cy = max(2, h // 2 - 4)

        self._safe_add(self.stdscr, cy, start_x, "b e r e a", self.c_title)
        self._safe_add(
            self.stdscr,
            cy + 1,
            start_x,
            datetime.now().strftime("%A, %b %d · %H:%M"),
            self.c_muted,
        )
        self._safe_add(self.stdscr, cy + 2, start_x, "─" * box_w, self.c_muted)

        remaining = self.cooldown_until - time.monotonic()
        if remaining > 0:
            self._safe_add(
                self.stdscr, cy + 4, start_x, f"Wait {int(remaining) + 1}s...", self.c_alert
            )
        else:
            self._safe_add(self.stdscr, cy + 4, start_x, "Passphrase:", self.c_normal)

        masked = "•" * len(self.pw_buf)
        self._safe_add(self.stdscr, cy + 5, start_x, f"> {masked}", self.c_accent)
        if self.lock_message:
            self._safe_add(self.stdscr, cy + 7, start_x, self.lock_message, self.c_warm)
        self._safe_add(
            self.stdscr, h - 2, start_x, "[Enter] unlock   [Esc / Ctrl+Q] quit", self.c_muted
        )
        try:
            self.stdscr.move(cy + 5, min(w - 2, start_x + 2 + len(masked)))
        except curses.error:
            pass

    def _handle_lock_key(self, ch) -> None:
        if ch in ("\x1b", "\x11"):
            self.running = False
            return
        if ch == "\x03" or time.monotonic() < self.cooldown_until:
            return
        if ch in (curses.KEY_ENTER, "\n", "\r"):
            if not self.pw_buf:
                return
            pw = self.pw_buf
            self.pw_buf = ""
            try:
                self._unlock_with_passphrase(pw)
            except InvalidPassphraseError:
                self.failed_attempts += 1
                delay = min(30, 2 ** (self.failed_attempts - 1))
                self.cooldown_until = time.monotonic() + delay
                self.lock_message = f"Incorrect passphrase (attempt {self.failed_attempts})."
            except CorruptVaultError as exc:
                self.lock_message = f"Vault error: {exc}"
            return
        if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.pw_buf = self.pw_buf[:-1]
        elif ch == "\x15":
            self.pw_buf = ""
        elif isinstance(ch, str) and ch.isprintable():
            self.pw_buf += ch

    # ---- Workspace Layout ----

    def _pane_geometry(self, h: int, w: int) -> Tuple[int, int, int, int]:
        # Returns (left_x, left_w, right_x, right_w)
        if w < 86 or self.layout_mode == "FOCUS_NOTES":
            if self.layout_mode == "FOCUS_SCRIPTURE":
                return 0, w, w, 0
            if self.layout_mode == "FOCUS_NOTES" or self.focus in ("NOTES", "WRITE"):
                return 0, 0, 0, w
            return 0, w, w, 0
        if self.layout_mode == "FOCUS_SCRIPTURE":
            return 0, w, w, 0
        split_x = max(44, min(w - 38, int(w * 0.56)))
        return 0, split_x, split_x + 1, w - split_x - 1

    def _notes_editor_layout(self, h: int, rx: int, rw: int) -> Tuple[int, int, int, int]:
        col_w = min(76, max(20, rw - 4))
        pad_x = rx + max(2, (rw - col_w) // 2)
        body_y = 4
        body_h = max(3, h - body_y - 2)
        return pad_x, body_y, col_w, body_h

    def _render_workspace(self) -> bool:
        h, w = self.stdscr.getmaxyx()
        lx, lw, rx, rw = self._pane_geometry(h, w)

        if lw > 0 and rw > 0:
            for y in range(h - 1):
                self._safe_add(self.stdscr, y, lw, "│", self.c_muted)

        self._render_bottom_bar(h, w)

        if lw > 0:
            self._render_scripture_pane(h, lx, lw)

        cursor_pos = None
        if rw > 0:
            cursor_pos = self._render_notes_pane(h, rx, rw)

        if self.focus == "WRITE" and cursor_pos is not None:
            curses.curs_set(1)
            cy, cx = cursor_pos
            try:
                self.stdscr.move(cy, min(w - 2, cx))
            except curses.error:
                pass
            return True
        curses.curs_set(0)
        return False

    # ---- Left Pane: Scripture + Footnotes + Lexicon/XRef Drawer ----

    def _verse_word_spans(self, text: str) -> List[Tuple[int, int, str]]:
        return [
            (m.start(), m.end(), m.group(0))
            for m in re.finditer(r"[^\W_]+(?:['’\-][^\W_]+)*", text, flags=re.UNICODE)
        ]

    def _wrap_slices(self, text: str, w_first: int, w_next: int) -> List[Tuple[int, int]]:
        if not text:
            return [(0, 0)]
        slices: List[Tuple[int, int]] = []
        n = len(text)
        start = 0
        while start < n:
            w = max(12, w_first if not slices else w_next)
            if n - start <= w:
                slices.append((start, n))
                break
            bp = -1
            for idx in range(start + w, start, -1):
                if idx < n and text[idx] == " ":
                    bp = idx
                    break
            if bp != -1:
                slices.append((start, bp))
                start = bp + 1
            else:
                slices.append((start, start + w))
                start = start + w
        return slices

    def _render_scripture_pane(self, h: int, lx: int, lw: int) -> None:
        inner_w = max(18, lw - 4)
        px = lx + 2

        is_active = self.focus == "SCRIPTURE"
        hdr_attr = self.c_title if is_active else self.c_muted
        self._safe_add(self.stdscr, 0, px, f"{self.passage_ref} · {self.active_trans}", hdr_attr)

        _, has_h, has_fn, has_lex, has_xr = self.scholar.status_summary(trans=self.active_trans)
        toggles = [f"L:{self.active_trans}"] if len(self.scholar.available_translations()) > 1 else []
        toggles.append("V:prose" if self.hide_verse_nums else "V:#")
        if has_h:
            toggles.append("H" if self.show_headings else "h")
        if has_fn:
            toggles.append("F" if self.show_footnotes else "f")
        if has_lex:
            toggles.append("[LEX]" if self.drawer_mode == "LEXICON" else "x")
        if has_xr:
            toggles.append("[XREF]" if self.drawer_mode == "XREF" else "c")
        t_str = " ".join(toggles)
        if t_str and len(t_str) < inner_w - 6:
            self._safe_add(
                self.stdscr,
                0,
                lx + lw - len(t_str) - 2,
                t_str,
                self.c_accent if is_active else self.c_muted,
            )

        self._safe_add(self.stdscr, 1, px, "─" * inner_w, self.c_muted)

        drawer_h = 0
        if self.drawer_mode != "OFF" and h >= 18:
            drawer_h = min(14, max(8, h // 3))

        text_top = 2
        text_bottom = (h - 1) - drawer_h
        text_h = max(3, text_bottom - text_top)

        if not self.verses:
            self._safe_add(
                self.stdscr,
                4,
                px,
                "No verses found. Run 'berea --setup' or check range with [g].",
                self.c_warm,
            )
            return

        # Display rows: (verse_idx_or_-1, prefix_str, line_text, full_text, slice_s, slice_e, attr, word_span_or_None)
        disp_rows = []
        verse_start_row: Dict[int, int] = {}
        verse_end_row: Dict[int, int] = {}
        active_footnotes: List[Tuple[str, str]] = []
        fn_counter = 0

        if self.hide_verse_nums:
            # Normal Prose Mode: join verses smoothly into paragraphs split at section headings
            sections: List[Tuple[Optional[str], List[dict]]] = []
            cur_h: Optional[str] = None
            cur_vs: List[dict] = []
            for v in self.verses:
                bcv = v["bcv"]
                if self.show_headings and bcv in self.headings:
                    if cur_vs or cur_h:
                        sections.append((cur_h, cur_vs))
                    cur_h = self.headings[bcv]
                    cur_vs = [v]
                else:
                    cur_vs.append(v)
            if cur_vs or cur_h:
                sections.append((cur_h, cur_vs))

            for s_idx, (sec_h, sec_verses) in enumerate(sections):
                if sec_h:
                    if disp_rows:
                        disp_rows.append((-1, "", "", "", 0, 0, self.c_normal, None))
                    for hl in textwrap.wrap(sec_h, width=inner_w):
                        disp_rows.append((-1, "", hl, "", 0, 0, self.c_warm | curses.A_BOLD, None))
                dedup_texts: List[str] = []
                for sv in sec_verses:
                    if not dedup_texts or sv["text"] != dedup_texts[-1]:
                        dedup_texts.append(sv["text"])
                para = " ".join(dedup_texts)
                # Map selected verse if in prose mode
                for sl_s, sl_e in self._wrap_slices(para, inner_w - 2, inner_w - 2):
                    disp_rows.append((-1, "", para[sl_s:sl_e], para, sl_s, sl_e, self.c_normal, None))
                if s_idx + 1 < len(sections):
                    disp_rows.append((-1, "", "", "", 0, 0, self.c_normal, None))
            max_scroll = max(0, len(disp_rows) - text_h)
            self._last_scripture_max_scroll = max_scroll
            self.scripture_scroll = max(0, min(self.scripture_scroll, max_scroll))
        else:
            # Group consecutive identical verses in the same chapter (e.g., merged Turkish 4:1-3)
            groups: List[Tuple[int, int]] = []
            gi = 0
            while gi < len(self.verses):
                g_end = gi
                base_ch = self.verses[gi]["chapter"]
                base_txt = self.verses[gi]["text"]
                while (
                    g_end + 1 < len(self.verses)
                    and self.verses[g_end + 1]["chapter"] == base_ch
                    and self.verses[g_end + 1]["text"] == base_txt
                    and not (self.show_headings and self.verses[g_end + 1]["bcv"] in self.headings)
                ):
                    g_end += 1
                groups.append((gi, g_end))
                gi = g_end + 1
            self._verse_groups = groups

            # Uniform gutter width so chapter:verse, merged ranges (4:1-3), and numbers align cleanly
            max_lbl_w = 2
            group_labels: List[str] = []
            for g_i, (gs, ge) in enumerate(groups):
                _, ch_n, vs_s = split_bcv(self.verses[gs]["bcv"])
                _, _, vs_e = split_bcv(self.verses[ge]["bcv"])
                if gs == ge:
                    lbl_s = f"{ch_n}:{vs_s}" if (g_i == 0 or vs_s == 1) else f"{vs_s}"
                else:
                    lbl_s = f"{ch_n}:{vs_s}-{vs_e}" if (g_i == 0 or vs_s == 1) else f"{vs_s}-{vs_e}"
                group_labels.append(lbl_s)
                if len(lbl_s) > max_lbl_w:
                    max_lbl_w = len(lbl_s)

            for g_i, (gs, ge) in enumerate(groups):
                v = self.verses[gs]
                bcv = v["bcv"]
                if self.show_headings and bcv in self.headings:
                    if disp_rows:
                        disp_rows.append((-1, "", "", "", 0, 0, self.c_normal, None))
                    for hl in textwrap.wrap(self.headings[bcv], width=inner_w):
                        disp_rows.append((-1, "", hl, "", 0, 0, self.c_warm | curses.A_BOLD, None))

                g_start_row = len(disp_rows)
                for m_idx in range(gs, ge + 1):
                    verse_start_row[m_idx] = g_start_row

                v_text = v["text"]
                if self.show_footnotes and bcv in self.footnotes:
                    marks = []
                    for note in self.footnotes[bcv]:
                        fn_counter += 1
                        marks.append(f"[{fn_counter}]")
                        active_footnotes.append((f"[{fn_counter}] {format_bcv(bcv, short=True)}", note))
                    v_text = f"{v_text} {' '.join(marks)}"

                prefix = f"{group_labels[g_i]:>{max_lbl_w}} "
                indent = " " * len(prefix)

                is_sel_group = gs <= self.selected_verse_idx <= ge
                rep_idx = self.selected_verse_idx if is_sel_group else gs

                sel_span = None
                if is_sel_group and self.selected_word_idx >= 0:
                    spans = self._verse_word_spans(v["text"])
                    if spans:
                        w_i = min(self.selected_word_idx, len(spans) - 1)
                        sel_span = (spans[w_i][0], spans[w_i][1])

                slices = self._wrap_slices(
                    v_text,
                    max(12, inner_w - 2 - len(prefix)),
                    max(12, inner_w - 2 - len(indent)),
                )
                verse_notes: List[Tuple[str, str]] = []
                if self.show_footnotes and bcv in self.footnotes:
                    start_num = fn_counter - len(self.footnotes[bcv]) + 1
                    for offset_n, fnote in enumerate(self.footnotes[bcv]):
                        verse_notes.append((f"[{start_num + offset_n}]", fnote))

                for s_i_row, (sl_s, sl_e) in enumerate(slices):
                    p_str = prefix if s_i_row == 0 else indent
                    if sel_span and sel_span[0] < sl_e and sel_span[1] > sl_s:
                        for m_idx in range(gs, ge + 1):
                            verse_start_row[m_idx] = len(disp_rows)
                    disp_rows.append(
                        (rep_idx, p_str, v_text[sl_s:sl_e], v_text, sl_s, sl_e, self.c_normal, sel_span)
                    )

                for tag, fnote in verse_notes:
                    fn_indent = indent + "  "
                    for fi, fl in enumerate(
                        textwrap.wrap(
                            f"{tag} {fnote}",
                            width=max(14, inner_w - 3 - len(fn_indent)),
                        )
                    ):
                        disp_rows.append(
                            (-1, fn_indent if fi == 0 else fn_indent + " " * (len(tag) + 1), fl, "", 0, 0, self.c_muted, None)
                        )

                g_end_row = max(g_start_row, len(disp_rows) - 1)
                for m_idx in range(gs, ge + 1):
                    verse_end_row[m_idx] = g_end_row

            max_scroll = max(0, len(disp_rows) - text_h)
            self._last_scripture_max_scroll = max_scroll
            if not self._manual_scroll:
                sel_start = verse_start_row.get(self.selected_verse_idx, 0)
                sel_end = verse_end_row.get(self.selected_verse_idx, sel_start)
                if sel_start < self.scripture_scroll:
                    self.scripture_scroll = max(0, sel_start - 1)
                elif sel_end >= self.scripture_scroll + text_h:
                    if (sel_end - sel_start + 1) <= text_h:
                        self.scripture_scroll = sel_end - text_h + 1
                    else:
                        self.scripture_scroll = sel_start
            self.scripture_scroll = max(0, min(self.scripture_scroll, max_scroll))

        for r_i in range(text_h):
            d_idx = self.scripture_scroll + r_i
            if d_idx >= len(disp_rows):
                break
            v_idx, p_str, seg_txt, _, sl_s, sl_e, attr, sel_span = disp_rows[d_idx]
            y = text_top + r_i
            if v_idx == self.selected_verse_idx and v_idx >= 0:
                self._safe_add(
                    self.stdscr, y, px - 1, "▎", self.c_accent if is_active else self.c_muted
                )
            elif v_idx >= 0 and self.verses[v_idx]["bcv"] in self.annotated_bcvs:
                # Subtle marker on verses covered by an existing note (exact or overlapping)
                if d_idx == verse_start_row.get(v_idx, -1):
                    self._safe_add(self.stdscr, y, px - 1, "·", self.c_warm)
            if p_str:
                self._safe_add(self.stdscr, y, px, p_str, self.c_muted)
            text_x = px + len(p_str)
            if sel_span and sel_span[0] < sl_e and sel_span[1] > sl_s:
                hs = max(0, sel_span[0] - sl_s)
                he = min(len(seg_txt), sel_span[1] - sl_s)
                if hs > 0:
                    self._safe_add(self.stdscr, y, text_x, seg_txt[:hs], attr)
                w_hs = display_width(seg_txt[:hs])
                w_he = display_width(seg_txt[:he])
                self._safe_add(self.stdscr, y, text_x + w_hs, seg_txt[hs:he], self.c_select)
                if he < len(seg_txt):
                    self._safe_add(self.stdscr, y, text_x + w_he, seg_txt[he:], attr)
            else:
                self._safe_add(self.stdscr, y, text_x, seg_txt, attr)

        if drawer_h > 0:
            self._render_left_drawer(text_bottom, lx, lw, drawer_h)

    def _format_lexicon_lines(self, raw_def: str, width: int) -> List[str]:
        s = re.sub(r"\s+([,;:.!?])", r"\1", raw_def)
        s = re.sub(r'\s+"\s*(\([^)]*\))', r" \1", s)
        # Greek TBESG markers: __1., __(a)
        s = re.sub(r"__(\d+\.)\s*", r"\n\1 ", s)
        s = re.sub(r"__(\([a-z]+\))\s*", r"\n  \1 ", s)
        s = s.replace("__", "")

        # Hebrew BDB (TBESH) outline markers of any depth: 1), 1a), 1a1), 1a1a), 1a2b1), ...
        def _bdb_break(m):
            tok = m.group(1)
            segs = re.findall(r"\d+|[a-z]+", tok[:-1])
            depth = max(0, len(segs) - 1)
            return "\n" + ("  " * min(depth, 5)) + tok + " "

        s = re.sub(
            r"(?:^|(?<=\s))(\d{1,2}(?:[a-z]+\d{0,2})*\))\s*",
            _bdb_break,
            s,
        )

        out: List[str] = []
        for para in s.splitlines():
            if not para.strip():
                continue
            lead = len(para) - len(para.lstrip(" "))
            body = para.lstrip(" ")
            init_ind = " " * lead
            m_tok = re.match(r"^((?:\([a-z]+\)|\d+\.|\d+[a-z\d]*\))\s+)", body)
            sub_ind = " " * (lead + (len(m_tok.group(1)) if m_tok else 0))
            wrapped = textwrap.wrap(
                body,
                width=max(20, width),
                initial_indent=init_ind,
                subsequent_indent=sub_ind,
            )
            out.extend(wrapped)
        return out

    def _render_left_drawer(self, top_y: int, lx: int, lw: int, dh: int) -> None:
        px = lx + 2
        inner_w = max(18, lw - 4)
        self._safe_add(self.stdscr, top_y, px, "─" * inner_w, self.c_muted)
        v = self.verses[self.selected_verse_idx]
        ref_lbl = format_bcv(v["bcv"], short=True, lang=self._trans_lang())

        if self.drawer_mode == "LEXICON":
            hdr = f"Lexicon · {ref_lbl}  (←/→ word · </> orig · J/K or PgDn scroll · y yank)"
            self._safe_add(self.stdscr, top_y + 1, px, truncate_display(hdr, inner_w), self.c_title)
            if not self.drawer_words:
                self._safe_add(
                    self.stdscr, top_y + 3, px, "No lexical data for this verse.", self.c_muted
                )
                return

            is_hebrew = any((w.get("strongs") or "").startswith("H") for w in self.drawer_words)
            tokens = []
            for i, wobj in enumerate(self.drawer_words):
                lbl = (wobj.get("translit") or "") or (wobj.get("surface") or "")
                surf = wobj.get("surface") or ""
                disp_tok = lbl if is_hebrew else surf
                if i == self.drawer_word_idx:
                    tokens.append(f"[{disp_tok}]" if is_hebrew else f"[{surf} ({lbl})]")
                else:
                    tokens.append(disp_tok)
            sep = " · "
            start_i = self.drawer_word_idx
            left_budget = max(0, inner_w // 3)
            used_left = 0
            while start_i > 0:
                cand_w = display_width(tokens[start_i - 1]) + display_width(sep)
                if used_left + cand_w > left_budget:
                    break
                used_left += cand_w
                start_i -= 1
            visible_tokens = list(tokens[start_i:])
            if start_i > 0 and visible_tokens:
                visible_tokens[0] = "…" + visible_tokens[0]
            strip = sep.join(visible_tokens)
            self._safe_add(
                self.stdscr, top_y + 2, px, truncate_display(strip, inner_w), self.c_accent
            )

            wobj = self.drawer_words[self.drawer_word_idx]
            w_strongs = wobj.get("strongs") or ""
            w_morph = wobj.get("morph") or ""
            w_gloss = wobj.get("gloss") or ""
            lex = self.scholar.get_lexicon_entry(w_strongs)
            morph_exp = expand_morphology(w_morph)
            lemma_txt = (lex["lemma"] if lex and lex.get("lemma") else (wobj.get("lemma") or "")) or ""
            trans_txt = (wobj.get("translit") or "") or (lex.get("translit", "") if lex else "")
            if is_hebrew and trans_txt:
                line3 = f"{w_strongs} · {lemma_txt} ({trans_txt})"
            else:
                line3 = f"{w_strongs} · {lemma_txt}"
            if morph_exp:
                line3 += f" · {morph_exp}"
            self._safe_add(self.stdscr, top_y + 3, px, truncate_display(line3, inner_w), self.c_warm)

            gloss = (lex.get("gloss") if lex else w_gloss) or w_gloss
            gloss_line = f"Gloss: {gloss}"
            if self._trans_lang() == "tr" and gloss:
                tr_g = self._tr_gloss_cache.get(gloss)
                if tr_g is None:
                    tr_g = translate_gloss_to_tr(gloss, self.lang)
                    self._tr_gloss_cache[gloss] = tr_g
                if tr_g:
                    gloss_line += f"  ·  TR: {tr_g}"
            self._safe_add(
                self.stdscr,
                top_y + 4,
                px,
                truncate_display(gloss_line, inner_w - 14),
                self.c_accent | curses.A_BOLD,
            )

            raw_def = lex["definition"] if lex and lex["definition"] else wobj["gloss"]
            def_lines = self._format_lexicon_lines(raw_def, inner_w)
            body_top = top_y + 5
            body_h = max(1, (top_y + dh) - body_top)
            max_scroll = max(0, len(def_lines) - body_h)
            self.drawer_scroll = max(0, min(self.drawer_scroll, max_scroll))

            if len(def_lines) > body_h:
                sc_info = f"↕ {self.drawer_scroll + 1}-{min(len(def_lines), self.drawer_scroll + body_h)}/{len(def_lines)}"
                self._safe_add(
                    self.stdscr, top_y + 4, lx + lw - len(sc_info) - 2, sc_info, self.c_muted
                )

            for di in range(body_h):
                l_idx = self.drawer_scroll + di
                if l_idx >= len(def_lines):
                    break
                self._safe_add(self.stdscr, body_top + di, px, def_lines[l_idx], self.c_normal)

        elif self.drawer_mode == "XREF":
            hdr = f"Cross-Refs · {ref_lbl}  (←/→ or J/K pick · Enter jump · y yank · c close)"
            self._safe_add(self.stdscr, top_y + 1, px, truncate_display(hdr, inner_w), self.c_title)
            if not self.drawer_xrefs:
                self._safe_add(
                    self.stdscr, top_y + 3, px, "No cross-references for this verse.", self.c_muted
                )
                return

            cnt_txt = f"{self.drawer_xref_idx + 1}/{len(self.drawer_xrefs)}"
            self._safe_add(self.stdscr, top_y + 1, lx + lw - len(cnt_txt) - 2, cnt_txt, self.c_muted)

            avail_rows = max(3, dh - 2)
            preview_lines = 3 if avail_rows >= 7 else (2 if avail_rows >= 5 else 0)
            list_rows = max(1, avail_rows - (preview_lines + 1 if preview_lines else 0))

            if self.drawer_xref_idx < self.drawer_scroll:
                self.drawer_scroll = self.drawer_xref_idx
            elif self.drawer_xref_idx >= self.drawer_scroll + list_rows:
                self.drawer_scroll = self.drawer_xref_idx - list_rows + 1

            for r_i in range(min(list_rows, len(self.drawer_xrefs) - self.drawer_scroll)):
                xi = self.drawer_scroll + r_i
                xr = self.drawer_xrefs[xi]
                v_tag = "  ★  " if xr["votes"] < 0 else f"({xr['votes']:>3})"
                line = f"{xi + 1:>2}. {xr['to_label']:<13} {v_tag}  {xr['preview']}"
                attr = self.c_select if xi == self.drawer_xref_idx else self.c_normal
                self._safe_add(self.stdscr, top_y + 2 + r_i, px, truncate_display(line, inner_w), attr)

            if preview_lines:
                sep_y = top_y + 2 + list_rows
                self._safe_add(self.stdscr, sep_y, px, "─" * inner_w, self.c_muted)
                sel_xr = self.drawer_xrefs[self.drawer_xref_idx]
                wrapped = textwrap.wrap(
                    f"{sel_xr['to_label']}: {sel_xr['preview']}", width=inner_w
                )
                for pi, pl in enumerate(wrapped[:preview_lines]):
                    self._safe_add(self.stdscr, sep_y + 1 + pi, px, pl, self.c_warm)

    # ---- Right Pane: Study Notes Editor ----

    def _render_notes_pane(self, h: int, rx: int, rw: int) -> Optional[Tuple[int, int]]:
        pad_x, body_y, col_w, body_h = self._notes_editor_layout(h, rx, rw)
        is_notes_active = self.focus in ("NOTES", "WRITE")

        # Row 0: Passage link + note count + word count
        note_tag = f"Notes · {self.passage_ref}"
        if len(self.passage_notes) > 1:
            ov_n = sum(1 for n in self.passage_notes if n.get("_relation", "exact") != "exact")
            if ov_n > 0:
                note_tag += f" ({self.note_idx + 1}/{len(self.passage_notes)} · {ov_n} linked)"
            else:
                note_tag += f" ({self.note_idx + 1}/{len(self.passage_notes)})"
        self._safe_add(
            self.stdscr,
            0,
            pad_x,
            truncate_display(note_tag, max(12, col_w - 16)),
            self.c_title if is_notes_active else self.c_muted,
        )

        wc = word_count(self.editor.get_text())
        status = "● unsaved" if self.editor.dirty else "saved"
        right_meta = f"{wc}w · {status}"
        if col_w > len(right_meta) + 10:
            self._safe_add(
                self.stdscr,
                0,
                pad_x + col_w - len(right_meta),
                right_meta,
                self.c_warm if self.editor.dirty else self.c_muted,
            )

        # Row 1: Overlap origin badge (if linked from another range) + Heading + Study Type
        rel = self.current_note.get("_relation", "exact") if self.current_note else "exact"
        link_pill = ""
        if self.current_note and rel != "exact":
            nref = self.current_note.get("passage_ref", "")
            if rel == "inside":
                link_pill = f"↳ {nref} (in passage) · "
            elif rel == "contains":
                link_pill = f"↳ {nref} (covers passage) · "
            else:
                ov_lbl = self.current_note.get("_overlap_label", "")
                link_pill = f"↳ {nref} (shared: {ov_lbl}) · "

        type_pill = f"[{self.draft_type}] " if self.draft_type else ""
        if self.draft_title.strip():
            full_h = link_pill + type_pill + self.draft_title.strip()
            self._safe_add(
                self.stdscr,
                1,
                pad_x,
                truncate_display(full_h, col_w - 9),
                self.c_warm | curses.A_BOLD,
            )
            self._safe_add(self.stdscr, 1, pad_x + col_w - 8, "[Ctrl+R]", self.c_muted)
        elif link_pill:
            tail = (
                f"{type_pill}Ctrl+R heading · Ctrl+N new for {self.passage_ref}"
                if self.focus == "WRITE"
                else f"{type_pill}[o] open range · [m] re-anchor · [n] new"
            )
            self._safe_add(
                self.stdscr,
                1,
                pad_x,
                truncate_display(link_pill, col_w),
                self.c_accent | curses.A_BOLD,
            )
            rem_w = col_w - len(link_pill)
            if rem_w > 8:
                self._safe_add(
                    self.stdscr,
                    1,
                    pad_x + len(link_pill),
                    truncate_display(tail, rem_w),
                    self.c_muted,
                )
        else:
            hint = (
                f"{type_pill}Add study heading... [Ctrl+R]"
                if self.focus == "WRITE"
                else f"{type_pill}Untitled note · [r] heading · [Enter] write"
            )
            self._safe_add(self.stdscr, 1, pad_x, truncate_display(hint, col_w), self.c_muted)

        # Row 2: Divider
        self._safe_add(self.stdscr, 2, pad_x, "─" * col_w, self.c_muted)

        wrap_w = max(10, col_w - 1)
        vis = self.editor.wrap_document(wrap_w)
        vis_row, vis_col = self.editor.cursor_visual_pos(vis)
        self.editor.ensure_visible(vis_row, body_h)

        if not self.editor.get_text() and self.focus == "WRITE":
            ph = (
                "Türkçe çalışma notlarınızı yazın... (Ctrl+D TR↔EN · Esc kaydet)"
                if self._trans_lang() == "tr"
                else "Write your study notes... (Tab complete · Ctrl+D TR↔EN · Esc stop)"
            )
            self._safe_add(self.stdscr, body_y, pad_x, ph, self.c_muted)

        for i in range(body_h):
            v_idx = self.editor.scroll_y + i
            if v_idx >= len(vis):
                break
            r, s, e_col = vis[v_idx]
            seg = self.editor.lines[r][s:e_col]
            if seg:
                self._safe_add(self.stdscr, body_y + i, pad_x, seg, self.c_normal)

        if self.focus == "WRITE":
            if self._comp_state and self._comp_state[0] == self.editor.row:
                _, _, _, matches, m_idx = self._comp_state
                sug_line = "Tab cycle → " + "  ".join(
                    f"[{m}]" if i == m_idx else m for i, m in enumerate(matches)
                )
                self._safe_add(
                    self.stdscr, h - 2, pad_x, truncate_display(sug_line, col_w), self.c_accent
                )
            else:
                _, prefix = self.editor.current_word_prefix()
                if len(prefix) >= 2:
                    matches = self.lang.complete_prefix(prefix, limit=4)
                    if matches:
                        self._safe_add(
                            self.stdscr,
                            h - 2,
                            pad_x,
                            truncate_display("Tab → " + " · ".join(matches), col_w),
                            self.c_muted,
                        )
            vr_line, vr_s, _ = vis[vis_row]
            cy = body_y + (vis_row - self.editor.scroll_y)
            cx = pad_x + display_width(self.editor.lines[vr_line][vr_s : self.editor.col])
            return (cy, cx)

        return None

    def _render_bottom_bar(self, h: int, w: int) -> None:
        now = time.monotonic()
        if self.focus == "WRITE":
            mode_tag, mode_attr = " WRITE ", self.c_select
        elif self.focus == "NOTES":
            mode_tag, mode_attr = " NOTES ", self.c_warm | curses.A_REVERSE
        else:
            mode_tag, mode_attr = " SCRIPTURE ", self.c_accent

        if now < self.toast_until and self.toast_msg:
            hint, hint_attr = f"  {self.toast_msg}", self.c_warm
        elif self.focus == "WRITE":
            hint = "  Esc notes · Ctrl+Z/Y undo/redo · Ctrl+S save · Ctrl+R heading · Ctrl+D TR↔EN · Tab complete · Ctrl+L lock"
            hint_attr = self.c_muted
        elif self.focus == "NOTES":
            rel = self.current_note.get("_relation", "exact") if self.current_note else "exact"
            if self.current_note and rel != "exact":
                hint = "  Enter write · o open note range · m re-anchor · n new · J/K cycle · p library · Tab scripture · ? help"
            else:
                hint = "  Enter write · n new note · J/K cycle notes · p library · r heading · t type · Tab scripture · z zen · ? help"
            hint_attr = self.c_muted
        else:
            hint = "  g range · ←/→ word · v prose · x lex · c xrefs · h head · f fn · y yank · / search · Tab notes · ? help"
            hint_attr = self.c_muted

        self._safe_add(self.stdscr, h - 1, 0, mode_tag, mode_attr)
        self._safe_add(self.stdscr, h - 1, len(mode_tag), hint, hint_attr)

    # ---- Key Routing ----

    def _handle_workspace_key(self, ch) -> None:
        if ch == "\x0c":  # Ctrl+L
            self._lock_vault("Vault locked.")
            return
        if ch == "\x13":  # Ctrl+S
            self._persist_vault()
            self._set_toast("saved & encrypted")
            return
        if ch == "\x0e":  # Ctrl+N
            self._start_new_note_for_passage()
            return
        if ch == "\x12":  # Ctrl+R
            self._edit_heading_flow()
            return
        if ch == "\x04":  # Ctrl+D
            self._open_dictionary_modal()
            return
        if ch == "\x14":  # Ctrl+T
            self._cycle_study_type()
            return
        if ch == "\x10":  # Ctrl+P
            self._open_settings_modal()
            return
        if ch == "\x0f":  # Ctrl+O
            self._open_external_editor()
            return
        if ch == "\x06":  # Ctrl+F
            self._cycle_layout_mode()
            return
        if ch == "\x03":
            self._set_toast("Use Ctrl+L to lock or [q] in browse/scripture mode to quit")
            return

        if self.focus == "WRITE":
            self._handle_write_key(ch)
        elif self.focus == "NOTES":
            self._handle_notes_browse_key(ch)
        else:
            self._handle_scripture_key(ch)

    def _sync_orig_word_to_english(self) -> None:
        if not self.verses or self.selected_word_idx < 0:
            return
        v = self.verses[self.selected_verse_idx]
        spans = self._verse_word_spans(v["text"])
        if not spans:
            return
        w_i = min(self.selected_word_idx, len(spans) - 1)
        eng_w = spans[w_i][2]
        if self.drawer_mode != "LEXICON":
            self.drawer_mode = "LEXICON"
            self._refresh_drawer_data()
        if self._trans_lang() == "tr":
            gs, ge = self.selected_verse_idx, self.selected_verse_idx
            for a_i, b_i in self._verse_groups:
                if a_i <= self.selected_verse_idx <= b_i:
                    gs, ge = a_i, b_i
                    break
            words_by_v = [
                (vi, self.scholar.get_words_for_verse(self.verses[vi]["bcv"]))
                for vi in range(gs, ge + 1)
            ]
            best_vi, best_wi = match_turkish_word_to_orig_group(
                words_by_v, eng_w, w_i, len(spans), lang=self.lang
            )
            if best_vi != self.selected_verse_idx:
                self.selected_verse_idx = best_vi
                self._refresh_drawer_data()
            if self.drawer_words:
                self.drawer_scroll = 0
                self.drawer_word_idx = min(best_wi, len(self.drawer_words) - 1)
        elif self.drawer_words:
            self.drawer_scroll = 0
            direct_strongs = self.scholar.get_word_strongs(
                v["bcv"], w_i, trans=self.active_trans
            )
            matched_idx = None
            if direct_strongs:
                exact_targets = {
                    re.sub(r"^([GH])0*(\d+)", r"\1\2", s.upper())
                    for s in direct_strongs
                }
                base_targets = {
                    re.sub(r"^([GH]\d+).*", r"\1", t)
                    for t in exact_targets
                }
                for d_i, dw in enumerate(self.drawer_words):
                    d_exact = re.sub(
                        r"^([GH])0*(\d+)", r"\1\2", (dw.get("strongs") or "").upper()
                    )
                    if d_exact and d_exact in exact_targets:
                        matched_idx = d_i
                        break
                if matched_idx is None:
                    for d_i, dw in enumerate(self.drawer_words):
                        d_exact = re.sub(
                            r"^([GH])0*(\d+)", r"\1\2", (dw.get("strongs") or "").upper()
                        )
                        d_base = re.sub(r"^([GH]\d+).*", r"\1", d_exact)
                        if d_base and d_base in base_targets:
                            matched_idx = d_i
                            break
            if matched_idx is not None:
                self.drawer_word_idx = matched_idx
            else:
                self.drawer_word_idx = match_english_word_to_orig(
                    self.drawer_words, eng_w, w_i, len(spans)
                )

    def _step_english_word(self, delta: int) -> None:
        if self.hide_verse_nums:
            self.hide_verse_nums = False
        if not self.verses:
            return
        v = self.verses[self.selected_verse_idx]
        spans = self._verse_word_spans(v["text"])
        cur_gs, cur_ge = self.selected_verse_idx, self.selected_verse_idx
        for a_i, b_i in self._verse_groups:
            if a_i <= self.selected_verse_idx <= b_i:
                cur_gs, cur_ge = a_i, b_i
                break
        if self.selected_word_idx < 0:
            self.selected_word_idx = 0 if delta >= 0 else max(0, len(spans) - 1)
        else:
            nxt = self.selected_word_idx + delta
            if nxt >= len(spans):
                if cur_ge + 1 < len(self.verses):
                    self.selected_verse_idx = cur_ge + 1
                    self.selected_word_idx = 0
                    self._refresh_drawer_data()
                else:
                    self.selected_word_idx = max(0, len(spans) - 1)
            elif nxt < 0:
                if cur_gs > 0:
                    self.selected_verse_idx = cur_gs - 1
                    prev_spans = self._verse_word_spans(self.verses[self.selected_verse_idx]["text"])
                    self.selected_word_idx = max(0, len(prev_spans) - 1)
                    self._refresh_drawer_data()
                else:
                    self.selected_word_idx = 0
            else:
                self.selected_word_idx = nxt
        self._manual_scroll = False
        self._sync_orig_word_to_english()

    def _handle_scripture_key(self, ch) -> None:
        if ch in ("q", "\x11"):
            self._persist_vault()
            self._lock_vault("Exited.")
            self.running = False
            return
        if ch == "\t":
            self.focus = "NOTES"
            if self.layout_mode == "FOCUS_SCRIPTURE":
                self.layout_mode = "SPLIT"
            return
        if ch in ("i", "e"):
            self.focus = "WRITE"
            if self.layout_mode == "FOCUS_SCRIPTURE":
                self.layout_mode = "SPLIT"
            return
        if ch == "\x1b":
            self.selected_word_idx = -1
            return
        if ch == "g":
            self._open_range_modal()
        elif ch == "L":
            self._switch_translation()
        elif ch == "[":
            sb, eb = self.scholar.adjacent_chapter(self.start_bcv, -1, trans=self.active_trans)
            self._load_passage(sb, eb)
        elif ch == "]":
            sb, eb = self.scholar.adjacent_chapter(self.start_bcv, +1, trans=self.active_trans)
            self._load_passage(sb, eb)
        elif ch in (curses.KEY_UP, "k"):
            if self.hide_verse_nums:
                self._manual_scroll = True
                self.scripture_scroll = max(0, self.scripture_scroll - 1)
            elif self.selected_verse_idx > 0:
                self._manual_scroll = False
                self.selected_verse_idx -= 1
                self.selected_word_idx = -1
                self._refresh_drawer_data()
        elif ch in (curses.KEY_DOWN, "j"):
            if self.hide_verse_nums:
                self._manual_scroll = True
                self.scripture_scroll = min(self._last_scripture_max_scroll, self.scripture_scroll + 1)
            elif self.selected_verse_idx + 1 < len(self.verses):
                self._manual_scroll = False
                self.selected_verse_idx += 1
                self.selected_word_idx = -1
                self._refresh_drawer_data()
        elif ch == "v":
            self.hide_verse_nums = not self.hide_verse_nums
            self.selected_word_idx = -1
            self.scripture_scroll = 0
            self._manual_scroll = False
            self._set_toast("normal reading view (numbers hidden)" if self.hide_verse_nums else "study view (verse numbers shown)", 1.8)
        elif ch == "h":
            self.show_headings = not self.show_headings
        elif ch == "f":
            self.show_footnotes = not self.show_footnotes
        elif ch == "x":
            self.drawer_mode = "OFF" if self.drawer_mode == "LEXICON" else "LEXICON"
            self._refresh_drawer_data()
            if self.drawer_mode == "LEXICON" and self.selected_word_idx >= 0:
                self._sync_orig_word_to_english()
        elif ch == "c":
            self.drawer_mode = "OFF" if self.drawer_mode == "XREF" else "XREF"
            self._refresh_drawer_data()
        elif ch == curses.KEY_LEFT:
            if self.drawer_mode == "XREF" and self.drawer_xrefs:
                self.drawer_xref_idx = (self.drawer_xref_idx - 1) % len(self.drawer_xrefs)
            else:
                self._step_english_word(-1)
        elif ch == curses.KEY_RIGHT:
            if self.drawer_mode == "XREF" and self.drawer_xrefs:
                self.drawer_xref_idx = (self.drawer_xref_idx + 1) % len(self.drawer_xrefs)
            else:
                self._step_english_word(+1)
        elif ch == "<":
            if self.drawer_mode == "LEXICON" and self.drawer_words:
                self.drawer_word_idx = (self.drawer_word_idx - 1) % len(self.drawer_words)
                self.drawer_scroll = 0
        elif ch == ">":
            if self.drawer_mode == "LEXICON" and self.drawer_words:
                self.drawer_word_idx = (self.drawer_word_idx + 1) % len(self.drawer_words)
                self.drawer_scroll = 0
        elif ch in ("J", curses.KEY_NPAGE):
            if self.drawer_mode == "LEXICON":
                self.drawer_scroll += 2
            elif self.drawer_mode == "XREF" and self.drawer_xrefs:
                self.drawer_xref_idx = min(len(self.drawer_xrefs) - 1, self.drawer_xref_idx + 1)
            else:
                self._manual_scroll = True
                self.scripture_scroll = min(self._last_scripture_max_scroll, self.scripture_scroll + 5)
        elif ch in ("K", curses.KEY_PPAGE):
            if self.drawer_mode == "LEXICON":
                self.drawer_scroll = max(0, self.drawer_scroll - 2)
            elif self.drawer_mode == "XREF" and self.drawer_xrefs:
                self.drawer_xref_idx = max(0, self.drawer_xref_idx - 1)
            else:
                self._manual_scroll = True
                self.scripture_scroll = max(0, self.scripture_scroll - 5)
        elif ch in (curses.KEY_ENTER, "\n", "\r"):
            if self.drawer_mode == "XREF" and self.drawer_xrefs:
                xr = self.drawer_xrefs[self.drawer_xref_idx]
                self._load_passage(xr["to_start_bcv"], xr["to_end_bcv"], xr["to_label"])
            else:
                self.focus = "WRITE"
        elif ch == "y":
            self._yank_selection_into_note()
        elif ch == "/":
            self._open_bible_search_modal()
        elif ch == "p":
            self._open_library_modal()
        elif ch == "z":
            self._cycle_layout_mode()
        elif ch == "?":
            self._open_help_modal()

    def _handle_notes_browse_key(self, ch) -> None:
        if ch in ("q", "\x11"):
            self._persist_vault()
            self._lock_vault("Exited.")
            self.running = False
            return
        if ch == "\t":
            self.focus = "SCRIPTURE"
            if self.layout_mode == "FOCUS_NOTES":
                self.layout_mode = "SPLIT"
            return
        if ch in (curses.KEY_ENTER, "\n", "\r", "i", "e"):
            self.focus = "WRITE"
        elif ch == "n":
            self._start_new_note_for_passage()
        elif ch in ("J", curses.KEY_DOWN, "j"):
            if len(self.passage_notes) > 1:
                self._persist_vault()
                self.note_idx = (self.note_idx + 1) % len(self.passage_notes)
                self._activate_note(self.passage_notes[self.note_idx])
        elif ch in ("K", curses.KEY_UP, "k"):
            if len(self.passage_notes) > 1:
                self._persist_vault()
                self.note_idx = (self.note_idx - 1) % len(self.passage_notes)
                self._activate_note(self.passage_notes[self.note_idx])
        elif ch == "o":
            if self.current_note and self.current_note.get("_relation", "exact") != "exact":
                cn = self.current_note
                self._load_passage(
                    cn["start_bcv"],
                    cn["end_bcv"],
                    cn["passage_ref"],
                    select_note_id=cn["id"],
                )
                self._set_toast(f"Opened note range: {cn['passage_ref']}", 2.0)
        elif ch == "m":
            if self.db and self.current_note and self.current_note.get("_relation", "exact") != "exact":
                cn = self.current_note
                msg = f"Re-anchor '{cn['passage_ref']}' note to '{self.passage_ref}'? [y/N]"
                if self._confirm_modal(msg):
                    self.db.reanchor_note(
                        cn["id"], self.passage_ref, self.start_bcv, self.end_bcv
                    )
                    self._persist_vault()
                    self._load_notes_for_current_passage(select_note_id=cn["id"])
                    self._set_toast(f"Note re-anchored to {self.passage_ref}", 2.2)
        elif ch == "r":
            self._edit_heading_flow()
        elif ch == "t":
            self._cycle_study_type()
        elif ch == "d":
            self._delete_current_note_prompt()
        elif ch == "p":
            self._open_library_modal()
        elif ch == "g":
            self._open_range_modal()
        elif ch == "L":
            self._switch_translation()
        elif ch == "z":
            self._cycle_layout_mode()
        elif ch == "?":
            self._open_help_modal()

    def _handle_tab_complete(self) -> None:
        if self._comp_state is not None:
            row, start_col, prefix, matches, m_idx = self._comp_state
            prev_word = matches[m_idx]
            if (
                self.editor.row == row
                and self.editor.col == start_col + len(prev_word)
                and self.editor.lines[row][start_col : self.editor.col] == prev_word
            ):
                nxt_idx = (m_idx + 1) % len(matches)
                nxt_word = matches[nxt_idx]
                self.editor.replace_range(start_col, self.editor.col, nxt_word)
                self._comp_state = (row, start_col, prefix, matches, nxt_idx)
                self.last_edit = time.monotonic()
                return

        start_col, prefix = self.editor.current_word_prefix()
        if len(prefix) >= 2:
            matches = self.lang.complete_prefix(prefix, limit=5)
            if matches:
                chosen = matches[0]
                self.editor.replace_range(start_col, self.editor.col, chosen)
                self._comp_state = (self.editor.row, start_col, prefix, matches, 0)
                self.last_edit = time.monotonic()
                return

        self._comp_state = None
        self.editor.insert_char("  ")
        self.last_edit = time.monotonic()

    def _handle_write_key(self, ch) -> None:
        if ch == "\t":
            self._handle_tab_complete()
            return
        self._comp_state = None

        h, w = self.stdscr.getmaxyx()
        _, _, rx, rw = self._pane_geometry(h, w)
        _, _, col_w, body_h = self._notes_editor_layout(h, rx, rw)
        wrap_w = max(10, col_w - 1)

        if ch == "\x1b":
            self._persist_vault()
            self._set_toast("saved")
            self.focus = "NOTES"
            return

        if ch in (curses.KEY_ENTER, "\n", "\r"):
            self.editor.newline()
        elif ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
            self.editor.backspace()
        elif ch == curses.KEY_DC:
            self.editor.delete()
        elif ch == "\x17":
            self.editor.delete_word_back()
        elif ch == "\x15":
            self.editor.kill_to_start()
        elif ch == "\x0b":
            self.editor.kill_to_end()
        elif ch == "\x1a":  # Ctrl+Z
            if self.editor.undo():
                self._set_toast("undo", 0.9)
            else:
                self._set_toast("nothing to undo", 0.9)
        elif ch == "\x19":  # Ctrl+Y
            if self.editor.redo():
                self._set_toast("redo", 0.9)
            else:
                self._set_toast("nothing to redo", 0.9)
        elif ch == "\x01" or ch == curses.KEY_HOME:
            self.editor.home(wrap_w)
        elif ch == "\x05" or ch == curses.KEY_END:
            self.editor.end(wrap_w)
        elif ch == curses.KEY_LEFT:
            self.editor.move_left()
        elif ch == curses.KEY_RIGHT:
            self.editor.move_right()
        elif ch == curses.KEY_UP:
            self.editor.move_up(wrap_w)
        elif ch == curses.KEY_DOWN:
            self.editor.move_down(wrap_w)
        elif ch == curses.KEY_PPAGE:
            self.editor.page_up(wrap_w, body_h)
        elif ch == curses.KEY_NPAGE:
            self.editor.page_down(wrap_w, body_h)
        elif isinstance(ch, int):
            try:
                kname = curses.keyname(ch).decode("ascii", errors="ignore")
            except Exception:
                kname = ""
            if kname in ("kLFT5", "kLFT3"):
                self.editor.word_left()
            elif kname in ("kRIT5", "kRIT3"):
                self.editor.word_right()
            return
        elif isinstance(ch, str) and ch.isprintable():
            self.editor.insert_char(ch)
        else:
            return
        self.last_edit = time.monotonic()

    # ---- Actions & Modals ----

    def _cycle_layout_mode(self) -> None:
        order = ["SPLIT", "FOCUS_NOTES", "FOCUS_SCRIPTURE"]
        nxt = order[(order.index(self.layout_mode) + 1) % len(order)]
        self.layout_mode = nxt
        if nxt == "FOCUS_NOTES" and self.focus == "SCRIPTURE":
            self.focus = "NOTES"
        elif nxt == "FOCUS_SCRIPTURE":
            self.focus = "SCRIPTURE"
        self._set_toast(f"view: {nxt.lower().replace('_', ' ')}", 1.6)

    def _yank_selection_into_note(self) -> None:
        if not self.verses:
            return
        v = self.verses[self.selected_verse_idx]
        if self.drawer_mode == "LEXICON" and self.drawer_words:
            wobj = self.drawer_words[self.drawer_word_idx]
            lex = self.scholar.get_lexicon_entry(wobj["strongs"])
            gloss = lex["gloss"] if lex else wobj["gloss"]
            snippet = f"{wobj['surface']} ({wobj['translit']}, {wobj['strongs']}, {wobj['morph']}: \"{gloss}\") "
        elif self.drawer_mode == "XREF" and self.drawer_xrefs:
            xr = self.drawer_xrefs[self.drawer_xref_idx]
            cf_lbl = "bkz." if self._trans_lang() == "tr" else "cf."
            snippet = f"({cf_lbl} {xr['to_label']}) "
        else:
            ref = format_bcv(v["bcv"], short=True, lang=self._trans_lang())
            snippet = f'"{v["text"]}" ({ref} {self.active_trans})\n'

        cur_line = self.editor.lines[self.editor.row]
        if self.editor.col > 0 and cur_line[self.editor.col - 1] not in (" ", "\n", "\t"):
            self.editor.insert_char(" ")
        self.editor.insert_text_block(snippet)
        self.last_edit = time.monotonic()
        self._persist_vault()
        self._refresh_annotated_bcvs()
        self._set_toast("inserted citation into note", 1.8)

    def _edit_heading_flow(self) -> None:
        if not self.db:
            return
        new_title = self._prompt_input_modal(
            "Study Heading",
            f"Heading for {self.passage_ref}:",
            initial=self.draft_title,
        )
        if new_title is None:
            return
        self.draft_title = new_title.strip()
        self.editor.dirty = True
        self._persist_vault()
        self._set_toast("heading updated" if self.draft_title else "heading cleared")

    def _cycle_study_type(self) -> None:
        if not self.db:
            return
        idx = STUDY_TYPES.index(self.draft_type) if self.draft_type in STUDY_TYPES else 0
        self.draft_type = STUDY_TYPES[(idx + 1) % len(STUDY_TYPES)]
        self.editor.dirty = True
        self._persist_vault()
        self._set_toast(f"study type: {self.draft_type or 'none'}", 1.8)

    def _delete_current_note_prompt(self) -> None:
        if not self.db or not self.current_note:
            return
        if self._confirm_modal("Delete this study note permanently? [y/N]"):
            self.db.delete_note(self.current_note["id"])
            self.editor.dirty = False
            self.current_note = None
            self._persist_vault()
            self._load_notes_for_current_passage()
            self._set_toast("note deleted")

    def _open_range_modal(self) -> None:
        raw = self._prompt_input_modal(
            "Go to Scripture Range",
            "e.g. Rom 8:1-11, Gen 1:1-2:3, Ps 23, John 1:1, Jude 5-10",
            initial=self.passage_ref,
        )
        if not raw:
            return
        parsed = parse_range(raw)
        if not parsed:
            self._set_toast("Could not parse passage reference.")
            return
        sb, eb, lbl = parsed
        self._load_passage(sb, eb, format_range(sb, eb, lang=self._trans_lang()))
        self.focus = "SCRIPTURE"

    def _modal_read_key(self, win):
        try:
            return win.get_wch()
        except KeyboardInterrupt:
            return "\x03"
        except curses.error:
            return None

    def _make_modal_win(self, max_w: int, max_h: int):
        if hasattr(curses, "update_lines_cols"):
            try:
                curses.update_lines_cols()
            except Exception:
                pass
        h, w = self.stdscr.getmaxyx()
        mw = max(24, min(max(24, w - 4), max_w))
        mh = max(6, min(max(6, h - 2), max_h))
        my = max(0, (h - mh) // 2)
        mx = max(0, (w - mw) // 2)
        win = curses.newwin(mh, mw, my, mx)
        win.keypad(True)
        return win, mh, mw

    def _open_bible_search_modal(self) -> None:
        win, mh, mw = self._make_modal_win(78, 22)
        curses.curs_set(1)

        query = ""
        last_searched = ""
        results = []
        sel = 0
        while True:
            win.erase()
            win.box()
            s_hdr = (
                f"Search {self.active_trans} or Strong's (e.g. lütuf, G2631, H2617)"
                if self._trans_lang() == "tr"
                else f"Search {self.active_trans} or Strong's (e.g. grace, G2631, H2617)"
            )
            self._safe_add(win, 1, 2, truncate_display(s_hdr, mw - 4), self.c_title)
            self._safe_add(win, 2, 2, f"/ {query}", self.c_accent)
            self._safe_add(win, 3, 2, "─" * max(1, mw - 4), self.c_muted)

            list_h = max(1, mh - 6)
            sel = min(sel, max(0, len(results) - 1))
            if not query.strip():
                self._safe_add(
                    win, 4, 2, "Type word or Strong's code, then press Enter to search...", self.c_muted
                )
            elif not results:
                msg = (
                    "No matches found."
                    if last_searched == query.strip()
                    else "Press Enter to run search..."
                )
                self._safe_add(win, 4, 2, msg, self.c_muted)
            else:
                scroll = max(0, sel - list_h + 1)
                for vi in range(min(list_h, len(results) - scroll)):
                    idx = scroll + vi
                    bcv, ref_s, txt = results[idx]
                    attr = self.c_select if idx == sel else self.c_normal
                    self._safe_add(
                        win, 4 + vi, 2, truncate_display(f"{ref_s} — {txt}", mw - 4), attr
                    )

            self._safe_add(
                win,
                mh - 2,
                2,
                truncate_display("[Enter] search / jump  [↑/↓] select  [Esc] close", mw - 4),
                self.c_muted,
            )
            try:
                win.move(2, min(mw - 2, 4 + display_width(query)))
            except curses.error:
                pass
            win.refresh()

            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(78, 22)
                continue
            if ch in ("\x1b", "\x03"):
                return
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(results) - 1), sel + 1)
            elif ch in (curses.KEY_ENTER, "\n", "\r"):
                q_s = query.strip()
                if not q_s:
                    continue
                if results and last_searched == q_s:
                    bcv, _, _ = results[sel]
                    b, c, _ = split_bcv(bcv)
                    self._load_passage(make_bcv(b, c, 1), make_bcv(b, c, 999), focus_bcv=bcv)
                    self.focus = "SCRIPTURE"
                    return
                results = self.scholar.search(q_s, limit=60, trans=self.active_trans)
                last_searched = q_s
                sel = 0
            elif ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                query = query[:-1]
                q_s = query.strip()
                if len(q_s) >= 3:
                    results = self.scholar.search(q_s, limit=60, trans=self.active_trans)
                    last_searched = q_s
                else:
                    results = []
                    last_searched = ""
                sel = 0
            elif ch == "\x15":
                query = ""
                last_searched = ""
                results = []
                sel = 0
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                q_s = query.strip()
                if len(q_s) >= 3:
                    results = self.scholar.search(q_s, limit=60, trans=self.active_trans)
                    last_searched = q_s
                else:
                    results = []
                    last_searched = ""
                sel = 0

    def _open_library_modal(self) -> None:
        assert self.db is not None
        win, mh, mw = self._make_modal_win(84, 22)
        curses.curs_set(1)

        query = ""
        canonical = False
        sel = 0
        while True:
            notes = self.db.list_notes(query=query, canonical=canonical)
            list_h = max(1, mh - 6)
            sel = min(sel, max(0, len(notes) - 1))
            scroll = max(0, sel - list_h + 1)

            win.erase()
            win.box()
            sort_lbl = "Canonical" if canonical else "Recent"
            self._safe_add(
                win,
                1,
                2,
                truncate_display(f"Study Library ({len(notes)} notes · sort: {sort_lbl})", mw - 4),
                self.c_title,
            )
            self._safe_add(win, 2, 2, f"/ {query}", self.c_accent)
            self._safe_add(win, 3, 2, "─" * max(1, mw - 4), self.c_muted)

            if not notes:
                self._safe_add(win, 4, 2, "No study notes yet.", self.c_muted)
            else:
                for vi in range(min(list_h, len(notes) - scroll)):
                    idx = scroll + vi
                    n = notes[idx]
                    ttl = n["title"] or (n["body"].strip().splitlines()[0] if n["body"].strip() else "(empty)")
                    tp = f"[{n['study_type']}] " if n["study_type"] else ""
                    wc = word_count(n["body"])
                    line = f"{n['updated_at'][:10]} · {n['passage_ref']} ({wc}w) · {tp}{ttl}"
                    attr = self.c_select if idx == sel else self.c_normal
                    self._safe_add(win, 4 + vi, 2, truncate_display(line, mw - 4), attr)

            self._safe_add(
                win,
                mh - 2,
                2,
                truncate_display("[↑/↓] select  [Enter] open  [Tab] sort  [Esc] close", mw - 4),
                self.c_muted,
            )
            try:
                win.move(2, min(mw - 2, 4 + display_width(query)))
            except curses.error:
                pass
            win.refresh()

            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(84, 22)
                continue
            if ch in ("\x1b", "\x03"):
                return
            if ch == "\t":
                canonical = not canonical
                sel = 0
            elif ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(notes) - 1), sel + 1)
            elif ch in (curses.KEY_ENTER, "\n", "\r"):
                if notes:
                    chosen = notes[sel]
                    self._load_passage(
                        chosen["start_bcv"],
                        chosen["end_bcv"],
                        chosen["passage_ref"],
                        select_note_id=chosen["id"],
                    )
                    self.focus = "NOTES"
                return
            elif ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                query = query[:-1]
                sel = 0
            elif ch == "\x15":
                query = ""
                sel = 0
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = 0

    def _open_dictionary_modal(self) -> None:
        self._emit_cursor_style(False, force=True)
        win, mh, mw = self._make_modal_win(78, 22)
        curses.curs_set(1)

        query = self.editor.word_under_cursor() if self.focus == "WRITE" else ""
        sel = 0
        scroll = 0
        cnt = self.lang.entry_count()

        while True:
            detail_lines_h = 4 if mh >= 14 else 2
            list_h = max(2, mh - 7 - detail_lines_h)
            results = self.lang.lookup(query, limit=40)
            sel = min(sel, max(0, len(results) - 1))
            if sel < scroll:
                scroll = sel
            elif sel >= scroll + list_h:
                scroll = sel - list_h + 1

            win.erase()
            win.box()
            hdr = (
                f"TR ↔ EN Dictionary  (offline · {cnt:,} entries)"
                if cnt > 0
                else "TR ↔ EN Dictionary  (built-in)"
            )
            self._safe_add(win, 1, 2, truncate_display(hdr, mw - 4), self.c_title)
            self._safe_add(win, 2, 2, f"> {query}", self.c_accent)
            self._safe_add(win, 3, 2, "─" * (mw - 4), self.c_muted)

            if not query.strip():
                self._safe_add(win, 5, 2, "Type a Turkish or English word...", self.c_muted)
            elif not results:
                self._safe_add(win, 5, 2, "No matches found.", self.c_muted)
            else:
                for vi in range(min(list_h, len(results) - scroll)):
                    i = scroll + vi
                    direction, head, meaning, ins_word = results[i]
                    line = f"[TR→EN] {head} → {ins_word}" if direction == "TR→EN" else f"[EN→TR] {head} → {meaning}"
                    attr = self.c_select if i == sel else self.c_normal
                    self._safe_add(win, 4 + vi, 2, truncate_display(line, mw - 4), attr)
                if len(results) > 1:
                    c_txt = f"{sel + 1}/{len(results)}"
                    self._safe_add(win, 2, mw - len(c_txt) - 2, c_txt, self.c_muted)

                sep_y = 4 + list_h
                self._safe_add(win, sep_y, 2, "─" * (mw - 4), self.c_muted)
                d_dir, d_head, d_meaning, d_ins = results[sel]
                full_text = f"{d_ins}  ({d_head}): {d_meaning}" if d_dir == "TR→EN" else f"{d_head}: {d_meaning}"
                for wi, wline in enumerate(textwrap.wrap(full_text, width=max(20, mw - 4))[:detail_lines_h]):
                    self._safe_add(
                        win, sep_y + 1 + wi, 2, wline, self.c_accent if wi == 0 else self.c_normal
                    )

            footer = (
                "[↑/↓] select  [Enter] insert  [Ctrl+U] clear  [Esc] close"
                if self.focus == "WRITE"
                else "[↑/↓] browse  [Ctrl+U] clear  [Esc] close"
            )
            self._safe_add(win, mh - 2, 2, truncate_display(footer, mw - 4), self.c_muted)
            try:
                win.move(2, min(mw - 2, 4 + display_width(query)))
            except curses.error:
                pass
            win.refresh()

            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(78, 22)
                continue
            if ch in ("\x1b", "\x03"):
                return
            if ch == curses.KEY_UP:
                sel = max(0, sel - 1)
            elif ch == curses.KEY_DOWN:
                sel = min(max(0, len(results) - 1), sel + 1)
            elif ch in (curses.KEY_ENTER, "\n", "\r"):
                if self.focus == "WRITE" and results:
                    insert_word = results[sel][3]
                    if insert_word:
                        line = self.editor.lines[self.editor.row]
                        if self.editor.col > 0 and line[self.editor.col - 1].isalpha():
                            start = self.editor.col
                            while start > 0 and line[start - 1].isalpha():
                                start -= 1
                            if tr_lower(line[start : self.editor.col]) == tr_lower(query):
                                self.editor.replace_range(start, self.editor.col, insert_word)
                            else:
                                self.editor.insert_char(" " + insert_word)
                        else:
                            self.editor.insert_char(insert_word)
                        self.last_edit = time.monotonic()
                        self._set_toast(f"inserted '{insert_word}'", 1.8)
                return
            elif ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                query = query[:-1]
                sel = 0
            elif ch == "\x15":
                query = ""
                sel = 0
            elif isinstance(ch, str) and ch.isprintable():
                query += ch
                sel = 0

    def _open_external_editor(self) -> None:
        editor_cmd = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "nano"
        base_tmp = "/dev/shm" if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK) else None
        fd, tmp_path = tempfile.mkstemp(prefix="berea_", suffix=".md", dir=base_tmp)
        try:
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(self.editor.get_text())
            self._emit_cursor_style(False, force=True)
            curses.def_prog_mode()
            curses.endwin()
            try:
                cmd = shlex.split(editor_cmd) + [tmp_path]
                subprocess.call(cmd)
            except (OSError, ValueError) as exc:
                curses.reset_prog_mode()
                self.stdscr.redrawwin()
                self.stdscr.refresh()
                self.last_activity = time.monotonic()
                self._set_toast(f"Failed to launch editor: {exc}", 3.5)
                return
            finally:
                curses.reset_prog_mode()
                self.stdscr.redrawwin()
                self.stdscr.refresh()
                self.last_activity = time.monotonic()
                self._lock_warned = False
            with open(tmp_path, "r", encoding="utf-8") as f:
                new_text = f.read()
            if new_text != self.editor.get_text():
                self.editor.set_text(new_text, reset_cursor=False)
                self.editor.dirty = True
                self._persist_vault()
                self._set_toast("updated from $EDITOR")
        finally:
            try:
                size = os.path.getsize(tmp_path)
                with open(tmp_path, "r+b") as f:
                    f.write(b"\x00" * size)
                    f.flush()
                os.unlink(tmp_path)
            except OSError:
                pass

    def _confirm_modal(self, question: str) -> bool:
        self._emit_cursor_style(False, force=True)
        win, mh, mw = self._make_modal_win(max(44, display_width(question) + 6), 5)
        curses.curs_set(0)
        while True:
            win.erase()
            win.box()
            self._safe_add(win, 2, 3, truncate_display(question, mw - 6), self.c_warm)
            win.refresh()
            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(max(44, display_width(question) + 6), 5)
                continue
            if ch in ("y", "Y"):
                return True
            if ch in ("n", "N", "\x1b", "\x03", "\n", "\r", curses.KEY_ENTER):
                return False

    def _prompt_input_modal(
        self, title: str, subtitle: str = "", masked: bool = False, initial: str = ""
    ) -> Optional[str]:
        self._emit_cursor_style(False, force=True)
        win, mh, mw = self._make_modal_win(68, 7)
        curses.curs_set(1)
        buf = initial
        while True:
            win.erase()
            win.box()
            self._safe_add(win, 1, 2, truncate_display(title, mw - 4), self.c_title)
            if subtitle:
                self._safe_add(win, 2, 2, truncate_display(subtitle, mw - 4), self.c_muted)
            disp = ("•" * len(buf)) if masked else buf
            max_disp = max(8, mw - 6)
            shown = disp
            while display_width(shown) > max_disp and len(shown) > 1:
                shown = shown[1:]
            self._safe_add(win, 4, 2, f"> {shown}", self.c_accent)
            try:
                win.move(4, min(mw - 2, 4 + display_width(shown)))
            except curses.error:
                pass
            win.refresh()
            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(68, 7)
                continue
            if ch in ("\x1b", "\x03"):
                return None
            if ch in (curses.KEY_ENTER, "\n", "\r"):
                return buf
            if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                buf = buf[:-1]
            elif ch == "\x15":
                buf = ""
            elif isinstance(ch, str) and ch.isprintable():
                buf += ch

    def _open_settings_modal(self) -> None:
        assert self.db is not None
        options = [
            "Change master passphrase",
            "Set auto-lock timeout (minutes)",
            "Cycle write cursor style (beam / block)",
            "Export plaintext Markdown with quoted passages",
            "Save encrypted backup copy",
        ]
        win, mh, mw = self._make_modal_win(62, 11)
        curses.curs_set(0)
        sel = 0

        while True:
            cur_lock = self.db.get_setting("auto_lock_minutes", "180")
            lock_lbl = "OFF" if cur_lock in ("0", "") else f"{cur_lock}m"
            n_total = self.db.count_notes()
            t_cnt = len(self.scholar.available_translations())
            win.erase()
            win.box()
            self._safe_add(
                win,
                1,
                2,
                truncate_display(f"Settings · auto-lock: {lock_lbl} · {n_total} notes · {t_cnt} translations", mw - 4),
                self.c_title,
            )
            for i, lbl in enumerate(options):
                attr = self.c_select if i == sel else self.c_normal
                prefix = "▎ " if i == sel else "  "
                self._safe_add(win, 3 + i, 2, truncate_display(prefix + lbl, mw - 4), attr)
            self._safe_add(
                win, mh - 2, 2, truncate_display("[↑/↓] select   [Enter] run   [Esc] close", mw - 4), self.c_muted
            )
            win.refresh()
            ch = self._modal_read_key(win)
            if ch is None:
                continue
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(62, 11)
                continue
            if ch in ("\x1b", "\x03"):
                return
            if ch in (curses.KEY_UP, "k"):
                sel = (sel - 1) % len(options)
            elif ch in (curses.KEY_DOWN, "j"):
                sel = (sel + 1) % len(options)
            elif ch in (curses.KEY_ENTER, "\n", "\r"):
                if sel == 0:
                    self._change_passphrase_flow()
                elif sel == 1:
                    cur_v = self.db.get_setting("auto_lock_minutes", "180")
                    val = self._prompt_input_modal(
                        "Auto-Lock Timeout (Optional)",
                        "Minutes of inactivity (0 = OFF / never lock while reading):",
                        initial=cur_v,
                    )
                    if val is not None and val.strip().isdigit():
                        mins = int(val.strip())
                        self.db.set_setting("auto_lock_minutes", str(mins))
                        self._lock_warned = False
                        self._persist_vault()
                        self._set_toast("auto-lock OFF" if mins == 0 else f"auto-lock set to {mins}m")
                elif sel == 2:
                    styles = ["blinking_beam", "steady_beam", "blinking_block", "steady_block"]
                    cur = self._cursor_pref()
                    nxt = styles[(styles.index(cur) + 1) % len(styles)] if cur in styles else styles[0]
                    self.db.set_setting("cursor_style", nxt)
                    self._persist_vault()
                    self._emit_cursor_style(self.focus == "WRITE", force=True)
                    self._set_toast(f"cursor: {nxt.replace('_', ' ')}", 2.5)
                elif sel == 3:
                    self._export_markdown_flow()
                elif sel == 4:
                    self._persist_vault()
                    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    dest = os.path.join(BEREA_DIR, f"vault_backup_{stamp}.enc")
                    shutil.copy2(self.vault_path, dest)
                    os.chmod(dest, 0o600)
                    self._set_toast(f"Backup saved: {os.path.basename(dest)}", 3.5)
                return

    def _change_passphrase_flow(self) -> None:
        cur_pw = self._prompt_input_modal(
            "Verify Current Passphrase", "Enter current passphrase:", masked=True
        )
        if not cur_pw:
            return
        try:
            with open(self.vault_path, "rb") as f:
                _, test_key, _, _ = decrypt_vault_with_passphrase(f.read(), cur_pw)
            zero_bytearray(test_key)
        except Exception:
            self._set_toast("Current passphrase was incorrect.")
            return
        new_pw = self._prompt_input_modal(
            "New Master Passphrase", "Enter new passphrase (8+ chars recommended):", masked=True
        )
        if not new_pw or len(new_pw) < 4:
            self._set_toast("Passphrase unchanged.")
            return
        confirm = self._prompt_input_modal("Confirm New Passphrase", "Re-enter:", masked=True)
        if confirm != new_pw:
            self._set_toast("Passphrases did not match.")
            return
        new_salt = os.urandom(SALT_LEN)
        new_key = derive_key(new_pw, new_salt, **self.kdf_params)
        if self.key:
            zero_bytearray(self.key)
        self.key = new_key
        self.salt = new_salt
        self._persist_vault()
        self._set_toast("Master passphrase rotated & re-encrypted.", 3.5)

    def _export_markdown_flow(self) -> None:
        assert self.db is not None
        pw = self._prompt_input_modal(
            "Confirm Passphrase for Export",
            "Warning: exported .md file is UNENCRYPTED.",
            masked=True,
        )
        if not pw:
            return
        try:
            with open(self.vault_path, "rb") as f:
                _, test_key, _, _ = decrypt_vault_with_passphrase(f.read(), pw)
            zero_bytearray(test_key)
        except Exception:
            self._set_toast("Passphrase verification failed.")
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        out_path = os.path.expanduser(f"~/berea_export_{stamp}.md")
        md_text = self.db.export_markdown(scholar=self.scholar, trans=self.active_trans)
        fd = os.open(out_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(md_text)
        self._set_toast(f"Exported to {out_path}", 4.0)

    def _open_help_modal(self) -> None:
        lines = [
            ("SCRIPTURE PANE", self.c_title),
            ("  g              Go to Bible range (Rom 8:1-11, Yuhanna 4:1-42)", self.c_normal),
            ("  L              Cycle translations (LSB / NET / NRSVUE / TR)", self.c_normal),
            ("  [ / ]          Previous / next chapter", self.c_normal),
            ("  ↑/↓ or j/k     Move verse cursor", self.c_normal),
            ("  x              Toggle Hebrew/Greek Lexicon + Morphology", self.c_normal),
            ("  c              Toggle OpenBible Cross-References", self.c_normal),
            ("  ← / →          Select word in verse (auto-matches Lexicon) / XRefs", self.c_normal),
            ("  < / >          Nudge Greek/Hebrew word manually in Lexicon", self.c_normal),
            ("  v              Toggle verse numbers (clean prose reading mode)", self.c_normal),
            ("  y              Yank word parsing / xref / verse into note", self.c_normal),
            ("  h / f          Toggle Section Headings / Footnotes", self.c_normal),
            ("  /              Search LSB text or Strong's (G2631 / H2617)", self.c_normal),
            ("  Tab            Switch focus to Notes pane", self.c_normal),
            ("", self.c_normal),
            ("STUDY NOTES & WRITE", self.c_title),
            ("  Enter / i      Write in active note (Esc saves to Browse)", self.c_normal),
            ("  n / Ctrl+N     New dated study note on current passage", self.c_normal),
            ("  J / K          Cycle exact & overlapping notes on passage", self.c_normal),
            ("  o / m          Open linked note's range / re-anchor range", self.c_normal),
            ("  p              Passage Library (all studied notes)", self.c_normal),
            ("  r / Ctrl+R     Set study heading   | t / Ctrl+T study type", self.c_normal),
            ("  Tab (Write)    Autocomplete English + theological terms", self.c_normal),
            ("  Ctrl+Z / Y     Undo / Redo inside active note", self.c_normal),
            ("  Ctrl+D         TR ↔ EN dictionary  | Ctrl+O $EDITOR", self.c_normal),
            ("  z / Ctrl+F     Cycle Split / Focus Notes / Focus Scripture", self.c_normal),
            ("  Ctrl+P         Settings & Export   | Ctrl+L lock  | q quit", self.c_normal),
        ]
        win, mh, mw = self._make_modal_win(68, len(lines) + 4)
        curses.curs_set(0)
        while True:
            win.erase()
            win.box()
            for idx, (txt, attr) in enumerate(lines[: max(0, mh - 3)]):
                self._safe_add(win, 1 + idx, 2, truncate_display(txt, mw - 4), attr)
            self._safe_add(win, mh - 2, 2, "Press any key to close", self.c_muted)
            win.refresh()
            ch = self._modal_read_key(win)
            if ch == curses.KEY_RESIZE:
                self._render()
                win, mh, mw = self._make_modal_win(68, len(lines) + 4)
                continue
            if ch is None:
                continue
            return


def _harden_process() -> None:
    os.umask(0o077)
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except (ValueError, resource.error):
        pass
    os.environ.setdefault("ESCDELAY", "25")


def main(vault_path: str = VAULT_PATH, session_auto_lock: Optional[int] = None) -> None:
    locale.setlocale(locale.LC_ALL, "")
    _harden_process()
    app = BereaApp(vault_path=vault_path, session_auto_lock=session_auto_lock)

    def _graceful_signal(signum, frame):
        app._signal_exit = True
        app.running = False

    signal.signal(signal.SIGTERM, _graceful_signal)
    signal.signal(signal.SIGHUP, _graceful_signal)

    stdin_fd = sys.stdin.fileno()
    old_termios = None
    try:
        if os.isatty(stdin_fd):
            old_termios = termios.tcgetattr(stdin_fd)
            new_termios = list(old_termios)
            new_termios[0] &= ~termios.IXON
            if hasattr(termios, "VSUSP"):
                new_termios[6][termios.VSUSP] = b"\x00"
            termios.tcsetattr(stdin_fd, termios.TCSANOW, new_termios)
    except Exception:
        old_termios = None

    try:
        curses.wrapper(app.run)
    except KeyboardInterrupt:
        pass
    finally:
        app._lock_vault("Exited.")
        app.scholar.close()
        app._emit_cursor_style(False)
        if old_termios is not None:
            try:
                termios.tcsetattr(stdin_fd, termios.TCSANOW, old_termios)
            except Exception:
                pass
        wipe_terminal_scrollback()

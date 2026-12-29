import json
import re
import sqlite3
import uuid
import zlib
from datetime import datetime
from typing import Dict, List, Optional

from .books import format_range, split_bcv

TAG_RE = re.compile(r"(?:^|\s)(#[A-Za-z0-9_\-\u00C0-\u024F]+)")

STUDY_TYPES: List[str] = [
    "",
    "exegesis",
    "word-study",
    "sermon",
    "devotional",
    "question",
]


def extract_tags(text: str) -> str:
    found = []
    seen = set()
    for match in TAG_RE.findall(text):
        t = match.lower()
        if t not in seen:
            seen.add(t)
            found.append(t)
    return " ".join(found)


NOTEBOOKS = ("LSB", "TR")


def _notes_table(notebook: str = "LSB") -> str:
    return "notes_tr" if (notebook or "LSB").upper() == "TR" else "notes"


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def word_count(text: str) -> int:
    return len(text.split()) if text.strip() else 0


class StudyDB:
    """In-memory SQLite (:memory:) for encrypted Bible study notes."""

    def __init__(self) -> None:
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id TEXT PRIMARY KEY,
                passage_ref TEXT NOT NULL,
                start_bcv INTEGER NOT NULL,
                end_bcv INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                study_type TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT ''
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_notes_bcv ON notes(start_bcv, end_bcv, updated_at DESC)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS notes_tr (
                id TEXT PRIMARY KEY,
                passage_ref TEXT NOT NULL,
                start_bcv INTEGER NOT NULL,
                end_bcv INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                title TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL DEFAULT '',
                study_type TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT ''
            )
            """
        )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_notes_tr_bcv ON notes_tr(start_bcv, end_bcv, updated_at DESC)"
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('auto_lock_minutes', '180')")
        cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('last_start_bcv', '45008001')")
        cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('last_end_bcv', '45008011')")
        cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('last_ref', 'Romans 8:1-11')")
        self.conn.commit()

    def load_from_bytes(self, compressed_payload: bytes) -> None:
        raw = zlib.decompress(compressed_payload).decode("utf-8")
        data = json.loads(raw)
        cur = self.conn.cursor()
        cur.execute("DELETE FROM notes")
        cur.execute("DELETE FROM notes_tr")
        cur.execute("DELETE FROM settings")
        for tbl, key in (("notes", "notes"), ("notes_tr", "notes_tr")):
            for row in data.get(key, []):
                title = row.get("title", "")
                body = row.get("body", "")
                cur.execute(
                    f"""
                    INSERT INTO {tbl} (id, passage_ref, start_bcv, end_bcv, created_at, updated_at, title, body, study_type, tags)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["passage_ref"],
                        int(row["start_bcv"]),
                        int(row["end_bcv"]),
                        row["created_at"],
                        row["updated_at"],
                        title,
                        body,
                        row.get("study_type", ""),
                        row.get("tags", extract_tags(f"{title} {body}")),
                    ),
                )
        for k, v in data.get("settings", {}).items():
            cur.execute("INSERT INTO settings(key, value) VALUES (?, ?)", (k, str(v)))
        cur.execute("INSERT OR IGNORE INTO settings(key, value) VALUES ('auto_lock_minutes', '180')")
        self.conn.commit()

    def export_to_bytes(self) -> bytes:
        cur = self.conn.cursor()
        notes = [
            dict(r)
            for r in cur.execute("SELECT * FROM notes ORDER BY updated_at DESC")
        ]
        notes_tr = [
            dict(r)
            for r in cur.execute("SELECT * FROM notes_tr ORDER BY updated_at DESC")
        ]
        settings = {
            r["key"]: r["value"]
            for r in cur.execute("SELECT key, value FROM settings")
        }
        payload = {
            "schema": 2,
            "exported_at": datetime.now().isoformat(timespec="seconds"),
            "settings": settings,
            "notes": notes,
            "notes_tr": notes_tr,
        }
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return zlib.compress(raw, level=6)

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES (?, ?)",
            (key, str(value)),
        )
        self.conn.commit()

    def create_note(
        self,
        passage_ref: str,
        start_bcv: int,
        end_bcv: int,
        title: str = "",
        body: str = "",
        study_type: str = "",
        notebook: str = "LSB",
    ) -> dict:
        tbl = _notes_table(notebook)
        nid = uuid.uuid4().hex
        now_iso = datetime.now().isoformat(timespec="seconds")
        tags = extract_tags(f"{title} {body}")
        self.conn.execute(
            f"""
            INSERT INTO {tbl} (id, passage_ref, start_bcv, end_bcv, created_at, updated_at, title, body, study_type, tags)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nid,
                passage_ref,
                int(start_bcv),
                int(end_bcv),
                now_iso,
                now_iso,
                title.strip(),
                body,
                study_type,
                tags,
            ),
        )
        self.conn.commit()
        return self.get_note(nid, notebook=notebook)  # type: ignore

    def update_note(
        self,
        note_id: str,
        body: str,
        title: Optional[str] = None,
        study_type: Optional[str] = None,
        notebook: str = "LSB",
    ) -> Optional[dict]:
        tbl = _notes_table(notebook)
        existing = self.get_note(note_id, notebook=notebook)
        if not existing:
            return None
        new_title = existing["title"] if title is None else title.strip()
        new_type = existing["study_type"] if study_type is None else study_type
        now_iso = datetime.now().isoformat(timespec="seconds")
        tags = extract_tags(f"{new_title} {body}")
        self.conn.execute(
            f"UPDATE {tbl} SET title = ?, body = ?, study_type = ?, tags = ?, updated_at = ? WHERE id = ?",
            (new_title, body, new_type, tags, now_iso, note_id),
        )
        self.conn.commit()
        return self.get_note(note_id, notebook=notebook)

    def reanchor_note(
        self,
        note_id: str,
        passage_ref: str,
        start_bcv: int,
        end_bcv: int,
        notebook: str = "LSB",
    ) -> Optional[dict]:
        tbl = _notes_table(notebook)
        existing = self.get_note(note_id, notebook=notebook)
        if not existing:
            return None
        now_iso = datetime.now().isoformat(timespec="seconds")
        self.conn.execute(
            f"UPDATE {tbl} SET passage_ref = ?, start_bcv = ?, end_bcv = ?, updated_at = ? WHERE id = ?",
            (passage_ref, int(start_bcv), int(end_bcv), now_iso, note_id),
        )
        self.conn.commit()
        return self.get_note(note_id, notebook=notebook)

    def delete_note(self, note_id: str, notebook: str = "LSB") -> None:
        tbl = _notes_table(notebook)
        self.conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (note_id,))
        self.conn.commit()

    def get_note(self, note_id: str, notebook: str = "LSB") -> Optional[dict]:
        tbl = _notes_table(notebook)
        row = self.conn.execute(
            f"SELECT * FROM {tbl} WHERE id = ?", (note_id,)
        ).fetchone()
        return dict(row) if row else None

    def count_notes(self, notebook: str = "LSB") -> int:
        tbl = _notes_table(notebook)
        row = self.conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()
        return int(row["cnt"]) if row else 0

    def notes_for_range(
        self,
        start_bcv: int,
        end_bcv: int,
        verse_bcvs: Optional[List[int]] = None,
        is_full_chapter: bool = False,
        notebook: str = "LSB",
    ) -> List[dict]:
        tbl = _notes_table(notebook)
        # Match exact and any overlapping notes; classify and rank smartly.
        query_end = end_bcv
        if is_full_chapter:
            eb, ec, _ = split_bcv(end_bcv)
            query_end = eb * 1_000_000 + ec * 1_000 + 999
        rows = self.conn.execute(
            f"""
            SELECT *
            FROM {tbl}
            WHERE start_bcv <= ? AND end_bcv >= ?
            """,
            (query_end, start_bcv),
        ).fetchall()

        ranked = []
        vb_list = verse_bcvs or []
        rel_order = {"exact": 0, "inside": 1, "contains": 2, "partial": 3}

        for r in rows:
            n = dict(r)
            ns = int(n["start_bcv"])
            ne = int(n["end_bcv"])
            # Treat legacy full-chapter end sentinel (..999) as matching the normalized chapter end
            legacy_exact = (
                is_full_chapter
                and ns == start_bcv
                and (ne % 1000 == 999)
                and (ne // 1000 == end_bcv // 1000)
            )
            if (ns == start_bcv and ne == end_bcv) or legacy_exact:
                relation = "exact"
            elif ns >= start_bcv and ne <= end_bcv:
                relation = "inside"
            elif ns <= start_bcv and ne >= end_bcv:
                relation = "contains"
            else:
                relation = "partial"

            if vb_list:
                ov_bcvs = [b for b in vb_list if ns <= b <= ne]
                ov_count = len(ov_bcvs)
                ov_start = ov_bcvs[0] if ov_bcvs else max(ns, start_bcv)
                ov_end = ov_bcvs[-1] if ov_bcvs else min(ne, end_bcv)
            else:
                ov_start = max(ns, start_bcv)
                ov_end = min(ne, end_bcv)
                ov_count = max(0, ov_end - ov_start + 1)

            n["_relation"] = relation
            n["_overlap_start"] = ov_start
            n["_overlap_end"] = ov_end
            n["_overlap_count"] = ov_count
            lang = "tr" if (notebook or "LSB").upper() == "TR" else "en"
            n["_overlap_label"] = format_range(ov_start, ov_end, short=True, lang=lang)
            ranked.append((rel_order[relation], -ov_count, n["updated_at"], n))

        # Order: exact -> inside -> contains -> partial; within tier: largest overlap then newest
        ranked.sort(key=lambda t: (t[0], t[1]))
        # Secondary tie-break by updated_at DESC within identical (tier, overlap_count)
        out: List[dict] = []
        i = 0
        while i < len(ranked):
            j = i + 1
            while j < len(ranked) and ranked[j][0] == ranked[i][0] and ranked[j][1] == ranked[i][1]:
                j += 1
            group = sorted(ranked[i:j], key=lambda t: t[2], reverse=True)
            out.extend(t[3] for t in group)
            i = j
        return out

    def annotated_bcvs_in_range(
        self, start_bcv: int, end_bcv: int, verse_bcvs: List[int], notebook: str = "LSB"
    ) -> Dict[int, int]:
        if not verse_bcvs:
            return {}
        tbl = _notes_table(notebook)
        eb, ec, _ = split_bcv(end_bcv)
        query_end = max(end_bcv, eb * 1_000_000 + ec * 1_000 + 999)
        rows = self.conn.execute(
            f"SELECT start_bcv, end_bcv FROM {tbl} WHERE start_bcv <= ? AND end_bcv >= ?",
            (query_end, start_bcv),
        ).fetchall()
        counts: Dict[int, int] = {}
        for r in rows:
            ns, ne = int(r["start_bcv"]), int(r["end_bcv"])
            for bcv in verse_bcvs:
                if ns <= bcv <= ne:
                    counts[bcv] = counts.get(bcv, 0) + 1
        return counts

    def list_notes(self, query: str = "", canonical: bool = False, notebook: str = "LSB") -> List[dict]:
        tbl = _notes_table(notebook)
        order = "start_bcv ASC, end_bcv ASC, updated_at DESC" if canonical else "updated_at DESC"
        rows = self.conn.execute(f"SELECT * FROM {tbl} ORDER BY {order}").fetchall()
        notes = [dict(r) for r in rows]
        q = _tr_lower(query.strip())
        if not q:
            return notes
        return [
            n
            for n in notes
            if q in _tr_lower(n["passage_ref"])
            or q in _tr_lower(n["title"])
            or q in _tr_lower(n["body"])
            or q in _tr_lower(n["tags"])
            or q in _tr_lower(n["study_type"])
        ]

    def export_markdown(self, scholar=None) -> str:
        sections = [
            ("LSB", "# Berea Bible Study Notes (LSB)"),
            ("TR", "# Berea Kutsal Kitap Notları (TR)"),
        ]
        lines: List[str] = []
        for nb, heading in sections:
            notes = self.list_notes(canonical=True, notebook=nb)
            if not notes and nb == "TR":
                continue
            if lines:
                lines.append("")
            lines.append(heading)
            lines.append("")
            for n in notes:
                header = f"## {n['passage_ref']}"
                if n["title"]:
                    header += f" — {n['title']}"
                lines.append(header)
                meta = [n["updated_at"][:16].replace("T", " ")]
                if n["study_type"]:
                    meta.append(n["study_type"])
                lines.append(f"*{ ' · '.join(meta) }*")
                lines.append("")
                if scholar is not None:
                    verses = scholar.get_verses(n["start_bcv"], n["end_bcv"], trans=nb)
                    if verses and len(verses) <= 15:
                        multi_ch = verses[0]["chapter"] != verses[-1]["chapter"]
                        for v in verses:
                            lbl = f"{v['chapter']}:{v['verse']}" if multi_ch else f"{v['verse']}"
                            lines.append(f"> **{lbl}** {v['text']}")
                        lines.append("")
                lines.append(n["body"].rstrip())
                lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def close(self) -> None:
        try:
            self.conn.execute("DELETE FROM notes")
            self.conn.execute("DELETE FROM notes_tr")
            self.conn.execute("DELETE FROM settings")
            self.conn.commit()
        except Exception:
            pass
        self.conn.close()

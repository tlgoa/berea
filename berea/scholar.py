import html
import json
import os
import re
import sqlite3
import unicodedata
from typing import Dict, List, Optional, Tuple

from .books import BOOKS, BOOK_BY_ID, format_bcv, make_bcv, split_bcv

def _default_berea_dir() -> str:
    env_dir = os.environ.get("BEREA_DATA_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return os.path.join(os.path.expanduser(xdg), "berea")
    return os.path.expanduser("~/.local/share/berea")


_BEREA_DIR = _default_berea_dir()
SCHOLAR_DB_PATH = os.path.join(_BEREA_DIR, "scholar.db")
LSB_FALLBACK_PATHS = (
    os.path.join(_BEREA_DIR, "lsb.json"),
    os.path.expanduser("~/.local/share/solace/lsb.json"),
)

_G_POS = {
    "N": "Noun",
    "V": "Verb",
    "A": "Adjective",
    "T": "Article",
    "P": "Personal Pronoun",
    "R": "Relative Pronoun",
    "D": "Demonstrative Pronoun",
    "C": "Reciprocal Pronoun",
    "K": "Correlative Pronoun",
    "I": "Interrogative Pronoun",
    "X": "Indefinite Pronoun",
    "Q": "Correlative/Interrogative Pronoun",
    "F": "Reflexive Pronoun",
    "S": "Possessive Pronoun",
}
_G_STANDALONE = {
    "ADV": "Adverb",
    "ADV-I": "Interrogative Adverb",
    "ADV-K": "Correlative Adverb",
    "ADV-N": "Negative Adverb",
    "ADV-C": "Comparative Adverb",
    "ADV-S": "Superlative Adverb",
    "CONJ": "Conjunction",
    "COND": "Conditional Particle",
    "PREP": "Preposition",
    "PRT": "Particle",
    "PRT-N": "Particle (Negative)",
    "INJ": "Interjection",
    "HEB": "Hebrew Indeclinable",
    "ARAM": "Aramaic Indeclinable",
    "N-PRI": "Proper Noun (Indeclinable)",
    "A-NUI": "Numeral (Indeclinable)",
    "N-LI": "Letter (Indeclinable)",
    "N-OI": "Foreign Noun (Indeclinable)",
}
_G_CASE = {"N": "Nominative", "G": "Genitive", "D": "Dative", "A": "Accusative", "V": "Vocative"}
_G_NUM = {"S": "Singular", "P": "Plural"}
_G_GEN = {"M": "Masculine", "F": "Feminine", "N": "Neuter"}
_G_TENSE = {"P": "Present", "I": "Imperfect", "F": "Future", "A": "Aorist", "X": "Perfect", "Y": "Pluperfect"}
_G_VOICE = {"A": "Active", "M": "Middle", "P": "Passive", "E": "Middle/Passive", "D": "Middle Deponent", "O": "Passive Deponent", "N": "Mid/Pass Deponent"}
_G_MOOD = {"I": "Indicative", "S": "Subjunctive", "O": "Optative", "M": "Imperative", "N": "Infinitive", "P": "Participle"}

_GR_MAP = {
    "α": "a", "β": "b", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "ē",
    "θ": "th", "ι": "i", "κ": "k", "λ": "l", "μ": "m", "ν": "n", "ξ": "x",
    "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y",
    "φ": "ph", "χ": "ch", "ψ": "ps", "ω": "ō",
}


def greek_to_translit(text: str) -> str:
    if not text:
        return ""
    cleaned = text.strip().strip("[]()\"'«„»”,.;:··!?")
    if not cleaned:
        return ""
    nfd = unicodedata.normalize("NFD", cleaned)
    rough = "\u0314" in nfd
    base = "".join(ch for ch in nfd if not unicodedata.combining(ch))
    out: List[str] = []
    i = 0
    while i < len(base):
        ch = base[i]
        low = ch.lower()
        nxt = base[i + 1].lower() if i + 1 < len(base) else ""
        if low == "γ" and nxt in ("γ", "κ", "ξ", "χ"):
            tr = "n"
        elif low in ("α", "ε", "ο") and nxt == "υ":
            tr = {"α": "au", "ε": "eu", "ο": "ou"}[low]
            i += 1
        elif low in ("α", "ε", "ο") and nxt == "ι":
            tr = {"α": "ai", "ε": "ei", "ο": "oi"}[low]
            i += 1
        else:
            tr = _GR_MAP.get(low, ch)
        if ch.isupper() and tr:
            tr = tr[0].upper() + tr[1:]
        out.append(tr)
        i += 1
    res = "".join(out)
    if rough and res and res[0].lower() in "aeiouyēō":
        res = ("H" if res[0].isupper() else "h") + res.lower()
    return res


def expand_morphology(code: str) -> str:
    if not code:
        return ""
    c = code.strip()
    cu = c.upper()
    if cu in _G_STANDALONE:
        return _G_STANDALONE[cu]
    if "-" in cu and cu.split("-", 1)[0] in _G_POS:
        parts = cu.split("-")
        tag = parts[0]
        pos = _G_POS[tag]
        rest = parts[1:]
        desc = [pos]
        if tag == "V" and rest:
            tvm = rest[0]
            t_prefix = ""
            if tvm.startswith("2") and len(tvm) >= 4:
                t_prefix = "2nd "
                tvm = tvm[1:]
            if len(tvm) >= 3:
                t_lbl = _G_TENSE.get(tvm[0], tvm[0])
                desc.append(
                    " ".join(
                        filter(
                            None,
                            [
                                t_prefix + t_lbl,
                                _G_VOICE.get(tvm[1], tvm[1]),
                                _G_MOOD.get(tvm[2], tvm[2]),
                            ],
                        )
                    )
                )
            if len(rest) >= 2:
                pn = rest[1]
                if len(pn) == 2 and pn[0] in "123":
                    desc.append(f"{pn[0]}p {_G_NUM.get(pn[1], pn[1])}")
                elif len(pn) >= 3 and pn[0] in _G_CASE:
                    desc.append(
                        f"{_G_CASE.get(pn[0], pn[0])} {_G_NUM.get(pn[1], pn[1])} {_G_GEN.get(pn[2], pn[2])}"
                    )
        elif rest:
            cng = rest[0]
            if tag == "S" and len(cng) == 5 and cng[0] in "123" and cng[1] in _G_NUM and cng[2] in _G_CASE:
                p_num = "Sg" if cng[1] == "S" else "Pl"
                desc.append(
                    f"{cng[0]}p {p_num} {_G_CASE[cng[2]]} {_G_NUM.get(cng[3], cng[3])} {_G_GEN.get(cng[4], cng[4])}"
                )
            elif len(cng) == 4 and cng[0] in "123" and cng[1] in _G_CASE:
                desc.append(
                    f"{cng[0]}p {_G_CASE[cng[1]]} {_G_NUM.get(cng[2], cng[2])} {_G_GEN.get(cng[3], cng[3])}"
                )
            elif len(cng) == 3 and cng[0] in "123" and cng[1] in _G_CASE and cng[2] in _G_NUM:
                desc.append(f"{cng[0]}p {_G_CASE[cng[1]]} {_G_NUM[cng[2]]}")
            elif len(cng) == 3 and cng[0] in _G_CASE:
                desc.append(
                    f"{_G_CASE[cng[0]]} {_G_NUM.get(cng[1], cng[1])} {_G_GEN.get(cng[2], cng[2])}"
                )
            elif len(cng) == 4 and cng[1] in _G_CASE:
                desc.append(
                    f"{_G_CASE[cng[1]]} {_G_NUM.get(cng[2], cng[2])} {_G_GEN.get(cng[3], cng[3])}"
                )
            elif cng == "NUI":
                desc.append("Indeclinable Numeral")
            elif cng == "PRI":
                desc.append("Indeclinable Proper")
            if len(rest) >= 2:
                suf = {"C": "Comparative", "S": "Superlative", "ATT": "Attic", "I": "Interrogative", "K": "Crasis"}.get(rest[1])
                if suf:
                    desc.append(suf)
        return " · ".join(desc)

    if c.startswith("H"):
        segs = [s for s in c.split("/") if s]
        out = []
        for s in segs:
            body = s[1:] if s.startswith("H") else s
            if not body:
                continue
            p = body[0]
            pos_map = {
                "V": "Verb", "N": "Noun", "A": "Adjective", "P": "Pronoun",
                "R": "Preposition", "C": "Conjunction", "D": "Adverb", "T": "Particle",
            }
            label = pos_map.get(p, p)
            if p == "V" and len(body) >= 4:
                stems = {"q": "Qal", "N": "Niphal", "p": "Piel", "P": "Pual", "h": "Hiphil", "H": "Hophal", "t": "Hithpael"}
                aspects = {"p": "Perfect", "i": "Imperfect", "w": "Wayyiqtol", "v": "Imperative", "r": "Participle", "a": "Inf.Abs", "c": "Inf.Const"}
                label = f"Verb ({stems.get(body[1], body[1])} {aspects.get(body[2], body[2])} {body[3:]})"
            elif p == "N" and len(body) >= 4:
                gmap = {"m": "Masc", "f": "Fem", "b": "Both", "c": "Common"}
                nmap = {"s": "Sg", "p": "Pl", "d": "Dual"}
                smap = {"a": "Abs", "c": "Const", "d": "Det"}
                parts_n = " ".join(filter(None, [gmap.get(body[2], ""), nmap.get(body[3], ""), smap.get(body[4:5], "")]))
                label = f"Noun ({parts_n})" if parts_n else "Noun"
            out.append(label)
        if out:
            return " + ".join(out)
    return code


def match_english_word_to_orig(
    words_list: List[dict], eng_word: str, eng_idx: int, eng_total: int
) -> int:
    """Find the best matching Greek/Hebrew word index for a selected English word."""
    if not words_list:
        return 0
    target = re.sub(r"[^a-z]", "", eng_word.lower())
    if not target:
        return 0

    best_idx = 0
    best_score = -1
    rel_eng = eng_idx / max(1, eng_total - 1) if eng_total > 1 else 0.0

    for idx, w in enumerate(words_list):
        score = 0
        ctx_tokens = re.findall(r"[a-z]+", f"{w.get('eng_ctx', '')} {w.get('gloss', '')}".lower())
        if target in ctx_tokens:
            score += 100
        elif len(target) >= 4 and any(
            t.startswith(target[:4]) or target.startswith(t[:4]) for t in ctx_tokens if len(t) >= 4
        ):
            score += 60
        elif len(target) >= 3 and any(target in t or t in target for t in ctx_tokens if len(t) >= 3):
            score += 35

        # Tie-break by relative position in the verse
        rel_orig = idx / max(1, len(words_list) - 1) if len(words_list) > 1 else 0.0
        pos_bonus = int((1.0 - abs(rel_eng - rel_orig)) * 10)
        total_score = score + pos_bonus
        if total_score > best_score:
            best_score = total_score
            best_idx = idx
    return best_idx


class ScholarStore:
    def __init__(self, db_path: str = SCHOLAR_DB_PATH) -> None:
        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None
        self._fallback_verses: Optional[Dict[int, dict]] = None
        self._has_headings = False
        self._has_footnotes = False
        self._has_lexicon = False
        self._has_xrefs = False
        self._open()

    def _open(self) -> None:
        if os.path.isfile(self.db_path):
            try:
                self.conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
                self.conn.row_factory = sqlite3.Row
                tables = {
                    r["name"]
                    for r in self.conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                if "verses" in tables:
                    self._has_headings = (
                        "headings" in tables
                        and self.conn.execute("SELECT 1 FROM headings LIMIT 1").fetchone() is not None
                    )
                    self._has_footnotes = (
                        "footnotes" in tables
                        and self.conn.execute("SELECT 1 FROM footnotes LIMIT 1").fetchone() is not None
                    )
                    self._has_lexicon = (
                        "words" in tables
                        and "lexicon" in tables
                        and self.conn.execute("SELECT 1 FROM words LIMIT 1").fetchone() is not None
                    )
                    self._has_xrefs = (
                        "xrefs" in tables
                        and self.conn.execute("SELECT 1 FROM xrefs LIMIT 1").fetchone() is not None
                    )
                    return
            except Exception:
                self.conn = None

        for p in LSB_FALLBACK_PATHS:
            if os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    vmap: Dict[int, dict] = {}
                    for item in data:
                        b = int(item.get("book", 0))
                        c = int(item.get("chapter", 0))
                        v = int(item.get("verse", 0))
                        txt = html.unescape(re.sub(r"<[^>]+>", " ", str(item.get("text", ""))))
                        txt = re.sub(r"\s+", " ", txt).strip()
                        bcv = make_bcv(b, c, v)
                        vmap[bcv] = {"bcv": bcv, "book": b, "chapter": c, "verse": v, "text": txt}
                    self._fallback_verses = vmap
                    break
                except Exception:
                    pass

    def status_summary(self) -> Tuple[bool, bool, bool, bool, bool]:
        has_bible = self.conn is not None or self._fallback_verses is not None
        return (
            has_bible,
            self._has_headings,
            self._has_footnotes,
            self._has_lexicon,
            self._has_xrefs,
        )

    def get_verses(self, start_bcv: int, end_bcv: int) -> List[dict]:
        if self.conn is not None:
            rows = self.conn.execute(
                "SELECT bcv, book, chapter, verse, text FROM verses WHERE bcv BETWEEN ? AND ? ORDER BY bcv ASC",
                (start_bcv, end_bcv),
            ).fetchall()
            return [dict(r) for r in rows]
        if self._fallback_verses is not None:
            return [
                self._fallback_verses[k]
                for k in sorted(self._fallback_verses)
                if start_bcv <= k <= end_bcv
            ]
        return []

    def get_headings(self, start_bcv: int, end_bcv: int) -> Dict[int, str]:
        if self.conn is None or not self._has_headings:
            return {}
        rows = self.conn.execute(
            "SELECT bcv, title FROM headings WHERE bcv BETWEEN ? AND ?",
            (start_bcv, end_bcv),
        ).fetchall()
        return {r["bcv"]: r["title"] for r in rows}

    def get_footnotes(self, start_bcv: int, end_bcv: int) -> Dict[int, List[str]]:
        if self.conn is None or not self._has_footnotes:
            return {}
        rows = self.conn.execute(
            "SELECT bcv, note FROM footnotes WHERE bcv BETWEEN ? AND ? ORDER BY id ASC",
            (start_bcv, end_bcv),
        ).fetchall()
        out: Dict[int, List[str]] = {}
        for r in rows:
            out.setdefault(r["bcv"], []).append(r["note"])
        return out

    def get_words_for_verse(self, bcv: int) -> List[dict]:
        if self.conn is None or not self._has_lexicon:
            return []
        rows = self.conn.execute(
            "SELECT pos, surface, translit, gloss, eng_ctx, strongs, morph, lemma FROM words WHERE bcv = ? ORDER BY pos ASC",
            (bcv,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["surface"] = re.sub(r"[\\:׃]+", "", (d.get("surface") or "")).strip()
            d["strongs"] = (d.get("strongs") or "").strip()
            d["morph"] = (d.get("morph") or "").strip()
            d["gloss"] = d.get("gloss") or ""
            d["lemma"] = d.get("lemma") or ""
            if not d.get("translit") and d["surface"]:
                d["translit"] = greek_to_translit(d["surface"])
            else:
                d["translit"] = d.get("translit") or ""
            out.append(d)
        return out

    def get_lexicon_entry(self, strongs_code: str) -> Optional[dict]:
        if self.conn is None or not self._has_lexicon or not strongs_code:
            return None
        code = strongs_code.strip().upper()
        row = self.conn.execute(
            "SELECT * FROM lexicon WHERE strongs = ? LIMIT 1", (code,)
        ).fetchone()
        if row:
            return dict(row)
        base = re.sub(r"[A-Z]+$", "", code)
        row = self.conn.execute(
            "SELECT * FROM lexicon WHERE strongs = ? OR base_strongs = ? LIMIT 1",
            (base, base),
        ).fetchone()
        return dict(row) if row else None

    def get_cross_refs(self, bcv: int, limit: int = 30) -> List[dict]:
        if self.conn is None or not self._has_xrefs:
            return []
        rows = self.conn.execute(
            "SELECT to_start_bcv, to_end_bcv, to_label, votes FROM xrefs WHERE from_bcv = ? ORDER BY votes DESC LIMIT ?",
            (bcv, limit),
        ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            preview_rows = self.get_verses(
                d["to_start_bcv"], min(d["to_end_bcv"], d["to_start_bcv"] + 2)
            )
            d["preview"] = " ".join(v["text"] for v in preview_rows)
            results.append(d)
        return results

    def search(self, query: str, limit: int = 60) -> List[Tuple[int, str, str]]:
        q = query.strip()
        if not q:
            return []
        if re.match(r"^[GHgh]\d{1,5}[A-Za-z]?$", q) and self.conn is not None and self._has_lexicon:
            code = q.upper()
            base = re.sub(r"[A-Z]+$", "", code)
            rows = self.conn.execute(
                """
                SELECT DISTINCT v.bcv, v.text
                FROM words w
                JOIN verses v ON v.bcv = w.bcv
                WHERE w.strongs = ? OR w.strongs LIKE ?
                ORDER BY v.bcv ASC
                LIMIT ?
                """,
                (code, base + "%", limit),
            ).fetchall()
            return [(r["bcv"], format_bcv(r["bcv"]), r["text"]) for r in rows]

        if self.conn is not None:
            escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            rows = self.conn.execute(
                "SELECT bcv, text FROM verses WHERE text LIKE ? ESCAPE '\\' ORDER BY bcv ASC LIMIT ?",
                (f"%{escaped}%", limit),
            ).fetchall()
            return [(r["bcv"], format_bcv(r["bcv"]), r["text"]) for r in rows]

        if self._fallback_verses is not None:
            ql = q.lower()
            out = []
            for k in sorted(self._fallback_verses):
                v = self._fallback_verses[k]
                if ql in v["text"].lower():
                    out.append((k, format_bcv(k), v["text"]))
                    if len(out) >= limit:
                        break
            return out
        return []

    def adjacent_chapter(self, current_bcv: int, delta: int) -> Tuple[int, int]:
        book, chap, _ = split_bcv(current_bcv)
        target_chap = chap + delta
        if self.conn is not None:
            if delta > 0:
                row = self.conn.execute(
                    "SELECT book, chapter FROM verses WHERE bcv > ? ORDER BY bcv ASC LIMIT 1",
                    (make_bcv(book, chap, 999),),
                ).fetchone()
            else:
                row = self.conn.execute(
                    "SELECT book, chapter FROM verses WHERE bcv < ? ORDER BY bcv DESC LIMIT 1",
                    (make_bcv(book, chap, 1),),
                ).fetchone()
            if row:
                nb, nc = row["book"], row["chapter"]
                return make_bcv(nb, nc, 1), make_bcv(nb, nc, 999)
        target_chap = max(1, target_chap)
        return make_bcv(book, target_chap, 1), make_bcv(book, target_chap, 999)

    def is_full_chapter(self, start_bcv: int, end_bcv: int) -> bool:
        sb, sc, sv = split_bcv(start_bcv)
        eb, ec, _ = split_bcv(end_bcv)
        if sb != eb or sc != ec or sv != 1:
            return False
        if self.conn is not None:
            row = self.conn.execute(
                "SELECT MAX(bcv) AS max_bcv FROM verses WHERE book = ? AND chapter = ?",
                (sb, sc),
            ).fetchone()
            return bool(row and row["max_bcv"] == end_bcv)
        if self._fallback_verses is not None:
            ch_bcvs = [k for k in self._fallback_verses if k // 1000 == start_bcv // 1000]
            return bool(ch_bcvs and max(ch_bcvs) == end_bcv)
        return False

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

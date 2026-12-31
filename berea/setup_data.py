import html
import json
import os
import re
import shutil
import sqlite3
import subprocess
import urllib.request
import zipfile
from typing import Dict, List, Optional, Tuple

from .books import USFM_TO_ID, format_range, make_bcv, resolve_book

def _default_berea_dir() -> str:
    env_dir = os.environ.get("BEREA_DATA_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return os.path.join(os.path.expanduser(xdg), "berea")
    return os.path.expanduser("~/.local/share/berea")


BEREA_DIR = _default_berea_dir()
RAW_DIR = os.path.join(BEREA_DIR, "raw")
SCHOLAR_DB = os.path.join(BEREA_DIR, "scholar.db")
SOLACE_LSB = os.path.expanduser("~/.local/share/solace/lsb.json")
LOCAL_LSB = os.path.join(BEREA_DIR, "lsb.json")


def _download(url: str, dest: str) -> bool:
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if shutil.which("curl"):
        res = subprocess.run(
            ["curl", "-fSL", "--retry", "2", "-A", "berea-setup/1.0", url, "-o", dest],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return res.returncode == 0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "berea-setup/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp, open(dest, "wb") as out:
            shutil.copyfileobj(resp, out)
        return True
    except Exception:
        return False


def _fetch_json(url: str):
    if shutil.which("curl"):
        res = subprocess.run(
            ["curl", "-fsSL", "-A", "berea-setup/1.0", url],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if res.returncode == 0:
            return json.loads(res.stdout.decode("utf-8"))
        return None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "berea-setup/1.0"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _ensure_lsb() -> str:
    if os.path.isfile(LOCAL_LSB):
        return LOCAL_LSB
    if os.path.isfile(SOLACE_LSB):
        return SOLACE_LSB
    print("-> Downloading Legacy Standard Bible (LSB)...")
    zip_p = os.path.join(RAW_DIR, "LSB.zip")
    if _download("https://bolls.life/static/translations/LSB.zip", zip_p):
        with zipfile.ZipFile(zip_p) as z:
            name = [n for n in z.namelist() if n.endswith(".json")][0]
            with open(LOCAL_LSB, "wb") as out:
                out.write(z.read(name))
        return LOCAL_LSB
    raise RuntimeError("Failed to obtain LSB.json")


def _load_lsb_into_db(conn: sqlite3.Connection, lsb_path: str) -> Tuple[int, int]:
    with open(lsb_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    verse_rows: List[Tuple[int, int, int, int, str]] = []
    heading_rows: List[Tuple[int, str]] = []

    for item in data:
        b = int(item.get("book", 0))
        c = int(item.get("chapter", 0))
        v = int(item.get("verse", 0))
        if not (b and c and v):
            continue
        bcv = make_bcv(b, c, v)
        raw = str(item.get("text", ""))

        # Extract authentic LSB section headings <b>...</b><br/>
        headings_found = re.findall(r"<b>(.*?)</b>", raw, flags=re.S)
        if headings_found:
            clean_h = " — ".join(
                re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", h))).strip()
                for h in headings_found
                if h.strip()
            )
            if clean_h:
                heading_rows.append((bcv, clean_h))

        body = re.sub(r"<b>.*?</b>\s*(?:<br\s*/?>)*", "", raw, flags=re.S)
        body = re.sub(r"<sup[^>]*>.*?</sup>", "", body, flags=re.S)
        body = re.sub(r"<br\s*/?>", " ", body)
        body = re.sub(r"<[^>]+>", "", body)
        body = html.unescape(body)
        body = re.sub(r"\s+", " ", body).strip()
        # Clean orphaned spaces left before punctuation when Bolls stripped footnote markers
        body = re.sub(r"\s+([,;:.!?])", r"\1", body)
        if body:
            verse_rows.append((bcv, b, c, v, body))

    conn.executemany(
        "INSERT OR REPLACE INTO verses (bcv, book, chapter, verse, text) VALUES (?, ?, ?, ?, ?)",
        verse_rows,
    )
    conn.executemany(
        "INSERT OR REPLACE INTO headings (bcv, title) VALUES (?, ?)",
        heading_rows,
    )
    conn.commit()
    return len(verse_rows), len(heading_rows)


def _clean_usfm_footnote(raw: str) -> str:
    txt = re.sub(r"\\fr\s+[^\\]+", "", raw)
    txt = re.sub(r"\\(?:fqa|ft|fq|fv|fk|fl|fp|xt|ior)\s*", "", txt)
    txt = re.sub(r"\\\+?[a-z]+\d*\*?", "", txt)
    txt = re.sub(r"\|[A-Z0-9]{2,4}\s+\d+[:\d\-]*", "", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", txt)


def _import_bsb_usfm(conn: sqlite3.Connection) -> Tuple[int, int]:
    zip_p = os.path.join(RAW_DIR, "bsb_usfm.zip")
    if not os.path.isfile(zip_p):
        print("-> Downloading scholarly footnotes & headings (BSB Public Domain USFM)...")
        if not _download("https://bereanbible.com/bsb_usfm.zip", zip_p):
            print("   Warning: could not download bsb_usfm.zip; skipping footnotes.")
            return 0, 0

    headings: List[Tuple[int, str]] = []
    footnotes: List[Tuple[int, str]] = []
    token_re = re.compile(r"\\(id|c|s\d?|ms\d?|mr|v)\s+([^\n\\]+)?")

    with zipfile.ZipFile(zip_p) as z:
        for name in sorted(z.namelist()):
            if not name.lower().endswith((".usfm", ".sfm")):
                continue
            text = z.read(name).decode("utf-8-sig", errors="replace").replace("\r\n", "\n")

            m_id = re.search(r"\\id\s+([A-Z0-9]{3})", text)
            if not m_id:
                continue
            book_id = USFM_TO_ID.get(m_id.group(1).upper())
            if not book_id:
                continue

            # Split sequentially on \c, \s*, \ms*, \mr, and \v markers across the entire book
            parts = re.split(r"(\\(?:c|s\d?|ms\d?|mr|v)\s+)", text)
            chap = 0
            pending_heading: List[str] = []

            i = 1
            while i < len(parts) - 1:
                tag = parts[i].strip()
                content = parts[i + 1]
                i += 2

                if tag == "\\c":
                    c_tok = content.strip().split()[0] if content.strip() else ""
                    if c_tok.isdigit():
                        chap = int(c_tok)
                elif tag.startswith(("\\s", "\\ms", "\\mr")):
                    first_line = content.splitlines()[0].strip() if content.strip() else ""
                    htxt = re.sub(r"\\[a-z]+\d*\*?", "", first_line).strip()
                    if htxt:
                        pending_heading.append(htxt)
                elif tag == "\\v" and chap > 0:
                    m_v = re.match(r"^(\d+)(?:-\d+)?\s*(.*)$", content, flags=re.S)
                    if not m_v:
                        continue
                    verse = int(m_v.group(1))
                    v_body = m_v.group(2)
                    bcv = make_bcv(book_id, chap, verse)
                    if pending_heading:
                        headings.append((bcv, " — ".join(pending_heading)))
                        pending_heading.clear()
                    for fn in re.findall(r"\\f\s+\S+\s+(.*?)\\f\*", v_body, flags=re.S):
                        clean_fn = _clean_usfm_footnote(fn)
                        if clean_fn:
                            footnotes.append((bcv, clean_fn))

    # Preserve authentic LSB headings exclusively per book; only use BSB headings if a book has none
    lsb_books = {
        r[0] // 1_000_000 for r in conn.execute("SELECT bcv FROM headings").fetchall()
    }
    fallback_headings = [
        (bcv, title) for bcv, title in headings if (bcv // 1_000_000) not in lsb_books
    ]
    if fallback_headings:
        conn.executemany(
            "INSERT OR IGNORE INTO headings (bcv, title) VALUES (?, ?)", fallback_headings
        )
    conn.executemany(
        "INSERT INTO footnotes (bcv, note) VALUES (?, ?)", footnotes
    )
    conn.commit()
    return len(fallback_headings), len(footnotes)


def _download_stepbible_files() -> Tuple[List[str], List[str]]:
    step_dir = os.path.join(RAW_DIR, "stepbible")
    os.makedirs(step_dir, exist_ok=True)
    word_files: List[str] = []
    lex_files: List[str] = []

    # Check already-downloaded files first
    for fn in sorted(os.listdir(step_dir)):
        full = os.path.join(step_dir, fn)
        if fn.startswith(("TAGNT ", "TAHOT ")) and fn.endswith(".txt"):
            word_files.append(full)
        elif fn.startswith(("TBESG ", "TBESH ")) and fn.endswith(".txt"):
            lex_files.append(full)

    if len(word_files) >= 6 and len(lex_files) >= 2:
        return word_files, lex_files

    master_zip = os.path.join(RAW_DIR, "stepbible_master.zip")
    if not os.path.isfile(master_zip):
        print("-> Downloading STEPBible-Data archive (TAHOT + TAGNT + BDB/AS)...")
        _download(
            "https://github.com/STEPBible/STEPBible-Data/archive/refs/heads/master.zip",
            master_zip,
        )
    if os.path.isfile(master_zip):
        with zipfile.ZipFile(master_zip) as z:
            for zname in sorted(z.namelist()):
                bname = os.path.basename(zname)
                if not bname.endswith(".txt"):
                    continue
                if bname.startswith(("TAGNT ", "TAHOT ", "TBESG ", "TBESH ")):
                    dest = os.path.join(step_dir, bname)
                    if not os.path.isfile(dest):
                        with open(dest, "wb") as out:
                            out.write(z.read(zname))
                    if bname.startswith(("TAGNT ", "TAHOT ")) and dest not in word_files:
                        word_files.append(dest)
                    elif bname.startswith(("TBESG ", "TBESH ")) and dest not in lex_files:
                        lex_files.append(dest)

    return sorted(word_files), sorted(lex_files)


def _parse_step_ref(ref_field: str) -> Optional[Tuple[int, Optional[int]]]:
    # Supports both 'Gen.1.1#01=L' and '41_Mat.001.001'
    m = re.match(r"^(?:\d+_)?([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)(?:#(\d+))?", ref_field.strip())
    if not m:
        return None
    b_tok, c_s, v_s, p_s = m.groups()
    bid = resolve_book(b_tok)
    if not bid:
        return None
    pos = int(p_s) if p_s else None
    return make_bcv(bid, int(c_s), int(v_s)), pos


def _import_stepbible(conn: sqlite3.Connection) -> Tuple[int, int]:
    word_files, lex_files = _download_stepbible_files()
    lex_count = 0
    word_count = 0

    lex_rows: List[Tuple[str, str, str, str, str, str, str]] = []
    for path in lex_files:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line or line[0] in ("#", "$", "\t"):
                    continue
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) < 7:
                    continue
                estr = parts[0].strip().upper()
                if not re.match(r"^[GH]\d+", estr):
                    continue
                m_d = re.match(r"^([GH]\d+[A-Za-z]?)", parts[1].strip())
                dstr = m_d.group(1).upper() if m_d else estr
                base_str = re.sub(r"[A-Z]+$", "", dstr)
                lemma = parts[3].strip()
                translit = parts[4].strip()
                pos = parts[5].strip()
                gloss = parts[6].strip()
                raw_def = parts[7].strip() if len(parts) > 7 else gloss
                clean_def = html.unescape(re.sub(r"<[^>]+>", " ", raw_def))
                clean_def = re.sub(r"\s+", " ", clean_def).strip() or gloss
                lex_rows.append((dstr, base_str, lemma, translit, pos, gloss, clean_def))
                if estr != dstr:
                    lex_rows.append((estr, re.sub(r"[A-Z]+$", "", estr), lemma, translit, pos, gloss, clean_def))
    if lex_rows:
        # Keep primary (first) TBESH/TBESG entry per Strong's code; never overwrite with compound/stub rows
        best_lex: Dict[str, Tuple[str, str, str, str, str, str, str]] = {}
        for row in lex_rows:
            code_k = row[0]
            cur_def = row[6]
            if code_k not in best_lex:
                best_lex[code_k] = row
            else:
                prev_def = best_lex[code_k][6]
                prev_is_stub = prev_def.lstrip().startswith(("Combined with", "Another name of"))
                cur_is_stub = cur_def.lstrip().startswith(("Combined with", "Another name of"))
                if prev_is_stub and not cur_is_stub and len(cur_def) > len(prev_def):
                    best_lex[code_k] = row
        conn.executemany(
            "INSERT OR REPLACE INTO lexicon (strongs, base_strongs, lemma, translit, pos, gloss, definition) VALUES (?, ?, ?, ?, ?, ?, ?)",
            list(best_lex.values()),
        )
        conn.commit()
        lex_count = len(lex_rows)

    for path in word_files:
        is_tagnt = os.path.basename(path).startswith("TAGNT")
        batch: List[Tuple[int, int, str, str, str, str, str, str, str]] = []
        last_bcv = -1
        seq_pos = 0

        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if not line or line[0] in ("#", "$", "\t"):
                    continue
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) < 5:
                    continue
                parsed_ref = _parse_step_ref(parts[0])
                if not parsed_ref:
                    continue
                bcv, explicit_pos = parsed_ref
                if bcv != last_bcv:
                    last_bcv = bcv
                    seq_pos = 1
                else:
                    seq_pos += 1
                pos = explicit_pos if explicit_pos is not None else seq_pos

                if is_tagnt:
                    # Modern TAGNT: 0:Ref, 1:Editions, 2:Greek, 3:English Translation, 4:Strongs, 5:Grammar, 6:Lemma, 7:Gloss
                    if len(parts) >= 8 and re.match(r"^[G]\d+", parts[4].strip().upper()):
                        surface = parts[2].strip()
                        eng_ctx = parts[3].strip()
                        strongs = parts[4].strip().upper()
                        morph = parts[5].strip()
                        lemma = parts[6].strip()
                        gloss = parts[7].strip() or eng_ctx
                        translit = ""
                    else:
                        # Older TAGNT fallback
                        w_raw = parts[1].strip()
                        m_wt = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", w_raw)
                        surface, translit = (
                            (m_wt.group(1).strip(), m_wt.group(2).strip())
                            if m_wt
                            else (w_raw, "")
                        )
                        eng_ctx = parts[2].strip()
                        gloss = eng_ctx
                        sg = parts[3].strip()
                        strongs, morph = (sg.split("=", 1) + [""])[:2]
                        strongs = strongs.split("+")[0].strip().upper()
                        lemma = parts[4].split("=", 1)[0].strip()
                else:
                    # TAHOT: 0:Ref, 1:Hebrew, 2:Translit, 3:English gloss, 4:dStrong, 5:Grammar
                    surface = parts[1].replace("/", "").strip()
                    translit = parts[2].replace(".", "").strip()
                    eng_ctx = parts[3].replace("/", " ").strip()
                    gloss = eng_ctx
                    dstrong = parts[4].strip()
                    m_brace = re.search(r"\{(H\d+[A-Za-z]?)\}", dstrong)
                    if m_brace:
                        strongs = m_brace.group(1).upper()
                    else:
                        m_any = re.search(r"(H\d+[A-Za-z]?)", dstrong)
                        strongs = m_any.group(1).upper() if m_any else ""
                    morph = parts[5].strip() if len(parts) > 5 else ""
                    lemma = surface

                if surface:
                    batch.append(
                        (bcv, pos, surface, translit, gloss, eng_ctx, strongs, morph, lemma)
                    )
                if len(batch) >= 25000:
                    conn.executemany(
                        "INSERT INTO words (bcv, pos, surface, translit, gloss, eng_ctx, strongs, morph, lemma) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        batch,
                    )
                    word_count += len(batch)
                    batch.clear()
        if batch:
            conn.executemany(
                "INSERT INTO words (bcv, pos, surface, translit, gloss, eng_ctx, strongs, morph, lemma) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                batch,
            )
            word_count += len(batch)
        conn.commit()
    return lex_count, word_count


def _parse_openbible_ref(token: str) -> Optional[int]:
    m = re.match(r"^([1-3]?[A-Za-z]+)\.(\d+)\.(\d+)$", token.strip())
    if not m:
        return None
    bid = resolve_book(m.group(1))
    if not bid:
        return None
    return make_bcv(bid, int(m.group(2)), int(m.group(3)))


def _import_openbible_xrefs(conn: sqlite3.Connection) -> int:
    zip_p = os.path.join(RAW_DIR, "cross-references.zip")
    if not os.path.isfile(zip_p):
        print("-> Downloading OpenBible Cross-References (~345k links)...")
        if not _download("https://a.openbible.info/data/cross-references.zip", zip_p):
            return 0

    total = 0
    batch: List[Tuple[int, int, int, str, int]] = []
    with zipfile.ZipFile(zip_p) as z:
        txt_name = [n for n in z.namelist() if n.endswith(".txt")][0]
        with z.open(txt_name, "r") as f:
            for raw_line in f:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line or line.startswith("#") or line.startswith("From Verse"):
                    continue
                parts = line.split("\t")
                if len(parts) < 3:
                    continue
                from_bcv = _parse_openbible_ref(parts[0])
                if not from_bcv:
                    continue
                try:
                    votes = int(parts[2])
                except ValueError:
                    votes = 0
                if votes < 1:
                    continue
                to_str = parts[1].strip()
                if "-" in to_str:
                    p1, p2 = to_str.split("-", 1)
                    s_bcv = _parse_openbible_ref(p1)
                    e_bcv = _parse_openbible_ref(p2)
                    if not s_bcv or not e_bcv:
                        continue
                else:
                    s_bcv = _parse_openbible_ref(to_str)
                    if not s_bcv:
                        continue
                    e_bcv = s_bcv
                label = format_range(s_bcv, e_bcv, short=True)
                batch.append((from_bcv, s_bcv, e_bcv, label, votes))
                if len(batch) >= 25000:
                    conn.executemany(
                        "INSERT INTO xrefs (from_bcv, to_start_bcv, to_end_bcv, to_label, votes) VALUES (?, ?, ?, ?, ?)",
                        batch,
                    )
                    total += len(batch)
                    batch.clear()
    if batch:
        conn.executemany(
            "INSERT INTO xrefs (from_bcv, to_start_bcv, to_end_bcv, to_label, votes) VALUES (?, ?, ?, ?, ?)",
            batch,
        )
        total += len(batch)
    conn.commit()
    return total


def build_scholar_db() -> None:
    os.makedirs(BEREA_DIR, mode=0o700, exist_ok=True)
    os.makedirs(RAW_DIR, mode=0o700, exist_ok=True)
    tmp_db = SCHOLAR_DB + ".tmp"
    if os.path.exists(tmp_db):
        os.unlink(tmp_db)

    conn = sqlite3.connect(tmp_db)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA synchronous=OFF")
    conn.executescript(
        """
        CREATE TABLE verses (bcv INTEGER PRIMARY KEY, book INTEGER, chapter INTEGER, verse INTEGER, text TEXT);
        CREATE TABLE headings (bcv INTEGER PRIMARY KEY, title TEXT);
        CREATE TABLE footnotes (id INTEGER PRIMARY KEY AUTOINCREMENT, bcv INTEGER, note TEXT);
        CREATE TABLE words (id INTEGER PRIMARY KEY AUTOINCREMENT, bcv INTEGER, pos INTEGER, surface TEXT, translit TEXT, gloss TEXT, eng_ctx TEXT, strongs TEXT, morph TEXT, lemma TEXT);
        CREATE TABLE lexicon (strongs TEXT PRIMARY KEY, base_strongs TEXT, lemma TEXT, translit TEXT, pos TEXT, gloss TEXT, definition TEXT);
        CREATE TABLE xrefs (id INTEGER PRIMARY KEY AUTOINCREMENT, from_bcv INTEGER, to_start_bcv INTEGER, to_end_bcv INTEGER, to_label TEXT, votes INTEGER);
        """
    )

    lsb_path = _ensure_lsb()
    print(f"-> Importing LSB text & headings from {lsb_path}...")
    v_cnt, lsb_h_cnt = _load_lsb_into_db(conn, lsb_path)
    print(f"   Loaded {v_cnt:,} LSB verses and {lsb_h_cnt:,} LSB section headings.")

    bsb_h_cnt, fn_cnt = _import_bsb_usfm(conn)
    print(f"   Loaded {fn_cnt:,} scholarly footnotes (and {bsb_h_cnt:,} supplemental headings).")

    lex_cnt, w_cnt = _import_stepbible(conn)
    print(f"   Loaded {lex_cnt:,} BDB/Abbott-Smith lexicon entries and {w_cnt:,} Hebrew/Greek words.")

    x_cnt = _import_openbible_xrefs(conn)
    print(f"   Loaded {x_cnt:,} ranked OpenBible cross-references.")

    print("-> Building SQLite indexes...")
    conn.executescript(
        """
        CREATE INDEX idx_footnotes_bcv ON footnotes(bcv);
        CREATE INDEX idx_words_bcv ON words(bcv);
        CREATE INDEX idx_words_strongs ON words(strongs);
        CREATE INDEX idx_lex_base ON lexicon(base_strongs);
        CREATE INDEX idx_xrefs_from ON xrefs(from_bcv, votes DESC);
        """
    )
    conn.commit()
    conn.close()
    os.replace(tmp_db, SCHOLAR_DB)
    print(f"\nDone! Reference database ready at {SCHOLAR_DB}")




TURKISH_SOURCES = (
    ("Kutsal Kitap (getBible)", "https://api.getbible.net/v2/turkish.json"),
    ("Yorumsuz Türkçe Çeviri", "https://raw.githubusercontent.com/thiagobodruk/bible/master/json/tr_ytc.json"),
)


def _clean_tr_verse(raw: object) -> str:
    txt = html.unescape(re.sub(r"<[^>]+>", " ", str(raw or "")))
    txt = re.sub(r"\s+", " ", txt).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", txt)


def _parse_turkish_json(data) -> List[Tuple[str, int, int, int, int, str]]:
    rows: List[Tuple[str, int, int, int, int, str]] = []
    # Shape A: getBible v2 envelope {"books": [{"nr": 1, "chapters": [{"chapter": 1, "verses": [{"verse": 1, "text": "..."}]}]}]}
    if isinstance(data, dict) and isinstance(data.get("books"), list):
        for b_idx, b_obj in enumerate(data["books"]):
            book = int(b_obj.get("nr") or b_obj.get("book") or (b_idx + 1))
            if not (1 <= book <= 66):
                continue
            for c_idx, c_obj in enumerate(b_obj.get("chapters", [])):
                chap = int(c_obj.get("chapter") or (c_idx + 1))
                if chap < 1:
                    continue
                for v_obj in c_obj.get("verses", []):
                    verse = int(v_obj.get("verse") or 0)
                    if not (1 <= verse < 1000):
                        continue
                    txt = _clean_tr_verse(v_obj.get("text", ""))
                    if txt:
                        rows.append(("TR", make_bcv(book, chap, verse), book, chap, verse, txt))
        return rows

    # Shape B: thiagobodruk [{"abbrev": "gn", "chapters": [["v1", "v2"], ...]}]
    if isinstance(data, list) and data and isinstance(data[0], dict) and "chapters" in data[0]:
        for b_idx, b_obj in enumerate(data[:66]):
            book = b_idx + 1
            for c_idx, ch_verses in enumerate(b_obj.get("chapters", [])):
                chap = c_idx + 1
                if not isinstance(ch_verses, list):
                    continue
                for v_idx, v_txt in enumerate(ch_verses):
                    verse = v_idx + 1
                    if not (1 <= verse < 1000):
                        continue
                    txt = _clean_tr_verse(v_txt)
                    if txt:
                        rows.append(("TR", make_bcv(book, chap, verse), book, chap, verse, txt))
        return rows

    # Shape C: flat Bolls-style [{"book": 1, "chapter": 1, "verse": 1, "text": "..."}]
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            book = int(item.get("book") or 0)
            chap = int(item.get("chapter") or 0)
            verse = int(item.get("verse") or 0)
            if not (1 <= book <= 66 and chap >= 1 and 1 <= verse < 1000):
                continue
            txt = _clean_tr_verse(item.get("text", ""))
            if txt:
                rows.append(("TR", make_bcv(book, chap, verse), book, chap, verse, txt))
    return rows



TURNTB_URL = "https://crosswire.org/ftpmirror/pub/sword/packages/rawzip/TurNTB.zip"


def _strip_osis_tags(raw: str) -> str:
    txt = re.sub(r"<index\b[^>]*/>", "", raw)
    txt = re.sub(r"<index\b[^>]*>.*?</index>", "", txt, flags=re.S)
    txt = re.sub(r"</?hi\b[^>]*>", "", txt)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", txt)


def _parse_tr_xref_token(tok: str, default_book: int = 0) -> Optional[Tuple[int, int, str]]:
    s = tok.strip().strip(".,;")
    if not s:
        return None
    s = s.replace("–", "-").replace("—", "-")
    m = re.match(
        r"^([1-3]?\s*\.?\s*[A-Za-z\u00C0-\u024F]+)\s*\.?\s*(\d+(?::\d+)?(?:\s*-\s*\d+(?::\d+)?)?)$",
        s,
    )
    if not m:
        return None
    b_tok, ref_part = m.group(1), m.group(2).strip()
    bid = resolve_book(b_tok)
    if not bid:
        return None
    from .books import parse_range as _pr
    parsed = _pr(f"{b_tok} {ref_part}")
    if parsed:
        sb, eb, _ = parsed
        return sb, eb, format_range(sb, eb, short=True, lang="tr")
    return None


def _parse_turntb_osis_imp(imp_text: str):
    verse_rows: List[Tuple[str, int, int, int, int, str]] = []
    heading_rows: List[Tuple[str, int, str]] = []
    footnote_rows: List[Tuple[str, int, str]] = []
    xref_rows: List[Tuple[str, int, int, int, str]] = []

    blocks = imp_text.split("$$$")
    last_heading_sig = None
    last_fn_set = set()
    last_xr_set = set()
    last_ch_txt = None
    pending_titles: List[str] = []

    for blk in blocks[1:]:
        if "\n" not in blk:
            continue
        key, body = blk.split("\n", 1)
        key = key.strip()
        m_key = re.match(r"^(.+?)\s+(\d+):(\d+)$", key)
        if not m_key:
            continue
        b_name, c_s, v_s = m_key.groups()
        chap, verse = int(c_s), int(v_s)
        if chap < 1 or verse < 1 or verse >= 1000:
            continue
        bid = resolve_book(b_name)
        if not bid:
            continue
        bcv = make_bcv(bid, chap, verse)

        # Split <title> tags into leading (before verse prose) vs trailing (after prose -> belongs to NEXT verse)
        leading_titles: List[str] = []
        trailing_titles: List[str] = []
        for tm in re.finditer(r"<title\b[^>]*>(.*?)</title>", body, flags=re.S):
            ct = _strip_osis_tags(tm.group(1))
            if not ct:
                continue
            prefix_raw = body[: tm.start()]
            prefix_clean = re.sub(r"<title\b[^>]*>.*?</title>", "", prefix_raw, flags=re.S)
            prefix_clean = re.sub(r"<note\b[^>]*>.*?</note>", "", prefix_clean, flags=re.S)
            prefix_text = _strip_osis_tags(prefix_clean)
            if prefix_text:
                if ct not in trailing_titles:
                    trailing_titles.append(ct)
            else:
                if ct not in leading_titles:
                    leading_titles.append(ct)

        titles: List[str] = []
        for ct in pending_titles + leading_titles:
            if ct and ct not in titles:
                titles.append(ct)
        pending_titles = []

        notes_fn = []
        notes_xr = []
        for attrs, inner in re.findall(r"<note\b([^>]*)>(.*?)</note>", body, flags=re.S):
            if 'type="crossReference"' in attrs or "crossReference" in attrs:
                cleaned_inner = re.sub(
                    r'<reference\b[^>]*type="annotateRef"[^>]*>.*?</reference>',
                    "",
                    inner,
                    flags=re.S,
                )
                refs = re.findall(r"<reference\b[^>]*>(.*?)</reference>", cleaned_inner, flags=re.S)
                ref_text = "; ".join(refs) if refs else _strip_osis_tags(cleaned_inner)
                for chunk in re.split(r"[;]", ref_text):
                    chunk = _strip_osis_tags(chunk)
                    parsed = _parse_tr_xref_token(chunk, default_book=bid)
                    if parsed:
                        notes_xr.append(parsed)
            else:
                cfn = _strip_osis_tags(inner)
                if cfn:
                    notes_fn.append(cfn)

        vbody = re.sub(r"<title\b[^>]*>.*?</title>", "", body, flags=re.S)
        vbody = re.sub(r"<note\b[^>]*>.*?</note>", "", vbody, flags=re.S)
        vtext = _strip_osis_tags(vbody)
        if not vtext:
            pending_titles.extend(titles + trailing_titles)
            continue

        is_dup_merged = (last_ch_txt == (bid, chap, vtext))
        last_ch_txt = (bid, chap, vtext)

        verse_rows.append(("TR", bcv, bid, chap, verse, vtext))

        if titles and not is_dup_merged:
            h_str = " — ".join(titles)
            if (bid, chap, h_str) != last_heading_sig:
                heading_rows.append(("TR", bcv, h_str))
                last_heading_sig = (bid, chap, h_str)

        # Carry any post-verse headings onto the next verse (even after merged blocks)
        if trailing_titles:
            for tt in trailing_titles:
                if tt not in pending_titles:
                    pending_titles.append(tt)

        if notes_fn and not is_dup_merged:
            fn_sig = (bid, chap, tuple(notes_fn))
            if fn_sig not in last_fn_set:
                last_fn_set.add(fn_sig)
                for fn in notes_fn:
                    footnote_rows.append(("TR", bcv, fn))

        if notes_xr and not is_dup_merged:
            xr_sig = (bid, chap, tuple((x[0], x[1]) for x in notes_xr))
            if xr_sig not in last_xr_set:
                last_xr_set.add(xr_sig)
                for sb, eb, lbl in notes_xr:
                    xref_rows.append(("TR", bcv, sb, eb, lbl))

    return verse_rows, heading_rows, footnote_rows, xref_rows


def _install_turntb_sword() -> Optional[Tuple[str, list, list, list, list]]:
    if not shutil.which("mod2imp"):
        return None
    sword_dir = os.path.join(RAW_DIR, "turntb")
    os.makedirs(sword_dir, mode=0o700, exist_ok=True)
    zp = os.path.join(RAW_DIR, "TurNTB.zip")
    if not os.path.isfile(zp):
        print("-> Downloading official CrossWire TurNTB (Kutsal Kitap Yeni Çeviri 2009/2013)...")
        if not _download(TURNTB_URL, zp):
            print("   Warning: failed to download TurNTB.zip")
            return None
    if not os.path.isdir(os.path.join(sword_dir, "mods.d")):
        with zipfile.ZipFile(zp) as z:
            z.extractall(sword_dir)
    print("-> Extracting OSIS text, headings, footnotes & cross-references via mod2imp...")
    env = dict(os.environ, SWORD_PATH=sword_dir)
    imp_out = subprocess.check_output(["mod2imp", "TurNTB"], env=env).decode("utf-8", errors="replace")
    vs, hs, fns, xrs = _parse_turntb_osis_imp(imp_out)
    if len(vs) < 20000:
        return None
    return "Kutsal Kitap Yeni Çeviri (TurNTB 2.1.1)", vs, hs, fns, xrs


def install_turkish_bible(tr_file: Optional[str] = None) -> int:
    os.makedirs(BEREA_DIR, mode=0o700, exist_ok=True)
    os.makedirs(RAW_DIR, mode=0o700, exist_ok=True)
    chosen_name = "Turkish Bible"
    rows: List[Tuple[str, int, int, int, int, str]] = []
    heading_rows: List[Tuple[str, int, str]] = []
    footnote_rows: List[Tuple[str, int, str]] = []
    xref_rows: List[Tuple[str, int, int, int, str]] = []

    if tr_file:
        src_path = os.path.expanduser(tr_file)
        if not os.path.isfile(src_path):
            raise FileNotFoundError(f"Turkish Bible JSON not found: {src_path}")
        print(f"-> Loading Turkish Bible from {src_path}...")
        with open(src_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        rows = _parse_turkish_json(data)
        chosen_name = os.path.basename(src_path)
    else:
        turntb = _install_turntb_sword()
        if turntb is not None:
            chosen_name, rows, heading_rows, footnote_rows, xref_rows = turntb
        else:
            if not shutil.which("mod2imp"):
                print("   Tip: install 'libsword-utils' (mod2imp) for authentic TurNTB headings, footnotes & cross-refs.")
            for label, url in TURKISH_SOURCES:
                print(f"-> Downloading Turkish Bible: {label}...")
                dest = os.path.join(RAW_DIR, "turkish_bible.json")
                if not _download(url, dest):
                    print(f"   Could not fetch {url}; trying next source...")
                    continue
                try:
                    with open(dest, "r", encoding="utf-8-sig") as f:
                        data = json.load(f)
                    cand = _parse_turkish_json(data)
                    if len(cand) >= 20000:
                        rows = cand
                        chosen_name = label
                        break
                    print(f"   Source returned only {len(cand)} verses; trying next source...")
                except Exception as exc:
                    print(f"   Could not parse {label}: {exc}")

    if not rows:
        raise RuntimeError(
            "Failed to load a Turkish Bible translation. "
            "You can pass a local JSON file with: berea --setup-tr --tr-file /path/to/tr.json"
        )

    conn = sqlite3.connect(SCHOLAR_DB)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS translations (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                lang TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_verses (
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                book INTEGER NOT NULL,
                chapter INTEGER NOT NULL,
                verse INTEGER NOT NULL,
                text TEXT NOT NULL,
                PRIMARY KEY (trans, bcv)
            );
            CREATE TABLE IF NOT EXISTS translation_headings (
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                title TEXT NOT NULL,
                PRIMARY KEY (trans, bcv)
            );
            CREATE TABLE IF NOT EXISTS translation_footnotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                note TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_xrefs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trans TEXT NOT NULL,
                from_bcv INTEGER NOT NULL,
                to_start_bcv INTEGER NOT NULL,
                to_end_bcv INTEGER NOT NULL,
                to_label TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_trans_verses_bcv ON translation_verses(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_headings_bcv ON translation_headings(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_footnotes_bcv ON translation_footnotes(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_xrefs_from ON translation_xrefs(trans, from_bcv);
            """
        )
        conn.execute("DELETE FROM translation_verses WHERE trans = 'TR'")
        conn.execute("DELETE FROM translation_headings WHERE trans = 'TR'")
        conn.execute("DELETE FROM translation_footnotes WHERE trans = 'TR'")
        conn.execute("DELETE FROM translation_xrefs WHERE trans = 'TR'")
        conn.execute(
            "INSERT OR REPLACE INTO translations (code, name, lang) VALUES ('TR', ?, 'tr')",
            (chosen_name,),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO translation_verses (trans, bcv, book, chapter, verse, text) VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        if heading_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO translation_headings (trans, bcv, title) VALUES (?, ?, ?)",
                heading_rows,
            )
        if footnote_rows:
            conn.executemany(
                "INSERT INTO translation_footnotes (trans, bcv, note) VALUES (?, ?, ?)",
                footnote_rows,
            )
        if xref_rows:
            conn.executemany(
                "INSERT INTO translation_xrefs (trans, from_bcv, to_start_bcv, to_end_bcv, to_label) VALUES (?, ?, ?, ?, ?)",
                xref_rows,
            )
        conn.commit()
    finally:
        conn.close()

    print(f"\nDone! Installed {chosen_name} into {SCHOLAR_DB}:")
    print(f"   Verses:           {len(rows):,}")
    print(f"   Section headings: {len(heading_rows):,}")
    print(f"   Footnotes:        {len(footnote_rows):,}")
    print(f"   Cross-references: {len(xref_rows):,}")
    print("Launch 'berea' and press 'L' anytime to toggle LSB <-> TR (separate notes_tr notebook).")
    return len(rows)



_WORD_RE = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*", flags=re.UNICODE)


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_osis_ref_to_bcv(raw_ref: str, lang: str = "en") -> Optional[Tuple[int, int, str]]:
    cleaned = raw_ref.strip()
    if not cleaned:
        return None

    def _one(part: str) -> Optional[Tuple[int, int, int]]:
        p = part.strip()
        if ":" in p and "." in p.split(":", 1)[1]:
            p = p.split(":", 1)[1]
        toks = p.split(".")
        if len(toks) < 2:
            return None
        bid = resolve_book(toks[0])
        if not bid:
            return None
        m_c = re.match(r"^(\d+)", toks[1])
        if not m_c:
            return None
        chap = int(m_c.group(1))
        if chap < 1:
            return None
        if len(toks) >= 3:
            m_v = re.match(r"^(\d+)", toks[2])
            if not m_v:
                return None
            verse = int(m_v.group(1))
            if not (1 <= verse < 1000):
                return None
            return bid, chap, verse
        return bid, chap, 1

    if "-" in cleaned:
        left, right = cleaned.split("-", 1)
        p1 = _one(left)
        p2 = _one(right)
        if not p1 or not p2:
            return None
        sb = make_bcv(*p1)
        eb = make_bcv(*p2)
        if len(right.split(".")) < 3:
            eb = make_bcv(p2[0], p2[1], 999)
        if sb <= eb:
            return sb, eb, format_range(sb, eb, short=True, lang=lang)
        return None
    p1 = _one(cleaned)
    if not p1:
        return None
    sb = make_bcv(*p1)
    eb = make_bcv(p1[0], p1[1], 999) if len(cleaned.split(".")) < 3 else sb
    return sb, eb, format_range(sb, eb, short=True, lang=lang)


def _extract_osis_note_text(elem) -> str:
    parts: List[str] = []

    def _walk(node, upper: bool = False) -> None:
        tag = _local_tag(node.tag) if isinstance(node.tag, str) else ""
        is_up = upper or (tag == "divineName")
        if node.text:
            parts.append(node.text.upper() if is_up else node.text)
        for ch in node:
            _walk(ch, is_up)
            if ch.tail:
                parts.append(ch.tail.upper() if upper else ch.tail)

    _walk(elem)
    txt = re.sub(r"\s+", " ", "".join(parts)).strip()
    return re.sub(r"\s+([,;:.!?])", r"\1", txt)


def _parse_osis_xml_file(xml_path: str, code: str, lang: str = "en"):
    import xml.etree.ElementTree as ET

    tcode = code.strip().upper()
    verse_rows: List[Tuple[str, int, int, int, int, str]] = []
    heading_rows: List[Tuple[str, int, str]] = []
    footnote_rows: List[Tuple[str, int, str]] = []
    xref_rows: List[Tuple[str, int, int, int, str]] = []
    strongs_rows: List[Tuple[str, int, int, str]] = []

    pending_titles: List[str] = []
    pending_title_fns: List[str] = []
    pending_title_xrs: List[Tuple[int, int, str]] = []
    cur_book_id = 0

    def _extract_title(t_elem) -> None:
        t_parts: List[str] = []

        def _twalk(node, upper: bool = False) -> None:
            tg = _local_tag(node.tag) if isinstance(node.tag, str) else ""
            if tg == "note":
                ntype = node.attrib.get("type", "")
                if ntype == "crossReference":
                    for ref_e in node.iter():
                        if isinstance(ref_e.tag, str) and _local_tag(ref_e.tag) == "reference":
                            oref = ref_e.attrib.get("osisRef", "")
                            parsed = _parse_osis_ref_to_bcv(oref, lang=lang)
                            if parsed:
                                pending_title_xrs.append(parsed)
                else:
                    fn_t = _extract_osis_note_text(node)
                    if fn_t:
                        pending_title_fns.append(fn_t)
                return
            is_up = upper or (tg == "divineName")
            if node.text:
                t_parts.append(node.text.upper() if is_up else node.text)
            for ch in node:
                _twalk(ch, is_up)
                if ch.tail:
                    t_parts.append(ch.tail.upper() if upper else ch.tail)

        _twalk(t_elem)
        ct = re.sub(r"\s+", " ", "".join(t_parts)).strip()
        if ct and ct not in pending_titles:
            pending_titles.append(ct)

    def _extract_verse(v_elem) -> None:
        nonlocal pending_titles, pending_title_fns, pending_title_xrs
        osis_id = v_elem.attrib.get("osisID", "")
        if not osis_id:
            return
        toks = osis_id.split(".")
        if len(toks) < 3:
            return
        bid = resolve_book(toks[0]) or cur_book_id
        if not bid:
            return
        m_c = re.match(r"^(\d+)", toks[1])
        m_v = re.match(r"^(\d+)", toks[2])
        if not m_c or not m_v:
            return
        chap, verse = int(m_c.group(1)), int(m_v.group(1))
        if chap < 1 or not (1 <= verse < 1000):
            return
        bcv = make_bcv(bid, chap, verse)

        if pending_titles:
            heading_rows.append((tcode, bcv, " — ".join(pending_titles)))
            pending_titles = []
        for fn in pending_title_fns:
            footnote_rows.append((tcode, bcv, fn))
        pending_title_fns = []
        for sb, eb, lbl in pending_title_xrs:
            xref_rows.append((tcode, bcv, sb, eb, lbl))
        pending_title_xrs = []

        segments: List[Tuple[str, str]] = []
        v_fns: List[str] = []
        v_xrs: List[Tuple[int, int, str]] = []

        def _vwalk(node, upper: bool = False, lemma: str = "") -> None:
            tg = _local_tag(node.tag) if isinstance(node.tag, str) else ""
            if tg == "note":
                ntype = node.attrib.get("type", "")
                if ntype == "crossReference":
                    found_ref = False
                    for ref_e in node.iter():
                        if isinstance(ref_e.tag, str) and _local_tag(ref_e.tag) == "reference":
                            oref = ref_e.attrib.get("osisRef", "")
                            parsed = _parse_osis_ref_to_bcv(oref, lang=lang)
                            if parsed:
                                v_xrs.append(parsed)
                                found_ref = True
                    if not found_ref:
                        nt = _extract_osis_note_text(node)
                        for tok in re.split(r"[;]", nt):
                            parsed = _parse_tr_xref_token(tok, default_book=bid)
                            if parsed:
                                v_xrs.append(parsed)
                else:
                    fn_t = _extract_osis_note_text(node)
                    if fn_t:
                        v_fns.append(fn_t)
                return
            if tg == "title":
                return
            if tg in ("l", "lb"):
                segments.append((" ", ""))
            is_up = upper or (tg == "divineName")
            cur_lem = lemma
            if tg == "w":
                raw_lem = node.attrib.get("lemma", "")
                codes = re.findall(r"strong:([GH]\d+[A-Za-z]?)", raw_lem)
                if codes:
                    cur_lem = " ".join(c.upper() for c in codes)
            if node.text:
                segments.append((node.text.upper() if is_up else node.text, cur_lem))
            for ch in node:
                _vwalk(ch, is_up, cur_lem)
                if ch.tail:
                    segments.append((ch.tail.upper() if upper else ch.tail, lemma))
            if tg == "l":
                segments.append((" ", ""))

        _vwalk(v_elem)

        raw_text_parts: List[Tuple[int, str]] = []
        full_raw = ""
        for seg_txt, seg_lem in segments:
            start_off = len(full_raw)
            full_raw += seg_txt
            if seg_lem:
                for wm in _WORD_RE.finditer(seg_txt):
                    raw_text_parts.append((start_off + wm.start(), seg_lem))

        vtext = re.sub(r"\s+", " ", full_raw).strip()
        vtext = re.sub(r"\s+([,;:.!?])", r"\1", vtext)
        if not vtext:
            return

        verse_rows.append((tcode, bcv, bid, chap, verse, vtext))
        for fn in v_fns:
            footnote_rows.append((tcode, bcv, fn))
        for sb, eb, lbl in v_xrs:
            xref_rows.append((tcode, bcv, sb, eb, lbl))

        if raw_text_parts:
            raw_word_starts = [m.start() for m in _WORD_RE.finditer(full_raw)]
            raw_pos_to_idx = {pos: idx for idx, pos in enumerate(raw_word_starts)}
            for pos, lem in raw_text_parts:
                w_idx = raw_pos_to_idx.get(pos)
                if w_idx is not None:
                    strongs_rows.append((tcode, bcv, w_idx, lem))

    in_header = False
    in_verse = False
    for event, elem in ET.iterparse(xml_path, events=("start", "end")):
        tg = _local_tag(elem.tag) if isinstance(elem.tag, str) else ""
        if event == "start":
            if tg == "header":
                in_header = True
            elif tg == "verse":
                in_verse = True
            elif tg == "div" and elem.attrib.get("type") == "book":
                cur_book_id = resolve_book(elem.attrib.get("osisID", "")) or 0
        else:
            if tg == "header":
                in_header = False
            elif tg == "title" and not in_header and not in_verse:
                _extract_title(elem)
                elem.clear()
            elif tg == "verse":
                _extract_verse(elem)
                elem.clear()
                in_verse = False
            elif tg in ("chapter", "div") and not in_verse:
                elem.clear()

    return verse_rows, heading_rows, footnote_rows, xref_rows, strongs_rows


def _save_translation_to_db(
    code: str,
    name: str,
    lang: str,
    verse_rows,
    heading_rows=None,
    footnote_rows=None,
    xref_rows=None,
    strongs_rows=None,
) -> None:
    tcode = code.strip().upper()
    conn = sqlite3.connect(SCHOLAR_DB)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS translations (
                code TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                lang TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_verses (
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                book INTEGER NOT NULL,
                chapter INTEGER NOT NULL,
                verse INTEGER NOT NULL,
                text TEXT NOT NULL,
                PRIMARY KEY (trans, bcv)
            );
            CREATE TABLE IF NOT EXISTS translation_headings (
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                title TEXT NOT NULL,
                PRIMARY KEY (trans, bcv)
            );
            CREATE TABLE IF NOT EXISTS translation_footnotes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                note TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_xrefs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trans TEXT NOT NULL,
                from_bcv INTEGER NOT NULL,
                to_start_bcv INTEGER NOT NULL,
                to_end_bcv INTEGER NOT NULL,
                to_label TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS translation_word_strongs (
                trans TEXT NOT NULL,
                bcv INTEGER NOT NULL,
                word_idx INTEGER NOT NULL,
                strongs TEXT NOT NULL,
                PRIMARY KEY (trans, bcv, word_idx)
            );
            CREATE INDEX IF NOT EXISTS idx_trans_verses_bcv ON translation_verses(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_headings_bcv ON translation_headings(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_footnotes_bcv ON translation_footnotes(trans, bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_xrefs_from ON translation_xrefs(trans, from_bcv);
            CREATE INDEX IF NOT EXISTS idx_trans_strongs_lookup ON translation_word_strongs(trans, bcv);
            """
        )
        for tbl in (
            "translation_verses",
            "translation_headings",
            "translation_footnotes",
            "translation_xrefs",
            "translation_word_strongs",
        ):
            conn.execute(f"DELETE FROM {tbl} WHERE trans = ?", (tcode,))
        conn.execute(
            "INSERT OR REPLACE INTO translations (code, name, lang) VALUES (?, ?, ?)",
            (tcode, name, (lang or "en").lower()),
        )
        conn.executemany(
            "INSERT OR REPLACE INTO translation_verses (trans, bcv, book, chapter, verse, text) VALUES (?, ?, ?, ?, ?, ?)",
            verse_rows,
        )
        if heading_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO translation_headings (trans, bcv, title) VALUES (?, ?, ?)",
                heading_rows,
            )
        if footnote_rows:
            conn.executemany(
                "INSERT INTO translation_footnotes (trans, bcv, note) VALUES (?, ?, ?)",
                footnote_rows,
            )
        if xref_rows:
            conn.executemany(
                "INSERT INTO translation_xrefs (trans, from_bcv, to_start_bcv, to_end_bcv, to_label) VALUES (?, ?, ?, ?, ?)",
                xref_rows,
            )
        if strongs_rows:
            conn.executemany(
                "INSERT OR REPLACE INTO translation_word_strongs (trans, bcv, word_idx, strongs) VALUES (?, ?, ?, ?)",
                strongs_rows,
            )
        conn.commit()
    finally:
        conn.close()


def install_custom_translation(
    code: str, file_path: str, name: Optional[str] = None, lang: str = "en"
) -> int:
    tcode = re.sub(r"[^A-Za-z0-9_]+", "", code.strip()).upper()
    if not tcode or tcode == "LSB":
        raise ValueError("Translation code must be alphanumeric (e.g. NRSVUE) and not LSB.")
    src_path = os.path.expanduser(file_path)
    if not os.path.isfile(src_path):
        raise FileNotFoundError(f"Translation file not found: {src_path}")
    disp_name = name or f"{tcode} ({os.path.basename(src_path)})"

    vs, hs, fns, xrs, sts = [], [], [], [], []
    low_p = src_path.lower()

    if low_p.endswith((".xml", ".osis")):
        print(f"-> Parsing OSIS XML {src_path}...")
        vs, hs, fns, xrs, sts = _parse_osis_xml_file(src_path, code=tcode, lang=lang)
    elif low_p.endswith(".zip"):
        with zipfile.ZipFile(src_path) as z:
            names = z.namelist()
            is_sword = any(n.endswith(".conf") and "mods.d/" in n for n in names)
            is_xml = [n for n in names if n.lower().endswith((".xml", ".osis"))]
        if is_sword:
            if not shutil.which("mod2imp"):
                raise RuntimeError("SWORD .zip import requires 'mod2imp' (sudo apt install libsword-utils).")
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                with zipfile.ZipFile(src_path) as z:
                    z.extractall(td)
                conf_files = [fn for fn in os.listdir(os.path.join(td, "mods.d")) if fn.endswith(".conf")]
                conf_txt = open(os.path.join(td, "mods.d", conf_files[0]), "r", encoding="utf-8", errors="replace").read()
                m_mod = re.search(r"^\[([^\]]+)\]", conf_txt, flags=re.M)
                if not m_mod:
                    raise RuntimeError("Could not read SWORD module name from .conf")
                env = dict(os.environ, SWORD_PATH=td)
                imp_out = subprocess.check_output(["mod2imp", m_mod.group(1)], env=env).decode("utf-8", errors="replace")
            raw_vs, raw_hs, raw_fns, raw_xrs = _parse_turntb_osis_imp(imp_out)
            vs = [(tcode, r[1], r[2], r[3], r[4], r[5]) for r in raw_vs]
            hs = [(tcode, r[1], r[2]) for r in raw_hs]
            fns = [(tcode, r[1], r[2]) for r in raw_fns]
            xrs = [(tcode, r[1], r[2], r[3], format_range(r[2], r[3], short=True, lang=lang)) for r in raw_xrs]
        elif is_xml:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                with zipfile.ZipFile(src_path) as z:
                    out_xml = z.extract(is_xml[0], td)
                vs, hs, fns, xrs, sts = _parse_osis_xml_file(out_xml, code=tcode, lang=lang)
        else:
            raise RuntimeError("Unsupported .zip layout (expected SWORD .conf or OSIS .xml).")
    else:
        with open(src_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        parsed = _parse_turkish_json(data)
        vs = [(tcode, r[1], r[2], r[3], r[4], r[5]) for r in parsed]

    if not vs:
        raise RuntimeError(f"Could not extract any verses from {src_path}")

    _save_translation_to_db(tcode, disp_name, lang, vs, hs, fns, xrs, sts)
    books_cnt = len({r[2] for r in vs})
    print(f"\nDone! Installed {tcode} ({disp_name}) into {SCHOLAR_DB}:")
    print(f"   Books:            {books_cnt}")
    print(f"   Verses:           {len(vs):,}")
    print(f"   Section headings: {len(hs):,}")
    print(f"   Footnotes:        {len(fns):,}")
    print(f"   Cross-references: {len(xrs):,}")
    print(f"   Word Strong's:    {len(sts):,}")
    print(f"Launch 'berea' and press 'L' to cycle LSB / TR / {tcode} (one unified notes vault!).")
    return len(vs)



NETFREE_URL = "https://crosswire.org/ftpmirror/pub/sword/packages/rawzip/NETfree.zip"


def _clean_net_symbols(text: str) -> str:
    # Decode legacy CrossWire NETfree textual-criticism font glyphs to clean readable text
    s = re.sub(r"Ì(?=[0-9])", "P", text)
    s = re.sub(r"Ë(?=[0-9])", "f", s)
    s = re.sub(r"(?<![A-Za-z])Ï(?![A-Za-z])", "Maj", s)
    return re.sub(r"\s+", " ", s).strip()


def install_net_bible() -> int:
    os.makedirs(BEREA_DIR, mode=0o700, exist_ok=True)
    os.makedirs(RAW_DIR, mode=0o700, exist_ok=True)
    if not shutil.which("mod2imp"):
        raise RuntimeError("NET Bible import requires 'mod2imp' (sudo apt install libsword-utils).")

    sword_dir = os.path.join(RAW_DIR, "netfree")
    os.makedirs(sword_dir, mode=0o700, exist_ok=True)
    zp = os.path.join(RAW_DIR, "NETfree.zip")
    if not os.path.isfile(zp):
        print("-> Downloading official CrossWire NETfree (NET Bible + 25k translator notes)...")
        if not _download(NETFREE_URL, zp):
            raise RuntimeError("Failed to download NETfree.zip")
    if not os.path.isdir(os.path.join(sword_dir, "mods.d")):
        with zipfile.ZipFile(zp) as z:
            z.extractall(sword_dir)

    print("-> Extracting NET OSIS text, headings & translator notes via mod2imp...")
    env = dict(os.environ, SWORD_PATH=sword_dir)
    imp_out = subprocess.check_output(["mod2imp", "NETfree"], env=env).decode("utf-8", errors="replace")
    raw_vs, raw_hs, raw_fns, raw_xrs = _parse_turntb_osis_imp(imp_out)
    if len(raw_vs) < 20000:
        raise RuntimeError(f"Unexpected NET verse count: {len(raw_vs)}")

    vs = [("NET", r[1], r[2], r[3], r[4], _clean_net_symbols(r[5])) for r in raw_vs]
    hs = [("NET", r[1], _clean_net_symbols(r[2])) for r in raw_hs]
    def _is_net_promo(txt: str) -> bool:
        tl = txt.lower()
        return (
            "provided the net bible" in tl
            or "bible.org/ministryfirst" in tl
            or "bible.org/upgrade" in tl
        )
    fns = [
        ("NET", r[1], cfn)
        for r in raw_fns
        for cfn in (_clean_net_symbols(r[2]),)
        if cfn and not _is_net_promo(cfn)
    ]
    xrs = [("NET", r[1], r[2], r[3], format_range(r[2], r[3], short=True, lang="en")) for r in raw_xrs]

    _save_translation_to_db("NET", "New English Translation (NETfree)", "en", vs, hs, fns, xrs)
    books_cnt = len({r[2] for r in vs})
    print(f"\nDone! Installed NET into {SCHOLAR_DB}:")
    print(f"   Books:            {books_cnt}")
    print(f"   Verses:           {len(vs):,}")
    print(f"   Section headings: {len(hs):,}")
    print(f"   Footnotes:        {len(fns):,}")
    print(f"   Cross-references: {len(xrs):,}")
    print("Launch 'berea' and press 'L' to cycle LSB / NET / NRSVUE / TR (one unified notes vault!).")
    print("Tip: press 'f' anytime to toggle NET's rich inline translator notes on/off.")
    return len(vs)


if __name__ == "__main__":
    build_scholar_db()

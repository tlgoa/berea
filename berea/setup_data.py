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
                base_str = re.sub(r"[A-Z]+$", "", estr)
                lemma = parts[3].strip()
                translit = parts[4].strip()
                pos = parts[5].strip()
                gloss = parts[6].strip()
                raw_def = parts[7].strip() if len(parts) > 7 else gloss
                clean_def = html.unescape(re.sub(r"<[^>]+>", " ", raw_def))
                clean_def = re.sub(r"\s+", " ", clean_def).strip() or gloss
                lex_rows.append((estr, base_str, lemma, translit, pos, gloss, clean_def))
    if lex_rows:
        conn.executemany(
            "INSERT OR REPLACE INTO lexicon (strongs, base_strongs, lemma, translit, pos, gloss, definition) VALUES (?, ?, ?, ?, ?, ?, ?)",
            lex_rows,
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

if __name__ == "__main__":
    build_scholar_db()

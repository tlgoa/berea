import re
from typing import Dict, List, Optional, Tuple

# Canonical 66 books: (book_id, Display Name, USFM 3-letter, aliases)
BOOKS: List[Tuple[int, str, str, Tuple[str, ...]]] = [
    (1, "Genesis", "GEN", ("gen", "ge", "gn")),
    (2, "Exodus", "EXO", ("exo", "exod", "ex")),
    (3, "Leviticus", "LEV", ("lev", "le", "lv")),
    (4, "Numbers", "NUM", ("num", "nu", "nm", "nb")),
    (5, "Deuteronomy", "DEU", ("deu", "deut", "dt")),
    (6, "Joshua", "JOS", ("jos", "josh")),
    (7, "Judges", "JDG", ("jdg", "judg", "jg")),
    (8, "Ruth", "RUT", ("rut", "rth", "ru")),
    (9, "1 Samuel", "1SA", ("1sa", "1sam", "1 sam", "1sm", "isam")),
    (10, "2 Samuel", "2SA", ("2sa", "2sam", "2 sam", "2sm", "iisam")),
    (11, "1 Kings", "1KI", ("1ki", "1kgs", "1 ki", "1 kgs", "ikgs")),
    (12, "2 Kings", "2KI", ("2ki", "2kgs", "2 ki", "2 kgs", "iikgs")),
    (13, "1 Chronicles", "1CH", ("1ch", "1chr", "1 chr", "ichr")),
    (14, "2 Chronicles", "2CH", ("2ch", "2chr", "2 chr", "iichr")),
    (15, "Ezra", "EZR", ("ezr", "ezra")),
    (16, "Nehemiah", "NEH", ("neh", "ne")),
    (17, "Esther", "EST", ("est", "esth", "es")),
    (18, "Job", "JOB", ("job", "jb")),
    (19, "Psalms", "PSA", ("psa", "ps", "psalm", "psalms", "pss")),
    (20, "Proverbs", "PRO", ("pro", "prov", "pr", "prv")),
    (21, "Ecclesiastes", "ECC", ("ecc", "eccl", "eccles", "qoheleth")),
    (22, "Song of Solomon", "SNG", ("sng", "song", "sos", "canticles", "cant")),
    (23, "Isaiah", "ISA", ("isa", "is")),
    (24, "Jeremiah", "JER", ("jer", "je", "jr")),
    (25, "Lamentations", "LAM", ("lam", "la")),
    (26, "Ezekiel", "EZK", ("ezk", "eze", "ezek")),
    (27, "Daniel", "DAN", ("dan", "da", "dn")),
    (28, "Hosea", "HOS", ("hos", "ho")),
    (29, "Joel", "JOL", ("jol", "joel", "jl")),
    (30, "Amos", "AMO", ("amo", "amos", "am")),
    (31, "Obadiah", "OBA", ("oba", "obad", "ob")),
    (32, "Jonah", "JON", ("jon", "jnh")),
    (33, "Micah", "MIC", ("mic", "mc")),
    (34, "Nahum", "NAM", ("nam", "nah", "na")),
    (35, "Habakkuk", "HAB", ("hab", "hb")),
    (36, "Zephaniah", "ZEP", ("zep", "zeph", "zp")),
    (37, "Haggai", "HAG", ("hag", "hg")),
    (38, "Zechariah", "ZEC", ("zec", "zech", "zc")),
    (39, "Malachi", "MAL", ("mal", "ml")),
    (40, "Matthew", "MAT", ("mat", "matt", "mt")),
    (41, "Mark", "MRK", ("mrk", "mk", "mar", "mark")),
    (42, "Luke", "LUK", ("luk", "lk", "lu")),
    (43, "John", "JHN", ("jhn", "jn", "joh")),
    (44, "Acts", "ACT", ("act", "ac", "acts")),
    (45, "Romans", "ROM", ("rom", "ro", "rm")),
    (46, "1 Corinthians", "1CO", ("1co", "1cor", "1 cor")),
    (47, "2 Corinthians", "2CO", ("2co", "2cor", "2 cor")),
    (48, "Galatians", "GAL", ("gal", "ga")),
    (49, "Ephesians", "EPH", ("eph", "ephes")),
    (50, "Philippians", "PHP", ("php", "phil", "pp")),
    (51, "Colossians", "COL", ("col", "co")),
    (52, "1 Thessalonians", "1TH", ("1th", "1thess", "1 thess")),
    (53, "2 Thessalonians", "2TH", ("2th", "2thess", "2 thess")),
    (54, "1 Timothy", "1TI", ("1ti", "1tim", "1 tim")),
    (55, "2 Timothy", "2TI", ("2ti", "2tim", "2 tim")),
    (56, "Titus", "TIT", ("tit", "ti")),
    (57, "Philemon", "PHM", ("phm", "phlm", "philem")),
    (58, "Hebrews", "HEB", ("heb", "he")),
    (59, "James", "JAS", ("jas", "jam", "jm")),
    (60, "1 Peter", "1PE", ("1pe", "1pet", "1 pet", "1pt")),
    (61, "2 Peter", "2PE", ("2pe", "2pet", "2 pet", "2pt")),
    (62, "1 John", "1JN", ("1jn", "1jhn", "1 john", "1jo")),
    (63, "2 John", "2JN", ("2jn", "2jhn", "2 john", "2jo")),
    (64, "3 John", "3JN", ("3jn", "3jhn", "3 john", "3jo")),
    (65, "Jude", "JUD", ("jud", "jude", "jd")),
    (66, "Revelation", "REV", ("rev", "re", "rv", "apoc")),
]

SINGLE_CHAPTER_BOOKS = {31, 57, 63, 64, 65}

BOOK_BY_ID: Dict[int, str] = {b[0]: b[1] for b in BOOKS}
USFM_TO_ID: Dict[str, int] = {b[2]: b[0] for b in BOOKS}
ID_TO_SHORT: Dict[int, str] = {b[0]: b[3][0].title() for b in BOOKS}

_ALIAS_MAP: Dict[str, int] = {}
for bid, name, usfm, aliases in BOOKS:
    _ALIAS_MAP[name.lower()] = bid
    _ALIAS_MAP[name.lower().replace(" ", "")] = bid
    _ALIAS_MAP[usfm.lower()] = bid
    for a in aliases:
        _ALIAS_MAP[a.lower()] = bid
        _ALIAS_MAP[a.lower().replace(" ", "")] = bid

# Extra STEPBible / OpenBible code mappings
_EXTRA_CODES = {
    "jdg": 7, "jug": 7, "rut": 8, "1sa": 9, "2sa": 10, "1ki": 11, "2ki": 12,
    "1ch": 13, "2ch": 14, "ezr": 15, "neh": 16, "est": 17, "psa": 19, "pro": 20,
    "ecc": 21, "sos": 22, "sol": 22, "sng": 22, "ezk": 26, "eze": 26, "jol": 29,
    "amo": 30, "oba": 31, "obad": 31, "jon": 32, "nah": 34, "nam": 34, "zep": 36,
    "zec": 38, "mat": 40, "mrk": 41, "mar": 41, "luk": 42, "jhn": 43, "joh": 43,
    "act": 44, "1co": 46, "2co": 47, "php": 50, "1th": 52, "2th": 53, "1ti": 54,
    "2ti": 55, "tit": 56, "phm": 57, "phlm": 57, "jas": 59, "jam": 59, "1pe": 60,
    "2pe": 61, "1jn": 62, "2jn": 63, "3jn": 64, "jud": 65,
}
_ALIAS_MAP.update(_EXTRA_CODES)


def make_bcv(book: int, chapter: int, verse: int) -> int:
    return book * 1_000_000 + chapter * 1_000 + verse


def split_bcv(bcv: int) -> Tuple[int, int, int]:
    book = bcv // 1_000_000
    rem = bcv % 1_000_000
    chap = rem // 1_000
    verse = rem % 1_000
    return book, chap, verse


def format_bcv(bcv: int, short: bool = False) -> str:
    b, c, v = split_bcv(bcv)
    name = ID_TO_SHORT.get(b, f"Book{b}") if short else BOOK_BY_ID.get(b, f"Book{b}")
    return f"{name} {c}:{v}"


def format_range(start_bcv: int, end_bcv: int, short: bool = False) -> str:
    sb, sc, sv = split_bcv(start_bcv)
    eb, ec, ev = split_bcv(end_bcv)
    name = ID_TO_SHORT.get(sb, f"Book{sb}") if short else BOOK_BY_ID.get(sb, f"Book{sb}")
    if sb == eb:
        if sc == ec:
            if sv == 1 and ev >= 999:
                return f"{name} {sc}"
            if sv == ev:
                return f"{name} {sc}:{sv}"
            return f"{name} {sc}:{sv}-{ev}"
        if sv == 1 and ev >= 999:
            return f"{name} {sc}-{ec}"
        return f"{name} {sc}:{sv}-{ec}:{ev}"
    ename = ID_TO_SHORT.get(eb, f"Book{eb}") if short else BOOK_BY_ID.get(eb, f"Book{eb}")
    return f"{name} {sc}:{sv}-{ename} {ec}:{ev}"


def resolve_book(token: str) -> Optional[int]:
    cleaned = re.sub(r"[.\s]+", " ", token.strip().lower())
    if cleaned in _ALIAS_MAP:
        return _ALIAS_MAP[cleaned]
    compact = cleaned.replace(" ", "")
    if compact in _ALIAS_MAP:
        return _ALIAS_MAP[compact]
    # Unique prefix match
    matches = [bid for bid, name, _, _ in BOOKS if name.lower().startswith(cleaned)]
    if len(matches) == 1:
        return matches[0]
    matches_c = [
        bid
        for bid, name, _, _ in BOOKS
        if name.lower().replace(" ", "").startswith(compact)
    ]
    if len(matches_c) == 1:
        return matches_c[0]
    return None


def parse_range(raw: str) -> Optional[Tuple[int, int, str]]:
    """Parse 'Rom 8:1-11', 'Gen 1:1-2:3', 'Ps 23', 'John 1:1', 'Jude 5-10' -> (start_bcv, end_bcv, label)."""
    s = raw.strip()
    if not s:
        return None
    s = s.replace("–", "-").replace("—", "-")
    m = re.match(r"^([1-3]?\s*[A-Za-z][A-Za-z.\s]*?)\s*(\d.*)$", s)
    if not m:
        # Book only -> chapter 1
        bid = resolve_book(s)
        if bid:
            sb = make_bcv(bid, 1, 1)
            eb = make_bcv(bid, 1, 999)
            return sb, eb, format_range(sb, eb)
        return None

    book_part, ref_part = m.group(1), m.group(2).strip()
    bid = resolve_book(book_part)
    if not bid:
        return None

    # c1:v1-c2:v2
    m_cc = re.match(r"^(\d+):(\d+)\s*-\s*(\d+):(\d+)$", ref_part)
    if m_cc:
        c1, v1, c2, v2 = map(int, m_cc.groups())
        if not (c1 >= 1 and c2 >= 1 and 1 <= v1 < 1000 and 1 <= v2 < 1000):
            return None
        sb, eb = make_bcv(bid, c1, v1), make_bcv(bid, c2, v2)
        if sb <= eb:
            return sb, eb, format_range(sb, eb)
        return None

    # c1:v1-v2
    m_cv = re.match(r"^(\d+):(\d+)\s*-\s*(\d+)$", ref_part)
    if m_cv:
        c1, v1, v2 = map(int, m_cv.groups())
        if not (c1 >= 1 and 1 <= v1 < 1000 and 1 <= v2 < 1000):
            return None
        sb, eb = make_bcv(bid, c1, v1), make_bcv(bid, c1, v2)
        if sb <= eb:
            return sb, eb, format_range(sb, eb)
        return None

    # c1:v1
    m_single = re.match(r"^(\d+):(\d+)$", ref_part)
    if m_single:
        c1, v1 = map(int, m_single.groups())
        if not (c1 >= 1 and 1 <= v1 < 1000):
            return None
        sb = make_bcv(bid, c1, v1)
        return sb, sb, format_range(sb, sb)

    # c1-c2 (chapters) or v1-v2 for single-chapter books
    m_cr = re.match(r"^(\d+)\s*-\s*(\d+)$", ref_part)
    if m_cr:
        a, b = map(int, m_cr.groups())
        if a < 1 or b < 1:
            return None
        if bid in SINGLE_CHAPTER_BOOKS:
            if a >= 1000 or b >= 1000:
                return None
            sb, eb = make_bcv(bid, 1, a), make_bcv(bid, 1, b)
        else:
            sb, eb = make_bcv(bid, a, 1), make_bcv(bid, b, 999)
        if sb <= eb:
            return sb, eb, format_range(sb, eb)
        return None

    # Single number: chapter (or verse if single-chapter book)
    if ref_part.isdigit():
        num = int(ref_part)
        if num < 1:
            return None
        if bid in SINGLE_CHAPTER_BOOKS and num > 1:
            if num >= 1000:
                return None
            sb = make_bcv(bid, 1, num)
            return sb, sb, format_range(sb, sb)
        sb, eb = make_bcv(bid, num, 1), make_bcv(bid, num, 999)
        return sb, eb, format_range(sb, eb)

    return None

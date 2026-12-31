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
    # Deuterocanonical / Apocrypha (used by editions like NRSVue)
    (67, "Tobit", "TOB", ("tob", "tobit")),
    (68, "Judith", "JDT", ("jdt", "judith")),
    (69, "Greek Esther", "ESG", ("esthgr", "gkesth", "esg", "greek esther")),
    (70, "Wisdom of Solomon", "WIS", ("wis", "wisdom", "wisdom of solomon")),
    (71, "Sirach", "SIR", ("sir", "sirach", "ben sira", "ecclesiasticus")),
    (72, "Baruch", "BAR", ("bar", "baruch", "epjer", "letjer", "letter of jeremiah")),
    (73, "Prayer of Azariah", "S3Y", ("prazar", "s3y", "prayer of azariah")),
    (74, "Susanna", "SUS", ("sus", "susanna")),
    (75, "Bel and the Dragon", "BEL", ("bel", "bel and the dragon")),
    (76, "1 Maccabees", "1MA", ("1macc", "1ma", "1 macc", "1 maccabees")),
    (77, "2 Maccabees", "2MA", ("2macc", "2ma", "2 macc", "2 maccabees")),
    (78, "3 Maccabees", "3MA", ("3macc", "3ma", "3 macc", "3 maccabees")),
    (79, "1 Esdras", "1ES", ("1esd", "1es", "1 esd", "1 esdras")),
    (80, "2 Esdras", "2ES", ("2esd", "2es", "2 esd", "2 esdras")),
    (81, "Prayer of Manasseh", "MAN", ("prman", "man", "prayer of manasseh")),
    (82, "Psalm 151", "PS2", ("addps", "ps151", "ps2", "psalm 151")),
    (83, "4 Maccabees", "4MA", ("4macc", "4ma", "4 macc", "4 maccabees")),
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


def _tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


TR_BOOK_NAMES: Dict[int, str] = {
    1: "Yaratılış", 2: "Mısır'dan Çıkış", 3: "Levililer", 4: "Çölde Sayım",
    5: "Yasa'nın Tekrarı", 6: "Yeşu", 7: "Hakimler", 8: "Rut",
    9: "1. Samuel", 10: "2. Samuel", 11: "1. Krallar", 12: "2. Krallar",
    13: "1. Tarihler", 14: "2. Tarihler", 15: "Ezra", 16: "Nehemya",
    17: "Ester", 18: "Eyüp", 19: "Mezmurlar", 20: "Özdeyişler",
    21: "Vaiz", 22: "Ezgiler Ezgisi", 23: "Yeşaya", 24: "Yeremya",
    25: "Ağıtlar", 26: "Hezekiel", 27: "Daniel", 28: "Hoşea",
    29: "Yoel", 30: "Amos", 31: "Ovadya", 32: "Yunus",
    33: "Mika", 34: "Nahum", 35: "Habakkuk", 36: "Sefanya",
    37: "Hagay", 38: "Zekeriya", 39: "Malaki",
    40: "Matta", 41: "Markos", 42: "Luka", 43: "Yuhanna",
    44: "Elçilerin İşleri", 45: "Romalılar", 46: "1. Korintliler", 47: "2. Korintliler",
    48: "Galatyalılar", 49: "Efesliler", 50: "Filipililer", 51: "Koloseliler",
    52: "1. Selanikliler", 53: "2. Selanikliler", 54: "1. Timoteos", 55: "2. Timoteos",
    56: "Titus", 57: "Filimon", 58: "İbraniler", 59: "Yakup",
    60: "1. Petrus", 61: "2. Petrus", 62: "1. Yuhanna", 63: "2. Yuhanna",
    64: "3. Yuhanna", 65: "Yahuda", 66: "Vahiy",
}

TR_BOOK_SHORT: Dict[int, str] = {
    1: "Yar", 2: "Çık", 3: "Lev", 4: "Say", 5: "Yas", 6: "Yeşu", 7: "Hak", 8: "Rut",
    9: "1Sa", 10: "2Sa", 11: "1Kr", 12: "2Kr", 13: "1Ta", 14: "2Ta", 15: "Ezr", 16: "Neh",
    17: "Est", 18: "Eyü", 19: "Mez", 20: "Özd", 21: "Vaiz", 22: "Ezg", 23: "Yeş", 24: "Yer",
    25: "Ağıt", 26: "Hez", 27: "Dan", 28: "Hoş", 29: "Yoel", 30: "Amo", 31: "Ova", 32: "Yun",
    33: "Mik", 34: "Nah", 35: "Hab", 36: "Sef", 37: "Hag", 38: "Zek", 39: "Mal",
    40: "Mat", 41: "Mar", 42: "Luk", 43: "Yuh", 44: "Elç", 45: "Rom", 46: "1Ko", 47: "2Ko",
    48: "Gal", 49: "Efe", 50: "Flp", 51: "Kol", 52: "1Se", 53: "2Se", 54: "1Ti", 55: "2Ti",
    56: "Tit", 57: "Flm", 58: "İbr", 59: "Yak", 60: "1Pe", 61: "2Pe", 62: "1Yu", 63: "2Yu",
    64: "3Yu", 65: "Yah", 66: "Vah",
}

_TR_EXTRA_ALIASES = {
    "yaratilis": 1, "tekvin": 1, "yar": 1,
    "cikis": 2, "misirdan cikis": 2, "misir'dan cikis": 2, "çıkış": 2, "çık": 2,
    "levililer": 3, "colde sayim": 4, "sayim": 4, "çölde sayım": 4, "say": 4,
    "yasanin tekrari": 5, "tesniye": 5, "yas": 5, "yesu": 6, "hakimler": 7,
    "1samuel": 9, "2samuel": 10, "1krallar": 11, "2krallar": 12,
    "1tarihler": 13, "2tarihler": 14, "eyup": 18, "mezmur": 19, "mez": 19,
    "zebur": 19, "ozdeyisler": 20, "ozd": 20, "ezgiler": 22, "yesaya": 23,
    "isaya": 23, "işaya": 23, "yeremya": 24, "agitlar": 25, "hez": 26,
    "hezekiel": 26, "hosea": 28, "ovadya": 31, "yunus": 32, "sefanya": 36,
    "zekeriya": 38, "markos": 41, "yuhanna": 43, "yuh": 43,
    "elcilerin isleri": 44, "elc": 44, "elçilerin işleri": 44, "romalilar": 45,
    "1korintliler": 46, "1kor": 46, "2korintliler": 47, "2kor": 47,
    "galatyalilar": 48, "efesliler": 49, "filipililer": 50, "koloseliler": 51,
    "1selanikliler": 52, "2selanikliler": 53, "1timoteos": 54, "2timoteos": 55,
    "filimon": 57, "ibraniler": 58, "ibr": 58, "yakup": 59, "1petrus": 60,
    "2petrus": 61, "1yuhanna": 62, "2yuhanna": 63, "3yuhanna": 64, "yahuda": 65,
    "vahiy": 66, "vah": 66, "va": 66, "yu": 43, "ef": 49, "yoe": 29,
    "ağı": 25, "agi": 25, "vai": 21, "ezg": 22, "yş": 6, "ys": 6, "yeşu": 6,
    "yeş": 23, "yes": 23, "yşa": 23, "ysa": 23, "yşu": 6, "ysu": 6, "mıs": 2, "mis": 2, "1yu": 62, "2yu": 63, "3yu": 64,
    "1se": 52, "2se": 53, "1ti": 54, "2ti": 55, "1pe": 60, "2pe": 61,
    "1ta": 13, "2ta": 14, "1kr": 11, "2kr": 12, "1sa": 9, "2sa": 10,
    "1ko": 46, "2ko": 47, "flp": 50, "flm": 57, "kol": 51, "gal": 48,
    "tit": 56, "mal": 39, "hag": 37, "hab": 35, "nah": 34, "mik": 33,
    "zek": 38, "rut": 8, "est": 17, "ezr": 15, "neh": 16, "dan": 27,
    "amo": 30, "ova": 31, "yun": 32, "sef": 36, "yer": 24, "hak": 7,
    "lev": 3, "mat": 40, "mar": 41, "luk": 42, "rom": 45, "yak": 59,
    "yah": 65, "hoş": 28, "hos": 28, "eyü": 18, "eyu": 18, "özd": 20,
    "elç": 44, "çık": 2, "say": 4, "yas": 5, "hez": 26, "ibr": 58, "İbr": 58,
}

for _bid, _tname in TR_BOOK_NAMES.items():
    _tl = _tr_lower(_tname)
    _ALIAS_MAP[_tl] = _bid
    _ALIAS_MAP[_tl.replace(" ", "").replace(".", "").replace("'", "")] = _bid
for _alias, _bid in _TR_EXTRA_ALIASES.items():
    _al = _tr_lower(_alias)
    _ALIAS_MAP[_al] = _bid
    _ALIAS_MAP[_al.replace(" ", "").replace(".", "").replace("'", "")] = _bid


def make_bcv(book: int, chapter: int, verse: int) -> int:
    return book * 1_000_000 + chapter * 1_000 + verse


def split_bcv(bcv: int) -> Tuple[int, int, int]:
    book = bcv // 1_000_000
    rem = bcv % 1_000_000
    chap = rem // 1_000
    verse = rem % 1_000
    return book, chap, verse


def _book_name(bid: int, short: bool = False, lang: str = "en") -> str:
    if lang == "tr":
        return TR_BOOK_SHORT.get(bid, f"Kitap{bid}") if short else TR_BOOK_NAMES.get(bid, f"Kitap{bid}")
    return ID_TO_SHORT.get(bid, f"Book{bid}") if short else BOOK_BY_ID.get(bid, f"Book{bid}")


def format_bcv(bcv: int, short: bool = False, lang: str = "en") -> str:
    b, c, v = split_bcv(bcv)
    return f"{_book_name(b, short=short, lang=lang)} {c}:{v}"


def format_range(start_bcv: int, end_bcv: int, short: bool = False, lang: str = "en") -> str:
    sb, sc, sv = split_bcv(start_bcv)
    eb, ec, ev = split_bcv(end_bcv)
    name = _book_name(sb, short=short, lang=lang)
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
    ename = _book_name(eb, short=short, lang=lang)
    return f"{name} {sc}:{sv}-{ename} {ec}:{ev}"


_ROMAN_PREFIX = {"iv": "4", "ıv": "4", "iii": "3", "ııı": "3", "ii": "2", "ıı": "2", "i": "1", "ı": "1"}
_LONG_BOOK_ALIASES = {
    "revelation of john": 66,
    "song of songs": 22,
    "psalm": 19,
}


def resolve_book(token: str) -> Optional[int]:
    cleaned = re.sub(r"[.\s]+", " ", _tr_lower(token.strip())).strip()
    if cleaned in _LONG_BOOK_ALIASES:
        return _LONG_BOOK_ALIASES[cleaned]
    m_rom = re.match(r"^(iv|ıv|iii|ııı|ii|ıı|i|ı)\s+(.+)$", cleaned)
    if m_rom:
        cleaned = f"{_ROMAN_PREFIX[m_rom.group(1)]} {m_rom.group(2)}"
    if cleaned in _ALIAS_MAP:
        return _ALIAS_MAP[cleaned]
    compact = cleaned.replace(" ", "").replace("'", "")
    if compact in _ALIAS_MAP:
        return _ALIAS_MAP[compact]
    # Unique prefix match (English + Turkish names)
    matches = [
        bid
        for bid, name, _, _ in BOOKS
        if _tr_lower(name).startswith(cleaned) or _tr_lower(TR_BOOK_NAMES.get(bid, "")).startswith(cleaned)
    ]
    if len(matches) == 1:
        return matches[0]
    matches_c = [
        bid
        for bid, name, _, _ in BOOKS
        if _tr_lower(name).replace(" ", "").startswith(compact)
        or _tr_lower(TR_BOOK_NAMES.get(bid, "")).replace(" ", "").replace("'", "").startswith(compact)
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
    m = re.match(r"^([1-4]?\s*\.?\s*[A-Za-z\u00C0-\u024F][A-Za-z.\s'’\u00C0-\u024F]*?)\s*(\d.*)$", s)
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

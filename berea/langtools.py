import bisect
import glob
import gzip
import html
import os
import re
from typing import Dict, List, Tuple

def _default_berea_dir() -> str:
    env_dir = os.environ.get("BEREA_DATA_DIR")
    if env_dir:
        return os.path.expanduser(env_dir)
    xdg = os.environ.get("XDG_DATA_HOME")
    if xdg:
        return os.path.join(os.path.expanduser(xdg), "berea")
    return os.path.expanduser("~/.local/share/berea")


WIKTIONARY_CANDIDATES = (
    os.path.join(_default_berea_dir(), "tr_en_wiktionary.tsv"),
    os.path.expanduser("~/.local/share/solace/tr_en_wiktionary.tsv"),
)

WORD_FILES = (
    "/usr/share/dict/words",
    "/usr/share/dict/american-english",
    "/usr/share/dict/british-english",
)

B64_MAP: Dict[str, int] = {
    ch: idx
    for idx, ch in enumerate(
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    )
}

# Core English + theological/exegetical terms for instant Tab completion
CORE_EN_WORDS: List[str] = sorted(
    {
        "accusative", "adoption", "allegory", "allusion", "amen", "anointed",
        "antithesis", "aorist", "apocalypse", "apocalyptic", "apostle",
        "apostolic", "aramaic", "atone", "atonement", "authority", "baptism",
        "beatitude", "blessing", "bondservant", "calling", "canon", "canonical",
        "chiasm", "chiastic", "christology", "clause", "commandment",
        "commentary", "compassion", "condemnation", "confession", "conscience",
        "context", "contrast", "covenant", "covenantal", "creation", "cross",
        "crucifixion", "dative", "deliverance", "deuteronomy", "discipleship",
        "dispensation", "doctrine", "doxology", "ecclesiology", "edification",
        "election", "encouragement", "epistle", "eschatology", "eternal",
        "ethics", "exegesis", "exegetical", "exhortation", "exile", "exodus",
        "expiation", "faith", "faithfulness", "fellowship", "flesh",
        "forgiveness", "fulfillment", "genitive", "gentiles", "glory",
        "gospel", "grace", "gratitude", "greek", "hebrew", "hermeneutics",
        "holiness", "holy", "hope", "hospitality", "humility", "idol",
        "idolatry", "image", "immanuel", "imperative", "imputation",
        "incarnation", "indicative", "inheritance", "iniquity", "intercession",
        "interpretation", "israel", "judgment", "justification", "kingdom",
        "kingship", "lament", "law", "lemma", "lexicon", "literary",
        "liturgy", "logos", "lordship", "love", "lovingkindness", "manuscript",
        "masoretic", "mediator", "meditate", "mercy", "messiah", "messianic",
        "metaphor", "ministry", "miracle", "morphology", "mosaic", "mystery",
        "narrative", "nominative", "obedience", "offering", "old", "oracle",
        "parable", "parallel", "parallelism", "parousia", "participle",
        "passage", "passion", "passover", "pastoral", "patience", "patriarch",
        "pauline", "peace", "pentateuch", "perfect", "pericope", "persecution",
        "perseverance", "pharisee", "piety", "pneumatology", "poetry",
        "prayer", "preaching", "predestination", "priesthood", "promise",
        "prophecy", "prophet", "prophetic", "propitiation", "proverb",
        "providence", "psalm", "purpose", "ransom", "reconciliation",
        "redeem", "redemption", "redemptive", "reflection", "regeneration",
        "remnant", "repentance", "restoration", "resurrection", "revelation",
        "righteous", "righteousness", "sabbath", "sacrifice", "salvation",
        "sanctification", "sanctuary", "scripture", "scroll", "septuagint",
        "sermon", "servant", "shepherd", "sin", "sovereignty", "spirit",
        "spiritual", "steadfast", "stewardship", "structure", "subjunctive",
        "suffering", "synoptic", "tabernacle", "teaching", "temple",
        "temptation", "testament", "thanksgiving", "theology", "theological",
        "torah", "tradition", "transgression", "trinity", "trust", "truth",
        "typology", "understanding", "union", "verse", "vocation", "wisdom",
        "witness", "word", "worship", "wrath", "yahweh", "zeal",
    }
)

BUILTIN_TR_EN: List[Tuple[str, str]] = [
    ("lütuf", "grace, favor, mercy, kindness"),
    ("merhamet", "mercy, compassion"),
    ("şefkat", "compassion, tenderness"),
    ("kurtuluş", "salvation, deliverance, redemption"),
    ("iman", "faith, belief"),
    ("sadakat", "faithfulness, loyalty"),
    ("ahd", "covenant, vow"),
    ("antlaşma", "covenant, treaty"),
    ("tövbe", "repentance"),
    ("bağışlanma", "forgiveness, pardon"),
    ("kutsallık", "holiness, sanctity"),
    ("doğruluk", "righteousness, truth"),
    ("adalet", "justice, righteousness"),
    ("günah", "sin, transgression"),
    ("kurban", "sacrifice, offering"),
    ("diriliş", "resurrection"),
    ("vahiy", "revelation"),
    ("peygamber", "prophet"),
    ("elçi", "apostle, messenger"),
    ("müjde", "gospel, good news"),
    ("umut", "hope"),
    ("huzur", "peace, serenity"),
    ("bilgelik", "wisdom"),
    ("hikmet", "wisdom"),
    ("tevazu", "humility"),
    ("itaat", "obedience"),
    ("minnet", "gratitude"),
    ("şükür", "thanksgiving, gratitude"),
    ("tapınma", "worship"),
    ("ibadet", "worship"),
    ("dua", "prayer"),
    ("miras", "inheritance"),
    ("krallık", "kingdom"),
    ("çoban", "shepherd"),
    ("kuzu", "lamb"),
    ("ışık", "light"),
    ("karanlık", "darkness"),
    ("hakikat", "truth"),
    ("ruh", "spirit, soul"),
    ("yürek", "heart"),
    ("sabır", "patience, endurance"),
    ("dayanıklılık", "endurance, perseverance"),
]


def tr_lower(text: str) -> str:
    return text.replace("İ", "i").replace("I", "ı").lower()


def _dict_b64_int(token: str) -> int:
    val = 0
    for ch in token:
        val = (val << 6) | B64_MAP[ch]
    return val


class LanguageAssistant:
    def __init__(self) -> None:
        self._words_loaded = False
        self._words: List[str] = list(CORE_EN_WORDS)
        self._user_words: set = set()
        self._dicts_loaded = False
        self._en_tr: Dict[str, List[str]] = {}
        self._tr_en: Dict[str, List[str]] = {}
        self._rev_tr_en: Dict[str, List[Tuple[int, int, str, str]]] = {}
        self._tr_inflect: Dict[str, str] = {}
        self._entry_count: int = 0

    def load_words_if_needed(self) -> None:
        if self._words_loaded:
            return
        self._words_loaded = True
        merged = set(CORE_EN_WORDS)
        for path in WORD_FILES:
            if os.path.isfile(path):
                try:
                    with open(path, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            w = line.strip()
                            if 2 <= len(w) <= 24 and w.isascii() and w.isalpha() and w.islower():
                                merged.add(w)
                    break
                except OSError:
                    pass
        merged.update(self._user_words)
        self._words = sorted(merged)

    def learn_from_texts(self, texts: List[str]) -> None:
        added = False
        for text in texts:
            for w in re.findall(r"\b[A-Za-z]{3,24}\b", text):
                lw = w.lower()
                if lw not in self._user_words:
                    self._user_words.add(lw)
                    added = True
        if added and self._words_loaded:
            self._words = sorted(set(self._words) | self._user_words)

    def complete_prefix(self, prefix: str, limit: int = 5) -> List[str]:
        if len(prefix) < 2 or not prefix.isascii() or not prefix.isalpha():
            return []
        self.load_words_if_needed()
        low = prefix.lower()
        idx = bisect.bisect_left(self._words, low)
        user_hits: List[str] = []
        dict_hits: List[str] = []
        scan = idx
        while scan < len(self._words) and self._words[scan].startswith(low):
            candidate = self._words[scan]
            if candidate != low:
                if candidate in self._user_words:
                    user_hits.append(candidate)
                else:
                    dict_hits.append(candidate)
                if len(user_hits) + len(dict_hits) >= 40:
                    break
            scan += 1
        combined = (user_hits + dict_hits)[:limit]
        if prefix[0].isupper():
            return [w[0].upper() + w[1:] for w in combined]
        return combined

    def _add_pair(self, table: Dict[str, List[str]], key: str, val: str) -> None:
        k = tr_lower(key.strip())
        v = val.strip()
        if not k or not v:
            return
        bucket = table.setdefault(k, [])
        if v not in bucket and len(bucket) < 5:
            bucket.append(v)

    def _load_wiktionary_tsv(self, path: str) -> int:
        if not os.path.isfile(path):
            return 0
        loaded = 0
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    parts = line.rstrip("\r\n").split("\t", 1)
                    if len(parts) < 2:
                        continue
                    forms = [tr_lower(x.strip()) for x in parts[0].split("|") if x.strip()]
                    if not forms:
                        continue
                    lemma = forms[0]
                    raw_html = parts[1]
                    li_items = re.findall(r"<li[^>]*>(.*?)</li>", raw_html, flags=re.S)
                    senses: List[str] = []
                    for item in li_items:
                        txt = html.unescape(re.sub(r"<[^>]+>", " ", item))
                        txt = re.sub(r"\s+", " ", txt).strip(" ;.")
                        if txt:
                            senses.append(txt)
                    if not senses:
                        txt = html.unescape(re.sub(r"<[^>]+>", " ", raw_html))
                        txt = re.sub(r"\s+", " ", txt).strip(" ;.")
                        if txt:
                            senses.append(txt)
                    if not senses:
                        continue
                    meaning = "; ".join(senses[:6])
                    self._add_pair(self._tr_en, lemma, meaning)
                    for inf in forms[1:]:
                        if inf and inf != lemma and inf not in self._tr_inflect:
                            self._tr_inflect[inf] = lemma
                    for s in senses[:3]:
                        clean_en = re.sub(r"\([^)]*\)", "", s).strip()
                        for part in re.split(r"[,;/]", clean_en):
                            w = part.strip().lower()
                            if w.startswith("to "):
                                w = w[3:].strip()
                            if 2 <= len(w) <= 28 and len(w.split()) <= 2 and w.replace(" ", "").isalpha():
                                self._add_pair(self._en_tr, w, lemma)
                    loaded += 1
        except OSError:
            pass
        return loaded

    def _load_dictd_database(
        self, idx_path: str, target: Dict[str, List[str]], reverse_tr: bool = False
    ) -> int:
        base = idx_path[:-6]
        dz_path = base + ".dict.dz"
        plain_path = base + ".dict"
        try:
            if os.path.isfile(dz_path):
                with gzip.open(dz_path, "rb") as f:
                    raw_dict = f.read()
            elif os.path.isfile(plain_path):
                with open(plain_path, "rb") as f:
                    raw_dict = f.read()
            else:
                return 0
        except OSError:
            return 0
        loaded = 0
        try:
            with open(idx_path, "r", encoding="utf-8", errors="replace") as idx_f:
                for line in idx_f:
                    parts = line.rstrip("\r\n").split("\t")
                    if len(parts) < 3:
                        continue
                    head, off_s, len_s = parts[0], parts[1], parts[2]
                    if not head or head.startswith("00-database") or head.startswith("00database"):
                        continue
                    try:
                        off = _dict_b64_int(off_s)
                        length = _dict_b64_int(len_s)
                    except KeyError:
                        continue
                    entry_raw = raw_dict[off : off + length].decode("utf-8", errors="replace")
                    lines = [l.strip() for l in entry_raw.splitlines() if l.strip()]
                    if not lines:
                        continue
                    first_clean = re.sub(r"\s*/[^/]+/", "", lines[0]).strip()
                    if len(lines) > 1 and tr_lower(first_clean).startswith(tr_lower(head)):
                        body_lines = lines[1:]
                    else:
                        body_lines = lines
                    meaning = re.sub(r"\s+", " ", " ".join(body_lines)).strip()
                    if not meaning:
                        continue
                    self._add_pair(target, head, meaning)
                    loaded += 1
                    if reverse_tr:
                        head_low = tr_lower(head)
                        stripped = re.sub(r"\([^)]*\)", "", meaning)
                        sense_parts = re.split(r"(?:^|\s)(\d+)\.\s*", stripped)
                        senses = []
                        if len(sense_parts) == 1:
                            senses.append((1, sense_parts[0]))
                        else:
                            if sense_parts[0].strip():
                                senses.append((1, sense_parts[0]))
                            for si in range(1, len(sense_parts) - 1, 2):
                                senses.append((int(sense_parts[si]), sense_parts[si + 1]))
                        for snum, stxt in senses:
                            for g_idx, gloss in enumerate(re.split(r"[,;/]", stxt)):
                                g = tr_lower(gloss.strip(" .:-'\""))
                                if (
                                    2 <= len(g) <= 32
                                    and len(g.split()) <= 3
                                    and g != head_low
                                    and "." not in g
                                    and not any(ch.isdigit() for ch in g)
                                ):
                                    rev_bucket = self._rev_tr_en.setdefault(g, [])
                                    if len(rev_bucket) < 100:
                                        rev_bucket.append((snum, g_idx, head, meaning))
        except OSError:
            return loaded
        return loaded

    def load_dicts_if_needed(self) -> None:
        if self._dicts_loaded:
            return
        self._dicts_loaded = True
        for tr_word, en_meaning in BUILTIN_TR_EN:
            self._add_pair(self._tr_en, tr_word, en_meaning)
            for en_part in en_meaning.split(","):
                clean_en = en_part.strip()
                if clean_en.startswith("to "):
                    self._add_pair(self._en_tr, clean_en[3:].strip(), tr_word)
                self._add_pair(self._en_tr, clean_en, tr_word)

        count = 0
        for wp in WIKTIONARY_CANDIDATES:
            if os.path.isfile(wp):
                count += self._load_wiktionary_tsv(wp)
                break
        for idx_p in sorted(glob.glob("/usr/share/dictd/*eng-tur*.index")):
            count += self._load_dictd_database(idx_p, self._en_tr, reverse_tr=True)
        for idx_p in sorted(glob.glob("/usr/share/dictd/*tur-eng*.index")):
            count += self._load_dictd_database(idx_p, self._tr_en, reverse_tr=False)
        self._entry_count = count

    def entry_count(self) -> int:
        self.load_dicts_if_needed()
        return self._entry_count

    def lookup(self, query: str, limit: int = 40) -> List[Tuple[str, str, str, str]]:
        self.load_dicts_if_needed()
        q = tr_lower(query.strip())
        if not q:
            return []
        exact: List[Tuple[str, str, str, str]] = []
        prefix: List[Tuple[str, str, str, str]] = []
        substr: List[Tuple[str, str, str, str]] = []
        seen = set()

        def push(bucket: List[Tuple[str, str, str, str]], item: Tuple[str, str, str, str]) -> None:
            sig = (item[0], item[1], item[3].lower())
            if sig not in seen:
                seen.add(sig)
                bucket.append(item)

        def extract_en_candidates(meaning: str) -> List[str]:
            out = []
            for part in re.split(r"[;,]", meaning):
                w = re.sub(r"\([^)]*\)", "", part).strip()
                if w.startswith("to "):
                    w = w[3:].strip()
                if w:
                    out.append(w)
            return out

        q_lemma = self._tr_inflect.get(q, q)
        for k, vals in self._tr_en.items():
            meaning = "; ".join(vals)
            for eng in extract_en_candidates(meaning)[:4]:
                row = ("TR→EN", k, meaning, eng)
                if k == q or k == q_lemma:
                    push(exact, row)
                elif k.startswith(q):
                    push(prefix, row)
                elif len(q) >= 3 and q in k:
                    push(substr, row)

        def rev_key(item):
            snum, g_idx, en_head, _ = item
            w = en_head.lower()
            is_single = 0 if (w.isascii() and w.isalpha()) else 1
            return (snum, is_single, g_idx, len(w))

        if q in self._rev_tr_en and len(exact) < 8:
            for _, _, en_head, en_meaning in sorted(self._rev_tr_en[q], key=rev_key):
                if tr_lower(en_head) != q:
                    push(exact, ("TR→EN", q, en_meaning, en_head))

        for k, vals in self._en_tr.items():
            meaning = "; ".join(vals)
            row = ("EN→TR", k, meaning, k)
            if k == q:
                push(exact, row)
            elif k.startswith(q):
                push(prefix, row)
            elif len(q) >= 3 and q in k and len(substr) < 25:
                push(substr, row)

        prefix.sort(key=lambda x: len(x[1]))
        substr.sort(key=lambda x: len(x[1]))
        return (exact + prefix + substr)[:limit]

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
    "CONJ-N": "Conjunction (Negative)",
    "COND": "Conditional Particle",
    "PREP": "Preposition",
    "PRT": "Particle",
    "PRT-N": "Particle (Negative)",
    "PRT-I": "Particle (Interrogative)",
    "INJ": "Interjection",
    "INJ-HEB": "Interjection (Hebrew)",
    "ADV-TG": "Adverb (Correlative/Temporal)",
    "ADV-ARAM": "Aramaic Adverb",
    "ADV-L": "Local Adverb",
    "ADV-PG": "Prepositional Adverb",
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
_G_TENSE = {"P": "Present", "I": "Imperfect", "F": "Future", "A": "Aorist", "X": "Perfect", "R": "Perfect", "Y": "Pluperfect", "L": "Pluperfect"}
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
    if "+" in cu and not cu.startswith("H"):
        segs = [expand_morphology(p.strip()) for p in cu.split("+") if p.strip()]
        if segs:
            return " + ".join(segs)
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


def _norm_strongs_parts(code: str) -> Tuple[str, str]:
    cu = (code or "").strip().upper()
    m = re.match(r"^([GH])0*(\d+)([A-Z]*)$", cu)
    if not m:
        return cu, cu
    return f"{m.group(1)}{m.group(2)}{m.group(3)}", f"{m.group(1)}{m.group(2)}"


def match_english_word_to_orig(
    words_list: List[dict],
    eng_word: str,
    eng_idx: int,
    eng_total: int,
    hint_strongs: Optional[List[str]] = None,
    out_meta: Optional[dict] = None,
) -> int:
    """Find the best matching Greek/Hebrew word index for a selected English word."""
    if not words_list:
        if out_meta is not None:
            out_meta["confident"] = False
        return 0
    target = re.sub(r"[^a-z]", "", eng_word.lower())
    if not target:
        if out_meta is not None:
            out_meta["confident"] = False
        return 0

    _en_syns = {
        "lord": ("yahweh", "adonai", "lord"),
        "god": ("god", "elohim", "eloah"),
        "listen": ("hear", "listen"),
        "hear": ("hear", "listen"),
        "intervene": ("save", "deliver"),
        "deliver": ("save", "deliver"),
        "save": ("save", "deliver"),
        "message": ("oracle", "burden", "word", "message"),
        "oracle": ("oracle", "burden"),
        "revealed": ("saw", "see", "reveal", "beheld"),
        "injustice": ("iniquity", "wickedness", "trouble"),
        "wrongdoing": ("trouble", "iniquity", "wickedness"),
        "nations": ("gentiles", "nations", "nation"),
        "nation": ("nation", "nations", "gentile"),
        "gentiles": ("nations", "gentiles", "gentile"),
        "babylonians": ("chaldeans", "chaldean", "babylonians"),
        "babylonian": ("chaldean", "babylonian"),
        "vulture": ("eagle", "vulture"),
        "proclaim": ("preach", "proclaim", "announce", "gospel"),
        "proclaimed": ("preached", "proclaim", "announced"),
        "preach": ("preach", "proclaim", "gospel"),
        "said": ("say", "said", "speak", "spoke", "tell", "told"),
        "says": ("say", "says", "speak", "speaks"),
        "tell": ("say", "tell", "speak"),
        "told": ("said", "told", "spoke"),
        "came": ("come", "came", "arrived"),
        "went": ("go", "went", "departed", "left"),
        "made": ("make", "made", "do", "did"),
        "make": ("make", "made", "do"),
        "wrote": ("write", "wrote", "written"),
        "town": ("city", "town"),
        "secret": ("mystery", "secret", "conceal", "hidden"),
        "disclosed": ("known", "reveal", "revealed", "disclose"),
        "outlook": ("mind", "thought", "mindset"),
        "whoever": ("who", "anyone", "whoever"),
        "anyone": ("who", "any", "someone", "anyone"),
        "people": ("men", "people", "crowd", "nation", "human"),
        "humankind": ("men", "human", "mankind", "people"),
        "fellow": ("joint", "fellow", "co"),
        "members": ("body", "member", "joint"),
        "minister": ("servant", "minister", "deacon"),
        "guilty": ("liable", "guilty", "condemned"),
        "country": ("hometown", "homeland", "country"),
        "began": ("begin", "began", "started"),
        "being": ("be", "being", "is", "are"),
        "whole": ("entire", "all", "whole"),
        "reason": ("therefore", "sake", "reason"),
        "sake": ("behalf", "sake"),
        "already": ("indeed", "already", "now"),
        "cannot": ("not", "unable", "cannot"),
        "never": ("not", "never"),
        "lost": ("lose", "lost", "perish"),
        "bushel": ("basket", "bushel"),
        "prayer": ("pray", "prayer"),
        "stewardship": ("administration", "stewardship", "commission", "dispensation"),
        "administration": ("stewardship", "administration", "dispensation"),
        "commission": ("stewardship", "administration", "commission"),
        "unfathomable": ("unsearchable", "inscrutable", "unfathomable"),
        "boundless": ("unsearchable", "unfathomable", "boundless"),
        "manifold": ("various", "rich", "manifold"),
        "boldness": ("confidence", "boldness"),
        "afflictions": ("suffering", "sufferings", "affliction", "tribulation"),
        "sufferings": ("affliction", "afflictions", "suffering", "tribulation"),
        "steadfast": ("lovingkindness", "mercy", "steadfast"),
        "lovingkindness": ("mercy", "steadfast", "love"),
        "transgression": ("sin", "iniquity", "transgression"),
        "iniquity": ("sin", "wickedness", "iniquity"),
        "deliverance": ("salvation", "deliver", "deliverance"),
        "covenant": ("testament", "covenant"),
        "glory": ("glory", "honor", "splendor"),
        "blessed": ("blessed", "happy"),
        "former": ("other", "former"),
        "eternal": ("eternal", "ages", "age", "forever", "everlasting"),
        "ages": ("ages", "eternal", "age", "forever"),
        "conceal": ("hidden", "secret", "conceal"),
    }
    targets = _en_syns.get(target, (target,))

    hint_exact = set()
    hint_base = set()
    if hint_strongs:
        for hs in hint_strongs:
            he, hb = _norm_strongs_parts(hs)
            if he:
                hint_exact.add(he)
            if hb:
                hint_base.add(hb)

    best_idx = 0
    best_score = -999
    best_sem = 0
    rel_eng = eng_idx / max(1, eng_total - 1) if eng_total > 1 else 0.0

    for idx, w in enumerate(words_list):
        sem_score = 0
        ctx_tokens = re.findall(r"[a-z]+", f"{w.get('eng_ctx', '')} {w.get('gloss', '')}".lower())
        for t_i, tg in enumerate(targets):
            is_prim = (t_i == 0 and tg == target)
            if tg in ctx_tokens:
                sem_score = max(sem_score, 100 if is_prim else 82)
            elif len(tg) >= 4 and any(
                t.startswith(tg[:4]) or tg.startswith(t[:4]) for t in ctx_tokens if len(t) >= 4
            ):
                sem_score = max(sem_score, 65 if is_prim else 55)
            elif len(tg) >= 3 and any(tg in t or t in tg for t in ctx_tokens if len(t) >= 3):
                sem_score = max(sem_score, 35)

        hint_bonus = 0
        if hint_exact:
            we, wb = _norm_strongs_parts(w.get("strongs") or "")
            if we in hint_exact:
                hint_bonus = 45
            elif wb in hint_base:
                hint_bonus = 40

        rel_orig = idx / max(1, len(words_list) - 1) if len(words_list) > 1 else 0.0
        pos_bonus = int((1.0 - abs(rel_eng - rel_orig)) * 10)
        if sem_score == 0 and hint_bonus == 0:
            m_code = (w.get("morph") or "").upper()
            st_code = (w.get("strongs") or "").upper()
            if st_code.startswith(("G3588", "G3739")) or m_code.startswith(
                ("T-", "R-", "P-", "D-", "I-", "X-", "CONJ", "PREP", "PRT", "HR", "HC", "HT")
            ):
                pos_bonus -= 8

        total_score = sem_score + hint_bonus + pos_bonus
        if total_score > best_score:
            best_score = total_score
            best_idx = idx
            best_sem = sem_score + hint_bonus

    if out_meta is not None:
        out_meta["confident"] = best_sem >= 55
    return best_idx

def _tr_low(text: str) -> str:
    return (text or "").replace("İ", "i").replace("I", "ı").lower()


_TR_BIBLE_TO_EN: Dict[str, List[str]] = {
    "isa": ["jesus"], "yahya": ["john"], "tanrı": ["god"], "rab": ["lord", "yahweh"],
    "mesih": ["christ", "messiah"], "ruh": ["spirit", "wind", "breath"], "kutsal": ["holy"],
    "baba": ["father"], "oğul": ["son"], "oğl": ["son"], "ferisiler": ["pharisees"],
    "ferisi": ["pharisee", "pharisees"], "yahudi": ["jew", "jews", "jewish"],
    "yahudiye": ["judea"], "celile": ["galilee"], "samiriye": ["samaria"],
    "samiriyeli": ["samaritan", "samaritans"], "sihar": ["sychar"], "yakup": ["jacob"],
    "yusuf": ["joseph"], "musa": ["moses"], "ibrahim": ["abraham"], "davut": ["david"],
    "yeruşalim": ["jerusalem"], "israil": ["israel"], "yaratılış": ["creation"],
    "başlangıç": ["beginning"], "gök": ["heaven", "heavens", "sky"], "göğ": ["heaven", "heavens"],
    "yer": ["earth", "ground", "place"], "yeryüzü": ["earth"], "su": ["water", "waters"],
    "sular": ["waters"], "ışık": ["light"], "karanlık": ["darkness"], "gün": ["day"],
    "gece": ["night"], "ölüm": ["death"], "yaşam": ["life", "living"], "diri": ["living", "alive"],
    "insan": ["man", "people", "human"], "adam": ["man"], "kadın": ["woman"],
    "erkek": ["man", "husband"], "koca": ["husband"], "çocuk": ["child", "children"],
    "öğrenci": ["disciple", "disciples"], "elçi": ["apostle", "messenger"],
    "peygamber": ["prophet", "prophets"], "kral": ["king"], "kâhin": ["priest"],
    "tapınak": ["temple"], "dağ": ["mountain"], "kuyu": ["well"], "tarla": ["field", "fields"],
    "hasat": ["harvest"], "ekmek": ["bread"], "yemek": ["food", "eat"], "yiyecek": ["food"],
    "içmek": ["drink"], "pınar": ["well", "spring"], "armağan": ["gift"],
    "kurban": ["sacrifice", "offering"], "günah": ["sin", "sins"], "lütuf": ["grace", "favor"],
    "iman": ["faith", "belief", "believe"], "inanmak": ["believe"], "inanan": ["believe", "believed"],
    "sevgi": ["love"], "sevmek": ["love"], "barış": ["peace"], "esenlik": ["peace"],
    "umut": ["hope"], "sevinç": ["joy"], "hakikat": ["truth"], "gerçek": ["truth", "true"],
    "söz": ["word", "saying"], "yasa": ["law"], "buyruk": ["commandment"],
    "müjde": ["gospel", "news", "glad"], "müjdeleme": ["preach", "gospel"],
    "müjdelemek": ["preach", "gospel"], "yaymak": ["preach", "spread"],
    "anlayış": ["insight", "understanding"], "tasarı": ["plan", "mystery"],
    "miras": ["heir", "inheritance"], "ortak": ["joint", "sharer", "partaker"],
    "ulus": ["gentile", "nation"], "uluslar": ["gentiles", "nations"],
    "tutuklu": ["prisoner"], "beden": ["body"], "vaat": ["promise"],
    "etkin": ["working", "power"], "yücelik": ["glory"], "sır": ["mystery"],
    "lütuf": ["grace"], "bağışladı": ["grace", "gave", "given"],
    "görevlendirildi": ["stewardship", "entrusted", "given"],
    "kilise": ["church"], "bilgelik": ["wisdom"], "yetkin": ["perfect", "complete"],
    "zenginlik": ["riches", "wealth"], "zenginliğini": ["riches", "wealth"],
    "mutlu": ["blessed", "happy"], "birlikte": ["with", "together"],
    "üzerine": ["on", "upon", "over"], "önünde": ["before"],
    "benlik": ["flesh"], "benliğe": ["flesh"], "sayesinde": ["through", "by"],
    "uyarınca": ["according", "by"], "gitti": ["went", "departed", "go"],
    "değersiz": ["least", "unworthy", "worthless"],
    "gizli": ["hidden", "conceal", "secret"], "saklı": ["hidden", "conceal", "secret"],
    "öncesizlikten": ["ages", "eternal"], "vaftiz": ["baptize", "baptizing"], "kurtarıcı": ["savior"],
    "kurtuluş": ["salvation"], "bağışlamak": ["forgive"], "mahkûmiyet": ["condemnation"],
    "doğruluk": ["righteousness"], "merhamet": ["mercy"], "görkem": ["glory"],
    "sonsuz": ["eternal", "forever"], "krallık": ["kingdom"], "tapınma": ["worship"],
    "tapınmak": ["worship"], "dua": ["prayer", "pray"], "melek": ["angel"],
    "şeytan": ["devil", "satan"], "kent": ["city", "town"], "ev": ["house"],
    "yol": ["way", "road"], "kapı": ["door", "gate"], "çoban": ["shepherd"],
    "kuzu": ["lamb"], "kan": ["blood"], "çarmıh": ["cross"], "diriliş": ["resurrection"],
    "efendi": ["sir", "lord", "master"], "öğretmen": ["rabbi", "teacher"],
    "duymak": ["hear", "heard", "listen"], "yardım": ["help", "aid"],
    "çağırmak": ["cry", "call"], "haykırmak": ["cry", "shout"],
    "zorbalık": ["violence"], "kurtarmak": ["save", "deliver"], "duydu": ["heard"], "öğrenmek": ["learn", "knew", "heard"],
    "bırakmak": ["leave", "left"], "ayrılmak": ["left", "departed"],
    "gitmek": ["go", "went", "depart"], "gelmek": ["come", "came"],
    "görmek": ["see", "saw"], "bilmek": ["know", "knew"], "tanımak": ["know"],
    "söylemek": ["say", "said", "tell", "told"], "konuşmak": ["speak", "speaking"],
    "demek": ["say", "said"], "dedi": ["said"], "vermek": ["give", "gave"],
    "almak": ["take", "receive"], "yapmak": ["do", "make", "work"],
    "oturmak": ["sit", "sitting"], "yorulmak": ["wearied", "tired"],
    "susamak": ["thirst", "thirsty"], "istemek": ["ask", "want", "seek"],
    "dilemek": ["ask"], "aramak": ["seek", "seeking"], "yaratmak": ["create", "created"],
    "yarattı": ["created"], "hareket": ["moving"], "şahit": ["witness"],
    "tanıklık": ["witness", "testify"], "dünya": ["world"], "kalp": ["heart"],
    "yürek": ["heart"], "güç": ["power", "strength"], "zaman": ["time", "hour"],
    "saat": ["hour"], "yıl": ["year"], "günahlar": ["sins"], "atalar": ["fathers"],
    "atamız": ["father"], "yüz": ["face"], "el": ["hand"], "ses": ["voice"],
    "ateş": ["fire"], "bulut": ["cloud"], "rüzgâr": ["wind"], "fırtına": ["storm"],
    "yok": ["no", "not", "none"], "değil": ["not"], "var": ["is", "there"],
    "daha": ["more"], "çok": ["many", "much"], "tüm": ["all"], "bütün": ["all", "whole"],
    "büyük": ["greater", "great"], "küçük": ["little", "small"], "yine": ["again"],
    "artık": ["now", "longer"], "şimdi": ["now"], "çünkü": ["for", "because"],
    "ama": ["but"], "fakat": ["but"], "eğer": ["if"], "böylece": ["therefore", "thus"],
    "aslında": ["although", "actually"], "kendi": ["himself", "own", "self"],
    "onun": ["his", "her", "its"], "bana": ["me"], "sana": ["you"], "ona": ["him", "her"],
    "sen": ["you"], "ben": ["i"], "biz": ["we"], "siz": ["you"], "onlar": ["they"],
    "kim": ["who"], "ne": ["what"], "nasıl": ["how"], "neden": ["why"], "nereden": ["where"],
    "kime": ["whom"], "hiç": ["no", "none"], "bir": ["one", "a"], "iki": ["two"],
    "üç": ["three"], "dört": ["four"], "beş": ["five"], "altı": ["six"],
    "on": ["ten"], "yedi": ["seven"], "hepsi": ["all"], "kadınım": ["woman"],
    "suyu": ["water"], "suyunu": ["water"], "kuyusu": ["well"], "işleri": ["work", "deeds", "acts"],
    "işi": ["work"], "sözü": ["word"], "yanıt": ["answered", "answer"],
}

_TR_SUFFIXES = (
    "dılar", "diler", "tılar", "tiler", "dular", "düler", "tular", "tüler",
    "ıyor", "iyor", "uyor", "üyor", "yorlar", "yor",
    "lar", "ler", "ları", "leri", "ların", "lerin",
    "ndan", "nden", "dan", "den", "tan", "ten",
    "nın", "nin", "nun", "nün", "ın", "in", "un", "ün",
    "yla", "yle", "la", "le", "sız", "siz", "suz", "süz",
    "mış", "miş", "muş", "müş", "mak", "mek",
    "iydim", "ıydım", "uydum", "üydüm", "ydim", "ydım", "ydum", "ydüm",
    "iydi", "ıydı", "uydu", "üydü", "ydi", "ydı", "ydu", "ydü",
    "dım", "dim", "dum", "düm", "dı", "di", "du", "dü", "tı", "ti", "tu", "tü",
    "ya", "ye", "yı", "yi", "yu", "yü", "da", "de", "ta", "te",
    "ım", "im", "um", "üm", "ız", "iz", "uz", "üz", "ip", "ıp", "up", "üp",
    "sı", "si", "su", "sü", "arak", "erek", "ince", "ınca", "unca", "ünce",
    "a", "e", "ı", "i", "u", "ü",
)


def _tr_candidates(tr_word: str, lang=None) -> List[str]:
    out: List[str] = []
    seen = set()

    def push(w: str) -> None:
        wl = w.strip().lower()
        if wl and len(wl) >= 2 and wl not in seen:
            seen.add(wl)
            out.append(wl)

    raw = tr_word.strip().strip(".,;:!?\"'“”‘’()[]–—")
    if not raw:
        return out
    low = _tr_low(raw)
    base = re.split(r"['’]", low, 1)[0]
    stems = [low]
    if base and base != low:
        stems.append(base)
    soft = {"ğ": "k", "b": "p", "c": "ç", "d": "t"}
    # 2-pass suffix peeling handles stacked Turkish endings (e.g. zenginliğini -> zenginliğ -> zenginlik)
    for _pass in range(2):
        for st in list(stems):
            for suf in _TR_SUFFIXES:
                sl = _tr_low(suf)
                if st.endswith(sl) and len(st) - len(sl) >= 3:
                    cand = st[: -len(sl)]
                    if cand not in stems:
                        stems.append(cand)
                    if cand[-1] in soft:
                        alt = cand[:-1] + soft[cand[-1]]
                        if alt not in stems:
                            stems.append(alt)
            if len(stems) >= 40:
                break

    for st in stems:
        if st in _TR_BIBLE_TO_EN:
            for en in _TR_BIBLE_TO_EN[st]:
                push(en)

    if lang is not None:
        try:
            lang.load_dicts_if_needed()
            tr_map = lang._tr_en
            inf_map = lang._tr_inflect
        except Exception:
            tr_map = {}
            inf_map = {}
        for st in stems[:5]:
            if len(st) < 3:
                continue
            keys = [st]
            lem = inf_map.get(st)
            if lem and lem != st:
                keys.append(lem)
            for k in keys:
                vals = tr_map.get(k)
                if not vals:
                    continue
                for meaning in vals[:2]:
                    for part in re.findall(r"[A-Za-z]{3,}", meaning[:90]):
                        pl = part.lower()
                        if pl not in ("the", "and", "for", "with", "from", "into", "one", "that", "this"):
                            push(pl)
            if len(out) >= 18:
                break
    return out


def match_turkish_word_to_orig_group(
    words_by_verse: List[Tuple[int, List[dict]]],
    tr_word: str,
    tr_idx: int,
    tr_total: int,
    lang=None,
    out_meta: Optional[dict] = None,
) -> Tuple[int, int]:
    if not words_by_verse:
        return 0, 0
    cands = _tr_candidates(tr_word, lang=lang)
    rel_tr = tr_idx / max(1, tr_total - 1) if tr_total > 1 else 0.0

    flat: List[Tuple[int, int, dict]] = []
    for vi, wlist in words_by_verse:
        for wi, w in enumerate(wlist):
            flat.append((vi, wi, w))
    if not flat:
        return words_by_verse[0][0], 0

    best = (flat[0][0], flat[0][1])
    best_score = -999
    best_sem = 0
    total_f = len(flat)

    for g_idx, (vi, wi, w) in enumerate(flat):
        score = 0
        ctx_tokens = re.findall(r"[a-z]+", f"{w.get('eng_ctx', '')} {w.get('gloss', '')}".lower())
        if cands and ctx_tokens:
            for c_rank, cand in enumerate(cands):
                bonus = max(0, 12 - c_rank)
                if cand in ctx_tokens:
                    score = max(score, 100 + bonus)
                elif len(cand) >= 4 and any(
                    t.startswith(cand[:4]) or cand.startswith(t[:4])
                    for t in ctx_tokens
                    if len(t) >= 4
                ):
                    score = max(score, 62 + bonus)
                elif len(cand) >= 3 and any(cand in t or t in cand for t in ctx_tokens if len(t) >= 3):
                    score = max(score, 35 + bonus)

        rel_orig = g_idx / max(1, total_f - 1) if total_f > 1 else 0.0
        pos_bonus = int((1.0 - abs(rel_tr - rel_orig)) * 12)
        if score == 0:
            m_code = (w.get("morph") or "").upper()
            st_code = (w.get("strongs") or "").upper()
            if st_code.startswith(("G3588", "G3739")) or m_code.startswith(("T-", "R-", "P-", "D-", "I-", "X-", "CONJ", "PREP", "PRT", "HR", "HC", "HT")):
                pos_bonus -= 8
        total_score = score + pos_bonus
        if total_score > best_score:
            best_score = total_score
            best = (vi, wi)
            best_sem = score
    if out_meta is not None:
        out_meta["confident"] = best_sem >= 50
    return best


def translate_gloss_to_tr(eng_gloss: str, lang=None) -> str:
    if not eng_gloss or lang is None:
        return ""
    lang.load_dicts_if_needed()
    pieces: List[str] = []
    seen = set()
    for seg in re.split(r"[;:,/]", eng_gloss):
        w = re.sub(r"\([^)]*\)", "", seg).strip().lower()
        if w.startswith("to "):
            w = w[3:].strip()
        if not w or not w.isascii() or len(w) < 2:
            continue
        vals = lang._en_tr.get(w, [])
        if vals:
            for v in vals[:2]:
                cleaned = re.sub(r"\([^)]*\)", "", v)
                cleaned = re.sub(r"(?:^|\s)\d+\.\s*", " ", cleaned)
                for chunk in re.split(r"[,;]", cleaned):
                    first = re.sub(r"\s+", " ", chunk).strip(" .:-")
                    fl = _tr_low(first)
                    if (
                        first
                        and len(first) >= 2
                        and len(first) <= 24
                        and fl not in seen
                        and not any(ch.isdigit() for ch in first)
                        and fl not in ("eski", "huk", "tıb", "din", "kim", "dsö", "biy", "bot")
                    ):
                        seen.add(fl)
                        pieces.append(first)
                        break
        if len(pieces) >= 4:
            break
    return ", ".join(pieces)


class ScholarStore:
    def __init__(self, db_path: str = SCHOLAR_DB_PATH) -> None:
        self.db_path = db_path
        self.conn: Optional[sqlite3.Connection] = None
        self._fallback_verses: Optional[Dict[int, dict]] = None
        self._has_headings = False
        self._has_footnotes = False
        self._has_lexicon = False
        self._has_xrefs = False
        self._translations: List[str] = []
        self._trans_meta: Dict[str, dict] = {}
        self._has_word_strongs = False
        self._open()

    def _open(self) -> None:
        if os.path.isfile(self.db_path):
            try:
                self.conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True)
                self.conn.row_factory = sqlite3.Row
                self.conn.create_function(
                    "TR_LOWER",
                    1,
                    lambda t: (t or "").replace("İ", "i").replace("I", "ı").lower(),
                )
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
                    self._translations = ["LSB"]
                    if "translation_verses" in tables:
                        trows = self.conn.execute(
                            "SELECT DISTINCT trans FROM translation_verses ORDER BY trans ASC"
                        ).fetchall()
                        for tr_r in trows:
                            code = (tr_r["trans"] or "").upper()
                            if code and code not in self._translations:
                                self._translations.append(code)
                    self._has_word_strongs = (
                        "translation_word_strongs" in tables
                        and self.conn.execute("SELECT 1 FROM translation_word_strongs LIMIT 1").fetchone() is not None
                    )
                    self._trans_meta = {}
                    trans_langs: Dict[str, str] = {}
                    if "translations" in tables:
                        for mr in self.conn.execute("SELECT code, lang, name FROM translations").fetchall():
                            mc = (mr["code"] or "").upper()
                            if mc:
                                trans_langs[mc] = (mr["lang"] or "en").lower()
                                self._trans_meta[mc] = {
                                    "lang": trans_langs[mc],
                                    "name": mr["name"] or mc,
                                    "headings": False,
                                    "footnotes": False,
                                    "xrefs": False,
                                }
                    for code in self._translations:
                        if code == "LSB":
                            continue
                        meta = self._trans_meta.setdefault(
                            code,
                            {
                                "lang": "tr" if code == "TR" else "en",
                                "name": code,
                                "headings": False,
                                "footnotes": False,
                                "xrefs": False,
                            },
                        )
                        if "translation_headings" in tables:
                            meta["headings"] = (
                                self.conn.execute(
                                    "SELECT 1 FROM translation_headings WHERE trans=? LIMIT 1", (code,)
                                ).fetchone()
                                is not None
                            )
                        if "translation_footnotes" in tables:
                            meta["footnotes"] = (
                                self.conn.execute(
                                    "SELECT 1 FROM translation_footnotes WHERE trans=? LIMIT 1", (code,)
                                ).fetchone()
                                is not None
                            )
                        if "translation_xrefs" in tables:
                            meta["xrefs"] = (
                                self.conn.execute(
                                    "SELECT 1 FROM translation_xrefs WHERE trans=? LIMIT 1", (code,)
                                ).fetchone()
                                is not None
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

    def translation_lang(self, trans: str = "LSB") -> str:
        tcode = (trans or "LSB").upper()
        if tcode == "LSB":
            return "en"
        if tcode in self._trans_meta:
            return self._trans_meta[tcode].get("lang", "en")
        return "tr" if tcode == "TR" else "en"

    def translation_name(self, trans: str = "LSB") -> str:
        tcode = (trans or "LSB").upper()
        if tcode == "LSB":
            return "Legacy Standard Bible"
        if tcode in self._trans_meta:
            return self._trans_meta[tcode].get("name", tcode)
        return tcode

    def get_word_strongs(self, bcv: int, word_idx: int, trans: str = "LSB") -> List[str]:
        tcode = (trans or "LSB").upper()
        if self.conn is None or not self._has_word_strongs or tcode == "LSB":
            return []
        row = self.conn.execute(
            "SELECT strongs FROM translation_word_strongs WHERE trans = ? AND bcv = ? AND word_idx = ? LIMIT 1",
            (tcode, bcv, word_idx),
        ).fetchone()
        if not row or not row["strongs"]:
            return []
        return [tok.strip() for tok in row["strongs"].split() if tok.strip()]

    def status_summary(self, trans: str = "LSB") -> Tuple[bool, bool, bool, bool, bool]:
        has_bible = self.conn is not None or self._fallback_verses is not None
        tcode = (trans or "LSB").upper()
        if tcode != "LSB":
            meta = self._trans_meta.get(tcode, {})
            return (
                self.has_translation(tcode),
                bool(meta.get("headings")),
                bool(meta.get("footnotes")),
                self._has_lexicon,
                bool(meta.get("xrefs")) or self._has_xrefs,
            )
        return (
            has_bible,
            self._has_headings,
            self._has_footnotes,
            self._has_lexicon,
            self._has_xrefs,
        )

    def available_translations(self) -> List[str]:
        if self._translations:
            return list(self._translations)
        if self._fallback_verses is not None:
            return ["LSB"]
        return []

    def has_translation(self, code: str) -> bool:
        return (code or "").upper() in self.available_translations()

    def get_verses(self, start_bcv: int, end_bcv: int, trans: str = "LSB") -> List[dict]:
        tcode = (trans or "LSB").upper()
        if self.conn is not None:
            if tcode != "LSB" and tcode in self._translations:
                rows = self.conn.execute(
                    "SELECT bcv, book, chapter, verse, text FROM translation_verses WHERE trans = ? AND bcv BETWEEN ? AND ? ORDER BY bcv ASC",
                    (tcode, start_bcv, end_bcv),
                ).fetchall()
                return [dict(r) for r in rows]
            if tcode == "LSB":
                rows = self.conn.execute(
                    "SELECT bcv, book, chapter, verse, text FROM verses WHERE bcv BETWEEN ? AND ? ORDER BY bcv ASC",
                    (start_bcv, end_bcv),
                ).fetchall()
                return [dict(r) for r in rows]
        if tcode == "LSB" and self._fallback_verses is not None:
            return [
                self._fallback_verses[k]
                for k in sorted(self._fallback_verses)
                if start_bcv <= k <= end_bcv
            ]
        return []

    def get_headings(self, start_bcv: int, end_bcv: int, trans: str = "LSB") -> Dict[int, str]:
        tcode = (trans or "LSB").upper()
        if tcode != "LSB":
            if self.conn is None or not self._trans_meta.get(tcode, {}).get("headings"):
                return {}
            rows = self.conn.execute(
                "SELECT bcv, title FROM translation_headings WHERE trans = ? AND bcv BETWEEN ? AND ?",
                (tcode, start_bcv, end_bcv),
            ).fetchall()
            return {r["bcv"]: r["title"] for r in rows}
        if self.conn is None or not self._has_headings:
            return {}
        rows = self.conn.execute(
            "SELECT bcv, title FROM headings WHERE bcv BETWEEN ? AND ?",
            (start_bcv, end_bcv),
        ).fetchall()
        return {r["bcv"]: r["title"] for r in rows}

    def get_footnotes(self, start_bcv: int, end_bcv: int, trans: str = "LSB") -> Dict[int, List[str]]:
        tcode = (trans or "LSB").upper()
        if tcode != "LSB":
            if self.conn is None or not self._trans_meta.get(tcode, {}).get("footnotes"):
                return {}
            rows = self.conn.execute(
                "SELECT bcv, note FROM translation_footnotes WHERE trans = ? AND bcv BETWEEN ? AND ? ORDER BY id ASC",
                (tcode, start_bcv, end_bcv),
            ).fetchall()
            out_tr: Dict[int, List[str]] = {}
            for r in rows:
                out_tr.setdefault(r["bcv"], []).append(r["note"])
            return out_tr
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
        if "+" in code:
            parts = [p.strip() for p in code.split("+") if p.strip()]
            entries = [e for e in (self.get_lexicon_entry(p) for p in parts) if e]
            if entries:
                return {
                    "strongs": code,
                    "base_strongs": entries[0]["base_strongs"],
                    "lemma": " + ".join(e.get("lemma", "") for e in entries),
                    "translit": " + ".join(e.get("translit", "") for e in entries),
                    "pos": " + ".join(e.get("pos", "") for e in entries),
                    "gloss": " + ".join(e.get("gloss", "") for e in entries),
                    "definition": "\n".join(
                        f"{e['strongs']} ({e.get('gloss', '')}): {e.get('definition', '')}"
                        for e in entries
                    ),
                }
        row = self.conn.execute(
            "SELECT * FROM lexicon WHERE strongs = ? LIMIT 1", (code,)
        ).fetchone()
        if row:
            return dict(row)
        base = re.sub(r"[A-Z]+$", "", code)
        # Prefer exact base key, non-compound/non-stub entries, then lowest suffix (A before B)
        row = self.conn.execute(
            """
            SELECT * FROM lexicon
            WHERE base_strongs = ?
            ORDER BY
                CASE WHEN definition LIKE 'Combined with%' OR definition LIKE 'Another name of%' THEN 1 ELSE 0 END ASC,
                CASE WHEN strongs = ? THEN 0 ELSE 1 END ASC,
                strongs ASC
            LIMIT 1
            """,
            (base, base),
        ).fetchone()
        return dict(row) if row else None

    def get_cross_refs(self, bcv: int, limit: int = 30, trans: str = "LSB") -> List[dict]:
        if self.conn is None:
            return []
        tcode = (trans or "LSB").upper()
        lang = self.translation_lang(tcode)
        results: List[dict] = []
        seen = set()

        def _preview(sb: int, eb: int) -> str:
            p_rows = self.get_verses(sb, min(eb, sb + 2), trans=tcode)
            dedup: List[str] = []
            for pv in p_rows:
                if not dedup or pv["text"] != dedup[-1]:
                    dedup.append(pv["text"])
            return " ".join(dedup)

        if tcode != "LSB" and self._trans_meta.get(tcode, {}).get("xrefs"):
            t_rows = self.conn.execute(
                "SELECT to_start_bcv, to_end_bcv, to_label FROM translation_xrefs WHERE trans = ? AND from_bcv = ? ORDER BY id ASC LIMIT ?",
                (tcode, bcv, limit),
            ).fetchall()
            for r in t_rows:
                sb, eb = r["to_start_bcv"], r["to_end_bcv"]
                if (sb, eb) in seen:
                    continue
                seen.add((sb, eb))
                results.append(
                    {
                        "to_start_bcv": sb,
                        "to_end_bcv": eb,
                        "to_label": r["to_label"] or format_range(sb, eb, short=True, lang=lang),
                        "votes": -1,
                        "preview": _preview(sb, eb),
                    }
                )

        if self._has_xrefs and len(results) < limit:
            rows = self.conn.execute(
                "SELECT to_start_bcv, to_end_bcv, to_label, votes FROM xrefs WHERE from_bcv = ? ORDER BY votes DESC LIMIT ?",
                (bcv, limit),
            ).fetchall()
            for r in rows:
                sb, eb = r["to_start_bcv"], r["to_end_bcv"]
                if (sb, eb) in seen:
                    continue
                seen.add((sb, eb))
                lbl = (
                    format_range(sb, eb, short=True, lang=lang)
                    if lang == "tr"
                    else r["to_label"]
                )
                results.append(
                    {
                        "to_start_bcv": sb,
                        "to_end_bcv": eb,
                        "to_label": lbl,
                        "votes": r["votes"],
                        "preview": _preview(sb, eb),
                    }
                )
                if len(results) >= limit:
                    break
        return results

    def search(self, query: str, limit: int = 60, trans: str = "LSB") -> List[Tuple[int, str, str]]:
        q = query.strip()
        if not q:
            return []
        tcode = (trans or "LSB").upper()
        lang = self.translation_lang(tcode)
        if re.match(r"^[GHgh]\d{1,5}[A-Za-z]?$", q) and self.conn is not None and self._has_lexicon:
            code = q.upper()
            base = re.sub(r"[A-Z]+$", "", code)
            if tcode != "LSB" and tcode in self._translations:
                rows = self.conn.execute(
                    """
                    SELECT DISTINCT v.bcv, v.text
                    FROM words w
                    JOIN translation_verses v ON v.bcv = w.bcv AND v.trans = ?
                    WHERE w.strongs = ? OR w.strongs LIKE ?
                    ORDER BY v.bcv ASC
                    LIMIT ?
                    """,
                    (tcode, code, base + "%", limit),
                ).fetchall()
            else:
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
            return [(r["bcv"], format_bcv(r["bcv"], lang=lang), r["text"]) for r in rows]

        if self.conn is not None:
            if tcode != "LSB" and tcode in self._translations:
                ql = q.replace("İ", "i").replace("I", "ı").lower()
                escaped = ql.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                rows = self.conn.execute(
                    "SELECT bcv, text FROM translation_verses WHERE trans = ? AND TR_LOWER(text) LIKE ? ESCAPE '\\' ORDER BY bcv ASC LIMIT ?",
                    (tcode, f"%{escaped}%", limit * 2),
                ).fetchall()
                out_tr = []
                last_sig = None
                for r in rows:
                    sig = (r["bcv"] // 1000, r["text"])
                    if sig == last_sig:
                        continue
                    last_sig = sig
                    out_tr.append((r["bcv"], format_bcv(r["bcv"], lang=lang), r["text"]))
                    if len(out_tr) >= limit:
                        break
                return out_tr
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

    def adjacent_chapter(self, current_bcv: int, delta: int, trans: str = "LSB") -> Tuple[int, int]:
        book, chap, _ = split_bcv(current_bcv)
        target_chap = chap + delta
        tcode = (trans or "LSB").upper()
        if self.conn is not None:
            if tcode != "LSB" and tcode in self._translations:
                if delta > 0:
                    row = self.conn.execute(
                        "SELECT book, chapter FROM translation_verses WHERE trans = ? AND bcv > ? ORDER BY bcv ASC LIMIT 1",
                        (tcode, make_bcv(book, chap, 999)),
                    ).fetchone()
                else:
                    row = self.conn.execute(
                        "SELECT book, chapter FROM translation_verses WHERE trans = ? AND bcv < ? ORDER BY bcv DESC LIMIT 1",
                        (tcode, make_bcv(book, chap, 1)),
                    ).fetchone()
            elif delta > 0:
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

    def is_full_chapter(self, start_bcv: int, end_bcv: int, trans: str = "LSB") -> bool:
        sb, sc, sv = split_bcv(start_bcv)
        eb, ec, _ = split_bcv(end_bcv)
        if sb != eb or sc != ec or sv != 1:
            return False
        tcode = (trans or "LSB").upper()
        if self.conn is not None:
            if tcode != "LSB" and tcode in self._translations:
                row = self.conn.execute(
                    "SELECT MAX(bcv) AS max_bcv FROM translation_verses WHERE trans = ? AND book = ? AND chapter = ?",
                    (tcode, sb, sc),
                ).fetchone()
            else:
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

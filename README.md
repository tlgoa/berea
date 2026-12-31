# Berea

A minimalist, offline-first, security-hardened **terminal Bible study & exegesis app** built in pure Python + `curses` (only one external dependency: `cryptography`).

Two panes, zero bloat, runs smoothly in any terminal (`xterm`, `kitty`, `alacritty`, `tmux`, `ssh`, WSL, macOS Terminal):
- **Left:** Multi-translation Scripture (**`LSB`**, **`NET`**, **`TR` / *Kutsal Kitap***, plus any local **OSIS `.xml` / SWORD `.zip` / JSON** you own) with authentic section headings, footnotes, word-by-word **Hebrew (`TAHOT`) / Greek (`TAGNT`)** lexicon & morphology (**BDB / Abbott-Smith**), and cross-references.
- **Right:** One unified encrypted study notebook with soft-wrapping, Undo/Redo, English + theological Tab completion, smart overlapping passage links, optional TR↔EN dictionary, and `$EDITOR` integration.

![Berea terminal Bible study workspace](docs/screenshot.png)

## Features

- **Encrypted unified vault (`AES-256-GCM` + `Scrypt`):** All personal notes live in a single `notes` table inside an in-memory SQLite database (`:memory:`) while unlocked — switching translations keeps your same study note right beside every version. Atomic `0600` writes with 1-generation `.bak` rotation, RAM key zeroing, `RLIMIT_CORE=0`, terminal scrollback wipe (`\033[3J`), and configurable auto-lock (`180m` / 3 hours default; set `0` to disable).
- **Smart overlapping passage notes:** Write notes on `Ezekiel 1:1-14`, later open `Ezekiel 1:7-21` — shared verses show a subtle `·` margin marker, linked notes rank intelligently (`exact → inside → covers → largest partial overlap`) with a clear origin badge (`↳ Ezekiel 1:1-14 (shared: Ezk 1:7-14)`), and you can jump (`o`), re-anchor (`m`), or start a fresh note (`n`).
- **Exact `dStrong`-indexed original languages:** Word-by-word Hebrew (`TAHOT`) & Greek (`TAGNT`) lexicon & expanded morphology (`99.88%` exact Strong's match across `447,664` tagged words via STEPBible `dStrong` keys). Cascading BDB/Abbott-Smith outlines, Robinson Greek pronoun/tense expansion, and one-key yank (`y`) into your notes.
- **Multi-translation study (`L` to cycle):**
  - **`LSB` (Legacy Standard Bible)** — 66 books, pure authentic LSB section headings (`2,534`), scholarly footnotes (`BSB`), and OpenBible cross-references.
  - **`NET` (NETfree)** — optional `berea --setup-net`; 66 books, `2,696` headings, and `16,474` rich `tc`/`tn`/`sn` translator notes (toggle anytime with `f`).
  - **`TR` (*Kutsal Kitap Yeni Çeviri 2009/2013*, `TurNTB`)** — optional `berea --setup-tr`; 66 books, `31,102` verses, `2,192` aligned Turkish headings, `1,409` footnotes, `4,953` cross-references, clean merged-verse collapsing (`4:1-3`), Unicode Turkish word selection, Turkish↔Greek/Hebrew lexicon sync, and Turkish glosses.
  - **Bring your own translation (`--add-trans`)** — import any local **OSIS `.xml`**, **SWORD `.zip`**, or **JSON** file you own (supports `<divineName>`, study footnotes, cross-refs, all 17 Deuterocanonical/Apocrypha books, and direct neural/aligned `<w lemma="strong:...">` word-to-lexicon sync!).
- **Low overhead & portable:** Fast startup, zero daemon, zero Electron/JS/network runtime, respects `$BEREA_DATA_DIR` and `$XDG_DATA_HOME`.

## Quick Install

Requires **Python 3.7+** and **`cryptography`** (plus `libsword-utils` / `mod2imp` if installing `TurNTB` or `NETfree`).

```bash
# 1. Install dependencies (Debian / Ubuntu)
sudo apt update && sudo apt install -y python3 python3-cryptography
# Optional for --setup-tr / --setup-net (CrossWire SWORD modules):
sudo apt install -y libsword-utils
# (macOS / other distros: python3 -m pip install --user cryptography)

# 2. Clone & install launcher (zero venv bloat)
git clone https://github.com/tlgoa/berea.git
cd berea
./install.sh

# 3. Download offline Scripture, lexicons & cross-references (one-time)
berea --setup        # LSB + BDB/Abbott-Smith lexicons + OpenBible xrefs
berea --setup-tr     # Optional: Turkish Kutsal Kitap (TurNTB) with headings, footnotes & xrefs
berea --setup-net    # Optional: NET Bible (NETfree) with headings & 16k+ translator notes

# 4. Run!
berea
```

*(Optional on Debian/Ubuntu for offline English completion & TR↔EN dictionary: `sudo apt install -y wamerican dict-freedict-eng-tur dict-freedict-tur-eng`.)*

## CLI Options

```text
berea                          Open default vault ($BEREA_DATA_DIR/vault.enc)
berea --setup                  Download & build offline reference database (scholar.db)
berea --setup-tr               Add Turkish Bible (TurNTB with headings, footnotes & xrefs)
berea --tr-file PATH           Import a custom Turkish Bible JSON with --setup-tr
berea --setup-net              Add NET Bible (NETfree with headings & translator notes)
berea --add-trans CODE --file  Import a local OSIS .xml, SWORD .zip, or JSON translation
      [--lang en|tr] [--name]  Optional language code (default: en) and display name
berea --vault PATH             Open a custom encrypted vault file
berea --auto-lock N            Override auto-lock timeout for this session (0 = OFF)
berea --version                Print version
berea --help                   Show help
```

Example — import a local OSIS XML translation (keeps everything local in `scholar.db`, never committed to Git):

```bash
berea --add-trans CUSTOM --file /path/to/translation_osis.xml --name "My Edition"
```

## Keybindings

### Scripture Pane
| Key | Action |
| :--- | :--- |
| `g` | Go to any passage range (`Rom 8:1-11`, `Yuhanna 4:1-42`, `1. Korintliler 13`, `Sir 1:1-5`) |
| `L` | Cycle installed translations (`LSB` → `NET` → `TR` → custom) keeping your active note open |
| `[` / `]` | Previous / next chapter |
| `↑`/`↓` or `j`/`k` | Move verse cursor (auto-fits full verse + footnotes in viewport) |
| `←` / `→` | Select word (auto-syncs Hebrew/Greek Lexicon via Strong's/synonyms) or cycle XRefs |
| `<` / `>` | Nudge Hebrew/Greek word manually in Lexicon |
| `x` / `c` | Toggle **Lexicon & Morphology** / **Cross-References** drawer (`Enter` jumps) |
| `J`/`K` or `PgDn`/`PgUp` | Scroll Lexicon, Cross-Refs, or Scripture freely |
| `y` | Yank word analysis, cross-ref, or verse citation into your note |
| `v` / `h` / `f` | Toggle clean prose mode / section headings / inline footnotes |
| `/` | Live search active translation (Turkish accent/case-aware) or Strong's (`G2098`, `H3068`) |
| `Tab` | Switch focus to Notes pane |

### Notes Pane & Write Mode
| Key | Action |
| :--- | :--- |
| `Enter` / `i` | Enter **Write** mode (`Esc` saves & returns to Browse) |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo (Write mode) |
| `n` / `Ctrl+N` | New study note for current passage |
| `J` / `K` | Cycle exact & overlapping notes on current passage |
| `o` / `m` | Open linked note's original range / re-anchor note to current range |
| `p` | Study Library (search all unified notes; `Tab` sorts Recent vs Canonical) |
| `r` / `Ctrl+R` | Set/edit study heading |
| `t` / `Ctrl+T` | Cycle study type (`exegesis`, `word-study`, `sermon`, `devotional`, `question`) |
| `Tab` (Write) | Autocomplete English + theological terms |
| `Ctrl+D` | Offline TR ↔ EN dictionary |
| `Ctrl+O` | Edit note in `$EDITOR` (zero-wiped `/dev/shm` temp file) |
| `z` / `Ctrl+F` | Cycle layout: Split → Focus Notes → Focus Scripture |
| `Ctrl+S` | Save & encrypt immediately |
| `Ctrl+P` | Settings (passphrase, auto-lock timeout, cursor style, Markdown export, backup) |
| `Ctrl+L` / `q` | Lock vault immediately / save, wipe RAM, and quit |

## Data Locations & Privacy

No personal data or copyrighted Bible databases are stored in this repository. All files live locally (override base directory with `BEREA_DATA_DIR` or `XDG_DATA_HOME`):

- `~/.local/share/berea/vault.enc` — Encrypted personal notes (`0600`, auto-upgrades legacy v1/v2 vaults cleanly)
- `~/.local/share/berea/vault.enc.bak` — Automatic previous encrypted generation (`0600`)
- `~/.local/share/berea/scholar.db` — Local read-only reference database built by `--setup` / `--setup-tr` / `--setup-net` / `--add-trans`

### Standalone Decryption (Zero App Dependency)

```python
import base64, getpass, json, struct, sys, zlib
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

blob = open(sys.argv[1], "rb").read()
(hlen,) = struct.unpack(">H", blob[8:10])
aad = blob[: 10 + hlen]
hdr = json.loads(blob[10 : 10 + hlen].decode("utf-8"))
pw = getpass.getpass("Passphrase: ").encode("utf-8")
key = Scrypt(base64.b64decode(hdr["salt"]), 32, hdr["n"], hdr["r"], hdr["p"], default_backend()).derive(pw)
plain = zlib.decompress(AESGCM(key).decrypt(base64.b64decode(hdr["nonce"]), blob[10 + hlen :], aad)).decode("utf-8")
print(json.dumps(json.loads(plain), indent=2, ensure_ascii=False))
```

## Offline Data Sources & Attribution

`berea` downloads public/upstream sources directly onto your machine and does not redistribute copyrighted Bible texts:
- **Lexicons & Tagged Original Texts:** [STEPBible-Data](https://github.com/STEPBible/STEPBible-Data) (`TAHOT`, `TAGNT`, `TBESH`, `TBESG`) — CC BY 4.0.
- **Cross-References:** [OpenBible.info](https://www.openbible.info/labs/cross-references/) — CC BY 4.0.
- **English Scholarly Footnotes (`LSB` mode):** Berean Standard Bible (BSB) USFM — Public Domain.
- **English Text (`LSB`):** Legacy Standard Bible JSON via Bolls Life API.
- **Turkish Text (`--setup-tr`):** *Kutsal Kitap Yeni Çeviri* (`TurNTB`, © Kitab-ı Mukaddes Şirketi & Yeni Yaşam Yayınları, fetched locally from CrossWire SWORD; requires `libsword-utils`).
- **NET Bible (`--setup-net`):** *New English Translation* (`NETfree`, fetched locally from CrossWire SWORD; requires `libsword-utils`).

## Testing

```bash
python3 tests/smoke_test.py
```

## License

MIT — see [LICENSE](LICENSE).

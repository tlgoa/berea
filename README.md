# Berea

A minimalist, offline-first, security-hardened **terminal Bible study & exegesis app** built in pure Python + `curses` (only one external dependency: `cryptography`).

Two panes, zero bloat, runs smoothly in any terminal (`xterm`, `kitty`, `alacritty`, `tmux`, `ssh`, WSL, macOS Terminal):
- **Left:** Scripture (`LSB`) with section headings, footnotes, word-by-word **Hebrew (`TAHOT`) / Greek (`TAGNT`)** lexicon & morphology (**BDB / Abbott-Smith**), and **OpenBible** cross-references.
- **Right:** Encrypted study notes with soft-wrapping, Undo/Redo, English + theological Tab completion, overlapping passage links, optional TR↔EN dictionary, and `$EDITOR` integration.

![Berea terminal Bible study workspace](docs/screenshot.png)

## Features

- **Encrypted personal vault (`AES-256-GCM` + `Scrypt`):** Notes live only in an in-memory SQLite database (`:memory:`) while unlocked. Atomic `0600` writes with 1-generation `.bak` rotation, RAM key zeroing, `RLIMIT_CORE=0`, and optional auto-lock (`OFF` by default so reading is never interrupted).
- **Smart overlapping passage notes:** Write notes on `Ezekiel 1:1-14`, later open `Ezekiel 1:7-21` — shared verses show a subtle `·` margin marker, linked notes rank intelligently (`exact → inside → covers → largest partial overlap`) with a clear origin badge (`↳ Ezekiel 1:1-14 (shared: Ezk 1:7-14)`), and you can jump (`o`), re-anchor (`m`), or start a fresh note (`n`).
- **Word-by-word original languages:** Press `←`/`→` inside a verse to auto-sync the Hebrew/Greek lexicon & expanded morphology, scroll full BDB/Abbott-Smith outlines cleanly, and press `y` to yank citations directly into your notes.
- **Bilingual Turkish Bible support (`TR` / `TurNTB`):** Optional `berea --setup-tr` installs official *Kutsal Kitap (Yeni Çeviri 2009/2013)* with authentic headings, footnotes, and cross-references (via `mod2imp` / `libsword-utils`). Press `L` anytime to toggle `LSB ↔ TR` on the same verse — Turkish notes live in their own separate `notes_tr` table inside `vault.enc`, with Unicode Turkish word selection, Turkish↔Greek/Hebrew lexicon sync, and Turkish cross-reference previews.
- **Low overhead & portable:** Fast startup, zero daemon, zero Electron/JS/network runtime, respects `$BEREA_DATA_DIR` and `$XDG_DATA_HOME`.

## Quick Install

Requires **Python 3.7+** and **`cryptography`**.

```bash
# 1. Install dependency
sudo apt update && sudo apt install -y python3 python3-cryptography
# (or on macOS / other distros: python3 -m pip install --user cryptography)

# 2. Clone & install launcher (zero venv bloat)
git clone https://github.com/tlgoa/berea.git
cd berea
./install.sh

# 3. Download offline Scripture, lexicons & cross-references (one-time)
berea --setup

# 4. Run!
berea
```

*(Optional on Debian/Ubuntu for offline English completion & TR↔EN dictionary: `sudo apt install -y wamerican dict-freedict-eng-tur dict-freedict-tur-eng`.)*

## CLI Options

```text
berea                 Open default vault ($BEREA_DATA_DIR/vault.enc)
berea --setup         Download & build offline reference database (scholar.db)
berea --setup-tr      Add Turkish Bible (TurNTB with headings, footnotes & xrefs)
berea --tr-file PATH  Import a custom Turkish Bible JSON with --setup-tr
berea --vault PATH    Open a custom encrypted vault file
berea --auto-lock N   Override auto-lock timeout for this session (0 = OFF)
berea --version       Print version
berea --help          Show help
```

## Keybindings

### Scripture Pane
| Key | Action |
| :--- | :--- |
| `g` | Go to any passage range (`Rom 8:1-11`, `Yuhanna 4:1-42`, `1. Korintliler 13`) |
| `L` | Toggle **`LSB` ↔ `TR`** (*Kutsal Kitap*, separate `notes_tr` notebook) |
| `[` / `]` | Previous / next chapter |
| `↑`/`↓` or `j`/`k` | Move verse cursor (or scroll in prose mode) |
| `←` / `→` | Select English word (auto-syncs Hebrew/Greek Lexicon) or cycle XRefs |
| `<` / `>` | Nudge Hebrew/Greek word manually in Lexicon |
| `x` / `c` | Toggle **Lexicon & Morphology** / **Cross-References** drawer (`Enter` jumps) |
| `J`/`K` or `PgDn`/`PgUp` | Scroll Lexicon definition or Cross-Refs list |
| `y` | Yank word analysis, cross-ref, or verse citation into your note |
| `v` / `h` / `f` | Toggle clean prose mode / section headings / inline footnotes |
| `/` | Live search Scripture or Strong's codes (`G2098`, `H2617`) |
| `Tab` | Switch focus to Notes pane |

### Notes Pane & Write Mode
| Key | Action |
| :--- | :--- |
| `Enter` / `i` | Enter **Write** mode (`Esc` saves & returns to Browse) |
| `Ctrl+Z` / `Ctrl+Y` | Undo / Redo (Write mode) |
| `n` / `Ctrl+N` | New study note for current passage |
| `J` / `K` | Cycle exact & overlapping notes on current passage |
| `o` / `m` | Open linked note's original range / re-anchor note to current range |
| `p` | Study Library (`Tab` sorts Recent/Canonical; `Ctrl+T` flips `LSB ↔ TR` notebook) |
| `r` / `Ctrl+R` | Set/edit study heading |
| `t` / `Ctrl+T` | Cycle study type (`exegesis`, `word-study`, `sermon`, `devotional`, `question`) |
| `Tab` (Write) | Autocomplete English + theological terms |
| `Ctrl+D` | Offline TR ↔ EN dictionary |
| `Ctrl+O` | Edit note in `$EDITOR` (zero-wiped `/dev/shm` temp file) |
| `z` / `Ctrl+F` | Cycle layout: Split → Focus Notes → Focus Scripture |
| `Ctrl+S` | Save & encrypt immediately |
| `Ctrl+P` | Settings (passphrase, optional auto-lock, cursor style, Markdown export, backup) |
| `Ctrl+L` / `q` | Lock vault immediately / save, wipe RAM, and quit |

## Data Locations & Privacy

No personal data or copyrighted Bible databases are stored in this repository. All files live locally (override base directory with `BEREA_DATA_DIR` or `XDG_DATA_HOME`):

- `~/.local/share/berea/vault.enc` — Encrypted personal notes (`0600`)
- `~/.local/share/berea/vault.enc.bak` — Automatic previous encrypted generation (`0600`)
- `~/.local/share/berea/scholar.db` — Public/local read-only reference database built by `berea --setup`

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

`berea --setup` fetches data directly from upstream sources onto your machine:
- **Lexicons & Tagged Original Texts:** [STEPBible-Data](https://github.com/STEPBible/STEPBible-Data) (`TAHOT`, `TAGNT`, `TBESH`, `TBESG`) — CC BY 4.0.
- **Cross-References:** [OpenBible.info](https://www.openbible.info/labs/cross-references/) — CC BY 4.0.
- **Footnotes & Supplemental Headings:** Berean Standard Bible (BSB) USFM — Public Domain.
- **English Text:** Legacy Standard Bible (LSB) JSON via Bolls Life API (not redistributed in this repository).
- **Turkish Text (optional `--setup-tr`):** *Kutsal Kitap Yeni Çeviri* (`TurNTB`, © Kitab-ı Mukaddes Şirketi & Yeni Yaşam Yayınları, fetched locally from CrossWire SWORD; requires `libsword-utils` / `mod2imp`, not redistributed in this repository).

## Testing

```bash
python3 tests/smoke_test.py
```

## License

MIT — see [LICENSE](LICENSE).

import argparse
import os
import sys

from . import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="berea",
        description="Minimalist, encrypted offline terminal Bible study & exegesis app.",
    )
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Download and build the offline reference database (scholar.db).",
    )
    parser.add_argument(
        "--setup-tr",
        action="store_true",
        help="Add Turkish Bible (TurNTB with headings, footnotes & xrefs) into scholar.db.",
    )
    parser.add_argument(
        "--tr-file",
        metavar="PATH",
        default=None,
        help="Optional local JSON file to import with --setup-tr.",
    )
    parser.add_argument(
        "--setup-net",
        action="store_true",
        help="Add NET Bible (NETfree with headings & 25k translator notes) into scholar.db.",
    )
    parser.add_argument(
        "--add-trans",
        metavar="CODE",
        default=None,
        help="Import a local translation file you own (e.g. NRSVUE) using --file.",
    )
    parser.add_argument(
        "--file",
        metavar="PATH",
        default=None,
        help="Path to OSIS .xml, SWORD .zip, USFM .zip, or JSON file for --add-trans.",
    )
    parser.add_argument(
        "--lang",
        metavar="LANG",
        default="en",
        help="Language code for --add-trans (en or tr, default: en).",
    )
    parser.add_argument(
        "--name",
        metavar="NAME",
        default=None,
        help="Display name for --add-trans.",
    )
    parser.add_argument(
        "--vault",
        metavar="PATH",
        default=None,
        help="Path to encrypted vault file (default: $BEREA_DATA_DIR/vault.enc).",
    )
    parser.add_argument(
        "--auto-lock",
        metavar="MINUTES",
        type=int,
        default=None,
        help="Override auto-lock timeout for this session (0 = disabled).",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"berea {__version__}",
    )
    return parser


def _cli() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    if args.auto_lock is not None and args.auto_lock < 0:
        parser.error("--auto-lock must be 0 or greater.")

    if args.setup:
        from .setup_data import build_scholar_db
        build_scholar_db()
        return

    if args.setup_tr:
        from .setup_data import install_turkish_bible
        install_turkish_bible(tr_file=args.tr_file)
        return

    if args.setup_net:
        from .setup_data import install_net_bible
        install_net_bible()
        return

    if args.add_trans:
        if not args.file:
            parser.error("--add-trans requires --file PATH (OSIS .xml, SWORD .zip, USFM .zip, or JSON).")
        from .setup_data import install_custom_translation
        install_custom_translation(
            code=args.add_trans,
            file_path=args.file,
            name=args.name,
            lang=args.lang,
        )
        return

    try:
        import cryptography  # noqa: F401
    except ImportError:
        sys.stderr.write(
            "Missing dependency 'cryptography'. Install it with:\n"
            "  Debian/Ubuntu: sudo apt update && sudo apt install -y python3-cryptography\n"
            "  Or via pip:    python3 -m pip install --user cryptography\n"
        )
        sys.exit(1)

    from .app import VAULT_PATH, main

    vault_path = os.path.expanduser(args.vault) if args.vault else VAULT_PATH
    main(vault_path=vault_path, session_auto_lock=args.auto_lock)


if __name__ == "__main__":
    _cli()

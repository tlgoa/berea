#!/bin/sh
set -eu

REPO_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
LAUNCHER="${BIN_DIR}/berea"

if ! command -v python3 >/dev/null 2>&1; then
    echo "Error: python3 is required (Python 3.7+)." >&2
    exit 1
fi

python3 - <<'CHECK'
import sys
if sys.version_info < (3, 7):
    sys.stderr.write("Error: Python 3.7+ is required.\n")
    sys.exit(1)
CHECK

if ! python3 -c "import cryptography" >/dev/null 2>&1; then
    echo "Warning: Python package 'cryptography' is not installed yet."
    echo "Install it with one of:"
    echo "  Debian/Ubuntu: sudo apt update && sudo apt install -y python3-cryptography"
    echo "  macOS/pip:     python3 -m pip install --user cryptography"
    echo ""
fi

mkdir -p "${BIN_DIR}"
cat > "${LAUNCHER}" <<EOF
#!/bin/sh
PYTHONPATH="${REPO_DIR}\${PYTHONPATH:+:\$PYTHONPATH}" exec python3 -m berea "\$@"
EOF
chmod +x "${LAUNCHER}"

echo "Installed launcher -> ${LAUNCHER}"
case ":\${PATH}:" in
    *":${BIN_DIR}:"*) ;;
    *)
        echo ""
        echo "Add ${BIN_DIR} to your PATH:"
        echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
        ;;
esac
echo ""
echo "Next steps:"
echo "  1. berea --setup   # Download offline Bible, lexicons & cross-refs (~200 MB temp)"
echo "  2. berea           # Launch and create your encrypted study vault"

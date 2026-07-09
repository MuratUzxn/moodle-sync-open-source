#!/usr/bin/env bash
# End-to-end setup for moodle-sync.
# Creates venv, installs package, prepares directories, runs `moodle-sync init`.
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_DIR"

echo "==> Creating virtualenv at $REPO_DIR/.venv"
if [ ! -d ".venv" ]; then
    python3 -m venv .venv
fi
# shellcheck disable=SC1091
source .venv/bin/activate

echo "==> Upgrading pip"
python -m pip install --upgrade pip >/dev/null

echo "==> Installing moodle-sync (editable, compat mode for Python 3.14)"
pip install -e ".[dev]" --config-settings editable_mode=compat >/dev/null

# Python 3.14 + setuptools editable install: setuptools writes the .pth file with the
# macOS UF_HIDDEN flag set, AND macOS sometimes restores the flag automatically.
# Python 3.14's site.py skips files with UF_HIDDEN, so editable installs silently break.
# Robust workaround: patch the entry-point scripts to inject sys.path directly.
PYVER=$(.venv/bin/python -c "import sys; print(f'python{sys.version_info.major}.{sys.version_info.minor}')")
SITE=".venv/lib/$PYVER/site-packages"

# Try to clear hidden flag (best-effort, may be re-set by OS):
shopt -s nullglob 2>/dev/null || true
for pth in "$SITE"/__editable__*.pth "$SITE"/_*.pth; do
    chflags nohidden "$pth" 2>/dev/null || true
done

# Patch the moodle-sync entry script to inject sys.path (independent of .pth files):
ENTRY=".venv/bin/moodle-sync"
if [ -f "$ENTRY" ] && ! grep -q "sys.path.insert" "$ENTRY"; then
    python3 - "$ENTRY" "$REPO_DIR/src" <<'PYEOF'
import sys, pathlib
entry, src = pathlib.Path(sys.argv[1]), sys.argv[2]
text = entry.read_text()
inject = f'sys.path.insert(0, "{src}")\n'
new = text.replace(
    "import sys\n",
    f"import sys\n{inject}",
    1,
)
entry.write_text(new)
PYEOF
fi
echo "==> Patched entry script with sys.path injection (Python 3.14 fix)"

echo "==> Creating runtime directories"
mkdir -p \
    "$HOME/.config/moodle-sync" \
    "$HOME/Library/Application Support/moodle-sync" \
    "$HOME/Library/Logs/moodle-sync" \
    "$HOME/Library/Mobile Documents/com~apple~CloudDocs/Moodle Arbeitsblätter"

echo
echo "==> Running interactive setup"
moodle-sync init

cat <<EOF

Setup complete. Suggested next steps:

  source $REPO_DIR/.venv/bin/activate
  moodle-sync sync --dry-run         # preview what would be downloaded
  moodle-sync sync                    # first real run (Keychain dialog: choose 'Always Allow')
  moodle-sync install-agent           # install the hourly launchd agent
EOF

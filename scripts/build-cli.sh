#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
SOURCE_SCRIPT="$REPO_ROOT/Linux/agy_usage.py"

usage() {
  cat <<'EOF'
Usage: scripts/build-cli.sh [options]

Package the standalone Linux/CLI `agy-usage` script with a stamped release version and SHA-256 checksum.

Options:
  --version <ver>     Release version (e.g. 1.1.0 or v1.1.0). Defaults to APP_VERSION in Linux/agy_usage.py.
  --output-dir <dir>  Output directory for `agy-usage` and `agy-usage.sha256` (default: dist).
  -h, --help          Show this help message.
EOF
}

VERSION=""
OUTPUT_DIR="$REPO_ROOT/dist"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:?Missing value for --version}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:?Missing value for --output-dir}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "Unknown option: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "$VERSION" ]]; then
  VERSION="$(python3 -c 'import re, sys; from pathlib import Path; m = re.search(r"^APP_VERSION\s*=\s*[\x27\"]([^\x27\"]+)[\x27\"]", Path(sys.argv[1]).read_text(encoding="utf-8"), re.MULTILINE); print(m.group(1) if m else "")' "$SOURCE_SCRIPT")"
  if [[ -z "$VERSION" ]]; then
    echo "APP_VERSION not found in Linux/agy_usage.py" >&2
    exit 1
  fi
fi
VERSION="${VERSION#v}"

if [[ ! "$VERSION" =~ ^[0-9]+(\.[0-9]+)*(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Invalid version: '$VERSION'" >&2
  exit 2
fi

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"
CLI_PATH="$OUTPUT_DIR/agy-usage"
SHA_PATH="${CLI_PATH}.sha256"

echo "==> Packaging standalone CLI 'agy-usage' v${VERSION}..."
python3 - "$SOURCE_SCRIPT" "$CLI_PATH" "$VERSION" <<'PY'
import re, sys
from pathlib import Path

source = Path(sys.argv[1]).read_text(encoding="utf-8")
version = sys.argv[3]
updated, count = re.subn(
    r'^APP_VERSION\s*=\s*["\'][^"\']+["\']',
    f'APP_VERSION = "{version}"',
    source,
    count=1,
    flags=re.MULTILINE,
)
if count != 1:
    raise SystemExit("Failed to stamp APP_VERSION in Linux/agy_usage.py")
Path(sys.argv[2]).write_text(updated, encoding="utf-8")
PY

chmod 0755 "$CLI_PATH"
python3 -B -m py_compile "$CLI_PATH"

ACTUAL_VERSION="$(python3 -B "$CLI_PATH" --version)"
if [[ "$ACTUAL_VERSION" != "agy-usage ${VERSION}" ]]; then
  echo "Version mismatch in packaged CLI: expected 'agy-usage ${VERSION}', got '${ACTUAL_VERSION}'" >&2
  exit 1
fi

(
  cd -- "$OUTPUT_DIR"
  shasum -a 256 "agy-usage" > "agy-usage.sha256"
)

CLI_SIZE="$(du -h "$CLI_PATH" | awk '{print $1}')"
SHA_VALUE="$(awk '{print $1}' "$SHA_PATH")"

echo ""
echo "CLI build complete:"
echo "  CLI:     $CLI_PATH ($CLI_SIZE)"
echo "  Version: $VERSION"
echo "  SHA-256: $SHA_VALUE"

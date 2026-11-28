#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
PROJECT="$REPO_ROOT/AntigravityUsageBar.xcodeproj"
SCHEME="AntigravityUsageBar"
APP_NAME="Antigravity Usage Bar"

usage() {
  cat <<'EOF'
Usage: scripts/build-dmg.sh [options]

Build a Release Universal macOS .app and package it into a compressed .dmg with SHA-256 checksum.

Options:
  --version <ver>         Marketing version (e.g. 1.0.0 or v1.0.0). Defaults to MARKETING_VERSION in Xcode project.
  --build-number <num>    CFBundleVersion build number. Defaults to CURRENT_PROJECT_VERSION in Xcode project.
  --output-dir <dir>      Output directory for .dmg and .sha256 (default: dist).
  --zip                   Also build a compressed .zip + .sha256 for fast in-app updates.
  --archs "<archs>"       Space-separated architectures (default: "arm64 x86_64").
  --sign-identity <id>    Code signing identity (default: $CODESIGN_IDENTITY or "-" for ad-hoc signing).
  -h, --help              Show this help message.
EOF
}

read_pbx_setting() {
  local key="$1"
  awk -F'= ' -v k="$key" '
    $0 ~ ("^[[:space:]]*" k " = ") {
      val = $2
      gsub(/[;"]/, "", val)
      gsub(/^[[:space:]]+|[[:space:]]+$/, "", val)
      print val
      exit
    }
  ' "$PROJECT/project.pbxproj"
}

VERSION=""
BUILD_NUMBER=""
OUTPUT_DIR="$REPO_ROOT/dist"
BUILD_ZIP=0
ARCHS="arm64 x86_64"
SIGN_IDENTITY="${CODESIGN_IDENTITY:--}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --version)
      VERSION="${2:?Missing value for --version}"
      shift 2
      ;;
    --build-number)
      BUILD_NUMBER="${2:?Missing value for --build-number}"
      shift 2
      ;;
    --output-dir)
      OUTPUT_DIR="${2:?Missing value for --output-dir}"
      shift 2
      ;;
    --zip)
      BUILD_ZIP=1
      shift
      ;;
    --archs)
      ARCHS="${2:?Missing value for --archs}"
      shift 2
      ;;
    --sign-identity)
      SIGN_IDENTITY="${2:?Missing value for --sign-identity}"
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
  VERSION="$(read_pbx_setting MARKETING_VERSION || true)"
  VERSION="${VERSION:-1.0.0}"
fi
VERSION="${VERSION#v}"

if [[ -z "$BUILD_NUMBER" ]]; then
  BUILD_NUMBER="$(read_pbx_setting CURRENT_PROJECT_VERSION || true)"
  BUILD_NUMBER="${BUILD_NUMBER:-1}"
fi

if [[ ! "$VERSION" =~ ^[0-9]+(\.[0-9]+)*(-[0-9A-Za-z.-]+)?$ ]]; then
  echo "Invalid version: '$VERSION'" >&2
  exit 2
fi

if [[ ! "$BUILD_NUMBER" =~ ^[0-9]+(\.[0-9]+)*$ ]]; then
  echo "Invalid build number: '$BUILD_NUMBER'" >&2
  exit 2
fi

mkdir -p "$OUTPUT_DIR"
OUTPUT_DIR="$(cd -- "$OUTPUT_DIR" && pwd)"

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/antigravity-usage-bar-dmg.XXXXXX")"
cleanup() {
  rm -rf "$WORK_DIR"
}
trap cleanup EXIT

DERIVED_DATA="$WORK_DIR/DerivedData"
STAGE_DIR="$WORK_DIR/stage"
mkdir -p "$STAGE_DIR"

sign_args=(
  CODE_SIGN_IDENTITY="$SIGN_IDENTITY"
  CODE_SIGN_STYLE=Manual
)

if [[ "$SIGN_IDENTITY" == "-" ]]; then
  sign_args+=(CODE_SIGN_INJECT_BASE_ENTITLEMENTS=NO)
else
  # Formal Developer ID signing requires Hardened Runtime + secure timestamp for notarization.
  sign_args+=(
    ENABLE_HARDENED_RUNTIME=YES
    OTHER_CODE_SIGN_FLAGS="--timestamp"
  )
  if [[ -n "${DEVELOPMENT_TEAM:-}" ]]; then
    sign_args+=(DEVELOPMENT_TEAM="$DEVELOPMENT_TEAM")
  fi
fi

echo "==> Building '$APP_NAME' v${VERSION} (${BUILD_NUMBER}) for [${ARCHS}]..."
xcodebuild \
  -project "$PROJECT" \
  -scheme "$SCHEME" \
  -configuration Release \
  -destination 'generic/platform=macOS' \
  -derivedDataPath "$DERIVED_DATA" \
  ARCHS="$ARCHS" \
  ONLY_ACTIVE_ARCH=NO \
  MARKETING_VERSION="$VERSION" \
  CURRENT_PROJECT_VERSION="$BUILD_NUMBER" \
  "${sign_args[@]}" \
  build

BUILT_APP="$DERIVED_DATA/Build/Products/Release/${APP_NAME}.app"
if [[ ! -d "$BUILT_APP" ]]; then
  echo "Expected built app not found at: $BUILT_APP" >&2
  exit 1
fi

ACTUAL_VERSION="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$BUILT_APP/Contents/Info.plist")"
if [[ "$ACTUAL_VERSION" != "$VERSION" ]]; then
  echo "Version mismatch in built Info.plist: expected '$VERSION', got '$ACTUAL_VERSION'" >&2
  exit 1
fi

BIN_PATH="$BUILT_APP/Contents/MacOS/$APP_NAME"
ACTUAL_ARCHS="$(lipo -archs "$BIN_PATH")"
for expected_arch in $ARCHS; do
  if [[ " $ACTUAL_ARCHS " != *" $expected_arch "* ]]; then
    echo "Missing architecture '$expected_arch' in binary (got: $ACTUAL_ARCHS)" >&2
    exit 1
  fi
done

echo "==> Verifying code signature..."
codesign --verify --deep --strict "$BUILT_APP"

echo "==> Staging DMG contents..."
# Strip extended attributes and resource forks so the distributed bundle stays clean.
ditto --noextattr --norsrc "$BUILT_APP" "$STAGE_DIR/${APP_NAME}.app"
ln -s /Applications "$STAGE_DIR/Applications"

read -r -a arch_list <<< "$ARCHS"
if [[ "${#arch_list[@]}" -gt 1 ]]; then
  ARTIFACT_BASE="Antigravity-Usage-Bar-${VERSION}-macOS"
else
  ARTIFACT_BASE="Antigravity-Usage-Bar-${VERSION}-macOS-${arch_list[0]}"
fi
DMG_NAME="${ARTIFACT_BASE}.dmg"
DMG_PATH="$OUTPUT_DIR/$DMG_NAME"
SHA_PATH="${DMG_PATH}.sha256"
ZIP_NAME="${ARTIFACT_BASE}.zip"
ZIP_PATH="$OUTPUT_DIR/$ZIP_NAME"
ZIP_SHA_PATH="${ZIP_PATH}.sha256"

rm -f "$DMG_PATH" "$SHA_PATH"
if [[ "$BUILD_ZIP" -eq 1 ]]; then
  rm -f "$ZIP_PATH" "$ZIP_SHA_PATH"
fi

echo "==> Creating DMG: $DMG_PATH"
created=0
for attempt in 1 2 3; do
  if hdiutil create \
    -volname "$APP_NAME" \
    -srcfolder "$STAGE_DIR" \
    -ov \
    -format UDZO \
    -imagekey zlib-level=9 \
    "$DMG_PATH"; then
    created=1
    break
  fi
  echo "hdiutil create failed on attempt ${attempt}, retrying..." >&2
  rm -f "$DMG_PATH"
  sleep 2
done

if [[ "$created" -ne 1 ]]; then
  echo "Failed to create DMG after 3 attempts." >&2
  exit 1
fi

if [[ "$SIGN_IDENTITY" != "-" ]]; then
  echo "==> Signing DMG with '$SIGN_IDENTITY'..."
  codesign --force --sign "$SIGN_IDENTITY" --timestamp "$DMG_PATH"
fi

echo "==> Verifying DMG..."
hdiutil verify "$DMG_PATH"

(
  cd -- "$OUTPUT_DIR"
  shasum -a 256 "$DMG_NAME" > "${DMG_NAME}.sha256"
)

if [[ "$BUILD_ZIP" -eq 1 ]]; then
  echo "==> Creating ZIP for in-app updates: $ZIP_PATH"
  ditto -c -k --keepParent --norsrc "$STAGE_DIR/${APP_NAME}.app" "$ZIP_PATH"
  unzip -tq "$ZIP_PATH" >/dev/null
  (
    cd -- "$OUTPUT_DIR"
    shasum -a 256 "$ZIP_NAME" > "${ZIP_NAME}.sha256"
  )
fi

DMG_SIZE="$(du -h "$DMG_PATH" | awk '{print $1}')"
SHA_VALUE="$(awk '{print $1}' "$SHA_PATH")"

echo ""
echo "Build complete:"
echo "  DMG:     $DMG_PATH ($DMG_SIZE)"
if [[ "$BUILD_ZIP" -eq 1 ]]; then
  ZIP_SIZE="$(du -h "$ZIP_PATH" | awk '{print $1}')"
  ZIP_SHA_VALUE="$(awk '{print $1}' "$ZIP_SHA_PATH")"
  echo "  ZIP:     $ZIP_PATH ($ZIP_SIZE)"
fi
echo "  Archs:   $ACTUAL_ARCHS"
echo "  Version: $ACTUAL_VERSION ($BUILD_NUMBER)"
echo "  SHA-256: $SHA_VALUE"
if [[ "$BUILD_ZIP" -eq 1 ]]; then
  echo "  ZIP SHA: $ZIP_SHA_VALUE"
fi

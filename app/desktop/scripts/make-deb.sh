#!/usr/bin/env bash
# Build the Strata .deb and check that it declares only the libraries the binary links.
#
# The .deb is the Linux package for people who keep their software in apt, next to the AppImage on
# the release page. It installs the same desktop app under /usr and leaves the per-user data
# (~/.strata, the model folders) where it is. The engine is not inside it, exactly as in the
# AppImage: the first start downloads the one for the graphics card.
#
# Two things differ from the AppImage and are deliberate: the package needs no FUSE, and it does
# not carry the bundled GStreamer media framework, because an installed app uses the system's
# libraries. `deb_deps.py` reads the built package back and fails when a dependency is missing or
# when one that the app never starts was added; before the checksum is taken, make-deb.sh rewrites
# a control file whose list drifted (`bundle.linux.deb.depends` in tauri.conf.json is the source).
#
# Usage:
#   app/desktop/scripts/make-deb.sh                     # build, check, print the SHA-256
#   app/desktop/scripts/make-deb.sh --no-build FILE.deb # check a package somebody else built
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DESKTOP="$(cd "$HERE/.." && pwd)"
BUNDLE="$DESKTOP/src-tauri/target/release/bundle"
BUILD=1
OUT=""
for arg in "$@"; do
  case "$arg" in
    --no-build) BUILD=0 ;;
    -*) echo "unknown option $arg" >&2; exit 2 ;;
    *) OUT="$arg" ;;
  esac
done

if [ "$BUILD" = 1 ]; then
  command -v cargo >/dev/null 2>&1 || { echo "cargo is not here: install Rust (https://rustup.rs)" >&2; exit 1; }
  command -v npm >/dev/null 2>&1 || { echo "npm is not here: install Node (app/host needs it)" >&2; exit 1; }
  cargo tauri --version >/dev/null 2>&1 || { echo "cargo-tauri is not here: cargo install tauri-cli --version '^2'" >&2; exit 1; }
  ( cd "$DESKTOP" && npm run build:ui && cargo tauri build --bundles deb )
fi

DEB="${OUT:-$(find "$BUNDLE/deb" -maxdepth 1 -name '*.deb' -type f 2>/dev/null | sort | head -1)}"
if [ -z "$DEB" ] || [ ! -f "$DEB" ]; then
  echo "no .deb in $BUNDLE/deb: build one first (without --no-build)" >&2
  exit 1
fi

python3 "$HERE/deb_deps.py" fix "$DEB"
python3 "$HERE/deb_deps.py" check "$DEB"

sha256sum "$DEB" > "$DEB.sha256"
echo
echo "built: $DEB"
ls -lh "$DEB" | awk '{print "size:  " $5}'
cat "$DEB.sha256"

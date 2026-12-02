#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Builds the Linux release for this machine's architecture (x86_64 or
# aarch64): a relocatable bundle of CPython, the locked dependencies and the
# project, packed four ways. See docs/linux-packages.md.
#
#   packaging/linux/build.sh [OUT_DIR]          (default: dist/linux)
#
# Writes to OUT_DIR:
#   vitals-on-fhir-VERSION-linux-ARCH.tar.gz    any glibc Linux, no install
#   vitals-on-fhir_VERSION-1_DEBARCH.deb        Debian, Ubuntu
#   vitals-on-fhir-VERSION-1.ARCH.rpm           Fedora, RHEL, openSUSE
#   vitals-on-fhir-VERSION-ARCH.AppImage        any glibc Linux, one file
#
# Needs bash, curl, sha256sum, tar and uv. nfpm, appimagetool and the AppImage
# runtime are downloaded once (pinned in tools.env) into
# ${VOF_TOOLS_CACHE:-~/.cache/vitals-on-fhir-packaging}.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=$(realpath -m "${1:-$root/dist/linux}")
# shellcheck source=packaging/linux/tools.env
source "$here/tools.env"

arch=$(uname -m)
case "$arch" in
    x86_64) debarch=amd64 ;;
    aarch64) debarch=arm64 ;;
    *) echo "unsupported architecture: $arch (x86_64 or aarch64)" >&2; exit 1 ;;
esac

version=$(cd "$root" && uv version --short)
cache=${VOF_TOOLS_CACHE:-$HOME/.cache/vitals-on-fhir-packaging}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir -p "$out" "$cache"
# Keep uv's download of CPython with the other tools, so a rebuild (and CI, which
# caches this directory) does not fetch it again.
export UV_PYTHON_CACHE_DIR=${UV_PYTHON_CACHE_DIR:-$cache/python}

# fetch URL SHA256 NAME: download into the cache once; verify every time.
fetch() {
    local url=$1 sha=$2 dest="$cache/$3"
    if [ ! -f "$dest" ]; then
        curl -fsSL -o "$dest.part" "$url"
        mv "$dest.part" "$dest"
    fi
    echo "$sha  $dest" | sha256sum --check --quiet - || {
        echo "checksum mismatch: $dest (delete it to download again)" >&2
        exit 1
    }
    printf '%s\n' "$dest"
}

echo "== vitals-on-fhir $version, linux-$arch"

# 1. CPython: a relocatable python-build-standalone build, via uv.
uv python install --no-bin --install-dir "$work/python" "cpython-$PYTHON_VERSION-linux-$arch-gnu"
bundle="$work/bundle/vitals-on-fhir"
mkdir -p "$bundle/bin"
cp -a "$(find "$work/python" -mindepth 1 -maxdepth 1 -type d -name 'cpython-*' | head -1)" "$bundle/python"
py="$bundle/python/bin/python3"
pylib="$bundle/python/lib/python${PYTHON_VERSION%.*}"
# The service needs neither a GUI toolkit nor pip; the uv marker that keeps pip
# away from a managed interpreter goes too, since the install below needs in.
rm -rf "$pylib"/{idlelib,tkinter,turtledemo,ensurepip,site-packages/pip*} \
    "$bundle"/python/lib/{tcl,tk,itcl,thread}* "$pylib/EXTERNALLY-MANAGED"
find "$bundle/python/bin" -mindepth 1 ! -name 'python*' -delete

# 2. The locked dependencies (hashes checked, wheels only, chosen for the
#    oldest supported glibc), then the project itself.
(cd "$root" && uv export --locked --no-dev --no-emit-project --no-header --quiet \
    -o "$work/requirements.txt")
(cd "$root" && uv build --wheel --quiet --out-dir "$work/wheel")
uv pip install --quiet --python "$py" --python-platform "$arch-$MANYLINUX" \
    --no-build --require-hashes -r "$work/requirements.txt"
uv pip install --quiet --python "$py" --python-platform "$arch-$MANYLINUX" \
    --no-deps "$work"/wheel/vitals_on_fhir-*.whl
# Console scripts carry the build path in their #! line: the launcher replaces them.
find "$bundle/python/bin" -mindepth 1 ! -name 'python*' -delete
"$py" -c "import vitals_on_fhir.cli, bleak, dbus_fast, uvloop" # imports, on this machine

# Bytecode, so a root-owned install never needs to write any.
find "$bundle/python" -name __pycache__ -type d -prune -exec rm -rf {} +
"$py" -m compileall -q -j0 --invalidation-mode unchecked-hash "$bundle/python/lib" >/dev/null

install -m 755 "$here/vitals-on-fhir" "$bundle/bin/vitals-on-fhir"
install -m 644 "$root/LICENSE" "$root/NOTICE" "$root/README.md" "$bundle/"
mkdir -p "$bundle/examples"
install -m 644 "$root/.env.example" "$bundle/examples/env.example"
install -m 644 "$root/config.yaml.example" "$bundle/examples/config.yaml.example"
"$bundle/bin/vitals-on-fhir" --help >/dev/null
# Whatever the builder's umask: writable by the owner only, readable by all.
chmod -R u+rwX,go=rX "$bundle"
echo "bundle: $(du -sh "$bundle" | cut -f1)"

# The desktop entry and the icon at every size (sized copies of the README's
# logo, from tools/make_app_icons.py), in the freedesktop layout under
# share/: the .deb and .rpm install it to /usr/share, the AppImage carries it.
desktop="$work/desktop/share"
install -D -m 644 "$here/vitals-on-fhir.desktop" "$desktop/applications/vitals-on-fhir.desktop"
for size in 16 24 32 48 64 128 256 512; do
    install -D -m 644 "$here/icons/vitals-on-fhir-$size.png" \
        "$desktop/icons/hicolor/${size}x${size}/apps/vitals-on-fhir.png"
done

# 3. Tarball.
tarball="$out/vitals-on-fhir-$version-linux-$arch.tar.gz"
tar -C "$work/bundle" --owner=0 --group=0 --numeric-owner \
    --transform "s,^vitals-on-fhir,vitals-on-fhir-$version," -czf "$tarball" vitals-on-fhir
echo "wrote $tarball"

# 4. .deb and .rpm.
nfpm_tgz=$(fetch "https://github.com/goreleaser/nfpm/releases/download/v$NFPM_VERSION/nfpm_${NFPM_VERSION}_Linux_${debarch/amd64/x86_64}.tar.gz" \
    "$(eval echo "\$NFPM_SHA256_$arch")" "nfpm-$NFPM_VERSION-$arch.tar.gz")
tar -C "$work" -xzf "$nfpm_tgz" nfpm
for packager in deb rpm; do
    (cd "$work/bundle" && VERSION=$version NFPM_ARCH=$debarch \
        "$work/nfpm" package --config "$here/nfpm.yaml" --packager "$packager" --target "$out/")
done

# 5. AppImage.
appimagetool=$(fetch "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-$arch.AppImage" \
    "$(eval echo "\$APPIMAGETOOL_SHA256_$arch")" "appimagetool-$APPIMAGETOOL_VERSION-$arch.AppImage")
runtime=$(fetch "https://github.com/AppImage/type2-runtime/releases/download/$APPIMAGE_RUNTIME_VERSION/runtime-$arch" \
    "$(eval echo "\$APPIMAGE_RUNTIME_SHA256_$arch")" "appimage-runtime-$APPIMAGE_RUNTIME_VERSION-$arch")
chmod +x "$appimagetool"
appdir="$work/AppDir"
mkdir -p "$appdir/opt" "$appdir/usr"
cp -a "$bundle" "$appdir/opt/vitals-on-fhir"
install -m 755 "$here/AppRun" "$appdir/AppRun"
cp -a "$work/desktop/share" "$appdir/usr/"
install -m 644 "$here/vitals-on-fhir.desktop" "$appdir/"
install -m 644 "$here/icons/vitals-on-fhir-256.png" "$appdir/vitals-on-fhir.png"
appimage="$out/vitals-on-fhir-$version-$arch.AppImage"
# Extract-and-run: no FUSE needed on the build machine.
ARCH=$arch APPIMAGE_EXTRACT_AND_RUN=1 "$appimagetool" --no-appstream \
    --runtime-file "$runtime" "$appdir" "$appimage" >"$work/appimagetool.log" 2>&1 || {
    cat "$work/appimagetool.log" >&2
    exit 1
}
echo "wrote $appimage"

ls -lh "$out"

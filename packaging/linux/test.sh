#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Installs each package that packaging/linux/build.sh wrote into a clean
# container of a distribution it targets, starts the service in demo mode and
# checks that the dashboard and the FHIR API answer; the .deb and .rpm are
# also removed again, leaving nothing in /opt. Needs Docker.
#
#   packaging/linux/test.sh [OUT_DIR]           (default: dist/linux)
#
# The oldest images carry the oldest supported glibc (2.28): Debian 10 for
# the tarball, Rocky Linux 8 for the .rpm.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
out=$(realpath "${1:-$root/dist/linux}")
arch=$(uname -m)
case "$arch" in x86_64) debarch=amd64 ;; aarch64) debarch=arm64 ;; esac

one() { # one GLOB: the single file in OUT_DIR matching GLOB
    local matches=("$out"/$1)
    [ ${#matches[@]} -eq 1 ] && [ -f "${matches[0]}" ] || {
        echo "expected one $1 in $out" >&2
        exit 1
    }
    basename "${matches[0]}"
}
deb=$(one "vitals-on-fhir_*_$debarch.deb")
rpm=$(one "vitals-on-fhir-*.$arch.rpm")
tarball=$(one "vitals-on-fhir-*-linux-$arch.tar.gz")
appimage=$(one "vitals-on-fhir-*-$arch.AppImage")

# Run in the container: start the command given as $1 in demo mode on port $2,
# check it with the bundle's own Python (the images have no curl), stop it.
probe='
cmd=$1 port=$2 py=$3
VOF_PORT=$port $cmd >/tmp/vof.log 2>&1 &
pid=$!
$py -I -c "
import json, sys, time, urllib.request
base = \"http://127.0.0.1:$port\"
for _ in range(60):
    try:
        urllib.request.urlopen(base + \"/\", timeout=2).read()
        break
    except OSError:
        time.sleep(0.5)
else:
    sys.exit(\"the dashboard did not answer\")
bundle = json.load(urllib.request.urlopen(base + \"/fhir/Observation\", timeout=5))
assert bundle[\"resourceType\"] == \"Bundle\", bundle
print(\"ok: dashboard and /fhir/Observation answer\")
" || { cat /tmp/vof.log; exit 1; }
kill $pid
wait $pid 2>/dev/null || true
'

port=8790
check() { # check IMAGE INSTALL-COMMANDS RUN-COMMAND PYTHON [AFTER-COMMANDS]
    local image=$1 install=$2 cmd=$3 py=$4 after=${5:-true}
    port=$((port + 1))
    echo "== $image: $cmd"
    docker run --rm --network host -v "$out:/pkgs:ro" "$image" sh -ec "
        $install
        sh -ec '$probe' probe '$cmd' $port '$py'
        $after
    "
}

opt_py=/opt/vitals-on-fhir/python/bin/python3
# Checked with the bundled Python: some images (Rocky Linux 8) have no find.
# Symlinks are skipped: their mode is always 777 and means nothing.
perms="$opt_py -I -c '
import os, stat, sys
bad = [os.path.join(d, n) for d, ds, fs in os.walk(\"/opt/vitals-on-fhir\") for n in ds + fs
       if not os.path.islink(os.path.join(d, n)) and os.lstat(os.path.join(d, n)).st_mode & 0o022]
sys.exit(\"FAIL: group- or world-writable: %s\" % bad[:5]) if bad else print(\"ok: nothing in /opt/vitals-on-fhir is group- or world-writable\")
'"
gone='if [ -e /opt/vitals-on-fhir ] || [ -e /usr/bin/vitals-on-fhir ]; then echo "FAIL: left behind after removal"; ls -la /opt/vitals-on-fhir /usr/bin/vitals-on-fhir; exit 1; fi; echo "ok: removed cleanly"'

for image in debian:12 ubuntu:24.04; do
    check "$image" \
        "apt-get install -y -qq --no-install-recommends /pkgs/$deb >/dev/null" \
        vitals-on-fhir "$opt_py" \
        "$perms; apt-get purge -y -qq vitals-on-fhir >/dev/null; $gone"
done

for image in rockylinux:8 fedora:latest; do
    check "$image" \
        "dnf install -y -q --disablerepo='*' --setopt=install_weak_deps=False /pkgs/$rpm" \
        vitals-on-fhir "$opt_py" \
        "$perms; dnf remove -y -q vitals-on-fhir; $gone"
done

# The globs expand in the container, where the tarball is unpacked.
check debian:10 \
    "tar -C /tmp -xzf /pkgs/$tarball" \
    "/tmp/vitals-on-fhir-*/bin/vitals-on-fhir" \
    "/tmp/vitals-on-fhir-*/python/bin/python3"

# No FUSE in a container: the AppImage unpacks itself and runs from there. A
# second, plain unpacking provides the Python that probes it.
check ubuntu:22.04 \
    "cp /pkgs/$appimage /tmp/vof.AppImage && cd /tmp && ./vof.AppImage --appimage-extract >/dev/null" \
    "env APPIMAGE_EXTRACT_AND_RUN=1 /tmp/vof.AppImage" \
    "/tmp/squashfs-root/opt/vitals-on-fhir/python/bin/python3"

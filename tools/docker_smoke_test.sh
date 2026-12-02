#!/usr/bin/env bash
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# Smoke test for the container image (docs/docker.md): start it in demo mode
# with host networking, check that the dashboard and the FHIR API answer on
# loopback, and that `docker stop` ends it promptly (tini as PID 1).
#
#   tools/docker_smoke_test.sh IMAGE [PORT]
set -euo pipefail

image="${1:?usage: $0 IMAGE [PORT]}"
port="${2:-8000}"
name="vof-smoke-$$"
base="http://127.0.0.1:${port}"

cleanup() { docker rm -f "$name" >/dev/null 2>&1 || true; }
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    docker logs "$name" >&2 || true
    exit 1
}

# Host networking: whatever already answers on the port would be checked instead.
if curl -s -o /dev/null -m 2 "$base/"; then
    echo "FAIL: something already answers at $base/; pass a free PORT" >&2
    exit 1
fi

docker run -d --name "$name" --network host -e "VOF_PORT=${port}" "$image" >/dev/null

for _ in $(seq 1 30); do
    curl -fsS -o /dev/null "$base/" 2>/dev/null && break
    sleep 1
done
curl -fsS -o /dev/null "$base/" || fail "dashboard did not answer at $base/"
echo "ok: dashboard answers at $base/"

curl -fsS "$base/fhir/Observation" | grep -q '"resourceType":"Bundle"' \
    || fail "/fhir/Observation did not return a Bundle"
echo "ok: /fhir/Observation returns a Bundle"

# The dashboard in the image is the one in this checkout: every file under
# dashboard/static is served, byte for byte, and the font and logos with their
# media types (the image has no /etc/mime.types).
static="$(cd "$(dirname "$0")/.." && pwd)/src/vitals_on_fhir/dashboard/static"
tmp=$(mktemp)
trap 'cleanup; rm -f "$tmp"' EXIT
count=0
while IFS= read -r -d '' file; do
    rel=${file#"$static"/}
    type=$(curl -fsS -o "$tmp" -w '%{content_type}' "$base/$rel") || fail "/$rel was not served"
    cmp -s "$tmp" "$file" || fail "/$rel differs from $rel in this checkout"
    case "$rel" in
        *.woff2) [ "$type" = "font/woff2" ] || fail "/$rel served as $type, not font/woff2" ;;
        *.webp) [ "$type" = "image/webp" ] || fail "/$rel served as $type, not image/webp" ;;
    esac
    count=$((count + 1))
done < <(find "$static" -type f -print0)
[ "$count" -gt 0 ] || fail "no dashboard files found under $static"
echo "ok: all $count dashboard files are served as in this checkout"

[ "$(docker inspect -f '{{.Config.User}}' "$name")" = "65534:65534" ] \
    || fail "the image does not run as nobody (65534:65534)"
echo "ok: runs as nobody"

start=$(date +%s)
docker stop "$name" >/dev/null
elapsed=$(( $(date +%s) - start ))
[ "$elapsed" -lt 5 ] || fail "docker stop took ${elapsed}s (expected under 5s)"
echo "ok: docker stop took ${elapsed}s"

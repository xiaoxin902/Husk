#!/bin/bash
# Download + unpack every Husk dependency into third_party/sources and third_party/build.
set -u
HUSK_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$HUSK_ROOT/scripts/sources.sh"
DL="$HUSK_ROOT/third_party/sources"
SRC="$HUSK_ROOT/third_party/build"
mkdir -p "$DL" "$SRC"

fetch() {
    local url="$1" file="$DL/$(basename "$1")"
    if [ -s "$file" ]; then echo "[skip] $(basename "$file")"; return 0; fi
    echo "[get ] $(basename "$file")"
    local opts=(--retry 3 --retry-delay 5)
    if [ "${HUSK_UNITY_TEST_IPA:-0}" = 1 ]; then
        opts+=(--connect-timeout 15 --retry-connrefused)
    fi
    curl -fL "${opts[@]}" -o "${file:?}.part" "$url" && mv "${file:?}.part" "$file" && return 0
    echo "[FAIL] download $(basename "$file"): $url" >&2
    return 1
}

unpack() {
    local file="$DL/$(basename "$1")" stamp
    stamp="$SRC/.unpacked-$(basename "$file")"
    [ -f "$stamp" ] && { echo "[skip] unpack $(basename "$file")"; return 0; }
    echo "[tar ] $(basename "$file")"
    tar -xf "$file" -C "$SRC" || return 1
    touch "$stamp"
}

rc=0
sources=("$FFI_SRC")
# The Unity CI stages use neither of these GNU source trees.
if [ "${HUSK_UNITY_TEST_IPA:-0}" != 1 ]; then
    sources+=("$ICONV_SRC" "$GETTEXT_SRC")
fi
sources+=("$GLIB_SRC" "$PIXMAN_SRC" "$SLIRP_SRC" "$QEMU_SRC")
ready=()
for u in "${sources[@]}"; do
    if fetch "$u"; then
        ready+=("$u")
    else
        rc=1
        if [ "${HUSK_UNITY_TEST_IPA:-0}" = 1 ]; then
            echo "::error title=Source download failed::$(basename "$u")" >&2
            exit 1
        fi
    fi
done
for u in ${ready[@]+"${ready[@]}"}; do
    unpack "$u" || rc=1
done

if [ ! -d "$SRC/libucontext" ]; then
    echo "[git ] libucontext"
    git clone "$LIBUCONTEXT_REPO" "$SRC/libucontext" >/dev/null 2>&1 \
        && git -C "$SRC/libucontext" checkout -q "$LIBUCONTEXT_COMMIT" \
        || { echo "[FAIL] libucontext"; rc=1; }
else
    echo "[skip] libucontext"
fi

echo "--- result rc=$rc ---"
ls -1 "$SRC" | grep -v '^\.' 
exit $rc

#!/bin/bash
set -euo pipefail

[[ "${CI:-}" == true && "${HUSK_CI_ZH_HANS_NO_PS4:-}" == 1 ]] || {
    echo 'This entry point is only for the explicit no-PS4 CI build.' >&2
    exit 1
}

repo=$(cd "$(dirname "$0")/../.." && pwd -P)
work=$(mktemp -d "${RUNNER_TEMP:?}/husk35-zh-hans-no-ps4.XXXXXX")
source_tree="$work/source"
mkdir -p "$source_tree"
rsync -a --exclude='/.git/' --exclude='/build/' --exclude='/guests/' \
    --exclude='/third_party/build/' --exclude='/third_party/sources/' --exclude='/third_party/gpu/' \
    --exclude='/src/app/Frameworks/Kernarium/' --exclude='/src/rppairing-ios/target/' \
    "${repo:?}/" "${source_tree:?}/"
cd "$source_tree"

trap 'echo "::error::Husk no-PS4 validation failed at line $LINENO"; for log in "$source_tree"/build/logs/*.log; do if [[ -f "$log" ]]; then echo "--- ${log##*/}"; tail -n 25 "$log"; fi; done' ERR

for tool in meson ninja pkg-config qemu-img make cmake cargo xcodegen xcodebuild xcrun rsync bunzip2 codesign ditto zip; do
    command -v "$tool" >/dev/null || { echo "::error::Missing build tool: $tool"; exit 1; }
done

# Confirm the runner can read the vendored helper framework before slow builds.
printf 'import StikJIT\n' | xcrun --sdk iphoneos swiftc -typecheck -swift-version 5 \
    -target arm64-apple-ios26.0 -F src/app/Frameworks/StikJIT.xcframework/ios-arm64 -

python3 .github/scripts/verify_husk_35_zh_hans.py prepare
python3 .github/scripts/verify_husk_35_zh_hans.py prepare-packager

# Use the same public UTM source archive as scripts/sources.sh; verify it
# before the upstream script unpacks it. No binaries come from a Husk IPA.
mkdir -p third_party/sources
qemu_archive=third_party/sources/qemu-10.0.12-utm.tar.xz
curl --fail --location --connect-timeout 15 --max-time 240 --retry 3 \
    --output "$qemu_archive" \
    https://github.com/utmapp/qemu/releases/download/v10.0.12-utm/qemu-10.0.12-utm.tar.xz
printf '%s  %s\n' 7c9605290b34152debb842e965a55d2e4fbba4793e536ab677b4027e5dc0ba1a "$qemu_archive" | shasum -a 256 -c -

# Mirrors ci_build.sh's dependency stages, without invoking either packager.
bash scripts/fetch_sources.sh
bash scripts/build_ios.sh libffi glib pixman libucontext libslirp
bash scripts/build_angle_ios.sh
printf 'WebKit (ANGLE) revision: %s\n' "$(git -C third_party/gpu/webkit rev-parse HEAD)"
PKG_CONFIG_LIBDIR="$PWD/build/ios-arm64/sysroot/lib/pkgconfig:$PWD/build/ios-arm64/sysroot/share/pkgconfig" \
    bash scripts/build_gpu_ios.sh
bash scripts/build_ios.sh qemu
bash scripts/integrate_husk.sh
bash scripts/build_ios.sh qemurebuild
bash scripts/fetch_phase0_guest.sh
bash scripts/build_moltenvk_ios.sh
bash scripts/build_rppairing_ios.sh

(cd src/app && xcodegen generate)
xcodebuild -project src/app/Husk.xcodeproj -scheme Husk -sdk iphoneos -configuration Release \
    -derivedDataPath "$work/derived-data" CODE_SIGNING_ALLOWED=NO CODE_SIGNING_REQUIRED=NO \
    CODE_SIGN_IDENTITY= build 2>&1 | tee "$work/xcodebuild.log"

app="$work/derived-data/Build/Products/Release-iphoneos/Husk.app"
python3 .github/scripts/verify_husk_35_zh_hans.py verify "$app"

output_dir="${RUNNER_TEMP:?}/husk35-verified-artifact"
mkdir "$output_dir"
archive="$output_dir/Husk-3.5-zh-Hans-no-PS4.tipa"
DD="$work/derived-data" bash scripts/package_ipa_ci_only.sh --trollstore "$archive"
python3 .github/scripts/verify_husk_35_zh_hans.py verify-archive "$archive"
printf 'path=%s\n' "$archive" >> "${GITHUB_OUTPUT:?}"

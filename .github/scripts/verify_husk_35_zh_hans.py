"""Prepare an isolated no-PS4 spec and validate the resulting unsigned app."""

import argparse
import os
import tempfile
import zipfile
from pathlib import Path
import plistlib
import re
import subprocess


APP_SOURCE = Path('src/app')
PS4_ENTRY = re.compile(
    r'^      - framework: \.\./\.\./build/ios-arm64/lib/libhuskps4\.dylib\n'
    r'        embed: true\n        codeSign: true\n        link: false\n', re.MULTILINE,
)


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def prepare():
    spec = APP_SOURCE / 'project.yml'
    original = spec.read_text(encoding='utf-8')
    updated, removed = PS4_ENTRY.subn('', original)
    require(removed == 1, 'Expected exactly one PS4 embed dependency; inspect project.yml.')
    spec.write_text(updated, encoding='utf-8')


def plist(path):
    require(path.is_file(), f'Missing {path}')
    return plistlib.loads(subprocess.check_output(['plutil', '-convert', 'xml1', '-o', '-', path]))


def verify_no_kernarium(frameworks):
    manifest = Path('scripts/kernarium-frameworks.sha256')
    entries = [Path(line.split(maxsplit=1)[1])
               for line in manifest.read_text(encoding='utf-8').splitlines() if line.strip()]
    require(bool(entries), 'Kernarium framework manifest is empty.')
    present = [entry for entry in entries if (frameworks / entry.parent).exists()
               or (frameworks / entry.parent).is_symlink()]
    if not present:
        print('Kernarium / Android 17: not included (0 framework bundles)')
        return
    complete = all((frameworks / entry).is_file() for entry in entries)
    state = 'complete' if complete else 'partial'
    names = ', '.join(entry.parent.name for entry in present)
    raise SystemExit(f'Kernarium / Android 17: unexpected {state} runtime '
                     f'({len(present)}/{len(entries)} framework bundles: {names}).')


def verify(app):
    targets = {
        'Husk': (app, 'com.husk.app', ('InfoPlist.strings', 'Localizable.strings')),
        'HuskDownloadsWidget': (
            app / 'PlugIns/HuskDownloadsWidget.appex', 'com.husk.app.Downloads',
            ('InfoPlist.strings', 'Localizable.strings'),
        ),
        'HuskJITHelper': (
            app / 'PlugIns/HuskJITHelper.appex', 'com.husk.app.JITHelper', ('InfoPlist.strings',),
        ),
    }
    require(not list(app.rglob('libhuskps4.dylib')), 'No-PS4 test bundle unexpectedly contains PS4.')
    for name, (bundle, identifier, tables) in targets.items():
        info = plist(bundle / 'Info.plist')
        require(info.get('CFBundleIdentifier') == identifier, f'Wrong bundle ID: {bundle}')
        require(info.get('CFBundleDevelopmentRegion') == 'en', f'Wrong development language: {bundle}')
        require(info.get('CFBundleShortVersionString') == '3.5' and info.get('CFBundleVersion') == '150',
                f'Wrong version: {bundle}')
        require(info.get('CFBundleExecutable') == name, f'Wrong executable name: {bundle}')
        binary = bundle / name
        require(binary.is_file(), f'Missing executable: {binary}')
        arch = subprocess.check_output(['xcrun', 'lipo', '-archs', binary], text=True).strip()
        require(arch == 'arm64', f'Wrong architecture ({arch}): {binary}')
        linkage = subprocess.check_output(['xcrun', 'otool', '-L', binary], text=True)
        require('libhuskps4.dylib' not in linkage, f'Unexpected PS4 linkage: {binary}')
        if name == 'Husk':
            require(set(info.get('CFBundleLocalizations', [])) == {'en', 'ja', 'zh-Hans'},
                    'Wrong app localization declarations.')
        for lang in ('ja', 'zh-Hans'):
            for table in tables:
                rel = Path(f'{lang}.lproj') / table
                expected = plist(APP_SOURCE / name / rel)
                actual = plist(bundle / rel)
                require(bool(expected) and actual == expected, f'Stale or incorrect table: {bundle / rel}')
                print(f'{name}: {rel}, {len(actual)} entries, matches source')
    expected_runtime = ('Frameworks/libqemu-aarch64-softmmu.dylib', 'Frameworks/libANGLE-shared.dylib',
                        'Frameworks/MoltenVK.framework/MoltenVK', 'vmlinuz-virt', 'initramfs-virt',
                        'edk2-aarch64-code.fd')
    for rel in expected_runtime:
        require((app / rel).is_file(), f'Missing runtime input: {rel}')
    verify_no_kernarium(app / 'Frameworks')
    print('Verified arm64 Husk 3.5 (150) with two extensions; PS4 not included.')
    for label, present in (
        ('Android system fonts', (app / 'android-system/fonts').is_dir()),
        ('Java runtime', (app / 'java-runtime/husk-framework.dex').is_file()),
    ):
        print(f'{label}: {"included" if present else "not included"}')


def prepare_packager(path):
    upstream = Path('scripts/package_ipa.sh').read_text(encoding='utf-8')
    before_build = '\n# The .app is not the only thing that can be stale.'
    after_build = '\nAPP="$DD/Build/Products/Release-iphoneos/Husk.app"\n'
    ps4_check = 'for lib in libqemu-aarch64-softmmu.dylib libANGLE-shared.dylib libhuskps4.dylib; do'
    git_stamp = ('    COMMIT="$(git -C "$HUSK_ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"\n'
                 '    git -C "$HUSK_ROOT" diff --quiet 2>/dev/null || COMMIT="$COMMIT-dirty"')
    for marker in (before_build, after_build, ps4_check, git_stamp):
        require(upstream.count(marker) == 1, f'Upstream packager changed; review marker: {marker}')
    require(upstream.index(before_build) < upstream.index(after_build), 'Unexpected upstream build layout.')
    # Keep the full post-build flow and consume the app already verified by CI.
    script = upstream.split(before_build, 1)[0] + after_build + upstream.split(after_build, 1)[1]
    script = script.replace(ps4_check, ps4_check.replace(' libhuskps4.dylib', ''))
    script = script.replace(git_stamp, '    COMMIT="${GITHUB_SHA:?}"')
    script = script.replace('rm -rf "$STAGE"', 'rm -rf "${STAGE:?}"')
    script = script.replace('mv -f "$TMP_OUT" "$OUT"', 'mv -f "${TMP_OUT:?}" "${OUT:?}"')
    path.write_text(script, encoding='utf-8')


def verify_archive(archive):
    with zipfile.ZipFile(archive) as package:
        names = package.namelist()
        require(len(names) == len(set(names)), 'Duplicate archive entry.')
        for name in names:
            parts = name.rstrip('/').split('/')
            require(not any(part in ('', '.', '..') for part in parts) and '\\' not in name
                    and (name == 'Payload/' or name.startswith('Payload/Husk.app/')),
                    f'Unexpected archive entry: {name}')
    with tempfile.TemporaryDirectory(prefix='husk35-tipa-check-', dir=archive.parent) as temp:
        subprocess.run(['ditto', '-x', '-k', archive, temp], check=True)
        app = Path(temp) / 'Payload/Husk.app'
        verify(app)
        info = plist(app / 'Info.plist')
        require(info.get('HuskBuildCommit') == os.environ['GITHUB_SHA'], 'Wrong build commit in archive.')
        subprocess.run(['codesign', '--verify', '--deep', '--strict', '--all-architectures', app], check=True)
        entitlement_data = subprocess.check_output(['codesign', '-d', '--entitlements', '-', '--xml', app])
        require(plistlib.loads(entitlement_data) == {
            'get-task-allow': True,
            'com.apple.developer.kernel.increased-memory-limit': True,
        }, 'TIPA entitlements differ from the expected upstream set.')
        print('Verified TIPA layout, source commit, language resources, nested signatures and entitlements.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('prepare')
    check = commands.add_parser('verify')
    check.add_argument('app', type=Path)
    commands.add_parser('prepare-packager')
    archive = commands.add_parser('verify-archive')
    archive.add_argument('tipa', type=Path)
    args = parser.parse_args()
    require(os.environ.get('CI') == 'true' and os.environ.get('HUSK_CI_ZH_HANS_NO_PS4') == '1',
            'Explicit no-PS4 CI mode is required.')
    if args.command == 'prepare':
        prepare()
    elif args.command == 'verify':
        verify(args.app)
    elif args.command == 'prepare-packager':
        prepare_packager(Path('scripts/package_ipa_ci_only.sh'))
    else:
        verify_archive(args.tipa)


if __name__ == '__main__':
    main()

#!/usr/bin/env python3
"""Stage data-only Android resources and check the actual Unity test TIPA."""

import os
import plistlib
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZipFile

APP = "Payload/Husk.app/"
ENTITLEMENTS = {
    "get-task-allow": True,
    "com.apple.developer.kernel.extended-virtual-addressing": True,
    "com.apple.developer.kernel.increased-memory-limit": True,
}
JAVA = (
    "husk-framework.dex",
    "husk-framework-core.dex",
    "framework-res.apk",
    "org.apache.http.legacy.jar",
    "com.android.art/javalib/core-oj.jar",
    "com.android.art/javalib/core-libart.jar",
    "com.android.art/lib64/libjavacore.so",
    "com.android.i18n/javalib/core-icu4j.jar",
    "com.android.conscrypt/javalib/conscrypt.jar",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def stage(ipa):
    # Only import Android data files / ELF resources. All host Mach-O code
    # is built from this checkout by ci_build.sh, never copied from 3.4.
    roots = ("java-runtime", "android-system")
    build = Path("build")
    build.mkdir(exist_ok=True)
    for name in roots:
        require(not (build / name).exists(), f"refusing to overwrite {build / name}")
    with tempfile.TemporaryDirectory(dir=build) as tmp, ZipFile(ipa) as z:
        stage_dir = Path(tmp)
        for entry in z.infolist():
            if not entry.filename.startswith(APP):
                continue
            rel = PurePosixPath(entry.filename[len(APP):])
            if not rel.parts or rel.parts[0] not in roots:
                continue
            require(not rel.is_absolute() and ".." not in rel.parts, f"unsafe resource: {rel}")
            if entry.is_dir() or (len(rel.parts) == 2 and rel.suffix == ".dex"):
                continue  # dex comes from the current checkout
            path = stage_dir.joinpath(*rel.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with z.open(entry) as src, path.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        for name in JAVA[2:]:
            require((stage_dir / "java-runtime" / name).stat().st_size > 0, f"missing {name}")
        require(any((stage_dir / "android-system/fonts").glob("*.ttf")), "missing system fonts")
        for name in roots:
            # Fail rather than mixing an older local build with the reference.
            dest = Path("build") / name
            require(not dest.exists(), f"refusing to overwrite {dest}")
            (stage_dir / name).rename(dest)


def output(*args):
    return subprocess.check_output(args)


def verify(ipa):
    with tempfile.TemporaryDirectory() as tmp, ZipFile(ipa) as z:
        files = [i for i in z.infolist() if not i.is_dir()]
        require(all(i.filename.startswith(APP) for i in files), "unexpected IPA payload layout")
        require(len({i.filename for i in files}) == len(files), "duplicate IPA paths")
        require(all(PurePosixPath(i.filename).as_posix() == i.filename and ".." not in PurePosixPath(i.filename).parts for i in files),
                "unsafe IPA paths")
        require(not any(i.filename.endswith(("/libhuskps4.dylib", "/embedded.mobileprovision")) for i in files),
                "PS4 module or provisioning profile unexpectedly bundled")
        info = plistlib.loads(z.read(APP + "Info.plist"))
        require(info.get("CFBundleExecutable") == "Husk", "unexpected executable")
        require(info.get("MinimumOSVersion") == "15.5", "changed iOS deployment target")
        for name in (
            "Husk", "Frameworks/libANGLE-shared.dylib", "Frameworks/libqemu-aarch64-softmmu.dylib",
            "Frameworks/libFilePickerFix.dylib", "Frameworks/MoltenVK.framework/MoltenVK",
            "Frameworks/StikJIT.framework/StikJIT", "PlugIns/HuskJITHelper.appex/HuskJITHelper",
            "PlugIns/HuskDownloadsWidget.appex/HuskDownloadsWidget", "vmlinuz-virt", "initramfs-virt",
            *(f"java-runtime/{f}" for f in JAVA),
        ):
            require(z.getinfo(APP + name).file_size > 0, f"empty {name}")
        require(any(i.filename.startswith(APP + "android-system/fonts/") for i in files), "missing packaged fonts")
        for name in JAVA[:2]:
            path = f"java-runtime/{name}"
            data = z.read(APP + path)
            require(data.startswith(b"dex\n") and data == (Path("build") / path).read_bytes(), f"stale or invalid {name}")
        subprocess.run(["ditto", "-x", "-k", ipa, tmp], check=True)
        app = Path(tmp) / APP
        exe = app / "Husk"
        subprocess.run(["codesign", "--verify", "--deep", "--strict", "--all-architectures", str(app)], check=True)
        signed = plistlib.loads(output("codesign", "-d", "--entitlements", "-", "--xml", str(exe)))
        require(signed == ENTITLEMENTS, f"unexpected TrollStore entitlements: {signed}")
        require(re.search(rb"^CodeDirectory.*flags=.*\(adhoc\)",
                          subprocess.run(["codesign", "-dvv", str(exe)], check=True, stderr=subprocess.PIPE).stderr, re.M),
                "app signature is not ad hoc")
        for binary in (exe, app / "Frameworks/libqemu-aarch64-softmmu.dylib"):
            require(b"libhuskps4.dylib" not in output("otool", "-L", str(binary)), f"unexpected PS4 linkage: {binary.name}")
        data = exe.read_bytes()
        enabled = os.environ["HUSK_TEST_MEMORY_DEBUG"] == "1"
        require((b"memdiag TASK_VM_INFO frames=" in data) == enabled, "diagnostics switch did not reach the executable")
        require(b"/proc/meminfo\0" in data, "missing native bionic memory shim")
    print("Verified packed test IPA: resources, native diagnostics switch, no PS4 linkage, and TrollStore entitlements")


if __name__ == "__main__":
    try:
        mode, ipa = sys.argv[1:]
        {"stage": stage, "verify": verify}[mode](ipa)
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        message = str(exc).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Unity test IPA::{message}", file=sys.stderr)
        sys.exit(1)

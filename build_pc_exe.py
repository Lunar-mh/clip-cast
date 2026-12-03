import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST_EXE = ROOT / "ClipCast-PC.exe"
APK_FILE = ROOT / "ClipCast.apk"
ICON_FILE = ROOT / "clipcast.ico"


def main() -> None:
    if not APK_FILE.exists():
        raise FileNotFoundError("Please run build_apk.py first so ClipCast.apk can be bundled.")

    from tray_app import build_ico_file
    build_ico_file(ICON_FILE, active=True)
    print(f"Generated icon: {ICON_FILE} ({ICON_FILE.stat().st_size} bytes)")

    build_tmp = ROOT / "build"
    dist_tmp = ROOT / "dist"
    if build_tmp.exists():
        shutil.rmtree(build_tmp)
    if dist_tmp.exists():
        shutil.rmtree(dist_tmp)

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--noconsole",
        "--name", "ClipCast-PC",
        "--icon", str(ICON_FILE),
        "--add-data", f"{ROOT / 'index.html'};.",
        "--add-data", f"{APK_FILE};.",
        "--add-data", f"{ICON_FILE};.",
        "--exclude-module", "numpy",
        "--exclude-module", "tkinter",
        "--exclude-module", "unittest",
        "--exclude-module", "pydoc",
        "--paths", str(ROOT),
    ]
    import ssl
    extra_pem = Path(ssl.__file__).resolve().parent / "codex-rejected-cas.pem"
    if extra_pem.exists():
        cmd.extend(["--add-data", f"{extra_pem};."])
    cmd.append(str(ROOT / "clipcast_server.py"))
    print("+", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    built = dist_tmp / "ClipCast-PC.exe"
    if not built.exists():
        raise FileNotFoundError("PyInstaller finished but ClipCast-PC.exe not found")

    if DIST_EXE.exists():
        DIST_EXE.unlink()
    shutil.move(str(built), str(DIST_EXE))

    shutil.rmtree(build_tmp, ignore_errors=True)
    shutil.rmtree(dist_tmp, ignore_errors=True)
    spec = ROOT / "ClipCast-PC.spec"
    spec.unlink(missing_ok=True)
    print(f"SUCCESS: {DIST_EXE} ({DIST_EXE.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

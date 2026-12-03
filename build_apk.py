import os
import shutil
import subprocess
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ANDROID_DIR = ROOT / "android"
BUILD_DIR = ANDROID_DIR / "build"
SDK_DIR = Path(os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT") or os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk"))


def resolve_jdk_home() -> Path:
    if os.environ.get("JAVA_HOME"):
        p = Path(os.environ["JAVA_HOME"])
        if (p / "bin" / "javac.exe").exists():
            return p
    javac_path = shutil.which("javac")
    if javac_path:
        return Path(javac_path).resolve().parent.parent
    adoptium = Path(r"C:\Program Files\Eclipse Adoptium")
    if adoptium.exists():
        for d in sorted(adoptium.iterdir(), reverse=True):
            if (d / "bin" / "javac.exe").exists():
                return d
    raise FileNotFoundError("JAVA_HOME not found; please install JDK 11+ and set JAVA_HOME.")


JDK_HOME = resolve_jdk_home()
BUILD_TOOLS = SDK_DIR / "build-tools" / "34.0.0"
PLATFORM_JAR = SDK_DIR / "platforms" / "android-34" / "android.jar"

KEYSTORE = ROOT / "certs" / "android_signing.jks"
OUT_APK = ROOT / "ClipCastPad.apk"


def run(cmd: list[str], env: dict[str, str]) -> None:
    print("+", " ".join(cmd))
    subprocess.run(cmd, env=env, check=True)


def main() -> None:
    if not PLATFORM_JAR.exists():
        raise FileNotFoundError(f"Missing {PLATFORM_JAR}")
    if not BUILD_TOOLS.exists():
        raise FileNotFoundError(f"Missing {BUILD_TOOLS}")

    env = os.environ.copy()
    env["JAVA_HOME"] = str(JDK_HOME)
    env["PATH"] = f"{JDK_HOME / 'bin'};{env.get('PATH', '')}"

    if BUILD_DIR.exists():
        shutil.rmtree(BUILD_DIR)
    (BUILD_DIR / "gen").mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "classes").mkdir(parents=True, exist_ok=True)
    (BUILD_DIR / "dex").mkdir(parents=True, exist_ok=True)

    aapt2 = str(BUILD_TOOLS / "aapt2.exe")
    d8 = str(BUILD_TOOLS / "d8.bat")
    zipalign = str(BUILD_TOOLS / "zipalign.exe")
    apksigner = str(BUILD_TOOLS / "apksigner.bat")
    javac = str(JDK_HOME / "bin" / "javac.exe")
    keytool = str(JDK_HOME / "bin" / "keytool.exe")

    compiled_res = BUILD_DIR / "compiled_res.zip"
    unaligned_apk = BUILD_DIR / "unaligned.apk"
    aligned_apk = BUILD_DIR / "aligned.apk"

    run([aapt2, "compile", "--dir", str(ANDROID_DIR / "res"), "-o", str(compiled_res)], env)
    run([
        aapt2, "link",
        "-o", str(unaligned_apk),
        "-I", str(PLATFORM_JAR),
        "--manifest", str(ANDROID_DIR / "AndroidManifest.xml"),
        "-R", str(compiled_res),
        "--java", str(BUILD_DIR / "gen"),
        "--auto-add-overlay",
    ], env)

    java_files = [str(p) for p in (ANDROID_DIR / "src").rglob("*.java")]
    java_files.extend([str(p) for p in (BUILD_DIR / "gen").rglob("*.java")])

    run([
        javac,
        "--release", "11",
        "-encoding", "UTF-8",
        "-classpath", str(PLATFORM_JAR),
        "-d", str(BUILD_DIR / "classes"),
        *java_files,
    ], env)

    class_files = [str(p) for p in (BUILD_DIR / "classes").rglob("*.class")]
    run([
        d8,
        "--lib", str(PLATFORM_JAR),
        "--min-api", "29",
        "--output", str(BUILD_DIR / "dex"),
        *class_files,
    ], env)

    dex_file = BUILD_DIR / "dex" / "classes.dex"
    with zipfile.ZipFile(unaligned_apk, "a", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(dex_file, "classes.dex")

    run([zipalign, "-f", "-p", "4", str(unaligned_apk), str(aligned_apk)], env)

    KEYSTORE.parent.mkdir(parents=True, exist_ok=True)
    if not KEYSTORE.exists():
        run([
            keytool, "-genkeypair", "-v",
            "-keystore", str(KEYSTORE),
            "-storepass", "clipcast123",
            "-keypass", "clipcast123",
            "-alias", "clipcast",
            "-keyalg", "RSA", "-keysize", "2048",
            "-validity", "3650",
            "-dname", "CN=ClipCast, O=ClipCast, C=CN",
        ], env)

    run([
        apksigner, "sign",
        "--ks", str(KEYSTORE),
        "--ks-pass", "pass:clipcast123",
        "--key-pass", "pass:clipcast123",
        "--ks-key-alias", "clipcast",
        "--out", str(OUT_APK),
        str(aligned_apk),
    ], env)

    run([apksigner, "verify", str(OUT_APK)], env)
    print(f"SUCCESS: {OUT_APK} ({OUT_APK.stat().st_size} bytes)")


if __name__ == "__main__":
    main()

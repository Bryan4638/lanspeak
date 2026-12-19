"""Construye LanSpeak y su instalador para el sistema actual.

    uv run --group build python packaging/build.py

  macOS   → dist/LanSpeak-<ver>-macos-<arch>.dmg
  Windows → dist/LanSpeak-<ver>-windows-x64-setup.exe  (Inno Setup; si no está, .zip)
  Linux   → dist/LanSpeak-<ver>-linux-x86_64.AppImage  (+ .tar.gz)

No se puede compilar para otro sistema desde este: cada instalador se genera
en su propio sistema (para eso está .github/workflows/build.yml).
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "packaging"
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT))
from app import __version__ as VERSION  # noqa: E402

APPIMAGETOOL = "https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"


def run(*cmd, **kw) -> None:
    print("$", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def arch() -> str:
    m = platform.machine().lower()
    return {"amd64": "x64", "x86_64": "x86_64" if sys.platform != "win32" else "x64", "arm64": "arm64", "aarch64": "arm64"}.get(m, m)


def pyinstaller() -> None:
    run(sys.executable, "-m", "PyInstaller", PKG / "lanspeak.spec", "--noconfirm",
        "--distpath", DIST, "--workpath", ROOT / "build")


def selftest(exe: Path) -> None:
    """Arranca el ejecutable empaquetado en modo autocomprobación."""
    out = Path(tempfile.gettempdir()) / "lanspeak-selftest.txt"
    out.unlink(missing_ok=True)
    env = {**os.environ, "LANSPEAK_SELFTEST_OUT": str(out), "QT_QPA_PLATFORM": "offscreen"}
    code = subprocess.run([str(exe), "--selftest"], env=env, timeout=180, stdout=subprocess.DEVNULL).returncode
    if out.exists():
        print(out.read_text(encoding="utf-8"))
    if code != 0:
        sys.exit(f"La autocomprobación del ejecutable falló (código {code})")


# --------------------------------------------------------------------- macOS
def build_macos() -> Path:
    app = DIST / "LanSpeak.app"
    selftest(app / "Contents" / "MacOS" / "LanSpeak")
    # Firma ad-hoc: sin cuenta de desarrollador; macOS pedirá "Abrir" la primera vez
    identity = os.environ.get("LANSPEAK_SIGN_IDENTITY", "-")
    run("codesign", "--force", "--deep", "--sign", identity, app)
    dmg = DIST / f"LanSpeak-{VERSION}-macos-{arch()}.dmg"
    dmg.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp) / "LanSpeak"
        stage.mkdir()
        run("ditto", app, stage / "LanSpeak.app")
        (stage / "Applications").symlink_to("/Applications")
        run("hdiutil", "create", "-volname", f"LanSpeak {VERSION}", "-srcfolder", stage,
            "-ov", "-format", "UDZO", "-imagekey", "zlib-level=9", dmg)
    return dmg


# ------------------------------------------------------------------- Windows
def build_windows() -> Path:
    folder = DIST / "LanSpeak"
    selftest(folder / "LanSpeak.exe")
    iscc = shutil.which("iscc") or next(
        (p for p in (Path(os.environ.get("ProgramFiles(x86)", "")) / "Inno Setup 6" / "ISCC.exe",
                     Path(os.environ.get("ProgramFiles", "")) / "Inno Setup 6" / "ISCC.exe") if p.exists()), None)
    if iscc:
        run(iscc, f"/DAppVersion={VERSION}", f"/DSourceDir={folder}", f"/DOutputDir={DIST}",
            f"/DIconFile={PKG / 'icons' / 'lanspeak.ico'}", PKG / "windows" / "lanspeak.iss")
        return DIST / f"LanSpeak-{VERSION}-windows-x64-setup.exe"
    print("Inno Setup no encontrado: se genera un .zip portable")
    return Path(shutil.make_archive(str(DIST / f"LanSpeak-{VERSION}-windows-x64-portable"), "zip", DIST, "LanSpeak"))


# --------------------------------------------------------------------- Linux
def build_linux() -> Path:
    folder = DIST / "LanSpeak"
    selftest(folder / "LanSpeak")
    a = arch()
    tgz = DIST / f"LanSpeak-{VERSION}-linux-{a}.tar.gz"
    with tarfile.open(tgz, "w:gz") as t:
        t.add(folder, arcname="LanSpeak")

    appdir = ROOT / "build" / "LanSpeak.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    shutil.copytree(folder, appdir / "usr" / "lib" / "lanspeak", symlinks=True)
    shutil.copy(PKG / "linux" / "lanspeak.desktop", appdir / "lanspeak.desktop")
    shutil.copy(PKG / "icons" / "lanspeak.png", appdir / "lanspeak.png")
    icons = appdir / "usr" / "share" / "icons" / "hicolor" / "1024x1024" / "apps"
    icons.mkdir(parents=True)
    shutil.copy(PKG / "icons" / "lanspeak.png", icons / "lanspeak.png")
    apprun = appdir / "AppRun"
    apprun.write_text('#!/bin/sh\nHERE="$(dirname "$(readlink -f "$0")")"\nexec "$HERE/usr/lib/lanspeak/LanSpeak" "$@"\n')
    apprun.chmod(0o755)

    tool = shutil.which("appimagetool")
    if not tool:
        tool = ROOT / "build" / "appimagetool"
        if not tool.exists():
            print("Descargando appimagetool…")
            urllib.request.urlretrieve(APPIMAGETOOL, tool)
            tool.chmod(0o755)
    out = DIST / f"LanSpeak-{VERSION}-linux-{a}.AppImage"
    env = {**os.environ, "ARCH": "x86_64" if a == "x86_64" else a, "APPIMAGE_EXTRACT_AND_RUN": "1"}
    run(tool, appdir, out, env=env)
    return out


def main() -> None:
    DIST.mkdir(exist_ok=True)
    pyinstaller()
    builder = {"darwin": build_macos, "win32": build_windows}.get(sys.platform, build_linux)
    result = builder()
    size = result.stat().st_size / 1e6
    print(f"\nListo: {result.name}  ({size:.0f} MB)\n  {result}")


if __name__ == "__main__":
    main()

"""Build an onedir Linux bundle or a macOS app on its native host."""

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "src" / "visalyt" / "assets"
BUNDLE_ID = "io.github.informigados.VisalytLab"


def build_arguments(host, destination, working):
    args = [
        sys.executable, "-m", "PyInstaller", "--name", "VisalytLab", "--onedir", "--noupx",
        "--distpath", str(destination), "--workpath", str(working), "--specpath", str(working),
        "--paths", str(ROOT / "src"), "--add-data", f"{ASSETS}:visalyt/assets",
        "--collect-data", "reportlab", "--collect-data", "docx",
    ]
    if host == "darwin":
        args += ["--windowed", "--osx-bundle-identifier", BUNDLE_ID, "--icon", str(ASSETS / "visalyt-icon.ico"),
                 "--hidden-import", "keyring.backends.macOS"]
    elif host == "linux":
        args += ["--hidden-import", "keyring.backends.SecretService"]
    else:
        raise ValueError("Run this build on a macOS or Linux desktop host.")
    translations = ASSETS.parent / "i18n"
    if translations.is_dir():
        args += ["--add-data", f"{translations}:visalyt/i18n"]
    return args + [str(ROOT / "packaging" / "launch.py")]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Create a new directory for the native build.")
    options = parser.parse_args()
    if sys.platform not in {"darwin", "linux"}:
        parser.error("Run this build on a macOS or Linux desktop host.")
    from visalyt import __version__

    target = options.output or ROOT / "dist" / __version__ / f"{sys.platform}-{platform.machine()}"
    target = target.resolve()
    if target.exists():
        parser.error(f"Output directory already exists: {target}")
    target.mkdir(parents=True)
    package = target / "bundle"
    subprocess.run(build_arguments(sys.platform, package, target / "work"), cwd=ROOT, check=True)
    app = package / ("VisalytLab.app" if sys.platform == "darwin" else "VisalytLab")
    executable = app / ("Contents/MacOS/VisalytLab" if sys.platform == "darwin" else "VisalytLab")
    if not executable.is_file():
        raise RuntimeError(f"The expected application executable was not created: {executable}")
    for original in (ROOT / "LICENSE", ROOT / "packaging" / "THIRD-PARTY.md"):
        shutil.copy2(original, package / original.name)
    print(app)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

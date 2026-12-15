"""Build a standalone Windows distribution of WhatsApp Transcriber using PyInstaller."""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build(output_dir: Path) -> None:
    dist = output_dir / "WhatsAppTranscriber"
    work = ROOT / ".build" / "windows"
    if dist.exists():
        shutil.rmtree(dist)
    work.mkdir(parents=True, exist_ok=True)

    # 1. Freeze the headless Python engine (WAEngine.exe)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--console",
            "--name",
            "WAEngine",
            "--distpath",
            str(work / "frozen"),
            "--workpath",
            str(work / "pyinstaller-engine"),
            "--specpath",
            str(work),
            "--paths",
            str(ROOT),
            str(ROOT / "app_engine.py"),
        ],
        check=True,
    )

    # 2. Freeze the PySide6 Windows System Tray UI (WhatsAppTranscriber.exe)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--onedir",
            "--windowed",
            "--name",
            "WhatsAppTranscriber",
            "--distpath",
            str(output_dir),
            "--workpath",
            str(work / "pyinstaller-ui"),
            "--specpath",
            str(work),
            "--paths",
            str(ROOT),
            str(ROOT / "windows_app" / "main.py"),
        ],
        check=True,
    )

    # 3. Place WAEngine.exe next to WhatsAppTranscriber.exe
    engine_dir = work / "frozen" / "WAEngine"
    for item in engine_dir.iterdir():
        target = dist / item.name
        if item.name == "WAEngine.exe" or not target.exists():
            if item.is_dir():
                shutil.copytree(item, target, dirs_exist_ok=True)
            else:
                shutil.copy2(item, target)

    # 4. Copy bundled portable Windows tools if present (wacli.exe, ffmpeg.exe, whisper-cli.exe)
    tools_src = ROOT / ".build" / "portable-windows"
    if tools_src.exists():
        shutil.copytree(tools_src, dist / "tools", dirs_exist_ok=True)

    print(f"Built Windows distribution at: {dist}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build WhatsApp Transcriber for Windows")
    parser.add_argument("--output-dir", default=str(ROOT / "dist" / "windows"))
    args = parser.parse_args()
    build(Path(args.output_dir).resolve())


if __name__ == "__main__":
    main()

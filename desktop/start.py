"""Source launcher. Create the project environment once, then run offline."""
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def main():
    args = sys.argv[1:]
    if any(arg in ("follow", "sync", "unfollow", "watch", "unwatch") for arg in args):
        runtime = PYTHON if PYTHON.is_file() else sys.executable
        return subprocess.call([runtime, "-B", "-m", "attention", *args], cwd=ROOT)
    if any(arg in ("ingest", "list", "export", "-h", "--help") for arg in args):
        # Headless integrations need only the host's Python interpreter.
        return subprocess.call([sys.executable, "-B", "-S", "-m", "attention", *args], cwd=ROOT)
    if not PYTHON.is_file():
        import venv

        print("Creating Attention virtual environment...", flush=True)
        venv.EnvBuilder(with_pip=True).create(ENV)
    os.chdir(ROOT)
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    probe = """import sys
from importlib.metadata import version
for pair in sys.argv[1:]:
    pkg, required = pair.split('==')
    if version(pkg) != required: sys.exit(1)
from PyQt5.QtWidgets import QApplication
"""
    check = subprocess.run(
        [PYTHON, "-B", "-c", probe, *requirements.split()], stderr=subprocess.DEVNULL
    )
    if check.returncode:
        print("Installing Attention dependencies in .venv...", flush=True)
        subprocess.check_call(
            [
                PYTHON,
                "-m",
                "pip",
                "install",
                "--only-binary=:all:",
                "--index-url",
                "https://pypi.org/simple",
                "-r",
                "requirements.txt",
            ]
        )
    if os.name == "nt" and sys.argv[1:] == ["--window"]:
        # The console can close after setup while the native window stays open.
        subprocess.Popen(
            [PYTHON.with_name("pythonw.exe"), "-B", "-m", "attention"],
            cwd=ROOT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return 0
    return subprocess.call([PYTHON, "-B", "-m", "attention", *sys.argv[1:]])


if __name__ == "__main__":
    sys.exit(main())

"""Build a standalone 64-bit Windows release and run its extracted executable."""
from importlib.metadata import distribution
import os
from pathlib import Path
import sysconfig
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
DIST = ROOT / "dist"
APP = "Attention"


def notices(folder):
    folder.mkdir()
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", folder / "Python.txt")
    for pkg in ("PyQt5", "PyQt5-Qt5", "PyQt5-sip", "zstandard"):
        dep = distribution(pkg)
        if pkg == "PyQt5":
            # The Python binding wheel carries its notice in METADATA. Qt ships
            # the full GPL and LGPL texts together in the adjacent LICENSE.
            (folder / f"PyQt5-{dep.version}.txt").write_text(
                dep.read_text("METADATA"), encoding="utf-8"
            )
            continue
        files = [f for f in dep.files if f.name.upper().startswith(("LICENSE", "COPYING"))]
        if not files:
            raise FileNotFoundError(f"No distribution notice for {pkg}")
        for number, item in enumerate(files):
            shutil.copyfile(dep.locate_file(item), folder / f"{pkg}-{dep.version}-{number}.txt")


def build():
    if sysconfig.get_platform() != "win-amd64":
        raise SystemExit("Use x64 Python on Windows x64")
    DIST.mkdir(exist_ok=True)
    archive = DIST / "Attention-Windows-x64.zip"
    with TemporaryDirectory(dir=DIST, prefix="bundle-") as temp:
        out = Path(temp)
        command = [
            sys.executable, "-m", "PyInstaller", "--noconfirm", "--noupx",
            "--windowed", "--onedir", "--log-level", "WARN", "--name", APP,
            "--distpath", str(out), "--workpath", "build/windows", "--specpath", "build",
            "--icon", str(ROOT / "Attention.ico"),
            "--additional-hooks-dir", str(ROOT / "hooks"),
        ]
        for asset in ("Attention.ico", "examples/harness.jsonl", "examples/chat.json",
                      "attention/mathjax/tex-svg.js.gz", "attention/mathjax/LICENSE",
                      "examples/turns.jsonl", "examples/incoming.jsonl",
                      "attention/dsh/bridge.mjs", "attention/dsh/fork.patch.yml"):
            command += ["--add-data", f"{ROOT / asset}:{Path(asset).parent}"]
        subprocess.run(command + [str(ROOT / "windows_app.py")], cwd=ROOT, check=True)
        folder = out / APP
        notices(folder / "licenses")
        shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE.txt")
        shutil.copyfile(ROOT / "README.md", folder / "README.md")
        (folder / "使用说明.txt").write_text(
            "完整解压后双击 Attention.exe。请保留同目录的 _internal 文件夹。\n"
            "看板数据和设置保存在 %LOCALAPPDATA%\\Attention。升级时可直接换用新版本。\n"
            "第一次使用时，点「接入对话」选择要跟踪的会话。DSH 插件可单独安装。\n"
            "本程序按 GPLv3 发布。源码及第三方依赖说明见同版本发布页。\n"
            "https://github.com/seilheilh3-beep/attention/releases\n", encoding="utf-8-sig",
        )
        with ZipFile(out / archive.name, "w", ZIP_DEFLATED) as z:
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(out))
        extracted = out / "test 解压"
        with ZipFile(out / archive.name) as z:
            z.extractall(extracted)
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", LOCALAPPDATA=str(out / "local"),
                   DSH_HOME=str(out / "dsh"), CODEX_HOME=str(out / "codex"))
        for name in ("PYTHONPATH", "PYTHONHOME", "ATTENTION_DB", "QT_PLUGIN_PATH"):
            env.pop(name, None)
        subprocess.run([str(extracted / APP / "Attention.exe"), "--smoke-test"], cwd=extracted,
                       env=env, check=True, timeout=60)
        (out / archive.name).replace(archive)
    print(f"Tested {archive} ({archive.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()

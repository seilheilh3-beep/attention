"""Bundle only the files needed to run and test the source release."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent
CORE = ["attention_core.py", "attention_context.py", "GUIDE.md", "examples/turns.jsonl", "LICENSE"]
FILES = [
    *CORE,
    "Attention.cmd",
    "Attention.ico",
    "start.py",
    "build_windows.py",
    "build_math.cjs",
    "hooks/hook-PyQt5.QtQml.py",
    "tests/test_formulas.py",
    "windows_app.py",
    "package.py",
    "requirements.txt",
    ".gitignore",
    "README.md",
    "examples/relations.png",
    "attention/__init__.py",
    "attention/__main__.py",
    "attention/model.py",
    "attention/phases.py",
    "attention/store.py",
    "attention/adapters.py",
    "attention/canvas.py",
    "attention/focus.py",
    "attention/review.py",
    "attention/theme.py",
    "attention/landscape.py",
    "attention/window.py",
    "attention/context_ui.py",
    "tests/test_context.py",
    "attention/service.py",
    "attention/desktop_host.py",
    "attention/handoff.py",
    "attention/discovery.py",
    "attention/dsh/__init__.py",
    "attention/dsh/bridge.mjs",
    "attention/dsh/fork.patch.yml",
    "attention/native.py",
    "attention/notes.py",
    "attention/follow.py",
    "attention/session_ui.py",
    "attention/formulas.py",
    "attention/math_text.py",
    "attention/mathjax/tex-svg.js.gz",
    "attention/mathjax/LICENSE",
    "attention/shortcuts.py",
    "examples/harness.jsonl",
    "examples/incoming.jsonl",
    "examples/chat.json",
    "tests/test_attention.py",
    "tests/test_focus.py",
    "tests/test_service.py",
    "tests/test_core.py",
    "tests/test_handoff.py",
    "tests/test_discovery.py",
    "tests/test_dsh_bridge.py",
    "tests/dsh_fixture.mjs",
    "tests/test_review.py",
    "tests/test_notes.py",
    "tests/test_native.py",
    "tests/test_phases.py",
]


def build(name="Attention-source", files=FILES):
    target = ROOT / "dist" / (name + ".zip")
    core_guide = None
    if files == CORE:
        # Keep one source of truth without shipping desktop-only links in the core ZIP.
        guide = (ROOT / "GUIDE.md").read_text(encoding="utf-8")
        _, heading, body = guide.partition("\n## 单文件核心\n")
        if not heading:
            raise ValueError("GUIDE.md 缺少单文件核心章节")
        section = body.split("\n## ", 1)[0].strip().replace("\n### ", "\n## ")
        core_guide = f"# Attention · 单文件核心\n\n{section}\n"
    target.parent.mkdir(exist_ok=True)
    with ZipFile(target, "w", compression=ZIP_DEFLATED) as archive:
        for path in files:
            if path == "GUIDE.md" and core_guide:
                archive.writestr("Attention/GUIDE.md", core_guide)
            else:
                archive.write(ROOT / path, "Attention/" + path)
    return target


if __name__ == "__main__":
    print(build("Attention-core", CORE))
    print(build())

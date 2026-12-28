"""Run with Attention's venv. --install also runs DSH's offline package manager."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BUNDLE = Path(__file__).resolve().parents[1]
DESKTOP = BUNDLE.parent / "desktop"
sys.path.insert(0, str(DESKTOP))
from attention import Store
from attention.follow import follow, sources, sync_all
from attention.native import DSH


def test(tmp, install):
    exe = shutil.which("dsh.cmd" if os.name == "nt" else "dsh")
    assert exe
    home = tmp / "dsh"
    plugin = tmp / "Attention plugin"
    shutil.copytree(BUNDLE, plugin, ignore=shutil.ignore_patterns("node_modules", "dist", "tests"))
    inherit = "PATH PATHEXT SYSTEMROOT COMSPEC WINDIR TEMP TMP PROGRAMFILES PROGRAMDATA LANG"
    env = {k: os.environ[k] for k in inherit.split() if k in os.environ}
    env.update(
        DSH_HOME=str(home),
        USERPROFILE=str(tmp),
        HOME=str(tmp),
        APPDATA=str(tmp),
        LOCALAPPDATA=str(tmp),
        DSH_TELEMETRY_MODE="DISABLED",
        ATTENTION_DSH_SESSIONS=str(home / "sessions"),
        TEST_BUNDLE=str(int(install)),
        npm_config_offline="true",
        npm_config_store_dir=str(tmp / "pnpm"),
        CI="true",
    )

    def run(*args, command=exe):
        result = subprocess.run(
            [command, *args],
            cwd=tmp,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf8",
            errors="replace",
            timeout=35,
        )
        if result.returncode:
            raise RuntimeError(result.stdout[-700:] + result.stderr[-1200:])
        return result.stdout

    patch = (DESKTOP / "attention/dsh/fork.patch.yml").read_text(encoding="utf8")
    patch = patch.split("    - id: attention-bridge")[0]
    patch += "    - id: driver\n      name: ./driver.mjs\n"
    if install:
        run("sdk-preset", "--dump-config")
        run("plugin", "--profile", "sdk-preset", "add", "./Attention plugin")
        assert "attention-conversation" in run("sdk-preset", "--dump-config")
    else:
        patch += "    - id: attention-conversation\n      name: './Attention plugin/index.js'\n"
    (tmp / "test.yml").write_text(patch, encoding="utf8")
    fixture = (DESKTOP / "tests/dsh_fixture.mjs").read_text(encoding="utf8")
    driver = (BUNDLE / "tests/driver.mjs").read_text(encoding="utf8")
    (tmp / "driver.mjs").write_text(fixture.split("export default")[0] + driver, encoding="utf8")
    ids = json.loads(run("sdk-preset", "--patch", "test.yml").strip().splitlines()[-1])
    parent, child = ids["sessionId"], ids["childId"]
    print("Host: same workspace, ABC -> ABD, cut at event", ids["at"])
    os.environ["DSH_HOME"] = str(home)
    db = Store(tmp / "board.sqlite3")
    try:
        (path,) = (home / "sessions").glob(f"*/{parent}/*.zstd")
        key, count = follow(db, "P", path)
        assert count == 3 and ("P", DSH, child) in sources(db)
        assert sync_all(db) == ({("P", DSH, child): 1}, [])
        board, _ = db.load("P")
        assert len(board.nodes) == 4
        assert board.relation(f"{DSH}:{parent}#2", f"{DSH}:{child}#3") == "fork"
        assert sync_all(db) == ({}, [])
        print("Board: A -> B -> C and B -> D, 4 nodes, no duplicate on replay")
    finally:
        db.close()
    if install:
        run("plugin", "--profile", "sdk-preset", "remove", "dsh-attention")
        assert "attention-conversation" not in run("sdk-preset", "--dump-config")
        print("Bundle: install, disable, enable, remove OK")
        if os.name == "nt":
            # A synthetic Desktop manifest. Never open the operator's real profile.
            folder = home / "profiles/desktop"
            folder.mkdir()
            base = [
                "@deepseek-ai/dsh-base",
                "@deepseek-ai/dsh-web-app",
                "@deepseek-ai/dsh-desktop-host",
            ]
            manifest = folder / "package.json"
            manifest.write_text(
                json.dumps(
                    {
                        "name": "dsh-profile-desktop",
                        "private": True,
                        "dependencies": {},
                        "dsh": {"profile": {"bundles": base}},
                    }
                ),
                encoding="utf8",
            )
            (folder / "cordis.patch.yml").write_text("[]\n", encoding="utf8")
            run(command=str(plugin / "install.cmd"))
            assert "dsh-attention" in json.loads(manifest.read_text())["dsh"]["profile"]["bundles"]
            run(command=str(plugin / "uninstall.cmd"))
            assert json.loads(manifest.read_text())["dsh"]["profile"]["bundles"] == base
            print("Desktop: install.cmd and uninstall.cmd OK on a temporary profile")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="dsh-test-", dir=DESKTOP) as temp:
        test(Path(temp), "--install" in sys.argv)

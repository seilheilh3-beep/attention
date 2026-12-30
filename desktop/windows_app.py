"""Windowed launcher. Keep the board outside the unpacked release directory."""
import os
from pathlib import Path
import sys

from attention.store import ROOT, Store
from attention.window import MainWindow, application, run, seed


def smoke():
    import zstandard

    for name in ("Attention.ico", "attention/dsh/bridge.mjs", "attention/dsh/fork.patch.yml"):
        if not (ROOT / name).is_file():
            raise FileNotFoundError(name)
    zstandard.ZstdDecompressor()
    app = application()
    store = Store(":memory:")
    try:
        seed(store)
        window = MainWindow(store)
        window.show()
        app.processEvents()
        if not window.board.nodes or window.grab().isNull():
            raise RuntimeError("The example board did not render")
        from attention.session_ui import TurnText
        sample = TurnText()
        sample.display(r"$\frac{1}{2}$", markdown=True)
        if "\ufffc" not in sample.toPlainText():
            raise RuntimeError("The bundled formula renderer did not load")
        sample.close()
        window.close()
    finally:
        store.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--smoke-test"]:
        smoke()
    else:
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
        os.environ.setdefault("ATTENTION_DB", str(local / "Attention" / "attention.sqlite3"))
        store = Store()
        try:
            sys.exit(run(store))
        finally:
            store.close()

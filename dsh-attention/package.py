"""Make an independent, offline DSH bundle. Never include local profiles or test data."""
from pathlib import Path
import json
from zipfile import ZipFile, ZIP_DEFLATED

root = Path(__file__).resolve().parent
manifest = json.loads((root / "package.json").read_text(encoding="utf8"))
name = manifest["name"]
target = root / "dist" / f"{name}-{manifest['version']}.zip"
target.parent.mkdir(exist_ok=True)
with ZipFile(target, "w", ZIP_DEFLATED) as archive:
    for pattern in ["package.json", "install.cmd", "uninstall.cmd", *manifest["files"]]:
        files = sorted(root.glob(pattern))
        if not files:
            raise FileNotFoundError(pattern)
        for path in files:
            archive.write(path, name + "/" + path.relative_to(root).as_posix())
print(target)

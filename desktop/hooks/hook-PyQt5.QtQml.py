"""Only QJSEngine is used. Omit the unrelated QML controls and examples."""
from PyInstaller.utils.hooks.qt import add_qt5_dependencies

hiddenimports, binaries, datas = add_qt5_dependencies(__file__)

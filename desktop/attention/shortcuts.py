"""Install per-user Windows shortcuts to the existing desktop environment."""
import os
from pathlib import Path
import subprocess
import sys

from .store import ROOT


# PowerShell uses Windows' redirected known folders. No paths go into script text.
_INSTALL = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$root = (Get-Location).ProviderPath
$exe = $env:ATTENTION_SHORTCUT_EXE
$icon = $env:ATTENTION_SHORTCUT_ICON
$arguments = [string]$env:ATTENTION_SHORTCUT_ARGS
$shell = New-Object -ComObject WScript.Shell
$description = 'Attention · 对话脉络图'
$links = foreach ($name in 'DesktopDirectory','Programs') {
    $dir = [Environment]::GetFolderPath($name)
    if (-not $dir) { throw ('找不到 Windows 目录 ' + $name) }
    $path = Join-Path $dir 'Attention.lnk'
    $link = $shell.CreateShortcut($path)
    if ((Test-Path -LiteralPath $path) -and
        ($link.Description -ne $description -or $link.Arguments -ne $arguments)) {
        throw ('已存在同名快捷方式，请先改名再试。' + $path)
    }
    $link.TargetPath = $exe
    $link.Arguments = $arguments
    $link.WorkingDirectory = $root
    $link.IconLocation = $icon + ',0'
    $link.Description = $description
    $link
}
foreach ($link in $links) {
    $link.Save()
    $link.FullName
}
"""


def install():
    if os.name != "nt":
        raise OSError("仅支持 Windows 快捷方式。")
    frozen = getattr(sys, "frozen", False)
    exe = Path(sys.executable) if frozen else ROOT / ".venv/Scripts/pythonw.exe"
    if not exe.is_file():
        raise OSError("请先运行 Attention.cmd 准备本地环境。")
    if not (ROOT / "Attention.ico").is_file():
        raise OSError("缺少 Attention.ico，请检查程序目录。")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", _INSTALL],
            cwd=exe.parent if frozen else ROOT,
            env=dict(
                os.environ,
                ATTENTION_SHORTCUT_EXE=str(exe),
                ATTENTION_SHORTCUT_ICON=str(ROOT / "Attention.ico"),
                ATTENTION_SHORTCUT_ARGS="" if frozen else "-B -m attention",
            ),
            capture_output=True,
            encoding="utf-8-sig",
            errors="replace",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=15,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("创建快捷方式超时，请检查桌面和开始菜单。") from exc
    if result.returncode:
        raise OSError(result.stderr.strip() or "无法写入桌面或开始菜单。")
    return result.stdout.strip().splitlines()


if __name__ == "__main__":
    print(*install(), sep="\n")

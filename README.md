# Attention · 对话脉络图

隔了几天回到一个项目，你还记得结论，却想不起**哪一轮对话改变了决定**。Attention 把问答画成一张可以回看的图。先看主线和分支，找到关键一轮，再展开当时的提问与回答。

**[下载 Windows 版与独立插件](https://github.com/seilheilh3-beep/attention/releases/latest)** · [看板用法](desktop/README.md) · [插件用法](dsh-attention/README.md) · [开发指南](desktop/GUIDE.md)

![示例中的两条分支从同一轮出发，右侧可以核对来源](desktop/examples/relations.png)

## 一张图，两种关系

假设原来聊了 A → B → C。整理时把 C 直接连到 A，图上记录的是你对这两个想法的理解。回到原会话，B 仍在历史里。

如果想保留 A 和 B，另试一种答案，可以在 DeepSeek Harness 里发送 `/attention fork 2`。新会话继承到 B，原会话继续保留 C。在新会话里聊出 D 后，已跟踪原会话的看板会在 B 下面画出第二条支线。

## 选择需要的部分

| 想做的事 | 下载或使用 |
| --- | --- |
| 在 Windows x64 上浏览本地 Codex 和 DeepSeek Harness 对话 | [下载看板](https://github.com/seilheilh3-beep/attention/releases/latest/download/Attention-Windows-x64.zip)，完整解压并双击 `Attention.exe`。无需安装 Python |
| 在 DeepSeek Harness 中查看轮次、分叉 | [下载插件](https://github.com/seilheilh3-beep/attention/releases/latest)，解压 `dsh-attention-版本号.zip`，在「插件 → 添加插件」中选择包含 `package.json` 的目录。可独立使用 |
| 把其他 Agent 的对话接入自己的界面 | 复用 [Python 核心](desktop/attention_core.py)，参考[输入样例](desktop/examples/turns.jsonl) |

初次打开看板会看到示例。新建项目后点「接入对话」，选择想跟踪的会话。看板数据保存在本机，自动发现默认关闭。发布包不包含个人会话。导出笔记或分享看板前请核对其中的原文和路径。

## 构建与验证

Windows x64 下使用 Python 3.11，在仓库根目录打开 PowerShell。

```powershell
python -m venv desktop/.venv
desktop/.venv/Scripts/python.exe -m pip install -r desktop/requirements.txt pyinstaller==6.16.0
Push-Location desktop
.venv/Scripts/python.exe -m unittest discover -s tests -q
Pop-Location
desktop/.venv/Scripts/python.exe desktop/build_windows.py
desktop/.venv/Scripts/python.exe dsh-attention/package.py
```

看板、插件的构建产物分别在各自的 `dist/` 下。打包脚本会运行解压后的程序，检查示例图能否正常绘制。安装了 DSH 的开发者还可以运行 `desktop/.venv/Scripts/python.exe dsh-attention/tests/smoke.py`，在临时配置中验证原生分叉。

桌面看板和 Python 核心采用 [GPLv3](desktop/LICENSE)，独立 DSH 插件采用 [MIT](dsh-attention/LICENSE)。

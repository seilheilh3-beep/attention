# Attention · 对话分叉

想从 B 继续另一个思路时，原会话 A → B → C 仍要保留。在 DSH 里输入 `/attention fork 2`，新会话继承 A 和 B，可以接着聊 D。

这个插件可单独使用。无需 Python、模型密钥或 Attention 桌面程序。

## 安装和停用

从 [Releases](https://github.com/seilheilh3-beep/attention/releases/latest) 下载名称以 `dsh-attention-` 开头的插件压缩包，完整解压到固定位置。在 DSH 的「插件 → 添加插件」中输入解压后包含 `package.json` 的本地目录，点击「安装 → 立即启用」。后续请保留该目录。

也可使用随附的 Windows 脚本安装。

1. Windows 上先启动过一次 DeepSeek Harness 桌面版，再完全退出，包括托盘。已测试 DSH `0.4.0-rc.1`。
2. 如果拿到的是压缩包，请先将整个目录解压到固定位置，双击 `install.cmd`。脚本通过 DSH 官方命令把插件链接到 `desktop` 配置，安装后请保留这个目录。
3. 重新启动 DSH，在插件页查找 **Attention · 对话分叉**，在对话输入框中发送 `/attention`。要暂时关闭，使用插件页的开关。

完全卸载时，退出 DSH，运行 `uninstall.cmd`。成功后可以删除本目录。已创建的会话及看板记录保留。[DSH 官方安装说明](https://deepseek-harness.github.io/deepseek-harness/develop/basic/publish)

## 在对话里使用

| 输入 | 结果 |
| --- | --- |
| `/attention` | 查看最近最多八个已完成的轮次编号，不创建会话 |
| `/attention fork 2` | 从原会话第 2 轮的回答结束处分叉，返回新会话 ID |

轮次使用 DSH 原会话的编号。命令成功后仍停留在原会话。父会话属于项目时，DSH 将新分支加入同一项目。若列表未刷新，先保留 ID，避免重复创建。

## 和 Attention 配合

已跟踪原会话的新版 Attention 会读取 DSH 写下的命令结果，核对分叉位置和继承的原文。子会话里有了第一条新回答，图上才会出现新支线。停止跟踪后，重读旧命令不会把它重新接回。

插件不启动网络服务，不主动发送模型请求，不另存对话正文。命令及结果由 DSH 保存在原会话日志中。分叉会继承截至该轮的上下文，可能涉及敏感信息。

## 验证范围

用隔离的配置和合成问答，在本机 DSH 运行时验证过安装、启停、卸载、分叉、同项目归属及看板同步。未验证真实桌面窗口的侧栏刷新。

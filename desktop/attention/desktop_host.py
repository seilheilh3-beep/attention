"""Qt process lifetime, tray and local activation. WorkService needs none of these."""
import sqlite3

from PyQt5.QtCore import QIODevice, QLockFile, QSaveFile, QTimer
from PyQt5.QtWidgets import QApplication, QMenu, QSystemTrayIcon


class DesktopInstance:
    """The lock owner handles view requests beside its database. Last click wins."""

    def __init__(self, path):
        path = path.resolve()
        self.request = path.with_name(path.name + ".desktop.show")
        self.lock = QLockFile(str(path) + ".desktop.lock")
        self.lock.setStaleLockTime(0)
        self.timer = QTimer()
        self.timer.timeout.connect(self.receive)
        self.restore = None

    def acquire(self, mode):
        if self.lock.tryLock(0):
            self.timer.start(500)
            return True
        if self.lock.error() != QLockFile.LockFailedError:
            raise OSError("无法锁定 Attention 数据目录。")
        message = QSaveFile(str(self.request))
        data = mode.encode("ascii")
        if not message.open(QIODevice.WriteOnly) or message.write(data) != len(data) or not message.commit():
            raise OSError("未能唤起 Attention，请从托盘打开。")
        return False

    def receive(self):
        if not self.restore or not self.request.is_file() or self.request.is_symlink():
            return
        try:
            with self.request.open("rb") as stream:
                mode = stream.read(16)
            self.request.unlink()
        except OSError:
            return
        if mode in (b"open", b"review", b"latest"):
            self.restore(mode.decode("ascii"))

    def close(self):
        self.timer.stop()
        if self.lock.isLocked():
            self.lock.unlock()


class DesktopHost:
    def __init__(self, app, window):
        self.app = app
        self.window = window
        self.service = window.service
        self.tray = None
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.update_tray)
        self.previous_quit = app.quitOnLastWindowClosed()
        if QSystemTrayIcon.isSystemTrayAvailable() and not app.windowIcon().isNull():
            self.tray = QSystemTrayIcon(app.windowIcon(), window)
            self.menu = QMenu()
            self.menu.addAction("打开 Attention", self.restore)
            self.status = self.menu.addAction("后台同步中")
            self.status.setEnabled(False)
            self.menu.addSeparator()
            self.menu.addAction("退出 Attention", self.quit)
            self.tray.setContextMenu(self.menu)
            self.tray.activated.connect(self.activated)
            self.tray.show()
            app.setQuitOnLastWindowClosed(False)
            self.timer.start(2000)
            self.update_tray()

    def activated(self, reason):
        if reason == QSystemTrayIcon.DoubleClick:
            self.restore()

    def update_tray(self):
        state = self.service.snapshot()
        working = sum(kind == "thinking" for kind in state.live.values())
        try:
            unread = len(self.service.inbox())
        except (sqlite3.Error, ValueError):
            self.status.setText("暂时无法读取看板，稍后重试")
            return
        text = "同步异常，请打开看板" if self.service.report.errors else "后台同步中"
        if working:
            text += f"  ·  {working} 条思考中"
        if unread:
            text += f"  ·  {unread} 条未读"
        self.status.setText(text)
        self.tray.setToolTip("Attention  ·  " + text)

    def restore(self, mode="open"):
        modal = QApplication.activeModalWidget()
        if modal:
            modal.raise_()
            modal.activateWindow()
            return
        w = self.window
        if w.location:
            w.return_from_location()
        if w.isMinimized():
            w.showNormal()
        else:
            w.show()
        w.timer.start()
        w.refresh(False)
        if mode == "review":
            w.show_review()
        elif mode == "latest":
            w.jump_latest()
        w.raise_()
        w.activateWindow()

    def quit(self):
        if QApplication.activeModalWidget() or not self.window.close():
            self.restore()
            return
        self.app.quit()

    def shutdown(self):
        self.timer.stop()
        if self.tray:
            self.tray.hide()
        self.app.setQuitOnLastWindowClosed(self.previous_quit)
        self.window.stop_workers()
        self.service.shutdown()

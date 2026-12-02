#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""脚本执行器：从 script.conf 生成按钮，用 QProcess 执行同目录 Python 脚本。"""
import os

from PySide6.QtCore import QProcess, QSettings
from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QLineEdit, QPlainTextEdit, QGridLayout,
    QHBoxLayout, QVBoxLayout, QFileDialog, QMessageBox, QScrollArea,
)

TOOL_META = {"name": "脚本执行器", "group": "办公"}

DEFAULT_CONF_PATH = ""
HELP_TEXT = """脚本执行器使用说明

1. 配置文件路径：指向一个 .conf 文件，里面定义按钮和命令
2. 点击「选择」可从文件系统选配置文件
3. 点击「恢复默认」清空配置路径
4. 路径保存在 FlyKit 设置里，下次打开自动加载

配置文件格式（Properties 风格）：
  # 注释行
  script.序号.name=按钮显示名称
  script.序号.cmd=脚本文件名 参数...

示例：
  script.1.name=备份
  script.1.cmd=md5_tool.py -g -d /path/to/your-dir --git

说明：
- 脚本文件和配置文件放在同一目录
- cmd 里脚本名在前，参数在后（空格分隔）
- 通过 python3 stdin 方式执行脚本内容"""


class PyexecPage(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("FlyKit", "FlyKit")
        self.process = None
        self.conf_path = ""
        self.scripts = []

        top = QHBoxLayout()
        top.addWidget(QLabel("配置路径："))
        self.path_edit = QLineEdit()
        self.path_edit.setReadOnly(True)
        top.addWidget(self.path_edit, 1)
        for text, slot in (
            ("保存", self.save_path),
            ("选择", self.pick_path),
            ("恢复默认", self.reset_path),
            ("说明", self.show_help),
        ):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            top.addWidget(btn)

        self.button_host = QWidget()
        self.button_grid = QGridLayout(self.button_host)
        self.button_grid.setSpacing(8)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.button_host)
        scroll.setMaximumHeight(180)

        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setPlaceholderText("点击按钮执行外部 Python 脚本。")

        root = QVBoxLayout(self)
        root.addLayout(top)
        root.addWidget(scroll)
        root.addWidget(self.log, 1)

        saved = self.settings.value("script_conf_path", DEFAULT_CONF_PATH, type=str)
        self.path_edit.setText(saved)
        if saved:
            self.load_scripts(saved)

    def log_line(self, text):
        self.log.appendPlainText(str(text))

    def parse_conf(self, path):
        with open(path, encoding="utf-8") as f:
            content = f.read()
        entries = {}
        for raw in content.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            parts = key.split(".")
            if len(parts) != 3 or parts[0] != "script":
                continue
            try:
                num = int(parts[1])
            except ValueError:
                continue
            name, cmd = entries.get(num, ("", ""))
            if parts[2] == "name":
                name = value.strip()
            elif parts[2] == "cmd":
                cmd = value.strip()
            entries[num] = (name, cmd)
        return [(name, cmd) for _num, (name, cmd) in sorted(entries.items())
                if name and cmd]

    def load_scripts(self, path):
        self.conf_path = path
        self.log.clear()
        try:
            self.scripts = self.parse_conf(path)
        except OSError as e:
            self.log_line(f"加载失败：{e}")
            self.scripts = []
        while self.button_grid.count():
            item = self.button_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        if not self.scripts:
            self.log_line(f"无脚本配置。请在 {path} 里添加 script.N.name / script.N.cmd")
            return
        for i, (name, cmd) in enumerate(self.scripts):
            btn = QPushButton(name)
            btn.setMinimumWidth(120)
            btn.clicked.connect(lambda _checked=False, c=cmd: self.run_script(c))
            self.button_grid.addWidget(btn, i // 4, i % 4)

    def save_path(self):
        path = self.path_edit.text().strip()
        if not path:
            QMessageBox.warning(self, "脚本执行器", "请先填配置路径")
            return
        self.settings.setValue("script_conf_path", path)
        self.load_scripts(path)

    def pick_path(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择配置文件", "", "配置文件 (*.conf *.properties *.txt);;所有文件 (*)")
        if not path:
            return
        self.path_edit.setText(path)
        self.settings.setValue("script_conf_path", path)
        self.load_scripts(path)

    def reset_path(self):
        self.path_edit.setText(DEFAULT_CONF_PATH)
        self.settings.setValue("script_conf_path", DEFAULT_CONF_PATH)
        self.log.clear()
        self.scripts = []
        while self.button_grid.count():
            item = self.button_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def show_help(self):
        QMessageBox.information(self, "脚本执行器说明", HELP_TEXT)

    def run_script(self, cmd):
        parts = cmd.split()
        if not parts:
            self.log_line("空命令")
            return
        script_dir = os.path.dirname(self.conf_path) if self.conf_path else ""
        py_path = os.path.join(script_dir, parts[0])
        if not os.path.isfile(py_path):
            self.log_line(f"脚本不存在：{py_path}")
            return
        if self.process is not None and self.process.state() != QProcess.ProcessState.NotRunning:
            self.log_line("已有脚本正在执行")
            return

        self.log.clear()
        self.log_line(f"-> 正在执行: {cmd}")
        self.process = QProcess(self)
        self.process.setWorkingDirectory(script_dir)
        self.process.readyReadStandardOutput.connect(self._read_stdout)
        self.process.readyReadStandardError.connect(self._read_stderr)
        self.process.finished.connect(self._finished)
        self.process.start("python3", ["-"] + parts[1:])
        with open(py_path, "rb") as f:
            self.process.write(f.read())
        self.process.closeWriteChannel()

    def _read_stdout(self):
        data = bytes(self.process.readAllStandardOutput()).decode("utf-8", "replace")
        for line in data.splitlines():
            self.log_line(line)

    def _read_stderr(self):
        data = bytes(self.process.readAllStandardError()).decode("utf-8", "replace")
        for line in data.splitlines():
            self.log_line(line)

    def _finished(self, exit_code, _status):
        self.log_line("=== 执行完成 ===" if exit_code == 0 else "=== 执行失败 ===")


def create_page(on_home):
    return PyexecPage()

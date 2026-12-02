#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""环境变量查看/编辑（macOS）：JDK、JAVA_HOME、各修改位置现状。"""
import os
import subprocess

from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QTableWidget, QTableWidgetItem,
    QAbstractItemView, QHeaderView, QHBoxLayout, QVBoxLayout,
    QPlainTextEdit, QDialog, QDialogButtonBox, QInputDialog, QMessageBox,
)

TOOL_META = {"name": "环境变量", "group": "运维", "mac_only": True}


def _run(cmd, args):
    try:
        r = subprocess.run([cmd] + args, capture_output=True, text=True, timeout=15)
        return r.stdout + r.stderr
    except Exception as e:
        return f"（执行失败：{e}）"


def java_version_line():
    out = _run("java", ["-version"])
    for line in out.splitlines():
        if "version" in line.lower():
            return line.strip()
    first = out.strip().splitlines()
    return first[0].strip() if first else "（未找到 java）"


def grep_java_home(path):
    try:
        with open(path, encoding="utf-8") as f:
            content = f.read()
    except OSError:
        return None
    hits = []
    for line in content.splitlines():
        s = line.strip()
        if "JAVA_HOME" in s and not s.startswith("#"):
            hits.append(s)
    return hits


def launchctl_java_home():
    value = _run("launchctl", ["getenv", "JAVA_HOME"]).strip()
    return value or "（未设置）"


def jdk_dirs():
    root = "/Library/Java/JavaVirtualMachines"
    if not os.path.isdir(root):
        return []
    names = [n for n in os.listdir(root) if n.endswith(".jdk")]
    names.sort()
    return names


def env_info():
    home = os.environ.get("HOME", "")
    confs = [
        ("~/.zshrc", f"{home}/.zshrc", "每个新终端（zsh 交互）"),
        ("~/.zprofile", f"{home}/.zprofile", "登录 shell 启动（zsh）"),
        ("~/.bash_profile", f"{home}/.bash_profile", "bash 登录 shell"),
        ("~/.profile", f"{home}/.profile", "通用登录 shell"),
        ("/etc/zshenv", "/etc/zshenv", "系统级（所有用户）"),
        ("/etc/profile", "/etc/profile", "系统级（所有用户）"),
    ]
    locations = []
    for name, path, scope in confs:
        hits = grep_java_home(path)
        if hits is None:
            current, editable = "文件不存在", False
        elif not hits:
            current, editable = "未设置", True
        else:
            current, editable = "\n".join(hits), True
        locations.append({
            "name": name, "scope": scope, "current": current,
            "editable": editable, "kind": "file", "path": path,
        })
    locations.append({
        "name": "launchctl setenv JAVA_HOME",
        "scope": "GUI 应用生效（Finder 启动）",
        "current": launchctl_java_home(),
        "editable": True, "kind": "launchctl", "path": "",
    })
    jdks = jdk_dirs()
    locations.append({
        "name": "/Library/Java/JavaVirtualMachines/",
        "scope": "JDK 安装位置",
        "current": "、".join(jdks) if jdks else "无 .jdk",
        "editable": False, "kind": "none", "path": "",
    })
    return {
        "java_version": java_version_line(),
        "java_home": os.environ.get("JAVA_HOME", ""),
        "locations": locations,
    }


class EnvPage(QWidget):
    def __init__(self):
        super().__init__()
        self.locations = []

        self.head = QLabel()
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.reload)
        top = QHBoxLayout()
        top.addWidget(self.head, 1)
        top.addWidget(refresh)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["在哪改", "作用范围", "当前设置", ""])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)

        tip = QLabel("说明：修改 shell 配置文件只影响新开的终端；launchctl 值影响 GUI 应用（需重新登录后对全部 GUI 生效）。")
        tip.setStyleSheet("color:#888;")

        root = QVBoxLayout(self)
        root.addLayout(top)
        root.addWidget(self.table, 1)
        root.addWidget(tip)
        self.reload()

    def reload(self):
        info = env_info()
        self.head.setText(
            "当前生效 JDK：" + info["java_version"]
            + "　　JAVA_HOME：" + (info["java_home"] or "未设置"))
        self.locations = info["locations"]
        self.table.setRowCount(len(self.locations))
        for row, loc in enumerate(self.locations):
            self.table.setItem(row, 0, QTableWidgetItem(loc["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(loc["scope"]))
            self.table.setItem(row, 2, QTableWidgetItem(loc["current"]))
            if loc["editable"]:
                btn = QPushButton("编辑")
                btn.clicked.connect(lambda _checked=False, l=loc: self.edit(l))
                self.table.setCellWidget(row, 3, btn)

    def edit(self, loc):
        if loc["kind"] == "file":
            try:
                with open(loc["path"], encoding="utf-8") as f:
                    content = f.read()
            except OSError:
                content = ""
            dialog = QDialog(self)
            dialog.setWindowTitle("编辑 " + loc["name"])
            dialog.resize(900, 620)
            edit_area = QPlainTextEdit()
            edit_area.setPlainText(content)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Cancel | QDialogButtonBox.StandardButton.Save)
            buttons.rejected.connect(dialog.reject)
            buttons.accepted.connect(dialog.accept)
            layout = QVBoxLayout(dialog)
            layout.addWidget(edit_area, 1)
            layout.addWidget(buttons)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return
            try:
                with open(loc["path"], "w", encoding="utf-8") as f:
                    f.write(edit_area.toPlainText())
            except OSError as e:
                QMessageBox.warning(self, "保存失败", str(e))
            self.reload()
        elif loc["kind"] == "launchctl":
            current = "" if loc["current"] == "（未设置）" else loc["current"]
            value, ok = QInputDialog.getText(
                self, "launchctl JAVA_HOME", "新的 JAVA_HOME 值（留空 = 清除）：", text=current)
            if not ok:
                return
            args = ["unsetenv", "JAVA_HOME"] if not value.strip() else ["setenv", "JAVA_HOME", value.strip()]
            r = subprocess.run(["launchctl"] + args, capture_output=True, text=True)
            if r.returncode != 0:
                QMessageBox.warning(self, "设置失败", r.stderr or r.stdout)
            self.reload()


def create_page(on_home):
    return EnvPage()

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FlyKit（PySide6）—— 主入口：本地 Qt 工具库

首页只负责展示 tools/ 目录下 tool_*.py 插件提供的功能按钮。
插件协议（参考 word_breeze/src/web_main.py 的 TOOL_META 机制，PySide 版）：
  TOOL_META = {"name": 首页按钮文字,
               "group": 分组（"跟读"/"字幕"/"办公"，缺省办公）,
               "mac_only": True/False（缺省 False；True=依赖 macOS 专有能力，
                          首页卡片标题尾部追加  标识）}
  def create_page(on_home) -> QWidget   # on_home：无参可调用，调用即返回首页

新增功能：在 tools/ 下新增 tool_xxx.py 实现上述协议即可，首页对应分区自动出现按钮。
用法：python3 flykit.py
"""
import html
import importlib.util
import json
import os
import shutil
import subprocess
import sys

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
    QGridLayout, QStackedWidget, QMessageBox,
    QDialog, QDialogButtonBox, QListWidget, QSplitter, QTextBrowser,
)

# 首页卡片样式：对齐 word_breeze web_main.py 的 tool-btn（边框/圆角/浅灰渐变/hover）
CARD_QSS = """
QPushButton#toolCard {
    text-align: left;
    padding: 0 14px;
    border: 1px solid #c8c8c8;
    border-radius: 6px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                                stop:0 #f8f8f8, stop:1 #e8e8e8);
}
QPushButton#toolCard:hover { border-color: #999; background: #ffffff; }
QPushButton#toolCard:pressed { background: #e3e3e3; }
"""

CARD_COLUMNS = 4   # 每行卡片数（web 版为 auto-fill minmax(200px)，960 宽窗口约 4 列）

# 首页分区（按顺序展示）：(分区标题, TOOL_META["group"] 的值)；未标 group 的插件归入最后一区
GROUPS = [("影子跟读 Shadowing", "跟读"), ("部署运维 Setup & Ops", "运维"), ("字幕工坊 Subtitles", "字幕"), ("效率工场 Productivity", "办公"), ("实验验证 Experimental", "测试")]
DEFAULT_GROUP = "办公"


class _ToolCard(QPushButton):
    """功能卡片；mac_only 时标题尾部加一个 （系统 Apple logo，简洁好看）。"""

    def __init__(self, name, stack_index, on_show, mac_only=False):
        super().__init__(name + ("  " if mac_only else ""))
        self.setObjectName("toolCard")
        self.setMinimumHeight(56)
        f = self.font(); f.setPointSize(17); f.setWeight(QFont.Weight.Medium)
        self.setFont(f)
        # stack 第 0 页是首页，插件页从 1 开始
        self.clicked.connect(lambda _checked=False, idx=stack_index: on_show(idx))


def make_card(name, stack_index, on_show, mac_only=False):
    """标题卡片：点击跳到 stack 中对应插件页；mac_only 卡片标题尾部带 。"""
    return _ToolCard(name, stack_index, on_show, mac_only)


def tool_dir():
    """插件目录：源码态在脚本同目录 tools；PyInstaller 打包后在 _MEIPASS/tools。"""
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "tools")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools")


def licenses_dir():
    """第三方许可证目录：源码态 licenses/；打包后在 _MEIPASS/licenses。"""
    if getattr(sys, "frozen", False):
        return os.path.join(sys._MEIPASS, "licenses")
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "licenses")


# 外部命令行依赖（均不随包分发，用户 brew install；brew 路径优先，回退 PATH）
# (显示名, 二进制列表, brew 包名, 用途)
DEP_GROUPS = [
    ("ffmpeg",     ["ffmpeg", "ffprobe"],                "ffmpeg",     "MKV 转苹果格式"),
    ("mkvtoolnix", ["mkvmerge", "mkvextract", "mkvinfo"], "mkvtoolnix", "MKV 分析、字幕抽轨"),
]


def _find_bin(name):
    for cand in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return shutil.which(name)


def check_dependencies():
    """检测全部外部依赖，返回 [(显示名, brew包, 用途, [(二进制, 路径|None, 版本)], 是否齐全)]。"""
    groups = []
    for title, binaries, pkg, usage in DEP_GROUPS:
        rows, ok = [], True
        for name in binaries:
            p = _find_bin(name)
            if not p:
                ok = False
                rows.append((name, None, ""))
                continue
            try:
                r = subprocess.run([p, "-version"], capture_output=True, text=True, timeout=10)
                ver = (r.stdout.splitlines() or [""])[0]
            except Exception:
                ver = ""
            rows.append((name, p, ver))
        groups.append((title, pkg, usage, rows, ok))
    return groups


# 动态加载单个插件（仿 web_main.py：元信息校验 + 异常捕获，坏插件跳过不影响其他）
def load_single_tool(file_path):
    filename = os.path.basename(file_path)
    try:
        spec = importlib.util.spec_from_file_location("tool_mod_" + filename[:-3], file_path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        if not hasattr(mod, "TOOL_META"):
            print(f"⚠️ 跳过无效插件：{filename}，缺少 TOOL_META")
            return None
        if not hasattr(mod, "create_page"):
            print(f"⚠️ 跳过无效插件：{filename}，缺少 create_page 页面函数")
            return None
        if mod.TOOL_META.get("hidden"):
            return None  # 已并入其他控制台页的子页面，不单独出现在首页

        print(f"✅ 插件加载成功：{filename} | {mod.TOOL_META.get('name', '(未命名)')}")
        return mod
    except Exception as e:
        print(f"❌ 加载插件 {filename} 发生异常：{e}")
        return None


def load_tools():
    """扫描 tools/tool_*.py，按文件名升序加载。"""
    directory = tool_dir()
    if not os.path.isdir(directory):
        print(f"⚠️ 插件目录不存在：{directory}")
        return []
    names = sorted(f for f in os.listdir(directory)
                   if f.startswith("tool_") and f.endswith(".py"))
    mods = []
    for name in names:
        mod = load_single_tool(os.path.join(directory, name))
        if mod is not None:
            mods.append(mod)
    return mods


class AboutDialog(QDialog):
    """关于对话框：第三方组件列表 + 许可证全文（履行 LGPL/MIT/PSF 署名义务）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("关于 FlyKit")
        self.resize(860, 600)
        v = QVBoxLayout(self)

        title = QLabel("FlyKit")
        f = title.font(); f.setPointSize(20); f.setBold(True); title.setFont(f)
        v.addWidget(title)
        v.addWidget(QLabel(
            "本地工具与实验平台。本产品以独立进程 / 动态链接方式使用下列开源软件，"
            "其版权归各自权利人所有；可依对应许可证条款获取源码或替换相关库。"))

        self.list = QListWidget()
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        sp = QSplitter()
        sp.addWidget(self.list)
        sp.addWidget(self.view)
        sp.setStretchFactor(0, 1)
        sp.setStretchFactor(1, 3)
        v.addWidget(sp, 1)

        with open(os.path.join(licenses_dir(), "third_party.json"), encoding="utf-8") as f:
            self.items = json.load(f)
        for it in self.items:
            self.list.addItem(f"{it['name']} {it['version']}（{it['license']}）")
        self.list.currentRowChanged.connect(self._show)
        self.list.setCurrentRow(0)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        btns.rejected.connect(self.reject)
        v.addWidget(btns)

    def _show(self, row):
        if row < 0:
            return
        it = self.items[row]
        try:
            with open(os.path.join(licenses_dir(), it["file"]), encoding="utf-8") as f:
                body = f.read()
        except OSError as e:
            body = f"（许可证文件缺失：{e}）"
        self.view.setHtml(
            f"<b>{html.escape(it['name'])} {html.escape(it['version'])}</b>"
            f" — {html.escape(it['license'])}<br>"
            f"上游：<a href='{it['url']}'>{it['url']}</a><br><br>"
            f"{html.escape(it.get('note', ''))}<hr>"
            f"<pre style='white-space:pre-wrap;font-size:14px'>{html.escape(body)}</pre>")


class HomePage(QWidget):
    """首页：标题 + 分区（英语区/小工具区），每区一个卡片网格。"""

    def __init__(self, mods, on_show, on_about, on_env):
        super().__init__()
        # 按 group 归类，保留 mods 原顺序（与 stack 页码一一对应）
        grouped = {key: [] for _title, key in GROUPS}
        for i, mod in enumerate(mods):
            key = mod.TOOL_META.get("group", DEFAULT_GROUP)
            grouped.setdefault(key, []).append((i + 1, mod))  # stack 页码从 1 开始

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        for section_title, key in GROUPS:
            items = grouped.get(key) or []
            if not items:
                continue
            header = QLabel(section_title)
            hf = header.font(); hf.setPointSize(19); hf.setBold(True)
            header.setFont(hf)
            header.setStyleSheet("color:#555555")
            root.addWidget(header)
            root.addSpacing(8)
            grid = QGridLayout()
            grid.setSpacing(10)
            for row, (page_idx, mod) in enumerate(items):
                card_name = mod.TOOL_META.get("name", "(未命名)")
                card = make_card(card_name, page_idx, on_show,
                                 mac_only=bool(mod.TOOL_META.get("mac_only")))
                grid.addWidget(card, row // CARD_COLUMNS, row % CARD_COLUMNS)
            for c in range(CARD_COLUMNS):
                grid.setColumnStretch(c, 1)
            root.addLayout(grid)
            root.addSpacing(18)
        root.addStretch(1)
        foot = QHBoxLayout()
        foot.addStretch(1)
        btn_env = QPushButton("检测运行环境")
        btn_env.setFlat(True)
        btn_env.setStyleSheet("color:#888; font-size:14px;")
        btn_env.clicked.connect(on_env)
        foot.addWidget(btn_env)
        btn_about = QPushButton("关于 FlyKit · 开源许可")
        btn_about.setFlat(True)
        btn_about.setStyleSheet("color:#888; font-size:14px;")
        btn_about.clicked.connect(on_about)
        foot.addWidget(btn_about)
        root.addLayout(foot)


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("FlyKit")
        self.resize(1280, 760)
        self._service_page = None

        self.stack = QStackedWidget()
        mods = load_tools()
        self.stack.addWidget(HomePage(mods, self.stack.setCurrentIndex, self.show_about,
                                      self.show_env_check))
        for mod in mods:
            page = self._wrap_with_back_bar(mod.create_page(self.go_home))
            self.stack.addWidget(page)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.stack)

    def _wrap_with_back_bar(self, page):
        """给插件页顶部加一个「← 返回首页」按钮条。"""
        bar = QHBoxLayout()
        btn = QPushButton("← 返回首页")
        btn.clicked.connect(self.go_home)
        btn.setFixedHeight(32)
        bar.addWidget(btn)
        bar.addStretch(1)
        bar_widget = QWidget()
        bar_widget.setLayout(bar)

        wrapper = QWidget()
        vl = QVBoxLayout(wrapper)
        vl.setContentsMargins(12, 8, 12, 0)
        vl.setSpacing(8)
        vl.addWidget(bar_widget)
        vl.addWidget(page, 1)
        return wrapper

    def closeEvent(self, event):
        # 红点关闭 = 隐藏到 Dock（服务继续跑）；真正退出（Cmd+Q / Dock 右键）走 aboutToQuit
        event.ignore()
        self.hide()

    def stop_service(self):
        if self._service_page is not None:
            self._service_page.stop()

    def go_home(self):
        self.stack.setCurrentIndex(0)

    def show_about(self):
        AboutDialog(self).exec()

    def show_env_check(self):
        """首页「检测运行环境」按钮：分组展示外部依赖检测结果 + 安装帮助。"""
        groups = check_dependencies()
        missing = [pkg for _t, pkg, _u, _r, ok in groups if not ok]

        parts = []
        for title, _pkg, usage, rows, ok in groups:
            mark = (f"<span style='color:#3d9a50'>✓</span>" if ok
                    else f"<span style='color:#e5484d'>✗</span>")
            parts.append(f"<p>{mark} <b>{html.escape(title)}</b>"
                         f"<span style='color:#888'>（{html.escape(usage)}）</span></p><ul>")
            for name, path, ver in rows:
                if path:
                    parts.append(f"<li><b>{name}</b>：{html.escape(path)}<br>"
                                 f"<span style='color:#888'>{html.escape(ver)}</span></li>")
                else:
                    parts.append(f"<li><b>{name}</b>："
                                 f"<span style='color:#e5484d'>未找到</span></li>")
            parts.append("</ul>")

        box = QMessageBox(self)
        box.setWindowTitle("运行环境检测")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.addButton(QMessageBox.StandardButton.Close)
        if missing:
            cmd = "brew install " + " ".join(missing)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setText("<p><b>缺少外部依赖，对应功能不可用。</b></p>" + "".join(parts)
                        + f"<p>安装命令（安装后重新打开本工具即可）：<br><code>{cmd}</code></p>")
            btn_copy = box.addButton("复制安装命令", QMessageBox.ButtonRole.ActionRole)
            box.exec()
            if box.clickedButton() is btn_copy:
                QApplication.clipboard().setText(cmd)
        else:
            box.setIcon(QMessageBox.Icon.Information)
            box.setText("<p><b>全部外部依赖已就绪。</b></p>" + "".join(parts))
            box.exec()


def main():
    app = QApplication(sys.argv)
    app.setFont(QFont("PingFang SC", 14))
    app.setStyleSheet(CARD_QSS)
    win = MainWindow()
    win.show()

    # 真正退出时停掉翻译服务
    app.aboutToQuit.connect(win.stop_service)

    # macOS：隐藏到 Dock 后，点 Dock 图标重新唤起窗口
    class DockFilter(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() == QEvent.Type.ApplicationActivated:
                win.show()
                win.raise_()
                win.activateWindow()
            return False
    app.installEventFilter(DockFilter(app))

    sys.exit(app.exec())


if __name__ == "__main__":
    main()

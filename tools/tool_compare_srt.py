# -*- coding: utf-8 -*-
"""
插件：字幕对比（仅 SRT）

选文件夹 → 按文件名前缀分组 → 选一组（≥2 份 SRT）→
按时间轴并排展示每个字幕块，时间点左右对照差异。

插件协议：TOOL_META + create_page(on_home)
"""
import os
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QColor, QTextCursor
from PySide6.QtWidgets import (
    QWidget, QLabel, QLineEdit, QPushButton, QFileDialog,
    QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QSplitter, QTextEdit, QComboBox,
)

TOOL_META = {"name": "字幕差异对比", "group": "字幕"}


# ---------------------------------------------------------------- SRT 解析

def t_to_ms(ts):
    """00:00:49,860 → 毫秒"""
    h, m, s = ts.split(":")
    s, ms = s.split(",")
    return int(h) * 3_600_000 + int(m) * 60_000 + int(s) * 1_000 + int(ms)


def ms_to_t(ms):
    """毫秒 → 人类可读时间"""
    ms = max(0, ms)
    h = ms // 3_600_000
    ms -= h * 3_600_000
    m = ms // 60_000
    ms -= m * 60_000
    s = ms // 1000
    return f"{h:02d}:{m:02d}:{s:02d}"


def parse_srt(path):
    """返回 [(start_ms, end_ms, text), ...]"""
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    text = raw.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    blocks = re.split(r"\n\s*\n", text.strip())
    out = []
    for b in blocks:
        lines = b.split("\n")
        time_line = next((l for l in lines if "-->" in l), None)
        if not time_line:
            continue
        t1, t2 = time_line.split("-->")
        out.append((t_to_ms(t1.strip()), t_to_ms(t2.strip()),
                     "\n".join(lines[lines.index(time_line) + 1:]).strip()))
    return out


def normalize(s):
    """归一化：小写、去标点、压缩空格"""
    s = s.lower()
    for p in '.,!?;:()[]{}"\'…—～，。！？、；：""''（）《》':
        s = s.replace(p, " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def group_by_prefix(folder):
    """扫描 .srt，按前缀分组，前缀=去 .srt 再去末尾 _数字"""
    groups = {}
    for name in sorted(os.listdir(folder)):
        if not name.lower().endswith(".srt"):
            continue
        stem = re.sub(r"\.srt$", "", name, flags=re.IGNORECASE)
        prefix = re.sub(r"_\d+$", "", stem)
        groups.setdefault(prefix, []).append(os.path.join(folder, name))
    return {k: v for k, v in groups.items() if len(v) >= 2}


# ---------------------------------------------------------------- GUI

class ComparePage(QWidget):

    def __init__(self, on_home):
        super().__init__()
        self.folder = ""
        self.groups = {}
        self._left = []   # (start, end, text)
        self._right = []
        self._left_file = ""
        self._right_file = ""

        self.folder_edit = QLineEdit(); self.folder_edit.setReadOnly(True)
        btn_folder = QPushButton("选择文件夹…"); btn_folder.clicked.connect(self.pick_folder)

        row = QHBoxLayout()
        row.addWidget(QLabel("文件夹："))
        row.addWidget(self.folder_edit, 1)
        row.addWidget(btn_folder)

        # 下拉选组 + 下拉选两边文件
        self.group_combo = QComboBox(); self.group_combo.currentIndexChanged.connect(self._on_group_change)
        self.left_combo = QComboBox(); self.left_combo.currentIndexChanged.connect(lambda i: self._rebuild_pair())
        self.right_combo = QComboBox(); self.right_combo.currentIndexChanged.connect(lambda i: self._rebuild_pair())

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("字幕组:")); row2.addWidget(self.group_combo, 1)
        row2.addWidget(QLabel("  左:")); row2.addWidget(self.left_combo, 1)
        row2.addWidget(QLabel("  右:")); row2.addWidget(self.right_combo, 1)

        # 左右两个滚动视图
        self.left_view = QTextEdit(); self.left_view.setReadOnly(True)
        self.right_view = QTextEdit(); self.right_view.setReadOnly(True)
        mono = QFont("Menlo", 15)
        self.left_view.setFont(mono)
        self.right_view.setFont(mono)

        splitter = QSplitter(Qt.Horizontal)
        splitter.addWidget(self.left_view)
        splitter.addWidget(self.right_view)
        splitter.setSizes([500, 500])

        self.status = QLabel("选择文件夹开始对比")

        root = QVBoxLayout(self)
        root.addLayout(row)
        root.addLayout(row2)
        root.addWidget(splitter, 1)
        root.addWidget(self.status)

    # -- 选择 -------------------------------------------------------

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择包含多个 SRT 的文件夹", "")
        if not path:
            return
        self.folder = path
        self.folder_edit.setText(path)
        self.groups = group_by_prefix(path)

        self.group_combo.blockSignals(True)
        self.group_combo.clear()
        self.group_combo.blockSignals(False)

        if not self.groups:
            self.status.setText("未找到≥2个相同前缀的 SRT")
            return

        self.group_combo.addItems(sorted(self.groups.keys()))
        self._on_group_change()

    def _on_group_change(self):
        prefix = self.group_combo.currentText()
        if not prefix:
            return
        files = self.groups[prefix]

        self.left_combo.blockSignals(True)
        self.right_combo.blockSignals(True)
        self.left_combo.clear()
        self.right_combo.clear()
        self.left_combo.addItems([os.path.basename(f) for f in files])
        self.right_combo.addItems([os.path.basename(f) for f in files])
        self.right_combo.setCurrentIndex(min(1, len(files) - 1))
        self.left_combo.blockSignals(False)
        self.right_combo.blockSignals(False)

        self._rebuild_pair()

    # -- 渲染 -------------------------------------------------------

    def _rebuild_pair(self):
        prefix = self.group_combo.currentText()
        if not prefix:
            return
        files = self.groups[prefix]
        li = self.left_combo.currentIndex()
        ri = self.right_combo.currentIndex()
        if li < 0 or ri < 0 or li >= len(files) or ri >= len(files):
            return
        if li == ri:
            self.status.setText("提示：左右选的是同一个文件")

        self._left_file = files[li]
        self._right_file = files[ri]
        self._left = parse_srt(files[li])
        self._right = parse_srt(files[ri])

        self._render()

    def _render(self):
        # 构建时间轴上所有"关键时间点"，合并成统一刻度
        # 简化：把两边所有块的 start 时间汇总排序，去重
        all_times = sorted({s for s, _, _ in self._left} | {s for s, _, _ in self._right})

        left_html = self._render_side(self._left, self._right)
        right_html = self._render_side(self._right, self._left)

        self.left_view.setHtml(left_html)
        self.right_view.setHtml(right_html)

        same_cnt, diff_cnt, missing_left, missing_right = self._quick_stats()
        self.status.setText(
            f"左：{os.path.basename(self._left_file)} ({len(self._left)}块)   "
            f"右：{os.path.basename(self._right_file)} ({len(self._right)}块)   |   "
            f"翻译相同：{same_cnt}   翻译不同：{diff_cnt}   |   "
            f"仅左侧有：{missing_left}   仅右侧有：{missing_right}"
        )

    def _quick_stats(self):
        """
        粗配：按每个左块的 start 时间，找右块里 start 最接近的，
        允许 ±800ms 误差，做一致性对比。用于底部状态栏。
        """
        if not self._left or not self._right:
            return 0, 0, 0, 0
        same = diff = miss_l = miss_r = 0

        right_starts = [(s, i) for i, (s, _, _) in enumerate(self._right)]
        right_starts.sort()

        used_r = set()
        for s2, e2, t2 in self._left:
            best = None; best_d = 1_000_000; best_i = None
            for s, idx in right_starts:
                if idx in used_r:
                    continue
                d = abs(s - s2)
                if d < best_d and d < 1500:
                    best_d = d; best = idx; best_i = idx
                elif s > s2 + 1500:
                    break
            if best is None:
                miss_l += 1
            else:
                used_r.add(best)
                t3 = self._right[best][2]
                if normalize(t2) == normalize(t3):
                    same += 1
                else:
                    diff += 1

        miss_r = len(self._right) - len(used_r)
        return same, diff, miss_l, miss_r

    def _render_side(self, side_blocks, other_blocks):
        """
        渲染单侧的 HTML：
          - 同行表示时间有重叠/接近的块
          - 翻译差异用颜色标记（相同灰、不同蓝、缺失红）
        """
        # 用"重叠配对"构造行
        # 简化方案：用左遍历 + 右 start 索引做区间重叠匹配
        other_by_start = sorted(enumerate(other_blocks), key=lambda x: x[1][0])

        rows = []
        used_other = set()
        i = 0

        while i < len(side_blocks):
            s, e, text = side_blocks[i]

            # 找 other 侧所有时间重叠的块
            overlaps = []
            for idx, (os_, oe, ot) in other_by_start:
                if os_ > e + 500:
                    break
                if oe < s - 500:
                    continue
                if idx not in used_other and not (e < os_ or oe < s):
                    overlaps.append((idx, ot))

            other_text = None
            if overlaps:
                # 取 start 最近的那个
                overlaps.sort(key=lambda x: abs(x[0] - s))
                best_idx, best_text = overlaps[0]
                used_other.add(best_idx)
                other_text = best_text

            # 颜色
            if other_text is None:
                row_class = "missing"
            elif normalize(text) == normalize(other_text):
                row_class = "same"
            else:
                row_class = "diff"

            rows.append((s, e, text, other_text, row_class))
            i += 1

        return self._rows_to_html(rows)

    def _rows_to_html(self, rows):
        parts = []
        for s, e, text, other_text, cls in rows:
            # 多行换行转 <br>
            safe = text.replace("&", "&amp;").replace("<", "&lt;").replace("\n", "<br>")
            # 时间
            t_str = f"{ms_to_t(s)} – {ms_to_t(e)}"
            parts.append(f"""
            <div class="row {cls}">
              <div class="time">{t_str}</div>
              <div class="sub">{safe}</div>
            </div>""")

        return f"""
        <style>
          * {{ font-family: Menlo, Monaco, monospace; }}
          .row {{ border-top: 1px solid #eee; padding: 6px 8px; }}
          .row.same .sub {{ color: #888; }}
          .row.diff  {{ background: #fff8e6; }}
          .row.diff .sub {{ color: #2c3e8c; font-weight: 600; }}
          .row.missing {{ background: #fff0f0; }}
          .row.missing .sub {{ color: #b00020; font-style: italic; }}
          .time {{ color: #999; font-size: 13px; white-space: nowrap; margin-bottom: 2px; }}
          .sub {{ font-size: 15px; line-height: 1.5; }}
        </style>
        {"".join(parts)}
        """


def create_page(on_home):
    return ComparePage(on_home)

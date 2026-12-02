# -*- coding: utf-8 -*-
"""
插件：字幕去中文

按"行"为单位处理字幕文件：一行里只要含中文字符，整行删掉。
  - 一个字幕块删完所有含中文的行后，还有英文行 → 保留块
  - 一个字幕块删完后剩 0 行 → 整个块删除
  - 纯英文字幕块 → 原样保留
  - 整个字幕文件删完剩 0 块 → 直接删文件

支持 .srt / .ass / .ssa。
插件协议：TOOL_META + create_page(on_home)
"""
import os
import re

# pysubs2：ASS/SSA 处理，顶层 import 确保 PyInstaller 能扫到
try:
    import pysubs2
    _PYSUBS2_OK = True
except ImportError:
    pysubs2 = None
    _PYSUBS2_OK = False

from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QLabel, QLineEdit, QPushButton, QFileDialog,
    QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QMessageBox, QProgressBar,
)

TOOL_META = {"name": "双语转纯英", "group": "字幕"}

# 中文字符（含扩展 A/B）
_CN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


# ---------------------------------------------------------------- 行级判断

def _lines_without_cn(text: str) -> str:
    """
    按"\n"把 text 拆成行，含中文字符的行整行丢掉，
    剩下的行原样拼回去。返回空串表示所有行都是中文。
    """
    keep = [ln for ln in text.split("\n") if not _CN_RE.search(ln)]
    return "\n".join(keep).strip()


# ---------------------------------------------------------------- SRT 处理

def _split_srt_blocks(text: str):
    """把 SRT 按空行切块，返回 [(time_line, sub_text), ...]。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_blocks = re.split(r"\n\s*\n", text.strip())
    blocks = []
    for raw in raw_blocks:
        lines = raw.split("\n")
        time_idx = None
        for i, ln in enumerate(lines):
            if "-->" in ln:
                time_idx = i
                break
        if time_idx is None:
            continue
        time_line = lines[time_idx]
        sub_text = "\n".join(lines[time_idx + 1:])
        blocks.append((time_line, sub_text))
    return blocks


def _process_srt(content: str):
    blocks = _split_srt_blocks(content)
    orig = len(blocks)
    kept = []
    deleted = 0

    for time_line, sub_text in blocks:
        new_text = _lines_without_cn(sub_text)
        if new_text:
            kept.append((time_line, new_text))
        else:
            deleted += 1

    remaining = len(kept)

    if remaining == 0:
        return "", deleted, remaining, orig, True

    out_lines = []
    for i, (time_line, sub_text) in enumerate(kept, 1):
        out_lines.append(str(i))
        out_lines.append(time_line)
        out_lines.append(sub_text)
        out_lines.append("")
    return "\n".join(out_lines), deleted, remaining, orig, False


# ---------------------------------------------------------------- ASS/SSA 处理（用 pysubs2）

def _process_ass(content: str):
    subs = pysubs2.SSAFile.from_string(content)
    orig = len(subs.events)
    kept = []
    deleted = 0

    for ev in subs.events:
        new_text = _lines_without_cn(ev.plaintext)
        if new_text:
            # 用 plaintext 拿到剥好的纯文本，写回 ASS Dialogue 的 Text 字段
            ev.plaintext = new_text
            kept.append(ev)
        else:
            deleted += 1

    remaining = len(kept)
    subs.events = kept

    if remaining == 0:
        return "", deleted, remaining, orig, True

    return subs.to_string(), deleted, remaining, orig, False


# ---------------------------------------------------------------- 识别与调度

def _read_text(path: str):
    with open(path, "rb") as f:
        raw = f.read()
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def collect_subtitle_files(target_path):
    if os.path.isfile(target_path):
        return [target_path] if target_path.lower().endswith((".srt", ".ass", ".ssa")) else []
    result = []
    for root, _dirs, files in os.walk(target_path):
        for f in files:
            if f.lower().endswith((".srt", ".ass", ".ssa")):
                result.append(os.path.join(root, f))
    return sorted(result)


def analyze_one(path: str):
    ext = os.path.splitext(path)[1].lower()
    content = _read_text(path)

    if ext == ".srt":
        out_content, deleted, remaining, orig, should_delete = _process_srt(content)
    elif ext in (".ass", ".ssa"):
        out_content, deleted, remaining, orig, should_delete = _process_ass(content)
    else:
        raise RuntimeError(f"不支持的格式：{ext}")

    return {
        "path": path,
        "ext": ext,
        "orig": orig,
        "deleted": deleted,
        "remaining": remaining,
        "should_delete": should_delete,
        "out_content": out_content,
    }


# ---------------------------------------------------------------- GUI

class RemoveCNPage(QWidget):

    def __init__(self, on_home):
        super().__init__()
        self.target_type = ""
        self.target_path = ""
        self._plan = []

        self.file_edit = QLineEdit(); self.file_edit.setReadOnly(True)
        self.folder_edit = QLineEdit(); self.folder_edit.setReadOnly(True)

        btn_file = QPushButton("选择字幕文件…"); btn_file.clicked.connect(self.pick_file)
        btn_folder = QPushButton("选择文件夹…"); btn_folder.clicked.connect(self.pick_folder)

        row_file = QHBoxLayout()
        row_file.addWidget(QLabel("字幕文件："))
        row_file.addWidget(self.file_edit, 1)
        row_file.addWidget(btn_file)

        row_folder = QHBoxLayout()
        row_folder.addWidget(QLabel("  或文件夹："))
        row_folder.addWidget(self.folder_edit, 1)
        row_folder.addWidget(btn_folder)

        self.btn_analyze = QPushButton("① 分析预览")
        self.btn_analyze.clicked.connect(self.do_analyze)
        self.btn_execute = QPushButton("② 执行（写文件 / 删纯中文文件）")
        self.btn_execute.clicked.connect(self.do_execute)
        self.btn_execute.setEnabled(False)

        self.status_label = QLabel("选择字幕文件或文件夹")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1); self.progress.setValue(0)
        self.progress.setMaximumWidth(200)

        bar = QHBoxLayout()
        bar.addWidget(self.btn_analyze)
        bar.addWidget(self.btn_execute)
        bar.addWidget(self.progress)
        bar.addWidget(self.status_label, 1)

        self.result_list = QListWidget()
        self.result_list.setFont(QFont("Menlo", 14))

        root = QVBoxLayout(self)
        root.addLayout(row_file)
        root.addLayout(row_folder)
        root.addLayout(bar)
        root.addWidget(self.result_list)

    # -- 选择 -------------------------------------------------------

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择字幕文件", "", "字幕 (*.srt *.ass *.ssa)")
        if not path:
            return
        self.target_type = "file"
        self.target_path = path
        self.file_edit.setText(path)
        self.folder_edit.clear()
        self.status_label.setText(f"已选：{os.path.basename(path)}")
        self._reset()

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择包含字幕的文件夹", "")
        if not path:
            return
        self.target_type = "folder"
        self.target_path = path
        self.folder_edit.setText(path)
        self.file_edit.clear()
        subs = collect_subtitle_files(path)
        self.status_label.setText(
            f"已选文件夹：{path}（找到 {len(subs)} 个字幕文件）")
        self._reset()

    def _reset(self):
        self._plan = []
        self.btn_execute.setEnabled(False)
        self.result_list.clear()

    # -- 分析 -------------------------------------------------------

    def do_analyze(self):
        self.result_list.clear()
        self._plan = []

        if not self.target_path:
            QMessageBox.warning(self, "提示", "请先选择字幕文件或文件夹")
            return

        subs = collect_subtitle_files(self.target_path)
        if not subs:
            QMessageBox.warning(self, "提示", "没有找到 .srt / .ass / .ssa 文件")
            return

        self.progress.setRange(0, len(subs))
        self.progress.setValue(0)
        errors = 0

        for i, path in enumerate(subs):
            self.status_label.setText(f"分析中 ({i + 1}/{len(subs)})：{os.path.basename(path)}")
            try:
                plan = analyze_one(path)
                self._plan.append(plan)
                self._add_preview(plan)
            except Exception as e:
                self._add_result(path, f"❌ 分析失败：{e}", is_err=True)
                errors += 1
            self.progress.setValue(i + 1)

        keep = [p for p in self._plan if not p["should_delete"]]
        kill = [p for p in self._plan if p["should_delete"]]
        summary = QListWidgetItem(
            f"📊 汇总：{len(self._plan)} 个文件 → 改写 {len(keep)} 个，删除 {len(kill)} 个纯中文文件"
        )
        f = summary.font(); f.setBold(True); summary.setFont(f)
        summary.setForeground(QColor("#1a7f37"))
        self.result_list.addItem(summary)

        self.btn_execute.setEnabled(True)
        self.status_label.setText(
            f"分析完成：改写 {len(keep)}，删除 {len(kill)}，出错 {errors}")

    def _add_preview(self, plan):
        name = os.path.basename(plan["path"])
        if plan["should_delete"]:
            msg = f"🗑️ 删文件：原 {plan['orig']} 块全是中文行，删完剩 0 行"
            self._add_result(plan["path"], msg, is_warn=True)
        elif plan["deleted"] > 0:
            msg = f"✏️ 改写：原 {plan['orig']} 块 → 删 {plan['deleted']} 块（有中文行），剩 {plan['remaining']} 块 → 输出"
            self._add_result(plan["path"], msg)
        else:
            msg = f"⏭️ 跳过：{plan['orig']} 块全是英文，无需处理"
            self._add_result(plan["path"], msg, is_warn=True)

    def _add_result(self, path, msg, is_err=False, is_warn=False):
        item = QListWidgetItem(f"📄 {os.path.basename(path)}\n  {msg}")
        if is_err:
            item.setForeground(QColor("#b00020"))
        elif is_warn:
            item.setForeground(QColor("#8a6d00"))
        self.result_list.addItem(item)

    # -- 执行 -------------------------------------------------------

    def do_execute(self):
        if not self._plan:
            QMessageBox.warning(self, "提示", "请先点「① 分析预览」")
            return

        if QMessageBox.question(
                self, "确认",
                f"即将处理 {len(self._plan)} 个文件。\n"
                f"• 改写：原地覆盖原文件\n"
                f"• 全中文文件：🗑️ 删除\n\n"
                f"确认执行？",
                QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return

        self.result_list.clear()
        self.progress.setRange(0, len(self._plan))
        self.progress.setValue(0)

        written = 0
        deleted = 0
        skipped = 0
        errors = 0

        for i, plan in enumerate(self._plan):
            self.status_label.setText(f"处理中 ({i + 1}/{len(self._plan)})：{os.path.basename(plan['path'])}")

            try:
                if plan["should_delete"]:
                    os.remove(plan["path"])
                    deleted += 1
                    self._add_result(plan["path"], f"✅ 已删除")
                elif plan["deleted"] == 0:
                    skipped += 1
                    self._add_result(plan["path"], f"⏭️ 跳过（全英文）")
                else:
                    with open(plan["path"], "w", encoding="utf-8", newline="\n") as f:
                        f.write(plan["out_content"])
                    written += 1
                    self._add_result(plan["path"], f"✅ 已原地覆盖")
            except Exception as e:
                errors += 1
                self._add_result(plan["path"], f"❌ 失败：{e}", is_err=True)

            self.progress.setValue(i + 1)

        summary = QListWidgetItem(
            f"汇总：改写 {written} 个，删 {deleted} 个，跳过 {skipped} 个，错误 {errors}")
        f = summary.font(); f.setBold(True); summary.setFont(f)
        color = "#b00020" if errors else "#1a7f37"
        summary.setForeground(QColor(color))
        self.result_list.addItem(summary)

        self.btn_execute.setEnabled(False)
        self.status_label.setText(f"完成：改写 {written}，删 {deleted}，跳过 {skipped}，错误 {errors}")
        self._plan = []


def create_page(on_home):
    return RemoveCNPage(on_home)

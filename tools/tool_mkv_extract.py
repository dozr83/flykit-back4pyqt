# -*- coding: utf-8 -*-
"""
插件：字幕抽轨

选择单个 MKV 文件或文件夹，分离其中的字幕轨道，
保存在同级目录下新建的子目录（auto-gen-subtitles/）。

支持 ASS/SSA → SRT 自动转换，以及按格式筛选轨道。

依赖：mkvtoolnix（`brew install mkvtoolnix`）；ASS→SRT 转换另需 pysubs2（`pip3 install pysubs2`）。

插件协议：
  TOOL_META = {"name": 首页按钮文字, "group": 分区}
  def create_page(on_home) -> QWidget
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkv_common import (
    collect_mkv_files, extract_one_mkv, probe_subtitle_tracks, _PYSUBS2_OK,
)

from PySide6.QtGui import QFont, QColor
from PySide6.QtWidgets import (
    QWidget, QLabel, QLineEdit, QPushButton, QFileDialog,
    QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QMessageBox, QProgressBar, QComboBox,
)

TOOL_META = {"name": "字幕抽轨", "group": "字幕"}

FILTER_OPTIONS = [
    "保留原格式（全部提取）",
    "ASS/SSA 统一转 SRT 导出",
    "只提 SRT 轨（跳过 ASS/SSA）",
    "只提 ASS/SSA 轨（跳过 SRT）",
]


class ExtractPage(QWidget):

    def __init__(self, on_home):
        super().__init__()
        self.target_type = ""
        self.target_path = ""

        # —— 使用说明（依赖提示，文字简短直接写页面）——
        hint = QLabel("依赖：mkvtoolnix（brew install mkvtoolnix）；选择 ASS→SRT 时还需 pysubs2")
        hint.setStyleSheet("color: #666; padding: 4px 0;")

        self.file_edit = QLineEdit(); self.file_edit.setReadOnly(True)
        self.folder_edit = QLineEdit(); self.folder_edit.setReadOnly(True)

        btn_file = QPushButton("选择 MKV 文件…")
        btn_folder = QPushButton("选择文件夹…")
        btn_file.clicked.connect(self.pick_file)
        btn_folder.clicked.connect(self.pick_folder)

        row_file = QHBoxLayout()
        row_file.addWidget(QLabel("MKV 文件："))
        row_file.addWidget(self.file_edit, 1)
        row_file.addWidget(btn_file)

        row_folder = QHBoxLayout()
        row_folder.addWidget(QLabel("  或文件夹："))
        row_folder.addWidget(self.folder_edit, 1)
        row_folder.addWidget(btn_folder)

        # 筛选框
        self.cmb_filter = QComboBox()
        self.cmb_filter.addItems(FILTER_OPTIONS)
        self.cmb_filter.setCurrentIndex(1)   # 默认选中 ASS/SSA 统一转 SRT
        self.cmb_filter.setMaximumWidth(240)

        row_filter = QHBoxLayout()
        row_filter.addWidget(QLabel("导出格式："))
        row_filter.addWidget(self.cmb_filter)
        row_filter.addStretch(1)

        self.btn_extract = QPushButton("开始提取")
        self.btn_extract.clicked.connect(self.do_extract)
        self.status_label = QLabel("选择 MKV 文件或文件夹（字幕将输出到同级 auto-gen-subtitles/）")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1); self.progress.setValue(0)
        self.progress.setMaximumWidth(200)

        bar = QHBoxLayout()
        bar.addWidget(self.btn_extract)
        bar.addWidget(self.progress)
        bar.addWidget(self.status_label, 1)

        self.result_list = QListWidget()
        self.result_list.setFont(QFont("Menlo", 14))

        root = QVBoxLayout(self)
        root.addWidget(hint)
        root.addLayout(row_file)
        root.addLayout(row_folder)
        root.addLayout(row_filter)
        root.addLayout(bar)
        root.addWidget(self.result_list)

    # -- 选择 -------------------------------------------------------

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 MKV 文件", "", "MKV 视频 (*.mkv)")
        if not path:
            return
        self.target_type = "file"
        self.target_path = path
        self.file_edit.setText(path)
        self.folder_edit.clear()
        self.status_label.setText(f"已选：{os.path.basename(path)}")

    def pick_folder(self):
        path = QFileDialog.getExistingDirectory(self, "选择包含 MKV 的文件夹", "")
        if not path:
            return
        self.target_type = "folder"
        self.target_path = path
        self.folder_edit.setText(path)
        self.file_edit.clear()
        mkv_count = len(collect_mkv_files(path))
        self.status_label.setText(f"已选文件夹：{path}（找到 {mkv_count} 个 .mkv）")

    def _resolve_out_dir(self, mkv_path):
        return os.path.join(os.path.dirname(mkv_path), "auto-gen-subtitles")

    # -- 提取 -------------------------------------------------------

    def do_extract(self):
        self.result_list.clear()
        if not self.target_path:
            QMessageBox.warning(self, "提示", "请先选择 MKV 文件或文件夹")
            return

        filter_mode = self.cmb_filter.currentIndex()
        if filter_mode == 1 and not _PYSUBS2_OK:
            QMessageBox.warning(
                self, "缺少依赖",
                "ASS→SRT 转换需要 pysubs2 库\n请在终端执行：pip3 install pysubs2")
            return

        mkvs = collect_mkv_files(self.target_path)
        if not mkvs:
            QMessageBox.warning(self, "提示", "没有找到 .mkv 文件")
            return

        self.btn_extract.setEnabled(False)
        self.progress.setRange(0, len(mkvs))
        self.progress.setValue(0)

        total_extracted = 0
        total_failed = 0

        for i, mkv_path in enumerate(mkvs):
            self.status_label.setText(
                f"处理中 ({i + 1}/{len(mkvs)})：{os.path.basename(mkv_path)}")

            try:
                tracks = probe_subtitle_tracks(mkv_path)
            except Exception as e:
                self._add_result(mkv_path, f"❌ 识别失败：{e}", is_err=True)
                total_failed += 1
                self.progress.setValue(i + 1)
                continue

            if not tracks:
                self._add_result(mkv_path, "⚠️ 未发现字幕轨道，跳过", is_warn=True)
                self.progress.setValue(i + 1)
                continue

            out_dir = self._resolve_out_dir(mkv_path)
            try:
                out_files, skipped = extract_one_mkv(
                    mkv_path, tracks, filter_mode, out_dir)
            except Exception as e:
                self._add_result(mkv_path, f"❌ 提取失败：{e}", is_err=True)
                total_failed += 1
                self.progress.setValue(i + 1)
                continue

            if out_files:
                names = [os.path.basename(p) for p in out_files]
                extra = f"（跳过 {skipped} 条）" if skipped else ""
                self._add_result(mkv_path,
                    f"✅ 提取 {len(out_files)} 条 → {', '.join(names)} {extra}")
                total_extracted += len(out_files)
            else:
                self._add_result(mkv_path,
                    f"⚠️ 所有轨道都被筛选掉了（跳过 {skipped} 条）", is_warn=True)

            self.progress.setValue(i + 1)

        self.btn_extract.setEnabled(True)
        summary = QListWidgetItem(
            f"汇总：{len(mkvs)} 个 MKV，共提取 {total_extracted} 条字幕，失败 {total_failed}")
        f = summary.font(); f.setBold(True); summary.setFont(f)
        color = "#b00020" if total_failed else "#1a7f37"
        summary.setForeground(QColor(color))
        self.result_list.addItem(summary)
        self.status_label.setText(
            f"完成：提取 {total_extracted} 条，失败 {total_failed}")

    # -- 结果展示 ---------------------------------------------------

    def _add_result(self, mkv_path, msg, is_err=False, is_warn=False):
        item = QListWidgetItem(f"📄 {os.path.basename(mkv_path)}\n  {msg}")
        if is_err:
            item.setForeground(QColor("#b00020"))
        elif is_warn:
            item.setForeground(QColor("#8a6d00"))
        self.result_list.addItem(item)


def create_page(on_home):
    return ExtractPage(on_home)

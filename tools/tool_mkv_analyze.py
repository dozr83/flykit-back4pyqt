# -*- coding: utf-8 -*-
"""
插件：MKV 分析

选 MKV 后分三个页签（全部只读）：
  · 轨道信息 —— 概览表（字段 / 原值 / 说明）+ 轨道表（视频/音频/字幕逐轨）
  · 原始字段 —— ffprobe / mkvmerge / mkvinfo 的原样输出，并标明每条命令来源
  · 字幕内容 —— 选中文本字幕轨查看该轨全部字幕

值一律显示工具给出的原值（秒 / 字节 / bit/s / 语言码 / Codec ID），
只在「说明」列解释字段含义，不做单位换算、不翻译。

依赖：随包内置 ffprobe；mkvtoolnix（brew install mkvtoolnix）；pysubs2（pip3 install pysubs2）。

插件协议：
  TOOL_META = {"name": 首页按钮文字, "group": 分区}
  def create_page(on_home) -> QWidget
"""
import os
import re
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mkv_common import (
    pysubs2, _PYSUBS2_OK,
    TEXT_CODECS,
    ffprobe_path, probe_media, probe_subtitle_tracks,
    identify_raw, mkvinfo_track_blocks,
    MKVMERGE, MKVINFO,
    ExtractTextWorker, ms_to_tc,
)

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QLabel, QLineEdit, QPushButton, QFileDialog, QComboBox,
    QVBoxLayout, QHBoxLayout, QPlainTextEdit, QTabWidget,
    QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
)

TOOL_META = {"name": "MKV 分析", "group": "字幕"}

_MONO = QFont("Menlo", 14)

# ffprobe 里这两个字段嵌套又长，对判断轨道用途没帮助，原始页签里跳过
_SKIP_KEYS = {"disposition", "side_data_list"}

# mkvmerge --identify 的轨行：Track ID 2: subtitles (SubRip/SRT)
_MKV_TRACK_RE = re.compile(r"^Track ID (\d+): (\w+) \((.+)\)$")
# mkvinfo 轨块里的字段行：|  + Codec ID: S_TEXT/UTF8
_BLOCK_FIELD_RE = re.compile(r"^[|]?\s*\+ (Codec ID|Language|Name):\s*(.+)$")
_KIND_CN = {"video": "视频", "audio": "音频", "subtitles": "字幕"}

# 概览表要展示的 format 字段：(key, 说明)
_OVERVIEW_FIELDS = [
    ("format_long_name", "容器格式"),
    ("duration", "时长（秒，原始值）"),
    ("size", "文件大小（字节）"),
    ("bit_rate", "总码率（bit/s）"),
    ("nb_streams", "流总数（视频+音频+字幕）"),
    ("format_name", "格式短名"),
    ("start_time", "起始时间（秒）"),
]


def _flatten(obj, prefix=""):
    """把 ffprobe 的嵌套 JSON 展平成 key = value 行，值原样输出。"""
    lines = []
    for k, v in obj.items():
        key = f"{prefix}{k}"
        if k in _SKIP_KEYS:
            continue
        if isinstance(v, dict):
            lines += _flatten(v, key + ".")
        elif isinstance(v, list):
            if v:
                lines.append(f"{key} = {v}")
        elif v is None or v == "":
            continue
        else:
            lines.append(f"{key} = {v}")
    return lines


def _kv(**pairs):
    """轨道关键参数列：field=value 原值并列，跳过空值。"""
    return "   ".join(f"{k}={v}" for k, v in pairs.items() if v not in (None, "", []))


def _flag_text(block):
    """mkvinfo 轨内的 flag 行 → '"Default track" flag=0' 这种原值，保留原字段名。"""
    out = []
    for ln in block:
        if "flag:" not in ln.lower():
            continue
        key, _, val = ln.partition(":")
        out.append(f"{key.split('+', 1)[-1].strip()}={val.strip()}")
    return "   ".join(out)


def _block_fields(block):
    """mkvinfo 轨块 → {Codec ID / Language / Name: 原值}。"""
    out = {}
    for ln in block:
        m = _BLOCK_FIELD_RE.match(ln)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _cell_or_dash(val, kind, field):
    """空字段显示：字幕缺 Language 记（无，即 und），缺 Name 记（空）；音视频记 —。"""
    if val:
        return val
    if kind == "subtitles":
        return "（无，即 und）" if field == "language" else "（空）"
    return "—"


class AnalyzePage(QWidget):
    """选 MKV → 概览/轨道表（原值+说明）→ 原始字段 → 字幕内容。"""

    def __init__(self, on_home):
        super().__init__()
        self.on_home = on_home
        self.mkv_path = ""
        self.tracks = []            # 字幕轨 [{id,codec,ext,name,language}]
        self.mkv_blocks = {}        # mkvinfo 原文按轨切分
        self.load_worker = None
        self.tmpdir = tempfile.TemporaryDirectory(prefix="wbs-mkvan-")

        hint = QLabel("只读分析：数值均为工具原值（秒 / 字节 / bit/s / 语言码），"
                      "含义见「说明」列；「原始字段」页签是命令原样输出。不修改、不写回原 MKV。")
        hint.setStyleSheet("color: #666; padding: 4px 0;")
        hint.setWordWrap(True)

        # —— MKV 选择 ——
        self.file_edit = QLineEdit(); self.file_edit.setReadOnly(True)
        btn_file = QPushButton("选择 MKV…")
        btn_file.clicked.connect(self.pick_file)
        row_file = QHBoxLayout()
        row_file.addWidget(QLabel("MKV："))
        row_file.addWidget(self.file_edit, 1)
        row_file.addWidget(btn_file)

        # —— 页签 1：概览 + 轨道 ——
        self.overview_tbl = self._new_table(["字段", "原值", "说明"])
        self.tracks_tbl = self._new_table(
            ["mkvmerge ID", "类型", "编码", "Language", "Name", "关键参数（原值）", "说明"])
        page_tracks = QWidget()
        pt = QVBoxLayout(page_tracks)
        pt.addWidget(self._section("概览（ffprobe · format）"))
        pt.addWidget(self.overview_tbl)
        pt.addWidget(self._section("轨道（视频 / 音频 / 字幕）"))
        pt.addWidget(self.tracks_tbl, 1)

        # —— 页签 2：原始字段 ——
        self.raw_view = QPlainTextEdit()
        self.raw_view.setReadOnly(True)
        self.raw_view.setFont(QFont("Menlo", 14))
        self.raw_view.setPlaceholderText("选择 MKV 后这里显示 ffprobe / mkvmerge / mkvinfo 的原样输出")

        # —— 页签 3：字幕内容 ——
        self.cmb_track = QComboBox()
        self.cmb_track.currentIndexChanged.connect(self.on_track_changed)
        row_track = QHBoxLayout()
        row_track.addWidget(QLabel("字幕轨："))
        row_track.addWidget(self.cmb_track, 1)
        self.view = QPlainTextEdit()
        self.view.setReadOnly(True)
        self.view.setFont(_MONO)
        self.view.setPlaceholderText("选择字幕轨后，这里显示该轨的全部字幕")
        page_subs = QWidget()
        ps = QVBoxLayout(page_subs)
        ps.addLayout(row_track)
        ps.addWidget(self.view, 1)

        self.tabs = QTabWidget()
        self.tabs.addTab(page_tracks, "轨道信息")
        self.tabs.addTab(self.raw_view, "原始字段")
        self.tabs.addTab(page_subs, "字幕内容")

        self.status = QLabel("选择 MKV 开始")
        self.status.setStyleSheet("color: #666;")

        root = QVBoxLayout(self)
        root.addWidget(hint)
        root.addLayout(row_file)
        root.addWidget(self.tabs, 1)
        root.addWidget(self.status)

        self.cmb_track.setEnabled(False)

    @staticmethod
    def _section(text):
        lab = QLabel(text)
        f = lab.font(); f.setBold(True); f.setPointSize(14)
        lab.setFont(f)
        lab.setStyleSheet("color:#444; padding-top:6px;")
        return lab

    @staticmethod
    def _new_table(headers):
        t = QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setAlternatingRowColors(True)
        t.setFont(QFont("Menlo", 14))
        t.horizontalHeader().setStretchLastSection(True)
        return t

    @staticmethod
    def _fill_table(table, rows):
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                item = QTableWidgetItem("" if val is None else str(val))
                item.setFlags(item.flags() & ~Qt.ItemIsEditable)
                table.setItem(r, c, item)
        table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True)

    # -- 选择与载入 -------------------------------------------------

    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 MKV", "", "MKV 视频 (*.mkv)")
        if path:
            self._load_mkv(path)

    def _load_mkv(self, path):
        self.mkv_path = path
        self.file_edit.setText(path)
        self.view.clear()
        self.raw_view.clear()
        self._fill_table(self.overview_tbl, [])
        self._fill_table(self.tracks_tbl, [])
        self.cmb_track.blockSignals(True)
        self.cmb_track.clear()
        self.cmb_track.blockSignals(False)
        self.mkv_blocks = {}

        media, media_err = None, ""
        try:
            media = probe_media(path)
        except Exception as e:
            media_err = str(e)

        try:
            self.tracks = probe_subtitle_tracks(path)
        except Exception:
            self.tracks = []

        try:
            self.mkv_blocks = mkvinfo_track_blocks(path)
        except Exception:
            self.mkv_blocks = {}

        self.ident_raw, self.ident_err = [], ""
        try:
            self.ident_raw = identify_raw(path)
        except Exception as e:
            self.ident_err = str(e)

        if media:
            self._fill_overview(media)
            self._fill_tracks(media)
        self.raw_view.setPlainText(self._build_raw(path, media, media_err))

        # 字幕页签
        if not self.tracks:
            self.cmb_track.setEnabled(False)
        else:
            self.cmb_track.blockSignals(True)
            for t in self.tracks:
                self.cmb_track.addItem(self._track_label(t), t)
            self.cmb_track.blockSignals(False)
            self.cmb_track.setEnabled(True)

        self.tabs.setCurrentIndex(0)
        if media_err:
            self.status.setText(f"❌ {media_err}")
        else:
            self.status.setText(f"共 {len(self.tracks)} 条字幕轨"
                                + ("（含图形字幕）" if any(
                                    t["codec"] not in TEXT_CODECS for t in self.tracks) else ""))

        if self.tracks:
            self.cmb_track.setCurrentIndex(0)
            self.on_track_changed(0)

    # -- 页签 1：表格 -------------------------------------------------

    def _fill_overview(self, media):
        fmt = media.get("format", {}) or {}
        rows = []
        for key, desc in _OVERVIEW_FIELDS:
            if key in fmt and fmt[key] not in (None, ""):
                rows.append([key, fmt[key], desc])
        rows.append(["ffprobe 命令",
                     f'ffprobe -v error -print_format json -show_format -show_streams "{os.path.basename(self.mkv_path)}"',
                     f"来源：{ffprobe_path()}"])
        self._fill_table(self.overview_tbl, rows)
        self.overview_tbl.resizeRowsToContents()

    def _fill_tracks(self, media):
        streams = media.get("streams", []) or []
        by_kind = {"video": [], "audio": [], "subtitles": []}
        for s in streams:
            k = s.get("codec_type")
            if k in by_kind:
                by_kind[k].append(s)

        # 轨清单以 mkvmerge 为准（ID / 类型 / 编码描述），mkvinfo 补 Codec ID / Language / Name
        mk = []
        for ln in self.ident_raw:
            m = _MKV_TRACK_RE.match(ln)
            if m and m.group(2) in by_kind:
                mk.append((int(m.group(1)), m.group(2), m.group(3)))

        if not mk:   # 没有 mkvtoolnix：只能单用 ffprobe
            rows = []
            for s in streams:
                kind = s.get("codec_type")
                if kind not in by_kind:
                    continue
                tags = s.get("tags") or {}
                rows.append([
                    s.get("index"), _KIND_CN.get(kind, kind), s.get("codec_name"),
                    _cell_or_dash(tags.get("language"), kind, "language"),
                    _cell_or_dash(tags.get("title"), kind, "name"),
                    _kv(width=s.get("width"), height=s.get("height"),
                        channels=s.get("channels"), sample_rate=s.get("sample_rate")),
                    "（无 mkvtoolnix，仅 ffprobe）",
                ])
            self._fill_table(self.tracks_tbl, rows)
            self.tracks_tbl.resizeRowsToContents()
            return

        rows = []
        used = {k: 0 for k in by_kind}
        for tid, kind, desc in mk:
            s = None
            if used[kind] < len(by_kind[kind]):
                s = by_kind[kind][used[kind]]
                used[kind] += 1
            f = _block_fields(self.mkv_blocks.get(tid, []))
            codec_id = f.get("Codec ID", "")

            if kind == "video":
                params = _kv(**{"Codec ID": codec_id,
                                "profile": s.get("profile") if s else None,
                                "width": s.get("width") if s else None,
                                "height": s.get("height") if s else None,
                                "pix_fmt": s.get("pix_fmt") if s else None,
                                "r_frame_rate": s.get("r_frame_rate") if s else None})
                note = "视频轨；编码描述来自 mkvmerge，其余参数来自 ffprobe"
            elif kind == "audio":
                params = _kv(**{"Codec ID": codec_id,
                                "channels": s.get("channels") if s else None,
                                "channel_layout": s.get("channel_layout") if s else None,
                                "sample_rate": s.get("sample_rate") if s else None})
                note = "音频轨；编码描述来自 mkvmerge，其余参数来自 ffprobe"
            else:
                flags = _flag_text(self.mkv_blocks.get(tid, []))
                params = _kv(**{"Codec ID": codec_id,
                                "track_id_for_mkvextract": tid})
                if flags:
                    params += "   " + flags
                note = ("可提取文本字幕（S_TEXT/UTF8 → .srt）"
                        if codec_id in TEXT_CODECS else
                        "图形字幕：容器内无文本层，无法提取文字（需 OCR）")

            rows.append([
                tid, _KIND_CN[kind], desc,
                _cell_or_dash(f.get("Language"), kind, "language"),
                _cell_or_dash(f.get("Name"), kind, "name"),
                params, note,
            ])
        self._fill_table(self.tracks_tbl, rows)
        self.tracks_tbl.resizeRowsToContents()

    # -- 页签 2：原始字段 ---------------------------------------------

    def _build_raw(self, path, media, media_err):
        out = [
            "【分析来源】",
            f"  ffprobe  {ffprobe_path()}",
            f"           ffprobe -v error -print_format json -show_format -show_streams \"{os.path.basename(path)}\"",
            f"  mkvmerge {MKVMERGE}",
            f"           mkvmerge --identify \"{os.path.basename(path)}\"",
            f"  mkvinfo  {MKVINFO}",
            f"           mkvinfo \"{os.path.basename(path)}\"",
            "",
        ]
        if media_err:
            out += ["【ffprobe】", f"  ⚠️ {media_err}", ""]
        elif media:
            out += ["【ffprobe · format】"]
            out += ["  " + ln for ln in _flatten(media.get("format", {}) or {})]
            out.append("")
            for s in media.get("streams", []) or []:
                out.append(f"【ffprobe · stream #{s.get('index')} ({s.get('codec_type')})】")
                out += ["  " + ln for ln in _flatten(
                    {k: v for k, v in s.items() if k != "index"})]
                out.append("")

        try:
            out.append("【mkvmerge --identify】")
            if self.ident_err:
                out.append(f"  ⚠️ {self.ident_err}")
            else:
                out += ["  " + ln for ln in self.ident_raw]
        except Exception as e:
            out += ["【mkvmerge --identify】", f"  ⚠️ {e}"]
        out.append("")

        if self.tracks:
            if self.mkv_blocks:
                out.append("【mkvinfo · 字幕轨】")
                for t in self.tracks:
                    out.append(f"  -- track ID {t['id']} --")
                    out += ["  " + ln for ln in self.mkv_blocks.get(t["id"], [])]
                    out.append("")
            else:
                out += ["【mkvinfo · 字幕轨】", "  ⚠️ mkvinfo 不可用或读取失败", ""]
        return "\n".join(out).rstrip()

    # -- 页签 3：字幕内容 ---------------------------------------------

    @staticmethod
    def _track_label(t):
        """下拉文字直接用原始字段值（轨号 / Codec ID / Language / Name）。"""
        label = f"#{t['id']}  {t['codec']}"
        if t.get("language"):
            label += f"  lang={t['language']}"
        if t.get("name"):
            label += f"  name={t['name']}"
        if t["codec"] not in TEXT_CODECS:
            label += "  （无文本层）"
        return label

    def on_track_changed(self, idx):
        if idx < 0 or not self.tracks:
            return
        t = self.cmb_track.itemData(idx)
        if t is None:
            return

        if t["codec"] not in TEXT_CODECS:
            self.view.setPlainText(
                f"#{t['id']} 的 Codec ID 是 {t['codec']}，容器内没有文本层，无法直接查看（需 OCR）。")
            self.status.setText("图形字幕不可读（需 OCR）")
            return

        if not _PYSUBS2_OK:
            self.view.setPlainText("缺少 pysubs2，只能看到轨道信息，无法显示字幕内容"
                                   "（pip3 install pysubs2）")
            self.status.setText("❌ 缺少 pysubs2")
            return

        out_path = os.path.join(self.tmpdir.name, f"track_{t['id']}.{t['ext']}")
        self.view.setPlainText("正在提取字幕…")
        self.status.setText(f"正在提取第 {t['id']} 条字幕轨…")
        self.load_worker = ExtractTextWorker(self.mkv_path, t, out_path)
        # 带上轨道 id：切轨后旧提取结果直接丢弃，避免显示错轨内容
        self.load_worker.done_sig.connect(
            lambda p, e, tid=t["id"]: self.on_extracted(p, e, tid))
        self.load_worker.start()

    def on_extracted(self, path, err, track_id):
        cur = self.cmb_track.currentData()
        if cur is None or cur["id"] != track_id:
            return  # 已切到别的轨
        if err:
            self.view.setPlainText(f"❌ 提取失败：{err}")
            self.status.setText(f"❌ 提取失败：{err}")
            return
        try:
            subs = pysubs2.load(path, encoding="utf-8")
        except UnicodeDecodeError:
            try:
                subs = pysubs2.load(path, encoding="gbk")
            except Exception as e:
                self.view.setPlainText(f"❌ 字幕解析失败：{e}")
                self.status.setText(f"❌ 字幕解析失败：{e}")
                return
        except Exception as e:
            self.view.setPlainText(f"❌ 字幕解析失败：{e}")
            self.status.setText(f"❌ 字幕解析失败：{e}")
            return

        if not subs.events:
            self.view.setPlainText("该轨没有字幕条目")
            self.status.setText("该轨没有字幕条目")
            return

        self.view.setPlainText(self._render(subs.events))
        self.status.setText(f"#{track_id}（{cur.get('codec', '')}）共 {len(subs.events)} 条")

    @staticmethod
    def _render(events):
        """全部字幕拼成可直接阅读/复制的纯文本（多行合并为一行，去掉 ASS 覆盖标签）。"""
        lines = []
        for i, ev in enumerate(events):
            text = re.sub(r"\{[^}]*\}", "", ev.text)   # 去 {\fs16\an2} 之类覆盖标签
            text = text.replace(r"\N", " / ").replace("\n", " / ").strip()
            lines.append(f"{i + 1:>4}  {ms_to_tc(ev.start)} → {ms_to_tc(ev.end)}  {text}")
        return "\n".join(lines)


def create_page(on_home):
    return AnalyzePage(on_home)

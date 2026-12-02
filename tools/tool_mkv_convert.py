# -*- coding: utf-8 -*-
"""
插件：MKV 转苹果格式（MP4）

用系统安装的 ffmpeg/ffprobe（brew install ffmpeg）：
  1. 探测轨道编码，自动给出转换策略（视频/音频哪些直接拷贝、哪些重编码）
  2. 后台 ffmpeg 转码，实时进度，可取消

策略（目标：QuickTime / Apple 设备原生可播，最适合英语学习）：
  视频默认 VideoToolbox HEVC 重编码（Apple 硬件原生一等公民，高画质档损失
  肉眼不可见，比源 H.264 省约 30~40%，MP4 需 hvc1 tag）；绝对零损失走直接拷贝
  音频（按英语人声 + Mac 耳机/扬声器优化）：2.0 音轨（aac/alac）直接拷贝；
  任何 5.1 音轨（含 AAC 5.1）→ 混缩 2.0 + AAC 192k（人声可懂度物理上限，
  Mac 扬声器/耳机听 5.1 本来就会被系统混成立体声）。保留 5.1 布局/ALAC 为手动选项
  字幕单选：不嵌入，或嵌入指定的一条 SRT（mov_text）；位图 PGS/ASS 不可嵌入 MP4

插件协议：
  TOOL_META = {"name": 首页按钮文字, "group": 分区, "mac_only": True}
  def create_page(on_home) -> QWidget
"""
import json
import os
import re
import shutil
import subprocess

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QWidget, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QLineEdit,
    QFileDialog, QTextBrowser, QProgressBar, QComboBox, QMessageBox, QDialog,
)

TOOL_META = {"name": "MKV 转苹果格式", "group": "字幕", "mac_only": True}

# Apple 原生支持、可直接拷贝进 MP4 的编码
_VIDEO_COPY = {"h264", "hevc", "mpeg4"}
_AUDIO_COPY = {"aac", "alac"}

_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _bin_path(name):
    """系统安装的 ffmpeg/ffprobe：优先 brew 常见路径，其次 PATH；未安装返回 None。"""
    for p in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which(name)


def _hms(sec):
    sec = int(sec or 0)
    return f"{sec // 3600:02d}:{(sec % 3600) // 60:02d}:{sec % 60:02d}"


class ProbeWorker(QThread):
    done_sig = Signal(object, str)  # (info dict 或 None, 错误信息)

    def __init__(self, path):
        super().__init__()
        self.path = path

    def run(self):
        try:
            ffprobe = _bin_path("ffprobe")
            if not ffprobe:
                self.done_sig.emit(None, "未找到 ffprobe，请先安装 ffmpeg：brew install ffmpeg")
                return
            r = subprocess.run(
                [ffprobe, "-v", "error", "-print_format", "json",
                 "-show_format", "-show_streams", self.path],
                capture_output=True, text=True, timeout=60)
            if r.returncode != 0:
                self.done_sig.emit(None, r.stderr.strip() or "ffprobe 返回失败")
                return
            self.done_sig.emit(json.loads(r.stdout), "")
        except Exception as e:
            self.done_sig.emit(None, str(e))


class ConvertWorker(QThread):
    progress_sig = Signal(float, str)  # 0~1，时间文本
    done_sig = Signal(bool, str)       # 成功否，消息

    def __init__(self, cmd, duration):
        super().__init__()
        self.cmd = cmd
        self.duration = duration or 0
        self._proc = None
        self._canceled = False

    def cancel(self):
        self._canceled = True
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    def run(self):
        try:
            self._proc = subprocess.Popen(
                self.cmd, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, text=True, bufsize=0)
            buf = ""
            while True:
                ch = self._proc.stderr.read(1)
                if not ch:
                    break
                if ch in "\r\n":
                    line = buf
                    buf = ""
                    m = _TIME_RE.search(line)
                    if m:
                        t = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
                        ratio = (t / self.duration) if self.duration else 0
                        self.progress_sig.emit(min(max(ratio, 0.0), 1.0), _hms(t))
                else:
                    buf += ch
            code = self._proc.wait()
            if self._canceled:
                self.done_sig.emit(False, "已取消")
            elif code == 0:
                self.done_sig.emit(True, "转换完成")
            else:
                self.done_sig.emit(False, f"ffmpeg 退出码 {code}")
        except Exception as e:
            self.done_sig.emit(False, str(e))


class ConvertPage(QWidget):

    def __init__(self, on_home):
        super().__init__()
        self.info = None
        self.worker = None
        self.probe = None

        # —— 源文件行 ——
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("选择 MKV / 视频文件…")
        btn_browse = QPushButton("浏览…")
        btn_browse.clicked.connect(self.pick_file)
        row1 = QHBoxLayout()
        row1.addWidget(self.path_edit, 1)
        row1.addWidget(btn_browse)

        # —— 探测结论 ——
        self.info_view = QTextBrowser()
        self.info_view.setOpenExternalLinks(False)

        # —— 输出行 ——
        self.out_edit = QLineEdit()
        self.out_edit.setPlaceholderText("输出 MP4 路径…")

        # —— 字幕选择（单选：选一条嵌入，或不嵌入；探测后按轨填充）——
        row_sub = QHBoxLayout()
        row_sub.addWidget(QLabel("字幕："))
        self.cmb_sub = QComboBox()
        self.cmb_sub.addItem("不嵌入字幕（可外挂同名 .srt）", None)
        self.cmb_sub.currentIndexChanged.connect(lambda: self.info and self.render_info())
        row_sub.addWidget(self.cmb_sub, 1)

        # —— 视频质量 ——
        row_video = QHBoxLayout()
        row_video.addWidget(QLabel("视频："))
        self.cmb_video = QComboBox()
        self.cmb_video.addItem("保持原画质（直接拷贝，零损失）", "copy")
        self.cmb_video.addItem("省空间 · HEVC 硬件重编码（Apple 原生，体积最小）", "reencode")
        self.cmb_video.currentIndexChanged.connect(self._on_video_mode)
        row_video.addWidget(self.cmb_video, 2)
        self.cmb_vq = QComboBox()
        self.cmb_vq.addItem("重编码质量：高（肉眼不可见损失）", 75)
        self.cmb_vq.addItem("重编码质量：均衡", 55)
        self.cmb_vq.addItem("重编码质量：小体积", 35)
        self.cmb_vq.setCurrentIndex(0)  # 默认高档：肉眼不可见损失
        self.cmb_vq.setEnabled(False)
        self.cmb_vq.currentIndexChanged.connect(lambda: self.info and self.render_info())
        row_video.addWidget(self.cmb_vq, 1)

        # —— 音频质量 ——
        row_audio = QHBoxLayout()
        row_audio.addWidget(QLabel("音频："))
        self.cmb_audio = QComboBox()
        self.cmb_audio.addItem("推荐：人声优先 — 2.0 直拷，5.1 混缩 AAC 192k（耳机/扬声器最优）", "auto")
        self.cmb_audio.addItem("全部直接拷贝 — 零损失，保留 5.1（接音响/发烧用）", "copy")
        self.cmb_audio.addItem("AAC 384k — 保留 5.1 声道布局（转码不混缩）", "aac")
        self.cmb_audio.addItem("ALAC 无损 — 存档母带（体积大 3~4 倍）", "alac")
        self.cmb_audio.currentIndexChanged.connect(lambda: self.info and self.render_info())
        row_audio.addWidget(self.cmb_audio, 1)
        btn_reset = QPushButton("恢复推荐设置")
        btn_reset.setToolTip("把视频/音频/字幕选项恢复为最适合苹果学英语的默认值")
        btn_reset.clicked.connect(self.reset_recommended)
        row_audio.addWidget(btn_reset)

        # —— 进度 + 按钮 ——
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.status = QLabel("")

        self.btn_start = QPushButton("开始转换")
        self.btn_start.clicked.connect(self.start)
        self.btn_start.setEnabled(False)
        self.btn_cancel = QPushButton("取消")
        self.btn_cancel.clicked.connect(self.cancel)
        self.btn_cancel.setEnabled(False)
        self.btn_reveal = QPushButton("在 Finder 中显示")
        self.btn_reveal.clicked.connect(self.reveal)
        self.btn_reveal.setEnabled(False)
        rowb = QHBoxLayout()
        rowb.addWidget(self.btn_start, 1)
        rowb.addWidget(self.btn_cancel, 1)
        rowb.addWidget(self.btn_reveal, 1)

        note = QLabel('为什么默认是最优设置：视频 HEVC 是 Apple 硬件原生编码（一等公民，'
                      '解码省电），高画质档重编码损失肉眼不可见，比源 H.264 省约 30~40% 空间；'
                      '要绝对零损失可手动选「直接拷贝」。音频按「英语人声 + Mac 耳机/扬声器」'
                      '优化：2.0 音轨直接拷贝（零损失）；5.1 音轨混缩成 2.0 + AAC 192k——'
                      '人声可懂度物理上限，且 Mac 扬声器/耳机听 5.1 本来就会被系统混成立体声，'
                      '保留只是白占体积。要保留 5.1 布局/固定 384k/ALAC 存档请自选。'
                      '本功能调用系统安装的 ffmpeg（brew install ffmpeg）。')
        note.setStyleSheet("color:#888; font-size:14px;")
        note.setWordWrap(True)
        btn_more = QPushButton("更多知识…")
        btn_more.setStyleSheet("font-size:14px;")
        btn_more.clicked.connect(self.show_knowledge)
        row_note = QHBoxLayout()
        row_note.addWidget(note, 1)
        row_note.addWidget(btn_more, 0)

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.addLayout(row1)
        root.addWidget(self.info_view, 1)
        root.addWidget(self.out_edit)
        root.addLayout(row_sub)
        root.addLayout(row_video)
        root.addLayout(row_audio)
        root.addWidget(self.bar)
        root.addWidget(self.status)
        root.addLayout(rowb)
        root.addLayout(row_note)

    # ---------- 探测 ----------
    def pick_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择视频", os.path.expanduser("~/DMG-C/EnglishStudyVideo"),
            "视频文件 (*.mkv *.mp4 *.avi *.mov *.webm *.flv *.ts *.m4v);;所有文件 (*)")
        if path:
            self.path_edit.setText(path)
            self.run_probe(path)

    def run_probe(self, path):
        self.info = None
        self.btn_start.setEnabled(False)
        self.info_view.setHtml("<p>探测中…</p>")
        self.status.setText("")
        self.probe = ProbeWorker(path)
        self.probe.done_sig.connect(self.on_probed)
        self.probe.start()

    def _on_video_mode(self, *_):
        self.cmb_vq.setEnabled(self.cmb_video.currentData() == "reencode")
        if self.info:
            self.render_info()

    def reset_recommended(self):
        """恢复推荐：HEVC 高画质重编码 / 人声优先音频 / 默认嵌入英文字幕（最常用）。"""
        self.cmb_video.blockSignals(True)
        self.cmb_video.setCurrentIndex(1)
        self.cmb_video.blockSignals(False)
        self.cmb_vq.setEnabled(True)
        self.cmb_vq.setCurrentIndex(0)
        self.cmb_audio.setCurrentIndex(0)
        if self.info:
            _, _, subs, _ = self._plan()
            emb = self._embeddable_subs(subs)
            default_idx = 0
            for i, (_, _, lang) in enumerate(emb):
                if (lang or "").lower() in ("eng", "en"):
                    default_idx = i + 1
                    break
            else:
                if emb:
                    default_idx = 1
            self.cmb_sub.setCurrentIndex(default_idx)
        if self.info:
            self.render_info()

    @staticmethod
    def _lang_name(code):
        return {"chi": "中文", "zho": "中文", "eng": "英文", "jpn": "日文",
                "kor": "韩文"}.get((code or "").lower(), code or "未知语言")

    # ---------- 知识弹窗 ----------
    _KNOWLEDGE_HTML = """
    <style>
      body { font-family:-apple-system,"PingFang SC",sans-serif; color:#222; font-size:15px; }
      h2 { font-size:17px; margin:14px 0 4px; }
      table { border-collapse:collapse; margin:6px 0; }
      td,th { border:1px solid #d0d0d5; padding:3px 8px; }
      .n { color:#666; }
    </style>
    <h2>一、视频：为什么这样设置</h2>
    <p><b>「直接拷贝」</b>：源视频流原样搬进 MP4，一行字节不动——<b>零损失、秒级完成</b>。
    前提是源编码是苹果原生支持的 H.264 / HEVC。</p>
    <p><b>「重编码」</b>：解码画面 → 重新压缩。压缩就有取舍，这叫<b>代际损失</b>——
    哪怕质量给高，严格说画质只会更差不会更好。换来的是体积变小。</p>
    <p><b>为什么 HEVC？</b>苹果硬件原生编码（iPhone 相机、Apple TV+ 都是它），
    同画质比 H.264 小 30~50%，解码还更省电。AV1 更小但 Mac 无硬件编码、转码慢几倍，不选。</p>
    <p><b>质量档怎么选</b>：重编码不设固定码率，而是给定"质量目标"（类似恒定质量模式），
    编码器自动决定用多少空间——简单画面少给、复杂画面多给，比固定码率科学。
    高（75）≈ 肉眼不可见损失；均衡（55）≈ 仔细对比才看得出；小体积（35）≈ 明显可感知。</p>
    <p class="n">提示：低码率压制片（如 4~5 Mbps 的网剧）转 HEVC 只省 15~40%；
    高码率源（蓝光原盘 20~40 Mbps）能省一半以上——片子越"肥"，转码越值。</p>

    <h2>二、音频：为什么这样设置</h2>
    <p><b>人声吃多少码率？</b>英语人声的可懂度信息集中在很窄的频段：
    音高 85~255Hz、元音 300~3000Hz、<b>辅音 s/t/k 在 4~8kHz（听音辨词的关键）</b>。
    AAC 192k 已覆盖全部人耳可听频段——192k 就是人声的物理上限，再高一个字都不会更清楚。</p>
    <p><b>「透明码率」概念</b>：压缩丢的是人耳听不见的成分（利用掩蔽效应：强音遮弱音）。
    达到透明后，加码率只增加体积不加清晰度。给太低（&lt;128k）辅音发糊，才是真伤害。</p>
    <p><b>5.1 是什么</b>：家庭影院 6 声道布局——对白走中置、音乐走左右、环境声走后方。
    <b>Mac 扬声器/耳机只有两个"耳朵"，系统会自动把 6 声道混成 2 声道</b>，
    你永远听不到"身后传来的声音"。保留 5.1 = 白占 30MB/集。</p>
    <p><b>蓝牙耳机的真相</b>：AirPods 等蓝牙耳机传输时会再压一次 AAC（约 256k）——
    文件里存无损，进耳朵的还是有损。</p>
    <p><b>ALAC（无损）的真实价值</b>：不是"听得更清楚"（192k AAC 人声与它听不出差异），
    而是"存档母带"——以后还要反复编辑转码时防止越转越差。纯看片学习用不上。</p>

    <h2>三、本页选项速查</h2>
    <table>
      <tr><th>选项</th><th>适合谁</th></tr>
      <tr><td>视频：HEVC 重编码（默认）</td><td>囤剧省 SSD，画质损失肉眼不可见</td></tr>
      <tr><td>视频：直接拷贝</td><td>追求绝对零损失，或片子马上要看</td></tr>
      <tr><td>音频：人声优先（默认）</td><td>耳机/扬声器学英语——最优解</td></tr>
      <tr><td>音频：全部直接拷贝</td><td>以后要接家庭影院（保留 5.1）</td></tr>
      <tr><td>音频：AAC 384k</td><td>想保留 5.1 且源不能拷</td></tr>
      <tr><td>音频：ALAC 无损</td><td>存档母带，防止以后代际损失</td></tr>
    </table>

    <h2>四、常见问题</h2>
    <p><b>转出来反而更大？</b>极少见：源已是高压缩 HEVC 时再转不划算——这类片子请用直接拷贝。</p>
    <p><b>暗场有轻微涂抹/色带？</b>重编码质量不够高。把质量档提到「高」，或该集用直接拷贝。</p>
    <p><b>为什么有的秒转、有的要几分钟？</b>视频直拷=硬盘对拷，秒级；重编码=GPU 跑几分钟；
    音频转码很快，不构成瓶颈。</p>
    <p><b>转换后的 MP4 在 QuickTime 黑屏？</b>HEVC 需要 hvc1 标签——本工具已自动处理，
    无需操心。</p>
    """

    def show_knowledge(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("转换设置 · 音视频知识")
        dlg.resize(640, 560)
        v = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(False)
        tb.setHtml(self._KNOWLEDGE_HTML)
        v.addWidget(tb, 1)
        btn_close = QPushButton("关闭")
        btn_close.clicked.connect(dlg.accept)
        h = QHBoxLayout()
        h.addStretch(1)
        h.addWidget(btn_close)
        v.addLayout(h)
        dlg.exec()

    def on_probed(self, info, err):
        if not info:
            self.info_view.setHtml(f"<p style='color:#e5484d'>探测失败：{err}</p>")
            return
        self.info = info
        base = os.path.splitext(self.path_edit.text().strip())[0]
        self.out_edit.setText(base + ".mp4")

        v_act, _, subs, _ = self._plan()
        # 源视频不支持拷贝（非 H.264/HEVC）时禁用拷贝项；默认 HEVC 重编码（省空间）
        copy_ok = bool(v_act and v_act[0] == "copy")
        copy_item = self.cmb_video.model().item(0)
        copy_item.setEnabled(copy_ok)
        self.cmb_video.blockSignals(True)
        self.cmb_video.setCurrentIndex(1)
        self.cmb_video.blockSignals(False)
        self.cmb_vq.setEnabled(True)

        # 填充可选字幕轨（仅可嵌入 MP4 的 SRT 文本轨）
        self.cmb_sub.blockSignals(True)
        self.cmb_sub.clear()
        self.cmb_sub.addItem("不嵌入字幕（可外挂同名 .srt）", None)
        emb = self._embeddable_subs(subs)
        for idx, codec, lang in emb:
            self.cmb_sub.addItem(f"{self._lang_name(lang)}（{lang or codec}，轨 #{idx}）", idx)
        # 默认选英文轨（最常用）；无英文则选第一条可嵌入轨
        default_idx = 0
        for i, (_, _, lang) in enumerate(emb):
            if (lang or "").lower() in ("eng", "en"):
                default_idx = i + 1    # +1 因为 index 0 是"不嵌入"
                break
        else:
            if emb:
                default_idx = 1
        self.cmb_sub.setCurrentIndex(default_idx)
        self.cmb_sub.setEnabled(bool(emb))
        self.cmb_sub.blockSignals(False)

        self.render_info()
        self.btn_start.setEnabled(True)

    def _plan(self):
        """返回 (视频动作, 音频动作, 字幕轨列表, 时长)。"""
        streams = self.info.get("streams", [])
        v_act = a_act = None
        subs = []
        for s in streams:
            t, c = s.get("codec_type"), s.get("codec_name")
            if t == "video" and v_act is None:
                v_act = ("copy" if c in _VIDEO_COPY else "transcode", c)
            elif t == "audio" and a_act is None:
                a_act = ("copy" if c in _AUDIO_COPY else "aac", c, s.get("channels", 2))
            elif t == "subtitle":
                tags = s.get("tags", {})
                subs.append((s.get("index"), c, tags.get("language", "")))
        dur = 0
        try:
            dur = float(self.info.get("format", {}).get("duration", 0))
        except (TypeError, ValueError):
            pass
        return v_act, a_act, subs, dur

    @staticmethod
    def _embeddable_subs(subs):
        """可嵌入 MP4 的文本字幕（仅 subrip；位图 PGS/ASS 不支持），保持源文件顺序不重排。"""
        return [s for s in subs if s[1] == "subrip"]

    def render_info(self):
        v_act, a_act, subs, dur = self._plan()
        emb = self._embeddable_subs(subs)
        size = int(self.info.get("format", {}).get("size", 0))
        size_mb = size / 1024 / 1024

        # 视频动作：以下方用户选择为准（拷贝 / 重编码）
        if self.cmb_video.currentData() == "reencode":
            v_text = f"<b style='color:#ff9500'>HEVC 硬件重编码</b>（{self.cmb_vq.currentText()}）"
        else:
            codec = v_act[1] if v_act else "?"
            v_text = f"<b style='color:#34c759'>直接拷贝</b>（{codec}，零损失）"

        def a_text(act):
            if not act:
                return "<span style='color:#999'>无</span>"
            mode, codec = act[0], act[1]
            ch = act[2] if len(act) > 2 else 2
            m = self.cmb_audio.currentData()
            if m == "alac":
                return f"<b style='color:#34c759'>转 ALAC 无损</b>（源 {codec}，存档母带用，体积大）"
            if m == "aac":
                return f"<b style='color:#ff9500'>转 AAC 384k</b>（源 {codec}，保留 {ch} 声道布局）"
            if m == "copy":
                if mode == "copy":
                    return f"<b style='color:#34c759'>直接拷贝</b>（{codec}，零损失，保留 {ch} 声道布局）"
                return f"<b style='color:#ff9500'>转 AAC 384k</b>（源 {codec} 不能拷，保留 {ch} 声道布局）"
            # 推荐：人声优先
            if mode == "copy" and ch <= 2:
                return f"<b style='color:#34c759'>直接拷贝</b>（{codec} 2.0，零损失）"
            return (f"<b style='color:#ff9500'>混缩 2.0 → AAC 192k</b>"
                    f"（源 {codec} {ch} 声道；Mac 扬声器/耳机听 5.1 本就混成立体声，"
                    f"混缩后人声不丢、省体积）")

        emb_idx = {i for i, _, _ in emb}
        chosen = self.cmb_sub.currentData()
        def row(i, c, lang):
            tag = []
            if i not in emb_idx:
                tag.append("<span style='color:#999'>(MP4 不支持该格式)</span>")
            if i == chosen:
                tag.append("<b style='color:#007aff'>← 将嵌入</b>")
            return f"<tr><td>#{i}</td><td>{c}</td><td>{lang or '—'} {' '.join(tag)}</td></tr>"
        sub_rows = "".join(row(i, c, lang) for i, c, lang in subs) \
            or "<tr><td colspan='3'>无字幕轨</td></tr>"
        if chosen is None:
            sub_tip = "<p class='n'>不嵌入字幕，可把同名 .srt 放视频旁边外挂。</p>"
        else:
            lang = next((lg for ix, _, lg in emb if ix == chosen), "")
            sub_tip = f"<p class='n'>将嵌入一条字幕：<b>{self._lang_name(lang)}</b>（轨 #{chosen}）。</p>"

        html = f"""
        <style>
          body {{ font-family:-apple-system,"PingFang SC",sans-serif; color:#222; }}
          table {{ border-collapse:collapse; margin:6px 0; }}
          td,th {{ border:1px solid #d0d0d5; padding:4px 10px; }}
          .n {{ color:#666; font-size:15px; }}
        </style>
        <p>时长 <b>{_hms(dur)}</b>　大小 <b>{size_mb:.0f} MB</b></p>
        <table>
          <tr><td>视频</td><td>{v_text}</td></tr>
          <tr><td>音频</td><td>{a_text(a_act)}</td></tr>
        </table>
        <p class='n'>字幕轨：</p>
        <table><tr><th>#</th><th>编码</th><th>语言</th></tr>{sub_rows}</table>
        {sub_tip}
        """
        self.info_view.setHtml(html)

    # ---------- 转换 ----------
    def start(self):
        if not _bin_path("ffmpeg"):
            QMessageBox.warning(self, "缺少 ffmpeg",
                                "未检测到 ffmpeg，请先安装：\n\nbrew install ffmpeg")
            return
        src = self.path_edit.text().strip()
        dst = self.out_edit.text().strip()
        if not src or not os.path.isfile(src):
            QMessageBox.warning(self, "提示", "源文件不存在")
            return
        if not dst:
            QMessageBox.warning(self, "提示", "请填写输出路径")
            return
        if os.path.abspath(src) == os.path.abspath(dst):
            QMessageBox.warning(self, "提示", "输出路径不能与源文件相同")
            return
        if os.path.exists(dst):
            if QMessageBox.question(self, "覆盖确认", f"文件已存在，覆盖？\n{dst}") \
                    != QMessageBox.StandardButton.Yes:
                return
        self.render_info()  # 刷新字幕提示
        v_act, a_act, subs, dur = self._plan()
        audio_mode = self.cmb_audio.currentData()
        sub_idx = self.cmb_sub.currentData()

        cmd = [_bin_path("ffmpeg"), "-hide_banner", "-nostdin", "-y",
               "-stats", "-stats_period", "0.5", "-i", src,
               "-map", "0:v:0", "-map", "0:a:0?"]
        # 视频：保持原画质=直接拷贝；省空间=VideoToolbox HEVC 重编码（hvc1 tag 保证 QuickTime 兼容）
        if self.cmb_video.currentData() == "reencode":
            cmd += ["-c:v", "hevc_videotoolbox", "-q:v", str(self.cmb_vq.currentData()),
                    "-tag:v", "hvc1"]
        else:
            cmd += ["-c:v", "copy"]
        # 音频（推荐=人声优先）：2.0 可拷音轨直拷；任何 5.1（含 AAC 5.1）混缩 2.0 + 192k。
        # copy=零损失优先（能拷则拷，不能拷转 384k 保留布局）；aac=384k 保留布局；alac=存档无损
        _a_copy = bool(a_act and a_act[0] == "copy")
        _a_ch = a_act[2] if a_act and len(a_act) > 2 else 2
        if audio_mode == "alac":
            cmd += ["-c:a", "alac"]
        elif audio_mode == "aac":
            cmd += ["-c:a", "aac", "-b:a", "384k"]
        elif audio_mode == "copy" and _a_copy:
            cmd += ["-c:a", "copy"]
        elif audio_mode == "copy":
            cmd += ["-c:a", "aac", "-b:a", "384k"]
        elif _a_copy and _a_ch <= 2:  # auto：2.0 直拷
            cmd += ["-c:a", "copy"]
        else:  # auto：5.1 或不可拷音轨 → 混缩 2.0 + 192k
            cmd += ["-ac", "2", "-c:a", "aac", "-b:a", "192k"]
        # 字幕：只嵌入用户选中的那一条（None=不嵌入，显式加 -sn 禁止任何字幕流入）
        if sub_idx is not None:
            cmd += ["-map", f"0:{sub_idx}", "-c:s", "mov_text"]
        else:
            cmd += ["-sn"]
        cmd += ["-movflags", "+faststart", dst]

        self.bar.setValue(0)
        self.status.setText("转换中…")
        self.btn_start.setEnabled(False)
        self.btn_reveal.setEnabled(False)
        self.btn_cancel.setEnabled(True)

        self.worker = ConvertWorker(cmd, dur)
        self.worker.progress_sig.connect(self.on_progress)
        self.worker.done_sig.connect(self.on_done)
        self.worker.start()

    def on_progress(self, ratio, t_text):
        self.bar.setValue(int(ratio * 100))
        self.status.setText(f"转换中… {t_text}（{ratio * 100:.0f}%）")

    def on_done(self, ok, msg):
        self.btn_cancel.setEnabled(False)
        self.btn_start.setEnabled(True)
        if ok:
            self.bar.setValue(100)
            self.status.setText(f"✅ {msg}")
            self.btn_reveal.setEnabled(True)
        else:
            self.status.setText(f"❌ {msg}")

    def cancel(self):
        if self.worker:
            self.worker.cancel()
            self.status.setText("正在取消…")

    def reveal(self):
        dst = self.out_edit.text().strip()
        if dst:
            subprocess.run(["open", "-R", dst])


def create_page(on_home):
    return ConvertPage(on_home)

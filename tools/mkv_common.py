# -*- coding: utf-8 -*-
"""MKV 字幕插件共享模块。

被 tool_mkv_extract.py（字幕抽轨）与 tool_mkv_analyze.py（MKV 分析）共用，
避免两份拷贝。工具插件通过 `sys.path.insert(0, 工具目录)` 后 `from mkv_common import ...`。

依赖：
  - mkvtoolnix（mkvmerge / mkvextract / mkvinfo）：`brew install mkvtoolnix`
  - pysubs2：ASS/SSA ↔ SRT 读写转换；`pip3 install pysubs2`（可选，缺则跳过转换/编辑）
"""
import json
import os
import re
import shutil
import subprocess
import tempfile

try:
    import pysubs2
    from pysubs2 import SSAEvent
    _PYSUBS2_OK = True
except ImportError:
    pysubs2 = None
    SSAEvent = None
    _PYSUBS2_OK = False

from PySide6.QtCore import QThread, Signal

# ---- 字幕 codec → 扩展名
CODEC_EXT = {
    "S_TEXT/UTF8": "srt",
    "S_TEXT/ASS": "ass",
    "S_TEXT/SSA": "ssa",
}
TEXT_CODECS = set(CODEC_EXT.keys())   # 文本字幕（可转 SRT）

# mkvtoolnix 绝对路径（打包后 PATH 跟终端不同，必须写死）
def _resolve_cmd(arm_path, intel_path, fallback_name):
    if os.path.isfile(arm_path):
        return arm_path
    if os.path.isfile(intel_path):
        return intel_path
    return fallback_name

MKVMERGE   = _resolve_cmd("/opt/homebrew/bin/mkvmerge",   "/usr/local/bin/mkvmerge",   "mkvmerge")
MKVEXTRACT = _resolve_cmd("/opt/homebrew/bin/mkvextract", "/usr/local/bin/mkvextract", "mkvextract")
MKVINFO    = _resolve_cmd("/opt/homebrew/bin/mkvinfo",    "/usr/local/bin/mkvinfo",    "mkvinfo")

def _ffmpeg_cmd(name):
    """系统安装的 ffmpeg/ffprobe：优先 brew 常见路径，其次 PATH；未安装返回 None。"""
    for p in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}"):
        if os.path.isfile(p) and os.access(p, os.X_OK):
            return p
    return shutil.which(name)


def ffprobe_path():
    """系统 ffprobe 路径；未安装返回 None（brew install ffmpeg）。"""
    return _ffmpeg_cmd("ffprobe")


def probe_media(mkv_path):
    """ffprobe 读容器 + 全部流（视频/音频/字幕），返回原始 JSON dict。"""
    p = ffprobe_path()
    if not p:
        raise RuntimeError("未找到 ffprobe，请先安装 ffmpeg：brew install ffmpeg")
    try:
        cp = subprocess.run([p, "-v", "error", "-print_format", "json",
                             "-show_format", "-show_streams", mkv_path],
                            capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"ffprobe 超时：{os.path.basename(mkv_path)}")
    if cp.returncode != 0:
        raise RuntimeError(cp.stderr.strip() or "ffprobe 失败")
    return json.loads(cp.stdout)

def identify_raw(mkv_path):
    """mkvmerge --identify 的原始输出行（不解析、不改写）。"""
    try:
        cp = subprocess.run([MKVMERGE, "--identify", mkv_path],
                            capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError(f"未找到 mkvmerge（{MKVMERGE}），请先 `brew install mkvtoolnix`")
    if cp.returncode not in (0, 1):
        raise RuntimeError(cp.stderr.strip() or "mkvmerge --identify 失败")
    return [ln for ln in cp.stdout.splitlines() if ln.strip()]


def mkvinfo_track_blocks(mkv_path):
    """mkvinfo 原文按轨切分：{track_id: [该轨的原始行]}（保留原始缩进文本）。"""
    try:
        cp = subprocess.run([MKVINFO, mkv_path],
                            capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError(f"未找到 mkvinfo（{MKVINFO}），请先 `brew install mkvtoolnix`")
    if cp.returncode not in (0, 1):
        raise RuntimeError(cp.stderr.strip() or "mkvinfo 失败")

    blocks, cur = {}, None
    for line in cp.stdout.splitlines():
        m = TRACK_START_RE.match(line)
        if m:
            cur = int(m.group(1))
            blocks[cur] = [line.strip()]
            continue
        if cur is not None:
            if re.match(r"^\|\+ \w", line):   # 顶层新段（Segment 级字段）→ 轨道块结束
                cur = None
                continue
            text = line.strip()
            if text in ("+ Track", "Track", "| + Track"):   # 父节点标记行，不是轨道字段
                continue
            blocks[cur].append(text)
    return blocks


TRACK_LINE = re.compile(r"^Track ID\s+(\d+):\s+(.+)$")
TRACK_START_RE = re.compile(
    r"^\|\s*\+ Track number:\s*\d+\s*\(track ID for mkvmerge & mkvextract:\s*(\d+)\)")


def collect_mkv_files(target_path):
    """根据 path 是文件还是目录，返回所有 .mkv 绝对路径列表。"""
    if os.path.isfile(target_path):
        return [target_path]
    result = []
    for root, _dirs, files in os.walk(target_path):
        for f in files:
            if f.lower().endswith(".mkv"):
                result.append(os.path.join(root, f))
    return sorted(result)


def list_track_kinds(mkv_path):
    """[(track_id, 'video'|'audio'|'subtitles')]，按 identify 输出顺序。"""
    try:
        cp = subprocess.run([MKVMERGE, "--identify", mkv_path],
                            capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError("未找到 mkvtoolnix，请先 `brew install mkvtoolnix`")
    out = []
    for line in cp.stdout.splitlines():
        m = TRACK_LINE.match(line)
        if m:
            kind = m.group(2).split(" ", 1)[0]
            if kind in ("video", "audio", "subtitles"):
                out.append((int(m.group(1)), kind))
    return out


def probe_subtitle_tracks(mkv_path):
    """返回 [{id, codec, ext, name, language}, ...]，只含字幕轨。"""
    try:
        cp_m = subprocess.run(
            [MKVMERGE, "--identify", mkv_path],
            capture_output=True, text=True, timeout=30,
        )
        cp_i = subprocess.run(
            [MKVINFO, mkv_path],
            capture_output=True, text=True, timeout=30,
        )
    except FileNotFoundError:
        raise RuntimeError(
            f"未找到 mkvtoolnix（已检查 {MKVMERGE}），请先 `brew install mkvtoolnix`")
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"识别轨道超时：{os.path.basename(mkv_path)}")

    sub_ids = []
    for line in cp_m.stdout.splitlines():
        m = TRACK_LINE.match(line)
        if m and m.group(2).startswith("subtitles"):
            sub_ids.append(int(m.group(1)))

    tracks = []
    for tid in sub_ids:
        info = _track_info(cp_i.stdout, tid)
        codec = info.get("codec", "")
        ext = CODEC_EXT.get(codec, "bin")
        tracks.append({
            "id": tid,
            "codec": codec,
            "ext": ext,
            "name": info.get("name", ""),
            "language": info.get("language", ""),
        })
    return tracks


def _track_info(mkvinfo_text, track_id):
    """扫 mkvinfo 输出，找到目标 track 的 codec / name / language。"""
    lines = mkvinfo_text.splitlines()
    result = {}
    i = 0
    while i < len(lines):
        m = TRACK_START_RE.match(lines[i])
        if m and int(m.group(1)) == track_id:
            j = i + 1
            while j < len(lines):
                if TRACK_START_RE.match(lines[j]) or re.match(r"^\|\+ \w", lines[j]):
                    break
                line = lines[j]
                m2 = re.search(r"Codec ID:\s*(\S+)", line)
                if m2:
                    result["codec"] = m2.group(1)
                m3 = re.search(r"Language:\s*(\S+)", line)
                if m3:
                    result["language"] = m3.group(1)
                m4 = re.search(r"Name:\s*(.+)", line)
                if m4:
                    result["name"] = m4.group(1).strip()
                j += 1
            break
        i += 1
    return result


# ---------------------------------------------------------------- ASS → SRT

def ass_to_srt(src_path, dst_path):
    """把 ASS/SSA 转成干净的 SRT（剥离所有样式标签）。"""
    subs = pysubs2.load(src_path, encoding="utf-8")
    subs.save(dst_path, format="srt", encoding="utf-8")


# ---------------------------------------------------------------- 提取 + 筛选

def extract_one_mkv(mkv_path, tracks, filter_mode, out_dir):
    """
    提取一个 MKV 的字幕，根据 filter_mode 决定哪些保留/转换。

    filter_mode:
      0 = 保留原格式（全部提取）
      1 = ASS/SSA 统一转 SRT，SRT 直接用
      2 = 只要 SRT 轨（跳过 ASS/SSA）
      3 = 只要 ASS/SSA 轨（跳过 SRT）

    返回 (输出文件路径列表, 跳过的数量)
    """
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(mkv_path))[0]

    with tempfile.TemporaryDirectory() as tmp:
        args = [MKVEXTRACT, "tracks", mkv_path]
        for t in tracks:
            args.append(f"{t['id']}:{tmp}/track_{t['id']}.{t['ext']}")
        cp = subprocess.run(args, capture_output=True, text=True, timeout=300)
        if cp.returncode != 0:
            raise RuntimeError(cp.stderr.strip() or "mkvextract 失败")

        out_files = []
        skipped = 0

        for t in tracks:
            codec = t["codec"]
            src = f"{tmp}/track_{t['id']}.{t['ext']}"

            is_srt = codec == "S_TEXT/UTF8"
            is_ass = codec in ("S_TEXT/ASS", "S_TEXT/SSA")

            if filter_mode == 2 and not is_srt:
                skipped += 1; continue
            if filter_mode == 3 and not is_ass:
                skipped += 1; continue

            if codec not in TEXT_CODECS:
                skipped += 1; continue

            if filter_mode == 1 and is_ass:
                if not _PYSUBS2_OK:
                    skipped += 1; continue
                out_path = os.path.join(out_dir, f"{stem}_{t['id']}.srt")
                ass_to_srt(src, out_path)
            else:
                out_path = os.path.join(out_dir, f"{stem}_{t['id']}.{t['ext']}")
                shutil.copy2(src, out_path)

            out_files.append(out_path)

    return out_files, skipped


# ---------------------------------------------------------------- 时间码

_TC_RE = re.compile(r"^\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*$")


def ms_to_tc(ms):
    """毫秒 → HH:MM:SS,mmm。"""
    if ms < 0:
        ms = 0
    h, rem = divmod(int(ms), 3600000)
    m, rem = divmod(rem, 60000)
    s, xms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{xms:03d}"


def tc_to_ms(text):
    """时间码文本 → 毫秒；非法抛 ValueError。"""
    m = _TC_RE.match(text or "")
    if not m:
        raise ValueError(f"时间码格式非法：{text}（应为 HH:MM:SS,mmm）")
    h, mi, s, frac = m.groups()
    frac = frac.ljust(3, "0")
    return (int(h) * 3600 + int(mi) * 60 + int(s)) * 1000 + int(frac)


def event_preview(ev, idx):
    """列表里一条字幕的单行预览。"""
    text = ev.text.replace(r"\N", " ").replace("\n", " ").strip()
    return f"{idx + 1:>4}  {ms_to_tc(ev.start)} → {ms_to_tc(ev.end)}   {text[:50]}"


# ---------------------------------------------------------------- Workers

class ExtractTextWorker(QThread):
    """把 MKV 里一条文本字幕轨抽到指定临时文件。"""
    done_sig = Signal(object, str)

    def __init__(self, mkv_path, track, out_path):
        super().__init__()
        self.mkv_path, self.track, self.out_path = mkv_path, track, out_path

    def run(self):
        try:
            cp = subprocess.run(
                [MKVEXTRACT, "tracks", self.mkv_path,
                 f"{self.track['id']}:{self.out_path}"],
                capture_output=True, text=True, timeout=300)
            if cp.returncode != 0:
                self.done_sig.emit(None, cp.stderr.strip() or "mkvextract 失败")
            else:
                self.done_sig.emit(self.out_path, "")
        except Exception as e:
            self.done_sig.emit(None, str(e))


class MuxWorker(QThread):
    """mkvmerge 流复用（不重编码音视频），写回编辑后的字幕轨。"""
    done_sig = Signal(bool, str)

    def __init__(self, cmd):
        super().__init__()
        self.cmd = cmd

    def run(self):
        try:
            cp = subprocess.run(self.cmd, capture_output=True, text=True, timeout=600)
            if cp.returncode <= 1:
                self.done_sig.emit(True, "写回完成")
            else:
                tail = "\n".join(cp.stderr.strip().splitlines()[-4:])
                self.done_sig.emit(False, f"mkvmerge 退出码 {cp.returncode}\n{tail}")
        except Exception as e:
            self.done_sig.emit(False, str(e))

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 FlyKit 图标；产物不入库，build.sh 每次打包前调用。"""
import os
import shutil
import subprocess
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter

ROOT = os.path.dirname(os.path.abspath(__file__))
PNG = os.path.join(ROOT, "icon.png")
ICNS = os.path.join(ROOT, "icon.icns")
ICONSET = os.path.join(ROOT, "icon.iconset")
SIZES = [16, 32, 64, 128, 256, 512]


def draw(size):
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(Qt.GlobalColor.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setBrush(QColor("#2f6fed"))
    p.setPen(Qt.PenStyle.NoPen)
    r = int(size * 0.22)
    p.drawRoundedRect(0, 0, size, size, r, r)
    font = QFont("Menlo")
    font.setBold(True)
    font.setPixelSize(int(size * 0.38))
    p.setFont(font)
    p.setPen(QColor("white"))
    p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, "FK")
    p.end()
    return img


def main():
    app = QGuiApplication.instance() or QGuiApplication([])
    del app

    draw(1024).save(PNG)
    if os.path.isdir(ICONSET):
        shutil.rmtree(ICONSET)
    os.makedirs(ICONSET)
    for s in SIZES:
        draw(s).save(os.path.join(ICONSET, f"icon_{s}x{s}.png"))
        draw(s * 2).save(os.path.join(ICONSET, f"icon_{s}x{s}@2x.png"))

    if sys.platform == "darwin":
        subprocess.run(["iconutil", "-c", "icns", ICONSET, "-o", ICNS], check=True)
    shutil.rmtree(ICONSET, ignore_errors=True)
    print(ICNS)


if __name__ == "__main__":
    main()

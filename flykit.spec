# -*- mode: python ; coding: utf-8 -*-

# SPECPATH 由 PyInstaller 注入，即为本 spec 所在目录（FlyKit/）。
# 注：mpv-subpause 部署已独立（deploy-mac.sh / deploy-windows.sh），不再内嵌进 app；
#     wordengine C 库随字幕类插件迁出 WordBreezePlayer 后，本项目不再依赖。
import os, sys

HERE = os.path.abspath(SPECPATH)

# 平台分支（PyInstaller 不支持交叉打包：本 spec 在哪个 OS 执行就打哪个包）
IS_WIN = sys.platform == 'win32'

# ffmpeg 不再随包分发：MKV 转换插件运行时检测系统安装的 ffmpeg/ffprobe
# （brew install ffmpeg），缺失时在页面内提示用户安装。

a = Analysis(
    ['flykit.py'],
    pathex=[],
    binaries=[],
    datas=[
        ('tools', 'tools'),
        ('licenses', 'licenses'),   # 第三方许可证原文 + third_party.json，关于对话框读取
    ],
    # 仅声明现存插件在 PyInstaller 静态分析之外用到的模块；
    # 已删插件遗留的 ctypes/glob/urllib/concurrent.futures 一并清掉。
    hiddenimports=['pysubs2', 'json', 're'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FlyKit',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='FlyKit',
)
# BUNDLE（.app）仅 macOS 需要；Windows 直接产出
# dist/FlyKit/（exe + _internal/），双击 exe 运行
if not IS_WIN:
    app = BUNDLE(
        coll,
        name='FlyKit.app',
        icon=os.path.join(HERE, 'icon.icns'),
        bundle_identifier=None,
    )

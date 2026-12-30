# 打包：py -m PyInstaller MaplePotionTimer.spec --noconfirm
a = Analysis(
    ["potion_timer.pyw"],
    datas=[("assets", "assets")],
    excludes=["PIL", "matplotlib", "scipy", "pandas", "IPython", "pytest"],
)
a.binaries = [b for b in a.binaries if "opencv_videoio_ffmpeg" not in b[0]]  # 播影片用的，用不到，少 27 MB
exe = EXE(
    PYZ(a.pure), a.scripts, a.binaries, a.datas,
    name="MaplePotionTimer",
    icon="assets/icon.ico",
    console=False,
    upx=False,
)
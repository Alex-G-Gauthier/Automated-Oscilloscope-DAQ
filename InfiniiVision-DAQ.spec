# PyInstaller spec: builds a folder app, dist/InfiniiVision-DAQ/InfiniiVision-DAQ.exe
# (a folder build starts in about a second; a single-file .exe has to unpack itself on every launch)
import glob
import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_submodules, copy_metadata

datas = [("assets/logo.png", "assets"), ("assets/logo_small.png", "assets"), ("assets/icon.ico", "assets"),
         ("assets/fonts/*.ttf", "assets/fonts"), ("assets/fonts/*.txt", "assets/fonts")]
datas += copy_metadata("pyvisa") + copy_metadata("pyvisa-py") + collect_data_files("customtkinter")
hidden = collect_submodules("pyvisa_py") + ["pyvisa_py"]

# Conda-based Pythons keep the DLLs that _ctypes, _ssl, _lzma, tkinter... need in Library\bin.
# PyInstaller does not always find them, so bundle the ones that exist (no-op for python.org builds).
binaries = []
lib_bin = os.path.join(sys.base_prefix, "Library", "bin")
if os.path.isdir(lib_bin):
    binaries += [(dll, ".") for dll in glob.glob(os.path.join(lib_bin, "*.dll"))]

a = Analysis(["main.py"], pathex=["."], binaries=binaries, datas=datas, hiddenimports=hidden,
             excludes=["PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "pandas", "scipy", "pytest"],
             noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="InfiniiVision-DAQ",
          console=False, icon="assets/icon.ico", upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="InfiniiVision-DAQ")

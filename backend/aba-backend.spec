# PyInstaller spec for the desktop sidecar. Build from backend/:  pyinstaller aba-backend.spec --noconfirm
# Produces dist/aba-backend/ (one-folder build: starts much faster than one-file, nothing to unpack at launch).
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

hidden = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("keyring.backends")
    + ["sklearn.utils._typedefs", "sklearn.utils._heap", "sklearn.utils._sorting", "sklearn.utils._vector_sentinel",
       "sklearn.neighbors._partition_nodes", "scipy.special.cython_special", "openpyxl"]
)
datas = [("../frontend/dist", "frontend_dist")] + collect_data_files("xgboost") + collect_data_files("sklearn")
binaries = [b for b in collect_dynamic_libs("xgboost") if "nvidia" not in b[0].lower() and "nccl" not in b[0].lower()]

a = Analysis(
    ["aba_backend.py"],
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "matplotlib", "nvidia", "PIL", "lxml", "IPython", "pytest", "notebook", "jupyter", "PyQt5", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="aba-backend", console=True,
          icon="../desktop/src-tauri/icons/icon.ico", upx=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="aba-backend")

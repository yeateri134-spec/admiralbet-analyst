# PyInstaller spec for the desktop sidecar. Build from backend/:  pyinstaller aba-backend.spec --noconfirm
# Produces dist/aba-backend/ (one-folder build: starts much faster than one-file, nothing to unpack at launch).
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

import json, os, sys
sys.path.insert(0, os.path.abspath("."))
from pathlib import Path
from app.core.build_info import git_commit, source_sha256

# the packaged app has no repository: research results name the code that produced them from this file
os.makedirs("build", exist_ok=True)
with open("build/build_info.json", "w", encoding="utf-8") as fh:
    json.dump({"commit": os.environ.get("GITHUB_SHA") or git_commit(Path("..").resolve()),
               "source_sha256": source_sha256(Path("app").resolve())}, fh)

hidden = (
    collect_submodules("app")
    + collect_submodules("uvicorn")
    + collect_submodules("keyring.backends")
    + ["sklearn.utils._typedefs", "sklearn.utils._heap", "sklearn.utils._sorting", "sklearn.utils._vector_sentinel",
       "sklearn.neighbors._partition_nodes", "scipy.special.cython_special", "openpyxl"]
)
# every data file of the package goes along, so that a new one cannot be forgotten (0.5.0 lacked two of them)
datas = [("../frontend/dist", "frontend_dist"), ("build/build_info.json", ".")] + [
    (str(p), p.parent.as_posix()) for x in ("*.json", "locked/*/*.npz", "locked/*/*.json.gz") for p in sorted(Path("app").rglob(x))] + collect_data_files("xgboost") + collect_data_files("sklearn")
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

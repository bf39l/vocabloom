# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Vocabloom installers (onedir layout).

Onedir keeps startup fast and lets the platform glue wrap the result in a .app,
MSI or AppImage without extracting a 250 MB payload to /tmp on every launch.
The lexical pack is embedded under ``data/`` so frozen apps resolve it through
settings._frozen_bundle_root(); model weights are deliberately NOT bundled
(ADR-0001: acquisition is user-initiated).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent  # noqa: F821 - PyInstaller global
SRC_PKG = ROOT / "src" / "vocabloom"
RESOURCES = SRC_PKG / "resources"
LEXICON = ROOT / "data" / "lexicon.sqlite"
ICNS = SRC_PKG / "resources" / "icons" / "Vocabloom.icns"

# importlib.resources reads these at runtime (prompts + SQL migrations);
# PyInstaller does not pick up non-Python package data on its own.
datas = [
    (str(RESOURCES), "vocabloom/resources"),
    (str(SRC_PKG / "infrastructure" / "storage" / "migrations"), "vocabloom/infrastructure/storage/migrations"),
    (
        str(SRC_PKG / "infrastructure" / "storage" / "migrations_app"),
        "vocabloom/infrastructure/storage/migrations_app",
    ),
]
if LEXICON.is_file():
    datas.append((str(LEXICON), "data"))
# macOS bundle icon: PyInstaller ships its default Python feather as
# icon-windowed.icns; CFBundleIconFile below makes our mark win instead.
if ICNS.is_file():
    datas.append((str(ICNS), "."))

# The managed llama.cpp sidecar (local backend, ADR-0001). CI fetches the pinned
# release asset into tools/ before freezing; dev checkouts already have it.
RUNTIME_DIR = ROOT / "tools" / "llama-b13698"
if RUNTIME_DIR.is_dir():
    datas.append((str(RUNTIME_DIR), "tools/llama-b13698"))

a = Analysis(  # noqa: F821 - PyInstaller global
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src")],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "test"],
    noarchive=False,
)
pyz = PYZ(a.pure)  # noqa: F821 - PyInstaller global

exe = EXE(  # noqa: F821 - PyInstaller global
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="Vocabloom",
    console=False,  # GUI app; dev runs keep their terminal via `uv run`
)

coll = COLLECT(  # noqa: F821 - PyInstaller global
    exe,
    a.binaries,
    a.datas,
    name="Vocabloom",
)

if sys.platform == "darwin":
    app = BUNDLE(  # noqa: F821 - PyInstaller global
        coll,
        name="Vocabloom.app",
        bundle_identifier="dev.vocabloom.Vocabloom",
        info_plist={
            "CFBundleName": "Vocabloom",
            "CFBundleIconFile": "Vocabloom",
            "CFBundleShortVersionString": "0.1.0",
            "NSHighResolutionCapable": True,
        },
    )
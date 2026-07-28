# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for a self-contained Stock Ratings.app."""

from PyInstaller.utils.hooks import collect_all, copy_metadata

datas = [("app.py", "."), ("universes.py", ".")]
binaries = []
hiddenimports = ["universes"]

# Streamlit ships static web assets and reads its own version metadata at
# runtime; both must be inside the bundle.
for package in ("streamlit", "plotly", "yfinance", "pyarrow", "altair", "webview"):
    pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

for package in ("streamlit", "plotly", "yfinance", "pandas", "numpy", "altair", "pydeck"):
    try:
        datas += copy_metadata(package)
    except Exception:
        pass

a = Analysis(
    ["launcher.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tensorflow", "torch", "matplotlib", "jupyter", "IPython", "tkinter"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="StockRatings",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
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
    upx=False,
    name="StockRatings",
)

app = BUNDLE(
    coll,
    name="Buffett Stock Ratings.app",
    icon="assets/AppIcon.icns",
    bundle_identifier="com.alarkins.stockratings",
    info_plist={
        "CFBundleName": "Buffett Stock Ratings",
        "CFBundleDisplayName": "Buffett Stock Ratings",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "11.0",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.finance",
    },
)

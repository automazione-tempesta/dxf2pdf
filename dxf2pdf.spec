# PyInstaller: pyinstaller dxf2pdf.spec
# Windows/Linux -> un solo eseguibile; macOS -> dxf2pdf.app
import sys
from PyInstaller.utils.hooks import collect_all

datas, binaries, hidden = collect_all("ezdxf")
datas += [("dxf2pdf/fonts", "dxf2pdf/fonts"), ("web/index.html", "web"), ("web/app.js", "web")]
mac = sys.platform == "darwin"

a = Analysis(["app.py"], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["matplotlib", "PyQt5", "PyQt6", "PySide6", "pymupdf", "fitz", "IPython"])
pyz = PYZ(a.pure)

if mac:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="dxf2pdf", console=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="dxf2pdf")
    app = BUNDLE(coll, name="dxf2pdf.app", bundle_identifier="it.dxf2pdf.app",
                 info_plist={"CFBundleShortVersionString": "1.0.0", "NSHighResolutionCapable": True,
                             "CFBundleDocumentTypes": [{"CFBundleTypeName": "DXF", "CFBundleTypeRole": "Viewer",
                                                        "CFBundleTypeExtensions": ["dxf"]}]})
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="dxf2pdf",
              console=False, upx=False, runtime_tmpdir=None)

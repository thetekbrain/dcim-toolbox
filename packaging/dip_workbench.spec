# PyInstaller-Beschreibung der Mac-App; Aufruf über packaging/build_mac.py
from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

from dip_workbench.identity import APP_NAME, BUNDLE_ID, DIST_NAME

root = Path(SPECPATH).parent
version = "0"
for line in (root / "pyproject.toml").read_text().splitlines():
    if line.startswith("version"):
        version = line.split('"')[1]

a = Analysis(
    [str(root / "packaging" / "start.py")],
    datas=[(str(root / "src/dip_workbench/ui/icons"), "dip_workbench/ui/icons"), *copy_metadata(DIST_NAME)],
    hiddenimports=["PySide6.QtSvg"],
    excludes=["tkinter", "pytest", "IPython", "matplotlib"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name=APP_NAME, console=False)
files = COLLECT(exe, a.binaries, a.datas, name=APP_NAME)


def usage(place):
    return f"{APP_NAME} zeigt und sortiert deine Bilder und Videos {place}."


app = BUNDLE(
    files,
    name=f"{APP_NAME}.app",
    icon=str(root / "build" / f"{APP_NAME}.icns"),
    bundle_identifier=BUNDLE_ID,
    version=version,
    info_plist={
        "CFBundleDisplayName": APP_NAME,
        "CFBundleDevelopmentRegion": "de",
        "CFBundleLocalizations": ["de", "en"],
        "LSApplicationCategoryType": "public.app-category.photography",
        # So niedrig, wie die mitgelieferte Qt-Anbindung es zulässt
        "LSMinimumSystemVersion": "26.0",
        "NSHighResolutionCapable": True,
        "NSDesktopFolderUsageDescription": usage("auf dem Schreibtisch"),
        "NSDocumentsFolderUsageDescription": usage("im Ordner „Dokumente“"),
        "NSDownloadsFolderUsageDescription": usage("im Ordner „Downloads“"),
        "NSNetworkVolumesUsageDescription": usage("auf Netzlaufwerken"),
        "NSRemovableVolumesUsageDescription": usage("auf externen Laufwerken"),
        # Beim Export nach Apple Fotos steuert die App Fotos über AppleScript
        "NSAppleEventsUsageDescription": f"{APP_NAME} übergibt exportierte Fotos und Videos an Fotos.",
        # Erscheint unter „Öffnen mit“, ohne sich als Standard vorzudrängen
        "CFBundleDocumentTypes": [{
            "CFBundleTypeName": "Bilder, Videos und Ordner",
            "CFBundleTypeRole": "Viewer",
            "LSHandlerRank": "Alternate",
            "LSItemContentTypes": ["public.image", "public.camera-raw-image", "public.movie",
                                   "com.adobe.pdf", "com.adobe.photoshop-image", "public.folder"],
        }],
    },
)

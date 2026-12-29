"""Welcher Ordner das Archiv ist und ob er noch derselbe ist (aus Revisor, `live-archive.ts`).

Erkannt wird das Archiv an Volume-UUID und Ordnernummer (inode). Beide bleiben gleich, wenn eine externe Platte neu
angesteckt wird, die Gerätenummer dagegen nicht. Die Prüfung liest nur, sie legt keine Probedatei im Archiv an.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .. import volumes
from ..i18n import tr

# Exklusives Umbenennen (remediation/moves.py) ist nur auf diesen Dateisystemen verlässlich.
SUPPORTED = {"apfs", "hfs", "ext4", "btrfs", "xfs"}


@dataclass(frozen=True)
class Volume:
    device: str
    filesystem: str
    mount: str
    uuid: str
    writable: bool


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


@dataclass(frozen=True)
class Status:
    root: str
    checks: tuple[Check, ...]
    volume: Volume | None = None

    @property
    def ok(self) -> bool:
        return all(check.ok for check in self.checks)

    def problems(self) -> str:
        return "; ".join(f"{c.name}: {c.detail}" for c in self.checks if not c.ok)


Probe = Callable[[str], Volume]


def system_probe(root: str) -> Volume:
    """Volume eines Ordners. Auf dem Mac mit `df` und `diskutil`, sonst aus der Liste der eingehängten Laufwerke."""
    if sys.platform == "darwin":
        line = subprocess.run(["/bin/df", "-P", root], capture_output=True, text=True, timeout=20,
                              check=True).stdout.strip().splitlines()[-1]
        device = line.split()[0]
        if not device.startswith("/dev/"):
            raise OSError(tr("Laufwerk nicht erkannt"))
        info = plistlib.loads(subprocess.run(["/usr/sbin/diskutil", "info", "-plist", device], capture_output=True,
                                             timeout=20, check=True).stdout)
        return Volume(device, str(info.get("FilesystemType", "")).lower(), str(info.get("MountPoint", "")),
                      str(info.get("VolumeUUID", "")), info.get("WritableVolume") is True)
    mounts = volumes.mounted()
    mount = max((m for m in mounts if root == m or root.startswith(m.rstrip(os.sep) + os.sep)), key=len, default="")
    if not mount:
        raise OSError(tr("Laufwerk nicht erkannt"))
    filesystem, device = mounts[mount]
    # Ohne UUID gilt der Einhängepunkt als Kennung des Laufwerks.
    return Volume(device, filesystem.lower(), mount, mount, os.access(mount, os.W_OK))


def inode(root: str) -> str:
    stat = os.lstat(root)
    if not os.path.isdir(root) or os.path.islink(root):
        raise NotADirectoryError(tr("{path} ist kein Ordner", path=root))
    return str(stat.st_ino)


def _within(parent: str, child: str) -> bool:
    try:
        return os.path.commonpath([parent, child]) == parent
    except ValueError:  # verschiedene Laufwerke unter Windows
        return False


def evaluate(root: str, volume_id: str, folder_id: str, keep_apart: list[str], probe: Probe | None = None) -> Status:
    """Prüft einen registrierten Ordner, bevor gelesen oder verschoben wird."""
    probe = probe or system_probe
    checks: list[Check] = []

    def add(name: str, ok: bool, detail: str) -> bool:
        checks.append(Check(name, ok, detail))
        return ok

    try:
        real = os.path.realpath(root, strict=True)
    except OSError:
        add(tr("Einhängepunkt"), False, tr("Archiv nicht gefunden. Ist die Festplatte angeschlossen? {path}", path=root))
        return Status(root, tuple(checks))
    if not add(tr("Pfad"), real == root, tr("Pfad ohne Verknüpfungen: {path}", path=real)):
        return Status(root, tuple(checks))
    try:
        volume = probe(real)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as error:
        add(tr("Einhängepunkt"), False, str(error) or tr("Laufwerk nicht erkannt"))
        return Status(root, tuple(checks))
    # Dasselbe Gerät wie der Einhängepunkt; reine Pfade täuschen auf dem Mac (/Users liegt auf /System/Volumes/Data).
    try:
        mounted = os.lstat(volume.mount).st_dev == os.lstat(real).st_dev
    except OSError:
        mounted = False
    add(tr("Einhängepunkt"), mounted, tr("Laufwerk {mount}", mount=volume.mount))
    same_volume = volume.uuid == volume_id
    add(tr("Identität"), same_volume and inode(real) == folder_id,
        tr("Laufwerk und Ordner wie registriert") if same_volume else tr("Anderes Laufwerk als registriert"))
    supported = volume.filesystem in SUPPORTED
    add(tr("Dateisystem"), supported, volume.filesystem.upper() if supported else
        tr("{filesystem} wird nicht unterstützt, nur APFS, HFS+, ext4, Btrfs oder XFS",
           filesystem=volume.filesystem or tr("unbekannt")))
    writable = volume.writable and os.access(real, os.W_OK)
    add(tr("Schreibrecht"), writable,
        tr("Laufwerk beschreibbar") if writable else tr("Laufwerk oder Ordner schreibgeschützt"))
    apart = [os.path.realpath(p) for p in keep_apart if p]
    overlap = next((p for p in apart if _within(p, real) or _within(real, p)), None)
    add(tr("Abgrenzung"), overlap is None, tr("Getrennt vom Katalog und den Daten der App") if overlap is None else
        tr("Überschneidet sich mit {path}", path=overlap))
    return Status(root, tuple(checks), volume)


def identify(path: str | Path, keep_apart: list[str], probe: Probe | None = None) -> tuple[Status, str, str]:
    """Vor dem Registrieren: (Prüfung, Volume-Kennung, Ordnerkennung). Der Pfad muss vollständig sein."""
    probe = probe or system_probe
    path = str(path)
    root = os.path.realpath(path)
    if root != os.path.abspath(path).rstrip(os.sep) or not os.path.isdir(root):
        raise ValueError(tr("Bitte den vollständigen Pfad zu einem Ordner angeben: {path}", path=root))
    volume = probe(root)
    if not volume.uuid:
        raise ValueError(tr("Das Laufwerk hat keine Kennung (UUID)."))
    folder = inode(root)
    return evaluate(root, volume.uuid, folder, keep_apart, lambda _: volume), volume.uuid, folder

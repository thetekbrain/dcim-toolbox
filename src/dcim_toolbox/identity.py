"""Name der App an einer Stelle. Er steckt in Datenordner, Katalogordner, Fenstertitel, Texten und im App-Paket.

Zum Umbenennen hier und in `pyproject.toml` ändern und den alten Namen in `FORMER_NAMES` vorn einfügen. Alte Endungen
(`backup._SUFFIXES`) und der alte Zwischenname (`sidecars.OLD_PARKED`) werden weiter erkannt.
Texte in `tr(…)` schreiben `{app}`, `i18n.tr` setzt den Namen ein.
"""

APP_NAME = "DCIM Toolbox"
TAGLINE = "Import. Verify. Organize. Preserve."  # in jeder Sprache gleich
FORMER_NAMES = ("DIP Workbench", "Bildwerk")  # bis 0.39.1 und bis 0.10.0, der jüngste zuerst
DIST_NAME = "dcim-toolbox"  # wie in pyproject.toml, für importlib.metadata
FILE_NAME = APP_NAME.replace(" ", "-")  # für Dateinamen und User-Agent
BUNDLE_ID = "io.github.thetekbrain." + DIST_NAME

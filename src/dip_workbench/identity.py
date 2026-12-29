"""Name der App an einer Stelle. Er steckt in Datenordner, Katalogordner, Fenstertitel, Texten und im App-Paket.

„DIP Workbench“ ist ein Arbeitstitel (PLAN.md, E1). Zum Umbenennen hier ändern; der Paketname `dip_workbench` und
`pyproject.toml` bleiben davon unberührt. Texte in `tr(…)` schreiben `{app}`, `i18n.tr` setzt den Namen ein.
"""

APP_NAME = "DIP Workbench"
DIST_NAME = "dip-workbench"  # wie in pyproject.toml, für importlib.metadata
FILE_NAME = APP_NAME.replace(" ", "-")  # für Dateinamen und User-Agent
BUNDLE_ID = "io.github.thetekbrain." + DIST_NAME

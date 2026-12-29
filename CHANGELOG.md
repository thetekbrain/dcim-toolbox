# Änderungen

## Unveröffentlicht

- Neues Projekt auf Basis von DIP Workbench 0.38.1 (Arbeitstitel DIP Revisor). Eigene Daten- und Katalogordner, damit
  es neben DIP Workbench laufen kann. Frühere Änderungen: `docs/dip-0.38.1/CHANGELOG.md`.
- Verschieben ist sicherer: Nie wird etwas überschrieben, veränderte Dateien bleiben liegen, über Laufwerksgrenzen wird
  die Kopie per Prüfsumme bestätigt, bevor das Original geht. Gilt für „Verschieben nach …“, „Dateien organisieren …“,
  Workflows und Drag & Drop.
- Neu: **Bearbeiten → Letztes Verschieben zurücknehmen …** bringt Dateien samt Angaben und Begleitdateien zurück und
  entfernt leere, dabei angelegte Ordner. Nach einem Absturz mitten im Verschieben räumt die App beim Start auf.
- Neu: **Bearbeiten → Archiv prüfen …** prüft, ob in deinem Archiv alles am richtigen Platz liegt. Beim Registrieren
  wählst du die Ordnung: ein eigenes Ordnermuster (DIP-Standard) oder das Profil Revisor. **Einstellen …** ändert später
  Ordnung, Inbox-Ordner und Zielordner, **Entfernen …** nimmt das Archiv aus dem Katalog, deine Dateien bleiben.
- Neu: Archive stehen in der Bibliothek links unter **Ordner** mit eigenem Symbol, auch wenn sie nicht zur Bibliothek
  gehören. Die Inbox ist der eigene Abschnitt **Import** gleich unter **Alle Medien**; dort
  und in der Zeitleiste erscheinen ihre Dateien erst nach dem Einsortieren. Mit einem Rechtsklick prüfst du das Archiv,
  sortierst ein, stellst es ein oder machst einen anderen Bibliotheksordner mit **Als Archiv führen …** dazu.
- Neu: Nimmst du einen Ordner in die Bibliothek auf, fragt die App „Ist das dein Archiv?“. Mit **Als Archiv hinzufügen**
  meldest du ihn in einem Schritt für beides an, mit **Nur Bibliothek** wie bisher. Ordnung und Inbox erkennt sie an den
  vorhandenen Ordnern und trägt sie ein, du kannst beides ändern. Ist die Bibliothek leer, bietet die Begrüßung ein
  schon registriertes Archiv an.
- Auf Wunsch bildet die Prüfung SHA-256-Prüfsummen und vergleicht mit einer bestätigten Baseline: neue, fehlende,
  verschobene und still veränderte Dateien. Berichte gibt es als HTML, Markdown, Text, CSV und JSON.
- Neu: Der Prüfbericht ordnet die Befunde nach Art, mit Zahl und Größe: Dubletten, falscher Ordner, Datum im Namen
  passt nicht zum Ordner und abweichender Name. Dazu nennt er die Ordner mit den meisten Befunden. Das gilt auch für
  schon gespeicherte Läufe; geändert oder gelöscht wird dabei nichts.
- Dubletten zeigt der Bericht nur nach **Mit Prüfsummen prüfen**. Bei jeder steht, welcher Datei sie gleicht, und in der
  Inbox, ob sie schon im Archiv liegt.
- Neu: Beim Profil DIP-Standard schaltest du mit **Dateinamen prüfen** je Archiv die Prüfung auf Namen wie
  `2024-05-17-143000.jpg` ein, auch mit Zähler oder Originalnamen dahinter. Voreingestellt ist sie aus.
- **Dateien organisieren …** richtet sich im Archiv nach dessen Zielordner und Muster und warnt, wenn du davon abweichst.
- Neu: `dip-revisor-cli` für Prüfen, Berichte und Baseline im Terminal.
- Neu: **Bearbeiten → Ins Archiv einsortieren …** sortiert die Inbox oder einen Ordner des Archivs nach dessen Profil
  ein, mit Vorschau. Dateien, die schon im Archiv liegen, doppelte und solche ohne Aufnahmedatum bleiben liegen.
  Kameras bekommen einmal einen Ordner. Leere Ordner verschwinden danach, die Rücknahme holt sie zurück. Dasselbe als
  Workflow-Baustein „Ins Archiv einsortieren“.
- Neu: **Datei → Daten übernehmen …** übernimmt den Katalog von DIP Workbench (über „Katalog zurückspielen“, der
  bisherige wird vorher gesichert) und aus Revisor die Einstellungen für Zeit und Ort, Kameras, das Archiv und von Hand
  gesetzte Orte. Die Daten beider Apps bleiben unverändert.
- Neu: **Datei → Speicherkarte einlesen …** kopiert Fotos und Videos von der Karte in Ordner nach Datum, auf Wunsch
  umbenannt und zusätzlich auf ein zweites Laufwerk. Jede Kopie wird per Prüfsumme geprüft, nichts überschrieben,
  schon Eingelesenes nicht noch einmal kopiert, auf der Karte nichts gelöscht. Nach Abbruch oder Lesefehler setzt ein
  neuer Klick fort. Steckt eine Karte, bietet die Statusleiste das Einlesen an.
- Neu: **Bearbeiten → Zeit und Ort prüfen …** findet je Kamera und Tag falsche Zeitzonen (etwa eine Kamera auf
  Heimatzeit auf Reisen), versetzte Uhren, Abweichungen von der GPS-Zeit, Nachtaufnahmen und Aufnahmen ohne Ort.
  Zeiten korrigierst du im Katalog, auf Wunsch auch in JPEG- und TIFF-Dateien; die Rücknahme schreibt zurück. Fehlt
  ein Ort, übernimmst du ihn von einem anderen Gerät zur selben Zeit. Ordnen und Einsortieren nutzen die korrigierte
  Zeit.
- Begleitdateien: auch `.aae`, `.dop`, `.pp3`, `.on1`, `.srt`, `.lrf`, `.lrv` und `.thm` ziehen mit.
- Neu: **Befunde …** im Fenster „Archiv prüfen“ zeigt die Befunde nach Ordner. Mit **So lassen** nimmst du Ordner und Dateien
  aus, die bewusst anders liegen: Sie sind kein Befund mehr, und Einsortieren, „Dateien organisieren“ und Workflows lassen
  sie liegen.
- Neu: Mit **Datei → Bibliothek beim Start abgleichen** schaltest du das Einlesen beim Start aus, etwa solange eine
  Synchronisation läuft. Es beginnt dann erst mit **Bibliothek neu abgleichen**.
- Behoben: Bei großen Bibliotheken bremste die geöffnete Ansicht „Alle Medien“ das Einlesen stark aus, und das Sortieren hielt
  das Fenster minutenlang an.
- Neu: Die Seite **Import** teilt die Inbox auf in **Neu** mit dem künftigen Ordner, **Schon im Archiv** mit dem Ordner der
  Kopie und **Zu klären** mit dem Grund. Verglichen wird mit den Prüfsummen des letzten Prüflaufs, ohne neues Lesen.
- Neu: Auf der Seite **Import** sortierst du die Auswahl oder alles Neue direkt ein, nach einer Zusammenfassung und im
  Hintergrund. RAW und JPG einer Aufnahme bleiben zusammen, Zurücknehmen geht wie bei jedem Verschieben.
- Neu: Unter **Import → Schon im Archiv** legst du Dubletten in den Papierkorb. Vorher vergleicht die App jede Datei noch
  einmal mit ihrer Kopie im Archiv. Sterne, Schlagwörter und Sammlungen gehen auf diese über.
- Neu: Eine Speicherkarte erscheint auf der Seite **Import** und wird von dort im Hintergrund in die Inbox eingelesen, auf
  Wunsch mit zweiter Kopie. Der Knopf in der Statusleiste führt dorthin, wenn es eine Inbox gibt.
- Behoben: Die Zeitleiste in der Seitenleiste wächst beim Einlesen laufend mit, statt erst am Ende.
- Behoben: In der Jahresleiste von „Alle Medien“ waren die ältesten Jahre unten abgeschnitten. Das älteste steht jetzt immer da.
- Behoben: Mit **XMP bei Änderungen automatisch schreiben** fehlte manchmal eine Angabe in der Begleitdatei, wenn du
  gleich danach eine andere geändert hast, etwa erst Sterne und dann ein Schlagwort.

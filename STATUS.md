# Stand

Kurze Übergabe zwischen Sitzungen. Offene Wünsche stehen in `TODO.md`, Erledigtes je Commit in `docs/HISTORY.md`.
Das Repository ist öffentlich: keine privaten Namen, Pfade oder Angaben zu Fotos eintragen.

Zuletzt geändert: 29.12.2026

## Jetzt

Auf dem Branch `zusammenfuehrung` wird DIP Revisor wieder Teil von DIP Workbench, als Version 0.39.0. Plan: `docs/zusammenfuehrung.md`.
0.38.2 ist auf `main` eingecheckt, aber nicht hochgeladen.

## Work in Progress

Nichts offen. Die Liste zu 0.39.0 steht in `docs/HISTORY.md`.

## Nächster Schritt

App mit eigenem Datenordner bauen und ausprobieren, auch mit einer echten Speicherkarte. Danach in `main` übernehmen und veröffentlichen,
beides nur nach Freigabe. Weitere Schritte: `docs/zusammenfuehrung.md`, Abschnitt 6.

## Offene Probleme

- Ein vollständiger Testlauf in einem Stück dauert rund 15 Minuten statt der früher genannten 30 Sekunden. In Paketen zu acht Tests mit je eigenem
  Prozess, vier gleichzeitig, sind es unter einer Minute. Viel Zeit kostet in einem Stück der Aufbau
  des Hauptfensters, gegen Ende bis zu 20 Sekunden je Test. Die Ursache ist nicht untersucht.

## Geprüft

Am 29.12.2026, gemeinsamer Stand: alle 588 Tests grün, dazu Zufallsläufe mit Abstürzen auf APFS, HFS+ und exFAT
(Testabbilder) ohne verlorene oder falsch zugeordnete Datei. Vorher einzeln: 0.38.2 mit 395, DIP Revisor mit 532 Tests grün.
Kopie eines Katalogs aus 0.38.x: nach dem Öffnen alle vorhandenen Angaben gleich, nur neue Tabellen und eine neue Spalte. Sicherung und
Zurückspielen ohne Abweichung, 0.38.2 öffnet den Katalog danach weiter. Übernahme aus DIP Revisor: gleiche Zahl in allen Tabellen.

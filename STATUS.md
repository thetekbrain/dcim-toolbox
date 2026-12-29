# Stand

Kurze Übergabe zwischen Sitzungen. Offene Wünsche stehen in `TODO.md`, Erledigtes je Commit in `docs/HISTORY.md`.
Das Repository ist öffentlich: keine privaten Namen, Pfade oder Angaben zu Fotos eintragen.

Zuletzt geändert: 30.12.2026

## Jetzt

0.39.0 ist veröffentlicht, DIP Revisor ist darin aufgegangen und archiviert. 0.39.1 mit Korrekturen ist als
Release `v0.39.1` vorbereitet. Ob es veröffentlicht ist, zeigt die Seite „Releases“ auf GitHub.

## Work in Progress

Nichts offen. Die Liste zu 0.39.1 steht in `docs/HISTORY.md`.

## Nächster Schritt

Nach dem Release: 0.39.1 installieren und den Spiegel auf GitLab nachziehen, beides nur nach Freigabe. Danach die Anbindung von ART (`docs/art-anbindung.md`).
Findet ein Testlauf auf GitHub keinen freien Mac-Rechner, bricht er nach 15 Minuten ohne einen Test ab. Dann später neu starten.

## Offene Probleme

- In einem Stück dauert der vollständige Testlauf rund 15 Minuten, auf GitHub brach ein Fenstertest dabei nach 60 Sekunden ab. Deshalb
  laufen die Tests jetzt in Paketen (`scripts/run-tests.py`). Die eigentliche Ursache, vermutlich nicht freigegebene Hauptfenster in den
  Tests, ist nicht untersucht.

## Geprüft

Am 30.12.2026, 0.39.1: alle 605 Tests grün, auch auf GitHub, und die gebaute App mit Testfotos ausprobiert.

Am 29.12.2026, gemeinsamer Stand: alle 592 Tests grün, auch auf GitHub, dazu Zufallsläufe mit Abstürzen auf APFS, HFS+ und exFAT
(Testabbilder) ohne verlorene oder falsch zugeordnete Datei. Vorher einzeln: 0.38.2 mit 395, DIP Revisor mit 532 Tests grün.
Kopie eines Katalogs aus 0.38.x: nach dem Öffnen alle vorhandenen Angaben gleich, nur neue Tabellen und eine neue Spalte. Sicherung und
Zurückspielen ohne Abweichung, 0.38.2 öffnet den Katalog danach weiter. Übernahme aus DIP Revisor: gleiche Zahl in allen Tabellen.

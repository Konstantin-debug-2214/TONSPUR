# Tonspur

<img src="docs/icon.png" alt="Tonspur-Icon" width="96">

Tonspur ist eine Desktop-App für Windows 11, die Audio aus Videos extrahiert und zwischen
MP3, M4A, OGG, WAV und FLAC konvertiert. Alles läuft lokal auf dem eigenen Rechner; ins
Netz geht nur die Suche nach Metadaten und Covern, und nur die dafür nötigen Angaben.

![Tonspur mit drei Dateien in der Warteschlange](docs/screenshots/export@1x.png)

## Was Tonspur kann

- **Konvertieren:** Audio- und Videodateien nach MP3, M4A, OGG (128, 192 oder 320 kbit/s),
  WAV oder FLAC, mehrere Dateien gleichzeitig. Vorhandene Dateien werden nie
  überschrieben; die neue bekommt „ (1)“, „ (2)“ usw.
- **Vorhören:** Wellenform mit Wiedergabe. Zu hören ist die Datei so, wie sie exportiert
  wird, also mit Schnitt, Tempo, Normalisierung und Gesangsentfernung.
- **Schneiden:** zwei Marken in der Wellenform legen Anfang und Ende fest. Aus einem Teil
  lässt sich ein Ausschnitt als eigene Zeile anlegen, auch mehrere aus derselben Datei.
- **Lautstärke normalisieren:** auf −14 LUFS nach EBU R128, ohne die Dynamik zu verändern.
- **Tempo:** 0,50× bis 2,00× wie bei einem Tonband; die Tonhöhe ändert sich mit.
- **Gesang entfernen:** Auslöschung des Mittenkanals, nur bei Stereodateien.
- **Metadaten und Cover:** Interpret, Titel, Album, Jahr und Cover werden aus der Quelle
  übernommen, lassen sich bearbeiten oder online suchen (MusicBrainz, Cover Art Archive,
  mit eigenem Key auch AcoustID).
- **Einstellungen je Datei:** jede Zeile der Warteschlange hat ihr eigenes Format und ihre
  eigenen Einstellungen; „Auf alle anwenden“ überträgt sie auf alle.
- **Kommandozeile:** alles, was die Oberfläche kann, geht auch mit `tonspur`.

## Installation

1. `Tonspur-1.0.0-Setup.exe` ausführen. Die Installation gilt nur für das eigene
   Benutzerkonto und braucht keine Administratorrechte.
2. Bei Bedarf im Installer ankreuzen: eine Desktop-Verknüpfung und „Kommandozeile
   tonspur zum PATH hinzufügen“. Beides ist standardmäßig aus.
3. Tonspur über das Startmenü starten.

ffmpeg, ffprobe und fpcalc sind im Paket enthalten und müssen nicht eigens installiert
werden. Deinstalliert wird über „Apps“ in den Windows-Einstellungen; die eigenen
Einstellungen (zuletzt benutztes Format, Zielordner) bleiben dabei erhalten.

### Kommandozeile

Mit dem PATH-Eintrag steht `tonspur` in jeder neu geöffneten Konsole bereit, sonst liegt
`tonspur.exe` im Installationsordner (`%LOCALAPPDATA%\Programs\Tonspur`).

```powershell
tonspur convert "Konzert.mp4" --format mp3 --quality 192
tonspur convert "Musik" --format flac --normalize --out "D:\Fertig"
tonspur convert "Lied.wav" --format mp3 --start 0:41 --end 3:28 --clip
tonspur --help
```

Für die Suche über AcoustID muss ein eigener API-Key in der Umgebungsvariable
`TONSPUR_ACOUSTID_KEY` stehen. Ohne Key läuft nur die Textsuche.

## Entwicklung

Voraussetzungen: Windows 11, [uv](https://docs.astral.sh/uv/) und die drei Programme
`ffmpeg.exe`, `ffprobe.exe` und `fpcalc.exe` im Ordner `vendor/` (nicht im Repository).

```powershell
uv sync                                   # Umgebung und Abhängigkeiten
uv run tonspur-gui                        # Oberfläche starten
uv run tonspur --help                     # Kommandozeile
uv run pytest                             # alle Tests (ohne Online-Tests)
uv run pytest -m "not slow"               # schneller Lauf
uv run ruff check --fix . ; uv run ruff format .
uv run mypy
```

Der Code liegt in `src/tonspur/`: `core/` enthält die gesamte Logik ohne Qt, `gui/` die
PySide6-Oberfläche, `cli.py` die Kommandozeile. Die Gestaltung ist in `docs/design.md`
beschrieben, die Regeln für die Arbeit am Projekt stehen in `CLAUDE.md`.

## Build

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` braucht zusätzlich [Inno Setup 6](https://jrsoftware.org/isinfo.php) und
bricht beim ersten Fehler ab. Die Schritte:

1. `uv sync`, dann ruff, mypy und pytest.
2. PyInstaller baut nach `packaging/tonspur.spec` den Ordner `dist\Tonspur` mit
   `tonspur-gui.exe` (ohne Konsole) und `tonspur.exe` (Kommandozeile).
3. `packaging/smoke_test.py` prüft die gebauten Programme. Dabei erscheint kurz das
   Fenster von Tonspur.
4. Inno Setup packt daraus nach `packaging/tonspur.iss` den Installer
   `dist\Tonspur-<Version>-Setup.exe`.

Die Versionsnummer steht nur in `pyproject.toml`. Das Icon wird gezeichnet
(`src/tonspur/gui/icon.py`); nach einer Änderung schreibt
`uv run python -m tonspur.gui.icon packaging/tonspur.ico docs/icon.png` die Dateien neu.

## Lizenzen

Tonspur steht unter der GNU General Public License, Version 3 oder neuer
(GPL-3.0-or-later); der Text liegt in [LICENSE](LICENSE). Der Installer enthält außerdem
Software und Schriften Dritter: FFmpeg (GPL 3), Chromaprint (LGPL 2.1), Qt und PySide6 (LGPL 3),
IBM Plex (OFL 1.1), Mutagen (GPL 2 oder neuer), HTTPX (BSD) und Python (PSF). Die
Lizenztexte liegen in `packaging/licenses/` und nach der Installation im Ordner
`licenses` des Installationsordners.

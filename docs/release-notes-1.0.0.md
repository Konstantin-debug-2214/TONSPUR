Tonspur ist eine Desktop-App für Windows 11, die Audiodateien zwischen MP3, M4A, OGG, WAV und FLAC umwandelt und den Ton aus Videos extrahiert. Alles läuft lokal, Dateien werden nie hochgeladen.

## Funktionen

- **Konvertieren:** Audio- und Videodateien nach MP3, M4A, OGG (128, 192 oder 320 kbit/s), WAV oder FLAC, mehrere Dateien gleichzeitig. Vorhandene Dateien werden nie überschrieben.
- **Vorhören:** Wellenform mit Wiedergabe; zu hören ist die Datei so, wie sie exportiert wird.
- **Schneiden:** zwei Marken legen Anfang und Ende fest. Ausschnitte lassen sich als eigene Zeilen anlegen, auch mehrere aus derselben Datei.
- **Lautstärke normalisieren:** auf −14 LUFS nach EBU R128, ohne die Dynamik zu verändern.
- **Tempo:** 0,50× bis 2,00× wie bei einem Tonband; die Tonhöhe ändert sich mit.
- **Gesang entfernen:** Auslöschung des Mittenkanals, nur bei Stereodateien.
- **Metadaten und Cover:** werden aus der Quelle übernommen und lassen sich bearbeiten; auf Wunsch sucht die Online-Suche sie bei MusicBrainz und im Cover Art Archive (mit eigenem Key auch bei AcoustID).
- **Einstellungen je Datei:** jede Zeile der Warteschlange hat ihr eigenes Format und ihre eigenen Einstellungen.
- **Kommandozeile:** `tonspur` bietet alle Verarbeitungsfunktionen (Konvertieren, Schneiden, Tempo, Gesangsentfernung, Normalisierung, Tags, Cover, Online-Suche); Vorschau, Wiedergabe und Warteschlange gibt es nur in der Oberfläche.

## Datenschutz

Die Online-Suche ist optional und **standardmäßig ausgeschaltet**; eingeschaltet wird sie mit dem Schalter „ONLINE-SUCHE“ in der Fußzeile. Eingeschaltet sendet sie nur Interpret und Titel bzw. den Dateinamen (mit AcoustID-Key zusätzlich einen akustischen Fingerabdruck), nie die Audiodatei. Ausgeschaltet stellt die Oberfläche keine Verbindung zum Internet her; die Kommandozeile geht nur online, wenn --lookup oder tonspur lookup ausdrücklich aufgerufen wird. Keine Konten, keine Telemetrie, keine Update-Prüfung.

## Installation

`Tonspur-1.0.0-Setup.exe` herunterladen und ausführen. Die Installation gilt nur für das eigene Benutzerkonto und braucht keine Administratorrechte. Desktop-Verknüpfung und der PATH-Eintrag für die Kommandozeile sind Optionen im Installer (standardmäßig aus). ffmpeg, ffprobe und fpcalc sind enthalten.

Der Installer ist nicht signiert; Windows SmartScreen kann deshalb beim ersten Start warnen.

`Tonspur-1.0.0-Setup.exe`: 71 MB (74 455 399 Bytes)

SHA-256 der Setup-Datei: `c75680913ecb9a6729e81cf8f60a0452cf9a05ce7514d770732a72f321976e9a`

## Lizenz

Tonspur ist freie Software unter der GNU General Public License, Version 3 oder neuer (GPL-3.0-or-later). Der Lizenztext liegt nach der Installation als `licenses\Tonspur-LICENSE.txt` bei, die Lizenzen der mitgelieferten Software (FFmpeg, Chromaprint, Qt/PySide6, IBM Plex, Mutagen, HTTPX, Python) im selben Ordner `licenses`.

Tonspur ist eine Desktop-App für Windows 11, die Audio aus Videos extrahiert und zwischen MP3, M4A, OGG, WAV und FLAC konvertiert. Alles läuft lokal; ins Netz geht nur die Suche nach Metadaten und Covern.

## Funktionen

- **Konvertieren:** Audio- und Videodateien nach MP3, M4A, OGG (128, 192 oder 320 kbit/s), WAV oder FLAC, mehrere Dateien gleichzeitig. Vorhandene Dateien werden nie überschrieben.
- **Vorhören:** Wellenform mit Wiedergabe; zu hören ist die Datei so, wie sie exportiert wird.
- **Schneiden:** zwei Marken legen Anfang und Ende fest. Ausschnitte lassen sich als eigene Zeilen anlegen, auch mehrere aus derselben Datei.
- **Lautstärke normalisieren:** auf −14 LUFS nach EBU R128, ohne die Dynamik zu verändern.
- **Tempo:** 0,50× bis 2,00× wie bei einem Tonband; die Tonhöhe ändert sich mit.
- **Gesang entfernen:** Auslöschung des Mittenkanals, nur bei Stereodateien.
- **Metadaten und Cover:** werden aus der Quelle übernommen, lassen sich bearbeiten oder online suchen (MusicBrainz, Cover Art Archive, mit eigenem Key auch AcoustID).
- **Einstellungen je Datei:** jede Zeile der Warteschlange hat ihr eigenes Format und ihre eigenen Einstellungen.
- **Kommandozeile:** alles, was die Oberfläche kann, geht auch mit `tonspur`.

## Installation

`Tonspur-1.0.0-Setup.exe` herunterladen und ausführen. Die Installation gilt nur für das eigene Benutzerkonto und braucht keine Administratorrechte. Desktop-Verknüpfung und der PATH-Eintrag für die Kommandozeile sind Optionen im Installer (standardmäßig aus). ffmpeg, ffprobe und fpcalc sind enthalten.

Der Installer ist nicht signiert; Windows SmartScreen kann deshalb beim ersten Start warnen.

SHA-256 der Setup-Datei: `6eeda5599c6ff8000eaf07bf2d9708a86a144c46dd48bee4cece3ce84bb1b565`

Die Lizenzen der mitgelieferten Software (FFmpeg, Chromaprint, Qt/PySide6, IBM Plex, Mutagen, HTTPX, Python) liegen nach der Installation im Ordner `licenses`.

# Tonspur

Windows-11-Desktop-App (Python, PySide6) zum Extrahieren von Audio aus Videos und
zum Konvertieren zwischen MP3, WAV, FLAC, M4A und OGG. Läuft rein lokal; Netzwerk
nur für die Metadaten- und Cover-Suche (MusicBrainz, AcoustID, Cover Art Archive).

## Befehle

- `uv sync` – Umgebung und Abhängigkeiten installieren
- `uv run tonspur-gui` – GUI starten
- `uv run tonspur --help` – CLI
- `uv run pytest` – alle Tests (ohne Online-Tests, parallel; `-n 0` für einen seriellen Lauf)
- `uv run pytest -m "not slow"` – schneller Lauf ohne die teuren Kombinationen
- `uv run pytest -m online -n 0` – echte Anfragen an MusicBrainz, Cover Art Archive und
  (mit gesetztem Key) AcoustID
- `uv run ruff check --fix . && uv run ruff format .` – Lint und Format
- `uv run mypy` – Typprüfung

Nach jeder Änderung ruff, mypy und pytest laufen lassen und alle Fehler beheben,
bevor du die Aufgabe als erledigt meldest. Zwischendurch genügt
`uv run pytest -m "not slow"`; vor jedem Commit läuft der volle `uv run pytest`.

## Vorgehen

Zuerst `core` und CLI (Konvertierung, Batch, Normalisierung) mit Tests zuverlässig
machen, danach die GUI nach `docs/design.md` bauen.

## Architektur (verbindlich)

```
src/tonspur/
├─ core/     # gesamte Logik: reines Python + ffmpeg-Aufrufe
├─ gui/      # PySide6-Oberfläche
└─ cli.py    # dünne Kommandozeile auf core
```

- **`core` und `cli` importieren niemals PySide6/Qt.** Ruff erzwingt das über
  Regel TID251; freigegeben ist Qt nur in `src/tonspur/gui/` und `tests/gui/`.
- Abhängigkeiten zeigen nur nach innen: `gui → core`, `cli → core`, nie umgekehrt.
- `gui` enthält keine Audio-Logik, sondern ruft öffentliche Funktionen aus `core` auf.
- Alles, was die GUI kann, muss auch über die CLI gehen. Die CLI (bzw. `tonspur.core`)
  ist die spätere Schnittstelle zu ProjectForge.
- Lange Operationen (Konvertieren, Messen, Online-Suche, Wellenform berechnen) laufen nie
  im GUI-Thread. `core` meldet Fortschritt über Callbacks; die GUI übersetzt sie in
  Qt-Signale.
- Jeder Job ist abbrechbar (Cancel-Token). Der ffmpeg-Prozess wird dabei sauber
  beendet, halbfertige Ausgabedateien werden gelöscht.

### Geplante core-Module

| Modul | Aufgabe |
|---|---|
| `ffmpeg.py` | Binaries finden (`vendor/`, im Bundle neben der exe, sonst PATH), Prozesse starten, Fortschritt über `-progress pipe:1` lesen |
| `probe.py` | ffprobe auswerten: Streams, Dauer, Tags, eingebettetes Cover |
| `formats.py` | Zielformate und Qualitätsstufen als Daten (Codec, Container, Bitrate/Qualität) |
| `convert.py` | Extraktion, Konvertierung, Trimmen, Tape-Effekt, Gesangsentfernung als Filterkette |
| `normalize.py` | Lautheit nach EBU R128, zweistufig: mit `loudnorm` messen, dann eine konstante Verstärkung per `volume`, begrenzt durch den True Peak |
| `jobs.py` | Job-Queue, parallele Ausführung, Fortschritt, Abbruch, Gesamtstatus der Warteschlange |
| `waveform.py` | Pegelspitzen für die Wellenform aus dekodiertem Audio berechnen |
| `preview.py` | Vorschau-Audio als PCM mit derselben Filterkette wie der Export (Wiedergabe macht die GUI) |
| `metadata.py` | Tags lesen und schreiben mit mutagen |
| `cover.py` | Cover lesen und einbetten |
| `lookup.py` | MusicBrainz, AcoustID, Cover Art Archive |

### GUI-Module

| Modul | Aufgabe |
|---|---|
| `theme.py` | Farb-Tokens, Textstile, Maße, Stylesheet, Laden der Schriften aus `gui/fonts/` |
| `widgets.py` | selbst gezeichnete Bausteine (Pillen, runde Knöpfe, Schalter, Tempo-Drehregler, Symbole) |
| `session.py` | Bindeglied zu `core`: `JobQueue`, Metadaten je Datei, Online-Suche; Ergebnisse der Worker-Threads kommen als Qt-Signale im GUI-Thread an |
| `settings.py` | zuletzt gewählte Export-Einstellungen über `QSettings` merken und beim Start wiederherstellen (erster Start: MP3/320) |
| `queue_panel.py`, `file_panel.py`, `export_tab.py`, `metadata_tab.py` | die Bereiche des Fensters |
| `window.py`, `app.py` | Hauptfenster (Titelleistenfarbe, Info-Feld) und Einstieg |

- Die Einstellungen des Reiters „Export“ (Format, Qualität, Normalisieren, Tempo) gelten
  für alle Dateien der Warteschlange; Tags und Cover gelten je Datei.
- Die Mindestgröße 1200 × 660 schließt die Titelleiste ein; der Fensterinhalt ist
  mindestens 1200 × 628 (`theme.TITLE_BAR_HEIGHT`).

## Fachliche Regeln

- **Filterkette:** Trimmen → Tape-Effekt → Gesangsentfernung → Normalisierung.
  Die `loudnorm`-Messung läuft auf dem bereits bearbeiteten Signal, nicht auf der Quelle.
- **Normalisierung verändert nie die Dynamik:** angewendet wird nur eine konstante
  Verstärkung per `volume`, nicht `loudnorm` im zweiten Durchgang (das komprimiert
  trotz `linear=true` still, wenn die Spitzen das Ziel verhindern oder der gemessene
  Dynamikumfang 0 ist). Würden die Spitzen −1 dBTP überschreiten, bleibt die Datei
  leiser als −14 LUFS und der Aufrufer bekommt einen Hinweis.
- **Tape-Effekt:** Tempo und Tonhöhe ändern sich gemeinsam:
  `asetrate=<rate*faktor>,aresample=<rate>`. Nicht `atempo` verwenden, das hält die
  Tonhöhe. Gilt für Vorschau und Export. Bereich 0,50–2,00×.
- **Vorschau:** dieselbe Filterkette wie der Export, über `preview.py` als PCM dekodiert.
  Den Tape-Effekt nicht über die Abspielgeschwindigkeit eines Players nachbilden.
- **Wellenform:** Pegelspitzen aus mono dekodiertem Audio mit niedriger Abtastrate
  berechnen, im Hintergrund, pro Datei zwischenspeichern. Die Schnittmarken liefern
  Start- und Endzeit für das Trimmen.
- **Gesangsentfernung:** Center-Kanal-Auslöschung (L−R) per `pan`-Filter. Nur für
  Stereoquellen; bei Mono einen Hinweis zurückgeben statt eines Ergebnisses.
  Keine KI-basierte Stem-Trennung.
- **Tags:** Interpret, Titel, Album, Jahr und Cover der Quelle werden beim Konvertieren
  übernommen, auch aus Videos. Gelesen wird mit mutagen, was mutagen nicht kennt (MKV,
  INFO-Chunk von WAV) kommt aus ffprobe. Manuelle Werte ersetzen einzelne Felder, ein
  leerer Wert löscht das Feld. ffmpeg kopiert keine Metadaten selbst (`-map_metadata -1`),
  sonst landen Container-Reste wie `major_brand` in der Datei; nur Albuminterpret,
  Genre, Track, CD, Komponist und der unsynchronisierte Liedtext (ID3 `USLT`, Vorbis
  `LYRICS`, MP4 `©lyr`, per mutagen) werden zusätzlich durchgereicht. Kommentare nicht.
- **Cover:** einbetten in MP3 (ID3 `APIC`), FLAC (Picture-Block), M4A (`covr`) und
  OGG (`METADATA_BLOCK_PICTURE`). Bei WAV nicht einbetten, sondern dem Aufrufer einen
  Hinweis zurückgeben, der die Zieldatei nennt. Quellen: Cover der Quelldatei, Online-Suche oder eigenes Bild.
- **Status der Warteschlange:** `jobs.py` liefert einen Gesamtstatus: bereit,
  analysiert (nach dem Hinzufügen), konvertiert (n von m), fertig, Fehler (Anzahl).
  Bei einem Fehler wird zusätzlich der betroffene Job markiert.
- **MusicBrainz:** aussagekräftigen User-Agent mit Kontaktangabe setzen, höchstens
  eine Anfrage pro Sekunde. Ist der Dienst nicht erreichbar, bleiben die Tags der
  Quelldatei erhalten und die GUI zeigt nur im Reiter „Metadaten & Cover“ einen Hinweis.
  Der Gesamtstatus der Warteschlange bleibt davon unberührt: der Job wird fertig und
  trägt den Hinweis „MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen.“
- **Online-Suche:** `lookup.py` sucht nach Interpret/Titel der Tags, ohne Titel-Tag nach
  dem Dateinamen, und liefert Treffer mit Trefferwert 0–100 zur Auswahl. Automatisch
  übernommen (`convert --lookup`) wird nur der beste Treffer ab `AUTO_APPLY_SCORE` (90);
  manuelle Werte und ein eigenes Cover haben Vorrang. Cover kommen vom Cover Art Archive
  (Front, 500 px). Alle Anfragen laufen über den gemeinsamen `default_service()`, damit
  das Limit auch bei parallelen Jobs gilt.
- **AcoustID:** braucht einen API-Key und `fpcalc`, das wie ffmpeg mitgeliefert wird. Der
  Key kommt aus der Umgebungsvariable `TONSPUR_ACOUSTID_KEY` (später zusätzlich aus der
  Benutzerkonfiguration), nie ins Repo, nie in Logs, Ausgaben oder URLs (er steht nur im
  POST-Body). Ohne Key läuft nur die Textsuche, ohne Fehler. Die Abfrage läuft direkt über
  httpx, ohne pyacoustid.
- **Parallelität:** mehrere ffmpeg-Prozesse gleichzeitig über `concurrent.futures`;
  Anzahl konfigurierbar, Standardwert orientiert sich an `os.cpu_count()`.
- **Version:** einzige Quelle ist `pyproject.toml`. Die GUI liest sie über
  `importlib.metadata.version("tonspur")` für den Info-Knopf.

## Konventionen

- Python 3.12+, Typ-Hints überall, `pathlib.Path` statt String-Pfaden.
- Bezeichner und Kommentare auf Englisch, UI-Texte auf Deutsch.
- ffmpeg immer mit Argumentliste aufrufen, nie `shell=True`. Unter Windows
  `creationflags=subprocess.CREATE_NO_WINDOW` setzen, damit keine Konsolenfenster
  aufpoppen. Pfade mit Umlauten und Leerzeichen mittesten.
- Kein `print` in `core`, sondern `logging`.
- `core` wirft eigene Exceptions (Basisklasse `TonspurError`); GUI und CLI zeigen sie
  verständlich an.
- Gestaltung ist verbindlich in `docs/design.md` beschrieben, Referenzbilder liegen in
  `docs/design/`. Vor jeder GUI-Arbeit lesen.
- Farben, Schriften und Abstände stehen zentral in `gui/theme.py`; keine Inline-Styles
  in einzelnen Widgets.
- Keine neuen Abhängigkeiten ohne Rückfrage.

## Tests

- Testaudio wird in Fixtures per ffmpeg erzeugt
  (z. B. `-f lavfi -i sine=frequency=440:duration=2`), keine großen Mediendateien im Repo.
- Tests, die ffmpeg brauchen, tragen den Marker `ffmpeg` und werden übersprungen,
  wenn es nicht gefunden wird.
- Netzwerkaufrufe werden gemockt. Echte Online-Tests tragen den Marker `online` und
  laufen nur mit `uv run pytest -m online` (übersprungen in `tests/conftest.py`, solange
  `-m` sie nicht nennt).
- Teure Kombinationen tragen den Marker `slow`. Von jeder Prüfung bleibt mindestens
  ein Fall ohne `slow`, damit der schnelle Lauf jedes Verhalten einmal abdeckt.
- Layout-Prüfung: Fenster mit `QWidget.grab()` als PNG speichern und mit den
  Referenzbildern in `docs/design/` vergleichen, auch mit `QT_SCALE_FACTOR=1.5`.
  `uv run python tests/gui/screenshots.py docs/screenshots` schreibt die Bilder (mit
  `QT_SCALE_FACTOR=1.5` ein zweites Mal); die Tests in `tests/gui/` rufen dasselbe Skript
  für beide Skalierungen auf und prüfen mit `support.layout_problems`, dass nichts
  abgeschnitten ist und keine Scrollbar erscheint.
- GUI-Tests laufen ohne sichtbares Fenster (`QT_QPA_PLATFORM=offscreen`) und ohne
  pytest-qt; Online-Suche über `support.FakeLookup`. Auf das warten, was das Fenster
  zeigt (`wait_until`), nicht auf den Zustand der Queue: die Signale kommen später an.

## Externe Binaries

`ffmpeg.exe`, `ffprobe.exe` und später `fpcalc.exe` liegen lokal in `vendor/` und sind
gitignored. Packaging (PyInstaller + Inno Setup) kommt später; bis dahin nichts dafür
vorbauen.

## Offene Entscheidungen

Derzeit keine.

### Erledigt

- Zielpegel der Normalisierung (entschieden am 11.11.2026): −14 LUFS integriert,
  True Peak −1 dBTP, Messung nach EBU R128 mit `loudnorm`. Steht als Konstanten
  `TARGET_LUFS` und `TARGET_TRUE_PEAK` in `normalize.py`.

## Nicht im Umfang

CD-Rippen, Explorer-Rechtsklick-Integration, KI-basierte Stem-Trennung, weitere
Zielformate, Direktlink-Leiste, Video-Downloads aus dem Netz.

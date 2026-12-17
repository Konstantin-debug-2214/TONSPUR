# Tonspur

Windows-11-Desktop-App (Python, PySide6) zum Extrahieren von Audio aus Videos und
zum Konvertieren zwischen MP3, WAV, FLAC, M4A und OGG. Läuft rein lokal; Netzwerk
nur für die optionale, standardmäßig ausgeschaltete Metadaten- und Cover-Suche
(MusicBrainz, AcoustID, Cover Art Archive).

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
- `powershell -ExecutionPolicy Bypass -File build.ps1` – Installer bauen (siehe „Build und
  Installer“)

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
- Die CLI bietet alle Verarbeitungsfunktionen (Konvertieren, Schneiden, Tempo,
  Gesangsentfernung, Normalisierung, Tags, Cover, Online-Suche); Vorschau, Wiedergabe und
  Warteschlangenverwaltung gibt es nur in der GUI. Jede neue Verarbeitungsfunktion muss
  auch über die CLI gehen; reine Bedienfunktionen der Oberfläche nicht. Die CLI (bzw.
  `tonspur.core`) ist die spätere Schnittstelle zu ProjectForge.
- Lange Operationen (Konvertieren, Messen, Online-Suche, Wellenform berechnen) laufen nie
  im GUI-Thread. `core` meldet Fortschritt über Callbacks; die GUI übersetzt sie in
  Qt-Signale.
- Jeder Job ist abbrechbar (Cancel-Token). Der ffmpeg-Prozess wird dabei sauber
  beendet, halbfertige Ausgabedateien werden gelöscht. Wird abgebrochen, bevor
  `run_ffmpeg`/`pipe_ffmpeg` zurückkehren, gilt der Lauf immer als abgebrochen, auch wenn
  ffmpeg schon von selbst fertig war (sonst landet z. B. eine aufgegebene Vorschau im
  Cache).

### Geplante core-Module

| Modul | Aufgabe |
|---|---|
| `ffmpeg.py` | Binaries finden (`vendor/`, im gebauten Paket stattdessen `_internal/bin`, sonst PATH), Prozesse starten, Fortschritt über `-progress pipe:1` lesen |
| `probe.py` | ffprobe auswerten: Streams, Dauer, Tags, eingebettetes Cover |
| `formats.py` | Zielformate und Qualitätsstufen als Daten (Codec, Container, Bitrate/Qualität) |
| `convert.py` | Extraktion, Konvertierung, Trimmen, Tape-Effekt, Gesangsentfernung als Filterkette |
| `normalize.py` | Lautheit nach EBU R128, zweistufig: mit `loudnorm` messen, dann eine konstante Verstärkung per `volume`, begrenzt durch den True Peak |
| `jobs.py` | Job-Queue, parallele Ausführung, Fortschritt, Abbruch, Gesamtstatus der Warteschlange; Ausschnitte als eigene Jobs unter ihrem Original (`add_clip`, `JobSnapshot.parent`) |
| `waveform.py` | Pegelspitzen für die Wellenform aus mono dekodiertem Audio (8 kHz, über `ffmpeg.pipe_ffmpeg`), Cache je Datei (`WaveformCache`) |
| `preview.py` | Vorschau als PCM-Datei (s16le) mit derselben Filterkette wie der Export; Normalisierung nur als Verstärkungswert `Preview.gain_db` (`apply_gain` beim Abspielen). Wiedergabe macht die GUI |
| `metadata.py` | Tags lesen und schreiben mit mutagen |
| `cover.py` | Cover lesen und einbetten |
| `lookup.py` | MusicBrainz, AcoustID, Cover Art Archive |
| `about.py` | `app_version()`: die Version zur Laufzeit aus den Paket-Metadaten |
| `i18n.py` | Übersetzungen mit gettext: Kataloge `tonspur/locale/<sprache>.po` (im Speicher übersetzt), Markierungen `_`, `ngettext`, `pgettext`, `N_`, `Message` (erst beim Anzeigen übersetzt), Wahl der Sprache, `decimal`/`Number` |

### GUI-Module

| Modul | Aufgabe |
|---|---|
| `theme.py` | Farb-Tokens, Textstile, Maße, Stylesheet, Laden der Schriften aus `gui/fonts/` |
| `widgets.py` | selbst gezeichnete Bausteine (Pillen, runde Knöpfe, Schalter, Tempo-Drehregler, Symbole) |
| `session.py` | Bindeglied zu `core`: `JobQueue`, je Datei Metadaten, Schnitt und Wellenform, Online-Suche, Rendern der Vorschau; Ergebnisse der Worker-Threads kommen als Qt-Signale im GUI-Thread an |
| `waveform_view.py` | Wellenform mit zwei ziehbaren Schnittmarken, Wiedergabelinie und Zeitanzeige, Zeitleiste darunter |
| `player.py` | spielt die PCM-Vorschau über QtMultimedia (`QAudioSink`) ab und meldet die Position in Sekunden der Quelldatei |
| `settings.py` | zuletzt gewählte Export-Einstellungen (Format, Qualität, Normalisieren, Gesang entfernen, Tempo), Zielordner, Schalter „Online-Suche“ und Sprache der Oberfläche über `QSettings` merken und beim Start wiederherstellen (erster Start: MP3/320, Online-Suche aus, Sprache SYSTEM) |
| `language.py` | Sprachwechsel der Oberfläche: Tonspurs Texte und die Qt-Übersetzungen (`install_qt_translations`, `switch_language`) |
| `queue_panel.py`, `file_panel.py`, `export_tab.py`, `metadata_tab.py` | die übrigen Bereiche des Fensters |
| `shell.py` | Übergabe an die Windows-Shell: fertige Datei im Explorer zeigen (`explorer /select,`), Datei in den Papierkorb verschieben |
| `icon.py` | das gezeichnete App-Icon für Fenster und Taskleiste; schreibt es auch als `.ico` und PNG |
| `window.py`, `app.py` | Hauptfenster (Titelleistenfarbe, Einstellungs- und Info-Feld, Sprachwechsel, Zielordner) und Einstieg |

- Die Einstellungen des Reiters „Export“ (Format, Qualität, Normalisieren, Gesang
  entfernen, Tempo) gehören wie Tags, Cover und Schnittmarken zur Zeile (Original oder
  Ausschnitt): `Session.options_for(job_id)`, geändert über `set_job_options`,
  „Auf alle anwenden“ über `apply_to_all`. `Session.options` sind die zuletzt benutzten
  Werte; neu hinzugefügte Dateien beginnen damit, und nur sie werden per `QSettings`
  gemerkt. Ein neuer Ausschnitt übernimmt die Einstellungen seines Originals. Der Zielordner der Fußzeile (`Session.out_dir`, None = neben dem Original)
  gilt für alle Zeilen und wird ebenfalls gemerkt.
- Eine fertige Zeile wird wieder konvertierbar (`JobQueue.reopen`), sobald sich eine ihrer
  Export-Einstellungen oder eine Schnittmarke ändert oder ihre Datei gelöscht wurde.
- Entfernen (`JobQueue.remove`, `Session.remove`) bricht eine laufende Konvertierung der
  Zeile ab und nimmt bei einem Original die Ausschnitte mit; Dateien bleiben.
  „Warteschlange leeren“ (Zeilenmenü, `MainWindow.clear_queue`, `Session.clear`) entfernt
  so alle Zeilen, immer nach Rückfrage. Gelöscht
  wird nur eine Datei, die die Zeile selbst erzeugt hat, nach Rückfrage und in den
  Papierkorb (`shell.move_to_trash`, `QFile.moveToTrash`), nie eine Quelldatei.
- Eine Zeile merkt sich die Dateien, die sie erzeugt hat (`Session.outputs`). „Im Ordner
  zeigen“ und „Datei löschen“ gelten der zuletzt erzeugten, die noch existiert
  (`Session.last_output`), auch wenn die Zeile wieder wartet.
- Arbeitsanzeige: Hüpfende Punkte (`widgets.draw_dots` mit Phase, `QTimer`, 1 s je
  Durchlauf) heißen „arbeitet“ (Vorschau wird berechnet, Zeile wird analysiert), ruhende
  nur „wartet“. Eine fertige Zeile mit Hinweisen (`JobSnapshot.notices`) zeigt ! in
  `accent` statt ✓; Tooltip und Zeilenmenü nennen die Hinweise im Wortlaut, der
  Gesamtstatus bleibt FERTIG. Job-Ids werden nicht
  wiederverwendet; späte Meldungen zu entfernten Zeilen verwirft die Session.
- Schalter „ONLINE-SUCHE“ in der Fußzeile (`MainWindow.online_switch`,
  `MainWindow.set_online_search`, gemerkt per `QSettings`). **Standard aus**, auch für
  `Session()` und beim ersten Start mit leeren Einstellungen (Privacy by Default). Aus
  öffnet die GUI keine Netzwerkverbindung: `Session._start_search` ist der einzige Weg
  ins Netz und prüft den Schalter, der Status ist dann `LookupState.OFF`; der Reiter
  „Metadaten & Cover“ sperrt „Erneut suchen“ und hat keinen eigenen Schalter. Beim
  Ausschalten wird die laufende Suche abgebrochen (`FileMetadata.search_cancel`).
  Eingeschaltet werden die Dateien gesucht, die noch keine Suche hatten. Die
  GUI-Konvertierung sucht nie online. Die GUI-Test-Fixture `window` schaltet die
  (gefälschte) Suche ein.
- „Gesang entfernen“ wirkt nur auf Stereodateien; bei anderen zeigt der Reiter „Export“
  zusätzlich eine Hinweis-Pille (siehe Fachliche Regeln, Gesangsentfernung).
- Die Vorschau wird erst beim Abspielen gerendert und bleibt gültig, solange Datei, Schnitt,
  Tempo, Normalisieren und Gesang entfernen gleich bleiben. Ändert sich eines davon, stoppt
  die Wiedergabe; beim nächsten Start wird neu gerendert. Format und Qualität sind in der
  Vorschau nicht zu hören.
- Die Zeitleiste legt ihre Texte selbst aus (`Timeline.texts()`): nichts überlappt, die
  Position der Wiedergabelinie hat Vorrang, und die Zeiten stehen immer in der Reihenfolge
  ihrer Positionen (Regeln in `docs/design.md`).
- Alle Zeiten in der GUI (Schnitt, Wiedergabeposition) sind Sekunden der Quelldatei;
  `Preview.source_time()`/`preview_time()` rechnen um.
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
  Stereoquellen. Jede andere Quelle (Mono, mehr als zwei Kanäle) wird ohne den Effekt
  konvertiert und das Ergebnis trägt einen Hinweis („Mono: Gesang entfernen nicht möglich,
  Lied.wav ohne Effekt konvertiert.“); das gilt gleich für `convert()`, CLI, GUI und
  Vorschau. Es gibt keinen fertigen Job ohne Ausgabedatei. Keine KI-basierte Stem-Trennung.
- **Ausschnitte:** ein Ausschnitt ist ein eigener Job auf derselben Quelldatei mit eigenem
  Start/Ende (`JobQueue.add_clip`, ohne zweite Analyse, in `jobs()` direkt unter dem
  Original). `ExportSettings.clip` bzw. `convert(clip=True)` (CLI: `--clip`) benennt das
  Ergebnis „<Original> – Ausschnitt 00.10–00.31.<ext>“ (`convert.clip_stem`, Zeiten der
  Quelle beim Konvertieren). In der GUI übernimmt er Tags und Cover des Originals beim
  Anlegen (`Session.add_clip`), teilt dessen Wellenform und ist danach unabhängig.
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
- **Datenschutz:** Audio wird nur lokal verarbeitet, nie hochgeladen. Netzwerk nur in
  `core/lookup.py` (httpx) und nur zu MusicBrainz, AcoustID und Cover Art Archive; dessen
  Bilder liegen beim Internet Archive, die Weiterleitung nach `archive.org` (und dessen
  Speicher-Hosts) ist erlaubt. Ein Event-Hook (`lookup._check_request`) prüft jede Anfrage
  samt Weiterleitung gegen `lookup.host_allowed` (nur HTTPS, nur diese Hosts) und gegen
  den Abbruch: Das Cancel-Event reist als Request-Extension mit, die httpx in jede
  Weiterleitung übernimmt. Ein einziger `httpx.Client` je `LookupService`, kein Client
  pro Anfrage, kein Thread. `_send` folgt Weiterleitungen selbst (Körper einer
  Weiterleitung wird nicht gelesen, höchstens 5) und liest jede Antwort per Streaming
  blockweise (`_read`).
  **Weiterleitungen sind an den Dienst gebunden** (`REDIRECT_TARGETS`,
  `redirect_allowed`), nicht nur an die globale Freigabeliste: MusicBrainz nur zu
  `musicbrainz.org`, Cover Art Archive nur zu `coverartarchive.org` und `archive.org`
  samt Unterdomains, immer nur HTTPS. AcoustID folgt keiner Weiterleitung, denn der
  POST-Body trägt den API-Key; jede andere Weiterleitung gilt als „nicht erreichbar“
  (`RedirectNotAllowedError`). Sicherheitsnetz `_without_secrets`: Bei jedem Hostwechsel
  geht die Anfrage als GET ohne Body und ohne `Authorization`, `Proxy-Authorization` und
  `Cookie` raus, auch wenn 307/308 Methode und Body behalten wollen. Ein neuer Dienst
  bekommt einen eigenen Eintrag in `REDIRECT_TARGETS` (oder bewusst keinen).
  Garantierte Grenzen je Anfrage samt Weiterleitungen:
  - **Abbruch:** danach keine neue Anfrage und keine Weiterleitung; eine eintreffende
    Antwort wird nach dem nächsten Datenblock verworfen.
  - **Gesamtdauer** `RESPONSE_DEADLINE` (30 s): geprüft vor jeder Anfrage bzw.
    Weiterleitung und nach jedem Datenblock. Dazwischen liegt höchstens eine Wartephase
    nach `REQUEST_TIMEOUT` (Verbindungsaufbau 5 s, Senden und jedes Warten auf Daten je
    10 s); das httpx-Zeitlimit allein begrenzt nur Pausen ohne Daten, nicht die Dauer.
  - **Größe:** `MAX_JSON_BYTES` (1 MB) für MusicBrainz und AcoustID, `MAX_COVER_BYTES`
    (10 MB) für Cover, gezählt nach dem Entpacken; eine größere `Content-Length` wird
    abgewiesen, bevor etwas gelesen wird.
  - **Nicht abgedeckt:** das Warten auf die Kopfzeilen einer Antwort. Die liest httpcore
    selbst; dort gilt nur das Zeitlimit je Wartephase, die Kopfzeilen sind auf 100 KB
    begrenzt (httpcore). Ein Server, der sie tröpfchenweise schickt, könnte eine Anfrage
    über 30 s hinaus verlängern; ohne Thread oder eigenen Netzwerk-Unterbau lässt sich
    das mit httpx nicht verhindern. Abgemildert dadurch, dass nur die freigegebenen
    Hosts erreichbar sind.
  Überschreitungen gelten als „nicht erreichbar“ (`ResponseLimitError` →
  `LookupUnavailableError`). ffmpeg und ffprobe lesen nur Dateien
  und Pipes (`ffmpeg.LOCAL_PROTOCOLS`, `-protocol_whitelist file,pipe` vor jeder
  Eingabe), damit eine als Audio getarnte Playlist nichts aus dem Netz lädt. Keine
  Telemetrie, keine Update-Prüfung, keine Konten. Gesendet werden nur Interpret/Titel bzw.
  der Dateiname ohne Ordner, mit AcoustID-Key Fingerabdruck und Dauer. Die CLI geht nur
  mit `--lookup` bzw. `tonspur lookup` ins Netz. `tests/test_privacy.py` und
  `tests/gui/test_online_switch.py` sichern das mit einer Netzwerksperre
  (`tests/network_guard.py`) bzw. einem lokalen Server ab; jede neue Verbindung braucht
  eine Rückfrage.
- **AcoustID:** braucht einen API-Key und `fpcalc`, das wie ffmpeg mitgeliefert wird. Der
  Key kommt aus der Umgebungsvariable `TONSPUR_ACOUSTID_KEY` (später zusätzlich aus der
  Benutzerkonfiguration), nie ins Repo, nie in Logs, Ausgaben oder URLs (er steht nur im
  POST-Body). Ohne Key läuft nur die Textsuche, ohne Fehler. Die Abfrage läuft direkt über
  httpx, ohne pyacoustid.
- **Parallelität:** mehrere ffmpeg-Prozesse gleichzeitig über `concurrent.futures`;
  Anzahl konfigurierbar, Standardwert orientiert sich an `os.cpu_count()`.
- **Version:** einzige Quelle ist `pyproject.toml`. Zur Laufzeit liest jede Stelle sie
  über `tonspur.core.about.app_version()` (Paket-Metadaten, `importlib.metadata`):
  Info-Knopf, `tonspur --version`, `tonspur-gui --version` (gibt die Version aus, ohne
  Fenster) und User-Agent der Online-Suche.

## Konventionen

- Python 3.12+, Typ-Hints überall, `pathlib.Path` statt String-Pfaden.
- Bezeichner und Kommentare auf Englisch, UI-Texte im Code auf Deutsch (Quellsprache)
  und immer über das Übersetzungssystem (siehe „Übersetzungen“).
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
- **Lizenz:** Tonspur steht unter GPL-3.0-or-later (`LICENSE`, `license` in
  `pyproject.toml`), wegen Mutagen und des mitgelieferten GPL-ffmpeg. Neue Abhängigkeiten
  und mitgelieferte Programme müssen GPL-kompatibel sein; vor dem Aufnehmen die Lizenz
  prüfen.

## Übersetzungen

`tonspur/core/i18n.py` (gettext aus der Standardbibliothek, Qt-frei) übersetzt core, CLI
und GUI gemeinsam. Quellsprache im Code ist Deutsch; jede weitere Sprache ist genau eine
Datei `src/tonspur/locale/<sprache>.po` (derzeit `en.po`) und braucht sonst nichts. Die
Kataloge werden beim Start im Speicher übersetzt, kompilierte `.mo`-Dateien gibt es nicht.

- **Jeder neue Text für den Nutzer läuft über das Übersetzungssystem**: Oberfläche,
  Tooltips, Menüs, Hinweise, Statuspillen, Fehlermeldungen aus `core`, Ausgaben und Hilfe
  der CLI. `_("…")` übersetzt, `ngettext("1 Datei", "{count} Dateien", n)` für
  Mehrzahl, `pgettext(context, "…")` für kurze mehrdeutige Texte, `N_("…")` markiert
  Konstanten, die erst beim Anzeigen mit `_(KONSTANTE)` übersetzt werden. Nie beim
  Import übersetzen. Muster mit benannten Feldern und `.format(...)`, keine f-Strings
  in `_()`, keine zusammengesetzten Satzteile (lieber zwei ganze Sätze). Dezimalzahlen
  über `i18n.decimal` (Komma bzw. Punkt).
- **Gespeicherte Texte erst beim Anzeigen übersetzen:** Fehlermeldungen (Exceptions aus
  `core`) und Hinweise von Jobs sind `Message("Muster {name}", name=…)`, nicht
  `_(…).format(…)`; sie werden bei jedem `str()` in der aktuellen Sprache gezeigt, Felder
  (auch andere Messages, `Number` für Dezimalzahlen) ebenso. So folgen auch Meldungen, die
  vor einem Sprachwechsel entstanden sind. Die GUI ruft `str()` erst beim Anzeigen auf und
  hält keine übersetzten Kopien fest.
- **Eine `Message` und ein `JobSnapshot` halten nie ein Exception-Objekt** (dessen
  Traceback bindet die Variablen jedes Frames): Eine `TonspurError` als Feld oder in
  `Message.of` wird durch ihre Message ersetzt und folgt weiter der Sprache, jede andere
  Exception sofort durch `str(exc)`. Unerwartete Fehler eines Jobs speichern einen fertigen
  Text mit Typname in der Meldung „Unerwarteter Fehler bei …“ (`jobs._unexpected_error`).
- **Texte der GUI:** feste Texte mit `widgets.translated(widget, N_("…"), tip=…,
  placeholder=…)` setzen, nicht mit `setText(_(…))`; `MainWindow.retranslate()` setzt sie
  beim Sprachwechsel neu. Texte, die vom Zustand abhängen, setzt ihr Besitzer neu (eine
  `retranslate`-Methode oder die vorhandene Auffrischung); neue Stellen dort eintragen.
  Selbst gezeichnete Texte übersetzen im `paintEvent`.
- Nicht übersetzt: TONSPUR, „TS · 1“, Namen der Dienste und Formate, Log-Meldungen
  (Englisch) und Dateinamen. Dateinamen von Ausschnitten folgen der Sprache
  („– Ausschnitt 00.10–00.31“, englisch „– Clip 00.10–00.31“).
- **Übersetzung gehört zur Definition of Done.** Nach jeder Textänderung
  `uv run python tests/i18n_catalog.py` (nimmt neue Texte mit leerer Übersetzung auf,
  entfernt verschwundene) und jede leere `msgstr` in `en.po` füllen. `tests/test_i18n.py`
  schlägt fehl, solange ein Text keine Übersetzung hat, Platzhalter nicht stimmen oder ein
  deutsch aussehendes Literal am Übersetzungssystem vorbeigeht. Neue Sprache:
  `uv run python tests/i18n_catalog.py fr`, dann übersetzen und `Plural-Forms` prüfen.
- **Sprache:** Reihenfolge `TONSPUR_LANG` (`de`/`en`), dann die Auswahl in den
  Einstellungen der GUI (⚙ → SPRACHE: SYSTEM, DEUTSCH, ENGLISH; `QSettings`
  `ui/language`), dann die Windows-Sprache, wenn es einen Katalog dafür gibt, sonst
  Englisch. **Die CLI kennt die Einstellung nicht**: Sie wählt mit `i18n.setup()` nur
  nach `TONSPUR_LANG` und Windows-Sprache; die GUI-Einstellung gilt nur für die
  Oberfläche (`gui.app.main` übergibt sie an `i18n.setup`).
- Die GUI wechselt die Sprache sofort, ohne Neustart (`MainWindow.set_language`):
  Texte, Tooltips, Menüs, Qt-Standarddialoge, auch Fehler und Hinweise fertiger Zeilen;
  laufende Konvertierungen laufen weiter. Ist `TONSPUR_LANG` gesetzt, wird die Auswahl
  nur gespeichert, und das Feld weist auf die Variable hin.
- Sprachnamen stehen immer in ihrer eigenen Sprache; jeder Katalog übersetzt dazu
  „DEUTSCH“ (Kontext „the name of this language …“) mit seinem eigenen Namen
  (`i18n.native_name`), so braucht auch die Auswahl keine Änderung im Code.
- Die GUI lädt zusätzlich die Qt-Übersetzungen (`qtbase`, `qtmultimedia`;
  `language.install_qt_translations`), damit Standarddialoge und das Menü eines
  Textfelds in derselben Sprache erscheinen. PyInstaller bündelt sie selbst, die `.po`-Dateien stehen
  in der Spec unter `datas`.
- Englische Texte sind amerikanisches Englisch. Großgeschriebene Überschriften und Pillen
  bleiben großgeschrieben; neue Texte in beiden Sprachen auf Platz prüfen (Screenshots).

## Definition of Done für Änderungen an der Oberfläche

Eine Änderung an der Oberfläche (neuer Reiter, neues oder verschobenes Bedienelement,
neuer Schalter, neuer Hinweis) ist erst fertig, wenn:

1. **Übersetzung:** alle neuen Texte über das Übersetzungssystem laufen und auf Englisch
   übersetzt sind (siehe „Übersetzungen“).
2. **Design und Screenshots:** `docs/design.md` nachgetragen ist und die Screenshots in
   beiden Sprachen neu erzeugt sind (`docs/screenshots/de/` und `en/`, siehe „Tests“).
3. **Onboarding:** jede neue oder geänderte Stelle der Oberfläche einen passenden oder
   geänderten Hinweis im Onboarding-Overlay bekommt. Solange das Overlay noch nicht
   gebaut ist, kommt stattdessen ein kurzer Eintrag in `docs/onboarding-notes.md`
   (Abschnitt „Elemente“): welches Element, wo, was der Nutzer darüber wissen muss.
   Geänderte Elemente dort nachziehen, entfernte streichen. Die Liste ist später die
   Grundlage für das Overlay.
4. **Hilfe/FAQ:** die Hilfe ergänzt ist, sobald sich aus der Änderung eine typische
   Nutzerfrage ergibt (etwa aus einem neuen Hinweis oder einer neuen Fehlermeldung).
   Solange es keine Hilfe in der App gibt, steht die Frage mit kurzer Antwort in
   `docs/onboarding-notes.md` unter „FAQ-Kandidaten“.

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
  `$env:TONSPUR_LANG="de"; uv run python tests/gui/screenshots.py docs/screenshots/de`
  schreibt die Bilder (mit `QT_SCALE_FACTOR=1.5` ein zweites Mal, ebenso mit `en` nach
  `docs/screenshots/en`; das README zeigt die englische Fassung). Die Tests in
  `tests/gui/` rufen dasselbe Skript für beide Sprachen und beide Skalierungen auf und
  prüfen mit `support.layout_problems`, dass nichts abgeschnitten ist und keine
  Scrollbar erscheint, in Englisch zusätzlich, dass kein sichtbarer Text deutsch ist
  (`support.visible_texts`, `i18n_catalog.untranslated`).
- Die Tests laufen auf Deutsch, egal in welcher Sprache Windows läuft
  (`tests/conftest.py` setzt `TONSPUR_LANG=de`); Tests einer anderen Sprache schalten mit
  `i18n.set_language` bzw. `TONSPUR_LANG` um, die Fixture `_german` stellt danach zurück.
  Tests des Sprachwechsels in der GUI entfernen `TONSPUR_LANG` (Fixture `free_choice` in
  `tests/gui/test_language_setting.py`), sonst hätte die Variable Vorrang.
- GUI-Tests laufen ohne sichtbares Fenster (`QT_QPA_PLATFORM=offscreen`) und ohne
  pytest-qt; Online-Suche über `support.FakeLookup`. Kein Test gibt Ton aus: die Fixture
  `sinks` ersetzt `player.create_sink` durch `support.FakeSink`, dessen Zeit nur über
  `advance()` vergeht. Auf das warten, was das Fenster
  zeigt (`wait_until`), nicht auf den Zustand der Queue: die Signale kommen später an.
  `wait_until` wartet höchstens 60 s, damit Tests auf einem ausgelasteten Rechner nicht
  zufällig scheitern; wer länger arbeitet (lange Konvertierung), gibt `timeout` an.

## Tests auf GitHub

`.github/workflows/tests.yml` läuft bei jedem Push und Pull Request auf `main` auf
`windows-latest`: Python 3.13 und uv (Versionen fest), `uv sync --locked`, dann ruff
check, ruff format --check, mypy und pytest (ohne Online-Tests, wie lokal), GUI-Tests mit
`QT_QPA_PLATFORM=offscreen`. ffmpeg, ffprobe (gyan.dev-Build) und fpcalc kommen in
derselben Version wie lokal nach `vendor/`, per SHA-256 geprüft und gecacht; beim
Versionswechsel URL, Prüfsumme und Version im Workflow anpassen. `TONSPUR_REQUIRE_BINARIES=1`
lässt den Lauf scheitern statt die ffmpeg- und fpcalc-Tests zu überspringen. pytest läuft
mit `-rfEs`; das Ergebnis, jede FAILED- und ERROR-Zeile (als `::error`) und jeder
übersprungene Test stehen als Annotation und in der Job-Zusammenfassung, sichtbar ohne
das Protokoll (`gh run view <id>` bzw. die Seite des Laufs). Die
Action-Versionen sind fest angegeben und werden bewusst angehoben.

## Externe Binaries

`ffmpeg.exe`, `ffprobe.exe` und `fpcalc.exe` liegen lokal in `vendor/` und sind
gitignored. Im gebauten Paket liegen sie in `_internal/bin`; dort sucht `find_binary`
sie zuerst und beachtet `vendor/` nicht mehr.

## Build und Installer

`powershell -ExecutionPolicy Bypass -File build.ps1` baut `dist/Tonspur-<Version>-Setup.exe`
und bricht beim ersten Fehler ab: `uv sync`, ruff, mypy, pytest, PyInstaller, Smoke-Test,
Inno Setup, Update-Test. Alles dafür liegt in `packaging/`; `build/` und `dist/` sind gitignored.

- **Version:** steht nur in `pyproject.toml`. Die Spec liest sie für die Versionsinfo
  beider exe, `build.ps1` reicht sie als `/DAppVersion` an Inno Setup weiter.
- **PyInstaller** (`packaging/tonspur.spec`, dev-Abhängigkeit): onedir-Build
  `dist/Tonspur` mit `tonspur-gui.exe` (ohne Konsole, Einstieg `entry_gui.py`) und
  `tonspur.exe` (CLI, `entry_cli.py`), die sich `_internal/` teilen. Als Daten kommen
  mit: die drei Binaries aus `vendor/` nach `_internal/bin`, die Schriften nach
  `tonspur/gui/fonts` und die Paket-Metadaten (`importlib.metadata.version`). Die
  Qt-Plugins sammelt PyInstaller selbst ein. Neue Datendateien, die der Code zur Laufzeit
  lädt, müssen in der Spec unter `datas` stehen.
- **Icon:** gezeichnet in `gui/icon.py`. `packaging/tonspur.ico` (16 bis 256 px, für exe
  und Installer) und `docs/icon.png` sind daraus erzeugt
  (`uv run python -m tonspur.gui.icon packaging/tonspur.ico docs/icon.png`); ein Test
  prüft, dass sie zum gezeichneten Icon passen.
- **Smoke-Test** (`packaging/smoke_test.py`, nur Standardbibliothek): prüft im gebauten
  Ordner Dateien, die Versionsinfo beider exe und die Version, die beide zur Laufzeit
  lesen (`--version`, genau eine `tonspur-<Version>.dist-info`), konvertiert mit `tonspur.exe` bei leerem PATH und
  sieht dabei nach, dass die ffmpeg-Prozesse aus dem Bundle stammen und kein
  Konsolenfenster aufgeht, und startet und schließt `tonspur-gui.exe`. Er läuft auch
  gegen eine Installation, etwa nach einem Update:
  `uv run python packaging/smoke_test.py "$env:LOCALAPPDATA/Programs/Tonspur"`.
- **Installer** (`packaging/tonspur.iss`, Inno Setup 6): pro Benutzer ohne Admin-Rechte
  nach `%LOCALAPPDATA%\Programs\Tonspur`, Startmenü-Eintrag, als Optionen
  (standardmäßig aus) Desktop-Verknüpfung und PATH-Eintrag für `tonspur`. Der
  Uninstaller nimmt den PATH-Eintrag wieder heraus; die Benutzereinstellungen
  (`QSettings`, `HKCU\Software\Tonspur`) bleiben, auch bei einem Update. Die `AppId` nie
  ändern. Setup und Uninstaller sprechen Englisch (erster Eintrag unter `[Languages]`)
  oder Deutsch, je nach Windows-Sprache, ohne Auswahldialog (`ShowLanguageDialog=no`,
  `UsePreviousLanguage=no`); eigene Texte stehen unter `[CustomMessages]` in beiden
  Sprachen. Ein Update löscht vorher `_internal` und `licenses` der alten Version
  (`[InstallDelete]`, nur wenn `IsTonspurFolder`): Inno Setup überschreibt sonst nur, was
  die neue Version mitbringt, und eine übrig gebliebene `tonspur-1.0.0.dist-info` ließ
  1.1.0 zur Laufzeit „1.0.0“ melden. `IsTonspurFolder` entscheidet einmal, bevor etwas
  gelöscht wird. Die Registry fasst das Skript nicht an.
  `/DFast` baut zum Ausprobieren in Sekunden, aber fast doppelt so groß.
- **Update-Test** (`packaging/update_test.py`, nur Standardbibliothek, nach Inno Setup):
  baut die Testvariante des Installers (`/DUpdateTest`: andere `AppId`, kein
  Uninstaller, keine Verknüpfungen, berührt also keine echte Installation) und
  installiert sie still in einen Ordner mit einer älteren Tonspur samt
  `tonspur-1.0.0.dist-info` und einer veralteten Datei. Danach darf nichts Altes übrig
  sein und beide exe melden die Version aus `pyproject.toml` (Prüfungen des Smoke-Tests).
  Ein fremder Ordner behält sein `_internal`, `HKCU\Software\Tonspur` bleibt gleich.
- **Lizenzen:** `packaging/licenses/` landet als `licenses/` im Installationsordner,
  dazu `LICENSE` als `Tonspur-LICENSE.txt`. Kommt eine mitgelieferte Bibliothek dazu,
  ihren Lizenztext und einen Eintrag in `LIESMICH.txt` ergänzen.

## Offene Entscheidungen

Derzeit keine.

### Erledigt

- Zielpegel der Normalisierung (entschieden am 11.11.2026): −14 LUFS integriert,
  True Peak −1 dBTP, Messung nach EBU R128 mit `loudnorm`. Steht als Konstanten
  `TARGET_LUFS` und `TARGET_TRUE_PEAK` in `normalize.py`.

## Nicht im Umfang

CD-Rippen, Explorer-Rechtsklick-Integration, KI-basierte Stem-Trennung, weitere
Zielformate, Direktlink-Leiste, Video-Downloads aus dem Netz.

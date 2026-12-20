# TONSPUR TS · 1

[![Tests](https://github.com/Konstantin-debug-2214/TONSPUR/actions/workflows/tests.yml/badge.svg)](https://github.com/Konstantin-debug-2214/TONSPUR/actions/workflows/tests.yml)

Tonspur is a Windows 11 desktop app that converts audio files between MP3, M4A, OGG, WAV
and FLAC and extracts the audio from videos, entirely on your own computer.

![Tonspur with three files in the queue and the export settings of the selected one](docs/screenshots/en/export@1.5x.png)

## Features

- **Convert** audio files between MP3, M4A, OGG (128, 192 or 320 kbit/s), WAV and FLAC,
  several at once. Existing files are never overwritten.
- **Extract** the audio from videos into any of these formats.
- **Preview** with a waveform: you hear the file exactly as it will be exported.
- **Trim** with two markers, and turn any part into a clip of its own; several clips per
  file are possible.
- **Normalize** loudness to −14 LUFS (EBU R128) without touching the dynamics.
- **Tape-style tempo** from 0.50× to 2.00×; pitch changes along with it.
- **Remove vocals** by center-channel cancellation (stereo files only).
- **Tags and cover art** are carried over from the source and can be edited. An optional
  online search (off by default) looks them up at MusicBrainz and the Cover Art Archive,
  and at AcoustID with your own API key.
- **Per-file settings:** every row in the queue has its own format and options.
- **Command line:** `tonspur` offers every processing function: converting, trimming,
  tempo, vocal removal, normalization, tags, cover art and the online search. Preview,
  playback and managing the queue are only in the interface.
- **English and German:** switch the language of the interface with the gear ⚙ in the
  top right corner, without a restart. By default Tonspur follows the language of
  Windows; the environment variable `TONSPUR_LANG` (`en` or `de`) overrides both.
- **Private by default:** all processing happens on your computer, and nothing goes
  online unless you switch the online search on.

## Privacy

- All audio processing runs locally. Your files are never uploaded.
- Tonspur works fully offline: converting, trimming, previewing and editing tags never
  need a connection.
- The online search is optional and **off by default**. You switch it on with
  **ONLINE SEARCH** in the footer of the window (**ONLINE-SUCHE** in the German
  interface); the setting is remembered.
- Switched on, it sends only artist and title to MusicBrainz, or the file name without
  its folder when the file has no title tag, and asks the Cover Art Archive for the
  cover of the match (the archive serves its images from archive.org, the Internet
  Archive). With your own AcoustID key it also sends an acoustic fingerprint and the
  duration to AcoustID. It never sends the audio file. As with any web request, these
  services see your IP address.
- With the online search off, Tonspur never connects to the internet. The command line
  only goes online when you ask for it with `--lookup` or `tonspur lookup`.
- No accounts, no telemetry, no update checks. Automated tests block the network and
  check that nothing connects while the search is off, that requests go only to the
  services above, and that ffmpeg reads local files only.

## Download

**Everything is included:** ffmpeg, ffprobe and fpcalc come with the installer. There is
nothing else to install, and you need no administrator rights.

Download the latest `Tonspur-<version>-Setup.exe` from the
[Releases page](https://github.com/Konstantin-debug-2214/TONSPUR/releases/latest) and
run it. It installs for your user account only. A desktop shortcut and a PATH entry for
the command line are optional (both off by default). The installer speaks English or
German, depending on the language of Windows.

### SmartScreen and verifying your download

The installer is not code-signed yet, and new files have no reputation with Microsoft
yet. Windows SmartScreen may therefore warn you when you start it and name the
publisher as "Unknown publisher".

You can check the download yourself before you install:

- Download the installer only from the Releases page of this repository (linked above).
- Compare its SHA-256 checksum with the one in the release notes on the Releases page.
  In PowerShell, in the folder of the download:

  ```powershell
  Get-FileHash .\Tonspur-*-Setup.exe
  ```

  The `Hash` shown must match the checksum in the release notes; upper or lower case
  does not matter.
- The source code is open: you can read it in this repository and build the installer
  yourself (see [Development](#development)).

A matching checksum confirms that your file is exactly the one published here. If the
checksum matches, the SmartScreen window lets you start the installer with
**More info → Run anyway**. If it does not match, do not run the file.

Code signing through the SignPath Foundation is planned; the application for it is
still to come.

## How TONSPUR Was Built

TONSPUR is a solo project that I planned, designed, and led. Claude Code, Anthropic's AI coding agent, wrote the code. I defined the vision and requirements, made the technical and product decisions throughout development, and divided the work into eight phases, each with clear acceptance criteria. I reviewed every result and tested the app hands-on.

### What I Learned

- **Hands-on testing catches what automated tests miss.** Three rounds of hands-on testing led to features such as clips, per-file export settings, and a clearer tempo dial.
- **Logic first, interface second.** I had all the audio logic and a complete CLI built and tested before the GUI, which kept the interface lightweight.
- **Specs keep AI on track.** The most important files were `CLAUDE.md`, which documents the architecture, rules, and conventions, and `docs/design.md`, which defines the UI specifications.

From an empty repository to an installable version 1.0.0 took about four days. The full project report (in German) is in [`docs/projektbericht.md`](docs/projektbericht.md).

## Architecture

All logic lives in `core`: plain Python that drives ffmpeg, with no Qt at all. The command
line and the PySide6 interface are two thin layers on top of it, so every processing
function is scriptable too. A lint rule keeps Qt out of `core` and the CLI. Long operations
run in worker threads, report progress through callbacks and can be canceled at any time.

```mermaid
flowchart LR
    GUI["gui/<br>PySide6 interface"] --> Core
    CLI["cli.py<br>command line"] --> Core
    Core["core/<br>conversion, trimming, normalization,<br>tags, job queue, online lookup"]
    Core --> Tools["ffmpeg · ffprobe · fpcalc"]
    Core --> Web["MusicBrainz · AcoustID ·<br>Cover Art Archive"]
```

The rules behind this are in [`CLAUDE.md`](CLAUDE.md), the visual design in
[`docs/design.md`](docs/design.md).

## Roadmap

TONSPUR is actively developed. These are directions I'm exploring – in no particular order and without dates:

- macOS version
- Sound tools such as an equalizer
- Exporting albums and playlists
- A dark edition

Ideas and suggestions are welcome – feel free to open an issue.

## A one-person project

TONSPUR is built and maintained by one person in their spare time. Replies to issues and new releases may take a while – thank you for your patience. Bug reports are always welcome and take priority over new features.

## Development

This section is only for people who want to build TONSPUR themselves from the source
code; to use TONSPUR, the installer is all you need (see [Download](#download)).

You need Windows 11, [uv](https://docs.astral.sh/uv/) and `ffmpeg.exe`, `ffprobe.exe`
and `fpcalc.exe` in the folder `vendor/` (not part of the repository).

```powershell
uv sync                          # environment and dependencies
uv run tonspur-gui               # start the interface
uv run tonspur --help            # command line
uv run ruff check --fix . ; uv run ruff format .
uv run mypy
```

Tests generate their audio with ffmpeg; network calls are mocked and no test plays sound.

```powershell
uv run pytest                    # all tests, in parallel (without online tests)
uv run pytest -m "not slow"      # quick run
uv run pytest -m online -n 0     # real requests to MusicBrainz and friends
```

To build the installer you also need [Inno Setup 6](https://jrsoftware.org/isinfo.php):

```powershell
powershell -ExecutionPolicy Bypass -File build.ps1
```

`build.ps1` runs ruff, mypy and pytest, builds the app with PyInstaller, smoke-tests the
built programs and packs `dist\Tonspur-<version>-Setup.exe`. It stops at the first
failure. The version number lives only in `pyproject.toml`.

## Command line

The command line speaks English or German. It follows `TONSPUR_LANG`, otherwise the
language of Windows; the language setting of the interface does not apply to it.
Converted files go next to the source unless you name a folder, and their paths are
printed one per line.

```powershell
# Convert an audio file to MP3 with 192 kbit/s
tonspur convert "Lied.flac" --format mp3 --quality 192

# Extract the audio of a video as M4A
tonspur convert "Konzert.mp4" --format m4a

# Convert every media file in a folder to FLAC, normalized, into another folder
tonspur convert "D:\Musik\Neu" --format flac --normalize --out "D:\Musik\FLAC"

# Cut a clip from 0:41 to 3:28; it is named "Lied – Clip 00.41–03.28.mp3"
# ("Lied – Ausschnitt 00.41–03.28.mp3" in German)
tonspur convert "Lied.wav" --format mp3 --start 0:41 --end 3:28 --clip

# Slower and lower like a tape, without vocals
tonspur convert "Lied.mp3" --format wav --tempo 0.8 --remove-vocals

# Set tags yourself, or take them from the best online match
tonspur convert "Aufnahme.wav" --format m4a --artist "Stadtlicht" --title "Nachtfahrt"
tonspur convert "Lied.mp3" --format ogg --lookup

# Show the online matches for a file
tonspur lookup "Lied.mp3"
```

`tonspur convert --help` lists all options.

## License

Tonspur is free software under the GNU General Public License, version 3 or later
(GPL-3.0-or-later); see [`LICENSE`](LICENSE). The GPL follows from two parts of the
app: it uses [Mutagen](https://github.com/quodlibet/mutagen) (GPL-2.0-or-later) for
tags, and it ships an ffmpeg build that is itself under the GPL.

The installer puts the licenses of Tonspur and of all bundled software (FFmpeg,
Chromaprint, Qt/PySide6, IBM Plex, Mutagen, HTTPX, Python) into the `licenses` folder of
the installation; the same files are in [`packaging/licenses/`](packaging/licenses/).

## Deutsch

Tonspur ist eine Desktop-App für Windows 11, die Audiodateien zwischen MP3, M4A, OGG,
WAV und FLAC umwandelt und den Ton aus Videos extrahiert, mit Vorschau, Schnitt,
Normalisierung, Tempo-Effekt, Gesangsentfernung sowie Tags und Cover.

**Sprache:** Die Oberfläche gibt es auf Deutsch und Englisch, umschaltbar über das Zahnrad
⚙ oben rechts, ohne Neustart. Standard ist die Sprache von Windows; die Umgebungsvariable
`TONSPUR_LANG` (`de` oder `en`) hat Vorrang. Die Kommandozeile folgt `TONSPUR_LANG` bzw.
der Sprache von Windows, nicht der Einstellung der Oberfläche. Der Installer spricht
Deutsch oder Englisch, je nach Sprache von Windows.

**Datenschutz:** Alle Audio-Verarbeitung läuft lokal, Dateien werden nie hochgeladen, und
Tonspur funktioniert vollständig offline. Die Online-Suche nach Tags und Covern ist
optional und standardmäßig ausgeschaltet; eingeschaltet wird sie mit dem Schalter
„ONLINE-SUCHE“ in der Fußzeile. Eingeschaltet sendet sie nur Interpret und Titel bzw. den
Dateinamen an MusicBrainz (mit AcoustID-Key zusätzlich einen akustischen Fingerabdruck an
AcoustID) und holt das Cover vom Cover Art Archive; die Audiodatei sendet sie nie. Mit
ausgeschalteter Online-Suche stellt die GUI keine Verbindung zum Internet her. Die
Kommandozeile ist davon unabhängig und geht nur online, wenn `--lookup` oder
`tonspur lookup` ausdrücklich aufgerufen wird. Keine Konten, keine Telemetrie, keine
Update-Prüfung.

Die Kommandozeile `tonspur` bietet alle Verarbeitungsfunktionen (Konvertieren, Schneiden,
Tempo, Gesangsentfernung, Normalisierung, Tags, Cover, Online-Suche); Vorschau,
Wiedergabe und Warteschlangenverwaltung gibt es nur in der Oberfläche. Der Projektbericht
steht in [`docs/projektbericht.md`](docs/projektbericht.md).

Tonspur wird aktiv weiterentwickelt. Geplant sind unter anderem eine macOS-Version, Klangwerkzeuge wie ein Equalizer, Album- und Playlist-Export sowie eine dunkle Edition – ohne feste Reihenfolge und ohne Termine. Tonspur entsteht in der Freizeit und wird von einer Person betreut. Antworten auf Issues und neue Versionen können daher etwas dauern – danke für die Geduld.

### Download

**Alles dabei:** ffmpeg, ffprobe und fpcalc sind im Installer enthalten. Zusätzlich muss
nichts installiert werden, und Administratorrechte sind nicht nötig.

Die neueste `Tonspur-<version>-Setup.exe` von der
[Releases-Seite](https://github.com/Konstantin-debug-2214/TONSPUR/releases/latest)
herunterladen und ausführen. Die Installation gilt nur für das eigene Benutzerkonto.
Desktop-Verknüpfung und PATH-Eintrag für die Kommandozeile sind optional (beide
standardmäßig aus). Der Installer spricht Deutsch oder Englisch, je nach Sprache von
Windows.

Der Abschnitt [Development](#development) (englisch) ist nur für alle, die Tonspur selbst
aus dem Quellcode bauen wollen; zum Benutzen reicht der Installer.

### SmartScreen und Download prüfen

Der Installer ist noch nicht signiert, und neue Dateien haben bei Microsoft noch keinen
Ruf. Windows SmartScreen kann deshalb beim Start warnen und als Herausgeber „Unbekannter
Herausgeber“ nennen.

Vor der Installation lässt sich der Download selbst prüfen:

- Den Installer nur von der Releases-Seite dieses Repositorys herunterladen (Link oben).
- Die SHA-256-Prüfsumme mit der in den Release Notes auf der Releases-Seite vergleichen.
  In PowerShell, im Ordner des Downloads:

  ```powershell
  Get-FileHash .\Tonspur-*-Setup.exe
  ```

  Der angezeigte `Hash` muss mit der Prüfsumme in den Release Notes übereinstimmen;
  Groß- und Kleinschreibung spielen keine Rolle.
- Der Quellcode ist offen: Er lässt sich in diesem Repository lesen, und der Installer
  lässt sich selbst bauen (siehe [Development](#development)).

Eine passende Prüfsumme bestätigt, dass die Datei genau die hier veröffentlichte ist.
Stimmt die Prüfsumme, lässt sich der Installer im SmartScreen-Fenster über **Weitere
Informationen → Trotzdem ausführen** starten. Stimmt sie nicht, die Datei nicht
ausführen.

Eine Code-Signatur über die SignPath Foundation ist geplant; der Antrag dafür folgt noch.

# Tonspur TS · 1 – Projektbericht

Stand: 14.11.2026 · Version 1.0.0

Tonspur TS · 1 ist eine Windows-11-App, die Audiodateien zwischen MP3, M4A, OGG, WAV und FLAC umwandelt und den Ton aus Videos extrahiert – vollständig offline. Optional kann eine Online-Suche Cover und Metadaten ergänzen; sie ist standardmäßig ausgeschaltet.
Gebaut wurde sie in gut 4 Tagen statt der vorab geschätzten 24 Personentage. Der Code entstand mit Claude Code; Planung, Anforderungen, Design, Entscheidungen, Abnahme und Praxistests lagen beim Projektverantwortlichen.

## Ergebnis

- **Funktionen:** Audio aus Videos extrahieren, Konvertierung zwischen fünf Formaten, Batch mit paralleler Verarbeitung, Trimmen und Ausschnitte, Tape-Effekt (Tempo und Tonhöhe gemeinsam), Gesangsentfernung, Normalisierung auf −14 LUFS, Tags, Liedtext und Cover, Online-Suche über MusicBrainz, AcoustID und Cover Art Archive.
- **Oberfläche:** im Stil von Teenage Engineering nach `docs/design.md`, mit Vorschau, Wellenform und Schnittmarken, Einstellungen je Datei, Zielordner, Entfernen und Papierkorb.
- **CLI:** bietet alle Verarbeitungsfunktionen (Konvertieren, Schneiden, Tempo, Gesangsentfernung, Normalisierung, Tags, Cover, Online-Suche) und ist die Schnittstelle für spätere Automatisierung; Vorschau, Wiedergabe und Warteschlangenverwaltung gibt es nur in der GUI.
- **Auslieferung:** Installer `Tonspur-1.0.0-Setup.exe` (71 MB), Installation pro Benutzer ohne Admin-Rechte.
- **Qualität:** rund 700 automatische Tests, ruff und mypy ohne Befund, keine bekannten Schwachstellen in den Abhängigkeiten (pip-audit), drei Praxistests und ein Installer-Test bestanden.

## Vorgehen

Das Projekt lief in acht Phasen mit vier Meilensteinen. Leitregel: erst die gesamte Logik (`core`) mit Kommandozeile und Tests, dann die Oberfläche. So musste die GUI kaum Logik nachziehen, und alle Verarbeitungsfunktionen bleiben über die CLI automatisierbar.

| Phase | Inhalt | Plan (PT) | Fertig |
| --- | --- | --- | --- |
| 0 Fundament | ffmpeg-Aufrufe, Analyse, Fehlerklassen, Test-Fixtures | 1,5 | 10.11. |
| 1 Konvertierung | Formate, Konvertierung, CLI – **M1** | 1,5 | 10.11. |
| 2 Batch und Jobs | Job-Queue, parallele Konvertierung, Abbruch, Gesamtstatus | 2,0 | 11.11. |
| 3 Bearbeitung | Trimmen, Tape-Effekt, Gesangsentfernung, Normalisierung | 4,0 | 11.11. |
| 4 Metadaten | Tags, Cover, Online-Suche – **M2** | 5,0 | 11.11. |
| 5 GUI-Grundgerüst | Theme, Schriften, Warteschlange, Reiter | 3,5 | 12.11. |
| 6 Vorschau und Wellenform | Wiedergabe, Schnittmarken, Ausschnitte, Praxis-Feedback – **M3** | 4,0 | 13.11. |
| 7 Packaging | Icon, PyInstaller, Inno-Setup-Installer – **M4** | 2,5 | 14.11. |
| **Summe** | | **24,0** | |

## Zeitbedarf

- **Kalenderzeit:** 4 Tage und gut 3 Stunden vom Anlegen des Repos bis zum letzten Commit.
- **Aktive Arbeitszeit:** geschätzt 20–25 Stunden an 5 Tagen, abgeleitet aus den Commit-Zeiten.
- **Plan:** 24 PT, mit dem Zusatzumfang aus den Praxistests ca. 27 PT (rund 215 Stunden). Die Schätzung ging von Programmieren von Hand aus; mit KI-Unterstützung lag der Aufwand bei etwa einem Zehntel.

## Wichtige Entscheidungen

| Thema | Entscheidung |
| --- | --- |
| Architektur | `core` ohne Qt, CLI und GUI greifen beide darauf zu; per Ruff-Regel und Test abgesichert |
| Namenskonflikte | Nie überschreiben, " (1)", " (2)" anhängen |
| Normalisierung | −14 LUFS, höchstens −1 dBTP, nur lineare Verstärkung; bei zu hohen Spitzen geringer angehoben, mit Hinweis |
| Gesangsentfernung | Center-Kanal-Auslöschung (L−R) statt KI-Trennung; bei Mono ohne Effekt konvertiert, mit Hinweis |
| Tags | Nur relevante Felder übernehmen; technische Reste aus Videos fallen weg |
| Online-Suche | MusicBrainz ohne Konto; AcoustID optional per API-Key aus Umgebungsvariable; automatische Übernahme nur bei hohem Trefferwert |
| Löschen | Originaldateien nie; erzeugte Dateien nur in den Papierkorb |
| Lizenz | GPL-3.0-or-later, weil Mutagen und das mitgelieferte ffmpeg unter der GPL stehen |

## Abweichungen vom Plan

- **Zusatzumfang aus den Praxistests (ca. +3 PT):** Ausschnitte als eigene Zeilen, Export-Einstellungen je Datei, erneutes Konvertieren, Entfernen und Papierkorb, Rücksetz-Knopf, Zeitanzeige am Playbalken, besser bedienbarer Tempo-Regler, Zielordner, sichtbare Hinweise, Arbeitsanzeige.
- **Normalisierung:** `loudnorm` misst nur noch, angewendet wird ein fester Verstärkungswert. Sonst hätte `loudnorm` in zwei Fällen unbemerkt komprimiert.
- **Phase 4 geteilt** in offline und online; `pyacoustid` durch einen direkten Aufruf über `httpx` ersetzt, um eine Abhängigkeit und aufblitzende Konsolenfenster zu vermeiden.
- **Gefundene und behobene Fehler:** CLI-Ausgabe unter Windows nicht in UTF-8, kurze FLAC-Ausschnitte nach Normalisierung, rückwärts laufender Fortschritt, ignorierte Schnittmarken bei fertigen Dateien – jeweils mit Test abgesichert.

## Was gut lief, was ich mitnehme

- **Erst Logik, dann Oberfläche** hat sich bewährt.
- **Praxistests** finden, was automatische Tests nicht finden: Bedienbarkeit, fehlende Knöpfe, Erwartungen an Abläufe.
- **Klare Vorgaben** in `CLAUDE.md` und `docs/design.md` halten die KI auf Kurs; Abweichungen wurden begründet gemeldet und bewusst entschieden.
- **Mitnehmen:** nach jedem abgenommenen Teilschritt committen; große Aufträge in 2–3 Teile schneiden.

## Ausblick

Ohne Versionen und ohne feste Reihenfolge:

- Fehler aus der Alltagsnutzung beheben.
- Englische Oberfläche, Sprache nach Windows-Systemsprache und umschaltbar.
- Später weitere Ideen:
  - macOS-Version
  - Klangwerkzeuge wie ein Equalizer als eigener Reiter
  - Sammlungen: Album- und Playlist-Export, Tags für mehrere Dateien
  - Export mit Statusanzeigen, Größenvorschau, Quellqualität, Warnung beim Hochrechnen und A/B-Vergleich
  - Onboarding-Overlay und dunkle Edition
  - kleineres Paket mit „shared“-ffmpeg-Build, Anbindung an eine Projektplattform
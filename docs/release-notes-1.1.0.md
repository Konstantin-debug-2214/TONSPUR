Tonspur 1.1.0 bringt eine englische Oberfläche und räumt die Warteschlange auf Wunsch mit einem Klick leer. Alles läuft weiterhin lokal, Dateien werden nie hochgeladen.

## Neu

- **Englische Oberfläche:** Tonspur gibt es jetzt auf Deutsch und Englisch. Die Sprache lässt sich über das Zahnrad ⚙ oben rechts wählen (SYSTEM, DEUTSCH, ENGLISH) und wechselt sofort, ohne Neustart; die Wahl wird gemerkt. Standard ist die Sprache von Windows (gibt es dafür keine Übersetzung, Englisch). Die Umgebungsvariable `TONSPUR_LANG` (`de` oder `en`) hat Vorrang vor beidem.
- **Kommandozeile auf Englisch:** `tonspur` folgt `TONSPUR_LANG` bzw. der Sprache von Windows, nicht der Einstellung der Oberfläche. Ausschnitte heißen auf Englisch „Lied – Clip 00.10–00.31.mp3“.
- **Installer zweisprachig:** Setup und Deinstallation erscheinen auf Deutsch oder Englisch, je nach Sprache von Windows.
- **Warteschlange leeren:** neuer Eintrag im Rechtsklick-Menü einer Zeile. Nach einer Rückfrage werden alle Zeilen entfernt, auch Ausschnitte; eine laufende Konvertierung wird abgebrochen. Originale und fertige Dateien bleiben erhalten.

## Behoben

- **Speicher bei fehlgeschlagenen Jobs:** Eine fehlgeschlagene Analyse oder Konvertierung hielt den Fehler samt allen daran hängenden Daten im Speicher fest, solange die Zeile in der Warteschlange stand. Jetzt bleibt nur die Fehlermeldung; sie folgt weiterhin der gewählten Sprache.

## Bekannte Einschränkung

- In der deutschen Kommandozeile bleiben die festen Teile der Hilfe und der Bedienfehler englisch, etwa „usage:“, „options:“, „show this help message and exit“ und „error: the following arguments are required“. Sie stammen aus Pythons Bibliothek argparse und lassen sich ohne Eingriff in deren Interna nicht übersetzen. Alle Beschreibungen der Befehle und Optionen sowie Tonspurs eigene Meldungen sind deutsch.

## Datenschutz

Die Online-Suche ist optional und **standardmäßig ausgeschaltet**; eingeschaltet wird sie mit dem Schalter „ONLINE-SUCHE“ (englisch „ONLINE SEARCH“) in der Fußzeile. Eingeschaltet sendet sie nur Interpret und Titel bzw. den Dateinamen (mit AcoustID-Key zusätzlich einen akustischen Fingerabdruck), nie die Audiodatei. Ausgeschaltet stellt die Oberfläche keine Verbindung zum Internet her; die Kommandozeile geht nur online, wenn --lookup oder tonspur lookup ausdrücklich aufgerufen wird. Keine Konten, keine Telemetrie, keine Update-Prüfung.

## Installation

`Tonspur-1.1.0-Setup.exe` herunterladen und ausführen. Die Installation gilt nur für das eigene Benutzerkonto und braucht keine Administratorrechte. Desktop-Verknüpfung und der PATH-Eintrag für die Kommandozeile sind Optionen im Installer (standardmäßig aus). ffmpeg, ffprobe und fpcalc sind enthalten.

Eine installierte Version 1.0.0 wird ersetzt: Ihre Programmdateien werden vorher entfernt, die Einstellungen (Export-Einstellungen, Zielordner, Online-Suche) bleiben erhalten.

Der Installer ist noch nicht signiert, und neue Dateien haben bei Microsoft noch keinen Ruf; Windows SmartScreen kann deshalb warnen und „Unbekannter Herausgeber“ nennen. Vor der Installation lässt sich der Download mit seiner Prüfsumme prüfen.

`Tonspur-1.1.0-Setup.exe`: 71 MB (74 481 287 Bytes)

SHA-256 der Setup-Datei: `24bceccbf367cb87fc3fa9e40644820a2e417cf72d0041a3c66d3cd5c14ffc23`

```powershell
Get-FileHash .\Tonspur-1.1.0-Setup.exe
```

Stimmt der angezeigte Hash überein, lässt sich der Installer im SmartScreen-Fenster über **Weitere Informationen → Trotzdem ausführen** starten; stimmt er nicht, die Datei nicht ausführen. Mehr dazu, auch zur geplanten Code-Signatur: [SmartScreen und Download prüfen](https://github.com/Konstantin-debug-2214/TONSPUR#smartscreen-und-download-prüfen).

## Lizenz

Tonspur ist freie Software unter der GNU General Public License, Version 3 oder neuer (GPL-3.0-or-later). Der Lizenztext liegt nach der Installation als `licenses\Tonspur-LICENSE.txt` bei, die Lizenzen der mitgelieferten Software (FFmpeg, Chromaprint, Qt/PySide6, IBM Plex, Mutagen, HTTPX, Python) im selben Ordner `licenses`.

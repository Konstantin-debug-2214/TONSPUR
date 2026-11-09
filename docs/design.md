# Tonspur – Design-Vorgaben

Stand 09.11.2026, final abgestimmt. Referenzbilder in diesem Ordner:
`design/export.png`, `design/metadaten.png`, `design/laptop.png`.
Bei Widersprüchen gilt dieser Text.

Stil: Teenage Engineering (K.O. Sidekick, TP-7). Viel Weiß, warme Grautöne, ein
Signal-Orange nur für aktive Zustände und die Hauptaktion, Beschriftungen in Mono
wie Aufdrucke auf einem Gerät.

## Fenster

- Mindestgröße 1200 × 660 logische Pixel inklusive Titelleiste. Grund: 1920 × 1080 bei
  150 % Skalierung ergibt 1280 × 720, abzüglich 48 px Taskleiste bleiben 672 px Höhe.
- Das Fenster scrollt nie als Ganzes. Nur die Warteschlange scrollt intern, wenn sie lang wird.
- Größer ziehbar: zusätzliche Breite geht an die rechte Spalte, die Wellenform wächst mit.
- Native Windows-Titelleiste mit Titel „Tonspur“ und App-Icon, Farbe `#F5F1E6`
  (unter Windows 11 über `DWMWA_CAPTION_COLOR`, sonst Systemstandard).

## Farben (Tokens für `gui/theme.py`)

| Token | Wert | Verwendung |
|---|---|---|
| `surface` | `#FFFFFF` | Fensterfläche, inaktive Pillen und Knöpfe |
| `recess` | `#EFEAE0` | Box der Warteschlange und der Wellenform |
| `line` | `#DAD2BD` | Ränder, Trennlinien |
| `ink` | `#201E19` | Text, Schnittmarken |
| `muted` | `#6E6852` | Überschriften, Nebentexte |
| `accent` | `#F2540C` | aktive Auswahl, Hauptknopf, Schnittzeiten, Hinweise |
| `accent_soft` | `#FBDFCB` | gewählte Zeile der Warteschlange, Schalter an |
| `bar_on` | `#F26A2B` | Wellenform innerhalb des Schnitts |
| `bar_off` | `#C7C1B5` | Wellenform außerhalb des Schnitts |
| `ok` | `#2E5C43` | Status bereit und fertig, „automatisch gefunden“ |
| `error` | `#B3261E` | Status Fehler (im Mockup noch nicht gezeigt) |
| `caption` | `#F5F1E6` | Titelleiste |

## Schrift

- IBM Plex Mono: Überschriften in Großbuchstaben (10,5 px, Laufweite 0,12 em, `muted`),
  Werte, Pillen, Zeiten, Wortmarke.
- IBM Plex Sans: Dateinamen, Fließtext, Feldinhalte.
- Schriftdateien liegen in `src/tonspur/gui/fonts/` samt OFL-Lizenz und werden beim
  Start über `QFontDatabase` geladen. Nichts aus dem Netz nachladen.

## Aufbau

1. **Kopfzeile** (60 px, Trennlinie unten): links „TONSPUR“ (Mono fett, 24 px) und
   „TS · 1“ (Mono, 13 px, `muted`). „TS · 1“ ist eine Modellbezeichnung, keine
   Versionsnummer. Rechts ein runder Knopf „i“ (30 px). Ein Klick öffnet ein kleines Feld
   mit „TONSPUR TS · 1“ und der Versionsnummer. Solange es offen ist, ist der Knopf
   `accent` gefüllt.
2. **Hauptbereich** in zwei Spalten, Rand und Abstand je 28 px:
   - Links (248 px): Zeile mit „WARTESCHLANGE“ und der Dateianzahl als Pille (weiß,
     Rand `line`, Zahl `accent` und fett), rechts in derselben Zeile die Statuspille.
     Darunter die Liste mit Zeilen von 46 px: Nummer, Dateiname, Status (✓ fertig,
     ··· wartet, ▶ gewählt). Die gewählte Zeile ist `accent_soft`. Darunter ein
     gestrichelter Knopf „+ Dateien hinzufügen“.
   - Rechts: Dateikopf (34 px) mit rundem Abspielknopf, Dateiname (17 px, halbfett) und
     Dauer rechts. Darunter die Wellenform-Box (136 px), deren Oberkante bündig mit der
     Box der Warteschlange ist, mit zwei ziehbaren Schnittmarken. Darunter die Zeitleiste:
     Start, die Schnittpunkte in `accent` mit Beschriftung, Ende. Darunter die Reiter
     „EXPORT“ und „METADATEN & COVER“ (Mono, der aktive Reiter `ink` mit 2 px Unterstrich
     in `accent`). Der Reiterinhalt hat eine feste Höhe, damit beim Umschalten nichts springt.
3. **Fußzeile** (64 px, Trennlinie oben): links „LOKAL · KEIN UPLOAD“, rechts der
   Hauptknopf „n Dateien konvertieren“ (`accent`, Pillenform).

## Reiter „Export“

Drei Spalten, deren Überschriften auf einer Linie stehen:

- **FORMAT:** Pillen MP3, M4A, OGG, dann ein senkrechter Trennstrich, dann WAV, FLAC.
  Der Strich trennt verlustbehaftete von verlustfreien Formaten. Darunter der Schalter
  „Lautstärke normalisieren“ mit der Unterzeile „EBU R128, zwei Durchgänge“.
- **QUALITÄT in kbit/s:** runde Knöpfe 128, 192, 320 (54 px). Bei WAV und FLAC auf 40 %
  Deckkraft und gesperrt, darunter die Hinweis-Pille „verlustfrei, kein Regler nötig“.
- **TEMPO:** Drehregler von 0,50× bis 2,00×, logarithmisch, mit Raste bei 1,00×.
  Doppelklick setzt zurück. Daneben der Wert (Mono, 24 px): bei 1,00× in `ink` mit
  „Originaltempo · Doppelklick setzt zurück“, sonst in `accent` mit der
  Tonhöhenänderung in Halbtönen. Die Anzeige hat eine feste Breite, damit der Zeiger
  beim Drehen nicht wackelt.

## Reiter „Metadaten & Cover“

- Links das Cover (112 px, Rand `line`, Radius 10 px), daneben Titel, Größe und Quelle
  sowie der Knopf „Ersetzen“. Bei WAV die Hinweis-Pille
  „WAV: Cover zeigen nur wenige Player an“.
- Rechts die Felder Interpret, Titel, Album, Jahr (2 × 2), mit Unterstrich statt Rahmen.
  Darunter „✓ automatisch gefunden über MusicBrainz“ in `ok`, bei fehlender Verbindung
  stattdessen „MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen“.
  Rechts daneben der Knopf „Erneut suchen“.

## Statuspille der Warteschlange

| Zustand | Punkt | Text |
|---|---|---|
| bereit | `ok` | BEREIT |
| analysiert | `accent`, pulsierend | ANALYSIERE… |
| konvertiert | `accent`, pulsierend | KONVERTIERE 2 VON 3 |
| fertig | `ok` | FERTIG |
| Fehler | `error` | 1 FEHLER |

Der Zustand steht immer als Text neben der Farbe, nie nur als Farbe. Bei einem Fehler
wird auch die betroffene Zeile der Warteschlange markiert.

## Bedienelemente allgemein

- Aktive Auswahl: `accent` gefüllt, weiße Schrift, halbfett. Inaktiv: `surface` mit
  Rand `line`.
- Knöpfe in Pillenform oder rund. Boxen mit 12–14 px Eckenradius.
- Hinweise: Pille mit Rand und Schrift in `accent`.
- Selbst gezeichnete Widgets (QPainter): Wellenform mit Schnittmarken, Tempo-Regler,
  Schalter, Pillen.

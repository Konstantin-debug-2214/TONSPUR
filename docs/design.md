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
   Versionsnummer. Rechts zwei runde Knöpfe gleicher Größe (30 px) und gleichen Stils,
   8 px Abstand: links ⚙ (Zahnrad, einfarbig `ink`), rechts „i“. ⚙ öffnet das Feld
   „Einstellungen“ (siehe dort), „i“ ein kleines Feld mit „TONSPUR TS · 1“, der
   Versionsnummer und der Lizenz („Freie Software unter der GPL-3.0 oder später“). Beide
   Felder hängen rechtsbündig unter den Knöpfen; solange eines offen ist, ist sein Knopf
   `accent` gefüllt (Symbol weiß). Es ist immer nur eines offen, ein Klick daneben
   schließt es.
2. **Hauptbereich** in zwei Spalten, Rand und Abstand je 28 px:
   - Links (248 px): Zeile mit „WARTESCHLANGE“ und der Dateianzahl als Pille (weiß,
     Rand `line`, Zahl `accent` und fett), rechts in derselben Zeile die Statuspille.
     Darunter die Liste mit Zeilen von 46 px: Nummer, Dateiname, klein das Zielformat der
     Zeile (Mono, 11 px, `muted`, z. B. „MP3“; auch bei Ausschnitten), Status (✓ fertig,
     ! in `accent` fertig mit Hinweisen, ··· wartet, hüpfende ··· Analyse, ▶ gewählt;
     siehe „Arbeitsanzeige und Hinweise“). Ein gekürzter Name steht ganz im Tooltip. Die gewählte Zeile ist `accent_soft`. Darunter ein
     gestrichelter Knopf „+ Dateien hinzufügen“ und, 8 px tiefer und im selben Stil,
     „✂ Ausschnitt“ (siehe „Ausschnitte“).
   - Rechts: Dateikopf (34 px) mit zwei runden Knöpfen gleicher Größe und gleichen Stils,
     links ⏮ (Rücksetzen), daneben Abspielen/Anhalten, dann Dateiname (17 px, halbfett;
     bei einem gewählten Ausschnitt „<Original> · Ausschnitt“)
     und Dauer rechts. Darunter die Wellenform-Box (136 px), deren Oberkante bündig mit der
     Box der Warteschlange ist, mit zwei ziehbaren Schnittmarken und der Wiedergabelinie.
     Darunter die Zeitleiste. Darunter die Reiter „EXPORT“ und „METADATEN & COVER“ (Mono,
     der aktive Reiter `ink` mit 2 px Unterstrich in `accent`). Der Reiterinhalt hat eine
     feste Höhe, damit beim Umschalten nichts springt.
3. **Fußzeile** (64 px, Trennlinie oben): links „LOKALE VERARBEITUNG · KEIN UPLOAD“
   (Mono wie die Überschriften, `muted`), 24 px rechts daneben der Schalter
   „ONLINE-SUCHE“ (siehe „Online-Suche“), rechts der Hauptknopf „n Dateien konvertieren“
   (`accent`, Pillenform), links daneben die Zielordner-Pille. Auch bei 1200 px Breite,
   150 % Skalierung, langem Zielordner und zweistelliger Dateianzahl überlappt nichts;
   zwischen zwei Elementen bleiben mindestens 8 px.

## Wellenform, Wiedergabe und Zeitleiste

- **Balken:** `bar_on` innerhalb des Schnitts, `bar_off` außerhalb; die lauteste Stelle
  der Datei füllt die Höhe.
- **Schnittmarken:** zwei senkrechte Linien in `ink` mit Griff, mit der Maus ziehbar. Sie
  gelten je Datei. Die Griffe sitzen unter dem Streifen für die Zeitanzeige am oberen Rand.
- **Wiedergabelinie:** `accent`, läuft während der Vorschau über die Wellenform und bleibt
  beim Anhalten stehen. Ein Klick in die Wellenform setzt sie.
- **Abspielknopf:** startet und hält an, Tastenkürzel Leertaste.
- **Rücksetz-Knopf ⏮:** springt an den Anfang der Vorschau (die Anfangsmarke) und spielt
  sofort ab, Tastenkürzel Pos1.
- **Zeitanzeige an der Linie:** über und unter der Wiedergabelinie steht die aktuelle
  Position (Mono, `accent`, Format 01:23), auch im angehaltenen Zustand. Gezeigt wird die
  Position im Original-Lied, passend zur Wellenform, auch bei Tempo ≠ 1. Oben steht sie
  in der Box am oberen Rand, mittig auf der Linie; am Rand rückt sie nach innen, statt
  aus der Box zu ragen oder abgeschnitten zu werden. Zu den Griffen der Schnittmarken
  hält sie mindestens 6 px Abstand und weicht dafür neben die Linie aus, auf die Seite,
  auf der sie näher an der Linie bleibt. Unten steht sie in der Zeitleiste.
- **Zeitleiste:** links 00:00, rechts das Ende der Datei (`muted`), dazwischen die
  Schnittpunkte: die Zeit in `accent` mittig unter ihrer Marke, dahinter fest „— Anfang“
  bzw. „— Ende“. Ein Schnittpunkt erscheint nur, wenn auf dieser Seite geschnitten ist.
- **Nichts überlappt in der Zeitleiste.** Die Position der Wiedergabelinie hat Vorrang,
  alles andere weicht aus: Schnittpunkte rücken zur Seite; reicht der Platz nicht, fällt
  zuerst „— Anfang“/„— Ende“ weg, erst danach ein Schnittpunkt. 00:00 und das Ende können
  nicht ausweichen und sind ausgeblendet, solange die Position auf ihnen steht.
- **Die Zeiten stehen immer in der Reihenfolge ihrer Positionen.** Ein Schnittpunkt vor
  der Wiedergabelinie steht links von deren Zeit, einer dahinter rechts, nie umgekehrt
  („00:10 00:13“, nicht „00:13 00:10 — Anfang“). Fehlt auf seiner Seite der Platz,
  verliert zuerst nur dieser Schnittpunkt sein „— Anfang“/„— Ende“, dann weicht die Zeit
  am Rand (00:00 bzw. das Ende), erst zuletzt fällt der Schnittpunkt weg.

## Reiter „Export“

Drei Spalten, deren Überschriften auf einer Linie stehen:

- **FORMAT:** Pillen MP3, M4A, OGG, dann ein senkrechter Trennstrich, dann WAV, FLAC.
  Der Strich trennt verlustbehaftete von verlustfreien Formaten. Darunter der Schalter
  „Lautstärke normalisieren“ mit der Unterzeile „EBU R128, zwei Durchgänge“ und darunter
  der Schalter „Gesang entfernen“ mit der Unterzeile „Center-Kanal, nur Stereo“. Er wirkt
  in Vorschau und Export. Ist die gewählte Datei nicht Stereo, steht daneben die
  Hinweis-Pille „Mono: nicht möglich“ (bei mehr als zwei Kanälen „Kein Stereo: nicht
  möglich“); eine solche Datei wird ohne den Effekt abgespielt und konvertiert, das
  Ergebnis trägt den Hinweis „Mono: Gesang entfernen nicht möglich, Lied.wav ohne Effekt
  konvertiert.“
- **QUALITÄT in kbit/s:** runde Knöpfe 128, 192, 320 (54 px). Bei WAV und FLAC auf 40 %
  Deckkraft und gesperrt, darunter die Hinweis-Pille „verlustfrei, kein Regler nötig“.
- **TEMPO:** Drehregler von 0,50× bis 2,00×, logarithmisch, mit Raste bei 1,00×.
  Ziehen nach rechts oder oben macht schneller, nach links oder unten langsamer; Mausrad
  und Pfeiltasten gehen ebenso. Der Mittelpunkt des Reglers ist immer `accent` und setzt
  bei einem Klick auf 1,00× zurück (Mauszeiger Hand beim Darüberfahren); ein Doppelklick
  irgendwo auf dem Regler tut dasselbe. Daneben der Wert (Mono, 24 px): bei 1,00× in `ink`
  mit der zweizeiligen Unterzeile „Originaltempo“ / „Mitte setzt zurück“, sonst in `accent`
  mit der Tonhöhenänderung in Halbtönen. Die Anzeige hat eine feste Breite, damit der Zeiger beim Drehen nicht wackelt.

**Die Einstellungen gehören zur gewählten Zeile** (Original oder Ausschnitt): Der Reiter
zeigt und ändert Format, Qualität, beide Schalter und das Tempo dieser Zeile. Neu
hinzugefügte Dateien beginnen mit den zuletzt benutzten Werten, also denen, die zuletzt im
Reiter gesetzt wurden; ein neuer Ausschnitt übernimmt dagegen die Werte seines Originals.
Die zuletzt benutzten Werte werden gemerkt (`QSettings`) und beim nächsten Start
wiederhergestellt; beim ersten Start gilt MP3 mit 320 kbit/s.

Am Fuß der mittleren Spalte der Knopf „Auf alle anwenden“ (Pille, `accent`, wie „Erneut
suchen“): überträgt die angezeigten Werte auf alle Zeilen. Gesperrt, solange die
Warteschlange weniger als zwei Zeilen hat.

**Erneut konvertieren:** Ändert sich bei einer fertigen Zeile eine Export-Einstellung oder
eine Schnittmarke, gilt sie wieder als wartend und zählt im Hauptknopf mit. Die alte Datei
bleibt, die neue bekommt wie immer „ (1)“.

## Reiter „Metadaten & Cover“

- Links das Cover (112 px, Rand `line`, Radius 10 px), daneben Titel, Größe und Quelle
  sowie der Knopf „Ersetzen“. Bei WAV die Hinweis-Pille
  „WAV: Cover wird nicht gespeichert“.
- Rechts die Felder Interpret, Titel, Album, Jahr (2 × 2), mit Unterstrich statt Rahmen.
  Darunter „✓ automatisch gefunden über MusicBrainz“ in `ok`, bei fehlender Verbindung
  stattdessen „MusicBrainz nicht erreichbar, Metadaten aus der Quelldatei übernommen“.
  Rechts daneben der Knopf „Erneut suchen“. Die Statuszeile ist zweizeilig, damit
  nichts springt; der längste Text bricht neben dem Knopf in zwei Zeilen um. Einen
  eigenen Schalter für die Online-Suche hat der Reiter nicht.

## Online-Suche

- Schalter in der Fußzeile, rechts neben „LOKALE VERARBEITUNG · KEIN UPLOAD“: derselbe
  Schalter wie im Reiter „Export“, daneben (10 px) die Beschriftung „ONLINE-SUCHE“ in Mono
  wie der Fußzeilentext (10,5 px, `muted`). Der Tooltip nennt MusicBrainz, AcoustID und
  Cover Art Archive und sagt, dass Tonspur sich ausgeschaltet nicht mit dem Internet
  verbindet.
- Der Schalter gilt für alle Dateien, nicht für die gewählte Zeile, und ist auch ohne
  Datei bedienbar. **Standard: aus** (Privacy by Default), auch beim ersten Start; gemerkt
  per `QSettings`.
- **Aus:** keine automatische Suche nach dem Hinzufügen, „Erneut suchen“ gesperrt. Eine
  laufende Suche startet danach keine weitere Anfrage und folgt keiner Weiterleitung
  mehr; eine Antwort, die gerade eintrifft, wird nach ihrem nächsten Datenblock
  verworfen (Grenzen im Einzelnen: CLAUDE.md, „Datenschutz“). Die Statuszeile im Reiter
  „Metadaten & Cover“ zeigt bei jeder Datei „Online-Suche ausgeschaltet – in der Fußzeile
  einschalten“ (`muted`), auch wenn früher etwas gefunden wurde; gefundene Tags und Cover
  bleiben. Tonspur öffnet dann keine einzige Netzwerkverbindung.
- **An:** Dateien, die noch keine Suche hatten, werden jetzt gesucht, neue Dateien gleich
  nach dem Hinzufügen; bei den übrigen erscheint wieder ihr letzter Stand.
- Screenshots: `metadaten@…` mit eingeschaltetem, `leer@…` und `metadaten-suche-aus@…`
  mit ausgeschaltetem Schalter (Letzteres mit langem Zielordner als breitester Fall der
  Fußzeile).

## Zielordner

- Pille in der Fußzeile links neben dem Hauptknopf: `surface` mit Rand `line`, Schrift wie
  die Überschriften (Mono, 10,5 px, `muted`). Text „ZIEL: NEBEN ORIGINAL“ oder
  „ZIEL: <Ordnername>“; ein langer Ordnername wird mit „…“ gekürzt, der Tooltip nennt den
  ganzen Pfad.
- Ein Klick öffnet ein kleines Menü: „Ordner wählen …“ (Ordnerauswahl) und „Neben
  Original“ (zurück zum Standard; gesperrt, solange kein Ordner gewählt ist).
- Der Zielordner gilt für alle Dateien, die ab dann konvertiert werden, und wird gemerkt
  (`QSettings`). Gibt es den gemerkten Ordner beim Start nicht mehr, gilt wieder „neben
  Original“.

## Ausschnitte

- Knopf „✂ Ausschnitt“ unter „+ Dateien hinzufügen“, gleicher Stil und gleiche Größe; die
  Schere ist gezeichnet, kein Schriftzeichen. Aktiv, wenn ein Original gewählt ist und
  seine Schnittmarken nicht die ganze Datei umfassen; sonst blasser (`bar_off`).
- Ein Klick legt aus den aktuellen Marken eine eigene Zeile direkt unter dem Original an
  (nach dessen schon vorhandenen Ausschnitten). Die Marken des Originals springen zurück
  auf die ganze Länge, das Original bleibt gewählt.
- Zeile eines Ausschnitts: eingerückt (16 px), ohne Nummer, eine kleine gezeichnete Schere
  (`muted`) und die Zeiten „00:10–00:31“; für das Wort „Ausschnitt“ ist die Spalte zu
  schmal, es steht im Tooltip („Lied.mp3 · Ausschnitt 00:10–00:31“). Nummern zählen nur
  die Originale; die Dateianzahl und der Hauptknopf zählen jede Zeile.
- Ein Ausschnitt ist ein eigener Job: Er übernimmt Tags, Cover und Export-Einstellungen
  des Originals zum Zeitpunkt des Anlegens und lässt sich danach wie jede Datei wählen, vorhören und
  bearbeiten; seine Marken bleiben ziehbar, der Text der Zeile folgt ihnen. Aus einem
  Ausschnitt selbst wird kein weiterer geschnitten (Knopf aus).
- Dateiname: „<Original> – Ausschnitt 00.10–00.31.<ext>“ (Zeiten der Quelldatei, mit
  Punkt statt Doppelpunkt), nach den Marken beim Konvertieren.

## Rechtsklick auf eine Zeile der Warteschlange

Jede Zeile hat ein Menü; ein Rechtsklick wählt die Zeile nicht aus.

- **Fehlerzeile:** oben die Fehlermeldung (`error`, umbrochen).
- **Fertige Zeile mit Hinweisen:** oben jeder Hinweis im Wortlaut (`accent`, umbrochen).
- **Zeile, die schon eine Datei erzeugt hat:** „Im Ordner zeigen“ (öffnet den Explorer mit
  markierter Datei) und „Datei löschen“. Die Zeile merkt sich ihre erzeugten Dateien:
  Beide Einträge gelten der zuletzt erzeugten, die noch existiert, auch wenn die Zeile
  inzwischen wieder wartet. Existiert keine mehr, fehlen die Einträge.
- **Jede Zeile**, nach einer Trennlinie: „Aus Warteschlange entfernen“, „Fertige
  entfernen“ (gesperrt, solange keine Zeile fertig ist) und „Warteschlange leeren“.
- Menüs: `surface`, Rand `line`, Radius 10 px, der Eintrag unter der Maus `accent_soft`.

### Entfernen und Löschen

- **Aus Warteschlange entfernen** (auch Entf für die gewählte Zeile; in einem Textfeld
  löscht Entf wie gewohnt ein Zeichen): nimmt die Zeile heraus, keine Datei wird
  angefasst. Läuft gerade ihre Konvertierung, wird sie vorher abgebrochen. Ein Original
  nimmt seine Ausschnitte mit und fragt deshalb vorher nach („… Auch sein Ausschnitt wird
  entfernt.“, Knöpfe „Entfernen“/„Abbrechen“); ohne Ausschnitte und bei einem Ausschnitt
  selbst gibt es keine Rückfrage. War die Zeile gewählt, ist danach die nachrückende
  gewählt.
- **Fertige entfernen:** entfernt alle fertigen Zeilen ohne Rückfrage. Ein fertiges
  Original bleibt stehen, solange einer seiner Ausschnitte noch nicht fertig ist.
- **Warteschlange leeren:** entfernt alle Zeilen samt Ausschnitten, immer nach Rückfrage
  („Warteschlange leeren? 4 Zeilen werden entfernt. Originale und fertige Dateien bleiben
  erhalten.“, Knöpfe
  „Leeren“/„Abbrechen“). Läuft gerade eine Konvertierung, sagt die Rückfrage zusätzlich
  „Die laufende Konvertierung wird abgebrochen.“; sie wird wie beim Entfernen einer Zeile
  abgebrochen, halbfertige Dateien werden gelöscht. Danach ist keine Zeile gewählt.
- **Datei löschen:** nur für Dateien, die Tonspur selbst erzeugt hat (die zuletzt
  erzeugte, noch vorhandene Datei der Zeile). Nach Rückfrage („Lied.mp3 in den Papierkorb
  verschieben?“, „Löschen“/„Abbrechen“) wandert sie in den Papierkorb; die Zeile bleibt.
  War es das Ergebnis einer fertigen Zeile, gilt sie wieder als wartend. Originaldateien
  werden nie gelöscht.

## Arbeitsanzeige und Hinweise

- **Drei Punkte, hüpfend:** Es wird gearbeitet. Im Abspielknopf, solange die Vorschau
  berechnet wird, und in einer Zeile während der Analyse (auch wenn sie gewählt ist). Die
  Punkte heben sich nacheinander leicht (gut 2 px) und ruhen kurz; ein Durchlauf dauert
  1 s (`QTimer`, 50 ms).
- **Drei Punkte, ruhend:** nur noch „wartet“.
- **Fertig mit Hinweisen:** Hat eine Konvertierung Hinweise hinterlassen (Mono,
  Normalisierung begrenzt, WAV ohne Cover, kein sicherer Treffer usw.), zeigt die Zeile
  statt ✓ ein ! in `accent`, auch wenn sie gewählt ist. Tooltip und Rechtsklick-Menü nennen
  die Hinweise im Wortlaut. Der Gesamtstatus bleibt FERTIG; ein Fehler ist das nicht
  (der bleibt `error`).
- **Tooltip einer Zeile:** der volle Dateiname (bei Ausschnitten „Lied.mp3 · Ausschnitt
  00:10–00:31“), darunter Fehlermeldung oder Hinweise.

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

## Einstellungen

Das Feld hinter ⚙ hat den Stil des Info-Felds (weiß, Rand `line`, kleiner Eckenradius).
Vorerst eine Einstellung:

- **SPRACHE** (Überschrift wie „FORMAT“): drei Pillen wie die Formatpillen, „SYSTEM“,
  „DEUTSCH“, „ENGLISH“; die gewählte ist `accent` gefüllt. Sprachnamen stehen immer in
  ihrer eigenen Sprache, nur „SYSTEM“ wird übersetzt. Standard ist SYSTEM: die Sprache
  von Windows (Deutsch, sonst Englisch). Die Wahl wird gemerkt.
- Ein Klick wechselt die Sprache sofort, ohne Neustart: alle Texte, Tooltips, Menüs,
  Qt-Standarddialoge und auch Fehler und Hinweise fertiger Zeilen. Laufende
  Konvertierungen laufen weiter. Das Feld bleibt offen und zeigt sich in der neuen
  Sprache.
- Ist `TONSPUR_LANG` gesetzt, hat die Variable Vorrang: Unter den Pillen steht klein in
  `accent` „TONSPUR_LANG=de ist gesetzt und hat Vorrang.“, umbrochen auf die Breite der
  Pillen. Die Wahl wird trotzdem gespeichert.
- Die Kommandozeile kennt die Einstellung nicht; sie folgt `TONSPUR_LANG` und Windows.
- Beide Sprachen passen bei 1200 px Breite und 100 % wie 150 % Skalierung ohne
  Überlappung; die Screenshots liegen in `docs/screenshots/de/` und `en/`
  (`einstellungen@…`).

## Bedienelemente allgemein

- Aktive Auswahl: `accent` gefüllt, weiße Schrift, halbfett. Inaktiv: `surface` mit
  Rand `line`.
- Knöpfe in Pillenform oder rund. Boxen mit 12–14 px Eckenradius.
- Hinweise: Pille mit Rand und Schrift in `accent`.
- Selbst gezeichnete Widgets (QPainter): Wellenform mit Schnittmarken und Wiedergabelinie,
  Zeitleiste, Tempo-Regler, Schalter, Pillen.

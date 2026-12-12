# Notizen für Onboarding und Hilfe

Grundlage für das Onboarding-Overlay und die Hilfe/FAQ, solange es beides in der App noch
nicht gibt (Definition of Done für Änderungen an der Oberfläche: CLAUDE.md). Jede neue
oder geänderte Stelle der Oberfläche bekommt hier einen Eintrag; geänderte Elemente werden
nachgezogen, entfernte gestrichen. Die genaue Gestaltung steht in `docs/design.md`, hier
nur, was ein neuer Nutzer wissen muss.

Format: **Element** (wo): was der Nutzer darüber wissen muss.

## Elemente

### Kopfzeile

- **⚙ Einstellungen** (oben rechts, links neben „i“): öffnet ein kleines Feld mit der
  Sprache der Oberfläche: SYSTEM (die Sprache von Windows), DEUTSCH oder ENGLISH. Der
  Wechsel gilt sofort, ohne Neustart, und wird gemerkt. Die Kommandozeile folgt der
  Einstellung nicht.
- **i** (oben rechts): Modell, Version und Lizenz.

### Warteschlange (linke Spalte)

- **+ Dateien hinzufügen** (unter der Liste): Audio- und Videodateien wählen. Dateien und
  ganze Ordner lassen sich auch einfach ins Fenster ziehen. Videos werden zu reinen
  Tondateien.
- **Zeilen** (Liste): eine Zeile je Datei. Jede Zeile hat eigene Export-Einstellungen;
  rechts klein das Zielformat. Der Tooltip zeigt den vollen Namen und eventuelle
  Hinweise oder Fehler.
- **Zustandssymbole** (rechts in der Zeile): ✓ fertig, ! fertig mit Hinweis (Tooltip
  oder Rechtsklick zeigt ihn), ··· wartet, hüpfende Punkte: wird analysiert,
  ▶ gewählt, Prozentzahl: wird konvertiert, rotes Symbol: Fehler.
- **Statuspille** (über der Liste, rechts): Gesamtzustand der Warteschlange, z. B.
  BEREIT, KONVERTIERE 2 VON 3, 1 FEHLER.
- **Rechtsklick-Menü** (auf einer Zeile): zeigt Fehler oder Hinweise im Wortlaut, „Im
  Ordner zeigen“ und „Datei löschen“ für die erzeugte Datei, „Aus Warteschlange
  entfernen“, „Fertige entfernen“ und „Warteschlange leeren“. Entfernen und Leeren löschen
  keine Datei; „Datei löschen“ betrifft nur von Tonspur erzeugte Dateien und verschiebt
  sie in den Papierkorb. Originale werden nie gelöscht.
- **Warteschlange leeren** (Rechtsklick-Menü, letzter Eintrag): nimmt nach einer Rückfrage
  alle Zeilen heraus, auch Ausschnitte. Eine laufende Konvertierung wird abgebrochen, ihre
  halbfertige Datei gelöscht; fertige Dateien und Originale bleiben.
- **Entf-Taste:** nimmt die gewählte Zeile aus der Warteschlange.

### Schnitt und Vorschau (rechte Spalte, oben)

- **Abspielen ▶ / Anhalten** (Dateikopf, Leertaste): spielt die Vorschau genau so, wie
  exportiert wird: mit Schnitt, Tempo, Normalisierung und Gesangsentfernung. Hüpfende
  Punkte im Knopf: die Vorschau wird berechnet, ein Klick bricht ab.
- **⏮ Zum Anfang** (links daneben, Pos1): springt an die Anfangsmarke und spielt ab.
- **Schnittmarken** (die zwei dunklen Linien mit Griff in der Wellenform): ziehen, um
  Anfang und Ende festzulegen. Nur der Teil dazwischen wird exportiert; die Zeiten
  stehen darunter in der Zeitleiste.
- **Klick in die Wellenform:** setzt die Wiedergabeposition (orange Linie).
- **✂ Ausschnitt** (unter „+ Dateien hinzufügen“): macht aus dem Teil zwischen den
  Marken eine eigene Zeile unter dem Original; die Marken des Originals springen zurück.
  So entstehen mehrere Ausschnitte aus einer Datei. Der Knopf ist nur aktiv, wenn bei
  einem Original geschnitten ist. Ausschnitte heißen beim Speichern
  „<Original> – Ausschnitt 00.10–00.31“.

### Reiter „Export“

- **Einstellungen je Zeile:** Der Reiter zeigt und ändert die Einstellungen der gewählten
  Zeile. Neue Dateien starten mit den zuletzt benutzten Werten.
- **FORMAT** (Pillen): links verlustbehaftete Formate (MP3, M4A, OGG), rechts vom Strich
  verlustfreie (WAV, FLAC).
- **QUALITÄT in kbit/s:** nur für MP3, M4A und OGG; bei WAV und FLAC gesperrt.
- **Lautstärke normalisieren** (Schalter): gleicht die Lautheit auf −14 LUFS an, ohne
  die Dynamik zu verändern; dafür sind zwei Durchgänge nötig.
- **Gesang entfernen** (Schalter): löscht, was in der Mitte des Stereobilds liegt, meist
  den Gesang. Geht nur bei Stereodateien.
- **Tempo-Regler** (rechte Spalte): ziehen, Mausrad oder Pfeiltasten. Wie bei einem
  Tonband ändert sich die Tonhöhe mit. **Klick auf die Mitte** (oder Doppelklick auf den
  Regler) setzt auf 1,00× zurück.
- **Auf alle anwenden** (unten in der Mitte): überträgt die angezeigten Einstellungen auf
  alle Zeilen.
- **Erneut konvertieren:** Ändert sich bei einer fertigen Zeile eine Einstellung oder eine
  Marke, wartet sie wieder und zählt im Hauptknopf mit. Die alte Datei bleibt.

### Reiter „Metadaten & Cover“

- **Felder Interpret, Titel, Album, Jahr:** kommen aus der Quelldatei (oder der
  Online-Suche) und lassen sich bearbeiten; sie werden beim Konvertieren geschrieben.
- **Ersetzen** (neben dem Cover): eigenes Bild (JPEG oder PNG) als Cover wählen.
- **Statuszeile und „Erneut suchen“:** zeigt, ob online etwas gefunden wurde; „Erneut
  suchen“ geht nur bei eingeschalteter Online-Suche.

### Fußzeile

- **LOKALE VERARBEITUNG · KEIN UPLOAD:** Alles läuft auf dem eigenen Rechner.
- **Schalter ONLINE-SUCHE:** standardmäßig aus; dann verbindet sich die Oberfläche nie
  mit dem Internet. Eingeschaltet sucht Tonspur Tags und Cover bei MusicBrainz und im
  Cover Art Archive (mit eigenem AcoustID-Schlüssel auch per Fingerabdruck); gesendet
  werden nur Interpret und Titel bzw. der Dateiname, nie die Audiodatei. Gilt für alle
  Dateien und wird gemerkt.
- **Zielordner-Pille** („ZIEL: NEBEN ORIGINAL“): Klick öffnet „Ordner wählen …“ und
  „Neben Original“. Gilt für alle folgenden Konvertierungen und wird gemerkt.
- **Hauptknopf** („n Dateien konvertieren“): startet alle wartenden Zeilen; während der
  Arbeit wird er zu „Abbrechen“.

## FAQ-Kandidaten

Fragen, die sich aus Hinweisen und Meldungen der App ergeben, mit der Antwort in Kürze.

- **Warum hat meine WAV-Datei kein Cover?** WAV kann kein Cover speichern; Tonspur
  speichert die Datei ohne Cover und sagt es mit einem Hinweis. Für Cover MP3, M4A oder
  FLAC wählen.
- **Warum wurde die Lautstärke nur bis zu einem bestimmten Wert angehoben?** Mehr
  Verstärkung hätte die Spitzen über −1 dBTP gehoben und das Signal übersteuert. Tonspur
  komprimiert nicht, sondern hebt nur so weit an, wie es ohne Übersteuern geht; der
  Hinweis nennt den erreichten Wert.
- **„Zu leise zum Normalisieren“?** Nach dem Schnitt ist (fast) nur Stille übrig; die
  Lautstärke bleibt dann unverändert.
- **Warum ist „Gesang entfernen“ nicht möglich?** Der Effekt braucht eine Stereodatei.
  Mono-Dateien (und Dateien mit mehr als zwei Kanälen) werden ohne den Effekt abgespielt
  und konvertiert; die Pille neben dem Schalter und ein Hinweis sagen es.
- **Gesang ist nicht ganz verschwunden.** Der Effekt entfernt, was in der Mitte des
  Stereobilds liegt. Gesang mit Hall, Stereo-Effekten oder seitlich gemischt bleibt
  teilweise hörbar, Bass und Schlagzeug in der Mitte werden mit leiser.
- **„Kein Audiogerät für die Wiedergabe gefunden.“** Windows meldet kein Ausgabegerät
  (Lautsprecher oder Kopfhörer nicht angeschlossen oder deaktiviert). Konvertieren geht
  trotzdem, nur die Vorschau nicht.
- **„Das Audiogerät unterstützt … Hz mit … Kanälen nicht.“** Das Ausgabegerät kann die
  Vorschau in diesem Format nicht abspielen; ein anderes Gerät in Windows wählen. Der
  Export ist davon nicht betroffen.
- **Löscht „Warteschlange leeren“ meine Dateien?** Nein. Es nimmt nur die Zeilen aus der
  Liste; Originale und fertig konvertierte Dateien bleiben, wo sie sind. Nur die halbfertige
  Datei einer gerade abgebrochenen Konvertierung wird gelöscht.
- **Warum heißt meine Datei „Lied (1).mp3“?** Tonspur überschreibt nie eine vorhandene
  Datei. Gibt es den Namen schon, bekommt die neue Datei „ (1)“, „ (2)“ usw.
- **Warum kann ich bei WAV oder FLAC keine Qualität wählen?** Beide Formate sind
  verlustfrei; es gibt keine Bitrate zum Einstellen.
- **Warum ändert sich die Tonhöhe, wenn ich das Tempo ändere?** Der Tempo-Regler arbeitet
  wie ein Tonband: schneller klingt höher, langsamer tiefer. Die Änderung in Halbtönen
  steht neben dem Regler.
- **„Kein sicherer Online-Treffer“?** MusicBrainz hat nichts gefunden, das sicher genug
  passt; Tonspur übernimmt dann die Tags der Quelldatei. Felder lassen sich von Hand
  füllen.
- **„MusicBrainz nicht erreichbar“ / „Cover Art Archive nicht erreichbar“?** Keine
  Verbindung oder der Dienst antwortet nicht; Tonspur arbeitet mit den Metadaten der
  Quelldatei weiter. Später „Erneut suchen“.
- **Warum ist „Erneut suchen“ gesperrt?** Die Online-Suche ist ausgeschaltet; der Schalter
  sitzt in der Fußzeile.
- **„Das Coverbild ist zu groß“ / „kein JPEG- oder PNG-Bild“?** Eigene Cover müssen JPEG
  oder PNG sein und höchstens 10 MB groß.
- **„Das Jahr muss vierstellig sein“?** Ins Feld JAHR gehört nur eine Jahreszahl wie 1987.
- **„… enthält keine Tonspur.“** Die Datei (meist ein Video) hat keinen Ton, den Tonspur
  herausholen könnte.
- **Meine fertige Zeile wartet plötzlich wieder.** Eine Einstellung oder Schnittmarke
  wurde nach dem Konvertieren geändert; beim nächsten Konvertieren entsteht eine neue
  Datei, die alte bleibt.
- **Die Zeile zeigt ! statt ✓.** Fertig, aber mit Hinweis (z. B. WAV ohne Cover, Mono);
  Tooltip oder Rechtsklick nennt ihn.
- **Die Sprache wechselt nicht.** Ist die Umgebungsvariable `TONSPUR_LANG` gesetzt, hat
  sie Vorrang; das Einstellungsfeld weist darauf hin.

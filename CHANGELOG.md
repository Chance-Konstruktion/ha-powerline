# Changelog

All notable changes to **Powerline Network** (ha-powerline) are documented here.

## [Unreleased]

### Changed
- **Schnellere Abfrage bei Broadcom- und QCA-Adaptern.** Jede Abfrage lauschte zuerst
  zwei Sekunden auf Ratenmeldungen, auch wenn die Adapter danach direkt antworteten.
  Jetzt wird nur noch gelauscht, solange einem Adapter die Rate fehlt. Sendet ein
  Broadcom-Adapter neben QCA-Adaptern, behalten beide ihre Rate. Gilt ebenso für
  die ESPHome-Sonde.

### Fixed
- **Neustart über die Weboberfläche beim TL-WPA8631P V4 mit Firmware 260120.** Diese Firmware
  hat eine neue Startseite, an der die Integration den verschlüsselten Anmeldeweg nicht mehr
  erkannte. Anmeldung und Neustart endeten mit „HTTP 501“. Jetzt fragt sie den Adapter selbst.
- **Topologie-Karte: Anordnen geht nicht mehr verloren.** Wer mehrere Adapter zügig nacheinander
  verschob, dem riss die Meldung „Anordnung gespeichert“ den nächsten Adapter aus der Hand,
  und seine Position wurde nicht gespeichert.
- **Topologie-Karte: gespeicherte Anordnung bleibt erhalten.** War die Integration beim Öffnen
  gerade nicht bereit, fehlten Positionen und Grundriss bis zum Neuladen der Seite, und das
  nächste Verschieben überschrieb die gespeicherte Anordnung.
- **Topologie-Karte: die gewählte Verbindung bleibt gewählt.** Fiel eine andere Verbindung weg
  oder kam eine dazu, zeigten die Details plötzlich die Werte einer fremden Verbindung.
- **Topologie-Karte: Verlauf bei mehreren Einträgen.** Mit gesetzter `entry_id` fragte die Karte
  den Verlauf beim ersten Eintrag ab und blieb deshalb leer.
- **Topologie-Karte: durchsichtige Grundrisse werden nicht mehr schwarz.** Sie bekommen einen
  weißen Hintergrund. Bereits gespeicherte Bilder bitte neu hochladen.
- **Topologie-Karte: Sonderzeichen in Adapternamen.** Namen mit `<` oder `&` erscheinen in der
  Zeile „Schwächste/Instabilste“ richtig und können kein HTML mehr einschleusen.
- **Topologie-Karte: ausgeblendete Karten fragen nicht mehr ab.** Bisher lief die Abfrage im
  Hintergrund weiter.
- **ESPHome-Sonde meldet dasselbe wie die Integration.** Die Sonde nannte zu Adaptern
  weniger Merkmale als die Suche in Home Assistant. Beide liefern jetzt dieselben Angaben.
- **Kaputte Antworten eines Adapters stören nicht mehr.** Eine Parameterantwort mit falscher
  Länge liefert keinen erfundenen Wert, und eine unlesbare Antwort der Adapter-Webseite
  endet mit einer verständlichen Fehlermeldung statt mit einem Absturz.
- **Abgelehnte Einstellungen gelten nicht mehr als gesetzt (QCA7420).** Lehnt ein
  Adapter eine Änderung ab, liefert er die neuen Werte trotzdem bis zum Neustart,
  gespeichert hat er sie nicht. Ein zweiter QoS-Versuch meldete deshalb Erfolg, ohne
  etwas zu schreiben, und die nächste LED- oder Energiesparänderung hätte die
  abgelehnte Einstellung mitgespeichert. Jetzt zählt der gespeicherte Stand.
- **Richtiger Koordinator trotz Nachbarnetz (Broadcom).** Sah ein Adapter ein zweites
  Netz, nannte die Topologie einen unsinnigen Koordinator, weil die Netzeinträge zwei
  Byte zu kurz gelesen wurden. Jetzt zählt nur das Netz, in dem der Adapter Mitglied
  ist, und der Diagnosetext führt den Ersatz-Koordinator nicht mehr als Station. Im
  Diagnose-Export werden auch Netzkennung und Adressen eines Nachbarnetzes vollständig
  maskiert. Gilt ebenso für die ESPHome-Sonde.
- **Abgelehnte Einstellungen gelten nicht mehr als gesetzt (Broadcom).** Lehnt ein
  Adapter das Schalten von LED, Energiesparen oder QoS mit einer Fehlerantwort
  (0xA069) ab, meldete Home Assistant trotzdem Erfolg. Jetzt bleibt der bisherige
  Zustand stehen, und das Protokoll nennt die Ablehnung.
- **„Alle LEDs an/aus“ zeigt nach einer Ablehnung den echten Zustand.** Lehnt ein
  Adapter das Schalten ausdrücklich ab, behält sein LED-Schalter den bisherigen
  Zustand, wie beim einzelnen Schalten. Bleibt nur die Bestätigung aus, gilt weiter
  der gewünschte Zustand, weil QCA-Adapter dann oft trotzdem geschaltet haben.
- Modell und Firmware bleiben sichtbar, auch wenn ein Adapter einmal nicht antwortet.
  Eine neue Firmware wird innerhalb einer Stunde erkannt.
- Abgeschnittene Antworten erzeugen keine Geister-Adapter mehr. Gilt ebenso für die
  ESPHome-Sonde.
- Ein AV1300-Adapter, der beim ersten Kontakt nicht antwortet, wird später noch erkannt.
- Ein ausgefallener Hauptadapter erscheint auf dem Grundriss als offline.
- Netzwerk-Sockets werden auch nach einer abgebrochenen Suche geschlossen.
- Eine falsche Adresse der Remote-Probe führt im Einrichtungsdialog zu einer Meldung statt
  zu einem Absturz.
- Verbraucher-Hinweise erscheinen erst ab vollen 30 % Einbruch.
- **Diagnose**: Rohantworten maskieren auch Parameterwerte und Qualcomm-Verbindungsdaten.
- **ESPHome-Sonde: Link-Raten mit Flag-Bit stimmen mit der Integration überein.** Adapter, die Raten mit Bit 11 melden, erscheinen in der Sonde nicht mehr mit 0 Mbit/s.
- **ESPHome-Sonde: kaputte Parameterantworten liefern keine geratenen Werte.** Eine Antwort mit falscher Länge ergibt keinen Modell- oder Firmwarenamen mehr aus Restbytes.
- **ESPHome-Sonde: abgeschnittene oder falsch aufgebaute Firmware-Antworten ergeben keinen Firmwaretext mehr.** Ein Nutzer sieht statt geratener Bruchstücke höchstens eine leere Firmware-Angabe.
- **ESPHome-Sonde: Firmware-Antworten fremder Stationen werden ignoriert.** Die Sonde übernimmt ein VS_SW_VER nur noch vom gefragten Adapter, nicht mehr von einem anderen Teilnehmer.
- **ESPHome-Sonde fragt die Firmware auch mit MMV 0 ab.** Bleibt die übliche Anfrage unbeantwortet, holt die Sonde die Firmware nach, wie es die Integration schon tut.
- **ESPHome-Sonde verwirft zu kurze Modul-Antworten.** Eine abgeschnittene PIB-Antwort gilt nicht mehr als gelesener Block; die Sonde liest keine Restbytes aus dem Puffer als Zustand.
- **ESPHome-Sonde merkt sich eine PIB-Größe nach einem Aussetzer nicht mehr falsch.** Ein AV1300-Adapter erscheint nach einem kurzen Ausfall wieder mit LED-Zustand und richtigen Werten statt dauerhaft als generischer AV500.
- **ESPHome-Sonde begrenzt die Discovery-Zeit wie die Integration.** Auf ein stummes Netz mit mehreren Adaptern antwortet die Sonde innerhalb des Client-Zeitlimits, statt länger als eine Minute zu blockieren.
- **ESPHome-Sonde behält Modell und Firmware über stumme Abfragen.** Bleibt eine Info-Antwort aus, bleiben die zuletzt gelesenen Werte sichtbar; innerhalb einer Stunde fragt die Sonde sie nicht erneut ab, danach schon.
- **ESPHome-Sonde begrenzt ihre Merklisten.** Auch viele wechselnde Stationen lassen den Speicher der Sonde nicht mehr unbegrenzt wachsen; alte Einträge werden verdrängt.
- **ESPHome-Sonde liest FRITZ!Powerline-Zustände wie die Integration.** Bei AVM-Adaptern mit AVM-großem PIB zählen die AVM-LED-Bytes, und Energiesparen bleibt unbekannt statt geraten.
- **Pi-Sonde lehnt NaN als Zeitangabe ab.** `/v1/discover?timeout=nan` antwortet mit 400 statt mit einer Anfrage mit unbrauchbarem Zeitlimit.
- **Pi-Sonde beantwortet kaputte Anfrageziele mit 400.** Ein ungültiges Ziel wie `http://[::1` beendet die Verbindung nicht mehr ohne Antwort, sondern meldet einen Bad Request.
- **Pi-Sonde lehnt kaputte MAC-Listen mit 400 ab.** Statt für ungültige Adressen wirkungslos Anfragen zu stellen, meldet `/v1/states` einen Bad Request; die ESPHome-Sonde tat das schon.
- **Pi-Sonde begrenzt die Zahl der MAC-Adressen je Abfrage.** Mehr als 256 Adressen in `/v1/states` beantwortet die Sonde mit 400, statt die Anfrage unbegrenzt lange zu bearbeiten.
- **Remote-Probe-Client meldet abgebrochene Antworten als ProbeError.** Bricht die Gegenstelle mitten in der Antwort ab (etwa bei einem Neustart), bekommt der Einrichtungsdialog eine Fehlermeldung statt eines Absturzes.
- **Topologie-Karte: offene Menüs und der Größenregler überleben die regelmäßige Abfrage.** Ein Neuzeichnen ersetzt sie nicht mehr, während der Nutzer ein Auswahlmenü offen hat oder am Größenregler zieht.
- **Topologie-Karte: Adapter sind per Tastatur erreichbar.** Die Adapter lassen sich mit Tab fokussieren und mit Eingabe- oder Leertaste auswählen, statt nur mit der Maus.
- **Topologie-Karte: Verbindungen sind per Tastatur erreichbar.** Die Verbindungen lassen sich mit Tab fokussieren und mit Eingabe- oder Leertaste für die Details auswählen, statt nur mit der Maus.
- **Topologie-Karte: fehlende oder unerwartete Angaben vom Backend brechen die Anzeige nicht mehr.** Leere Knoten- oder Kantenlisten, fehlende Namen und ein kaputter Verlauf werden übergangen statt als Fehler oder „NaN“ zu erscheinen.
- **Topologie-Karte: Backend-Werte landen nicht mehr ungefiltert als HTML in der Karte.** Eine kaputte `offline_adapters`-Angabe mit HTML-Inhalt wird ignoriert statt eingefügt; Analysewerte werden nur noch als Zahlen dargestellt.
- **Topologie-Karte: fehlgeschlagene Schaltbefehle gelten nicht mehr als Erfolg.** Lehnt Home Assistant einen Schalter-, Auswahl- oder Knopfbefehl ab, springt der Schalter zurück und die Karte zeigt eine Fehlermeldung statt scheinbarem Erfolg.
- **Topologie: eine gemessene Rate 0 gilt als unbekannt statt als schwach.** Die Karte zeigt dafür keinen falschen „schwach“-Eindruck mehr; die vorhandenen Schwellwerttests prüfen nur Raten ab 1 und bleiben gültig.
- **Topologie-Karte: eine Rate 0 im Verlauf gilt als unbekannt.** Die Verlaufslinie zeigt dafür grau statt fälschlich „schwach“ (violett).

## [261217] - 2026-12-17

### Added
- **Nachbarnetze werden erkannt** ([#124](https://github.com/Chance-Konstruktion/ha-powerline/issues/124)).
  Stationen aus fremden HomePlug-Netzen in Reichweite gelten nicht mehr als eigene
  Adapter: Sie zählen nicht zu „Adapter online“, bekommen keine Schalter und keine
  Zustandswarnungen und erscheinen in der Topologie mit gestricheltem Ring, eigener
  Legende und ihrer Mitgliedschaft in den Details. Eine Option blendet sie ganz aus.
  Die gespeicherte Mitgliedschaft folgt jetzt der aktuellen Erkennung.
- **Neustart über die Weboberfläche auch mit verschlüsselter Anmeldung**
  ([#125](https://github.com/Chance-Konstruktion/ha-powerline/issues/125)).
  Bestätigt auf TL-WPA8631P v3.0 und v4.0 (EU). Die Weboberfläche dieser Adapter
  erlaubt nur eine Sitzung gleichzeitig: Ist sie im Browser offen, lehnt der Adapter
  die Anmeldung aus Home Assistant ab. Die Anmeldung des TL-WPA4220 wird weiter
  zuerst versucht.
- **FRITZ!Powerline 1220E**: Modell und Basis-Firmware werden erkannt, die LED lässt
  sich schalten (Dank an @bdcoyle, [#127](https://github.com/Chance-Konstruktion/ha-powerline/issues/127)).
  Adapter mit dem Herstellerpräfix F0:B0:14 werden erkannt.
- **Diagnose**: optionale Aufzeichnung der Rohantworten, mit maskierten privaten Feldern.

### Fixed
- Fällt ein Adapter bei der Abfrage aus, liefern die übrigen weiter ihre Werte.
- Netzwerk-Sockets werden auch bei Fehlern sauber geschlossen.
- Fehler bei der Suche im Einrichtungsdialog bekommen eine eigene Meldung.
- Warnungen für langsame Verbindungen werden nach dem Wegfall einer Verbindung neu scharf.
- Die Option für Rohdaten wirkt sofort, ohne Neustart.

### Security
- **Grundriss-Hintergrund kann kein Skript mehr einschleusen.** Der Websocket-Befehl
  `powerline/topology/layout/set` speicherte jeden beliebigen Text als Hintergrund,
  und die Topologie-Karte setzte ihn unmaskiert in das `href` des SVG-Bildes. Jeder
  angemeldete Benutzer (auch ohne Adminrechte) konnte so Skript hinterlegen, das im
  Browser jedes Betrachters der Karte läuft. Jetzt nimmt der Server nur noch
  Base64-Bild-Data-URLs (PNG, JPEG, GIF, WebP) an, und die Karte zeigt nur solche an,
  maskiert; das gilt auch für bereits gespeicherte Werte.

## [261209] - 2026-12-09

### Added
- **Neustart über die Weboberfläche für TP-Link-WLAN-Adapter (experimentell).**
  In den Optionen lässt sich einem Adapter IP-Adresse und Web-Admin-Passwort
  geben; er bekommt dann einen Knopf „Neustart (Weboberfläche)“, der das ganze
  Gerät samt WLAN neu startet. Gebaut für den TL-WPA4220 V5 (Firmware 1.0.12),
  noch nicht auf Hardware bestätigt. Die Anmeldung wird vor dem Speichern
  geprüft, ohne Neustart; für alle anderen Adapter geht nichts über HTTP
  ([#123](https://github.com/Chance-Konstruktion/ha-powerline/issues/123)).
  Schlägt die Anmeldung fehl, nennt der Dialog die genaue Anfrage und den
  Antwortcode; eine passwortfreie Probe zeigt, ob die Weboberfläche überhaupt
  antwortet.

### Fixed
- **Netzwerk-Sensor „Adapter online“ wird nicht mehr bei jedem Start gelöscht.**
  Die Migration alter Status-Sensoren erfasste auch diesen aktuellen Sensor,
  weil seine Kennung ebenfalls auf `_online` endet. Jetzt werden nur noch die
  alten Kennungen je Adapter entfernt.
- **Offline-Adapter bleiben nach einem HA-Neustart bekannt.** Im Betrieb
  gefundene Adapter, die beim Neustart gerade aus sind, verschwinden nicht mehr
  aus der Liste (#15).
- **LED-Befehle direkt nach einer Einstellungsänderung.** Broadcom-Adapter
  antworten kurz nach `apply` nicht; der Befehl wird jetzt wiederholt statt
  verloren zu gehen (#14).
- **Topologie-Verlauf** wird im 300-s-Takt geschrieben und beim Stoppen von
  HA gesichert (#11).

### Improved
- **Verbraucher-Korrelation ist belastbarer.** Leistungssensoren werden mit
  vier Tagen Recorder-Historie verglichen. Ein Zusammenhang wird erst gemeldet,
  wenn an mindestens drei verschiedenen UTC-Tagen jeweils wiederholt sowohl
  Last- als auch Leerlauf-Messungen vorliegen. Ein einzelner kurzer Einbruch
  löst dadurch keine Verbraucher-Warnung mehr aus (#7).

## [261123] - 2026-11-23

### Fixed
- **Einzelner fehlgeschlagener Suchlauf wird abgefedert.** Wirft `discover()`
  eine unerwartete Ausnahme (etwa ein kurzlebiger `OSError` beim Roh-Socket-
  Senden) oder meldet sich die Remote-Sonde einmal nicht, bleibt der letzte
  Stand fuer einen Abfrage-Zyklus stehen, statt alle Entities auf
  "Nicht verfuegbar" zu werfen; erst zwei Fehlversuche in Folge melden einen
  Fehler. Ohne vorherigen Stand (erste Abfrage) bleibt es beim ehrlichen
  Fehler ([#109](https://github.com/Chance-Konstruktion/ha-powerline/issues/109)).
- **Erster Alarm liest keine Datei mehr im Event-Loop.** Die Benachrichtigungs-
  kataloge werden beim Einrichten einmalig im Executor vorgeladen; bisher
  oeffnete der erste Alarm je Sprache die Katalogdatei direkt im
  Ereignis-Loop ("Detected blocking call to open"). Die Diagnose liest die
  Integrations-Version aus dem geladenen Integrations-Objekt statt per
  `read_text` aus der manifest.json.
- **FRITZ!Powerline: LED-Zustand nach Neustart richtig.** Der Zustand wird an
  den AVM-eigenen PIB-Stellen gelesen; bisher zeigte der LED-Schalter nach
  einem HA-Neustart den Standardwert. AVM-Firmware kennt keinen
  Energiesparmodus, dafuer wird kein geratener Wert mehr angezeigt.
- **Zustand spaeter gefundener Adapter.** LED, QoS und Energiesparmodus werden
  auch fuer Adapter abgefragt, die erst nach dem Start auftauchen; eine
  fehlgeschlagene Zustandsabfrage wird beim naechsten Zyklus wiederholt.
- **Suchlauf und Diagnose mit Zeitbudget.** Die Discovery-Kaskade und jede
  Diagnose-Pruefung halten ein festes Zeitbudget ein, statt sich bei stummen
  Adaptern aufzusummieren.
- **Robuster gegen beschaedigte Speicherdateien.** Raten-Verlauf und
  Topologie-Layout mit unerwarteter Struktur werden ignoriert statt das
  Einrichten oder den Layout-Websocket zu stoeren.
- **Verbraucher-Korrelation findet umbenannte Raten-Entities** ueber die
  Entity-Registry statt ueber den Namen.
- Kein KeyError mehr im Log, wenn sich Optionen eines nicht geladenen
  Eintrags aendern (etwa beim Loeschen eines Adapter-Geraets).
- **Topologie-Verlauf wird auch bei Poll-Intervallen unter 300 s gespeichert.**
  `Store.async_delay_save` ist ein Debounce: Kammen Polls schneller als alle
  300 s (Standard: 120 s), schob jeder Poll den ausstehenden Schreibzeitpunkt
  weiter nach hinten -- geschrieben wurde nur noch beim Herunterfahren, ein
  Absturz verlor die gesamte Linkraten-Historie. Der Coordinator schreibt
  jetzt selbst im 300-s-Takt und flusht beim Stoppen von Home Assistant
  die letzten Minuten nach (#11).

## [261031] - 2026-10-31

### Fixed
- **Falsche PHY-Raten bei MEDIAXTREAM-Adaptern.** Bit 11 des Ratenfelds ist
  ein Merker, die Rate steht in den unteren 11 Bits; bisher wurden solche
  Werte verworfen oder als 0 gezeigt
  ([#121](https://github.com/Chance-Konstruktion/ha-powerline/issues/121)).
- **LED-Schalter fuer INT6x00/INT7400-Adapter** wie den Netgear XAV500x ueber
  VS_SET_LED_BEHAVIOR. Die Einstellung gilt bis zum naechsten Neustart des
  Adapters ([#122](https://github.com/Chance-Konstruktion/ha-powerline/issues/122)).
- **Hersteller je Adapter** statt fest TP-Link: gemeldeter Hersteller, sonst
  die OUI-Tabelle, sonst ein neutraler Name.

## [261028] - 2026-10-28

### Added
- **Alarme nennen die wahrscheinliche Ursache.** Wird eine Strecke langsam,
  steht im Alarm, was die Historie dazu sagt: wiederkehrende Tageszeit,
  einzelner Adapter oder ganze Strecke
  ([#115](https://github.com/Chance-Konstruktion/ha-powerline/pull/115)).
- **Einbrueche mit Verbrauchern verknuepfen.** In den Optionen lassen sich
  Leistungssensoren waehlen; faellt die Rate, sobald z. B. Waschmaschine oder
  Heizluefter laufen, meldet die Integration den Zusammenhang. Die Werte
  kommen nur aus dem Recorder und werden nicht gespeichert
  ([#119](https://github.com/Chance-Konstruktion/ha-powerline/pull/119)).
- **Diagnose-Download mit den letzten Abfragen** je Adapter (gesehen, nicht
  gesehen, Fehlerart), ohne Fehlertexte und ohne URLs
  ([#120](https://github.com/Chance-Konstruktion/ha-powerline/pull/120)).

### Fixed
- **Ein einzelner verpasster Poll macht keinen Adapter mehr offline**;
  die Diagnose zeigt den Grund, das Debug-Log den Traceback
  ([#116](https://github.com/Chance-Konstruktion/ha-powerline/pull/116)).

### Performance
- **Die Alarm-Pruefung ist rund dreimal schneller** (12 Adapter, 30 Tage
  Historie: 148 ms auf 54 ms je Poll; einmal je Stunde ~105 ms, wenn die
  Stundenanalyse neu gerechnet wird).

### Documentation
- README trennt die behobene AV2000-Bit-Auslegung (#112) von der weiter
  offenen Einschraenkung zwischen zwei AV500-Adaptern
  ([#118](https://github.com/Chance-Konstruktion/ha-powerline/pull/118)).

## [261016] - 2026-10-16

### Added
- **Remote-Probe fuer Home Assistant in einem eigenen VLAN.** HomePlug wird
  nicht geroutet; steht HA im IoT-VLAN und haengen die Adapter am Trunk,
  fand die Einrichtung bisher 0 Adapter. Jetzt laeuft `probe/powerline_probe.py`
  auf einem Linux-Geraet im Netz der Adapter und liefert die Werte per HTTP
  (optional mit Token); in der Einrichtung heisst die Wahl *remote_probe*.
  Nur lesend: LED, Energiesparen, QoS und Neustart gehen darueber nicht.
  Angeregt von tim.plas.
- **Diagnose-Download mit der rohen Ratentabelle.** Unter *Geraet → Diagnose
  herunterladen* steht jetzt jedes gelesene Ratenfeld als 16-Bit-Rohwert mit
  Flag-Nibble, Bit 11 und dekodiertem Wert, auch die verworfenen
  Nennleistungs-Eintraege. Hinweis: Der Dump enthaelt die MAC-Adressen der
  Adapter. Von @fboundy
  ([#114](https://github.com/Chance-Konstruktion/ha-powerline/pull/114)).

### Fixed
- **Auch zwischen zwei AV2000 keine Phantomrate mehr.** Dort meldet jeder
  Adapter den anderen mit seiner Nennleistung (z. B. `0x68F4` = 2292), in
  einem Fremdeintrag, den der MAC-Vergleich aus 261008 nicht erwischt.
  Bit 11 (`0x0800`) des Ratenfelds kennzeichnet die Nennleistung; solche
  Werte gelten jetzt als „Rate unbekannt“ (0), die Gegenstelle kann die
  Luecke per Spiegelung fuellen. Belegt an 24 echten Werten ohne Fehltreffer.
  Gefunden und behoben von @fboundy
  ([#112](https://github.com/Chance-Konstruktion/ha-powerline/pull/112)).

### Documentation
- **Tipp fuer G.hn-Besitzer:** README verweist auf
  [dieneuser/zyxel_pla](https://github.com/dieneuser/zyxel_pla) fuer den
  Zyxel PLA6457 (G.hn wird hier nicht unterstuetzt).
- Die README behauptete, die Karte werde als Lovelace-Ressource
  registriert. Sie wird als Frontend-Modul geladen; eine Ressource braucht
  es nicht. Hinweis: nach Installation oder Update einmal Strg+F5. Gemeldet
  von @fboundy ([#113](https://github.com/Chance-Konstruktion/ha-powerline/issues/113)).

## [261008] - 2026-10-08

### Fixed
- **Keine Phantom-Verbindung mehr mit der Nennleistung des Adapters.**
  Der erste Eintrag jeder MEDIAXTREAM-`NW_STATS`-Antwort ist der antwortende
  Adapter selbst, und sein Ratenfeld traegt die Nennleistung (AV2000 ~2100,
  AV1000 ~1000) statt einer Verbindungsrate. Sie wurde als Rate des Adapters
  uebernommen und gespiegelt; zwischen zwei AV2000 stand so eine Kante mit
  2098 Mbit/s, wo tpPLC 43-55 misst. Der Eigeneintrag wird jetzt
  uebersprungen, `decode_phy_rate()` bleibt unveraendert. Gefunden, mit
  Mitschnitten belegt und behoben von @fboundy
  ([#110](https://github.com/Chance-Konstruktion/ha-powerline/issues/110),
  [#111](https://github.com/Chance-Konstruktion/ha-powerline/pull/111));
  ein Test haelt seinen Mitschnitt fest.

## [261007] - 2026-10-07

### Fixed
- **Ein verpasster Suchlauf macht keinen Adapter mehr "nicht verfuegbar".**
  Bisher galt ein Adapter als offline, sobald er in einem einzigen
  Discovery-Fenster (5 s) nicht antwortete. Auf verrauschten Leitungen oder
  ueber Phasengrenzen kommt so ein Fenster mal kurz oder ganz leer zurueck --
  dann sprangen alle Geraete fuer einen Zyklus auf "unavailable" und fingen
  sich danach wieder
  ([#109](https://github.com/Chance-Konstruktion/ha-powerline/issues/109)).
  Jetzt braucht es zwei Fehlrunden in Folge (`OFFLINE_AFTER_MISSED_POLLS`);
  die erste Antwort danach setzt den Zaehler zurueck.

### Added
- **Zyxel PLA5456** in der Hardwaretabelle: Discovery vom Melder bestaetigt
  (#109), LED / Energiesparen / QoS noch offen.

## [260909] - 2026-09-09

### Added
- **Energiesparen auf AV1300.** Aus einem Mitschnittpaar (ein/aus) des
  TL-PA8010P in [#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108).
  Es sind **dieselben fuenf Werte in derselben Reihenfolge** wie in der
  AV500-Tabelle, nur um konstant `0x694` verschoben -- diese Beziehung macht die
  Offsets glaubwuerdig statt bloss beobachtet, und ein Test haelt sie fest. Die
  Bytes liegen bei `0x27D5` bis `0x2907`, also jenseits der generischen 9072;
  das war der zweite Grund, warum es vor der richtigen PIB-Groesse nicht gehen
  konnte. Die acht Pruefsummenbytes aus beiden Richtungen stehen als Test im
  Code -- darunter der Fall, in dem zwei geaenderte Bytes auf dieselbe
  Pruefsummenstelle fallen und sich zu `0x97` verrechnen, genau wie im
  Mitschnitt. Am Geraet bestaetigt: der Melder hat den Schalter auf dem
  TL-PA8010P ein- und ausgeschaltet und die Wirkung in tpPLC nachgesehen.
- **LED und QoS auf TP-Link AV1300 (TL-PA8010P, TL-WPA8631P).** Aus den
  tpPLC-Mitschnitten in
  [#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108)
  zurueckgebaut. Die Adapter sprechen dieselbe Qualcomm-Mechanik wie bisher,
  nur ist ihre PIB **22344 Byte** gross statt 9072, und die LED-Tabelle liegt
  woanders (elf Bytes bei `0x255F` und `0x2587`-`0x25CF`). **QoS brauchte
  keine einzige neue Konstante**: dasselbe Feld bei `0x0ADC`, dieselben vier
  Werte, auf allen drei Adaptern bestaetigt. Auch die Pruefsummenregel gilt
  unveraendert -- `qca_pib_set_byte` reproduziert die Bytes des Herstellers
  aufs Bit (elf LED-Bytes um `0x01` verschoben ergeben `0x61` -> `0x60`,
  genau wie im Mitschnitt). Neues Modul `homeplug/av1300.py`.
  Die 22344 sind die Laenge, die tpPLC beim Schreiben ankuendigt; die 20888,
  die es vorher liest, sind es nicht. Der Unterschied ist nicht akademisch:
  faellt die Groesse zu klein aus, tut die LED stillschweigend nichts, waehrend
  QoS weiter funktioniert -- `0x0ADC` liegt auch in der kleinen PIB, `0x255F`
  nicht. Beides ist am Geraet bestaetigt: die LED auf dem
  TL-PA8010P (einzeln und ueber "Alle LEDs an/aus"), QoS auf allen drei
  Adaptern.
- **Erkennung ueber die PIB-Laenge.** `VS_SW_VER` liefert auf diesen Adaptern
  nur Nullen, es gibt also weder Firmware-Zeichenkette noch Modellnamen. Die
  Sondierung liest ein kurzes Fenster knapp **unter** einer vermuteten Groesse
  und noch einmal **auf** ihr und nimmt die Groesse nur an, wenn das erste
  gelingt und das zweite scheitert. Ein Adapter, der jeden Offset beantwortet,
  wird damit nie auf eine groessere PIB hochgestuft; schlaegt die Sondierung
  fehl, gilt die bisherige Groesse. Das Ergebnis wird je Adapter gemerkt.

### Fixed
- **Die langsamste Verbindung fehlte in der Topologie.** Seit 260907 liest der
  Parser zwar alle Paar-Raten, uebernommen wurde je Adapter aber nur die
  schnellste -- in einem Netz aus drei Adaptern fiel die schwaechste Kante
  damit immer heraus (gemeldet in #108). Jede gemessene Strecke wird jetzt an
  den Topologiegraphen gemeldet.
- **Der LED-Zustand auf AV1300 war erfunden, nicht gelesen.** Er wurde mit den
  AV500-Offsets aus einer abgeschnittenen PIB geholt und meldete deshalb "an",
  waehrend die Lampen aus waren. Jetzt wird die richtige Tabelle gelesen -- und
  wenn sie nicht eindeutig ist, bleibt der Zustand **unbekannt** statt falsch.

- **Rolle und Hersteller in der Karte.** Die Rolle stand immer auf "unknown",
  weil die MAC des Koordinators (CCo) nirgends ankam -- sie steht in jedem
  `VS_NW_INFO` bei Offset 30 und wird jetzt gelesen. Und als Hersteller stand
  bei jedem Geraet "Powerline": die Adapter nennen ihren Hersteller selbst
  nicht, deshalb gibt es jetzt eine kurze Zuordnung ueber die MAC-Kennung.
  Bewusst kurz -- sie enthaelt nur Kennungen von Geraeten, die wirklich
  geprueft wurden; alles andere behaelt die neutrale Bezeichnung, statt zu
  raten. Beides in #108 gemeldet.

### Documented
- **Der Umrechnungsfaktor `21/16` gilt auch auf AV1300 — jetzt belegt.** In
  [#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108) hat der
  Melder Diagnose-Lauf und tpPLC-Anzeige **in derselben Minute** aufgenommen.
  Zwei dreistellige Werte treffen damit auf die Einheit genau (694→910,
  603→791), zwei weitere auf 1 Mbit/s. Beim ersten Versuch lagen die Messungen
  31 Stunden auseinander, und daran scheiterte der Nachweis: eine schwache
  Strecke wandert zwischen zwei Abfragen um mehrere Prozent. Kein Codeaenderung,
  nur die Unsicherheit aus `PROTOCOL.md` gestrichen.

### Known
- **LED auf dem TL-WPA8631P ist ueber Powerline nicht erreichbar.** Diese
  Modelle haben eine Weboberflaeche, und tpPLC schaltet ihre LED per HTTP an
  die IP des Adapters -- es geht gar kein Verwaltungsrahmen ueber die Leitung
  (im Mitschnitt bestaetigt). Das ist die Bauweise der Geraete, keine Luecke
  hier.
- **Energiesparen kennt der TL-WPA8631P gar nicht.** tpPLC bietet den Schalter
  nur auf dem TL-PA8010P an; die WLAN-Modelle haben stattdessen "Lower
  PLC-to-VDSL Interference Mode" ([#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108)).
  Der Schalter erscheint hier trotzdem, denn ausgelesen wird die Faehigkeit
  nicht -- was er auf diesen Modellen bewirkt, ist ungeprueft. Die Sicherung im
  Code schreibt nur, wenn alle fuenf Bytes vorher entweder auf ihrem Ein-Wert
  oder auf Null stehen; steht dort etwas anderes, bricht der Schreibvorgang ab,
  statt zu raten.

## [260907] - 2026-09-07

### Fixed
- **Raten auf AV1300-Adaptern (TL-WPA8631P, TL-PA8010P) bleiben nicht mehr auf
  0.** Die Adapter antworten sehr wohl auf `VS_NW_INFO` (`0xA039`) — nur las der
  Parser die falsche Stelle. Die Antwort endet in einer **Stationsliste** mit
  einem 24-Byte-Eintrag je Gegenstelle; die bisherige Regel "die letzten beiden
  4-Byte-Werte" trifft ab dem **dritten** Adapter nur noch die Auffuellbytes des
  zweiten Eintrags. Bei zwei AV500-Adaptern gab es genau einen Eintrag mit einem
  Null-Mittelfeld, weshalb die alte Regel dort zufaellig passte. Der Parser sucht
  jetzt die **bekannte MAC der Gegenstelle** im Rahmen und liest die Raten
  dahinter — unabhaengig von der Kopflaenge.

  Belegt an den drei Adaptern aus [#108](https://github.com/Chance-Konstruktion/ha-powerline/issues/108):
  jede Strecke kommt von beiden Enden spiegelverkehrt heraus (613/709 gegen
  709/613), und genau diese Symmetrie ist der Beweis fuer die Feldgrenzen. Die
  Rahmen aus dem Bericht liegen als Test bei.

### Known
- **Der Umrechnungsfaktor `21/16` ist auf AV1300 nur der Groessenordnung nach
  bestaetigt.** Gegen tpPLC gehalten (Screenshots aus #108) steht fest: ein
  Faktor um 1,3 ist noetig, ohne ihn liegt die Anzeige rund 18 % zu niedrig.
  Der genaue Wert bleibt offen — die beiden Messungen lagen 31 Stunden
  auseinander, und ueber die sechs Richtungen streut das Verhaeltnis von 1,14
  bis 1,30. Die drei schnellen Strecken liegen dabei innerhalb von ~2 % beim
  Faktor `21/16`, die drei langsamen 9–15 % daneben; das sieht nach Drift der
  Messwerte aus, nicht nach falscher Konstante. Klaeren laesst es sich nur mit
  tpPLC-Anzeige und Diagnose-Lauf **in derselben Minute**.
- LED, QoS und Energiesparen bleiben auf diesen Adaptern ohne Wirkung, und der
  gemeldete LED-Zustand ist ein Vorgabewert, kein gelesener. Dafuer fehlt ein
  tpPLC-Mitschnitt.

## [260905] - 2026-09-05

### Fixed
- **Arbeit von GitHub zurueckgeholt, die beim Umzug liegen blieb.** Das
  GitLab-Repository zweigte am 30.07.2026 bei PR #96 ab; die 16 Commits, die
  danach noch auf GitHub entstanden, kamen nie mit. Darunter war ein
  Fremdbeitrag: @monhomelabs Interface-Auswahl (#97 / #98). Sie ist samt
  Tests und Uebersetzungen wieder da, mit dem urspruenglichen Commit und
  damit unter seinem Namen. Ebenso zurueck: der Danksagungs-Abschnitt der
  README und die Netgear XAV5602 in der Hardware-Tabelle, die @lemeshovich
  Ende-zu-Ende verifiziert hat (#104).
- **Version von 260729 auf 260905.** Auf GitHub war bereits **260801**
  veroeffentlicht. Ohne diesen Sprung waere der gespiegelte Stand fuer jeden,
  der 260801 installiert hat, eine Ruecknahme -- HACS haette nie wieder ein
  Update angeboten.

## [260801] - 2026-08-01

### Added
- **Network interface selector in the config flow.** Hosts with several NICs can
  now pick the interface the adapters actually live on (e.g. a VLAN leg) instead
  of always probing the first one found. The dropdown lists every up,
  non-virtual interface — the HAOS-internal `hassio` bridge is filtered out —
  and defaults to `auto`, which keeps the previous auto-pick behaviour. The
  chosen interface is stored in the config entry, so discovery stays on the same
  NIC across restarts. Reported, implemented and verified on two-NIC hardware by
  @monhomelab in #97 / #98.

### Changed
- **Quality colours no longer collide with "no connection".** The `< 150 Mbit/s`
  tier now has its own colour (🟣) instead of red. Red is reserved exclusively
  for a broken link — offline adapters and history outage gaps — so a red line
  always means *no connection*. The topology edges, legend and quality labels
  follow the new scheme.
- **History trend line is coloured by quality tier.** The history graph's trend
  line now uses the same tier colours as the legend (> 700 / 400–700 / 150–400 /
  < 150) at each point, instead of a single flat blue line, so link quality over
  time is visible at a glance.

## [260723] - 2026-07-23

### Added
- **Switchable adapter icon style.** *Arrange* mode now offers a **ChatGPT ↔
  Claude** toggle for the adapter icons. The new *Claude* set is a crisp vector
  adapter (body, single cable, status LEDs) that stays sharp at any size, is
  theme-aware (the body follows the card background, so it adapts to dark mode)
  and colours its outline by link quality while its LEDs reflect the LED switch
  state. PLC links attach at the cable output on the bottom of the adapter. The
  original *ChatGPT* photo icon remains the default. The choice is stored
  server-side with the rest of the layout.
- **Adjustable adapter icon size.** *Arrange* mode gained a size slider that
  scales the adapter icons (0.5×–2.5×). The chosen size is stored server-side
  alongside the layout, so it is the same on every device.
- **Arrange adapters on a floor plan.** The topology card gained an *Arrange*
  mode: upload your own background image (e.g. a floor plan) and drag each
  adapter to where it physically sits in your home. Positions and the
  background are stored server-side by the integration, so the same layout
  appears on every device (phone, tablet, PC). New adapters still get an
  automatic position; *Auto layout* resets everything back to the
  force-directed graph.

### Changed
- **Outages are visible in the link-rate chart.** The history sparkline no
  longer draws a continuous line across periods when an adapter was
  offline/disconnected. Each contiguous online stretch is drawn separately and
  every gap is marked red, so an outage can no longer masquerade as
  uninterrupted availability — even when the speed before and after the gap is
  the same.

## [260718] - 2026-07-18

### Changed
- **English suggested area.** Adapters and the network device now suggest the
  area *Network* instead of the German *Netzwerk*, matching the rest of the
  English-by-default device metadata. The suggestion only applies to newly
  created devices and can be changed at any time in Home Assistant.

## [260717] - 2026-07-17

### Added
- **Adapter controls in the topology card.** Selecting an adapter now lists its
  controllable entities (LED and power-saving toggles, QoS priority selector,
  restart button) directly in the card, driven via Home Assistant services. The
  controls sit above the info block.
- **Live sparkline readout.** Hovering the link-rate chart shows the value and
  time at the pointer position; the range maximum is shown only when the pointer
  is outside the chart.
- **Bilingual topology card.** All card text now follows Home Assistant's UI
  language — German when it is set to German, English otherwise. Previously the
  card was German-only.

### Changed
- **Readable link-rate label.** The "Max … Mbit/s" label moved out of the
  horizontally-stretched SVG into a legible HTML overlay, and its font is
  slightly larger.
- **Plain-language labels.** Link quality now reads *very good / good / fair /
  poor* (*sehr gut / gut / mittelmäßig / schlecht* in German), with a colour
  dot, instead of the raw colour key; the adapter role shows *Coordinator /
  Station* (*Zentrale (Koordinator) / Teilnehmer*) instead of the HomePlug
  acronyms *CCo* / *Station*.
- **Typography tweaks.** Larger info/detail text, smaller adapter name labels in
  the graph.

## [260706] - 2026-07-06

### Added
- **Link-rate history.** Rolling history per connection — raw samples for the
  last hour, 15-minute aggregates for 30 days — persisted across restarts via
  the HA Store. New websocket command `powerline/topology/history` returns the
  series; the topology card shows it as a sparkline with 1 h / 24 h / 7 d /
  30 d ranges when a connection is selected.
- **Instability analysis.** The analysis payload now names the *most unstable*
  connection (rate variation over 24 h, combining bucket-to-bucket variation
  and in-bucket swing); the card surfaces slowest/most-unstable/offline in a
  compact analysis line.
- **Smart alerts** (optional, on by default, new options-flow switch):
  persistent notifications when a connection has been much slower than its
  24-hour baseline for 30 minutes (with hysteresis so alerts don't flap),
  when an adapter is removed from the topology, and when a new adapter joins.
  Adapter names in alerts follow device-registry renames.
- New topology event `adapter_removed` (fired when an offline adapter ages out
  of the graph after the retention window).
- **Powerline Mesh Topology.** The integration now builds a live graph of the
  powerline network: adapters as nodes, PLC links as edges. Discovery collects
  real pairwise link measurements (responder→peer PHY rates from
  NW_STATS/LINK_STATS/NW_INFO confirms) and detects the network's Central
  Coordinator (CCo) via MX NW_INFO. Where the protocol exposes no pairwise
  data, the graph falls back to honestly flagged *estimated* edges.
- **Lovelace card `powerline-topology-card`.** Auto-registered as a frontend
  resource — add it to any dashboard without manual resource setup.
  Force-directed layout, link-quality colours (>700 green / 400–700 yellow /
  150–400 orange / <150 red), line width by speed, dashed estimated links,
  CCo highlight, click details for adapters and connections, live refresh.
- **Sidebar panel "Powerline".** Full-page topology view with its own entry in
  the sidebar (icon `mdi:lan`), enabled by default and toggleable in the
  integration options — changes apply immediately, no restart needed.
- **Topology events** on the Home Assistant bus (`powerline_topology_event`):
  `adapter_online`, `adapter_offline`, `connection_added`, `connection_lost`
  and `link_rate_changed` (noise-filtered: only ≥10 % moves or a colour-class
  change fire). Ready for automations like "Verbindung Wohnzimmer ↔ Keller ist
  deutlich langsamer".
- **Websocket API `powerline/topology`** returning `{nodes, edges, analysis}`,
  where `analysis` names the worst link, the best adapter, and offline or
  newly discovered adapters. Node names follow device-registry renames.

## [260627] - 2026-06-27

### Added
- **Dedicated HACS info page (`info.md`).** HACS now renders a purpose-built,
  pure-Markdown info page instead of the HTML-heavy README (`render_readme` is
  disabled). Same content — highlights, hardware matrix, entities, configuration,
  requirements and troubleshooting — but rendered cleanly in the HACS frontend.

### Fixed
- **Corrected `iot_class` to `local_polling`.** The integration polls adapters
  via a `DataUpdateCoordinator`, so it is a polling integration, not push. Also
  declared the component `loggers` in the manifest (best practice).

## [260617] - 2026-06-17

### Changed
- **Switched to calendar-based release numbers (`YYMMDD`).** Releases are now
  versioned by date (e.g. `260617` = 2026-06-17) instead of SemVer. This is
  easier to read at a glance and sorts chronologically. It also fixes update
  detection for anyone still on the never-published **`4.x` pre-release**:
  SemVer `0.x` versions were *lower* than the stranded `4.2.0`, so HACS offered
  no update. A `YYMMDD` number is numerically greater than `4.2.0`, so the
  update is detected again. The Git tag for each release must match the
  `manifest.json` version (e.g. tag `260617`).

### Added
- **Delete a single adapter from the UI.** Each adapter is already its own
  device; now the integration implements `async_remove_config_entry_device`, so
  every adapter device gets a **Delete** button. You no longer have to remove and
  re-add the whole integration to clear out a wrongly detected adapter or one you
  swapped/replaced. A deleted adapter is forgotten from the coordinator and
  dropped from the stored device list, so it doesn't reappear after a restart.
  The **Powerline Network** overview device can't be deleted (it represents the
  integration itself), and an adapter that is still plugged in and reachable is
  rediscovered on the next poll — unplug it first to remove it for good.

## [0.3.0] - 2026-06-14

### Added
- **LED control now works on FRITZ!Powerline (AVM QCA7420).** AVM adapters
  (e.g. 510E) use a QCA7420 chip but ship "Custom" firmware with a **larger PIB**
  (9796 B vs the 9072 B the generic QCA path assumed) and an **AVM-specific LED
  table** (7 enable bytes at `0x1ED3 … 0x1F23`). The previous code wrote only the
  first 9072 bytes with a wrong open length/checksum, which the firmware rejected
  (`close status 31 00 5d`). A new `homeplug/fritz.py` module reads/writes the
  adapter's **real PIB size**, flips the AVM LED offsets (keeping the section
  checksums valid), and retries the asynchronous close — reconstructed
  **byte-for-byte** from a capture of the AVM app. Detection is by OUI or an
  `AVM`/`FRITZ` firmware/HFID marker. Discovery, status and PHY rates are
  unaffected.

- **Restart button for FRITZ!Powerline.** A per-adapter **Restart** button
  reboots the adapter via the QCA reset MME (`VS_RS_DEV`, `0xA01C` → `0xA01D`),
  captured from the FRITZ!Powerline app's restart action (empty request,
  MMV=0x00, QCA OUI). Soft reboot, not a factory reset; the adapter drops offline
  for a few seconds and the next poll picks it back up. Only created for AVM
  adapters for now.

### Changed
- **No QoS or power-saving entities for FRITZ!Powerline.** Per the FRITZ!
  Powerline app, these adapters (e.g. 510E) only expose LED, restart and reset —
  there is no QoS or power-saving option. The integration no longer creates a
  QoS selector or a power-saving switch for AVM adapters (detected by OUI or an
  AVM/FRITZ model/firmware string); the LED switch is still created.

### Documentation
- **PROTOCOL.md §9b** documents the FRITZ!Powerline LED path (real PIB size, AVM
  LED offsets, checksum folding, async close) and what restart/reset still need.
- **README** now lists FRITZ!Powerline in the hardware matrix and is honest about
  its scope: LED works (byte-verified against the AVM app capture), QoS/power
  saving are intentionally absent, and restart/reset are still to come.

## [0.2.6] - 2026-06-13

### Fixed
- **Mixed-network PHY rates no longer show 0 Mbit/s on one end.** In a mixed
  Broadcom + Qualcomm network the QCA "2-adapter symmetric mirror" still fired
  and gave the Broadcom adapter a *guessed* rate, which then blocked its real
  `NW_STATS` reading — so the two ends of the same link disagreed (e.g. AV1000
  TX=300/RX=0 vs AV500 TX=385/RX=11). The symmetric mirror is now restricted to
  **pure-QCA** networks; in a mixed network the real `NW_STATS` link rate is
  applied consistently to **both** ends. Pure-Broadcom and pure-QCA behaviour is
  unchanged.

## [0.2.5] - 2026-06-13

### Changed
- **Docs: mark AV500 (QCA7420) as verified everywhere and remove stale claims.**
  The Supported-Hardware matrix now shows the QCA7420 LED/QoS/power-saving column
  as ✅ verified, and the notes/troubleshooting/platform docstrings no longer say
  Qualcomm control is "not offered / Broadcom-only / too risky" — it's verified on
  two AV500s. Fixed a dead `PROTOCOL.md` §9 anchor in the README.

## [0.2.4] - 2026-06-13

### Fixed
- **Offline adapters now show "unavailable" instead of stale rates.** When an
  adapter is unplugged it is correctly flagged offline, but its TX/RX rate
  sensors kept displaying the last-seen speed. Every *per-adapter* entity (TX/RX
  rate, LED, Power Saving, QoS) now reports `unavailable` while the adapter is
  offline — HA greys it out and leaves a clean gap in history, instead of logging
  a misleading value. The connectivity binary sensor stays available so it can
  report "Disconnected", and the network-wide sensors are unaffected.
- **Options-flow translation:** the *Scan interval* field label now localizes
  correctly — it was under `options.data` instead of `options.step.init.data`
  (caught by the new hassfest CI), so it never showed the translated label.

### Internal
- **CI added**: `validate.yml` (HACS + hassfest), `tests.yml` (pytest on every
  push/PR), and `release.yml` (auto-builds and attaches `powerline.zip` on each
  release, per `hacs.json`).
- Added `issue_tracker` to `manifest.json` (required by HACS validation).
- Removed the unused `Preview.html` dev helper; expanded `.gitignore`.

## [0.2.3] - 2026-06-12

### Fixed
- **"All LEDs Off/On" now matches the physical LEDs on QCA (AV500) adapters.**
  A QCA adapter can *apply* a LED write but drop the close confirmation, so the
  per-adapter call reported failure even though the LED changed — the dashboard
  switch stayed on while the LED was physically off (Broadcom/AV1000 acks
  reliably, so it was unaffected). The bulk buttons now reflect the requested
  state for every adapter (like tpPLC) instead of trusting the flaky per-write
  ack. Individual LED switches are unchanged (they stay honest about a failed
  write).

## [0.2.2] - 2026-06-12

### Changed
- **Docs & labels match the tpPLC wording.** README now describes each control
  (LED on/off; Power Saving = lower power draw when the attached device has been
  off/unplugged ~5 min; QoS = pick the highest-priority traffic type) and lists
  the **All LEDs On/Off** buttons. Corrected the stale "LED/QoS/power-saving are
  Broadcom-only" notes — these are verified on **Broadcom and Qualcomm** now.
- **QoS option labels** renamed to the tpPLC terms: *Internet*, *Online Games*
  (de *Onlinespiele*), *Audio / Video* (de *Audio oder Video*), *Voice over IP*.
  Option keys are unchanged, so existing automations keep working.

## [0.2.1] - 2026-06-12

### Added
- **"All LEDs On" / "All LEDs Off" buttons** on the network device — mirrors the
  two buttons in tpPLC. Each loops the existing per-adapter LED control, so it
  works across mixed networks (every adapter takes its own chipset path), then
  refreshes the per-adapter LED switches. No new protocol/capture needed.

## [0.2.0] - 2026-06-12

This release marks **AV500 (Qualcomm QCA7420) control as verified on real
hardware**: LED, QoS and power saving now apply on **two different AV500
adapters** with no factory reset, completing dual-chipset (Broadcom + Qualcomm)
support.

### Highlights
- **AV500 LED / QoS / power saving confirmed working on two adapters.** The
  universal open checksum (0.1.11) was the missing piece — both `54:FE:E3` and
  `55:09:3F` now apply PIB writes and report their correct state, no reset needed.
- **PIB writes are safe.** Control is a read-modify-write of the adapter's *own*
  PIB carrying the universal `~xorfold32` open checksum; the frames are
  byte-identical to tpPLC and a rejected write is detected (close status
  `31 00 30`) and reverted — it cannot half-apply or brick an adapter. Raw
  `VS_WR_MOD` / `VS_MOD_NVM` are never sent. See `PROTOCOL.md` §9.

### Fixed
- **Mixed networks (Broadcom AV1000 + Qualcomm AV500 together) now work.** The
  chipset used to be detected once for the whole instance, so a network that
  contained AV500s forced *every* adapter onto the Qualcomm path: an AV1000 then
  failed to apply LED / QoS / power saving, mis-read its state, and showed no PHY
  rate. Chipset is now tracked **per adapter (per MAC)** — control, state reads
  and rate fetching each branch on the individual adapter's protocol, and a
  not-yet-identified adapter tries both. Rate fetching no longer stops at the
  first Qualcomm reply: in a mixed network it also runs the Broadcom rate methods
  for the non-QCA adapters.

### Changed
- Docs refreshed for the release: `README.md` (AV500 verified, safety note,
  roadmap), `PROTOCOL.md` §9 (control implemented & verified), and the QCA PIB
  code comments. `manifest.json` → `0.2.0`.

Includes everything from 0.1.6 – 0.1.12: QCA power-saving control, the
generalized then **universal** open checksum, corrected PIB offsets, real-state
reads, and the mixin-based `homeplug/` package refactor.

## [0.1.12] - 2026-06-11

### Changed
- **Internal refactor: the ~2,000-line `homeplug.py` is now a mixin-based package
  (`homeplug/`).** It splits into `const` / `frames` / `parsers`, a
  `_HomeplugBase` transport (dual raw sockets, send/recv, framing) and focused
  mixins — `DiscoveryMixin`, `StateMixin`, `QcaPibMixin`, `ControlMixin`,
  `DiagnosticsMixin` — composed into the same `HomeplugAV` facade. Purely
  structural: every function and constant is byte-identical (verified by AST),
  the public API (`from .homeplug import HomeplugAV, find_interface,
  is_available, async_discover, async_diagnose`) is unchanged, and all 56 tests
  pass without changes to their assertions.

## [0.1.11] - 2026-06-11

### Fixed
- **QCA writes are now accepted by *every* adapter (universal open checksum).**
  The write-open command carries a 4-byte checksum the adapter validates before
  *applying* a write. The previous value — the `0x0376` section checksum XOR a
  fixed key (`91 cb ab 39`) — had been cracked from a single adapter and did not
  generalize: a second AV500 (`55:09:3F`) rejected every write with close status
  `31 00 30` while its twin (`54:FE:E3`) applied them, even though tpPLC drove
  both fine. The real value is the open-plc-utils `checksum32`: the bitwise
  complement of a 32-bit XOR-fold over the **whole PIB** (little-endian words),
  stored little-endian. It is now computed directly from the PIB being written
  (`qca_pib_checksum()`) and reproduces tpPLC's bytes for both adapters.
- **Corrected all QCA PIB offsets to the true tpPLC offsets.** The read parser
  read the chunk payload at `pl[25]` and the write builder placed it at `pl[26]`
  — both shifted `+2` from the real offsets (data at `pl[27]`/`pl[28]`). Because
  the read and write shifts *cancel* for the PIB payload, one adapter appeared to
  work; only the whole-PIB open checksum exposed the error. All field offsets are
  now the true offsets, verified byte-identical against captures from **both**
  adapters: LED `0x1ED3…0x1F6B`, QoS `0x0ADC`, power saving `0x2141/0x2142/0x21EA/
  0x2264/0x2273`, section checksums `0x0374`/`0x03BC` (XOR-fold into byte `o % 4`).
- **Real QCA state (LED/QoS/power saving) is read from the corrected offsets**, so
  Home Assistant shows the adapter's actual current state on both adapters.

## [0.1.10] - 2026-06-11

### Fixed
- **A rejected QCA write is now reported as failed.** The close (apply) response
  carries a status: a healthy apply is all-zero, but some adapters reject it
  with a non-zero code (`31 00 30`) and then never change the LED/QoS/power
  saving — confirmed on hardware (one AV500 applied, its twin rejected every
  write while tpPLC worked on both). We now treat a non-zero close status as a
  real failure (logged with a hint to power-cycle the adapter / disable power
  saving) instead of pretending success.
- **Real QCA state is now read from the PIB.** On Qualcomm adapters the LED, QoS
  and power-saving state is read directly from the PIB (LED table, `0x0ADE`,
  `0x21EC`), so Home Assistant shows the adapter's actual current state instead
  of a default guess.

## [0.1.9] - 2026-06-11

### Diagnostics
- Log the adapter's **open and close responses** for a QCA PIB write. The bytes
  are stored and read-back-verified but the AV500 doesn't apply LED/power-saving
  at runtime, so this captures the device's status code (e.g. a non-zero
  `31 00 30` vs the healthy `00 00 00`) to find why the change isn't activated.

## [0.1.8] - 2026-06-10

### Fixed
- **QCA writes were stored but never applied (LED/QoS/power-saving did nothing).**
  The write-open command carries a 4-byte PIB checksum the adapter validates to
  *activate* the change; we were sending `crc32` (wrong), so the AV500 accepted
  and stored the bytes (read-back even "verified") but never applied them — the
  LED wouldn't toggle, etc. Cracked the real value from captures: it equals the
  `0x0376` checksum field **XOR a fixed key** (`91 cb ab 39`), matching LED, QoS,
  power-saving and start captures exactly. Now computed correctly.
- **Rate showed 0 when one direction was idle.** `VS_NW_INFO` often reports only
  one direction; the parser now accepts a partial reply and fills the missing
  direction from the peer (so HA shows e.g. ~168 instead of 0).

## [0.1.7] - 2026-06-10

### Fixed
- **QCA LED/QoS/power-saving falsely reported as failed.** Hardware logs proved
  the PIB writes were accepted and persisted (a "failed" QoS write was still on
  the device later; power saving visibly throttled the link), but the AV500 can
  keep serving the *old* PIB image for many seconds, so the read-back
  verification timed out, reported failure, and Home Assistant reverted the
  toggle — making working controls feel dead. Success is now determined the
  same way tpPLC does it: **open + every data chunk + close acknowledged**.
  The read-back remains as an informational log line only.

## [0.1.6] - 2026-06-10

### Added
- **Qualcomm (AV500) power-saving control.** Decoded from tpPLC captures: power
  saving sets 5 PIB bytes (`0x2143`=08, `0x2144`=96, `0x21EC`=01, `0x2266`=01,
  `0x2275`=02; off = all zero) plus the two XOR checksums. Generalized the
  checksum maintenance into one rule — a byte at offset `o` folds into checksum
  byte `(o % 4) XOR 2` of both fields — verified against two independent
  power-saving captures (predicted delta `01 08 97 02` == actual) and reused for
  QoS. Implemented as a PIB read-modify-write with retried read-back.

## [0.1.5] - 2026-06-10

### Fixed
- **QCA LED/QoS write "not confirmed".** The adapter commits the PIB a moment
  after the close, so the immediate read-back could still read the old value and
  report failure even though the write (verified byte-correct + acked) actually
  applied. The read-back now retries a few times with a short delay.
- **One adapter showing 0 Mbps.** A QCA `VS_NW_INFO` reply occasionally reports
  one direction as 0. In a 2-adapter network the link is symmetric, so a peer's
  rate is now mirrored (swapped) onto an adapter that got none.

## [0.1.4] - 2026-06-10

### Added
- **Qualcomm (AV500) QoS control.** Decoded from tpPLC captures: the QoS mode is
  a 2-byte PIB value (`0x0ADE`: internet `0x0000`, gaming `0xFA41`, audio/video
  `0xFA42`, VoIP `0xFA43`). Setting it also updates two **XOR checksums**
  (`0x0376`, `0x03BE`); since the checksum is XOR-linear we maintain it by
  XOR-ing the value delta — verified to reproduce the captured bytes exactly.
  Implemented as a PIB read-modify-write with read-back confirmation.

### Fixed
- **QCA PHY rate now matches tpPLC.** The raw `VS_NW_INFO` field is the firmware
  average PHY rate; tpPLC displays `floor(raw * 21/16)`. The integration applies
  the same factor (verified: 124→162, 140→183, 141→185, 142→186).

## [0.1.3] - 2026-06-09

### Fixed
- **QCA (AV500) PHY-rate decoding.** Decoded from a full tpPLC-start capture:
  the `VS_NW_INFO` (`0xA039`) confirm carries the responder's average PHY data
  rates as the **last two 4-byte little-endian** values (TX at end-8, RX at
  end-4, Mbit/s). 0.1.2's best-effort 2-byte heuristic is replaced by this exact
  parse, verified against the capture (e.g. `…7c000000 8c000000` → TX 124 / RX
  140, mirrored on the peer). PLC rates fluctuate, so the integration shows the
  current link rate, which can differ from a momentary tpPLC reading.

## [0.1.2] - 2026-06-09

### Fixed
- **Qualcomm (AV500) rates always 0 + ~50s polls.** The rate query used the
  wrong MME (`0xA048`, which the QCA7420 ignores), so the chipset stayed
  `unknown` and every poll spent ~50s timing out on Broadcom (`0x8912`) methods.
  Now the poll tries the **correct `VS_NW_INFO` (`0xA038`)** MME (which the
  AV500 answers), marks the chipset `qualcomm`, parses the per-station PHY
  rates, and **skips the Broadcom methods entirely** on a QCA network (poll
  drops from ~50s to a few seconds). Rate parsing is best-effort and
  range-validated; the full response is logged for refinement.

### Changed
- **Diagnose** now dumps full frames (256 bytes instead of 60) so large QCA
  responses (`VS_NW_INFO`/`VS_NW_INFO_STATS`) are fully visible.

## [0.1.1] - 2026-06-09

### Added
- **Qualcomm (AV500 / QCA7420) LED control.** Reverse-engineered from a tpPLC
  capture: the LED lives in a 10-byte table in the PIB (`0x01` off / `0x00` on).
  We do a careful read-modify-write over the module protocol (`0xA0B0/0xA0B1`) —
  read the device's real PIB, flip only those 10 bytes, write it back, then
  **verify by read-back**. Every other byte (network key, MAC, …) is preserved.
  The frame builders were validated byte-for-byte against the capture, and the
  read path against the captured PIB.
  - *Caveat:* the write-open carries a whole-PIB checksum we can't reproduce
    offline. If a firmware validates it, the toggle is a harmless no-op (reported
    as failure via the read-back), never a corruption. Tested on real hardware.

### Changed
- **Network overview device overhauled.** The meaningless "TX Total / RX Total"
  sum sensors (which just added unrelated link rates together) and the separate
  "Adapters Total" sensor are **removed**. The overview device now exposes:
  - **Adapters Online** (with the ever-seen total as an attribute),
  - **Slowest Link** — the weakest link rate in the network, i.e. the actual
    bottleneck (with the responsible adapter as an attribute),
  - **Network Problem** — a `problem` binary sensor that turns on when a known
    adapter is offline,
  - and the **Diagnose** button (unchanged).

  *Breaking:* dashboards/automations referencing the old `*_total` / total-rate
  entities must be updated.

### Research
- **Qualcomm (AV500) LED decoded.** A tpPLC capture (QCA7420) shows LED on/off is
  a full-PIB read-modify-write via MME `0xA0B0/0xA0B1`, but only **10 PIB bytes**
  change (`0x01` = off / `0x00` = on at offsets `0x1ED5, 0x1EFD, 0x1F05, 0x1F1D,
  0x1F25, 0x1F2D, 0x1F45, 0x1F4D, 0x1F55, 0x1F6D`) with no checksum/counter churn.
  Documented in `PROTOCOL.md` §9; implementation planned for 0.2.

## [0.1.0] - 2026-06-08

First public release. Native Home Assistant integration for HomePlug AV / AV2
powerline adapters over raw Layer 2 (no IP / WiFi needed).

### Added
- **Auto-discovery** of adapters via `CC_DISCOVER_LIST` (works on every chipset).
- **Per-adapter sensors**: TX/RX PHY rate (Mbit/s) and online status.
- **Broadcom (MEDIAXTREAM) control**: LED switch, power-saving switch, and QoS
  priority select — all reverse-engineered from tpPLC captures and verified on a
  TL-PA7017 (BCM60355).
- **Network overview** entities (total TX/RX, adapters online/total) and a
  **Diagnose** button that dumps a full protocol scan to the log.
- **Qualcomm (QCA / AV500)**: discovery, online status, firmware and rates;
  Diagnose probes the correct QCA read MMEs (`VS_NW_INFO`, `VS_LNK_STATS`,
  `VS_NW_INFO_STATS`). QCA control (LED/QoS/power-saving) is intentionally not
  implemented yet — see `PROTOCOL.md` §9. Planned for 0.2.
- **Documentation**: rewritten README, full Layer-2 reference (`PROTOCOL.md`),
  banner and local preview.

### Note on versioning
- The pre-release `manifest.json` carried an inflated `4.x` version that was
  never published. Reset to **`0.1.0`** for this first real release.

The entries below were developed pre-release and are included in 0.1.0.

### Fixed
- **LED/power-saving on a non-Broadcom adapter hung for ~12 s before failing** -- on a mixed network (e.g. a Qualcomm AV500 alongside Broadcom AV1000s), the MEDIAXTREAM control sequence ran every write into its full timeout on the adapter that does not speak MEDIAXTREAM. It now bails out as soon as the first Set Parameter gets no reply, failing in ~2 s.
- **QoS could be set but not read back** -- `query_device_states()` now derives the current QoS mode by matching the priority-map (`0x0069`) CAP bytes, so the QoS select reflects the adapter's real state instead of a default.
- **Switches reported "timed out" even though the command worked** -- a control command issued while a ~24 s poll held the shared lock waited longer than the 10 s budget, so the UI showed a failure although the adapter had accepted the command. Raised the control timeout to 30 s and shortened the poll (see below).
- **Slow polls (~24 s)** -- firmware/model is now queried only once per adapter per session instead of every poll (it timed out repeatedly on adapters that don't answer), and passive `0x6046` listening was cut from 6 s to 2 s since the active `NW_STATS` query is the reliable path. This also shortens how long the shared lock is held, so switches respond faster.
- **Crash / adapters appearing to "reset" when toggling a switch during a poll** -- the poll (`discover`) and control commands shared one `HomeplugAV` instance and each opened/closed the same raw sockets. Run concurrently in different executor threads, one closed a socket while the other was mid-receive (`'NoneType' object has no attribute 'settimeout'`), failing the update and briefly making all entities unavailable. All socket-using methods are now serialized on a lock.
- **Only one adapter showed a connection speed** -- `NW_STATS` reports the PHY rate against the *peer* MAC, so in a 2-adapter setup only one device got a value. The link rate is now mirrored onto the responding adapter too, so both endpoints show a speed.
- **LED/control switching failed in Home Assistant** -- `_send_recv()` collected responses for the *full* timeout, and the 0x8912 bus is never idle (constant 0xA070 beacons), so each of the three sequential LED writes blocked for 2 s. With the retry, one toggle exceeded the coordinator's 10 s budget and the switch reported a failure. `_send_recv()` now returns immediately once the expected confirmation (`stop_on`) arrives, making LED/power-saving/state-read commands near-instant.
- **TX/RX rates always 0** -- the MEDIAXTREAM Network Stats MMTYPE was wrong (`0xA034`); corrected to **`0xA02C/0xA02D`** (the `pla-util get-network-stats` command). Station Info corrected from `0xA080` to **`0xA04C/0xA04D`**. Values verified against `serock/mediaxtream-dissector` and `serock/pla-util`.
- **Absurd PHY rates (~16900-33000 Mbps)** -- the rate is the **low 12 bits** of the 16-bit field; the top nibble is a status flag (`0x8xxx` on an AV500 link, `0x4xxx` on an AV1000<->AV1000 link). `decode_phy_rate()` now masks `0x0FFF`. Confirmed against real TL-PA7017 captures: `0x819D` -> 413 Mbps and `0x4223` -> 547 Mbps (matching tpPLC). The earlier `0x8000`-only mask left AV1000 links reading ~16900.
- **Config flow button labelled "OK"** -- the discover/confirm steps use an empty form, so Home Assistant showed a generic "OK" button that did not match the "Click Submit" text. Added an explicit per-step `submit` label ("Submit" / "Absenden").
- **LED control did nothing** -- reverse-engineered the exact tpPLC sequence from a Wireshark capture (TL-PA7017). Toggling the LED is two `Set Parameter` writes (param **`0x0095`** and **`0x003F` "LED Options"**, byte 3 bit `0x10` = enabled) followed by an **Apply (`0xA020`)**. The old build sent a single mis-framed write and no apply, so nothing happened.
- **Get Parameter responses parsed wrong** -- the confirmation format is `OctetsPerElement(1) + NumElements(2 LE) + Value` (no parameter-id echo). Fixed `parse_mx_get_param_cnf()`, which also makes firmware/model strings and LED state read-back reliable.
- **Power saving did nothing** -- reverse-engineered from a tpPLC capture (TL-PA7017). Param **`0x0029`** is a 16-bit value: low 15 bits = standby timeout (s), top bit **`0x8000` = power-saving enabled** (same flag scheme as the PHY rate). Toggling writes `0x0029` (with/without the flag, timeout preserved), clears companion param `0x0074` on disable, then commits with **Apply (`0xA020`)**. The old 4-byte write with no flag/apply did nothing. Read-back now uses the `0x8000` bit too.

### Added
- **QoS Priority now actually works (Broadcom)** -- reverse-engineered from a tpPLC capture (TL-PA7017). QoS is the priority-mapping table (param `0x0069`): the integration reads it (Get Parameter), rewrites the 8 channel-access-priority (CAP) bytes for the chosen mode (Internet/Gaming/Audio-Video/VoIP) and writes it back (Set Parameter) — a safe read-modify-write, no flashing. The previous guessed two-frame payloads were ACKed but did nothing.
- `build_mx_set_param()` helper implementing the documented Set Parameter payload layout (ParamID + OctetsPerElement + NumElements + Value).
- **State read-back** -- `query_device_states()` now reads the real LED (param `0x003F`, bit `0x10`) and power-saving state via Get Parameter (`0xA05C`) instead of always returning defaults.

## [4.2.0] -- 2026-03-31

### Added
- **QoS Priority Select** -- per-adapter traffic priority (Gaming, VoIP, Audio/Video, Internet) via MEDIAXTREAM 0xA058 two-frame sequence
- **Power Saving Switch** -- per-adapter power saving mode on/off (Broadcom only)
- **Passive Rate Monitoring** -- TX/RX rates via 0x6046 status indications (every 2--5s from adapter, no polling needed)
- **Diagnostic Button** -- full protocol scan with raw frame dump to logs, including LED/QoS/Power Saving state
- **Dynamic Discovery** -- new adapters appear automatically within one poll cycle via `register_new_device_callback()`
- **Dual Protocol Auto-Detection** -- automatically detects Broadcom (MEDIAXTREAM) vs. Qualcomm chipsets
- **German translations** (`de.json`) for all entities and config flow
- **Entity translations** via `translation_key` for all platforms (sensor, binary_sensor, switch, select, button)
- TX Total / RX Total sensors (sum of all adapter rates)
- Adapters Online / Adapters Total sensors

### Changed
- Scan interval now configurable via Options Flow (10--600s, default 120s) without restart
- Improved rate fetching: passive 0x6046 first (6s), then active fallback methods
- Entity names use `translation_key` pattern instead of hardcoded strings
- Diagnostic button now logs integration state (LED, QoS, Power Saving) before protocol scan

### Fixed
- Duplicate device entries after reinstallation (automatic cleanup of stale devices)
- Options Flow `AttributeError` on modern HA versions (read-only `config_entry` property)
- Config flow 500 error on HA < 2024.11 (`single_config_entry` removed)
- `ConfigFlowResult` import fallback for HA < 2024.4

## [4.1.0] -- 2026-03-15

### Added
- **LED Control Switch** -- per-adapter LED on/off via MEDIAXTREAM 0xA058/0xA059
- **Binary Sensor** for online status (`device_class: connectivity`) replacing old text sensor
- Firmware version and model detection per adapter (via 0xA05C GET_PARAM)
- Device info with manufacturer, model, firmware, suggested area

### Changed
- Status entity migrated from text sensor to binary sensor (automatic migration removes old entity)
- Improved discovery reliability with socket retry logic (2 retries, exponential backoff)
- Better network interface selection (prioritizes eth*/en* interfaces)

### Fixed
- Socket timeout handling on slow networks
- MAC normalization with LRU cache for performance

## [4.0.0] -- 2026-03-01

### Added
- Initial release as HACS custom integration
- **Auto-Discovery** of all Powerline adapters via HomePlug AV Layer 2 (CC_DISCOVER_LIST 0x0014/0x0015)
- **MEDIAXTREAM Discovery** for Broadcom chipsets (0xA070/0xA071)
- Per-adapter TX/RX rate sensors (Mbit/s PHY Rate)
- Per-adapter online status sensor
- Config flow with automatic adapter detection
- Raw Ethernet socket communication (AF_PACKET, Ethertype 0x88E1 + 0x8912)
- Support for TP-Link, FRITZ!Powerline, devolo, and other HomePlug AV adapters

### Requirements
- Home Assistant 2024.1.0+
- CAP_NET_RAW capability
- Ethernet connection (WiFi cannot send Layer 2 HomePlug AV frames)

[4.2.0]: https://github.com/Chance-Konstruktion/ha-tp-link-powerline/releases/tag/v4.2.0
[4.1.0]: https://github.com/Chance-Konstruktion/ha-tp-link-powerline/releases/tag/v4.1.0
[4.0.0]: https://github.com/Chance-Konstruktion/ha-tp-link-powerline/releases/tag/v4.0.0

# ============================================================================
#  levSpyBits (wikifolio: levTipsRegime) — freigegeben 29.09.2026 (Stand Backtest-Runde 16)
#  Ab 28.10.2026: im Markt 100 % 3x S&P 500, ohne Bitcoin (SPX_WEIGHT; < 1 = Rest 1x Bitcoin).
#  Single Source of Truth fuer alle Parameter und Anzeigen.
#
#  EINE Maschine, taegliche Entscheidung auf USD-1x-Schlusskursen, drei Zustaende:
#     MARKT  =  S&P 500 Total Return (^SP500TR) > SMA265   UND   US-TIPS (TIP) > SMA165
#               -> 100 % 3x-S&P 500   (optional mit 1x-Bitcoin-Anteil ueber SPX_WEIGHT)
#     IEF    =  (ab 28.10.2026) US-TIPS (TIP) < SMA165   UND   US-Treasury 20y+ (TLT) > SMA200
#               -> 100 % 3x US-Treasury 7-10y (WisdomTree 3TYL, wie in levGTAA)
#     sonst  -> 100 % Cash
#  Cooldown: nach jedem Wechsel zwischen MARKT, IEF und CASH sind die naechsten 10 Handelstage gesperrt
#  (frueheste Gegenbewegung am 11. Handelstag) — exakt wie im Backtest.
#  Zeitplan: Signal = Schlusskurs Tag d, Handel = Tag d+1.
#
#  Referenz-Backtest (alte Regel ohne IEF) mit 75 % 3x-S&P 500 / 25 % 1x-Bitcoin:
#  Backtest 1987+: CAGR 30,1 %, MaxDD -50 %, Sortino 0,93, z31 2,85, z4 3,02,
#     P(DD<-50 %) 7,7 %, P(DD<-75 %) 0 %; BTC ohne Drift 27,2 % / Sortino 0,85.
#  Realistische Erwartung eher 26-28 % (Laengenwahl nur schwach vorhersagbar).
#  KEINE ANLAGEBERATUNG.
# ============================================================================
STRAT_NAME = "levSpyBits"
STRAT_ASCII = "levSpyBits"

SPY_SMA = 265                     # ab Schluss 27.11.2026 (vorher 280), siehe unten
TIPS_SMA = 165                    # ab Schluss 27.11.2026 (vorher 220), siehe unten
TLT_SMA = 200                     # IEF-Zustand: TIPS < SMA_TIPS und TLT > SMA200
# Festlegung 29.11.2026 (unabhaengige Neuberechnung 1987-2026, ab 2001 echte TIPS, davor TIPS-Ersatz aus TNX minus
# Breakeven der Cleveland Fed; Dashboard-Repo studien/STUDIE.md, Abschnitt "Festlegung 29.11.2026"):
#  - eine Regel fuer alle Strategien: Bereichsmittel der Nachbarschaft (S&P +-20, TIPS +-20), Kennzahl = Mittel aus Sharpe
#    ab 1987 und ab 2001; Plateau = alle Bereiche innerhalb 0,01 vom besten; gewaehlt wird die Plateau-Mitte.
#  - Plateau S&P 250-275 x TIPS 140-170, Schwerpunkt 262,5 / 157 (damals auf 10er gerundet 260/160, siehe Feinraster unten).
#  - Ueber die TIPS-Linie zwei gleich gute Bereiche (140-160 und 200-220, Senke 170-190); 140-160 bei allen vier
#    Kennzahlen knapp vorn (nicht signifikant). Ueber die S&P-Linie zwei Huegel (215-230, 260-280); 260-280 besser beim
#    MaxDD und in der schwaechsten Marktphase.
#  - TLT 200 und Cooldown 10 am neuen Punkt jeweils am besten. Kuenftige Aenderungen muessen statistisch besser sein.
#  - Feinraster 30.11.2026 (2er-Schritte, S&P 200-320 x TIPS 110-240, frische Daten): Plateau S&P 240-274 x TIPS 154-172
#    (liegt ganz im Inneren des Suchbereichs), Mitte 262,2 / 163,2 (ganzzahlig 262/163, gewaehlt aber gemeinsam gerundet, s. u.; statt der auf 10er gerundeten
#    260/160; Bootstrap-Median 258/163, nur 1993+ 259/161, nur echte TIPS 261/164). Geglaettet sind 260/160 und 262/163
#    gleich gut (0,872); Einzelpunkt-Backtests schwanken um bis zu 0,06 Sharpe (Zufall einzelner Kreuzungen).
#    Overfitting-Tests: Permutationstest p = 0,005 (die Strategie hat echten Vorteil), CSCV-PBO der Punktwahl 0,23-0,56
#    (die genaue Laenge ist nicht bestimmbar) -> Plateau-Mitte, danach einfrieren.
#  - Gemeinsame Rundung auf 5er-Raster (30.11.2026): beide Linien nicht einzeln runden, sondern unter den 5er-Punkten um die
#    Mitte (S&P 255-270 x TIPS 155-170) den waehlen, der in den meisten Bootstrap-Ziehungen (300) im Plateau liegt:
#    265/165 49 % (geglaettet 0,874, hoechster Wert), 260/165 45 %, 260/160 45 %, 265/160 44 %; Streuung der Mitte +-18/+-20.
#    -> S&P 265 / TIPS 165 (Plateau-Mitte 262,2/163,2).
#  - Die Zwischenstufe 225/180 (28.11.2026) war in der Neuberechnung nicht besser als 280/220 und wird ersetzt.
COOLDOWN_DAYS = 10
# Stichtag: Entscheidungen auf Schlusskursen vor PARAM_SWITCH mit den alten Linien (so wurde gehandelt), ab dann
# 265/165 (erster Handel nach neuer Regel am 30.11.2026). Am Stichtag zeigen alte und neue Regel denselben Zustand
# (Cash, keine Sperre) -> kein Handel durch die Umstellung; alle frueheren Zustaende bleiben identisch.
PARAM_SWITCH = "2026-11-27"
OLD_SMA = (280, 220)              # (S&P, TIPS) fuer Entscheidungen bis 26.11.2026

# Anteil 3x S&P 500 im Markt; der Rest (1 - SPX_WEIGHT) waere 1x Bitcoin. 1.0 = nur S&P 500, kein Bitcoin.
SPX_WEIGHT = 1.0
MARKET_ASSETS_TEXT = ("100 % 3x S&P 500" if SPX_WEIGHT >= 1 else
                      f"{SPX_WEIGHT:.0%} 3x S&P 500 + {1 - SPX_WEIGHT:.0%} 1x Bitcoin".replace("%", " %"))

SPY_TICKER = "^SP500TR"
TIPS_TICKER = "TIP"
TLT_TICKER = "TLT"                # Signal fuer den IEF-Zustand (adjustiert, USD; wie das Anleihe-Signal in levGTAA)
BTC_TICKER = "BTC-USD"            # nur Info, kein Signal (nur geladen, wenn SPX_WEIGHT < 1)

SPY_PRODUCT = "WisdomTree S&P 500 3x Daily Leveraged (3USL)"
SPY_ISIN = "IE00B7Y34M31"
BTC_PRODUCT = "1x-Bitcoin-ETP"
IEF_PRODUCT = "WisdomTree US Treasuries 10Y 3x Daily Leveraged"
IEF_ISIN = "IE00BKT09032"
IEF_TEXT = "3x US-Treasury 7-10y (IEF)"

TRY_COUNT = 3
GRID_START = "1990-01-02"
STATUS_FILE = "letsgo_status.json"          # Dateiname bleibt (Dashboard-Kompatibilitaet)
NOTIFY_FILE = "notify_state_levspybits.json"
HISTORY_FILE = f"history_{SPY_SMA}_{TIPS_SMA}_{COOLDOWN_DAYS}_USD.txt"
INFO_FOOTER = "Hebel-ETPs: Pfad-/Emittentenrisiko. KEINE ANLAGEBERATUNG."

# Datenpruefung: Mindestanzahl Kurse je Signalreihe (Strategie braucht SMA/Momentum-Fenster + Reserve). Beginnt eine Reihe
# spaeter als beim letzten Lauf (abgeschnittene Yahoo-Antwort), wird ebenfalls nicht entschieden (Retry).
MIN_ROWS = 1000

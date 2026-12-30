"""Yahoo-Kurse über eine stabile Schnittstelle – übersteht Updates und Fehler der Python-Bibliotheken.

Hintergrund: Am 29./30.12.2026 erschienen yahooquery 3.0–3.8 mit komplett neuer API (kein `Ticker` mehr);
alle Läufe, die die neueste Version installierten, brachen ab. Diese Datei ist in allen Repos identisch
(Bots: strategies/yahoo_compat.py, Dashboard: dashboard-data/yahoo_compat.py).

  history(symbols, period=None, start=None, adj_ohlc=True, adj_timezone=None, asynchronous=False)
      -> DataFrame im Format von yahooquery 2.x: MultiIndex (symbol, date), Spalten open/high/low/close/volume,
         bei adj_ohlc=False zusätzlich adjclose, dazu dividends, falls im Zeitraum eine Ausschüttung lag.
         adj_ohlc=True: Kurse inkl. Ausschüttungen bereinigt (close = Yahoo-adjclose).
         Datum = Handelstag in der Zeitzone der Börse.
  price(symbols) -> {symbol: {"regularMarketPrice", "regularMarketTime" (UTC-Text), "marketState"}}

Wege, in dieser Reihenfolge; je Symbol gilt der erste, der plausible Kurse liefert:
  1. yfinance        Ticker.history (auto_adjust = adj_ohlc, repair aus)
  2. yahooquery      2.x: Ticker.history (bisheriger Weg) bzw. ab 3.0: Client.history – erkannt an der API
Beide lesen dieselben Yahoo-Daten; am 30.12.2026 für alle genutzten Ticker gleich (Abweichung < 3e-6) bis auf
^BSESN: yahooquery 2.x verschiebt dort seit der Diwali-Abendsitzung am 24.10.2022 jeden Kurs um einen Handelstag
(Sitzung nach 14 Uhr Ortszeit -> zwei Zeilen auf denselben Tag, danach ist die Datumsliste um eins versetzt und der
jüngste Schluss fehlt). yfinance und yahooquery 3.x liefern richtig, darum ist yfinance der erste Weg.
Für die Kursabfrage (price) ist yahooquery der erste Weg (yfinance braucht dafür eine schwere Seitenabfrage).
NOTES sammelt, wenn ein späterer Weg einspringen musste. Welche Versionen installiert werden, steht in
Strategies-dashboard/dashboard-data/yahoo_pins.txt (vom Wächter yahoo_watch.py vorher getestet).
"""
import datetime as _dt
import time

import pandas as pd

NOTES = []        # Hinweise für Status/Warnungen (ohne Wiederholungen)
USED = {}         # Symbol -> Weg, über den die letzten Kurse kamen
BACKENDS = ("yfinance", "yahooquery")
PRICE_BACKENDS = ("yahooquery", "yfinance")
KNOWN = {"^BSESN": "yahooquery 2.x verschiebt ^BSESN seit 24.10.2022 um einen Handelstag"}


def _note(msg):
    if msg not in NOTES:
        NOTES.append(msg)
        print("Yahoo:", msg)


def versions():
    from importlib.metadata import version
    out = {}
    for lib in ("yfinance", "yahooquery"):
        try:
            out[lib] = version(lib)
        except Exception:
            out[lib] = None
    return out


def _syms(symbols):
    return [symbols] if isinstance(symbols, str) else [str(s) for s in symbols]


def _plausible(df, sym):
    """Kurse vorhanden und die Schlusskurse überwiegend > 0."""
    try:
        if not isinstance(df, pd.DataFrame) or not isinstance(df.index, pd.MultiIndex) or "close" not in df:
            return False
        g = df[df.index.get_level_values("symbol") == sym]
        if g.empty:
            return False
        c = pd.to_numeric(g["close"], errors="coerce")
        return bool((c > 0).sum() >= max(1, 0.9 * len(c)))
    except Exception:
        return False


def _frame(d, adj_ohlc):
    """Tabelle mit Spalten symbol/date/... -> Format von yahooquery 2.x."""
    cols = ["open", "high", "low", "close", "volume"] + ([] if adj_ohlc else ["adjclose"])
    out = pd.DataFrame({c: pd.to_numeric(d[c], errors="coerce").values for c in cols if c in d})
    if "dividends" in d:
        dv = pd.to_numeric(d["dividends"], errors="coerce").fillna(0.0)
        if (dv > 0).any():
            out["dividends"] = dv.values
    out.index = pd.MultiIndex.from_arrays([d["symbol"].astype(str).values, list(d["date"])], names=["symbol", "date"])
    out = out[out["close"].notna()]
    return out[~out.index.duplicated(keep="last")].sort_index()


# ---------------------------------------------------------------- yfinance
def _yf_one(s, period, start, adj_ohlc):
    import yfinance as yf
    kw = dict(interval="1d", auto_adjust=bool(adj_ohlc), actions=True, repair=False)
    if start is not None:
        kw["start"] = str(start)
    else:
        kw["period"] = period or "ytd"
    h = yf.Ticker(s).history(**kw)
    if h is None or h.empty:
        return None
    h = h.rename(columns={"Open": "open", "High": "high", "Low": "low", "Close": "close", "Adj Close": "adjclose",
                          "Volume": "volume", "Dividends": "dividends"})
    h["date"] = [x.date() for x in h.index]            # Index in Börsenzeit -> Handelstag
    h["symbol"] = s
    return h.reset_index(drop=True)


def _yf(syms, period, start, adj_ohlc, adj_timezone, asynchronous):
    from concurrent.futures import ThreadPoolExecutor
    parts, errs = [], []

    def one(s):
        try:
            return s, _yf_one(s, period, start, adj_ohlc), None
        except Exception as e:
            return s, None, f"{type(e).__name__}: {str(e)[:80]}"

    with ThreadPoolExecutor(max_workers=4 if len(syms) > 1 else 1) as ex:
        for s, h, err in ex.map(one, syms):
            if h is not None:
                parts.append(h)
            else:
                errs.append(f"{s} ({err or 'leer'})")
    if not parts:
        raise RuntimeError("keine Kurse: " + ", ".join(errs)[:300])
    return _frame(pd.concat(parts, ignore_index=True), adj_ohlc)


# ---------------------------------------------------------------- yahooquery (2.x oder 3.x)
def _yq2(syms, period, start, adj_ohlc, adj_timezone, asynchronous):
    import yahooquery as yq
    kw = dict(interval="1d", adj_ohlc=adj_ohlc)
    if start is not None:
        kw["start"] = str(start)
    else:
        kw["period"] = period or "ytd"
    if adj_timezone is not None:
        kw["adj_timezone"] = adj_timezone
    h = yq.Ticker(syms if len(syms) > 1 else syms[0], asynchronous=asynchronous).history(**kw)
    if not isinstance(h, pd.DataFrame) or h.empty:
        raise RuntimeError(f"keine Kurse ({str(h)[:120]})")
    return h


def _yq3(syms, period, start, adj_ohlc, adj_timezone, asynchronous):
    import yahooquery as yq
    kw = dict(interval="1d", adjust=bool(adj_ohlc))
    if start is not None:
        kw["start"] = str(start)
    else:
        kw["period"] = period or "ytd"
    d = yq.Client().history(syms, **kw).to_pandas()
    if d is None or len(d) == 0:
        raise RuntimeError("keine Kurse")
    d = pd.DataFrame(d)
    d["date"] = pd.to_datetime(d["date"].astype(str).str[:10]).dt.date
    return _frame(d, adj_ohlc)


def _yq_kind():
    import yahooquery as yq
    if hasattr(yq, "Ticker"):
        return "yahooquery2", _yq2
    if hasattr(yq, "Client"):
        return "yahooquery3", _yq3
    raise ImportError(f"yahooquery {versions().get('yahooquery')}: weder Ticker noch Client")


def _yq(syms, period, start, adj_ohlc, adj_timezone, asynchronous):
    return _yq_kind()[1](syms, period, start, adj_ohlc, adj_timezone, asynchronous)


_HIST = {"yfinance": _yf, "yahooquery": _yq}


def _label(b):
    if b == "yahooquery":
        try:
            return _yq_kind()[0]
        except Exception:
            return b
    return b


def history(symbols, period=None, start=None, adj_ohlc=True, adj_timezone=None, asynchronous=False, backends=BACKENDS):
    """Tageskurse wie yahooquery 2.x Ticker(symbols).history(...). Fehlende Symbole versucht der nächste Weg."""
    syms = _syms(symbols)
    todo, parts, why = list(syms), [], []
    for b in backends:
        if not todo:
            break
        try:
            h = _HIST[b](todo, period, start, adj_ohlc, adj_timezone, asynchronous)
        except Exception as e:
            why.append(f"{_label(b)}: {type(e).__name__}: {str(e)[:140]}")
            continue
        got = [s for s in todo if _plausible(h, s)]
        if got:
            parts.append(h[h.index.get_level_values("symbol").isin(got)])
            for s in got:
                USED[s] = _label(b)
            if b != backends[0]:
                extra = [KNOWN[s] for s in got if s in KNOWN and USED[s] == "yahooquery2"]
                _note(f"Kurse für {', '.join(got)} über {_label(b)} geladen ({'; '.join(why) or 'erster Weg ohne Kurse'})"
                      + (f" – Achtung: {'; '.join(extra)}" if extra else ""))
        missing = [s for s in todo if s not in got]
        if missing:
            why.append(f"{_label(b)}: keine Kurse für {', '.join(missing)}")
        todo = missing
    if not parts:
        raise RuntimeError("Yahoo nicht erreichbar über " + " | ".join(why))
    return parts[0] if len(parts) == 1 else pd.concat(parts)


# ---------------------------------------------------------------- Kursabfrage (aktueller Kurs)
def _utc_text(t):
    if isinstance(t, _dt.datetime):
        if t.tzinfo is not None:
            t = t.astimezone(_dt.timezone.utc)
        return t.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(t, (int, float)):
        return _dt.datetime.fromtimestamp(t, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    return t


def _p_yq(syms):
    import yahooquery as yq
    out = {}
    if hasattr(yq, "Ticker"):
        for k in range(3):                              # 2.x: ein Abruf liefert zeitweise nur Fehlertexte
            todo = [s for s in syms if s not in out]
            if not todo:
                break
            if k:
                time.sleep(2)
            try:
                q = yq.Ticker(todo, asynchronous=len(todo) > 1).price
            except Exception:
                continue
            for s in todo:
                x = q.get(s) if isinstance(q, dict) else None
                if isinstance(x, dict) and x.get("regularMarketPrice"):
                    out[s] = {"regularMarketPrice": x.get("regularMarketPrice"),
                              "regularMarketTime": _utc_text(x.get("regularMarketTime")),
                              "marketState": x.get("marketState")}
        return out
    if hasattr(yq, "Client"):
        data = yq.Client().price(syms).data or {}
        for s, x in data.items():
            if isinstance(x, dict) and x.get("regularMarketPrice"):
                out[s] = {"regularMarketPrice": x.get("regularMarketPrice"),
                          "regularMarketTime": _utc_text(x.get("regularMarketTime")), "marketState": x.get("marketState")}
        return out
    raise ImportError("yahooquery: weder Ticker noch Client")


def _p_yf(syms):
    import yfinance as yf
    out = {}
    for s in syms:
        try:
            i = yf.Ticker(s).info or {}
        except Exception:
            continue
        if i.get("regularMarketPrice"):
            out[s] = {"regularMarketPrice": i.get("regularMarketPrice"),
                      "regularMarketTime": _utc_text(i.get("regularMarketTime")), "marketState": i.get("marketState")}
    return out


def price(symbols, backends=PRICE_BACKENDS):
    """Aktueller Kurs je Symbol (die drei Felder wie bei yahooquery 2.x Ticker(symbols).price; Zeit als UTC-Text)."""
    syms, out, why = _syms(symbols), {}, []
    for b in backends:
        todo = [s for s in syms if s not in out]
        if not todo:
            break
        try:
            got = {"yahooquery": _p_yq, "yfinance": _p_yf}[b](todo)
        except Exception as e:
            why.append(f"{b}: {type(e).__name__}")
            continue
        out.update(got)
        if got and b != backends[0]:
            _note(f"Kursabfrage für {', '.join(got)} über {b} ({'; '.join(why) or 'erster Weg ohne Kurse'})")
        if len(got) < len(todo):
            why.append(f"{b}: ohne {', '.join(s for s in todo if s not in got)}")
    return out


# ---------------------------------------------------------------- Vergleich der Wege (Selbsttest, Wächter)
def series(symbol, backend, period="2y", adj_ohlc=True):
    """Schlusskurse eines Symbols über genau einen Weg -> pd.Series (Index Handelstag)."""
    h = _HIST[backend]([symbol], period, None, adj_ohlc, None, False)
    c = pd.to_numeric(h["close"], errors="coerce")
    c.index = pd.to_datetime([str(x[1])[:10] for x in h.index])
    return c.dropna()


def compare(symbols, period="2y", adj_ohlc=True, tol=1e-5, skip_last_days=2):
    """Lädt jedes Symbol über beide Wege einzeln und vergleicht die Schlusskurse (Tage bis vor skip_last_days
    Kalendertagen). -> {symbol: {"ok": True/False/None, "detail": str}}; None = ein Weg lieferte nichts."""
    cut = pd.Timestamp(_dt.date.today() - _dt.timedelta(days=skip_last_days))
    res = {}
    for s in _syms(symbols):
        ser, errs = {}, []
        for b in BACKENDS:
            try:
                c = series(s, b, period, adj_ohlc)
                ser[_label(b)] = c[c.index <= cut]
            except Exception as e:
                errs.append(f"{_label(b)}: {type(e).__name__}")
        if len(ser) < 2:
            res[s] = {"ok": None, "detail": "nur " + (", ".join(ser) or "keiner") + (" – " + "; ".join(errs) if errs else "")}
            continue
        (na, a), (nb, b) = list(ser.items())[:2]
        both = a.index.intersection(b.index)
        only = len(a.index.symmetric_difference(b.index))
        dev = float((a[both] / b[both] - 1).abs().max()) if len(both) else float("inf")
        ok = len(both) > 0 and dev <= tol and only == 0
        det = f"{na} vs {nb}: {len(both)} gemeinsame Tage, {only} nur in einem, größte Abweichung {dev:.1e}"
        if not ok and s in KNOWN and "yahooquery2" in (na, nb):
            ok, det = None, f"bekannter Fehler: {KNOWN[s]} ({det})"
        res[s] = {"ok": ok, "detail": det}
    return res

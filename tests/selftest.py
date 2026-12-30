"""Selbsttest vor dem Merge: rechnet den Bot (main.py) wie der tägliche Lauf – ohne ntfy, Discord und Push – und prüft
den Status. Mit zweitem Ordner (Stand von main) rechnet er beide Stände auf DENSELBEN Yahoo-Kursen (jede Antwort wird
beim ersten Lauf zwischengespeichert und im zweiten wiederverwendet) und vergleicht Signal, Gewichte und Termine.

Aufruf:  python3 tests/selftest.py <Ordner neuer Stand> [<Ordner Stand main>]
  - Python-Dateien übersetzbar, Workflows gültiges YAML (falls PyYAML installiert)
  - main.py läuft ohne Fehler durch, Status-Datei neu geschrieben, Pflichtfelder da, Datum plausibel,
    Gewichte je Baustein zwischen 0 und 1, Summe höchstens 100 %
  - neuer Stand = Stand main bei Allokation, Signalwerten und Terminen (sonst Liste der Unterschiede)
Die Ordner selbst bleiben unverändert (gerechnet wird in Kopien). Ergebnis zusätzlich in $GITHUB_STEP_SUMMARY.
Exit-Code 1 bei einem Fehler oder einer Abweichung."""
import datetime as dt
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

BAD, LINES = [], []
DECISION = ("asOf", "decisionDate", "tradeDate", "since", "allocationState", "cooldown", "changedToday", "changeType",
            "pendingTrade", "pendingDecision", "nextDecision", "nextRebalance", "vtFactor", "monthlyNotifyToday",
            "needsRetry", "btcFinal", "btcFallback", "weightFree")
SECRETS = ("NTFY_TOPIC", "NTFY_SERVER", "DISCORD_WEBHOOK_URL", "PAT_PUSH", "GITHUB_TOKEN")

# Läuft im Kind-Prozess vor main.py: yahooquery.Ticker und yfinance.Ticker mit Zwischenspeicher (history und
# price/info je Ticker + Argumente). Beide Bibliotheken: der Stand main kann noch die eine, der neue schon die andere nutzen.
BOOT = r'''
import os, pickle, hashlib, runpy, sys, threading
import yahooquery as _yq
_C = os.environ["SELFTEST_CACHE"]
_L = threading.Lock()
def _cached(key, fn):
    p = os.path.join(_C, hashlib.sha1(key.encode()).hexdigest() + ".pkl")
    with _L:
        hit = os.path.exists(p)
        if hit:
            with open(p, "rb") as f:
                ok, v = pickle.load(f)
    if not hit:
        try:
            ok, v = True, fn()
        except Exception as e:
            ok, v = False, e
        with _L:
            with open(p, "wb") as f:
                pickle.dump((ok, v), f)
    if not ok:
        raise v
    return v
class Ticker:
    def __init__(self, symbols, **kw):
        self._s, self._kw, self._t = symbols, kw, None
    def _real(self):
        self._t = self._t or _yq.Ticker(self._s, **self._kw)
        return self._t
    def history(self, **kw):
        return _cached(repr(("history", self._s, sorted(self._kw.items()), sorted(kw.items()))), lambda: self._real().history(**kw))
    @property
    def price(self):
        return _cached(repr(("price", self._s, sorted(self._kw.items()))), lambda: self._real().price)
class _M:
    pass
if hasattr(_yq, "Ticker"):        # yahooquery 2.x; ab 3.x gibt es nur Client (dann ohne Zwischenspeicher, nur Rückfallweg)
    m = _M(); m.__dict__.update({k: getattr(_yq, k) for k in dir(_yq) if not k.startswith("__")}); m.Ticker = Ticker
    sys.modules["yahooquery"] = m
try:
    import yfinance as _yf
    _YfReal = _yf.Ticker
    class YfTicker:
        def __init__(self, symbol, *a, **kw):
            self._s, self._t = symbol, None
        def _real(self):
            self._t = self._t or _YfReal(self._s)
            return self._t
        def history(self, *a, **kw):
            return _cached(repr(("yf.history", self._s, a, sorted(kw.items()))), lambda: self._real().history(*a, **kw))
        @property
        def info(self):
            return _cached(repr(("yf.info", self._s)), lambda: self._real().info)
    _yf.Ticker = YfTicker
except ImportError:
    pass
sys.path.insert(0, os.getcwd())
runpy.run_path("main.py", run_name="__main__")
'''


def check(label, ok, detail=""):
    if not ok:
        BAD.append(label)
    s = f"{'OK    ' if ok else 'FEHLER'} {label}" + (f"  ({detail})" if detail else "")
    print(s)
    LINES.append(("✅ " if ok else "❌ ") + label + (f" — {detail}" if detail else ""))


def status_file(d):
    c = [p for p in glob.glob(os.path.join(d, "status_*.json")) + glob.glob(os.path.join(d, "letsgo_status.json"))]
    return c[0] if len(c) == 1 else None


def compile_all(d):
    bad = []
    for p in glob.glob(os.path.join(d, "**", "*.py"), recursive=True):
        try:
            with open(p, encoding="utf-8") as f:
                compile(f.read(), p, "exec")
        except (SyntaxError, ValueError) as e:
            bad.append(f"{os.path.relpath(p, d)}: {str(e)[:120]}")
    check("Python-Dateien übersetzbar", not bad, "; ".join(bad))
    try:
        import yaml
    except ImportError:
        return
    bad = []
    for p in glob.glob(os.path.join(d, ".github", "workflows", "*.y*ml")):
        try:
            with open(p, encoding="utf-8") as f:
                y = yaml.safe_load(f)
            if not (isinstance(y, dict) and y.get("jobs")):
                bad.append(f"{os.path.basename(p)}: keine jobs")
        except Exception as e:
            bad.append(f"{os.path.basename(p)}: {str(e)[:120]}")
    check("Workflows gültiges YAML", not bad, "; ".join(bad))


def run(src, cache, label):
    """main.py in einer Kopie von src rechnen; -> (Status, message.txt, Startzeit) oder (None, Text, Startzeit)."""
    work = tempfile.mkdtemp(prefix=f"selftest_{label}_")
    shutil.copytree(src, work, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git", "__pycache__", "message.txt", "payload.json"))
    env = {k: v for k, v in os.environ.items() if k not in SECRETS}
    env.update(SELFTEST_CACHE=cache, PYTHONDONTWRITEBYTECODE="1")
    t0 = dt.datetime.now(dt.timezone.utc)
    p = subprocess.run([sys.executable, "-c", BOOT], cwd=work, env=env, capture_output=True, text=True, timeout=1800)
    log = (p.stdout + p.stderr).strip()
    print(f"--- Lauf {label} (Exit {p.returncode}) ---\n" + "\n".join(log.splitlines()[-25:]))
    msg = open(os.path.join(work, "message.txt"), encoding="utf-8").read() if os.path.exists(os.path.join(work, "message.txt")) else ""
    sf = status_file(work)
    st = json.load(open(sf, encoding="utf-8")) if sf else None
    return st, msg, t0, p.returncode, log


def validate(st, msg, t0, code, log, label):
    check(f"{label}: main.py ohne Absturz", code == 0 and not msg.startswith("Error"),
          (msg or log).strip().splitlines()[-1][:200] if (code or msg.startswith("Error")) and (msg or log).strip() else "")
    if st is None:
        check(f"{label}: Status-Datei vorhanden", False, "keine eindeutige status_*.json / letsgo_status.json")
        return False
    upd = dt.datetime.fromisoformat(str(st.get("updated", "1970-01-01T00:00:00+00:00")))
    check(f"{label}: Status in diesem Lauf neu geschrieben", upd >= t0 - dt.timedelta(seconds=5), str(st.get("updated")))
    err_at = st.get("lastErrorAt")
    check(f"{label}: kein Fehler im Status", not (err_at and dt.datetime.fromisoformat(err_at) >= t0 - dt.timedelta(seconds=5)),
          str(st.get("lastError", ""))[:200])
    miss = [k for k in ("asOf", "allocation", "signals", "needsRetry", "table", "timeline") if k not in st]
    check(f"{label}: Pflichtfelder", not miss, "fehlen: " + ", ".join(miss) if miss else "")
    try:
        a = dt.date.fromisoformat(str(st.get("asOf"))[:10])
        today = dt.date.today()
        check(f"{label}: Datenstand {a} plausibel", today - dt.timedelta(days=10) <= a <= today, "")
    except ValueError:
        check(f"{label}: Datenstand lesbar", False, str(st.get("asOf")))
    al = st.get("allocation") or []
    ws = [x.get("weight") for x in al]
    okw = all(isinstance(w, (int, float)) and -1e-9 <= w <= 1 + 1e-9 for w in ws) and all(x.get("asset") for x in al)
    tot = sum(w for w in ws if isinstance(w, (int, float)))
    check(f"{label}: Gewichte gültig, Summe {tot * 100:.1f} %", bool(al) and okw and tot <= 1 + 1e-6,
          ", ".join(f"{x.get('asset')} {x.get('weight')}" for x in al))
    if st.get("needsRetry"):
        print(f"Hinweis {label}: needsRetry = true (Kurse noch nicht frisch) – Vergleich trotzdem auf denselben Kursen")
    return True


def leaves(x, path=""):
    """Zahlen und Wahrheitswerte eines verschachtelten Objekts als {Pfad: Wert} (Texte zählen nicht als Signal)."""
    out = {}
    if isinstance(x, dict):
        for k, v in x.items():
            out.update(leaves(v, f"{path}.{k}" if path else str(k)))
    elif isinstance(x, list):
        for i, v in enumerate(x):
            out.update(leaves(v, f"{path}[{i}]"))
    elif isinstance(x, (int, float)) and not isinstance(x, bool):
        out[path] = float(x)
    elif isinstance(x, bool) or x is None:
        out[path] = x
    return out


def compare(new, old):
    diffs = []
    alloc = lambda s: {x.get("asset"): round(float(x.get("weight") or 0), 6) for x in s.get("allocation") or []}
    an, ao = alloc(new), alloc(old)
    if an != ao:
        diffs.append(f"Allokation: main {ao} → neu {an}")
    for k in DECISION:
        if k in new or k in old:
            if new.get(k) != old.get(k) and not (isinstance(new.get(k), float) and isinstance(old.get(k), float)
                                                  and abs(new[k] - old[k]) <= 1e-6):
                diffs.append(f"{k}: main {old.get(k)!r} → neu {new.get(k)!r}")
    ln = {**leaves(new.get("signals", {}), "signals"), **leaves(new.get("vola", {}), "vola")}
    lo = {**leaves(old.get("signals", {}), "signals"), **leaves(old.get("vola", {}), "vola")}
    for k in sorted(set(ln) | set(lo)):
        a, b = ln.get(k, "fehlt"), lo.get(k, "fehlt")
        if isinstance(a, float) and isinstance(b, float):
            if abs(a - b) > 1e-6 * max(1.0, abs(b)):
                diffs.append(f"{k}: main {b} → neu {a}")
        elif a != b:
            diffs.append(f"{k}: main {b!r} → neu {a!r}")
    check("Neuer Stand = Stand main (gleiche Kurse): Signal, Gewichte, Termine", not diffs,
          (f"{len(diffs)} Unterschiede: " + "; ".join(diffs[:12]) + (" …" if len(diffs) > 12 else "")) if diffs else "")


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    new_dir = os.path.abspath(sys.argv[1])
    old_dir = os.path.abspath(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2] else None
    cache = tempfile.mkdtemp(prefix="selftest_cache_")
    compile_all(new_dir)
    st, msg, t0, code, log = run(new_dir, cache, "neu")
    ok = validate(st, msg, t0, code, log, "Neuer Stand")
    if old_dir and ok:
        so, mo, t1, co, lo = run(old_dir, cache, "main")
        if so is not None and co == 0 and not mo.startswith("Error"):
            compare(st, so)
        else:
            print("Hinweis: Stand main lief nicht sauber durch – kein Vergleich möglich")
            LINES.append("⚠️ Stand main lief nicht sauber durch – kein Vergleich")
    if st and not BAD:
        LINES.append("Allokation: " + ", ".join(f"{x.get('asset')} {float(x.get('weight') or 0) * 100:.1f} %" for x in st.get("allocation") or [])
                     + f" · Datenstand {st.get('asOf')}")
    res = "alles in Ordnung" if not BAD else f"{len(BAD)} Fehler"
    print(f"\nSelbsttest: {res}")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(f"### Selbsttest: {res}\n\n" + "\n".join(f"- {s}" for s in LINES) + "\n")
    sys.exit(1 if BAD else 0)


if __name__ == "__main__":
    main()

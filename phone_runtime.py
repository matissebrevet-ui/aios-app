"""AI OS sur iPhone : le même code Python que sur les PC, exécuté dans l'app (Pyodide).

Le dossier /app contient le code publié par le PC, /data une copie de OneDrive\\AIOS-Donnees.
call(method, path, body) répond comme le serveur du PC (hub.py + suivi PEA) et dit quelle « opération »
envoyer au PC pour qu'il refasse exactement la même chose.
"""
import io
import json
import os
import sys
import threading
import time
import types
import urllib.parse
import urllib.request

os.environ["AIOS_DATA"] = "/data"
os.environ["SUIVI_PEA_DATA"] = "/data/SuiviPEA"
os.environ.setdefault("HOME", "/home/pyodide")
for _m in ("yfinance", "webview", "pyaudiowpatch", "anthropic", "faster_whisper", "sounddevice"):
    sys.modules.setdefault(_m, types.ModuleType(_m))
sys.path[:0] = ["/app", "/app/pea_app"]
threading.Thread.start = lambda self: None          # pas de fils d'exécution dans le navigateur
threading.Timer.start = lambda self: None

BLOCK = {"cours": {"start", "pause", "resume_rec", "stop", "key", "resume", "retranscribe", "folder"},
         "brain": {"folder", "inbox"}, "pea": {"macro_now", "macro_key"}, "clips": {"folder", "lot"}}
LOCAL_ONLY = {"brain": {"search", "clear", "graph"}}
PEA_BASE = "http://127.0.0.1:8765"
_PEA = {}


# ---------- suivi PEA local (mêmes fonctions que le moteur du PC) ----------
def pea():
    if "S" not in _PEA:
        import pandas as pd
        import suivi_pea as S
        try:
            m = json.loads(open("/data/_pea_memoire.json", encoding="utf-8").read())
        except (OSError, ValueError):
            m = {}
        S.QUOTES.update(m.get("quotes") or {})
        S.META.update(m.get("meta") or {})
        S.MKT.update(m.get("mkt") or {})
        S.CAL.update(m.get("cal") or {})
        S.RANK["time"] = m.get("rankTime")
        for pid, v in (m.get("strats") or {}).items():
            if pid in S.STRATS:
                S.STRATS[pid].update(v)
        for sym, h in (m.get("hist") or {}).items():
            try:
                cols = {c: h[c] for c in ("Open", "High", "Low", "Close", "Volume") if c in h}
                S.HIST[sym] = pd.DataFrame(cols, index=pd.to_datetime(h["d"]), dtype="float64")
            except Exception:
                pass
        S.HIST_META["full"] = m.get("histFull")
        S.activate()
        _PEA["S"] = S
    return _PEA["S"]


def _ts(x):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(x)).timestamp()
    except ValueError:
        return 0.0


def apply_cours(js):
    """Cours relevés par le robot GitHub (branche « cours ») : remplacent ceux du dernier PC s'ils sont plus récents."""
    import pandas as pd
    S = pea()
    d = json.loads(js) if isinstance(js, str) else js
    got = {s: q for s, q in (d.get("quotes") or {}).items()
           if q.get("price") and _ts(q.get("time")) > _ts((S.QUOTES.get(s) or {}).get("time"))}
    if not got:
        return 0
    rec = {}
    for sym, h in (d.get("hist") or {}).items():
        try:
            cols = {c: h[c] for c in ("Open", "High", "Low", "Close", "Volume") if c in h}
            df = pd.DataFrame(cols, index=pd.to_datetime(h["d"]), dtype="float64").dropna(how="all")
            if len(df) and sym in S.HIST:
                rec[sym] = df
        except Exception:
            pass
    with S.LOCK:
        if rec:
            merged = S.engine.merge(S.HIST, rec)
            S.HIST.clear()
            S.HIST.update(merged)
        for s, q in got.items():
            S.QUOTES[s] = {"price": q["price"], "prev_close": q.get("prev_close"), "time": q["time"]}
        b = got.get(S.engine.BENCH)
        if b:
            S.META["bench"], S.META["bench_prev"] = b["price"], b.get("prev_close")
        for p in S.STATE["positions"]:
            q = got.get(S.sym_of(p)) if S.is_open(p) else None
            if q:
                p["cur"], p["curDate"] = q["price"], str(q["time"])[:10]
                p["peak"] = max(p.get("peak") or p["entry"], q["price"])
                p["lo"] = min(p.get("lo") or p["entry"], q["price"])
        S.META["updated"] = max(got.values(), key=lambda q: _ts(q["time"]))["time"]
        S.save_state()
    return len(got)


def pea_call(method, path, body):
    S = pea()
    if method == "GET" and path == "/api/state":
        return 200, json.loads(S.payload())
    if method == "GET" and path == "/api/journal":
        return 200, {"stats": S.JRN.analyze(), "events": S.JRN.events(40), "bilan": S.JRN.bilan()}
    if method == "GET" and path == "/api/search":
        q = (body or {}).get("q", "").lower()
        out = [{"sym": s, "name": n, "exch": "Paris" if s.endswith(".PA") else "", "type": "EQUITY",
                "eu": S.listed_in_europe(s)} for s, n, *_ in S.UNIVERSE
               if len(q) >= 2 and (q in n.lower() or q in s.lower())][:8]
        return 200, out
    if method == "POST" and path == "/api/action":
        try:
            S.apply_action(body)
        except S.Refus as e:
            return 400, {"error": str(e)}
        except (ValueError, KeyError, TypeError, AttributeError):
            return 400, {"error": "requete invalide"}
        return 200, json.loads(S.payload())
    return 404, {}


class _Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


_urlopen = urllib.request.urlopen


def _fake_urlopen(req, *a, **kw):
    """L'adaptateur « Suivi PEA » interroge le moteur sur 127.0.0.1:8765 : ici, c'est le moteur local."""
    url = req.full_url if isinstance(req, urllib.request.Request) else str(req)
    if url.startswith(PEA_BASE):
        u = urllib.parse.urlparse(url)
        method = req.get_method() if isinstance(req, urllib.request.Request) else "GET"
        body = json.loads(req.data or b"{}") if isinstance(req, urllib.request.Request) and req.data else None
        code, out = pea_call(method, u.path, body)
        if code != 200:
            raise OSError(f"moteur local : {code}")
        return _Resp(json.dumps(out).encode("utf-8"))
    return _urlopen(req, *a, **kw)


urllib.request.urlopen = _fake_urlopen

import hub  # noqa: E402

hub.ADAPTERS = hub.load_adapters()


def tiles():
    return sorted((hub.run_one(m) for m in hub.ADAPTERS.values()), key=lambda t: t["order"])


# ---------- opérations à rejouer sur le PC ----------
def _task_ids():
    import tasks as T
    return {x["id"] for x in T.load()}


def adapter_action(aid, body):
    mod = hub.ADAPTERS.get(aid)
    if not mod or not hasattr(mod, "action"):
        return 404, {"ok": False, "msg": "inconnu"}, None
    a = body.get("action")
    if a in BLOCK.get(aid, ()):
        return 200, {"ok": False, "msg": "Disponible sur le PC"}, None
    if aid == "cours" and a == "import_audio" and not hasattr(sys.modules["lecture"], "import_folder"):
        return 200, {"ok": False, "msg": "Mets d'abord AI OS à jour sur un PC"}, None
    before = _task_ids() if aid == "taches" and a == "add" else None
    try:
        res = mod.action(body) or "ok"
    except Exception as e:
        return 400, {"ok": False, "msg": str(e)}, None
    res = res if isinstance(res, dict) else {"msg": res}
    op = None if a in LOCAL_ONLY.get(aid, ()) else dict(body)
    if before is not None:   # même identifiant et même échéance sur le PC
        import tasks as T
        new = [x for x in T.load() if x["id"] not in before]
        if new:
            it = new[-1]
            op = {"action": "add", "task": it["text"], "due": it["due"], "prio": it["prio"], "id": it["id"]}
    if aid == "taches" and a == "toggle" and getattr(mod, "SETS_DONE", False):   # l'état voulu, pas une bascule
        import tasks as T
        it = next((x for x in T.load() if x["id"] == body.get("arg")), None)
        op = {"action": "set", "arg": it["id"], "done": it["done"]} if it else op
    if aid == "brain" and a in ("capture", "new", "from_course"):   # la note exacte, pas sa recréation
        import brain as B
        key = res.get("key") or res.get("open")
        try:
            op = {"action": "save", "key": key, "text": B.path_of(key).read_text(encoding="utf-8")}
        except Exception:
            pass
    return 200, {"ok": True, **res}, op


def call(method, url, body_json=None, replay=False):
    """-> JSON {"status", "body", "op"} ; op = ce que le PC doit refaire (ou null)."""
    body = json.loads(body_json) if body_json else {}
    u = urllib.parse.urlparse(url)
    path, q = u.path, urllib.parse.parse_qs(u.query)
    code, out, op = 404, {}, None
    try:
        if path == "/api/tiles":
            code, out = 200, {"tiles": tiles(), "time": time.time()}
        elif path.startswith("/api/page/"):
            mod = hub.ADAPTERS.get(path.rsplit("/", 1)[1])
            code, out = 200, (mod.page() if mod and hasattr(mod, "page") else {})
            if path.endswith("/pea") and isinstance(out, dict):
                out["url"] = "pea.html"
        elif path.startswith("/api/view/"):
            mod = hub.ADAPTERS.get(path.rsplit("/", 1)[1])
            v = mod.view(q.get("k", [""])[0])
            v["canResume"] = False
            code, out = 200, v
        elif path == "/api/level":
            code, out = 200, {"on": False, "level": 0, "peak": 0, "db": None}
        elif path.startswith("/api/action/") and method == "POST":
            code, out, op = adapter_action(path.rsplit("/", 1)[1], body)
            op = op and {"path": path, "body": op}
        elif path.startswith("/pea/api/"):
            p = path[4:]
            if method == "POST" and p == "/api/action":   # date, cours et suggestion figés : le PC refait pareil
                body = pea().pin_action(body)
            code, out = pea_call(method, p, {"q": q.get("q", [""])[0]} if p == "/api/search" else body)
            if method == "POST" and code == 200:
                op = {"path": "/pea/api/action", "body": body}
        elif method == "POST":
            code, out = 200, {"ok": False, "msg": "Disponible sur le PC"}
    except Exception as e:
        import traceback
        traceback.print_exc()
        code, out = 500, {"ok": False, "msg": f"Erreur : {e}", "error": str(e)}
    return json.dumps(_clean({"status": code, "body": out, "op": None if replay else op}), ensure_ascii=False,
                      default=lambda o: o.item() if hasattr(o, "item") else str(o))


def _clean(o):
    """NaN / infini -> null (sinon le JSON est illisible pour la page)."""
    if isinstance(o, float):
        return o if o == o and o not in (float("inf"), float("-inf")) else None
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean(v) for v in o]
    if hasattr(o, "item"):
        try:
            return _clean(o.item())
        except Exception:
            return str(o)
    return o

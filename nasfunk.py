"""NAS-funksjonene (papirkurv, TV/DLNA, torrent-automatikk, søk, logg, last ned fra lenke, delelenker, diskhelse,
plass, leggetid, oppdateringer, vekk PC). Kontrollsenter snakker med «ks-nas» på NAS-en over SSH (nasctl) og holder
verktøyet oppdatert selv (filene ligger i nas/ i programmet)."""
import hashlib
import json
import os
import shlex
import time

import nasctl

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = {"ks-nas": "/usr/local/sbin/ks-nas", "ks-del-server": "/usr/local/sbin/ks-del-server"}
_OK = {"t": 0}
SUMMARY = {}          # til Android-widgeten: oppdateres av bakgrunnssjekkene (torrent hvert 5. min, NAS hvert 30.)


def _local(name):
    return os.path.join(HERE, "nas", name)


_ENSURE = __import__("threading").Lock()


def ensure():
    """Legg inn / oppdater ks-nas på NAS-en hvis den mangler eller er gammel (sjekkes høyst hvert 10. min)."""
    if time.time() - _OK["t"] < 600:
        return
    with _ENSURE:                                      # bare én oppdaterer om gangen
        if time.time() - _OK["t"] < 600:
            return
        _ensure()


def _ensure():
    want = {n: hashlib.sha256(open(_local(n), "rb").read()).hexdigest() for n in TOOLS}
    r = nasctl._run("sha256sum " + " ".join(TOOLS.values()) + " 2>/dev/null", timeout=30)
    have = {os.path.basename(ln.split()[1]): ln.split()[0] for ln in r.stdout.splitlines() if len(ln.split()) == 2}
    new_server = False
    for name, dest in TOOLS.items():
        if have.get(name) != want[name]:
            data = open(_local(name), encoding="utf-8").read()
            rr = nasctl._run_root(f"cat > {dest}.ny && chmod 755 {dest}.ny && mv {dest}.ny {dest}", stdin_data=data,
                                  timeout=60)
            if rr.returncode != 0:
                raise RuntimeError("kunne ikke oppdatere ks-nas på NAS-en: " + (rr.stderr or rr.stdout).strip()[-200:])
            new_server = new_server or name == "ks-del-server"
    if new_server:
        nasctl._run_root("systemctl restart ks-del 2>/dev/null || true", timeout=30)
    if have.get("ks-nas") != want["ks-nas"] and not have.get("ks-nas"):
        run("apply", timeout=900)                       # første gang: slå på funksjonene
    _OK["t"] = time.time()


def run(*args, timeout=120):
    r = nasctl._run_root("/usr/local/sbin/ks-nas " + " ".join(shlex.quote(str(a)) for a in args), timeout=timeout)
    txt = (r.stdout or "").strip().splitlines()
    try:
        d = json.loads(txt[-1]) if txt else None
    except ValueError:
        d = None
    if isinstance(d, dict) and d.get("feil"):
        raise RuntimeError(d["feil"])
    if d is None:
        raise RuntimeError((r.stderr or r.stdout or "ingen svar fra NAS-en").strip()[-300:])
    return d


def call(*args, timeout=120):
    ensure()
    return run(*args, timeout=timeout)


# ------------------------------------------------------------------ det appen bruker
_BARE_FILE = os.path.expanduser("~/.config/systemmonitor/nas-bare.json")


def remember_bare(on, torrent=None):
    """Husk «Bare deling» (og «Behold torrent») her, så bakgrunnssjekker og faner vet det uten å spørre NAS-en."""
    if torrent is None:
        torrent = _bare_state().get("torrent", False)
    try:
        os.makedirs(os.path.dirname(_BARE_FILE), exist_ok=True)
        with open(_BARE_FILE, "w", encoding="utf-8") as f:
            json.dump({"bare": bool(on), "torrent": bool(torrent), "t": time.time()}, f)
    except OSError:
        pass
    for fn in list(_BARE_LISTENERS):
        try:
            fn(bool(on))
        except Exception:  # noqa: BLE001
            pass


def _bare_state():
    try:
        with open(_BARE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def torrent_on():
    """Torrent kjører på NAS-en: alltid, unntatt i «Bare deling» uten «Behold torrent»."""
    s = _bare_state()
    return not s.get("bare") or bool(s.get("torrent"))


_BARE_LISTENERS = []


def bare_cached():
    return bool(_bare_state().get("bare"))


def status():
    st = call("status", timeout=60)
    if isinstance(st, dict) and isinstance(st.get("conf"), dict):
        b, tor = bool(st["conf"].get("bare_deling")), bool(st["conf"].get("bare_torrent"))
        s = _bare_state()
        if b != bool(s.get("bare")) or tor != bool(s.get("torrent")):
            remember_bare(b, tor)
    return st


def settings(**kw):
    """Endre innstillinger på NAS-en (f.eks. papirkurv=True, dlna=False, skilpadde_fra="18:00")."""
    r = call("set", json.dumps(kw, ensure_ascii=False), timeout=900)
    if "bare_deling" in kw or "bare_torrent" in kw:
        s = _bare_state()
        remember_bare(kw.get("bare_deling", s.get("bare", False)), kw.get("bare_torrent", s.get("torrent", False)))
    return r


def finn(q):
    return call("finn", q, timeout=60)["treff"]


def logg(n=150):
    return call("logg", n, timeout=60)["hendelser"]


def papirkurv():
    return call("papirkurv", timeout=120)


def papirkurv_tom():
    call("papirkurv-tøm", timeout=600)
    return "Papirkurven er tømt ✓"


def gjenopprett(deling, sti):
    return call("gjenopprett", deling, sti, timeout=120).get("msg", "Gjenopprettet ✓")


def hent(url, mappe=None):
    call("hent", url, *([mappe] if mappe else []), timeout=60)
    return "NAS-en laster ned fila ✓ – følg med under «Last ned fra lenke»"


def hent_liste():
    return call("hent-liste", timeout=60)["jobber"]


def hent_stopp(jid):
    call("hent-stopp", jid, timeout=30)
    return "Stoppet"


def vekk(mac):
    call("vekk", mac, timeout=30)
    return "Vekket – PC-en starter om et minutt ✓"


def del_url(token):
    host = nasctl.cfg().get("host") or "192.168.1.3"
    try:
        import lanupdate
        if not lanupdate.on_lan():
            host = lanupdate.ts_nas_ip() or host
    except Exception:  # noqa: BLE001
        pass
    return f"http://{host}:8088/d/{token}"


def del_lag(deling, sti, timer=24):
    """Delelenke til en fil (deling «Felles», sti «Filmer/x.mkv»). Virker hjemme og gjennom Tailscale."""
    d = call("del-lag", deling, sti, timer, timeout=30)
    return {"url": del_url(d["token"]), "utloper": d["utloper"], "token": d["token"]}


def del_liste():
    return [{**x, "url": del_url(x["token"])} for x in call("del-liste", timeout=30)["lenker"]]


def del_slett(token):
    call("del-slett", token, timeout=30)
    return "Lenken virker ikke lenger ✓"


def smart():
    return call("smart", timeout=90)


def smart_test():
    call("smart-test", timeout=30)
    return "Lang disktest startet – tar noen timer, NAS-en kan brukes som vanlig"


def plass(ny=False):
    if ny:
        nasctl._run_root("systemctl start --no-block ks-nas-natt.service", timeout=30)
        return {"t": None, "starter": True}
    return call("plass-les", timeout=60)


def sorter(tid):
    r = call("sorter", tid, timeout=120)
    return ("Flyttet til " + r["til"].split("/Felles/", 1)[-1]) if r.get("flyttet") else ("Ikke flyttet: " + r.get("grunn", ""))


def varsler():
    return call("varsler", timeout=30)["varsler"]


def pcs():
    """Kjente PC-er (navn, IP, MAC) – til «Vekk PC» og leggetid."""
    try:
        import homepcs
        return [{"name": p.get("name"), "ips": p.get("ips") or [], "mac": p.get("mac")}
                for p in (homepcs.fetch() or []) if p.get("name")]
    except Exception:  # noqa: BLE001
        return []

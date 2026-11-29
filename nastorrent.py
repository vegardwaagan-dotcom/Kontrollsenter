"""Torrent på NAS-en (Transmission på Debian 12) – styres over SSH, samme nøkkel som NAS-styringen.

Transmission krever passord for RPC. Passordet i /etc/transmission-daemon/settings.json lagres kryptert (og fila
kan bare leses av tjenesten), så Kontrollsenter setter et eget passord én gang (`setup()`, krever sudo) og husker det
i ~/.config/kontrollsenter/transmission.json på NAS-en (bare lesbar for NAS-brukeren). Samme bruker/passord gjelder
nettsiden http://nas.local:9091.

Alt sendes som JSON på stdin til et lite Python-skript på NAS-en – også .torrent-filer (base64).
"""
import base64
import json
import os
import shlex

import nasctl

STATES = ("Stoppet", "I kø for kontroll", "Kontrollerer", "I kø", "Laster ned", "I kø for deling", "Deler")
OPS = ("start", "stop", "start-now", "verify", "reannounce", "remove", "remove-data",
       "queue-top", "queue-up", "queue-down", "queue-bottom")
SESSION_KEYS = {
    "speed-limit-down": int, "speed-limit-down-enabled": bool, "speed-limit-up": int, "speed-limit-up-enabled": bool,
    "alt-speed-enabled": bool, "alt-speed-down": int, "alt-speed-up": int,
    "seedRatioLimit": float, "seedRatioLimited": bool, "idle-seeding-limit": int, "idle-seeding-limit-enabled": bool,
    "download-queue-size": int, "download-queue-enabled": bool, "start-added-torrents": bool, "download-dir": str,
}
MAX_TORRENT_FILE = 10 * 1024 * 1024

_RPC_PY = r'''import json, os, sys, urllib.error, urllib.request, base64
req = json.load(sys.stdin)
cred, settings = {}, {}
try:
    with open(os.path.expanduser("~/.config/kontrollsenter/transmission.json")) as f: cred = json.load(f)
except (OSError, ValueError): pass
try:
    with open("/etc/transmission-daemon/settings.json") as f: settings = json.load(f)
except (OSError, ValueError): pass
port = int(cred.get("port") or settings.get("rpc-port") or 9091)
path = cred.get("url") or settings.get("rpc-url") or "/transmission/"
url = "http://127.0.0.1:%d%srpc" % (port, path if path.endswith("/") else path + "/")
user = cred.get("user") or settings.get("rpc-username") or ""
pw = cred.get("password")
if pw is None:
    pw = settings.get("rpc-password", "")
    if pw.startswith("{"): pw = ""
headers = {"Content-Type": "application/json"}
if user:
    headers["Authorization"] = "Basic " + base64.b64encode((user + ":" + pw).encode()).decode()
def fail(code, text):
    print(json.dumps({"error": code, "text": text})); sys.exit(3)
def rpc(method, args=None):
    data = json.dumps({"method": method, "arguments": args or {}}).encode()
    for _ in range(2):
        r = urllib.request.Request(url, data=data, headers=headers)
        try:
            resp = urllib.request.urlopen(r, timeout=20); break
        except urllib.error.HTTPError as e:
            if e.code == 409:
                headers["X-Transmission-Session-Id"] = e.headers.get("X-Transmission-Session-Id", ""); continue
            if e.code == 401: fail("AUTH", "Transmission godtok ikke passordet")
            fail("HTTP", "Transmission svarte HTTP %s" % e.code)
        except (urllib.error.URLError, OSError) as e:
            fail("DOWN", "Transmission svarer ikke (%s)" % e)
    else:
        fail("HTTP", "Transmission ga ingen økt")
    res = json.load(resp)
    if res.get("result") != "success": fail("RPC", res.get("result", "ukjent feil"))
    return res.get("arguments", {})
def shares():
    out, name = {}, None
    try:
        for line in open("/etc/samba/smb.conf", encoding="utf-8", errors="replace"):
            s = line.strip()
            if s.startswith("[") and s.endswith("]"):
                name = s[1:-1] if s.lower() not in ("[global]", "[printers]", "[print$]", "[homes]") else None
            elif name and s.lower().startswith("path") and "=" in s:
                out[name] = s.split("=", 1)[1].strip().rstrip("/")
    except OSError: pass
    return out
a = req.get("a")
ids = req.get("ids")
sel = {"ids": ids} if ids else {}
if a == "list":
    t = rpc("torrent-get", {"fields": ["id", "hashString", "name", "status", "percentDone", "rateDownload",
        "rateUpload", "totalSize", "sizeWhenDone", "leftUntilDone", "eta", "error", "errorString", "uploadRatio",
        "uploadedEver", "downloadedEver", "peersConnected", "peersSendingToUs", "peersGettingFromUs", "addedDate",
        "doneDate", "downloadDir", "queuePosition", "isFinished", "metadataPercentComplete", "trackerStats"]})
    s = rpc("session-get")
    st = rpc("session-stats")
    free = None
    try: free = rpc("free-space", {"path": s.get("download-dir", "/")}).get("size-bytes")
    except SystemExit: raise
    except Exception: pass
    sh = shares()
    dirs = set([s.get("download-dir", "")])
    for root in sh.values():
        if not os.path.isdir(root) or root.startswith("/srv/ks-compat"): continue
        dirs.add(root)
        try:
            for e in os.scandir(root):
                if e.is_dir(follow_symlinks=False) and not e.name.startswith((".", "lost+found")):
                    dirs.add(e.path)
                    try:
                        for e2 in os.scandir(e.path):
                            if e2.is_dir(follow_symlinks=False) and not e2.name.startswith("."): dirs.add(e2.path)
                    except OSError: pass
        except OSError: pass
    keys = ["download-dir", "speed-limit-down", "speed-limit-down-enabled", "speed-limit-up", "speed-limit-up-enabled",
            "alt-speed-enabled", "alt-speed-down", "alt-speed-up", "seedRatioLimit", "seedRatioLimited",
            "idle-seeding-limit", "idle-seeding-limit-enabled", "download-queue-size", "download-queue-enabled",
            "start-added-torrents", "version", "rpc-version"]
    print(json.dumps({"torrents": t.get("torrents", []), "session": {k: s.get(k) for k in keys},
        "stats": {"down": st.get("downloadSpeed", 0), "up": st.get("uploadSpeed", 0),
                  "active": st.get("activeTorrentCount", 0), "paused": st.get("pausedTorrentCount", 0)},
        "free": free, "shares": sh, "web_port": port,
        "destinations": sorted((d for d in dirs if d and os.path.isdir(d)), key=str.lower)[:300]}))
elif a == "add":
    args = {"paused": bool(req.get("paused"))}
    if req.get("metainfo"): args["metainfo"] = req["metainfo"]
    else: args["filename"] = req["filename"]
    if req.get("dir"): args["download-dir"] = req["dir"]
    r = rpc("torrent-add", args)
    item = r.get("torrent-added") or r.get("torrent-duplicate") or {}
    print(json.dumps({"name": item.get("name", ""), "duplicate": "torrent-duplicate" in r}))
elif a == "act":
    op = req["op"]
    if op in ("remove", "remove-data"):
        if not ids: fail("ARG", "velg en torrent")
        rpc("torrent-remove", {"ids": ids, "delete-local-data": op == "remove-data"})
    elif op.startswith("queue-"): rpc("queue-move-" + op[6:], {"ids": ids or []})
    else: rpc("torrent-" + op, sel)
    print(json.dumps({"ok": True}))
elif a == "move":
    rpc("torrent-set-location", {"ids": ids, "location": req["dir"], "move": True})
    print(json.dumps({"ok": True}))
elif a == "files":
    t = rpc("torrent-get", {"ids": ids, "fields": ["id", "name", "files", "fileStats"]}).get("torrents", [])
    if not t: fail("ARG", "torrenten finnes ikke lenger")
    t = t[0]
    print(json.dumps({"name": t["name"], "files": [{"i": i, "name": f["name"], "size": f["length"],
        "done": f["bytesCompleted"], "wanted": fs["wanted"], "priority": fs["priority"]}
        for i, (f, fs) in enumerate(zip(t["files"], t["fileStats"]))]}))
elif a == "files-set":
    args = {"ids": ids}
    for k in ("files-wanted", "files-unwanted", "priority-high", "priority-normal", "priority-low"):
        if req.get(k): args[k] = req[k]
    rpc("torrent-set", args)
    print(json.dumps({"ok": True}))
elif a == "session-set":
    rpc("session-set", req["set"])
    print(json.dumps({"ok": True}))
elif a == "web":
    print(json.dumps({"user": user, "password": pw, "port": port, "has_cred": bool(cred)}))
else:
    fail("ARG", "ukjent handling")
'''

_SETUP_PY = r'''import json, os, pwd, secrets, subprocess, sys, time
user = sys.argv[1]
S = "/etc/transmission-daemon/settings.json"
subprocess.run(["systemctl", "stop", "transmission-daemon"], check=True)
time.sleep(1)
with open(S) as f: d = json.load(f)
pw = secrets.token_urlsafe(12)
d["rpc-enabled"] = True
d["rpc-authentication-required"] = True
d["rpc-username"] = d.get("rpc-username") or "vegard"
d["rpc-password"] = pw                     # Transmission krypterer det selv ved oppstart
hosts = [h for h in str(d.get("rpc-host-whitelist", "")).split(",") if h.strip()]
for h in ("nas.local", "nas"):
    if h not in hosts: hosts.append(h)
d["rpc-host-whitelist"] = ",".join(hosts)
st = os.stat(S)
tmp = S + ".ks"
with open(tmp, "w") as f: json.dump(d, f, indent=4)
os.chown(tmp, st.st_uid, st.st_gid); os.chmod(tmp, 0o600)
os.replace(tmp, S)
subprocess.run(["systemctl", "start", "transmission-daemon"], check=True)
p = pwd.getpwnam(user)
cd = os.path.join(p.pw_dir, ".config", "kontrollsenter")
os.makedirs(cd, exist_ok=True)
for x in (os.path.dirname(cd), cd): os.chown(x, p.pw_uid, p.pw_gid)
os.chmod(cd, 0o700)
cf = os.path.join(cd, "transmission.json")
with open(cf, "w") as f:
    json.dump({"user": d["rpc-username"], "password": pw, "port": d.get("rpc-port", 9091),
               "url": d.get("rpc-url", "/transmission/")}, f)
os.chown(cf, p.pw_uid, p.pw_gid); os.chmod(cf, 0o600)
time.sleep(2)
print("ok")
'''


class TorrentError(RuntimeError):
    def __init__(self, code, text):
        super().__init__(text)
        self.code = code


def _call(req, timeout=45):
    r = nasctl._run("python3 -c " + shlex.quote(_RPC_PY), stdin=json.dumps(req), timeout=timeout)
    out = (r.stdout or "").strip()
    try:
        d = json.loads(out.splitlines()[-1]) if out else None
    except ValueError:
        d = None
    if isinstance(d, dict) and d.get("error"):
        raise TorrentError(d["error"], d.get("text") or d["error"])
    if r.returncode != 0 or d is None:
        msg = (r.stderr or r.stdout or "").strip()
        raise TorrentError("ERR", msg[-400:] or "ingen svar fra NAS-en")
    return d


def setup(sudo_password=None):
    """Gi Kontrollsenter (og nettsiden) et nytt, kjent Transmission-passord. Krever sudo på NAS-en."""
    user = nasctl._valid_user(nasctl._require_cfg()["user"])
    r = nasctl._run_root("python3 -c " + shlex.quote(_SETUP_PY) + " " + shlex.quote(user),
                         password=sudo_password, timeout=60)
    if r.returncode != 0 or "ok" not in (r.stdout or ""):
        raise RuntimeError((r.stderr or r.stdout).strip()[-400:] or "klarte ikke sette opp Transmission")
    return "Torrent er koblet til ✓ (nytt passord for Transmission-nettsiden – se «Nettsiden»)"


_REPAIRED = {"done": False}


def _with_repair(req, timeout=45):
    """Kall Transmission; ved feil passord settes et nytt én gang automatisk (dersom sudo går uten passord)."""
    try:
        return _call(req, timeout)
    except TorrentError as e:
        if e.code != "AUTH" or _REPAIRED["done"]:
            raise
        _REPAIRED["done"] = True
        try:
            setup()
        except nasctl.SudoPasswordRequired:
            raise TorrentError("AUTH", "Transmission krever passord – trykk «Koble til på nytt»") from None
        return _call(req, timeout)


# ------------------------------------------------------------------ det appen bruker
def listing():
    d = _with_repair({"a": "list"}, 60)
    for t in d.get("torrents", []):
        s = t.get("status")
        t["state"] = ("Feil" if t.get("error") else STATES[s] if isinstance(s, int) and 0 <= s < len(STATES)
                      else "Ukjent")
        t["done"] = bool(t.get("percentDone", 0) >= 1 or t.get("isFinished"))
        t["nas"] = to_share(t.get("downloadDir", ""), d.get("shares") or {})
        ts = t.pop("trackerStats", None) or []
        t["seeds"] = max([x.get("seederCount", -1) for x in ts] or [-1])
        t["leechers"] = max([x.get("leecherCount", -1) for x in ts] or [-1])
        res = [x.get("lastAnnounceResult") or "" for x in ts if x.get("hasAnnounced")]
        t["tracker"] = ("svarer" if any(r == "Success" for r in res) else (res[0][:80] if res else "")) if ts else "ingen trackere"
        if (not t["done"] and t.get("status") == 4 and not t.get("peersConnected") and t["seeds"] <= 0
                and t["tracker"] != "svarer"):
            t["hint"] = "Ingen kilder: trackerne svarer ikke og ingen deler den nå. Prøv «Spør trackerne på nytt» senere."
        elif (not t["done"] and t.get("status") == 4 and not t.get("peersConnected") and t["seeds"] > 0
              and not t.get("rateDownload")):
            t["hint"] = (f"Trackeren oppgir {t['seeds']} kilder, men ingen svarer ennå. Det kan ta noen minutter – "
                         "eller kildene er ikke på nett nå.")
    return d


def to_share(path, shares):
    """/srv/…/Felles/Nedlastninger -> ("Felles", "Nedlastninger") for NAS-disken, ellers None."""
    path = (path or "").rstrip("/")
    best = None
    for name, root in shares.items():
        if root.startswith("/srv/ks-compat"):
            continue
        if path == root or path.startswith(root + "/"):
            if best is None or len(root) > len(best[1]):
                best = (name, root)
    if not best:
        return None
    return [best[0], path[len(best[1]):].strip("/")]


def _ids(ids):
    if ids in (None, "", "all"):
        return None
    if not isinstance(ids, (list, tuple)):
        ids = [ids]
    out = []
    for i in ids:
        i = int(i)
        if not 1 <= i <= 2 ** 31 - 1:
            raise ValueError("ugyldig torrent-ID")
        out.append(i)
    return out or None


def _dir(path):
    path = str(path or "").strip()
    if not path.startswith("/") or ".." in path.split("/") or any(c in path for c in "\x00\r\n") or len(path) > 1024:
        raise ValueError("velg en mappe på NAS-en")
    return path


def add(uri=None, data=None, folder=None, paused=False):
    """Legg til magnetlenke/URL (uri) eller innholdet i en .torrent-fil (data, bytes)."""
    req = {"a": "add", "paused": bool(paused)}
    if data is not None:
        if not data or len(data) > MAX_TORRENT_FILE or not data.startswith(b"d"):
            raise ValueError("dette er ikke en .torrent-fil")
        req["metainfo"] = base64.b64encode(data).decode()
    else:
        uri = str(uri or "").strip()
        if len(uri) > 4096 or not uri.lower().startswith(("magnet:?", "http://", "https://")):
            raise ValueError("lim inn en magnetlenke eller en http/https-lenke til en .torrent-fil")
        req["filename"] = uri
    if folder:
        req["dir"] = _dir(folder)
    r = _with_repair(req, 90)
    return ("Finnes allerede: " if r.get("duplicate") else "Lagt til: ") + (r.get("name") or "torrent")


def add_file(path, folder=None, paused=False):
    if os.path.getsize(path) > MAX_TORRENT_FILE:
        raise ValueError("fila er for stor til å være en .torrent-fil")
    with open(path, "rb") as f:
        return add(data=f.read(), folder=folder, paused=paused)


def act(op, ids=None):
    if op not in OPS:
        raise ValueError("ukjent torrent-handling")
    ids = _ids(ids)
    if op in ("remove", "remove-data") and not ids:
        raise ValueError("velg en torrent")
    _with_repair({"a": "act", "op": op, "ids": ids})
    n = len(ids) if ids else 0
    return {"start": "Startet ✓" if n else "Alle er startet ✓", "stop": "Satt på pause ✓" if n else "Alle er satt på pause ✓",
            "start-now": "Startet med en gang (forbi køen) ✓", "verify": "Kontrollerer de nedlastede filene …",
            "reannounce": "Spør trackerne etter flere kilder …", "remove": "Fjernet fra listen – filene er beholdt ✓",
            "remove-data": "Fjernet, og de nedlastede filene er slettet ✓", "queue-top": "Først i køen ✓",
            "queue-up": "Flyttet opp i køen ✓", "queue-down": "Flyttet ned i køen ✓",
            "queue-bottom": "Sist i køen ✓"}[op]


def move(ids, folder):
    ids = _ids(ids)
    if not ids:
        raise ValueError("velg en torrent")
    _with_repair({"a": "move", "ids": ids, "dir": _dir(folder)}, 600)
    return "Filene flyttes til " + folder + " ✓"


def files(tid):
    return _with_repair({"a": "files", "ids": _ids(tid)})


def set_files(tid, wanted=(), unwanted=(), high=(), normal=(), low=()):
    def ints(v):
        return [int(x) for x in v if 0 <= int(x) < 100000]
    _with_repair({"a": "files-set", "ids": _ids(tid), "files-wanted": ints(wanted), "files-unwanted": ints(unwanted),
                  "priority-high": ints(high), "priority-normal": ints(normal), "priority-low": ints(low)})
    return "Filvalget er lagret ✓"


def set_session(**kw):
    out = {}
    for k, v in kw.items():
        k = k.replace("_", "-") if k not in SESSION_KEYS else k
        if k not in SESSION_KEYS:
            raise ValueError("ukjent innstilling: " + k)
        typ = SESSION_KEYS[k]
        if typ is bool:
            out[k] = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "ja", "on")
        elif typ is str:
            out[k] = _dir(v)
        else:
            val = typ(v)
            if val < 0 or val > 10 ** 7:
                raise ValueError("ugyldig verdi for " + k)
            out[k] = val
    if not out:
        return "Ingenting å lagre"
    _with_repair({"a": "session-set", "set": out})
    if list(out) == ["alt-speed-enabled"]:
        return "🐢 Skilpaddefart er på" if out["alt-speed-enabled"] else "Full fart igjen ✓"
    if list(out) == ["download-dir"]:
        return "Nye torrenter lagres i " + out["download-dir"] + " ✓"
    return "Torrent-innstillingene er lagret ✓"


def web_info():
    """Adresse, bruker og passord for Transmission-nettsiden (bare til den som har NAS-styring)."""
    d = _call({"a": "web"})
    host = nasctl.cfg().get("host") or "nas.local"
    return {"url": f"http://{host}:{d.get('port', 9091)}/", "user": d.get("user", ""), "password": d.get("password", ""),
            "known": bool(d.get("has_cred"))}


def finished_names(listing_result, seen):
    """Navn på torrenter som er blitt ferdige siden sist (seen = sett med hashString). Oppdaterer seen."""
    new = []
    for t in listing_result.get("torrents", []):
        h = t.get("hashString")
        if h and t.get("done") and h not in seen:
            seen.add(h)
            new.append(t.get("name", ""))
    return new

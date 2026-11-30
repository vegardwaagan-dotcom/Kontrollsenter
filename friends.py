"""PC-er utenfor hjemmet: se hva vennene dine spiller, og temperaturer, CPU, minne og alt om PC-en deres.

Slik virker det (ingen skytjeneste – PC-ene snakker direkte sammen over Tailscale):
  * Begge har Kontrollsenter og Tailscale. Dere deler maskinene med hverandre i Tailscale («Share» på maskinen,
    eller samme tailnet), så PC-ene når hverandre.
  * Du slår på «Del med venner» og sender invitasjonen din (en lenke med adresse og en hemmelig vennekode).
  * Vennen limer den inn under «Legg til venn» – og ser PC-en din. Gjør det samme andre veien.

Vennekoden gir BARE lesetilgang til det du har valgt å dele (spill, temperaturer, maskinvare). Den kan ikke styre
noe, og du kan lage en ny kode når som helst (da mister alle gamle invitasjoner tilgang).
"""
import json
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/venner.json")
PORT = 27100
_CACHE = {}
_LOCK = threading.Lock()


def cfg():
    try:
        with open(CFG) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    c.setdefault("share", False)
    c.setdefault("show", {"game": True, "temps": True, "hw": True})
    c.setdefault("friends", [])
    if not c.get("key"):
        c["key"] = secrets.token_urlsafe(18)
        save_cfg(c)
    return c


def save_cfg(c):
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    tmp = CFG + ".tmp"
    with open(tmp, "w") as f:
        json.dump(c, f, indent=1, ensure_ascii=False)
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, CFG)


def set_share(on=None, show=None, new_key=False):
    c = cfg()
    if on is not None:
        c["share"] = bool(on)
    if show:
        c["show"].update({k: bool(v) for k, v in show.items() if k in ("game", "temps", "hw")})
    if new_key:
        c["key"] = secrets.token_urlsafe(18)
    save_cfg(c)
    if c["share"]:
        try:                                       # vennene må kunne nå PC-en
            import remote
            if remote.INSTANCE and not remote.INSTANCE.httpd:
                remote.INSTANCE.start()
        except Exception:  # noqa: BLE001
            pass
    return c


def check_key(k):
    c = cfg()
    return bool(c["share"]) and bool(k) and secrets.compare_digest(str(k), c["key"])


# --------------------------------------------------------------------------
# Adressen min (Tailscale) og invitasjonen
# --------------------------------------------------------------------------
def tailscale_self():
    exe = "tailscale"
    if IS_WIN:
        p = os.path.expandvars(r"%ProgramFiles%\Tailscale\tailscale.exe")
        exe = p if os.path.exists(p) else exe
    try:
        out = subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=8,
                             **({"creationflags": 0x08000000} if IS_WIN else {})).stdout
        d = json.loads(out)
        s = d.get("Self") or {}
        ips = [ip for ip in s.get("TailscaleIPs") or [] if "." in ip]
        return {"dns": (s.get("DNSName") or "").rstrip("."), "ip": ips[0] if ips else None,
                "running": d.get("BackendState") == "Running"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"dns": None, "ip": None, "running": False}


def my_name():
    try:
        import savegames
        return savegames.pc_name()
    except Exception:  # noqa: BLE001
        return socket.gethostname()


def _lan_ips():
    try:
        import remote
        return [ip for ip in remote.local_ips() if ip.startswith(("192.168.", "10.", "172."))][:2]
    except Exception:  # noqa: BLE001
        return []


def invite():
    """«ks-venn://adresse:port/kode?alt=…&navn=…» – sendes til vennen. alt = hjemmenettet (virker uten Tailscale
    hjemme, og når dere er på hvert deres Tailscale-nett)."""
    t = tailscale_self()
    addr = t["ip"] or t["dns"]                      # IP-en virker også på vennens eget Tailscale-nett (delt maskin)
    lan = _lan_ips()
    if not addr and not lan:
        return None
    alt = [a for a in ([t["dns"]] if t["dns"] and t["ip"] else []) + lan if a and a != addr]
    addr = addr or lan[0]
    return (f"ks-venn://{addr}:{PORT}/{cfg()['key']}?" + (f"alt={','.join(alt)}&" if alt else "") +
            f"navn={urllib.parse.quote(my_name())}")


def parse_invite(text):
    m = re.search(r"ks-venn://([\w.\-]+):(\d+)/([\w\-]+)(\?\S*)?", (text or "").strip())
    if not m:
        raise ValueError("ugyldig invitasjon – den skal starte med ks-venn://")
    q = urllib.parse.parse_qs((m.group(4) or "?")[1:])
    alt = [a for a in (q.get("alt") or [""])[0].split(",") if re.fullmatch(r"[\w.\-]+", a)]
    f = {"addr": m.group(1), "port": int(m.group(2)), "key": m.group(3),
         "name": (q.get("navn") or [m.group(1).split(".")[0]])[0][:40]}
    if alt:
        f["alt"] = alt[:4]
    return f


_GOOD = {}                                          # venn -> adressen som virket sist


def addrs(f):
    """Adressene vi kan prøve for en venn: den som virket sist, hjemmenettet (hvis vennen også er en PC i huset
    eller har gitt oss LAN-adresser), så Tailscale."""
    out = []
    good = _GOOD.get(f.get("key"))
    if good:
        out.append(good)
    try:
        import homepcs
        n = (f.get("name") or "").lower()
        host = (f.get("addr") or "").split(".")[0].lower()
        for p in homepcs.fetch() or []:
            if (p.get("name") or "").lower() in (n, host):
                out += p.get("ips") or []
    except Exception:  # noqa: BLE001
        pass
    lan = [a for a in f.get("alt") or [] if a.startswith(("192.168.", "10.", "172."))]
    rest = [f.get("addr")] + [a for a in f.get("alt") or [] if a not in out and a not in lan]
    out += sorted((a for a in rest if a), key=lambda a: (not re.fullmatch(r"[\d.]+", a), a))   # IP-er før navn
    # vennens hjemme-IP til slutt: mange hjem bruker 192.168.1.x, så den kan peke på en helt annen enhet her
    mine = [x.rsplit(".", 1)[0] for x in _lan_ips()]
    out += [a for a in lan if a.rsplit(".", 1)[0] in mine]
    seen = []
    for a in out:
        if a and a not in seen:
            seen.append(a)
    return seen


def good(f, addr):
    _GOOD[f.get("key")] = addr


def add_friend(text, name=None):
    f = parse_invite(text)
    if name:
        f["name"] = name.strip()[:40]
    c = cfg()
    c["friends"] = [x for x in c["friends"] if not (x["addr"] == f["addr"] and x["port"] == f["port"])] + [f]
    save_cfg(c)
    return f


def remove_friend(addr):
    c = cfg()
    c["friends"] = [x for x in c["friends"] if x["addr"] != addr]
    save_cfg(c)


# --------------------------------------------------------------------------
# Det jeg deler (svar på /api/friend)
# --------------------------------------------------------------------------
def snapshot(win, full=False):
    c = cfg()
    show = {"game": True, "temps": True, "hw": True} if full else c["show"]
    import machine
    out = {"name": my_name(), "time": time.time(), "version": None, "hw": machine.hw_id(), "os": machine.os_name()}
    try:
        import applog
        out["version"] = applog.RUNNING
    except Exception:  # noqa: BLE001
        pass
    bg = getattr(win, "bg", None)
    if full:                                               # hva Kontrollsenter selv bruker (PC-er hjemme)
        try:
            import perf
            u = perf.usage()
            if u.get("t"):
                out["app"] = {k: u[k] for k in ("cpu", "rss", "read", "write", "threads")}
            out["eco"] = perf.eco()
        except Exception:  # noqa: BLE001
            pass
    if show.get("game"):
        out["game"] = getattr(bg, "game_name", None) if bg else None
        try:
            import remote
            out["fps"] = remote._live_fps(win)
        except Exception:  # noqa: BLE001
            pass
        try:
            import today
            s = today.summary()
            out["play_s"] = s["play_s"]
            out["top_game"] = s["top"]
        except Exception:  # noqa: BLE001
            pass
        try:
            ses = getattr(getattr(bg, "auto", None), "session", None)
            if ses is not None and getattr(ses, "start", None):
                out["session_min"] = int((time.time() - ses.start) / 60)
        except Exception:  # noqa: BLE001
            pass
    if show.get("temps"):
        nv = win.nvidia.data if getattr(win, "nvidia", None) and win.nvidia.available else None
        out["cpu_t"] = getattr(win, "_cpu_t", None)
        out["cpu_l"] = round(getattr(win, "_cpu_load", 0) or 0)
        out["gpu_t"] = (nv or {}).get("temp")
        out["gpu_l"] = (nv or {}).get("util")
        out["gpu_w"] = (nv or {}).get("power")
        out["watts"] = round(((getattr(win, "_power", {}) or {}).get("total")) or 0) or None
        try:
            from sensors import meminfo
            m = meminfo()
            out["ram_used"] = round((m.get("MemTotal", 0) - m.get("MemAvailable", 0)) / 1024 ** 3, 1)   # byte → GB
            out["ram_total"] = round(m.get("MemTotal", 0) / 1024 ** 3, 1)
        except Exception:  # noqa: BLE001
            pass
        if nv:
            out["vram_used"] = nv.get("mem_used")
            out["vram_total"] = nv.get("mem_total")
        try:
            from sensors import uptime_seconds
            out["uptime"] = int(uptime_seconds())
        except Exception:  # noqa: BLE001
            pass
    if show.get("hw"):
        try:
            import homepcs
            out["model"] = homepcs._model()
            out["os"] = homepcs._distro()
        except Exception:  # noqa: BLE001
            pass
        out.update(_hw())
    return out


_HW = {"t": 0, "d": {}}


def _hw():
    """Maskinvaren (mellomlagret i 10 min – system_info kjører tregere kommandoer)."""
    if time.time() - _HW["t"] < 600:
        return _HW["d"]
    d = {}
    if sys.platform == "win32":
        try:
            import wintools
            rows = wintools.system_info()
            one = {}
            for k, v in rows:
                one.setdefault(k, []).append(v)
            gpus = [re.sub(r"\s*\([\d.]+\)$", "", g) for g in one.get("Grafikk", [])
                    if not re.search(r"Basic Display|Virtual|Parsec|Remote", g)]
            d = {"cpu": re.sub(r"\s*\(\d+ tråder\)|\(R\)|\(TM\)|\s*CPU @.*", "", (one.get("Prosessor") or [""])[0]).strip(),
                 "gpu": " + ".join(gpus), "ram": (one.get("Minne") or [""])[0],
                 "board": (one.get("Hovedkort") or [""])[0].replace("ASUSTeK COMPUTER INC. ", "ASUS "),
                 "disks": " · ".join(one.get("Disk", [])[:4])}
            m = re.search(r"NVIDIA.*\((\d+)\.(\d+)\.(\d+)\.(\d+)\)", " ".join(one.get("Grafikk", [])))
            if m:                                          # 32.0.15.8278 → NVIDIA 582.78
                n = (m.group(3) + m.group(4))[-5:]
                d["driver"] = f"NVIDIA {n[:3]}.{n[3:]}"
            d = {k: v for k, v in d.items() if v and v.strip()}
        except Exception:  # noqa: BLE001
            pass
        _HW.update(t=time.time(), d=d)
        return d
    try:
        import tools
        info = dict(tools.system_info())
        for k_in, k_out in (("CPU", "cpu"), ("Grafikk", "gpu"), ("Minne", "ram"), ("Hovedkort", "board"),
                            ("Disker", "disks"), ("Grafikkdrivere", "driver"), ("Kjerne", "kernel")):
            if info.get(k_in):
                d[k_out] = info[k_in]
        if d.get("gpu"):                                   # «NVIDIA Corporation GB203 [GeForce RTX 5070 Ti] […]» → kort
            names = re.findall(r"\[((?:GeForce|Radeon|Arc|Quadro|RTX|Iris|UHD)[^\]]*)\]", d["gpu"])
            if names:
                d["gpu"] = " + ".join(names)
        if d.get("cpu"):
            d["cpu"] = re.sub(r"\s*\d+-Core Processor|\s*·\s*\d+ tråder", "", d["cpu"]).replace("(R)", "").replace("(TM)", "")
        if d.get("board"):
            d["board"] = d["board"].replace("ASUSTeK COMPUTER INC. ", "ASUS ").split(" · BIOS")[0]
    except Exception:  # noqa: BLE001
        pass
    _HW.update(t=time.time(), d=d)
    return d


# --------------------------------------------------------------------------
# Vennenes PC-er (henter /api/friend fra hver venn)
# --------------------------------------------------------------------------
_PEERS = {"t": 0, "v": None}


def ts_peers():
    """Tailscale-IP-ene til maskinene jeg når (egne og delt med meg). None hvis Tailscale ikke svarer."""
    if time.time() - _PEERS["t"] < 60:
        return _PEERS["v"]
    exe = "tailscale"
    if IS_WIN:
        p = os.path.expandvars(r"%ProgramFiles%\Tailscale\tailscale.exe")
        exe = p if os.path.exists(p) else exe
    try:
        d = json.loads(subprocess.run([exe, "status", "--json"], capture_output=True, text=True, timeout=8,
                                      **({"creationflags": 0x08000000} if IS_WIN else {})).stdout)
        v = {ip for p in (d.get("Peer") or {}).values() for ip in p.get("TailscaleIPs") or []}
    except (OSError, ValueError, subprocess.SubprocessError):
        v = None
    _PEERS.update(t=time.time(), v=v)
    return v


def _resolves(host, timeout=2.0):
    if re.fullmatch(r"[\d.]+", host or ""):
        return True
    res = []
    t = threading.Thread(target=lambda: res.append(_try_resolve(host)), daemon=True)
    t.start()
    t.join(timeout)
    return bool(res and res[0])


def _try_resolve(host):
    try:
        socket.getaddrinfo(host, None)
        return True
    except OSError:
        return False


def fetch_one(f, timeout=5):
    try:
        d, err = None, None
        for a in addrs(f)[:4]:
            if not _resolves(a):
                err = RuntimeError("svarer ikke")
                continue
            url = f"http://{a}:{f.get('port', PORT)}/api/friend?k={urllib.parse.quote(f['key'])}"
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Kontrollsenter"}),
                                            timeout=timeout if a == addrs(f)[0] else 3) as r:
                    d = json.load(r)
                good(f, a)
                break
            except urllib.error.HTTPError as e:            # svarte, men sa nei (feil kode / deling av)
                err = e
                if a.startswith(("192.168.", "10.", "172.")) and a != f.get("addr"):
                    continue                              # kan være en annen enhet på mitt eget hjemmenett
                break
            except Exception as e:  # noqa: BLE001
                err = e
        if d is None:
            ts = [a for a in [f.get("addr")] + (f.get("alt") or []) if a and a.startswith("100.")]
            peers = ts_peers()
            if ts and peers is not None and not any(a in peers for a in ts):
                raise RuntimeError("ikke delt med deg i Tailscale – dere må dele maskinene med hverandre (Machines › "
                                   "⋯ › Share)")
            raise err or RuntimeError("svarer ikke")
        d["online"] = True
        d["_seen"] = time.time()
    except Exception as e:  # noqa: BLE001
        old = _CACHE.get(f["addr"]) or {}
        if old.get("online") and time.time() - (old.get("_seen") or 0) < 90:
            return old                                    # kort utfall (f.eks. PC-en er travel i et spill) – vis som før
        d = {**{k: v for k, v in old.items() if k in ("model", "os", "cpu", "gpu", "ram", "board", "name")},
             "online": False, "error": "svarer ikke" if "timed out" in str(e) or "refused" in str(e) or
             "Errno" in str(e) else str(e)[:160], "_seen": old.get("_seen")}
    d["friend"] = f["name"]
    d["addr"] = f["addr"]
    with _LOCK:
        _CACHE[f["addr"]] = d
    return d


def fetch_all():
    fs = cfg()["friends"]
    out = [None] * len(fs)

    def one(i, f):
        out[i] = fetch_one(f)
    th = [threading.Thread(target=one, args=(i, f), daemon=True) for i, f in enumerate(fs)]
    for t in th:
        t.start()
    end = time.time() + 12
    for t in th:
        t.join(max(0.1, end - time.time()))
    for i, f in enumerate(fs):                            # svarte ikke i tide: vis det vi vet – aldri fjern vennen
        if out[i] is None:
            old = dict(_CACHE.get(f["addr"]) or {})
            out[i] = {**old, "friend": f["name"], "addr": f["addr"],
                      "online": bool(old.get("online") and time.time() - (old.get("_seen") or 0) < 90),
                      "error": old.get("error") or "henter …"}
    return out


def state():
    c = cfg()
    t = tailscale_self()
    return {"share": c["share"], "show": c["show"], "invite": invite() if c["share"] else None,
            "tailscale": t, "friends": fetch_all()}

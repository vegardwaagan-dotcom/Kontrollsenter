"""Filmer og serier på NAS-en: plakater og handling (Wikipedia), undertekster (OpenSubtitles), avspilling i VLC og
«fortsett der du slapp» på tvers av PC-ene (posisjonene ligger på NAS-en i kontrollpanel/Fortsett.json)."""
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

import nasfunk

IS_WIN = sys.platform == "win32"
CACHE = os.path.expanduser("~/.cache/systemmonitor/media")
POS_FILE = "Fortsett.json"
_MEDIA = {"t": 0, "v": None}
_PLAYING = {}


def media(fresh=False):
    """Filmer og serier (Felles/Filmer og Felles/Serier) med plakat, handling og hvor langt du har kommet."""
    if fresh or not _MEDIA["v"] or time.time() - _MEDIA["t"] > 600:
        _MEDIA.update(v=nasfunk.call("media", timeout=120)["media"], t=time.time())
    pos = positions()
    out = []
    for m in _MEDIA["v"]:
        last = max((dict(pos[f"Felles/{f}"], fil=f) for f in m["filer"] if f"Felles/{f}" in pos),
                   key=lambda p: p.get("t", 0), default=None)
        out.append({**m, "fortsett": last})
    return out


def poster(mappe):
    """Lokal kopi av plakaten (hentes én gang)."""
    import nasfiles
    os.makedirs(CACHE, exist_ok=True)
    dest = os.path.join(CACHE, mappe.replace("/", "_") + ".jpg")
    if not os.path.exists(dest):
        nasfiles.fetch("Felles", f"{mappe}/poster.jpg", dest)
    return dest


# ------------------------------------------------------------------ posisjoner (på NAS-en, delt mellom PC-ene)
def positions():
    import lanupdate
    tmp = tempfile.mktemp(prefix="ks-fortsett-")
    try:
        lanupdate._smb(f'get "{POS_FILE}" "{tmp}"', 30)
        with open(tmp, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:  # noqa: BLE001
        return {}
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _save_position(key, pos, length, title):
    import lanupdate
    d = positions()
    if length and pos > length * 0.94:                  # sett ferdig – glem posisjonen
        d.pop(key, None)
    elif pos > 30:
        d[key] = {"pos": round(pos), "len": round(length or 0), "t": time.time(), "tittel": title,
                  "pc": socket.gethostname().split(".")[0]}
    else:
        return
    d = dict(sorted(d.items(), key=lambda kv: -kv[1].get("t", 0))[:200])
    fd, tmp = tempfile.mkstemp(prefix="ks-fortsett-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    try:
        lanupdate._smb(f'put "{tmp}" "{POS_FILE}"', 30)
    finally:
        os.unlink(tmp)


def continue_list():
    return sorted(({"fil": k.split("/", 1)[1], **v} for k, v in positions().items()), key=lambda x: -x["t"])[:20]


# ------------------------------------------------------------------ avspilling
def play_url(fil):
    """Fast lenke til fila (Felles/<fil>) – virker hjemme og gjennom Tailscale."""
    tok = nasfunk.call("del-fast", "Felles", fil, timeout=30)["token"]
    return nasfunk.del_url(tok)


def _vlc():
    if IS_WIN:
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
            p = os.path.join(base, "VideoLAN", "VLC", "vlc.exe")
            if base and os.path.exists(p):
                return [p]
        return None
    if shutil.which("vlc"):
        return [shutil.which("vlc")]
    if shutil.which("flatpak"):
        r = subprocess.run(["flatpak", "info", "org.videolan.VLC"], capture_output=True, timeout=10)
        if r.returncode == 0:
            return ["flatpak", "run", "--filesystem=" + CACHE + ":ro", "org.videolan.VLC"]
    return None


def _subs(fil):
    """Hent undertekst (norsk, ellers engelsk) til lokal fil hvis den finnes ved siden av videoen."""
    import nasfiles
    base = os.path.splitext(fil)[0]
    os.makedirs(CACHE, exist_ok=True)
    for lang in ("no", "nb", "en"):
        dest = os.path.join(CACHE, "sub-" + secrets.token_hex(4) + f".{lang}.srt")
        try:
            nasfiles.fetch("Felles", f"{base}.{lang}.srt", dest)
            return dest
        except Exception:  # noqa: BLE001
            continue
    return None


def play(fil, title=None, start=None):
    """Spill av Felles/<fil> i VLC fra der du slapp (eller start). Lagrer posisjonen på NAS-en underveis."""
    vlc = _vlc()
    if not vlc:
        raise RuntimeError("VLC er ikke installert – installer VLC (Programmer-fanen) for å spille av og fortsette")
    key = f"Felles/{fil}"
    if start is None:
        start = (positions().get(key) or {}).get("pos", 0)
    url = play_url(fil)
    port = _free_port()
    pw = secrets.token_hex(8)
    args = vlc + [url, "--extraintf=http", "--http-host=127.0.0.1", f"--http-port={port}", f"--http-password={pw}",
                  "--play-and-exit", f"--meta-title={title or os.path.basename(fil)}"]
    if start:
        args.append(f"--start-time={int(start)}")
    sub = _subs(fil)
    if sub:
        args.append(f"--sub-file={sub}")
    kw = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}
    p = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kw)
    _PLAYING[key] = p

    def watch():
        last = (start or 0, 0)
        auth = "Basic " + __import__("base64").b64encode(f":{pw}".encode()).decode()
        n = 0
        while p.poll() is None:
            time.sleep(5)
            try:
                r = urllib.request.urlopen(urllib.request.Request(
                    f"http://127.0.0.1:{port}/requests/status.json", headers={"Authorization": auth}), timeout=3)
                st = json.load(r)
                if st.get("length", 0) > 0 and st.get("time", 0) > 0:
                    last = (st["time"], st["length"])
                    n += 1
                    if n % 12 == 0:                       # hvert minutt: lagre underveis (krasj/strømbrudd)
                        _save_position(key, *last, title)
            except Exception:  # noqa: BLE001
                pass
        _PLAYING.pop(key, None)
        try:
            _save_position(key, *last, title)
        except Exception:  # noqa: BLE001
            pass
        if sub:
            try:
                os.unlink(sub)
            except OSError:
                pass
    threading.Thread(target=watch, daemon=True, name="vlc-fortsett").start()
    return (f"Spiller «{title or os.path.basename(fil)}»" + (f" fra {int(start // 60)} min" if start else "")
            + (" med undertekst" if sub else ""))


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


# ------------------------------------------------------------------ undertekster (API-nøkkel)
def subtitle_status():
    return nasfunk.call("undertekst-status", timeout=30)


def set_subtitle_key(api_key, bruker="", passord=""):
    api_key = str(api_key or "").strip()
    if api_key and not (16 <= len(api_key) <= 80 and api_key.isalnum()):
        raise ValueError("det ser ikke ut som en OpenSubtitles API-nøkkel")
    nasfunk.call("undertekst-nøkkel", json.dumps({"api_key": api_key, "bruker": bruker.strip(), "passord": passord}),
                 timeout=30)
    return "Undertekster: nøkkelen er lagret på NAS-en ✓ – henter nye undertekster hver natt" if api_key else \
        "Nøkkelen er fjernet"


def fetch_now():
    def work():
        try:
            nasfunk.call("plakater", 40, timeout=900)
            nasfunk.call("undertekster", 5, timeout=900)
        except Exception:  # noqa: BLE001
            pass
        _MEDIA["t"] = 0
    threading.Thread(target=work, daemon=True).start()
    return "Henter plakater og undertekster i bakgrunnen – oppdater om et par minutter"

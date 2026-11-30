"""Sky-backup fra NAS-en: valgte mapper sendes kryptert til Google Drive, Dropbox eller OneDrive hver natt (rclone).

Innloggingen skjer én gang i nettleseren på denne PC-en («rclone authorize»); tilgangen sendes til NAS-en, som gjør
resten selv – PC-en trenger ikke stå på. Krypteringspassordet lages av Kontrollsenter og vises én gang – ta vare på det.
"""
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile

import nasctl
import nasfunk

IS_WIN = sys.platform == "win32"
LOCAL = os.path.expanduser("~/.local/share/kontrollsenter/rclone")
PROVIDERS = {"drive": "Google Drive", "dropbox": "Dropbox", "onedrive": "OneDrive"}
_AUTH = {}


def _local_rclone():
    exe = shutil.which("rclone")
    if exe:
        return exe
    p = os.path.join(LOCAL, "rclone.exe" if IS_WIN else "rclone")
    if os.path.exists(p):
        return p
    arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower(), "amd64")
    osn = "windows" if IS_WIN else "linux"
    url = f"https://downloads.rclone.org/rclone-current-{osn}-{arch}.zip"
    data = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Kontrollsenter"}), timeout=120).read()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        name = next(n for n in z.namelist() if n.endswith("/rclone.exe" if IS_WIN else "/rclone"))
        os.makedirs(LOCAL, exist_ok=True)
        with z.open(name) as src, open(p, "wb") as dst:
            shutil.copyfileobj(src, dst)
    os.chmod(p, 0o755)
    return p


def connect(provider, on_done=None):
    """Start innloggingen i nettleseren. on_done(msg eller Exception) når den er ferdig (eller feilet)."""
    if provider not in PROVIDERS:
        raise ValueError("velg Google Drive, Dropbox eller OneDrive")

    def work():
        try:
            exe = _local_rclone()
            kw = {"creationflags": 0x08000000} if IS_WIN else {}
            p = subprocess.Popen([exe, "authorize", provider], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, **kw)
            _AUTH["p"] = p
            out, _ = p.communicate(timeout=600)
            m = re.search(r"Paste the following into your remote machine --->\s*(\{.*?\})\s*<---End paste", out, re.S) \
                or re.search(r"(\{\"access_token\".*?\})\s*$", out, re.S | re.M)
            if not m:
                raise RuntimeError("innloggingen ble ikke fullført")
            token = m.group(1).strip()
            r = nasctl._run_root("/usr/local/sbin/ks-nas sky-oppsett", stdin_data=json.dumps(
                {"type": provider, "token": token}), timeout=900)
            res = json.loads((r.stdout or "").strip().splitlines()[-1])
            if res.get("feil"):
                raise RuntimeError(res["feil"])
            msg = (f"{PROVIDERS[provider]} er koblet til ✓ – velg mapper og lagre. Krypteringspassord (ta vare på det, "
                   f"det trengs for å hente filene tilbake uten NAS-en): {res.get('passord')}")
        except Exception as e:  # noqa: BLE001
            msg = e
        if on_done:
            on_done(msg)
    nasfunk.ensure()
    threading.Thread(target=work, daemon=True, name="sky-innlogging").start()
    return f"Logg inn på {PROVIDERS[provider]} i nettleseren som åpnes …"


def status():
    return nasfunk.call("sky-status", timeout=60)


def password():
    return nasfunk.call("sky-passord", timeout=30).get("passord")


def run_now():
    nasfunk.call("sky-start", timeout=30)
    return "Sky-backup startet på NAS-en – den jobber i bakgrunnen (kan ta lang tid første gang)"


def choices():
    """Mapper som kan velges: Felles/<mappe> og de private delingene."""
    st = nasctl.status_cached(3600)
    out = []
    try:
        import nasfiles
        out += [f"Felles/{i['name']}" for i in nasfiles.list_dir("Felles", "") if i["dir"] and
                i["name"] not in ("Nedlastninger", "Torrent", "Programmer")]
    except Exception:  # noqa: BLE001
        pass
    out += [s["name"] + "/" for s in (st.get("shares") or []) if s.get("name") not in ("Felles", "Public")]
    return out

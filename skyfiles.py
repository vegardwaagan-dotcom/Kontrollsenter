"""Skylagring: bla i Dropbox, Google Drive og OneDrive og last ned til PC-en, telefonen eller NAS-en (rclone).

Kontoene kobles til én gang i nettleseren («rclone authorize») og lagres i ~/.config/systemmonitor/rclone.conf
(egen fil – skilt fra sky-backupen på NAS-en). Flere kontoer av samme type går fint.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

IS_WIN = sys.platform == "win32"
CONF = os.path.expanduser("~/.config/systemmonitor/rclone.conf")
CACHE = os.path.expanduser("~/.cache/systemmonitor/sky")
TYPES = {"dropbox": "Dropbox", "drive": "Google Drive", "onedrive": "OneDrive"}
JOBS = {}
_AUTH = {}
_KW = {"creationflags": 0x08000000} if IS_WIN else {}


def _rc():
    import nassky
    return nassky._local_rclone()


def _run(args, timeout=120, **kw):
    return subprocess.run([_rc(), "--config", CONF, *args], capture_output=True, text=True, timeout=timeout, **_KW, **kw)


def downloads_dir():
    d = None
    if not IS_WIN and shutil.which("xdg-user-dir"):
        try:
            d = subprocess.run(["xdg-user-dir", "DOWNLOAD"], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            d = None
    if not d or d == os.path.expanduser("~"):
        d = os.path.join(os.path.expanduser("~"), "Downloads")
    out = os.path.join(d, "Skylagring")
    os.makedirs(out, exist_ok=True)
    return out


# ------------------------------------------------------------------ kontoer
def accounts():
    if not os.path.exists(CONF):
        return []
    r = _run(["config", "dump"], timeout=30)
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        d = {}
    return [{"name": n, "type": v.get("type"), "label": v.get("ks_label") or f"{TYPES.get(v.get('type'), v.get('type'))}"}
            for n, v in sorted(d.items()) if v.get("type") in TYPES]


def add_account(typ, label=None, on_done=None):
    """Logg inn i nettleseren og legg til kontoen. on_done(tekst eller Exception)."""
    if typ not in TYPES:
        raise ValueError("velg Dropbox, Google Drive eller OneDrive")

    old = _AUTH.get("p")                                   # en innlogging som henger låser porten (53682)
    if old and old.poll() is None:
        old.terminate()
    if not IS_WIN:
        subprocess.run(["pkill", "-f", "^/[^ ]*rclone authorize"], capture_output=True)

    def work():
        try:
            p = subprocess.Popen([_rc(), "authorize", typ], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 **_KW)
            _AUTH["p"] = p
            try:
                out, _ = p.communicate(timeout=300)
            except subprocess.TimeoutExpired:
                p.kill()
                raise RuntimeError("innloggingen ble ikke fullført innen 5 minutter – prøv igjen") from None
            m = re.search(r"--->\s*(\{.*?\})\s*<---End paste", out, re.S)
            if not m:
                if "address already in use" in out:
                    raise RuntimeError("en annen innlogging var i gang – prøv igjen nå")
                last = [ln for ln in out.splitlines() if ln.strip() and "NOTICE" not in ln][-1:] or ["ukjent feil"]
                raise RuntimeError("innloggingen ble ikke fullført: " + re.sub(r"^\S+ \S+ \w+\s*:\s*", "", last[0])[-200:])
            token = m.group(1).strip()
            have = {a["name"] for a in accounts()}
            name = typ if typ not in have else next(f"{typ}{i}" for i in range(2, 50) if f"{typ}{i}" not in have)
            extra = []
            if typ == "onedrive":                          # OneDrive trenger hvilken disk – spør Microsoft
                tok = json.loads(token).get("access_token")
                me = json.load(urllib.request.urlopen(urllib.request.Request(
                    "https://graph.microsoft.com/v1.0/me/drive", headers={"Authorization": "Bearer " + tok}), timeout=30))
                extra = ["drive_id", me["id"], "drive_type", me.get("driveType", "personal")]
            elif typ == "drive":
                extra = ["scope", "drive"]
            os.makedirs(os.path.dirname(CONF), exist_ok=True)
            r = _run(["config", "create", name, typ, "token", token, *extra, "--non-interactive"], timeout=120)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "kunne ikke lagre kontoen")
            if label:
                _run(["config", "update", name, "ks_label", label, "--non-interactive"], timeout=60)
            try:
                os.chmod(CONF, 0o600)
            except OSError:
                pass
            t = _run(["lsd", f"{name}:", "--max-depth", "1"], timeout=120)
            if t.returncode != 0:
                raise RuntimeError("koblet til, men fikk ikke lest filene: " + (t.stderr or "").strip()[-200:])
            msg = f"{TYPES[typ]} er koblet til ✓"
        except Exception as e:  # noqa: BLE001
            msg = e
        if on_done:
            on_done(msg)
    threading.Thread(target=work, daemon=True, name="sky-konto").start()
    return f"Logg inn på {TYPES[typ]} i nettleseren som åpnes …"


def remove_account(name):
    _check_acct(name)
    _run(["config", "delete", name], timeout=30)
    return "Kontoen er fjernet fra Kontrollsenter (filene i skyen røres ikke)"


def _check_acct(name):
    if not re.fullmatch(r"[\w-]{1,40}", name or "") or name not in {a["name"] for a in accounts()}:
        raise ValueError("ukjent konto")
    return name


def _clean(path):
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts:
        raise ValueError("ugyldig sti")
    return "/".join(parts)


# ------------------------------------------------------------------ bla og hent
def list_dir(acct, path=""):
    acct, path = _check_acct(acct), _clean(path)
    r = _run(["lsjson", f"{acct}:{path}", "--max-depth", "1", "--no-mimetype"], timeout=120)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else "fikk ikke lest mappa")
    items = []
    for e in json.loads(r.stdout or "[]"):
        t = 0
        try:
            t = time.mktime(time.strptime(e.get("ModTime", "")[:19], "%Y-%m-%dT%H:%M:%S"))
        except ValueError:
            pass
        items.append({"name": e["Name"], "dir": e.get("IsDir", False), "size": max(0, e.get("Size", 0)), "t": t})
    items.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return items


def fetch(acct, path):
    """Hent én fil til en midlertidig lokal fil (brukes når telefonen laster ned via PC-en)."""
    acct, path = _check_acct(acct), _clean(path)
    os.makedirs(CACHE, exist_ok=True)
    d = tempfile.mkdtemp(dir=CACHE)
    dest = os.path.join(d, os.path.basename(path))
    r = _run(["copyto", f"{acct}:{path}", dest], timeout=6 * 3600)
    if r.returncode != 0 or not os.path.exists(dest):
        raise RuntimeError((r.stderr or "").strip()[-200:] or "kunne ikke hente fila")
    tm = threading.Timer(3600, lambda: shutil.rmtree(d, ignore_errors=True))
    tm.daemon = True                                    # ellers kan ikke programmet avslutte før timen er gått
    tm.start()
    return dest


def _job(label, fn):
    jid = str(int(time.time() * 1000))
    JOBS[jid] = {"id": jid, "navn": label, "t": time.time(), "ferdig": False, "ok": None, "msg": "Starter …", "pct": 0}

    def work():
        try:
            JOBS[jid]["msg"] = fn(JOBS[jid])
            JOBS[jid]["ok"] = True
            JOBS[jid]["pct"] = 100
        except Exception as e:  # noqa: BLE001
            JOBS[jid].update(ok=False, msg=str(e))
        JOBS[jid]["ferdig"] = True
    threading.Thread(target=work, daemon=True, name="sky-hent").start()
    return jid


def _copy(job, src, dest, is_dir):
    args = ["copy" if is_dir else "copyto", src, dest, "--stats", "2s", "--stats-one-line", "-v",
            "--transfers", "8", "--checkers", "16", "--fast-list", "--drive-acknowledge-abuse"]
    p = subprocess.Popen([_rc(), "--config", CONF, *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         **_KW)
    job["proc"] = p
    tail, files = [], 0
    for ln in p.stdout:
        ln = ln.strip()
        tail = (tail + [ln])[-5:]
        if "Copied (" in ln or ": Copied" in ln:
            files += 1
        m = re.search(r"([\d.]+\s*\w*B) / ([\d.]+\s*\w*B), (\d+)%(?:, ([^,]+/s))?", ln)
        if m:                                          # «1.2 MiB / 7.5 MiB, 16%, 120 KiB/s, ETA 50s»
            job["pct"] = int(m.group(3))
            job["msg"] = f"{files} filer · {m.group(1)} av {m.group(2)}" + (f" · {m.group(4)}" if m.group(4) else "")
        elif files and "%" not in job.get("msg", ""):
            job["msg"] = f"{files} filer hentet …"
    job.pop("proc", None)
    if p.wait() != 0:
        err = next((t for t in reversed(tail) if "ERROR" in t), tail[-1] if tail else "feilet")
        raise RuntimeError(re.sub(r"^\S+ \S+ ERROR\s*:\s*", "", err)[-200:])


def download(acct, path, is_dir=False):
    """Last ned fil eller mappe til PC-en (Nedlastinger/Skylagring). Returnerer jobb-id."""
    acct, path = _check_acct(acct), _clean(path)
    name = os.path.basename(path) or acct
    dest_root = downloads_dir()

    def fn(job):
        dest = os.path.join(dest_root, name)
        _copy(job, f"{acct}:{path}", dest, is_dir)
        return f"Lastet ned til {dest}"
    return _job(name, fn)


def to_nas(acct, path, is_dir=False, folder="Nedlastninger"):
    """Kopier fil eller mappe fra skyen til NAS-en (Felles/Nedlastninger)."""
    acct, path = _check_acct(acct), _clean(path)
    name = os.path.basename(path) or acct

    def fn(job):
        import nasfiles
        tmp = tempfile.mkdtemp(dir=_tmp_root())
        try:
            local = os.path.join(tmp, name)
            _copy(job, f"{acct}:{path}", local, is_dir)
            job["msg"] = "Legger på NAS-en …"
            n = 0
            if is_dir:
                for dp, _dns, fns in os.walk(local):
                    rel = os.path.relpath(dp, tmp).replace(os.sep, "/")
                    nasfiles.ensure_dirs("Felles", f"{folder}/{rel}")
                    for fn_ in fns:
                        nasfiles.upload(os.path.join(dp, fn_), "Felles", f"{folder}/{rel}", fn_)
                        n += 1
            else:
                nasfiles.upload(local, "Felles", folder, name)
                n = 1
            return f"{n} fil(er) lagt i Felles/{folder}/{name if is_dir else ''}".rstrip("/")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return _job(name + " → NAS", fn)


def _tmp_root():
    d = os.path.join(CACHE, "til-nas")
    os.makedirs(d, exist_ok=True)
    return d


def jobs():
    return [{k: v for k, v in j.items() if k != "proc"} for j in sorted(JOBS.values(), key=lambda j: -j["t"])[:20]]


def stop(jid):
    j = JOBS.get(jid)
    if j and j.get("proc"):
        j["proc"].terminate()
    return "Stoppet"


# ------------------------------------------------------------------ Google Foto via Takeout
TAKEOUT_URL = "https://takeout.google.com/settings/takeout/custom/photos"


def takeout_zips(acct):
    acct = _check_acct(acct)
    r = _run(["lsjson", f"{acct}:", "-R", "--files-only", "--fast-list", "--include", "Takeout/**.zip",
              "--include", "takeout-*.zip"], timeout=600)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip().splitlines()[-1] if (r.stderr or "").strip() else "fikk ikke søkt")
    return [{"path": e["Path"], "size": e.get("Size", 0)} for e in json.loads(r.stdout or "[]")]


def _nas_ssh_args():
    import nasctl
    c = nasctl.cfg()
    if not c.get("setup") or not os.path.exists(nasctl.KEYFILE):
        return None
    args = nasctl._ssh_base(c["host"], c["user"], c.get("port", 22))
    args[1:1] = ["-i", nasctl.KEYFILE, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"]
    if not IS_WIN:
        nasctl._ensure_master(args)
    return args


def takeout_import(acct):
    """Send Google Foto-eksporten (Takeout-zip i skyen) rett til NAS-en og pakk den ut der. Returnerer jobb-id."""
    acct = _check_acct(acct)

    def fn(job):
        import nasfunk
        zips = takeout_zips(acct)
        if not zips:
            raise RuntimeError("fant ingen Takeout-eksport i skyen ennå – bestill den først (knappen «Bestill eksport»), "
                               "og vent på e-posten fra Google")
        tdir = nasfunk.call("takeout-mappe", timeout=60)["mappe"]
        total = sum(z["size"] for z in zips) or 1
        done = 0
        ssh = _nas_ssh_args()
        for n, z in enumerate(zips, 1):
            name = os.path.basename(z["path"])
            job["msg"] = f"Sender {n} av {len(zips)}: {name}"
            if ssh:                                       # strøm rett til NAS-en – ingenting lagres på PC-en
                rc = subprocess.Popen([_rc(), "--config", CONF, "cat", f"{acct}:{z['path']}"], stdout=subprocess.PIPE,
                                      stderr=subprocess.DEVNULL, **_KW)
                import shlex
                dest = f"{tdir}/{name}"
                sp = subprocess.Popen(ssh + [f"cat > {shlex.quote(dest + '.part')} && mv {shlex.quote(dest + '.part')} "
                                             f"{shlex.quote(dest)}"], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      stderr=subprocess.PIPE, **_KW)
                while True:
                    chunk = rc.stdout.read(1 << 20)
                    if not chunk:
                        break
                    sp.stdin.write(chunk)
                    done += len(chunk)
                    job["pct"] = min(99, int(done * 100 / total))
                sp.stdin.close()
                if rc.wait() != 0 or sp.wait() != 0:
                    raise RuntimeError(f"kunne ikke sende {name}: " + (sp.stderr.read().decode(errors="replace")[-200:]
                                                                       if sp.stderr else ""))
            else:                                         # uten NAS-styring: via PC-en og Samba
                import nasfiles
                tmp = tempfile.mkdtemp(dir=_tmp_root())
                try:
                    local = os.path.join(tmp, name)
                    _copy(job, f"{acct}:{z['path']}", local, False)
                    nasfiles.ensure_dirs("Felles", "Nedlastninger/.takeout")
                    nasfiles.upload(local, "Felles", "Nedlastninger/.takeout", name)
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)
                done += z["size"]
                job["pct"] = min(99, int(done * 100 / total))
        nasfunk.call("takeout-start", timeout=60)
        return (f"{len(zips)} eksport-fil(er) er på NAS-en – NAS-en pakker ut bildene til Felles/Bilder/Google Foto nå "
                "(kan ta en stund). Zip-filene i skyen kan slettes etterpå.")
    return _job("Google Foto → NAS", fn)


def takeout_status():
    import nasfunk
    return nasfunk.call("takeout-status", timeout=30)

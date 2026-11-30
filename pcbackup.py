"""Sikkerhetskopi av valgte mapper på PC-en til NAS-en – automatisk med tidsintervall.

Hver jobb: navn, mapper, intervall (hver time / hver 6. time / hver dag kl. X / hver uke), mål på NAS-en
(standard Felles/Sikkerhetskopi/<PC>/<jobb>) og hvor lenge gamle versjoner skal tas vare på.
Bare endringer sendes. Linux med NAS-styring: rsync over SSH – gamle og slettede filer legges i «.versjoner/<dato>».
Ellers (Linux uten SSH): smbclient sender nye og endrede filer. Windows: robocopy. Uten SSH slettes aldri noe på NAS-en.
"""
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import threading
import time

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/sikkerhetskopi.json")
INTERVALS = {"time": ("Hver time", 3600), "6t": ("Hver 6. time", 6 * 3600), "dag": ("Hver dag", 86400),
             "uke": ("Hver uke", 7 * 86400)}
EXCLUDE = ["node_modules", ".cache", "__pycache__", ".git", "*.tmp", "*.part", "~$*", "Thumbs.db", ".DS_Store",
           ".Trash-*", "*.crdownload"]
_LOCK = threading.Lock()
_RUNNING = {}


def pc_name():
    n = socket.gethostname().split(".")[0]
    return re.sub(r"[^\w.-]", "_", n) or "PC"


def cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            c = json.load(f)
        if isinstance(c, dict):
            c.setdefault("jobber", [])
            return c
    except (OSError, ValueError):
        pass
    return {"jobber": []}


def _save(c):
    import atomic_io
    atomic_io.write_json(CFG, c, indent=1, ensure_ascii=False)


def jobs():
    out = []
    for j in cfg()["jobber"]:
        j = dict(j)
        j["kjorer"] = j["id"] in _RUNNING
        j["neste"] = next_run(j)
        j["intervall_navn"] = INTERVALS.get(j.get("intervall", "dag"), ("?",))[0]
        out.append(j)
    return out


def save_job(job):
    """Lag eller endre en jobb. job: {id?, navn, mapper[], intervall, kl, versjoner_dager, deling, mappe, aktiv}."""
    navn = re.sub(r"[^\w .-]", "", str(job.get("navn") or "").strip())[:40]
    if not navn:
        raise ValueError("gi jobben et navn")
    mapper = [os.path.expanduser(str(m)) for m in job.get("mapper") or [] if str(m).strip()]
    if not mapper:
        raise ValueError("velg minst én mappe")
    for m in mapper:
        if not os.path.isdir(m):
            raise ValueError(f"fant ikke mappa {m}")
    iv = job.get("intervall") or "dag"
    if iv not in INTERVALS:
        raise ValueError("ugyldig intervall")
    kl = str(job.get("kl") or "02:00")
    if not re.fullmatch(r"\d{1,2}:\d{2}", kl):
        raise ValueError("klokkeslett som 02:00")
    c = cfg()
    jid = job.get("id") or (re.sub(r"\W", "", navn.lower())[:16] + str(int(time.time()))[-5:])
    old = next((x for x in c["jobber"] if x["id"] == jid), {})
    new = {**old, "id": jid, "navn": navn, "mapper": mapper, "intervall": iv, "kl": kl,
           "versjoner_dager": max(0, int(job.get("versjoner_dager", 30))),
           "deling": str(job.get("deling") or "Felles"),
           "mappe": str(job.get("mappe") or f"Sikkerhetskopi/{pc_name()}/{navn}").strip("/"),
           "aktiv": bool(job.get("aktiv", True))}
    c["jobber"] = [x for x in c["jobber"] if x["id"] != jid] + [new]
    _save(c)
    return f"Sikkerhetskopien «{navn}» er lagret ✓ ({INTERVALS[iv][0].lower()})"


def delete_job(jid):
    c = cfg()
    c["jobber"] = [x for x in c["jobber"] if x["id"] != jid]
    _save(c)
    return "Jobben er fjernet (kopien på NAS-en er beholdt)"


def _next_at(after, kl):
    h, m = (int(x) for x in kl.split(":"))
    lt = time.localtime(after)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, h, m, 0, 0, 0, -1))
    return t if t > after else t + 86400


def next_run(j):
    """Neste gang jobben skal kjøre. Var PC-en av, blir den kjørt så snart PC-en er på (tid i fortiden)."""
    if not j.get("aktiv", True):
        return None
    last, iv, kl = j.get("sist") or 0, j.get("intervall", "dag"), j.get("kl", "02:00")
    if iv in ("time", "6t"):
        return last + INTERVALS[iv][1] if last else time.time()
    if iv == "dag":
        return _next_at(last or time.time(), kl)
    return _next_at(last + 6.5 * 86400 if last else time.time(), kl)


def due():
    now = time.time()
    return [j for j in cfg()["jobber"] if j.get("aktiv", True) and j["id"] not in _RUNNING
            and (next_run(j) or now + 1) <= now]


# ------------------------------------------------------------------ selve kopieringen
def _ssh_target():
    """(bruker@vert, sti-rot) hvis NAS-styring (SSH) er satt opp – raskest."""
    try:
        import nasctl
        c = nasctl.cfg()
        if c.get("setup") and os.path.exists(nasctl.KEYFILE):
            return c
    except Exception:  # noqa: BLE001
        pass
    return None


def _share_root_ssh(deling):
    import nasctl
    for s in (nasctl.status_cached(3600).get("shares") or []):
        if s.get("name") == deling:
            return s.get("path").rstrip("/")
    raise RuntimeError(f"fant ikke delingen «{deling}» på NAS-en")


def _smbclient(deling, cmds, timeout=3600):
    """Kjør smbclient-kommandoer (fra fil, tåler «finnes allerede»). Returnerer utskriften."""
    import tempfile
    import nasfiles
    args = ["smbclient", f"//{nasfiles.host() or 'nas.local'}/{deling}"]
    cred = nasfiles.login_get(deling)
    fd, cmdf = tempfile.mkstemp(prefix="ks-kopi-", suffix=".txt")
    authf = None
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(cmds) + "\n")
        if cred:
            fd2, authf = tempfile.mkstemp(prefix="ks-nas-")
            with os.fdopen(fd2, "w") as f:
                f.write(f"username = {cred[0]}\npassword = {cred[1]}\n")
            args[1:1] = ["-A", authf]
        else:
            args[1:1] = ["-N"]
        with open(cmdf, encoding="utf-8") as stdin:
            r = subprocess.run(args, stdin=stdin, capture_output=True, text=True, timeout=timeout)
    finally:
        os.unlink(cmdf)
        if authf:
            os.unlink(authf)
    out = r.stdout + r.stderr
    bad = [ln for ln in out.splitlines() if "NT_STATUS_" in ln and "OBJECT_NAME_COLLISION" not in ln
           and "OBJECT_NAME_NOT_FOUND" not in ln and "NO_SUCH_FILE" not in ln]
    if bad:
        import nasfiles
        raise RuntimeError(nasfiles._nice(bad[0].strip()))
    return out


def _remote_index(deling, mappe):
    """{relativ sti: (størrelse, tid)} for alt under mappe på NAS-en – ett kall."""
    import nasfiles
    out = _smbclient(deling, ["prompt off", "recurse on", f'cd "{mappe}"', "ls"], timeout=1800)
    idx, cur = {}, ""
    if "NT_STATUS_OBJECT_NAME_NOT_FOUND" in out or "NT_STATUS_OBJECT_PATH_NOT_FOUND" in out:
        return idx                                       # mappa finnes ikke ennå – alt er nytt
    pref = "\\" + mappe.replace("/", "\\").strip("\\")
    for ln in out.splitlines():
        if ln.startswith("\\"):
            d = ln.strip()
            cur = d[len(pref):].strip("\\").replace("\\", "/") if d.lower().startswith(pref.lower()) else d.strip("\\")
            continue
        m = nasfiles.LS.match(ln)
        if m and "D" not in m.group(2) and m.group(1) not in (".", ".."):
            t = time.mktime((int(m.group(7)), nasfiles.MON.get(m.group(4), 1), int(m.group(5)),
                             *(int(x) for x in m.group(6).split(":")), 0, 0, -1))
            idx[f"{cur}/{m.group(1)}".lstrip("/")] = (int(m.group(3)), t)
    return idx


def _excluded(name):
    import fnmatch
    return any(fnmatch.fnmatch(name, e) for e in EXCLUDE)


def _smb_sync(src, deling, mappe):
    """Send nye og endrede filer med smbclient (når SSH ikke er satt opp). Sletter ikke noe på NAS-en."""
    name = os.path.basename(src.rstrip("/")) or "rot"
    base = f"{mappe}/{name}"
    _smbclient(deling, [f'mkdir "{p}"' for p in _parents(base)])
    idx = _remote_index(deling, base)
    cmds, dirs, n = ["prompt off"], set(), 0
    for dp, dns, fns in os.walk(src):
        dns[:] = [d for d in dns if not _excluded(d)]
        rel_dir = os.path.relpath(dp, src).replace(os.sep, "/").strip(".").strip("/")
        for fn in fns:
            if _excluded(fn) or '"' in fn:
                continue
            lp = os.path.join(dp, fn)
            try:
                st = os.stat(lp)
            except OSError:
                continue
            rel = f"{rel_dir}/{fn}".lstrip("/")
            have = idx.get(rel)
            if have and have[0] == st.st_size and have[1] >= st.st_mtime - 2:
                continue
            if rel_dir and rel_dir not in dirs:
                for p in _parents(f"{base}/{rel_dir}"):
                    if p not in dirs:
                        cmds.append(f'mkdir "{p}"')
                        dirs.add(p)
            cmds.append(f'put "{lp}" "{base}/{rel}"')
            n += 1
    if n:
        _smbclient(deling, cmds, timeout=24 * 3600)
    return n


def _parents(path):
    parts = [p for p in path.split("/") if p]
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _rsync_args(versions_dir):
    a = ["rsync", "-rtl", "--delete", "--partial", "--modify-window=2", "--human-readable", "--stats",
         "--backup", f"--backup-dir={versions_dir}"]
    for e in EXCLUDE:
        a.append(f"--exclude={e}")
    return a


def _run_one(j, progress=None):
    stamp = time.strftime("%Y-%m-%d_%H%M")
    deling, mappe = j.get("deling", "Felles"), j["mappe"]
    log, total_files = [], 0
    if IS_WIN:
        import lanupdate
        host = lanupdate._split()[0]
        for src in j["mapper"]:
            dst = f"\\\\{host}\\{deling}\\" + mappe.replace("/", "\\") + "\\" + os.path.basename(src.rstrip("\\/"))
            r = subprocess.run(["robocopy", src, dst, "/E", "/FFT", "/R:1", "/W:2", "/XJ", "/NP", "/NFL", "/NDL",
                                "/MT:4", "/XD", *[e for e in EXCLUDE if "*" not in e], "/XF",
                                *[e for e in EXCLUDE if "*" in e]],
                               capture_output=True, text=True, timeout=24 * 3600, creationflags=0x08000000)
            if r.returncode >= 8:
                raise RuntimeError(f"robocopy feilet ({r.returncode}) for {src}")
            log.append(r.stdout[-400:])
        return "\n".join(log)
    ssh = _ssh_target()
    for src in j["mapper"]:
        name = os.path.basename(src.rstrip("/")) or "rot"
        if ssh:
            import nasctl
            root = f"{_share_root_ssh(deling)}/{mappe}"
            dest = f"{root}/{name}"
            vers = f"{root}/.versjoner/{stamp}/{name}"
            shared = deling == "Felles"                   # felles mappe: alle skal kunne skrive (som Samba gjør)
            nasctl._run(("umask 000; " if shared else "") + f"mkdir -p {shlex.quote(dest)}", timeout=60)
            e = (f"ssh -i {shlex.quote(nasctl.KEYFILE)} -o BatchMode=yes -o IdentitiesOnly=yes "
                 f"-o UserKnownHostsFile={shlex.quote(nasctl.KNOWN)} -p {ssh.get('port', 22)}")
            cmd = _rsync_args(vers) + (["--chmod=D777,F666"] if shared else []) + [
                "-e", e, src.rstrip("/") + "/", f"{ssh['user']}@{ssh['host']}:{dest}/"]
        else:
            total_files += _smb_sync(src, deling, mappe)
            continue
        r = subprocess.run(["nice", "-n", "15", "ionice", "-c", "3", *cmd] if shutil.which("ionice") else cmd,
                           capture_output=True, text=True, timeout=24 * 3600)
        if r.returncode not in (0, 24):                 # 24 = filer forsvant underveis (greit)
            raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                               else f"rsync feilet ({r.returncode})")
        m = re.search(r"Number of regular files transferred: ([\d,.]+)", r.stdout)
        total_files += int(re.sub(r"\D", "", m.group(1))) if m else 0
    if ssh and j.get("versjoner_dager", 30):
        _prune_versions_ssh(ssh, f"{_share_root_ssh(deling)}/{mappe}/.versjoner", j["versjoner_dager"])
    return f"{total_files} filer kopiert"


def _prune_versions_ssh(ssh, vdir, days):
    import nasctl
    nasctl._run(f"find {shlex.quote(vdir)} -mindepth 1 -maxdepth 1 -type d -mtime +{int(days)} "
                f"-exec rm -rf {{}} + 2>/dev/null; true", timeout=600)


def run_job(jid, notify=None):
    """Kjør en jobb nå (i bakgrunnen). notify(tittel, tekst) ved feil."""
    j = next((x for x in cfg()["jobber"] if x["id"] == jid), None)
    if not j:
        raise ValueError("fant ikke jobben")
    if jid in _RUNNING:
        return "Kjører allerede"

    def work():
        start = _RUNNING[jid] = time.time()
        ok, msg = False, ""
        try:
            with _LOCK:
                msg = _run_one(j)
            ok = True
        except Exception as e:  # noqa: BLE001
            msg = str(e)
            if notify:
                try:
                    notify("Sikkerhetskopien feilet", f"«{j['navn']}»: {msg}")
                except Exception:  # noqa: BLE001
                    pass
        finally:
            _RUNNING.pop(jid, None)
            c = cfg()
            for x in c["jobber"]:
                if x["id"] == jid:
                    x.update(sist=time.time(), sist_ok=ok, melding=msg[:300], varighet=round(time.time() - start))
            _save(c)
    threading.Thread(target=work, daemon=True, name="sikkerhetskopi").start()
    return f"Sikkerhetskopien «{j['navn']}» startet"


def tick(notify=None):
    """Kalles jevnlig fra bakgrunnen: start jobber som skal kjøres (bare når NAS-en svarer)."""
    d = due()
    if not d:
        return
    try:
        import lanupdate
        import nasfiles
        if not nasfiles.reachable(3):
            return
        if lanupdate.is_local_path():
            return
    except Exception:  # noqa: BLE001
        return
    for j in d[:1]:                                      # én om gangen
        run_job(j["id"], notify)


def suggestions():
    """Vanlige mapper å ta med."""
    home = os.path.expanduser("~")
    out = []
    for n in ("Dokumenter", "Documents", "Bilder", "Pictures", "Skrivebord", "Desktop", "Musikk", "Music", "Videoer",
              "Videos", "Nedlastinger", "Downloads"):
        p = os.path.join(home, n)
        if os.path.isdir(p) and p not in out:
            out.append(p)
    return out

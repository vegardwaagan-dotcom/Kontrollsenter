"""NAS-styring for Debian 12 (Bookworm) over SSH.

Kobler til NAS-en med en egen ed25519-nøkkel (passord skrives én gang ved oppsett via SSH_ASKPASS),
og henter/styrer:
  * Systeminfo: Debian-versjon, kjerne, oppetid, CPU-last, temperatur, RAM, IP/MAC, Tailscale
  * Lagring: filsystemer (df), fysiske disker + SMART-helse/temperatur (lsblk/smartctl), RAID/pool
  * Tjenester (systemd): smbd, nmbd, nfs-server, tailscaled, docker, webmin, ssh, cockpit …
  * Samba: delte mapper (testparm / smb.conf), brukere (pdbedit / smbpasswd), aktive sesjoner
  * Oppdateringer (apt) og strømstyring (omstart, slå av, Wake-on-LAN) + brannmur / systemlogg
"""
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/nas_ssh.json")
KEYFILE = os.path.expanduser("~/.config/systemmonitor/nas_id")
KNOWN = os.path.expanduser("~/.config/systemmonitor/nas_known_hosts")

ALLOWED_SERVICES = (
    "smbd", "nmbd", "winbind", "nfs-server", "tailscaled",
    "docker", "webmin", "cockpit.socket", "ssh", "unattended-upgrades",
)
SERVICE_ACTIONS = ("start", "stop", "restart", "reload")
POWER_ACTIONS = ("reboot", "poweroff")


class SudoPasswordRequired(RuntimeError):
    """Kastes når sudo krever passord på NAS-en."""


def ssh_available():
    return bool(shutil.which("ssh") and shutil.which("ssh-keygen"))


def cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(d):
    import atomic_io
    atomic_io.write_json(CFG, d, mode=0o600, indent=1, ensure_ascii=False)


def _valid_host(host):
    h = str(host or "").strip()
    if not re.fullmatch(r"[\w.-]{1,120}", h):
        raise ValueError("ugyldig NAS-adresse")
    return h


def _valid_user(user):
    u = str(user or "").strip()
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]{0,31}", u):
        raise ValueError("ugyldig SSH-brukernavn")
    return u


def _valid_port(port):
    p = int(port or 22)
    if not 1 <= p <= 65535:
        raise ValueError("ugyldig SSH-port")
    return p


def _keypair():
    if not os.path.exists(KEYFILE):
        os.makedirs(os.path.dirname(KEYFILE), exist_ok=True)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "kontrollsenter-nas",
                        "-f", KEYFILE], check=True, timeout=30)
    with open(KEYFILE + ".pub", encoding="utf-8") as f:
        return f.read().strip()


def _ssh_base(host, user, port=22):
    return [
        "ssh",
        "-p", str(_valid_port(port)),
        "-o", f"UserKnownHostsFile={KNOWN}",
        "-o", "StrictHostKeyChecking=accept-new",
        "-o", "ConnectTimeout=10",
        "-o", "ServerAliveInterval=15",
        f"{_valid_user(user)}@{_valid_host(host)}",
    ]


def _run_ssh(host, user, command, port=22, password=None, stdin=None, timeout=60):
    if not ssh_available():
        raise RuntimeError("SSH mangler på denne PC-en")
    args = _ssh_base(host, user, port)
    env = dict(os.environ)
    askpass = None
    if password is not None:
        fd, askpass = tempfile.mkstemp(prefix="ks-nas-ask-", suffix=".cmd" if IS_WIN else ".sh")
        with os.fdopen(fd, "w") as f:
            f.write("@echo off\r\necho %KS_NAS_PW%\r\n" if IS_WIN else '#!/bin/sh\nprintf "%s\\n" "$KS_NAS_PW"\n')
        os.chmod(askpass, stat.S_IRWXU)
        env.update(SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force", KS_NAS_PW=password,
                   DISPLAY=env.get("DISPLAY", ":0"))
        args[1:1] = ["-o", "PreferredAuthentications=password,keyboard-interactive", "-o", "PubkeyAuthentication=no"]
    else:
        if not os.path.exists(KEYFILE):
            raise RuntimeError("NAS-styring er ikke koblet opp ennå")
        args[1:1] = ["-i", KEYFILE, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes"]
    try:
        r = subprocess.run(args + [command], input=stdin, capture_output=True, text=True, timeout=timeout, env=env)
    finally:
        if askpass:
            try:
                os.unlink(askpass)
            except OSError:
                pass
    if r.returncode == 255:
        err = (r.stderr or "").strip().splitlines()
        e = err[-1] if err else "ingen kontakt"
        if "Permission denied" in e:
            raise RuntimeError("feil brukernavn, passord eller SSH-nøkkel på NAS-en")
        raise RuntimeError("fikk ikke kontakt med NAS-en: " + e)
    return r


def _require_cfg():
    c = cfg()
    if not c.get("setup") or not c.get("host") or not c.get("user"):
        raise RuntimeError("NAS-styring er ikke satt opp ennå")
    return c


def _run(command, stdin=None, timeout=60):
    c = _require_cfg()
    return _run_ssh(c["host"], c["user"], command, c.get("port", 22), stdin=stdin, timeout=timeout)


def _run_root(shell_cmd, password=None, stdin_data=None, timeout=120):
    """Kjør kommando som root på NAS-en: via sudo -n, eller sudo -S hvis passord gis."""
    c = _require_cfg()
    if password is None:
        r = _run_ssh(c["host"], c["user"], f"sudo -n sh -c {shlex.quote(shell_cmd)}",
                     c.get("port", 22), stdin=stdin_data, timeout=timeout)
        low = (r.stderr + r.stdout).lower()
        if r.returncode != 0 and any(k in low for k in ("password is required", "a password is required",
                                                        "et passord", "no tty present")):
            raise SudoPasswordRequired("Sudo-passord trengs på NAS-en")
        return r
    # Når sudo trenger passord og kommandoen også har stdin_data, sendes script som fil/arg eller -S
    full_stdin = password + "\n" + (stdin_data or "")
    return _run_ssh(c["host"], c["user"], f"sudo -S -p '' sh -c {shlex.quote(shell_cmd)}",
                    c.get("port", 22), stdin=full_stdin, timeout=timeout)


# ------------------------------------------------------------------ Oppsett
def connect(host, user, password, port=22, setup_sudoers=False):
    """Koble opp SSH-nøkkel mot Debian 12-NAS-en. Valgfritt: legg inn passordløs sudo for NAS-styring."""
    host = _valid_host(host)
    user = _valid_user(user)
    port = _valid_port(port)
    if not password:
        raise ValueError("skriv SSH-passordet")
    pub = _keypair()
    qpub = shlex.quote(pub)
    cmd = (f"mkdir -p ~/.ssh && chmod 700 ~/.ssh && "
           f"(grep -qxF {qpub} ~/.ssh/authorized_keys 2>/dev/null || printf '%s\\n' {qpub} >> ~/.ssh/authorized_keys) && "
           f"chmod 600 ~/.ssh/authorized_keys && "
           f"cat /etc/os-release 2>/dev/null | head -n 5")
    r = _run_ssh(host, user, cmd, port=port, password=password, timeout=45)
    if r.returncode != 0:
        raise RuntimeError("Kunne ikke legge inn SSH-nøkkel: " + (r.stderr or r.stdout).strip()[-240:])
    c = cfg()
    c.update(setup=True, host=host, user=user, port=port, t=time.time())
    _save(c)
    if setup_sudoers:
        setup_passwordless_sudo(password)
    return status()


def disconnect():
    c = cfg()
    c.clear()
    _save(c)
    return "NAS-styring er frakoblet her (ingenting endret på NAS-en)"


def set_host(host):
    """Endre lagret NAS-adresse uten å slette SSH-bruker eller nøkkeloppsett."""
    c = _require_cfg()
    c["host"] = _valid_host(host)
    c["t"] = time.time()
    _save(c)
    return f"NAS-adressen er endret til {c['host']}"


def setup_passwordless_sudo(password=None):
    """Sett opp en trygg, begrenset /etc/sudoers.d/ks-nas-ctl på Debian 12-NAS-en."""
    c = _require_cfg()
    u = _valid_user(c["user"])
    cmds = [
        "/bin/systemctl", "/usr/bin/systemctl",
        "/usr/sbin/smartctl", "/usr/bin/apt-get",
        "/usr/bin/smbpasswd", "/usr/bin/pdbedit", "/usr/bin/smbstatus",
        "/usr/bin/testparm", "/usr/sbin/ufw", "/usr/bin/journalctl",
        "/usr/bin/cp", "/usr/bin/mv", "/usr/bin/mkdir", "/usr/bin/chown", "/usr/bin/chmod",
    ]
    rule = f"{u} ALL=(root) NOPASSWD: " + ", ".join(cmds) + "\n"
    script = (
        "T=$(mktemp) && printf %s " + shlex.quote(rule) + " > \"$T\" && "
        "visudo -cf \"$T\" >/dev/null && install -o root -g root -m 0440 \"$T\" /etc/sudoers.d/ks-nas-ctl; "
        "rc=$?; rm -f \"$T\"; exit $rc"
    )
    r = _run_root(script, password=password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke sette opp sudoers")
    return "Passordløs NAS-styring er satt opp ✓"


# ------------------------------------------------------------------ Status (alt i én rask SSH-tur)
_PROBE_PY = r'''
import json, os, re, shutil, subprocess

def run(cmd, timeout=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "").strip(), (r.stderr or "").strip()
    except Exception as e:
        return 1, "", str(e)

out = {"os": "", "kernel": "", "hostname": "", "uptime": "", "load": [], "mem": {},
       "cpu_temp": None, "ips": [], "macs": [], "sudo_nopass": False, "tailscale": {},
       "mounts": [], "disks": [], "raid": "", "services": [], "shares": [],
       "smb_protocol": {"min": "", "max": "", "active": [], "active_known": False},
       "smb_users": [], "smb_sessions": [], "updates": {"count": 0, "security": 0, "packages": [], "reboot": False},
       "firewall": {}}

# OS / kernel / host
try:
    osr = dict(ln.split("=", 1) for ln in open("/etc/os-release") if "=" in ln)
    out["os"] = osr.get("PRETTY_NAME", "").strip('"\n ')
except Exception:
    pass
out["kernel"] = run(["uname", "-r"])[1]
out["hostname"] = run(["hostname"])[1]
out["uptime"] = run(["uptime", "-p"])[1]
try:
    out["load"] = [float(x) for x in open("/proc/loadavg").read().split()[:3]]
except Exception:
    pass

# RAM
try:
    mi = {}
    for ln in open("/proc/meminfo"):
        k, v = ln.split(":", 1)
        mi[k] = int(v.split()[0]) * 1024
    tot = mi.get("MemTotal", 0)
    avail = mi.get("MemAvailable", 0)
    out["mem"] = {"total": tot, "used": max(0, tot - avail), "avail": avail}
except Exception:
    pass

# CPU temp
temps = []
for base in ("/sys/class/hwmon", "/sys/class/thermal"):
    if not os.path.isdir(base):
        continue
    for d in sorted(os.listdir(base)):
        p = os.path.join(base, d)
        try:
            nm = open(os.path.join(p, "name")).read().strip() if os.path.exists(os.path.join(p, "name")) else ""
            if base.endswith("hwmon") and nm not in ("k10temp", "coretemp", "zenpower", "cpu_thermal", "acpitz"):
                continue
            tf = os.path.join(p, "temp1_input" if base.endswith("hwmon") else "temp")
            if os.path.exists(tf):
                temps.append(round(int(open(tf).read().strip()) / 1000.0, 1))
        except Exception:
            pass
out["cpu_temp"] = max(temps) if temps else None

# IPs & MACs
out["ips"] = run(["hostname", "-I"])[1].split()
try:
    rc, jtxt, _ = run(["ip", "-j", "link", "show"])
    if rc == 0 and jtxt:
        for iface in json.loads(jtxt):
            if iface.get("ifname") != "lo" and iface.get("operstate") == "UP" and iface.get("address"):
                out["macs"].append({"if": iface["ifname"], "mac": iface["address"]})
except Exception:
    pass

# Sudo without password
out["sudo_nopass"] = (run(["sudo", "-n", "true"], 5)[0] == 0)

# Tailscale
if shutil.which("tailscale"):
    rc, tj, _ = run(["tailscale", "status", "--json"], 6)
    if rc == 0 and tj:
        try:
            ts = json.loads(tj[tj.find("{"):])
            me = ts.get("Self") or {}
            out["tailscale"] = {
                "installed": True,
                "running": ts.get("BackendState") == "Running",
                "ips": [x for x in (me.get("TailscaleIPs") or []) if ":" not in x],
            }
        except Exception:
            out["tailscale"] = {"installed": True, "running": False}
    else:
        out["tailscale"] = {"installed": True, "running": False}
else:
    out["tailscale"] = {"installed": False}

# Filesystems (df -B1 -P -T)
rc, dft, _ = run(["df", "-B1", "-P", "-T", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay"])
if rc == 0:
    for ln in dft.splitlines()[1:]:
        p = ln.split()
        if len(p) >= 7 and not p[0].startswith(("udev", "efivarfs")):
            out["mounts"].append({
                "dev": p[0], "fs": p[1], "size": int(p[2]), "used": int(p[3]),
                "avail": int(p[4]), "pct": p[5], "mount": " ".join(p[6:]),
                "realdev": os.path.realpath(p[0]),
            })

# Physical disks + SMART (if sudo -n smartctl works)
rc, lsj, _ = run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE,MODEL,SERIAL,TRAN,ROTA"])
if rc == 0 and lsj:
    try:
        for d in json.loads(lsj).get("blockdevices", []):
            if d.get("type") != "disk" or d["name"].startswith(("loop", "ram", "zram")):
                continue
            item = {
                "name": d["name"], "dev": "/dev/" + d["name"], "size": int(d.get("size") or 0),
                "model": (d.get("model") or "").strip(), "tran": d.get("tran") or "",
                "children": [child.get("name") for child in (d.get("children") or []) if child.get("name")],
                "smart": None, "temp": None, "hours": None,
            }
            if out["sudo_nopass"] and shutil.which("smartctl"):
                sc, sj, _ = run(["sudo", "-n", "smartctl", "-H", "-A", "-j", item["dev"]], 12)
                if sj:
                    try:
                        sd = json.loads(sj)
                        if "smart_status" in sd:
                            item["smart"] = "OK" if sd["smart_status"].get("passed") else "FEIL"
                        item["temp"] = (sd.get("temperature") or {}).get("current")
                        item["hours"] = (sd.get("power_on_time") or {}).get("hours")
                    except Exception:
                        pass
            out["disks"].append(item)
    except Exception:
        pass

# RAID / pool
raid_parts = []
if os.path.exists("/proc/mdstat"):
    try:
        txt = open("/proc/mdstat").read().strip()
        if "md" in txt:
            raid_parts.append(txt)
    except Exception:
        pass
if shutil.which("zpool"):
    rc, zo, _ = run(["zpool", "status", "-x"], 8)
    if rc == 0 and zo:
        raid_parts.append("ZFS: " + zo)
out["raid"] = "\n".join(raid_parts)

# Services
SVCS = ["smbd", "nmbd", "winbind", "nfs-server", "tailscaled", "docker", "webmin",
        "cockpit.socket", "ssh", "unattended-upgrades"]
for s in SVCS:
    rc_load, st_load, _ = run(["systemctl", "show", "-p", "LoadState", "--value", s], 5)
    if rc_load == 0 and st_load == "loaded":
        _rc, act, _ = run(["systemctl", "is-active", s], 5)
        _rc2, ena, _ = run(["systemctl", "is-enabled", s], 5)
        out["services"].append({"name": s, "active": act == "active", "state": act or "unknown", "enabled": ena == "enabled"})

# Samba shares via testparm
if shutil.which("testparm"):
    for key, dest in (("server min protocol", "min"), ("server max protocol", "max")):
        prc, value, _ = run(["testparm", "-s", "--parameter-name", key], 8)
        if prc == 0 and value:
            out["smb_protocol"][dest] = value.splitlines()[-1].strip().upper()
    rc, tp, _ = run(["testparm", "-s"], 8)
    if rc == 0 and tp:
        cur = None
        for ln in tp.splitlines():
            s = ln.strip()
            if s.startswith("[") and s.endswith("]"):
                sec = s[1:-1]
                if sec.lower() not in ("global", "printers", "print$"):
                    cur = {"name": sec, "path": "", "read_only": True, "guest_ok": False,
                           "browseable": True, "guest_only": False, "valid_users": [], "write_users": [],
                           "read_users": [], "invalid_users": []}
                    out["shares"].append(cur)
                else:
                    cur = None
            elif cur and "=" in s:
                k, v = [x.strip() for x in s.split("=", 1)]
                kl, vl = k.lower(), v.lower()
                if kl == "path": cur["path"] = v
                elif kl == "read only": cur["read_only"] = vl in ("yes", "true", "1")
                elif kl == "writeable": cur["read_only"] = vl not in ("yes", "true", "1")
                elif kl == "guest ok": cur["guest_ok"] = vl in ("yes", "true", "1")
                elif kl == "guest only": cur["guest_only"] = vl in ("yes", "true", "1")
                elif kl == "browseable": cur["browseable"] = vl in ("yes", "true", "1")
                elif kl == "valid users": cur["valid_users"] = v.split()
                elif kl == "write list": cur["write_users"] = v.split()
                elif kl == "read list": cur["read_users"] = v.split()
                elif kl == "invalid users": cur["invalid_users"] = v.split()

# Samba users & active sessions (if sudo -n)
if out["sudo_nopass"]:
    if shutil.which("pdbedit"):
        rc, pu, _ = run(["sudo", "-n", "pdbedit", "-L"], 8)
        if rc == 0:
            out["smb_users"] = [ln.split(":", 1)[0] for ln in pu.splitlines() if ":" in ln]
    if shutil.which("smbstatus"):
        rc, sb, _ = run(["sudo", "-n", "smbstatus", "-b", "-n"], 8)
        if rc == 0:
            for ln in sb.splitlines():
                if re.match(r"^\d+\s+", ln.strip()):
                    out["smb_sessions"].append(ln.strip())
        rc, sj, _ = run(["sudo", "-n", "smbstatus", "-j"], 8)
        if rc == 0:
            try:
                data = json.loads(sj)
                sessions = data.get("sessions") or {}
                out["smb_protocol"]["active"] = sorted({
                    str(s.get("session_dialect")) for s in sessions.values() if s.get("session_dialect")
                })
                out["smb_protocol"]["active_known"] = True
            except (ValueError, AttributeError):
                pass

# Debian apt updates
rc, upg, _ = run(["apt", "list", "--upgradable"], 15)
if rc == 0:
    pkgs = [ln.split("/", 1)[0] for ln in upg.splitlines() if "/" in ln and not ln.startswith("Listing")]
    out["updates"]["packages"] = pkgs[:80]
    out["updates"]["count"] = len(pkgs)
    out["updates"]["security"] = sum(1 for ln in upg.splitlines() if "-security" in ln)
out["updates"]["reboot"] = os.path.exists("/var/run/reboot-required")

# Firewall
if shutil.which("ufw") and out["sudo_nopass"]:
    rc, uf, _ = run(["sudo", "-n", "ufw", "status"], 6)
    if rc == 0:
        out["firewall"] = {"kind": "ufw", "active": "Status: active" in uf, "text": uf}
elif shutil.which("nft") and out["sudo_nopass"]:
    rc, nf, _ = run(["sudo", "-n", "nft", "list", "tables"], 6)
    if rc == 0:
        out["firewall"] = {"kind": "nftables", "active": bool(nf.strip()), "text": nf}

print(json.dumps(out))
'''


def status():
    """Hent komplett status fra Debian 12-NAS-en. Returnerer {"setup": False} hvis ikke satt opp."""
    c = cfg()
    if not c.get("setup") or not c.get("host") or not c.get("user"):
        return {"setup": False}
    r = _run("python3 -", stdin=_PROBE_PY, timeout=35)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "klarte ikke lese status fra NAS-en")
    try:
        data = json.loads(r.stdout)
    except ValueError as e:
        raise RuntimeError("ugyldig svar fra NAS-en") from e
    data.update(setup=True, host=c["host"], user=c["user"], port=c.get("port", 22))
    # Husk første MAC-adresse for Wake-on-LAN
    if data.get("macs"):
        mac = data["macs"][0].get("mac")
        if mac and mac != c.get("mac"):
            c["mac"] = mac
            _save(c)
    data["mac"] = c.get("mac")
    return data


_TORRENT_RPC_PY = r'''import base64, json, os, sys, urllib.error, urllib.request
action, value = sys.argv[1], sys.argv[2]
paths = ["/etc/transmission-daemon/settings.json", os.path.expanduser("~/.config/transmission-daemon/settings.json"), "/var/lib/transmission-daemon/.config/transmission-daemon/settings.json"]
settings = {}
for path in paths:
    try:
        with open(path, encoding="utf-8") as f: settings = json.load(f)
        break
    except (OSError, ValueError): pass
port = int(settings.get("rpc-port", 9091))
url = "http://127.0.0.1:%d/transmission/rpc" % port
headers = {"Content-Type": "application/json"}
user, password = settings.get("rpc-username", ""), settings.get("rpc-password", "")
if settings.get("rpc-authentication-required") and user:
    token = base64.b64encode((user + ":" + password).encode()).decode()
    headers["Authorization"] = "Basic " + token
def rpc(method, args=None):
    data = json.dumps({"method": method, "arguments": args or {}}).encode()
    req = urllib.request.Request(url, data=data, headers=headers)
    try: resp = urllib.request.urlopen(req, timeout=12)
    except urllib.error.HTTPError as e:
        if e.code != 409: raise RuntimeError("Transmission RPC svarte HTTP %s" % e.code)
        headers["X-Transmission-Session-Id"] = e.headers.get("X-Transmission-Session-Id", "")
        req = urllib.request.Request(url, data=data, headers=headers)
        resp = urllib.request.urlopen(req, timeout=12)
    result = json.load(resp)
    if result.get("result") != "success": raise RuntimeError(result.get("result", "ukjent Transmission-feil"))
    return result.get("arguments", {})
if action == "list":
    a = rpc("torrent-get", {"fields": ["id", "name", "status", "percentDone", "rateDownload", "rateUpload", "totalSize", "eta", "errorString"]})
    session = rpc("session-get")
    current = session.get("download-dir", "")
    dirs = [current] if current else []
    roots = set()
    try:
        for line in open("/proc/mounts", encoding="utf-8"):
            cols = line.split()
            if len(cols) < 3: continue
            mount = cols[1].replace("\\040", " ")
            if cols[2] in ("ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "ntfs", "ntfs3") and mount.startswith(("/srv/", "/mnt/", "/media/")):
                roots.add(mount)
    except OSError: pass
    try:
        in_share = False
        for line in open("/etc/samba/smb.conf", encoding="utf-8", errors="replace"):
            stripped = line.strip()
            if stripped.startswith("[") and stripped.endswith("]"): in_share = stripped.lower() != "[global]"
            if in_share and stripped.lower().startswith("path") and "=" in stripped:
                roots.add(stripped.split("=", 1)[1].strip())
    except OSError: pass
    for root in sorted(roots):
        if os.path.isdir(root):
            dirs.append(root)
            try:
                for entry in os.scandir(root):
                    if entry.is_dir(follow_symlinks=False) and not entry.name.startswith("."):
                        dirs.append(entry.path)
                        try:
                            for sub in os.scandir(entry.path):
                                if sub.is_dir(follow_symlinks=False) and not sub.name.startswith("."):
                                    dirs.append(sub.path)
                                    if len(dirs) >= 200: break
                        except OSError: pass
                    if len(dirs) >= 200: break
            except OSError: pass
        if len(dirs) >= 200: break
    dirs = sorted(set(os.path.abspath(x) for x in dirs if x and os.path.isdir(x)), key=lambda x: (x != current, x.lower()))[:200]
    print(json.dumps({"torrents": a.get("torrents", []), "download_dir": current, "destinations": dirs}))
elif action == "add":
    a = rpc("torrent-add", {"filename": value})
    item = a.get("torrent-added") or a.get("torrent-duplicate") or {}
    if not item: raise RuntimeError("Transmission la ikke til torrenten")
    print(json.dumps({"name": item.get("name", ""), "duplicate": "torrent-duplicate" in a}))
elif action == "set_dir":
    path = os.path.abspath(value)
    if not os.path.isabs(value) or not os.path.isdir(path): raise ValueError("nedlastingsmappen finnes ikke på NAS-en")
    rpc("session-set", {"download-dir": path})
    print(json.dumps({"download_dir": path}))
elif action in ("start", "stop", "remove"):
    tid = int(value)
    if tid < 1: raise ValueError("ugyldig torrent-ID")
    if action == "remove": rpc("torrent-remove", {"ids": [tid], "delete-local-data": False})
    else: rpc("torrent-%s" % ("start" if action == "start" else "stop"), {"ids": [tid]})
    print(json.dumps({"ok": True}))
else: raise ValueError("ukjent torrent-handling")
'''


def torrents():
    r = _run("python3 -c " + shlex.quote(_TORRENT_RPC_PY) + " list ''", timeout=30)
    if r.returncode != 0:
        msg = (r.stderr or r.stdout).strip()
        if "Connection refused" in msg or "URLError" in msg:
            raise RuntimeError("Transmission svarer ikke på NAS-en (kontroller at transmission-daemon kjører)")
        raise RuntimeError(msg[-500:] or "klarte ikke hente torrentlisten")
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise RuntimeError("ugyldig svar fra Transmission på NAS-en") from e


def torrent_action(action, value=""):
    if action not in ("add", "start", "stop", "remove", "set_dir"):
        raise ValueError("ukjent torrent-handling")
    value = str(value or "").strip()
    if action == "add":
        if len(value) > 2048 or not value.lower().startswith(("magnet:?", "http://", "https://")):
            raise ValueError("lim inn en magnetlenke eller en http/https-lenke til en torrent")
    elif action == "set_dir":
        if len(value) > 1024 or not value.startswith("/") or "\x00" in value:
            raise ValueError("skriv inn en absolutt mappebane på NAS-en")
    elif not value.isdigit() or not 1 <= int(value) <= 2**31 - 1:
        raise ValueError("ugyldig torrent-ID")
    cmd = "python3 -c " + shlex.quote(_TORRENT_RPC_PY) + " " + shlex.quote(action) + " " + shlex.quote(value)
    r = _run(cmd, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-500:] or "Transmission-handlingen feilet")
    try:
        result = json.loads(r.stdout)
    except ValueError as e:
        raise RuntimeError("ugyldig svar fra Transmission på NAS-en") from e
    if action == "add":
        return ("Torrenten finnes allerede: " if result.get("duplicate") else "Torrent lagt til: ") + result.get("name", "")
    if action == "set_dir":
        return "Nedlastingsmappe for nye torrenter er satt til " + result.get("download_dir", "")
    return {"start": "Torrent startet ✓", "stop": "Torrent satt på pause ✓",
            "remove": "Torrent fjernet fra listen. Nedlastede filer er beholdt ✓"}[action]




# ------------------------------------------------------------------ Handlinger
def service_action(name, action, password=None):
    if name not in ALLOWED_SERVICES:
        raise ValueError("ukjent tjeneste")
    if action not in SERVICE_ACTIONS:
        raise ValueError("ugyldig handling")
    r = _run_root(f"systemctl {action} {shlex.quote(name)}", password=password, timeout=45)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"kunne ikke {action} {name}")
    return f"{name}: {action} ✓"


def apt_check(password=None):
    r = _run_root("apt-get update", password=password, timeout=180)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "apt-get update feilet")
    return "Pakkelisten på NAS-en er oppdatert ✓"


def apt_upgrade(password=None):
    r = _run_root("DEBIAN_FRONTEND=noninteractive apt-get update && "
                  "DEBIAN_FRONTEND=noninteractive apt-get upgrade -y", password=password, timeout=900)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "oppdatering feilet")
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    return lines[-1] if lines else "Debian-oppdateringer er installert ✓"


def power(what, password=None):
    if what not in POWER_ACTIONS:
        raise ValueError("ugyldig strømhandling")
    r = _run_root(f"systemctl {what}", password=password, timeout=20)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"kunne ikke kjøre {what}")
    return "NAS-en starter på nytt …" if what == "reboot" else "NAS-en slår seg av …"


def wake():
    c = _require_cfg()
    mac = c.get("mac")
    if not mac:
        raise RuntimeError("kjenner ikke MAC-adressen ennå – oppdater NAS-status mens den er på først")
    import remote_extra
    remote_extra.send_wol(mac)
    return f"Wake-on-LAN sendt til {mac} ✓"


def journal_errors(lines=40, password=None):
    n = max(5, min(int(lines or 40), 200))
    r = _run_root(f"journalctl -p err -n {n} --no-pager", password=password, timeout=20)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke lese logg")
    return r.stdout.strip() or "Ingen feilmeldinger i journalen ✓"


_HEALTH_CHECK_PY = r'''
import json, shutil, subprocess

def run(args, timeout=20):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {"rc": r.returncode, "out": (r.stdout or "").strip(), "err": (r.stderr or "").strip()}
    except Exception as e:
        return {"rc": 1, "out": "", "err": str(e)}

result = {"filesystems": [], "disks": [], "failed_services": [], "samba": {},
          "packages": {}, "fstab": {}, "journal": ""}
df = run(["df", "-B1", "-P", "-T", "-x", "tmpfs", "-x", "devtmpfs", "-x", "squashfs", "-x", "overlay"])
if df["rc"] == 0:
    for line in df["out"].splitlines()[1:]:
        p = line.split()
        if len(p) >= 7:
            total, used, free = int(p[2]), int(p[3]), int(p[4])
            result["filesystems"].append({"mount": " ".join(p[6:]), "total": total, "used": used,
                                          "free": free, "pct": int(p[5].rstrip("%"))})
ls = run(["lsblk", "-J", "-b", "-o", "NAME,SIZE,TYPE,MODEL"])
if ls["rc"] == 0:
    try:
        for d in json.loads(ls["out"]).get("blockdevices", []):
            if d.get("type") != "disk" or d.get("name", "").startswith(("loop", "ram", "zram")):
                continue
            item = {"dev": "/dev/" + d["name"], "size": d.get("size"), "model": (d.get("model") or "").strip()}
            if shutil.which("smartctl"):
                sm = run(["smartctl", "-H", "-j", item["dev"]], 18)
                try:
                    sj = json.loads(sm["out"])
                    item["smart"] = sj.get("smart_status", {}).get("passed")
                    item["smart_error"] = sm["err"] if sm["rc"] and item["smart"] is None else ""
                except ValueError:
                    item["smart"] = None
                    item["smart_error"] = sm["err"] or sm["out"]
            else:
                item["smart"] = None
                item["smart_error"] = "smartctl mangler"
            result["disks"].append(item)
    except (ValueError, TypeError):
        pass
failed = run(["systemctl", "--failed", "--no-legend", "--plain"])
if failed["rc"] == 0:
    result["failed_services"] = [
        (line.split()[0][:-8] if line.split()[0].endswith(".service") else line.split()[0])
        for line in failed["out"].splitlines() if line.split()
    ]
result["samba"] = run(["testparm", "-s"], 15) if shutil.which("testparm") else {
    "rc": 127, "out": "", "err": "testparm mangler"}
result["packages"]["audit"] = run(["dpkg", "--audit"], 20)
result["packages"]["check"] = run(["apt-get", "check"], 45)
result["fstab"] = run(["findmnt", "--verify", "--verbose"], 20)
j = run(["journalctl", "-p", "err", "--since", "7 days ago", "-n", "100", "--no-pager"], 30)
result["journal"] = j["out"] or j["err"] or "Ingen feilmeldinger i journalen siste 7 dager."
print(json.dumps(result))
'''


def health_check(password=None):
    """Read-only helsesjekk av disker, plass, Samba, tjenester, pakker, mount-oppsett og journal."""
    r = _run_root(f"python3 -c {shlex.quote(_HEALTH_CHECK_PY)}", password=password, timeout=150)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "helsesjekken feilet")
    try:
        return json.loads(r.stdout)
    except ValueError as e:
        raise RuntimeError("ugyldig svar fra helsesjekken") from e


def repair_failed_services(names, password=None):
    """Restart bare kjente, feilende tjenester; SSH restartes aldri fra en aktiv SSH-sesjon."""
    repairable = sorted(set(names or []) & (set(ALLOWED_SERVICES) - {"ssh"}))
    if not repairable:
        return "Ingen trygge tjenestereparasjoner å kjøre."
    outcomes = []
    for name in repairable:
        r = _run_root(f"systemctl restart {shlex.quote(name)}", password=password, timeout=60)
        outcomes.append(f"{name}: {'startet på nytt ✓' if r.returncode == 0 else (r.stderr or r.stdout).strip() or 'feil'}")
    return "\n".join(outcomes)


_REPAIR_REPORTED_ISSUES_PY = r'''
import json, shutil, subprocess

def run(args, timeout=45):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {"rc": r.returncode, "out": (r.stdout or "").strip(), "err": (r.stderr or "").strip()}
    except Exception as e:
        return {"rc": 1, "out": "", "err": str(e)}

result = []
if shutil.which("netplan"):
    check = run(["netplan", "--debug", "generate"], 35)
    result.append(("Netplan kontroll", check))
    if check["rc"] == 0:
        result.append(("Nettverk ventetjeneste", run(["systemctl", "start", "systemd-networkd-wait-online.service"], 75)))
    else:
        result.append(("Nettverk ventetjeneste", {"rc": 125, "out": "Hoppet over fordi Netplan-kontrollen feilet.", "err": ""}))
else:
    result.append(("Netplan kontroll", {"rc": 127, "out": "", "err": "netplan-kommandoen finnes ikke."}))

if shutil.which("logrotate"):
    check = run(["logrotate", "-d", "/etc/logrotate.conf"], 35)
    result.append(("Logrotate kontroll", check))
    if check["rc"] == 0:
        result.append(("Logrotate", run(["systemctl", "start", "logrotate.service"], 60)))
    else:
        result.append(("Logrotate", {"rc": 125, "out": "Hoppet over fordi kontrollen fant feil.", "err": ""}))
else:
    result.append(("Logrotate kontroll", {"rc": 127, "out": "", "err": "logrotate-kommandoen finnes ikke."}))

result.append(("Diskkvoter", run(["systemctl", "start", "quotaon.service"], 45)))
if shutil.which("mount.cifs") or shutil.which("mount"):
    result.append(("CIFS-monteringer", run(["mount", "-a", "-t", "cifs"], 60)))
else:
    result.append(("CIFS-monteringer", {"rc": 127, "out": "", "err": "mount-kommandoen finnes ikke."}))

for name, info in result:
    print(name + "\t" + str(info["rc"]) + "\t" + (info["out"] or "") + "\t" + (info["err"] or ""))
nginx = run(["systemctl", "is-active", "nginx.service"])
print("Nginx\t" + str(nginx["rc"]) + "\t" + (nginx["out"] or "") + "\tHTTP 403 endres ikke automatisk; tilgangskontrollen kan være tilsiktet.")
failed = run(["systemctl", "--failed", "--no-legend", "--plain"])
print("Feilende tjenester etter forsøk\t" + str(failed["rc"]) + "\t" + (failed["out"] or "ingen") + "\t" + (failed["err"] or ""))
'''


def repair_reported_issues(password=None):
    """Forsøk avgrenset reparasjon av rapporterte NAS-feil; endrer ikke konfigurasjonsfiler."""
    r = _run_root(f"python3 -c {shlex.quote(_REPAIR_REPORTED_ISSUES_PY)}", password=password, timeout=360)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "reparasjonsforsøket feilet")
    return r.stdout.strip() or "Ingen reparasjonsresultater mottatt."


_CLEAR_LOGS_PY = r'''
import os, re, stat, subprocess, time

def run(args, timeout=30):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)

rot = run(["journalctl", "--rotate"])
if rot.returncode != 0:
    raise SystemExit((rot.stderr or rot.stdout).strip() or "journalctl --rotate feilet")
time.sleep(2)
vac = run(["journalctl", "--vacuum-time=1s"], 60)
if vac.returncode != 0:
    raise SystemExit((vac.stderr or vac.stdout).strip() or "journalctl --vacuum-time feilet")

truncated, removed, errors = 0, 0, []
logroot = "/var/log"
archive = re.compile(r"(?:\.\d+)(?:\.(?:gz|xz|zst|bz2))?$|\.(?:gz|xz|zst|bz2)$", re.I)
known_logs = {"syslog", "messages", "auth", "daemon", "kern", "user", "debug", "boot",
              "wtmp", "btmp", "lastlog", "faillog", "alternatives.log", "dpkg.log"}
def is_log_file(name):
    base = name.lower()
    if archive.search(base):
        base = archive.sub("", base)
    base = re.sub(r"\.\d+$", "", base)
    return (base in known_logs or base.endswith(".log") or base.startswith("log."))

for root, dirs, files in os.walk(logroot, topdown=True, followlinks=False):
    dirs[:] = [d for d in dirs if d != "journal" and not os.path.islink(os.path.join(root, d))]
    for name in files:
        if not is_log_file(name):
            continue
        path = os.path.join(root, name)
        try:
            info = os.lstat(path)
            if not stat.S_ISREG(info.st_mode):
                continue
            if archive.search(name):
                os.unlink(path)
                removed += 1
            else:
                fd = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
                try:
                    os.ftruncate(fd, 0)
                finally:
                    os.close(fd)
                truncated += 1
        except Exception as e:
            errors.append(path + ": " + str(e))

print("Systemd-journal: rotert og slettet eldre journalfiler.")
print("Loggfiler tømt: " + str(truncated))
print("Roterte/komprimerte loggfiler slettet: " + str(removed))
if errors:
    print("Filer som ikke kunne tømmes:\n" + "\n".join(errors[:30]))
'''


_CLEAR_JOURNAL_PY = r'''
import subprocess, time
rot = subprocess.run(["journalctl", "--rotate"], capture_output=True, text=True, timeout=30)
if rot.returncode != 0:
    raise SystemExit((rot.stderr or rot.stdout).strip() or "journalctl --rotate feilet")
time.sleep(2)
vac = subprocess.run(["journalctl", "--vacuum-time=1s"], capture_output=True, text=True, timeout=60)
if vac.returncode != 0:
    raise SystemExit((vac.stderr or vac.stdout).strip() or "journalctl --vacuum-time feilet")
print("Systemd-journalen er tømt. Nye meldinger blir logget som normalt.")
'''


def clear_system_error_log(password=None):
    """Tøm systemd-journalen som brukes som kilde for systemfeilloggen i Kontrollsenter."""
    r = _run_root(f"python3 -c {shlex.quote(_CLEAR_JOURNAL_PY)}", password=password, timeout=120)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke tømme systemfeilloggen")
    return r.stdout.strip() or "Systemfeilloggen er tømt."


def clear_all_logs(password=None):
    """Tøm systemd-journal og loggfiler under /var/log på NAS-en."""
    r = _run_root(f"python3 -c {shlex.quote(_CLEAR_LOGS_PY)}", password=password, timeout=150)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke tømme loggene")
    return r.stdout.strip() or "Loggtømming fullført."


def firewall_open_smb(password=None):
    r = _run_root("ufw allow Samba && ufw allow ssh && ufw status", password=password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "ufw feilet")
    return "Samba og SSH er åpnet i UFW ✓"


# ------------------------------------------------------------------ Samba-konfigurasjon & brukere
_SMB_EDIT_PY = r'''
import json, os, shutil, subprocess, sys

mode, payload = sys.argv[1], json.loads(sys.argv[2])
CONF = "/etc/samba/smb.conf"
BAK = "/etc/samba/smb.conf.ks-bak"
TMP = "/etc/samba/smb.conf.ks-tmp"

if not os.path.exists(CONF):
    raise SystemExit("/etc/samba/smb.conf finnes ikke")
if not os.path.exists(BAK):
    shutil.copy2(CONF, BAK)

lines = open(CONF, encoding="utf-8").read().splitlines()
sections = []
cur_name, cur_lines = None, []
for ln in lines:
    st = ln.strip()
    if st.startswith("[") and st.endswith("]") and not st.startswith(("#", ";")):
        sections.append((cur_name, cur_lines))
        cur_name = st[1:-1].strip()
        cur_lines = [ln]
    else:
        cur_lines.append(ln)
sections.append((cur_name, cur_lines))

target = payload["name"]
if mode == "delete":
    new_sec = [(n, ls) for n, ls in sections if n is None or n.lower() != target.lower()]
    if len(new_sec) == len(sections):
        raise SystemExit(f"Fant ikke delingen [{target}]")
elif mode == "set":
    path = payload["path"]
    os.makedirs(path, exist_ok=True)
    # Samba applies these share-level and per-user read/write rules together.
    ro = "yes" if payload.get("read_only") else "no"
    guest_only = bool(payload.get("guest_only"))
    guest = "yes" if (payload.get("guest_ok") or guest_only) and not payload.get("valid_users") else "no"
    block = [
        f"[{target}]",
        f"   path = {path}",
        "   browseable = yes",
        f"   read only = {ro}",
        f"   guest ok = {guest}",
        f"   guest only = {'yes' if guest_only else 'no'}",
        "   create mask = 0664",
        "   directory mask = 0775",
    ]
    if payload.get("valid_users"):
        block.insert(5, "   valid users = " + " ".join(payload["valid_users"]))
    if payload.get("write_users"):
        block.insert(6, "   write list = " + " ".join(payload["write_users"]))
    if payload.get("read_users"):
        block.insert(7, "   read list = " + " ".join(payload["read_users"]))
    if payload.get("invalid_users"):
        block.insert(8, "   invalid users = " + " ".join(payload["invalid_users"]))
    replaced = False
    new_sec = []
    for n, ls in sections:
        if n is not None and n.lower() == target.lower():
            new_sec.append((target, block))
            replaced = True
        else:
            new_sec.append((n, ls))
    if not replaced:
        new_sec.append((target, [""] + block))
else:
    raise SystemExit("ukjent modus")

with open(TMP, "w", encoding="utf-8") as f:
    f.write("\n".join(ln for _n, ls in new_sec for ln in ls).rstrip() + "\n")

r = subprocess.run(["testparm", "-s", TMP], capture_output=True, text=True)
if r.returncode != 0:
    os.unlink(TMP)
    raise SystemExit("ugyldig smb.conf: " + (r.stderr or r.stdout).strip())

os.replace(TMP, CONF)
subprocess.run(["systemctl", "reload", "smbd"], check=False)
print("OK")
'''


_SMB_PROTOCOL_PY = r'''
import json, os, re, shutil, subprocess, sys

minimum, maximum = json.loads(sys.argv[1])
CONF = "/etc/samba/smb.conf"
BAK = "/etc/samba/smb.conf.ks-bak"
TMP = "/etc/samba/smb.conf.ks-tmp"
if not os.path.exists(CONF):
    raise SystemExit("/etc/samba/smb.conf finnes ikke")
if not os.path.exists(BAK):
    shutil.copy2(CONF, BAK)
lines = open(CONF, encoding="utf-8").read().splitlines()
start = next((i for i, line in enumerate(lines) if line.strip().lower() == "[global]"), None)
if start is None:
    lines = ["[global]"] + lines
    start = 0
end = next((i for i in range(start + 1, len(lines))
            if lines[i].strip().startswith("[") and lines[i].strip().endswith("]")), len(lines))
for key, value in (("server min protocol", minimum), ("server max protocol", maximum)):
    pattern = re.compile(r"^\s*" + re.escape(key) + r"\s*=", re.I)
    matches = [i for i in range(start + 1, end) if pattern.match(lines[i])]
    if matches:
        lines[matches[0]] = f"   {key} = {value}"
        for i in reversed(matches[1:]):
            del lines[i]
            end -= 1
    else:
        lines.insert(end, f"   {key} = {value}")
        end += 1
with open(TMP, "w", encoding="utf-8") as f:
    f.write("\n".join(lines).rstrip() + "\n")
r = subprocess.run(["testparm", "-s", TMP], capture_output=True, text=True)
if r.returncode != 0:
    os.unlink(TMP)
    raise SystemExit("ugyldig smb.conf: " + (r.stderr or r.stdout).strip())
os.replace(TMP, CONF)
r = subprocess.run(["systemctl", "reload", "smbd"], capture_output=True, text=True)
if r.returncode != 0:
    raise SystemExit((r.stderr or r.stdout).strip() or "kunne ikke laste Samba på nytt")
print("OK")
'''


def _valid_share_name(name):
    n = str(name or "").strip()
    if not re.fullmatch(r"[\w .-]{1,60}", n) or n.lower() in ("global", "printers", "print$"):
        raise ValueError("ugyldig delingsnavn")
    return n


def set_smb_protocol(mode, password=None):
    """Set server SMB dialect limits. 'auto' restores modern SMB2-to-SMB3 negotiation."""
    protocols = {
        "auto": ("SMB2_02", "SMB3"),
        "1": ("NT1", "NT1"),
        "2": ("SMB2_02", "SMB2_10"),
        "3": ("SMB3_00", "SMB3_11"),
    }
    if mode not in protocols:
        raise ValueError("ukjent SMB-versjon")
    payload = json.dumps(protocols[mode])
    cmd = f"python3 -c {shlex.quote(_SMB_PROTOCOL_PY)} {shlex.quote(payload)}"
    r = _run_root(cmd, password=password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke endre SMB-versjon")
    labels = {"auto": "Automatisk (SMB 2–3)", "1": "SMB 1", "2": "SMB 2", "3": "SMB 3"}
    return f"SMB-protokoll er satt til {labels[mode]} ✓"


def save_share(name, path, read_only=False, guest_ok=False, password=None, valid_users=None, write_users=None,
               read_users=None, invalid_users=None, guest_only=False):
    name = _valid_share_name(name)
    path = str(path or "").strip()
    if not path.startswith("/") or ".." in path.split("/") or any(c in path for c in "\x00\r\n"):
        raise ValueError("mappestien må være en absolutt sti på NAS-en, f.eks. /srv/nas/Felles")
    users = [_valid_user(u) for u in (valid_users or [])]
    writers = [_valid_user(u) for u in (write_users or [])]
    readers = [_valid_user(u) for u in (read_users or [])]
    denied = [_valid_user(u) for u in (invalid_users or [])]
    if users and not set(writers).issubset(users):
        raise ValueError("skrivebrukere må være valgt som brukere av delingen")
    if users and not set(readers).issubset(users):
        raise ValueError("lesebrukere må være valgt som brukere av delingen")
    if not set(writers).isdisjoint(readers):
        raise ValueError("en bruker kan ikke ha både lese- og skrivetilgangsregler")
    payload = json.dumps({"name": name, "path": path, "read_only": bool(read_only),
                          "guest_ok": bool(guest_ok), "guest_only": bool(guest_only), "valid_users": users,
                          "write_users": writers, "read_users": readers, "invalid_users": denied})
    cmd = f"python3 -c {shlex.quote(_SMB_EDIT_PY)} set {shlex.quote(payload)}"
    r = _run_root(cmd, password=password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke lagre Samba-deling")
    return f"Delingen [{name}] er lagret og smbd lastet på nytt ✓"


def delete_share(name, password=None):
    name = _valid_share_name(name)
    payload = json.dumps({"name": name})
    cmd = f"python3 -c {shlex.quote(_SMB_EDIT_PY)} delete {shlex.quote(payload)}"
    r = _run_root(cmd, password=password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke slette Samba-deling")
    return f"Delingen [{name}] er fjernet og smbd lastet på nytt ✓"


def set_smb_user(user, smb_password, sudo_password=None):
    user = _valid_user(user)
    if not smb_password or "\n" in smb_password or "\r" in smb_password:
        raise ValueError("ugyldig SMB-passord")
    # Lag systembruker (uten skall-innlogging hvis den mangler) og sett Samba-passord via stdin
    pw_blob = f"{smb_password}\n{smb_password}\n"
    script = (
        f"id -u {shlex.quote(user)} >/dev/null 2>&1 || useradd -M -s /usr/sbin/nologin {shlex.quote(user)}; "
        f"smbpasswd -s -a {shlex.quote(user)}"
    )
    r = _run_root(script, password=sudo_password, stdin_data=pw_blob, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "kunne ikke lagre SMB-bruker")
    return f"Samba-bruker «{user}» er oppdatert ✓"


def set_share_password(name, path, user, smb_password, read_only=False, sudo_password=None):
    """Sett SMB-passord for en bruker og begrens delingen til den brukeren."""
    user = _valid_user(user)
    set_smb_user(user, smb_password, sudo_password)
    save_share(name, path, read_only=read_only, guest_ok=False, password=sudo_password,
               valid_users=[user])
    return f"Passord og tilgang for delingen [{name}] er lagret ✓"


def delete_smb_user(user, sudo_password=None):
    """Fjern Samba-påloggingen, men behold Linux-brukeren og filene dens."""
    user = _valid_user(user)
    r = _run_root(f"smbpasswd -x {shlex.quote(user)}", password=sudo_password, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"kunne ikke slette SMB-brukeren {user}")
    return f"SMB-brukeren «{user}» er slettet ✓ (Linux-brukeren og filene er beholdt)"

"""SSH-terminal til NAS-en: åpner et terminalvindu som er logget inn med en gang.

Brukernavn og NAS-adresse lagres i ~/.config/systemmonitor/nas_terminal.json. Passordet lagres aldri i klartekst:
Linux bruker nøkkelringen (libsecret / KWallet), Windows krypterer det med DPAPI (bare din Windows-bruker kan lese det).
Første gang brukes passordet til å legge inn en egen SSH-nøkkel på NAS-en – deretter logger terminalen inn med nøkkelen.
"""
import base64
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/nas_terminal.json")
KEY = os.path.expanduser("~/.config/systemmonitor/nas_terminal_id")
KNOWN = os.path.expanduser("~/.config/systemmonitor/nas_known_hosts")
DEFAULT_USER = "Waagan"
DEFAULT_HOST = "192.168.1.3"


# ------------------------------------------------------------------ innstillinger
def cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(c):
    import atomic_io
    atomic_io.write_json(CFG, c, indent=1, mode=0o600)


def user():
    return cfg().get("user") or DEFAULT_USER


def host():
    return cfg().get("host") or DEFAULT_HOST


def login():
    return f"{user()}@{host()}"


def _valid(u, h):
    if not re.fullmatch(r"[A-Za-z_][\w.-]{0,31}", u or ""):
        raise ValueError("ugyldig brukernavn")
    if not re.fullmatch(r"[\w.:-]{1,120}", h or ""):
        raise ValueError("ugyldig NAS-adresse")


def settings(new_user=None, new_host=None, password=None):
    """Lagre brukernavn/adresse og (valgfritt) passord. password="" sletter det lagrede passordet."""
    c = cfg()
    u, h = (new_user or user()).strip(), (new_host or host()).strip()
    if "@" in u and not new_host:                          # «Waagan@192.168.1.3» i ett felt
        u, h = u.split("@", 1)
    _valid(u, h)
    changed = (u, h) != (user(), host())
    c.update(user=u, host=h)
    if changed:
        c.pop("key_ok", None)
    _save(c)
    if password is not None:
        _pw_set(u, h, password)
        c = cfg()
        c.pop("key_ok", None)
        _save(c)
    return f"SSH-terminal: {u}@{h}" + (" · passord lagret 🔒" if password else "")


# ------------------------------------------------------------------ passord (aldri klartekst)
def _schema():
    import gi
    gi.require_version("Secret", "1")
    from gi.repository import Secret
    return Secret, Secret.Schema.new("no.waagan.Kontrollsenter.NasTerminal", Secret.SchemaFlags.NONE,
                                     {"host": Secret.SchemaAttributeType.STRING,
                                      "user": Secret.SchemaAttributeType.STRING})


def _dpapi(data, protect=True):
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]
    buf = ctypes.create_string_buffer(data, len(data))
    inp, out = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), BLOB()
    fn = ctypes.windll.crypt32.CryptProtectData if protect else ctypes.windll.crypt32.CryptUnprotectData
    if not fn(ctypes.byref(inp), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows kunne ikke kryptere passordet")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def _pw_set(u, h, pw):
    if IS_WIN:
        c = cfg()
        if pw:
            c["pw"] = base64.b64encode(_dpapi(pw.encode("utf-8"))).decode()
        else:
            c.pop("pw", None)
        _save(c)
        return
    Secret, schema = _schema()
    if pw:
        Secret.password_store_sync(schema, {"host": h, "user": u}, Secret.COLLECTION_DEFAULT,
                                   f"Kontrollsenter – SSH {u}@{h}", pw, None)
    else:
        Secret.password_clear_sync(schema, {"host": h, "user": u}, None)


def _pw_get():
    u, h = user(), host()
    try:
        if IS_WIN:
            v = cfg().get("pw")
            return _dpapi(base64.b64decode(v), protect=False).decode("utf-8") if v else None
        Secret, schema = _schema()
        return Secret.password_lookup_sync(schema, {"host": h, "user": u}, None)
    except Exception:  # noqa: BLE001
        return None


def has_password():
    return bool(_pw_get())


# ------------------------------------------------------------------ SSH-nøkkel
def _ssh():
    exe = shutil.which("ssh")
    if not exe and IS_WIN:
        p = os.path.expandvars(r"%SystemRoot%\System32\OpenSSH\ssh.exe")
        exe = p if os.path.exists(p) else None
    if not exe:
        raise RuntimeError("SSH mangler på denne PC-en")
    return exe


def _keypair():
    if not os.path.exists(KEY):
        os.makedirs(os.path.dirname(KEY), exist_ok=True)
        gen = shutil.which("ssh-keygen") or "ssh-keygen"
        subprocess.run([gen, "-q", "-t", "ed25519", "-N", "", "-C", "kontrollsenter-terminal", "-f", KEY],
                       check=True, capture_output=True, timeout=30)
    with open(KEY + ".pub", encoding="utf-8") as f:
        return f.read().strip()


def _target():
    """Adressen som svarer nå: hjemme, ellers NAS-ens Tailscale-adresse."""
    h = host()
    try:
        import lanupdate
        if h in (DEFAULT_HOST, "nas.local", "nas"):
            return lanupdate._away_host(h)
    except Exception:  # noqa: BLE001
        pass
    return h


def _base(h):
    return [_ssh(), "-i", KEY, "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", f"UserKnownHostsFile={KNOWN}", "-o", "ConnectTimeout=10"]


def key_works(h=None):
    if not os.path.exists(KEY):
        return False
    h = h or _target()
    r = subprocess.run(_base(h) + ["-o", "BatchMode=yes", f"{user()}@{h}", "true"], capture_output=True, timeout=25)
    return r.returncode == 0


def install_key(password=None):
    """Legg SSH-nøkkelen inn hos brukeren på NAS-en (logger inn én gang med passordet)."""
    pw = password or _pw_get()
    if not pw:
        raise RuntimeError("lagre passordet først (⚙)")
    pub = _keypair()
    h = _target()
    fd, askpass = tempfile.mkstemp(prefix="ks-ssh-ask-", suffix=".cmd" if IS_WIN else ".sh")
    with os.fdopen(fd, "w") as f:
        f.write("@echo off\r\necho %KS_SSH_PW%\r\n" if IS_WIN else '#!/bin/sh\nprintf "%s\\n" "$KS_SSH_PW"\n')
    os.chmod(askpass, stat.S_IRWXU)
    env = dict(os.environ, SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force", KS_SSH_PW=pw,
               DISPLAY=os.environ.get("DISPLAY", ":0"))
    cmd = ("umask 077; mkdir -p ~/.ssh; read -r K; touch ~/.ssh/authorized_keys; "
           "grep -qxF \"$K\" ~/.ssh/authorized_keys || echo \"$K\" >> ~/.ssh/authorized_keys")
    try:
        r = subprocess.run(_base(h) + ["-o", "PreferredAuthentications=password,keyboard-interactive",
                                       "-o", "PubkeyAuthentication=no", f"{user()}@{h}", cmd],
                           input=pub + "\n", capture_output=True, text=True, timeout=40, env=env)
    finally:
        try:
            os.unlink(askpass)
        except OSError:
            pass
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip().splitlines()
        e = err[-1] if err else "ukjent feil"
        if "Permission denied" in e:
            raise RuntimeError(f"NAS-en godtok ikke {user()} med det passordet (finnes brukeren?)")
        raise RuntimeError("fikk ikke kontakt med NAS-en: " + e)
    c = cfg()
    c["key_ok"] = f"{user()}@{host()}"
    _save(c)
    return True


# ------------------------------------------------------------------ terminalvinduet
def _terminal(argv):
    if IS_WIN:
        wt = shutil.which("wt")
        if wt:
            return subprocess.Popen([wt, "new-tab", "--title", "NAS"] + argv)
        return subprocess.Popen(["cmd", "/c", "start", "NAS (SSH)"] + argv)
    desk = (os.environ.get("XDG_CURRENT_DESKTOP") or "").lower()
    order = [("konsole", ["-e"]), ("ptyxis", ["--"]), ("kgx", ["--"]), ("gnome-terminal", ["--"]),
             ("xfce4-terminal", ["-x"]), ("kitty", []), ("alacritty", ["-e"]), ("foot", []),
             ("wezterm", ["start", "--"]), ("xterm", ["-e"])]
    if "gnome" in desk:
        order.sort(key=lambda t: t[0] not in ("ptyxis", "kgx", "gnome-terminal"))
    for exe, pre in order:
        path = shutil.which(exe)
        if path:
            return subprocess.Popen([path] + pre + argv, start_new_session=True)
    raise RuntimeError("fant ingen terminal (installer f.eks. Konsole eller Ptyxis)")


def open_terminal():
    """Åpne terminalen logget inn. Returnerer en kort beskjed."""
    h = _target()
    note = ""
    if not key_works(h):
        if _pw_get():
            install_key()                                   # kaster med forklaring hvis passord/bruker er feil
            note = " (SSH-nøkkel lagt inn – neste gang uten passord)"
        else:
            _terminal([_ssh(), "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN}",
                       f"{user()}@{h}"])
            return f"Terminal åpnet for {user()}@{h} – skriv passordet (lagre det under ⚙ for automatisk innlogging)"
    _terminal(_base(h) + ["-t", f"{user()}@{h}"])
    return f"Terminal åpnet: {user()}@{h}{note}"


def info():
    return {"user": user(), "host": host(), "login": login(), "password": has_password(),
            "url": f"ssh://{user()}@{host()}"}

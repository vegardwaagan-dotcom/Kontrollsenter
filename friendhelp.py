"""Fjernhjelp mellom venner: en venn kan hente feilsøkingsrapporten din og kjøre faste rettinger – med ditt ja.

Sikkerhet (PC-en som får hjelp):
  * av som standard – slås på under PC-er utenfor hjemmet › «La venner hjelpe meg»
  * bare fra vennelista (samme vennekode og adressesjekk som chatten)
  * første forespørsel fra en venn spør på skjermen: «Vegard vil hjelpe deg – tillat i 1 time?»
  * bare faste handlinger (FIXES) – aldri vilkårlige kommandoer. Rettinger som trenger root spør om passordet ditt
  * alt som skjer, logges (og vises som varsel)
"""
import json
import os
import platform
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/vennehjelp.json")
SESSION = 3600                    # så lenge et ja gjelder
_OK = {}                          # venn -> godkjent til (tid)
_ASK = threading.Lock()

# faste rettinger: navn -> (tittel, funksjon som returnerer (ok, tekst))
def _fix_sleep():
    import sleepfix
    return sleepfix.fix()


def _fix_firewall():
    if IS_WIN:
        import chatvc
        chatvc._FW["asked"] = False
        chatvc._ensure_firewall()
        return True, chatvc._FW["msg"] or "Brannmuren er sjekket"
    import firewall
    return True, firewall.open_ports(None, "Kontrollsenter (chat, tale og mobilappen)")


def _fix_syscheck():
    import syscheck
    res = syscheck.run_all(show=False)
    fixable = [r for r in res if getattr(r, "root_cmds", None) and getattr(r, "level", "ok") != "ok"]
    if not fixable:
        return True, "Systemsjekken fant ingenting å rette"
    ok, msg = syscheck.run_root(fixable)
    return ok, (f"Rettet {len(fixable)} ting fra systemsjekken" if ok else f"Feilet: {msg}")


def _fix_update():
    import tools
    ok, msg = tools.do_update()
    return ok, str(msg or "Oppdatert")


FIXES = {
    "sleep": ("Fiks ventemodus og dvale", _fix_sleep),
    "firewall": ("Åpne brannmuren for Kontrollsenter (chat, tale, mobilappen)", _fix_firewall),
    "syscheck": ("Kjør systemsjekken og rett det den finner", _fix_syscheck),
    "update": ("Oppdater Kontrollsenter", _fix_update),
}


def cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            return {"on": False, **json.load(f)}
    except (OSError, ValueError):
        return {"on": False}


def set_on(on):
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    with open(CFG, "w", encoding="utf-8") as f:
        json.dump({**cfg(), "on": bool(on)}, f)


def _log(text):
    try:
        import applog
        applog.log.info("Vennehjelp: %s", text)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------------------------------------------
# PC-en som får hjelp
# ---------------------------------------------------------------------------------------------------------------
def _tail(path, n=200):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return "".join(f.readlines()[-n:])
    except OSError:
        return ""


def _run(cmd, t=30):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace",
                           **({"creationflags": 0x08000000} if IS_WIN else {}))
        return (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)


def report():
    """Feilsøkingsrapporten: system, Kontrollsenter-loggen, krasj, ventemodus/dvale og feil fra systemloggen."""
    import applog
    out = {"pc": platform.node(), "t": time.time()}
    try:
        out["version"] = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "VERSION")).read().strip()
    except OSError:
        out["version"] = "?"
    osr = ""
    if not IS_WIN:
        try:
            osr = re.search(r'PRETTY_NAME="?([^"\n]+)', open("/etc/os-release").read()).group(1)
        except (OSError, AttributeError):
            pass
    out["system"] = f"{osr or platform.platform()} · kjerne {platform.release()} · Python {platform.python_version()}"
    if not IS_WIN:
        out["desktop"] = f"{os.environ.get('XDG_CURRENT_DESKTOP', '?')} ({os.environ.get('XDG_SESSION_TYPE', '?')})"
        out["gpu"] = _run(["sh", "-c", "lspci -nnk | grep -A3 -Ei 'vga|3d|display'"], 15)[-1500:]
    log_dir = os.path.dirname(applog.LOG_FILE)
    out["logg"] = _tail(applog.LOG_FILE, 250)
    out["krasj"] = _tail(os.path.join(log_dir, "krasj.txt"), 80)
    try:
        import sleepfix
        out["ventemodus"] = sleepfix.report_text(sleepfix.diagnose())
    except Exception as e:  # noqa: BLE001
        out["ventemodus"] = f"(feilet: {e})"
    if not IS_WIN:
        out["systemfeil"] = _run(["journalctl", "-b", "-p", "err", "--no-pager", "-q", "-n", "120"], 30)[-12000:]
        out["forrige_oppstart"] = _run(["journalctl", "-b", "-1", "-p", "warning", "--no-pager", "-q", "-n", "60"],
                                       30)[-8000:]
        out["tjenester_feilet"] = _run(["systemctl", "--failed", "--no-legend", "--no-pager"], 10)
    else:
        out["systemfeil"] = _run(["powershell", "-NoProfile", "-Command",
                                  "Get-WinEvent -FilterHashtable @{LogName='System';Level=1,2} -MaxEvents 60 | "
                                  "Format-List TimeCreated,ProviderName,Message | Out-String -Width 200"], 60)[-12000:]
    try:
        import syscheck
        res = syscheck.run_all(show=False)
        out["systemsjekk"] = "\n".join(f"{getattr(r, 'level', '?'):5} {getattr(r, 'title', r)}" for r in res)[:6000]
    except Exception as e:  # noqa: BLE001
        out["systemsjekk"] = f"(feilet: {e})"
    out["rettinger"] = {k: v[0] for k, v in FIXES.items()}
    return out


def _approve(friend, what, win):
    """Spør på skjermen (én gang per time per venn). Venter på svaret fra GTK-tråden."""
    if time.time() < _OK.get(friend, 0):
        return True
    with _ASK:
        if time.time() < _OK.get(friend, 0):
            return True
        ans = {"v": None}
        ev = threading.Event()

        def ask():
            try:
                from gi.repository import Adw
                dlg = Adw.AlertDialog(heading=f"{friend} vil hjelpe deg",
                                      body=f"{friend} ber om å {what}.\n\nTillater du det, kan {friend} den neste timen "
                                           "hente feilsøkingsrapporten (logger og systeminfo) og be om faste rettinger "
                                           "– du blir spurt om passordet ditt før noe endres.")
                dlg.add_response("nei", "Nei")
                dlg.add_response("ja", "Tillat i 1 time")
                dlg.set_response_appearance("ja", Adw.ResponseAppearance.SUGGESTED)
                dlg.set_default_response("nei")

                def resp(_d, r):
                    ans["v"] = r == "ja"
                    ev.set()
                dlg.connect("response", resp)
                if win is not None:
                    win.present()
                dlg.present(win)
            except Exception:  # noqa: BLE001
                ans["v"] = False
                ev.set()
            return False
        from gi.repository import GLib
        GLib.idle_add(ask)
        ev.wait(120)
        if ans["v"]:
            _OK[friend] = time.time() + SESSION
            _log(f"{friend} fikk lov til å hjelpe i 1 time")
            return True
        _log(f"{friend} fikk ikke lov ({'nei' if ans['v'] is False else 'ingen svar'})")
        return False


def handle(body, src_ip, win=None):
    """POST /api/friend/help fra en venn. Returnerer svar-dict – kaster PermissionError ved nei."""
    import friends
    f = next((x for x in friends.cfg()["friends"] if x.get("addr") == src_ip or src_ip in friends.addrs(x)), None)
    if not f:
        raise PermissionError("du står ikke i vennelista til denne PC-en")
    if not cfg().get("on"):
        raise PermissionError(f"{platform.node()} har ikke slått på «La venner hjelpe meg» "
                              "(PC-er utenfor hjemmet i Kontrollsenter)")
    op = str(body.get("op") or "")
    who = f["name"]
    if op == "report":
        if not _approve(who, "se feilsøkingsrapporten din", win):
            raise PermissionError(f"{platform.node()} sa nei (eller svarte ikke)")
        _log(f"{who} hentet feilsøkingsrapporten")
        return {"ok": True, "report": report()}
    if op.startswith("fix:") and op[4:] in FIXES:
        title, fn = FIXES[op[4:]]
        if not _approve(who, f"kjøre «{title}»", win):
            raise PermissionError(f"{platform.node()} sa nei (eller svarte ikke)")
        _log(f"{who} kjører «{title}»")
        try:
            ok, msg = fn()
        except Exception as e:  # noqa: BLE001
            ok, msg = False, str(e)
        _log(f"«{title}»: {'OK' if ok else 'feilet'} – {msg}")
        return {"ok": bool(ok), "msg": str(msg)}
    raise ValueError("ukjent forespørsel")


# ---------------------------------------------------------------------------------------------------------------
# PC-en som hjelper
# ---------------------------------------------------------------------------------------------------------------
def request(friend_name, op, timeout=300):
    """Be en venn om rapporten («report») eller en retting («fix:sleep» …). Venter på at vennen svarer ja/nei."""
    import friends
    f = next((x for x in friends.cfg()["friends"] if x["name"].lower() == friend_name.lower()), None)
    if not f:
        raise ValueError(f"fant ikke {friend_name} i vennelista")
    last = None
    for a in friends.addrs(f)[:4]:
        url = f"http://{a}:{f.get('port', 27100)}/api/friend/help?k=" + urllib.parse.quote(f["key"])
        req = urllib.request.Request(url, data=json.dumps({"op": op}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "Kontrollsenter"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            try:
                msg = json.load(e).get("error")
            except Exception:  # noqa: BLE001
                msg = None
            raise RuntimeError(msg or f"HTTP {e.code}") from e
        except Exception as e:  # noqa: BLE001
            last = e
    raise RuntimeError(f"{friend_name} svarer ikke ({last})")


def report_text(r):
    """Rapporten som lesbar tekst."""
    parts = [f"=== {r.get('pc')} · Kontrollsenter {r.get('version')} · {time.strftime('%d.%m %H:%M', time.localtime(r.get('t', 0)))}",
             r.get("system", ""), r.get("desktop", "")]
    for k, title in (("tjenester_feilet", "Tjenester som har feilet"), ("systemsjekk", "Systemsjekk"),
                     ("ventemodus", "Ventemodus og dvale"), ("krasj", "Kontrollsenter – krasj"),
                     ("logg", "Kontrollsenter – logg (siste)"), ("systemfeil", "Systemloggen – feil denne oppstarten"),
                     ("forrige_oppstart", "Forrige oppstart – advarsler"), ("gpu", "Skjermkort")):
        if r.get(k):
            parts += ["", f"--- {title} ---", str(r[k]).strip()]
    return "\n".join(p for p in parts if p is not None)


if __name__ == "__main__":
    # python3 friendhelp.py <venn> report|fix:<navn>
    name, op = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "report"
    res = request(name, op)
    print(report_text(res["report"]) if op == "report" and res.get("report") else json.dumps(res, ensure_ascii=False))

"""Automatisk start ved innlogging – minimert – for faste programmer.

Hvert program får én oppstartsfil laget av Kontrollsenter. Andre oppstartsfiler for samme
program (laget av programmet selv eller tidligere) skrus av med Hidden=true (en kopi tas
vare på som .bak), slik at ingenting starter to ganger eller med vindu.
"""
import glob
import os
import re
import shutil
import subprocess
import sys
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gtk  # noqa: E402

AUTOSTART = os.path.expanduser("~/.config/autostart")


def _q(path):
    """Sti i Exec= (desktop-standarden godtar bare doble anførselstegn)."""
    return f'"{path}"' if re.search(r"[\s\"'\\$`]", path) else path


def _flatpak(app):
    try:
        return subprocess.run(["flatpak", "info", app], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _trcc():
    try:
        import deps
        return deps.find_trcc()
    except Exception:  # noqa: BLE001
        return shutil.which("trcc")


def _battlenet_icon():
    """Ikonet fra Lutris-snarveien til Battle.net (originalikonet), ellers et vanlig spillikon."""
    for f in glob.glob(os.path.expanduser("~/.local/share/applications/*.desktop")):
        try:
            txt = open(f, errors="replace").read()
        except OSError:
            continue
        if re.search(r"^Name=Battle\.net", txt, re.M):
            m = re.search(r"^Icon=(.+)$", txt, re.M)
            if m:
                return m.group(1).strip()
    return "applications-games"


def _battlenet_exec():
    """Finn Lutris-snarveien til Battle.net (meny, skrivebord)."""
    dirs = [os.path.expanduser("~/.local/share/applications"), os.path.expanduser("~/Desktop"),
            os.path.expanduser("~/Skrivebord")]
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5).stdout.strip()
        if out:
            dirs.append(out)
    except (OSError, subprocess.SubprocessError):
        pass
    for d in dirs:
        for f in glob.glob(os.path.join(d, "*.desktop")):
            try:
                txt = open(f, errors="replace").read()
            except OSError:
                continue
            if re.search(r"^Name=Battle\.net", txt, re.M):
                m = re.search(r"^Exec=(.+)$", txt, re.M)
                if m:
                    return m.group(1).strip()
    return None


def apps():
    """Liste over programmene: nøkkel, navn, ikon, kommando (minimert) eller None, merknad, matcher."""
    trcc = _trcc()
    steam = ("/usr/bin/bazzite-steam -silent" if os.path.exists("/usr/bin/bazzite-steam") else
             "steam -silent" if shutil.which("steam") else
             "flatpak run com.valvesoftware.Steam -silent" if _flatpak("com.valvesoftware.Steam") else None)
    discord = ("flatpak run com.discordapp.Discord --start-minimized" if _flatpak("com.discordapp.Discord") else
               "discord --start-minimized" if shutil.which("discord") else None)
    solaar = ("flatpak run io.github.pwr_solaar.solaar --window=hide" if _flatpak("io.github.pwr_solaar.solaar") else
              "solaar --window=hide" if shutil.which("solaar") else None)
    openrgb = ("flatpak run org.openrgb.OpenRGB --startminimized --server --noautoconnect --profile Systemmonitor"
               if _flatpak("org.openrgb.OpenRGB") else
               "openrgb --startminimized --server --noautoconnect --profile Systemmonitor" if shutil.which("openrgb")
               else None)
    bnet = _battlenet_exec()
    me = f"{_q(sys.executable or '/usr/bin/python3')} {_q(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'systemmonitor.py'))} --hidden"
    return [
        ("systemmonitor", "Kontrollsenter", "no.waagan.Systemmonitor", me,
         "Starter skjult med ikon i systemstatusfeltet, så overlay, vifter og varsler virker fra start.",
         r"systemmonitor\.py", r"^Kontrollsenter$"),
        ("steam", "Steam", "steam", steam, "Starter i systemstatusfeltet (-silent).", r"steam", r"steam"),
        ("discord", "Discord", "com.discordapp.Discord", discord, "Starter minimert i systemstatusfeltet.",
         r"discord", r"discord"),
        ("battlenet", "Battle.net", _battlenet_icon(), f"sh -c 'sleep 15; {bnet}'" if bnet else None,
         "Starter via Lutris 15 sek etter innlogging. For å starte den minimert: Battle.net → Innstillinger → "
         "Program → «Start Battle.net minimert».", r"battle\.net|rungameid", r"battle"),
        ("solaar", "Solaar", "io.github.pwr_solaar.solaar", solaar, "Starter uten vindu (--window=hide).",
         r"solaar", r"solaar"),
        ("openrgb", "OpenRGB", "org.openrgb.OpenRGB", openrgb,
         "Starter minimert og legger inn RGB-profilen fra RGB-fanen.", r"openrgb", r"openrgb"),
        ("trcc", "TRCC (CPU-skjerm)", "trcc",
         f"sh -c '{trcc} daemon & sleep 4; {trcc} display resume'" if trcc else None,
         "Starter tjenesten uten vindu, så kjølerskjermen viser temaet ditt.", r"trcc", r"trcc"),
    ]


# Filnavn: TRCC og OpenRGB deler fil med CPU-skjerm- og RGB-fanen
OWN = {"trcc": "systemmonitor-trcc.desktop", "openrgb": "systemmonitor-openrgb.desktop"}


def own_file(key):
    return os.path.join(AUTOSTART, OWN.get(key, f"systemmonitor-autostart-{key}.desktop"))


def _entries(exec_rx, name_rx):
    """Alle oppstartsfiler i ~/.config/autostart som gjelder programmet."""
    out = []
    for f in glob.glob(os.path.join(AUTOSTART, "*.desktop")):
        try:
            txt = open(f, errors="replace").read()
        except OSError:
            continue
        head = txt.split("\n[", 1)[0]                     # bare [Desktop Entry]-delen
        ex = re.search(r"^Exec=(.*)$", head, re.M)
        nm = re.search(r"^Name=(.*)$", head, re.M)
        if (ex and re.search(exec_rx, ex.group(1), re.I)) or (nm and re.search(name_rx, nm.group(1), re.I)
                                                            and re.search(name_rx, os.path.basename(f), re.I)):
            hidden = bool(re.search(r"^Hidden=true", head, re.M | re.I)) or \
                bool(re.search(r"^X-GNOME-Autostart-enabled=false", head, re.M | re.I))
            out.append({"file": f, "exec": ex.group(1) if ex else "", "hidden": hidden})
    return out


def status(app):
    key, _n, _i, cmd, _note, exec_rx, name_rx = app
    ents = [e for e in _entries(exec_rx, name_rx)]
    active = [e for e in ents if not e["hidden"]]
    own = own_file(key)
    minimized = all(e["file"] == own or re.search(r"-silent|--start-?minimized|--window=hide|daemon|--server|--hidden",
                                                  e["exec"]) for e in active)
    return {"on": bool(active), "count": len(active), "minimized": minimized, "others": [
        e for e in active if e["file"] != own]}


def _hide(path):
    txt = open(path, errors="replace").read()
    if re.search(r"^Hidden=true", txt, re.M):
        return
    bak = path + ".bak"
    if not os.path.exists(bak):
        with open(bak, "w") as f:
            f.write(txt)
    head, sep, rest = txt.partition("\n[")
    head = head.rstrip("\n") + "\nHidden=true\n"
    with open(path, "w") as f:
        f.write(head + (("[" + rest) if sep else ""))


def enable(app):
    key, name, icon, cmd, _note, exec_rx, name_rx = app
    if not cmd:
        raise RuntimeError(f"{name} er ikke installert")
    os.makedirs(AUTOSTART, exist_ok=True)
    own = own_file(key)
    for e in _entries(exec_rx, name_rx):
        if e["file"] != own and not e["hidden"]:
            _hide(e["file"])
    with open(own, "w") as f:
        f.write("[Desktop Entry]\nType=Application\n"
                f"Name={name} (automatisk start fra Kontrollsenter)\n"
                f"Exec={cmd}\nIcon={icon}\nTerminal=false\nX-GNOME-Autostart-enabled=true\n"
                "X-KDE-autostart-after=panel\n")
    _after_change()


def _after_change():
    """Hyprland leser ikke ~/.config/autostart – oppdater Kontrollsenter sin Hyprland-fil med en gang."""
    try:
        import desktop
        if desktop.is_hypr():
            desktop.hypr_setup()
    except Exception:  # noqa: BLE001
        pass


def disable(app):
    key, _name, _icon, _cmd, _note, exec_rx, name_rx = app
    own = own_file(key)
    if os.path.exists(own):
        os.remove(own)
    for e in _entries(exec_rx, name_rx):
        if not e["hidden"]:
            _hide(e["file"])
    _after_change()


# --------------------------------------------------------------------------
# «Sjekk automatisk start»: hva skjedde ved siste innlogging (KDE/GNOME kjører oppstartsfilene via systemd)
# --------------------------------------------------------------------------
def _sh(cmd, t=10):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def unit_name(key):
    base = os.path.basename(own_file(key))[:-len(".desktop")]
    code, out = _sh(["systemd-escape", base])
    esc = out.strip() if code == 0 and out.strip() else base.replace("-", "\\x2d")
    return f"app-{esc}@autostart.service"


def diagnose(key="systemmonitor"):
    """Returnerer (ok, tekst) – kort forklaring for brukeren + detaljer som kan kopieres og sendes."""
    app = next((a for a in apps() if a[0] == key), None)
    if not app:
        return False, "Ukjent program"
    import desktop
    lines, ok = [], True
    st = status(app)
    own = own_file(key)
    lines.append(f"Skrivebord: {desktop.name()} ({os.environ.get('XDG_SESSION_TYPE', '?')})")
    lines.append(f"Oppstartsfil: {own} – " + ("finnes" if os.path.exists(own) else "FINNES IKKE"))
    if not st["on"]:
        ok = False
        lines.append("Automatisk start er AV (eller skrudd av i systeminnstillingene: Hidden=true)")
    try:
        ex = re.search(r"^Exec=(.*)$", open(own, encoding="utf-8").read(), re.M)
        lines.append(f"Kommando: {ex.group(1) if ex else '?'}")
        script = re.search(r"(\S+systemmonitor\.py)", (ex.group(1) if ex else "").replace('"', ""))
        if script and not os.path.exists(script.group(1)):
            ok = False
            lines.append("  → kommandoen peker til en plassering som ikke finnes – trykk «Reparer»")
        if ex:
            first = ex.group(1).split('"')[1] if ex.group(1).startswith('"') else ex.group(1).split()[0]
            if not (shutil.which(first) or os.path.exists(first)):
                ok = False
                lines.append(f"  → finner ikke {first}")
    except OSError:
        pass
    if desktop.kind() == "hyprland":
        lines.append("Hyprland: " + ("Kontrollsenter-fila leses inn ✓" if desktop.hypr_sourced()
                                     else "Kontrollsenter-fila leses IKKE inn av hyprland-oppsettet"))
        ok = ok and desktop.hypr_sourced()
    code, out = _sh(["systemctl", "--user", "show", unit_name(key), "-p", "LoadState,ActiveState,Result,"
                     "ExecMainStatus,ExecMainStartTimestamp,ExecMainExitTimestamp,InvocationID"])
    props = dict(ln.split("=", 1) for ln in out.splitlines() if "=" in ln)
    if props.get("LoadState") == "loaded":
        started = props.get("ExecMainStartTimestamp") or ""
        lines.append(f"Ved innlogging: {props.get('ActiveState')} · resultat {props.get('Result')} · "
                     f"avslutningskode {props.get('ExecMainStatus')}")
        lines.append(f"  startet: {started or 'aldri'}" + (f" · stoppet: {props['ExecMainExitTimestamp']}"
                                                           if props.get("ExecMainExitTimestamp") else ""))
        if not started:
            ok = False
            lines.append("  → systemet startet den ikke ved siste innlogging")
        elif props.get("Result") not in ("success", None) or props.get("ExecMainStatus") not in ("0", None, ""):
            ok = False
            lines.append("  → den krasjet ved oppstart – se loggen under")
        inv = props.get("InvocationID")
        jcmd = ["journalctl", "--user", "--no-pager", "-o", "short", "-n", "25"]
        jcmd += [f"_SYSTEMD_INVOCATION_ID={inv}"] if inv else ["-u", unit_name(key)]
        code, jo = _sh(jcmd)
        bad = [ln for ln in jo.splitlines() if re.search(r"Traceback|Error|error|Feil|feil|Killed|signal|"
                                                          r"No module|cannot open|Failed", ln)]
        if bad:
            lines.append("Logg ved innlogging:")
            lines += ["  " + ln[-220:] for ln in bad[-12:]]
    elif desktop.kind() in ("kde", "gnome"):
        lines.append("systemd har ingen oppstartsenhet for den ennå (lages ved neste innlogging)")
    try:
        import applog
        kp = os.path.join(os.path.dirname(applog.LOG_FILE), "krasj.txt")
        if os.path.getsize(kp) > 0:
            lines.append(f"Siste krasj ({time.strftime('%d.%m %H:%M', time.localtime(os.path.getmtime(kp)))}):")
            lines += ["  " + ln for ln in open(kp, encoding="utf-8", errors="replace").read().strip().splitlines()[-8:]]
    except OSError:
        pass
    return ok, "\n".join(lines)


def repair(key="systemmonitor"):
    app = next((a for a in apps() if a[0] == key), None)
    if not app:
        raise RuntimeError("ukjent program")
    enable(app)
    _sh(["systemctl", "--user", "daemon-reload"], 20)           # lag oppstartsenheten på nytt fra fila
    return "Automatisk start er satt opp på nytt ✓ – logg ut og inn igjen for å prøve"


# --------------------------------------------------------------------------
class AutostartPage(Gtk.ScrolledWindow):
    def __init__(self):
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(4)
        self.set_child(Adw.Clamp(maximum_size=__import__("theme").PAGE_WIDTH, child=box))
        intro = Gtk.Label(label="Velg hvilke programmer som skal starte av seg selv – minimert – når du "
                                "logger inn.", xalign=0, wrap=True)
        intro.add_css_class("dim-label")
        box.append(intro)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        box.append(self.list)
        self.status = Gtk.Label(xalign=0, wrap=True)
        box.append(self.status)
        self.build()

    def build(self):
        while (c := self.list.get_first_child()):
            self.list.remove(c)
        self._quiet = True
        import hardware
        hw = hardware.present()
        needs = {"openrgb": "rgb", "solaar": "logitech", "trcc": "lcd"}   # bare når utstyret finnes
        for app in apps():
            key, name, icon, cmd, note, _e, _n = app
            if key in needs and not hw[needs[key]]:
                continue
            st = status(app)
            row = Gtk.Box(spacing=12)
            for side, v in (("top", 10), ("bottom", 10), ("start", 12), ("end", 12)):
                getattr(row, f"set_margin_{side}")(v)
            img = Gtk.Image.new_from_icon_name(icon)
            img.set_pixel_size(32)
            row.append(img)
            mid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
            t = Gtk.Label(label=name, xalign=0)
            t.add_css_class("heading")
            mid.append(t)
            if not cmd:
                sub = "Ikke installert"
            elif st["on"] and not st["minimized"]:
                sub = "Starter med vindu nå – slå av og på igjen for å starte minimert"
            elif st["on"] and st["count"] > 1:
                sub = f"Starter {st['count']} ganger nå – slå av og på igjen for å rydde opp"
            else:
                sub = note
            d = Gtk.Label(label=sub, xalign=0, wrap=True)
            d.add_css_class("caption")
            d.add_css_class("dim-label")
            if cmd and st["on"] and (not st["minimized"] or st["count"] > 1):
                d.remove_css_class("dim-label")
                d.add_css_class("warning")
            mid.append(d)
            row.append(mid)
            if key == "systemmonitor" and cmd:
                chk = Gtk.Button(label="Sjekk", valign=Gtk.Align.CENTER,
                                 tooltip_text="Sjekk hva som skjedde med automatisk start ved siste innlogging")
                chk.add_css_class("flat")
                chk.connect("clicked", lambda *_: self._check())
                row.append(chk)
            sw = Gtk.Switch(active=st["on"], valign=Gtk.Align.CENTER, sensitive=bool(cmd))
            sw.connect("notify::active", self._toggled, app)
            row.append(sw)
            self.list.append(row)
        self._quiet = False

    def _check(self):
        ok, txt = diagnose("systemmonitor")
        dlg = Adw.AlertDialog(heading="Automatisk start ser riktig ut ✓" if ok else "Automatisk start har et problem",
                              body="Send gjerne teksten under til den som hjelper deg (Kopier).")
        lab = Gtk.Label(label=txt, xalign=0, wrap=True, selectable=True)
        lab.add_css_class("monospace")
        lab.add_css_class("caption")
        dlg.set_extra_child(Gtk.ScrolledWindow(child=lab, min_content_height=220, max_content_height=420,
                                               propagate_natural_height=True))
        dlg.add_response("kopier", "Kopier")
        dlg.add_response("reparer", "Reparer")
        dlg.add_response("ok", "Lukk")
        dlg.set_response_appearance("reparer", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")

        def resp(_d, r):
            if r == "kopier":
                self.get_display().get_clipboard().set(txt)
                self.status.set_label("Kopiert ✓")
            elif r == "reparer":
                try:
                    self.status.set_label(repair("systemmonitor"))
                except Exception as e:  # noqa: BLE001
                    self.status.set_label(f"Feil: {e}")
                self.build()
        dlg.connect("response", resp)
        dlg.present(self.get_root())

    def _toggled(self, sw, _p, app):
        if self._quiet:
            return
        try:
            (enable if sw.get_active() else disable)(app)
            self.status.set_label(f"{app[1]}: " + ("starter automatisk (minimert) ✓" if sw.get_active()
                                                    else "starter ikke automatisk lenger ✓"))
        except Exception as e:  # noqa: BLE001
            self.status.set_label(f"Feil: {e or type(e).__name__}")
        self.build()

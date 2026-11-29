"""UI-fanen «Styring (Debian 12)» under NAS-disken: SSH-oppsett, systeminfo, disker/SMART, tjenester, Samba,
Debian-oppdateringer, brannmur, systemfeillogg og strømstyring.
"""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

import i18n  # noqa: E402
import nasctl as C  # noqa: E402
import nasfiles as NF  # noqa: E402

_t = i18n.tr


def _bg(fn, done):
    def work():
        try:
            r = fn()
        except Exception as e:  # noqa: BLE001
            r = e
        GLib.idle_add(lambda: (done(r), False)[1])
    threading.Thread(target=work, daemon=True).start()


def _card(title, sub=None):
    c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    c.add_css_class("card")
    i = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    for side, v in (("top", 14), ("bottom", 14), ("start", 16), ("end", 16)):
        getattr(i, f"set_margin_{side}")(v)
    c.append(i)
    t = Gtk.Label(label=_t(title), xalign=0)
    t.add_css_class("heading")
    i.append(t)
    if sub:
        s = Gtk.Label(label=_t(sub), xalign=0, wrap=True)
        s.add_css_class("dim-label")
        s.add_css_class("caption")
        i.append(s)
    return c, i


def _clear(box):
    while (ch := box.get_first_child()) is not None:
        box.remove(ch)


class StorageRing(Gtk.DrawingArea):
    """Sirkelmåler som viser ledig andel av en fysisk disk."""

    def __init__(self, available, total):
        super().__init__()
        self.available = max(0, available)
        self.total = max(0, total)
        self.set_content_width(82)
        self.set_content_height(82)
        self.set_draw_func(self._draw)

    def _draw(self, _area, cr, width, height):
        import math
        from gi.repository import Pango, PangoCairo

        size = min(width, height)
        cx, cy, radius = width / 2, height / 2, size / 2 - 7
        pct = 100 * self.available / self.total if self.total else 0
        frac = max(0.0, min(1.0, pct / 100))
        fg = self.get_color()
        a0, a1 = math.radians(135), math.radians(405)
        cr.set_line_cap(1)
        cr.set_line_width(7)
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.14)
        cr.arc(cx, cy, radius, a0, a1)
        cr.stroke()
        used_pct = 100 - pct
        color = (0.88, 0.27, 0.29) if used_pct >= 95 else (
            (0.96, 0.66, 0.15) if used_pct >= 85 else (0.20, 0.72, 0.42))
        if frac > 0.005:
            cr.set_source_rgba(*color, 1)
            cr.arc(cx, cy, radius, a0, a0 + (a1 - a0) * frac)
            cr.stroke()

        def text(value, y, points, bold=False):
            layout = self.create_pango_layout(value)
            desc = Pango.FontDescription.from_string(f"Sans {'Bold ' if bold else ''}{points}px")
            desc.set_absolute_size(points * Pango.SCALE)
            layout.set_font_description(desc)
            tw, th = layout.get_pixel_size()
            cr.set_source_rgba(fg.red, fg.green, fg.blue, 1)
            cr.move_to(cx - tw / 2, y - th / 2)
            PangoCairo.show_layout(cr, layout)

        text(f"{pct:.0f}%", cy - 5, 16, True)
        text("ledig", cy + 12, 9)


class NasCtlPanel(Gtk.Box):
    """Innholdet i fanen «Styring (Debian 12)»."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self._loaded = False
        self._last = None
        self.status_lbl = Gtk.Label(xalign=0, wrap=True, label=_t("Sjekker NAS-styring …"))
        self.status_lbl.add_css_class("caption")
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.append(self.status_lbl)
        self.append(self.body)
        self.connect("map", lambda *_: self.ensure_loaded())

    def ensure_loaded(self):
        if not self._loaded:
            self._loaded = True
            self.refresh()

    def refresh(self):
        if not C.ssh_available():
            self.status_lbl.set_label(_t("Trenger SSH (følger med Linux og Windows 10/11)."))
            return
        self.status_lbl.set_label(_t("Henter status fra Debian 12-NAS-en …"))
        _bg(C.status, self._render)

    # ------------------------------------------------------------------ Hjelpere for handlinger & passord
    def _run_ctl(self, fn, label=None, refresh_after=True, allow_sudo_prompt=True):
        self.status_lbl.set_label(label or _t("Arbeider på NAS-en …"))

        def call(pw=None):
            return fn(pw)

        def done(r):
            if isinstance(r, C.SudoPasswordRequired) and allow_sudo_prompt:
                self._ask_sudo(lambda pw: self._run_ctl(fn, label, refresh_after, False) if pw is None else
                               self._run_ctl_with_pw(fn, pw, label, refresh_after))
                return
            if isinstance(r, Exception):
                self.status_lbl.set_label("✗ " + str(r))
                return
            self.status_lbl.set_label(str(r))
            if refresh_after:
                _bg(C.status, self._render)
        _bg(lambda: call(None), done)

    def _run_ctl_with_pw(self, fn, pw, label=None, refresh_after=True):
        self.status_lbl.set_label(label or _t("Arbeider på NAS-en …"))

        def done(r):
            if isinstance(r, Exception):
                self.status_lbl.set_label("✗ " + str(r))
                return
            self.status_lbl.set_label(str(r))
            if refresh_after:
                _bg(C.status, self._render)
        _bg(lambda: fn(pw), done)

    def _ask_sudo(self, then):
        dlg = Adw.AlertDialog(heading=_t("Sudo-passord på NAS-en"),
                              body=_t("Denne handlingen krever administratorrettigheter (sudo) på Debian-NAS-en."))
        pw = Gtk.PasswordEntry(placeholder_text=_t("Passord"), show_peek_icon=True, activates_default=True)
        dlg.set_extra_child(pw)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Kjør"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")
        dlg.connect("response", lambda _d, r: r == "ok" and pw.get_text() and then(pw.get_text()))
        dlg.present(self.get_root())

    def _confirm(self, heading, body, ok_label, fn, danger=True):
        dlg = Adw.AlertDialog(heading=_t(heading), body=_t(body))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t(ok_label))
        if danger:
            dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "ok" and fn())
        dlg.present(self.get_root())

    def _change_host(self):
        dlg = Adw.AlertDialog(heading=_t("Endre NAS-adresse"),
                              body=_t("Skriv inn NAS-ens nye IP-adresse eller vertsnavn. SSH-brukeren og nøkkelen beholdes."))
        host = Gtk.Entry(text=C.cfg().get("host", ""), placeholder_text=_t("IP-adresse eller vertsnavn"),
                         hexpand=True)
        dlg.set_extra_child(host)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("save", _t("Lagre og koble til"))
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("save")

        def response(_dlg, answer):
            if answer != "save":
                return
            try:
                self.status_lbl.set_label(C.set_host(host.get_text()))
            except Exception as e:  # noqa: BLE001
                self.status_lbl.set_label("✗ " + str(e))
                return
            self.refresh()

        dlg.connect("response", response)
        dlg.present(self.get_root())

    # ------------------------------------------------------------------ Tegn grensesnittet
    def _render(self, st):
        _clear(self.body)
        if isinstance(st, Exception):
            self.status_lbl.set_label("✗ " + str(st))
            self._render_reconnect_bar()
            return
        self._last = st
        if not st.get("setup"):
            self.status_lbl.set_label(_t("Ikke koblet til NAS-en med SSH ennå."))
            self._render_setup_card()
            return
        sudo_txt = _t("passordløs sudo aktiv") if st.get("sudo_nopass") else _t("sudo spør om passord ved behov")
        self.status_lbl.set_label(f"● {st.get('user')}@{st.get('host')}:{st.get('port', 22)} · {sudo_txt}")
        self._render_top_card(st)
        self._render_sys_card(st)
        self._render_storage_card(st)
        self._render_services_card(st)
        self._render_samba_card(st)
        self._render_updates_power_card(st)
        self._render_torrents_card()

    def _render_reconnect_bar(self):
        c, i = _card("Tilkobling", "NAS-en svarte ikke over SSH. Du kan prøve på nytt, vekke den med Wake-on-LAN, "
                                   "eller koble til på nytt.")
        row = Gtk.Box(spacing=8)
        for lbl, fn, css in (
            ("Prøv på nytt", self.refresh, "suggested-action"),
            ("Endre IP-adresse", self._change_host, None),
            ("Vekk NAS (WoL)", lambda: self._run_ctl(lambda _p: C.wake(), refresh_after=False), None),
            ("Endre / koble fra", lambda: (C.disconnect(), self.refresh()), None),
        ):
            b = Gtk.Button(label=_t(lbl))
            if css:
                b.add_css_class(css)
            b.connect("clicked", lambda *_a, f=fn: f())
            row.append(b)
        i.append(row)
        self.body.append(c)

    def _render_setup_card(self):
        c, i = _card("Koble til Debian 12-NAS (SSH)",
                     "Skriv inn SSH-påloggingen til NAS-en én gang. Kontrollsenter legger inn en egen SSH-nøkkel "
                     "slik at du kan styre tjenester, disker, Samba og oppdateringer uten å skrive passord hver gang.")
        g = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        r1 = Gtk.Box(spacing=8)
        host_e = Gtk.Entry(text=NF.host() or "192.168.1.3", placeholder_text=_t("IP eller vertsnavn"), hexpand=True)
        port_e = Gtk.Entry(text="22", placeholder_text=_t("Port"), width_chars=6)
        r1.append(host_e)
        r1.append(port_e)
        user_e = Gtk.Entry(placeholder_text=_t("SSH-brukernavn (f.eks. vegard)"))
        pw_e = Gtk.PasswordEntry(placeholder_text=_t("SSH-passord"), show_peek_icon=True)
        sudo_chk = Gtk.CheckButton(label=_t("Sett opp passordløs sudo for NAS-styring (/etc/sudoers.d/ks-nas-ctl)"),
                                   active=True)
        btn = Gtk.Button(label=_t("Koble til NAS"), halign=Gtk.Align.START)
        btn.add_css_class("suggested-action")
        for w in (r1, user_e, pw_e, sudo_chk, btn):
            g.append(w)

        def go(*_):
            h, u, pw = host_e.get_text().strip(), user_e.get_text().strip(), pw_e.get_text()
            pt = port_e.get_text().strip() or "22"
            pw_e.set_text("")
            if not (h and u and pw):
                self.status_lbl.set_label(_t("Fyll inn adresse, brukernavn og passord"))
                return
            self.status_lbl.set_label(_t("Kobler til NAS-en …"))
            _bg(lambda: C.connect(h, u, pw, int(pt), sudo_chk.get_active()), self._render)
        btn.connect("clicked", go)
        pw_e.connect("activate", go)
        i.append(g)
        self.body.append(c)

    def _render_top_card(self, st):
        c, i = _card("Tilkobling og hurtigvalg")
        row = Gtk.Box(spacing=8)
        ref = Gtk.Button(label=_t("Oppdater"))
        ref.add_css_class("suggested-action")
        ref.connect("clicked", lambda *_: self.refresh())
        row.append(ref)
        health = Gtk.Button(label=_t("Helsesjekk"))
        health.add_css_class("suggested-action")
        health.connect("clicked", lambda *_: self._health_scan())
        row.append(health)
        guide = Gtk.Button(label=_t("Feilsøk steg for steg"))
        guide.connect("clicked", lambda *_: self._health_scan(guided=True))
        row.append(guide)
        ipb = Gtk.Button(label=_t("Endre IP-adresse"))
        ipb.connect("clicked", lambda *_: self._change_host())
        row.append(ipb)
        if not st.get("sudo_nopass"):
            sb = Gtk.Button(label=_t("Aktiver passordløs sudo"))
            sb.connect("clicked", lambda *_: self._run_ctl(C.setup_passwordless_sudo))
            row.append(sb)
        if st.get("mac"):
            wb = Gtk.Button(label=_t("Vekk (WoL)"))
            wb.connect("clicked", lambda *_: self._run_ctl(lambda _p: C.wake(), refresh_after=False))
            row.append(wb)
        dc = Gtk.Button(label=_t("Koble fra"))
        dc.connect("clicked", lambda *_: self._confirm("Koble fra NAS-styring?",
                                                       "Glemmer SSH-tilkoblingen i Kontrollsenter (endrer ingenting på NAS-en).",
                                                       "Koble fra", lambda: (C.disconnect(), self.refresh())))
        row.append(dc)
        i.append(row)
        self.body.append(c)

    def _health_scan(self, sudo_password=None, guided=False):
        self.status_lbl.set_label(_t("Sjekker diskhelse, Samba, tjenester, pakker og systemlogg …"))

        def done(result):
            if isinstance(result, C.SudoPasswordRequired):
                self._ask_sudo(lambda pw: self._health_scan(pw, guided))
            elif isinstance(result, Exception):
                self.status_lbl.set_label("✗ " + str(result))
            else:
                self._show_health_report(result, guided)

        _bg(lambda: C.health_check(sudo_password), done)

    def _show_health_report(self, report, guided=False):
        lines = []
        findings = []
        repairs = [n for n in report.get("failed_services", []) if n in C.ALLOWED_SERVICES and n != "ssh"]
        for fs in report.get("filesystems", []):
            line = f"{fs['mount']}: {fs['pct']} % brukt · {NF.human(fs['free'])} ledig"
            lines.append("LAGRING  " + line)
            if fs["pct"] >= 90:
                findings.append(f"lite ledig plass på {fs['mount']}")
        for disk in report.get("disks", []):
            state = "SMART OK" if disk.get("smart") is True else (
                "SMART-FEIL" if disk.get("smart") is False else "SMART kunne ikke leses")
            lines.append(f"DISK  {disk['dev']} · {disk.get('model') or 'Disk'} · {state}")
            if disk.get("smart") is False:
                findings.append(f"SMART-feil på {disk['dev']}")
            elif disk.get("smart") is None:
                lines.append("      " + (disk.get("smart_error") or "Ingen SMART-status"))
        failed = report.get("failed_services", [])
        lines.append("TJENESTER  " + (", ".join(failed) if failed else "ingen feilende systemtjenester"))
        if failed:
            findings.append("feilende tjenester: " + ", ".join(failed))
        samba = report.get("samba") or {}
        lines.append("SAMBA  " + ("konfigurasjon OK" if samba.get("rc") == 0 else
                                   (samba.get("err") or samba.get("out") or "testparm feilet")))
        if samba.get("rc") != 0:
            findings.append("Samba-konfigurasjonen feilet kontroll")
        packages = report.get("packages") or {}
        audit = packages.get("audit") or {}
        apt = packages.get("check") or {}
        lines.append("PAKKER  " + ("OK" if not audit.get("out") and apt.get("rc") == 0 else "mulige pakkefeil"))
        if audit.get("out"):
            findings.append("dpkg --audit fant uferdige pakker")
            lines.append(audit["out"])
        if apt.get("rc") != 0:
            findings.append("apt-get check rapporterte avhengighetsfeil")
            lines.append(apt.get("err") or apt.get("out") or "apt-get check feilet")
        fstab = report.get("fstab") or {}
        lines.append("MONTERING  " + ("fstab OK" if fstab.get("rc") == 0 else "kontroller fstab / monteringspunkter"))
        if fstab.get("rc") != 0:
            findings.append("findmnt fant feil i monteringsoppsettet")
            if fstab.get("out") or fstab.get("err"):
                lines.append((fstab.get("out") or fstab.get("err"))[-2500:])
        journal = (report.get("journal") or "").strip()
        journal_empty = not journal or journal.lower() in {
            "-- no entries --", "no entries", "ingen feilmeldinger.",
            "ingen feilmeldinger i journalen", "ingen feilmeldinger i journalen siste 7 dager.",
        }
        lines.append("SYSTEMFEILLOGG – siste 7 dager")
        lines.append("Ingen feilmeldinger." if journal_empty else journal[-5000:])
        if not journal_empty:
            findings.append("journalctl inneholder feilmeldinger")
        if getattr(self, "_health_repair_summary", ""):
            title = getattr(self, "_health_repair_title", "REPARASJONSFORSØK")
            lines.insert(0, title + "\n" + self._health_repair_summary)
            self._health_repair_summary = ""
            self._health_repair_title = "REPARASJONSFORSØK"

        if guided:
            steps = []
            journal_low = journal.lower()
            if not findings:
                steps.append("Ingen tydelige feil funnet. Oppdater status senere hvis problemet dukker opp igjen.")
            for fs in report.get("filesystems", []):
                if fs["pct"] >= 90:
                    steps.append(f"Lite plass på {fs['mount']}: finn store filer i NAS-disken, flytt eller slett bare filer du kjenner igjen. Kontrollsenter sletter ikke filer automatisk.")
            for disk in report.get("disks", []):
                if disk.get("smart") is False:
                    steps.append(f"Mulig diskfeil på {disk['dev']}: ta sikkerhetskopi av viktige filer først. Planlegg å bytte disken; programvare kan ikke reparere fysisk diskskade.")
                elif disk.get("smart") is None:
                    steps.append(f"SMART-status for {disk['dev']} kunne ikke leses: aktiver passordløs sudo og oppdater status. Hvis SMART fortsatt mangler, installer smartmontools på Debian-NAS-en.")
            if repairs:
                steps.append("Feilende tjenester: trykk «Forsøk å reparere tjenester» i helsesjekken. SSH startes ikke på nytt; andre tjenester kan avbryte aktive overføringer.")
            if samba.get("rc") != 0:
                steps.append("Samba-konfigurasjonen feilet testparm. Les feilmeldingen i rapporten; ta kopi av /etc/samba/smb.conf før du retter konfigurasjonen, og kontroller den med testparm etterpå.")
            if audit.get("out") or apt.get("rc") != 0:
                steps.append("Pakkestatusen har feil. Se PAKKER-linjene; bruk Debian-oppdateringer etter at du har lest hva som skal endres. Helsesjekken installerer eller fjerner ikke pakker.")
            if fstab.get("rc") != 0:
                steps.append("Monteringsoppsettet har feil. Les findmnt-meldingen. Ikke kjør filsystemreparasjon på en montert disk; ta kopi av /etc/fstab før du endrer den.")
            if not journal_empty:
                steps.append("Systemfeilloggen viser hendelser fra de siste sju dagene. Se tidspunkt og tjenestenavn i rapporten, og sammenlign dem med tjeneste- og diskstatusen over.")
            if "openmediavault-engined.service" in journal_low or "omv-engined" in journal_low:
                steps.append("Monit prøver å starte openmediavault-engined, men systemd finner ikke tjenesten. Sjekk om OpenMediaVault faktisk er installert (dpkg -l openmediavault) og om Monit overvåker en tjeneste fra en gammel OMV-konfigurasjon. Ikke installer OMV automatisk; det kan endre NAS-oppsettet.")
            if "netplan" in journal_low and ("failed" in journal_low or "exit status 1" in journal_low):
                steps.append("Netplan-generatoren feiler gjentatte ganger. Kjør «sudo netplan --debug generate» i SSH og les den første konkrete YAML-/konfigurasjonsfeilen. Ikke bruk «netplan apply» før innholdet er rettet og du har lokal tilgang eller en plan for å få tilbake nettverket.")
            if "wait-online" in journal_low and ("timeout" in journal_low or "failed" in journal_low):
                steps.append("Nettverkets wait-online-tjeneste fikk tidsavbrudd. Etter Netplan-kontrollen kan du se hvilke grensesnitt som venter med «networkctl list» og «networkctl status». Dette kan også være et ekstra grensesnitt som aldri går online, ikke nødvendigvis at NAS-nettet er nede.")
            if "quotaon.service" in journal_low or "enable file system quotas" in journal_low:
                steps.append("quotaon feilet. Kontroller om diskkvoter faktisk er ønsket og konfigurert: «findmnt -no SOURCE,TARGET,OPTIONS» og relevante quota-linjer i /etc/fstab. Ikke slå kvoter av eller på før du vet hvilke delte mapper og brukere som påvirkes.")
            if "logrotate.service" in journal_low or "logrotate" in journal_low:
                steps.append("logrotate feilet. Se detaljen med «systemctl status logrotate.service -l» og «journalctl -b -u logrotate.service». En konfigurasjonskontroll kan kjøres med «sudo logrotate -d /etc/logrotate.conf»; debug-modus roterer ikke loggene.")
            if "nginx" in journal_low and ("403" in journal_low or "failed protocol test" in journal_low):
                steps.append("Monit får HTTP 403 fra Nginx. Kontroller først om NAS-websiden skal være tilgjengelig fra localhost og hvilken URL Monit tester. 403 betyr at Nginx svarer, men nekter forespørselen; ikke åpne tilgangsregler uten å bekrefte ønsket sikkerhetsnivå.")
            if "can't find sendmail" in journal_low or "cannot find sendmail" in journal_low:
                steps.append("Anacron kan ikke sende e-post fordi sendmail ikke finnes. Dette stopper ikke nødvendigvis NAS-jobbene; installer en e-posttjeneste bare hvis du ønsker e-postvarsler, ellers kan anacron-varsling justeres manuelt.")
            if "kex_exchange_identification" in journal_low or "banner line contains invalid characters" in journal_low:
                steps.append("SSH avviste tilkoblingsforsøk med ugyldig protokollbanner. Det kan være klienter som treffer SSH-porten uten å snakke SSH. Hvis det skjer ofte, undersøk avsenderadresser i «journalctl -u ssh» og begrens SSH i brannmuren til nett du stoler på.")
            if "smbd version" in journal_low and "started" in journal_low:
                steps.append("Samba-linjene om at smbd startet er oppstartsinfo, ikke i seg selv feil. Mange oppstarter tett på hverandre kan likevel bety at tjenesten blir restartet; sjekk «systemctl status smbd» og Monit-reglene hvis det fortsetter.")
            if "quotaon" in report.get("failed_services", []):
                steps.append("quotaon står fortsatt som feilende selv om loggen er tømt. Se årsaken med «sudo systemctl status quotaon.service -l» og «sudo journalctl -b -u quotaon.service». Kontroller om NAS-en faktisk bruker kvoter før du endrer eller deaktiverer tjenesten.")
            if "systemd-networkd-wait-online" in report.get("failed_services", []):
                steps.append("systemd-networkd-wait-online står fortsatt som feilende selv om loggen er tømt. Se ventende grensesnitt med «networkctl list» og detaljer med «networkctl status». Ikke deaktiver tjenesten før du vet om oppstart eller CIFS-monteringer er avhengige av nettverket.")
            guide_text = "\n\nANBEFALT REKKEFØLGE\n" + "\n".join(
                f"{index}. {step}" for index, step in enumerate(steps, 1))
            lines.append(guide_text)

        summary = (f"Fant {len(findings)} mulige funn." if findings else "Helsesjekken fant ingen tydelige feil.")
        if repairs:
            summary += " Du kan forsøke å starte feilende tjenester på nytt."
        summary += " SMART- og filsystemfeil repareres ikke automatisk."
        dlg = Adw.AlertDialog(heading=_t("Helsesjekk av NAS-en"), body=summary)
        report_label = Gtk.Label(label="\n".join(lines), xalign=0, yalign=0, wrap=True, selectable=True)
        report_label.add_css_class("monospace")
        sc = Gtk.ScrolledWindow(min_content_height=320, max_content_height=480,
                                hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                child=report_label)
        dlg.set_extra_child(sc)
        dlg.add_response("close", _t("Lukk"))
        dlg.add_response("clear_error_log", _t("Tøm systemfeillogg"))
        dlg.set_response_appearance("clear_error_log", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.add_response("clear_all_logs", _t("Slett alle logger"))
        dlg.set_response_appearance("clear_all_logs", Adw.ResponseAppearance.DESTRUCTIVE)
        if guided:
            dlg.add_response("auto_repair", _t("Fiks disse feilene"))
            dlg.set_response_appearance("auto_repair", Adw.ResponseAppearance.DESTRUCTIVE)
        if repairs:
            dlg.add_response("repair", _t("Forsøk å reparere tjenester"))
            dlg.set_response_appearance("repair", Adw.ResponseAppearance.SUGGESTED)

        def response(_dlg, answer):
            if answer == "clear_error_log":
                self._confirm(
                    "Tømme systemfeilloggen?",
                    "Dette sletter hele systemd-journalen som feilloggen leses fra, ikke bare feilmeldingene. "
                    "Historikk for feilsøking og sikkerhet går tapt og kan ikke gjenopprettes. Nye meldinger logges normalt etterpå.",
                    "Tøm journal",
                    lambda: self._clear_nas_logs(all_logs=False, guided=guided),
                    danger=True,
                )
            elif answer == "clear_all_logs":
                self._confirm(
                    "Slette alle NAS-logger?",
                    "Dette sletter hele systemd-journalen og tømmer vanlige filer under /var/log; roterte/komprimerte logger slettes. "
                    "Det fjerner også historikk som kan brukes ved sikkerhetshendelser og feilsøking. Handlingen kan ikke angres. "
                    "Nye logger opprettes igjen når tjenester skriver til dem.",
                    "Slett logger",
                    lambda: self._clear_nas_logs(all_logs=True, guided=guided),
                    danger=True,
                )
            elif answer == "auto_repair":
                self._confirm(
                    "Advarsel før reparasjon",
                    "Kontrollsenter kontrollerer Netplan før nettverkets ventetjeneste startes på nytt, "
                    "tester logrotate før loggene roteres, starter quotaon-tjenesten og prøver å montere "
                    "CIFS-delinger fra fstab som ikke er montert.\n\n"
                    "Dette kan rotere eller fjerne gamle logger etter NAS-ens logrotate-regler, aktivere "
                    "diskkvoter som kan begrense skriving, og koble til nettverksdelinger. Tjenester kan bruke "
                    "noe tid. Netplan-konfigurasjonen blir ikke aktivert eller endret. CIFS-, Samba-, fstab- "
                    "og Nginx-konfigurasjon endres ikke. HTTP 403 kan være tilsiktet, så den rettes ikke automatisk. "
                    "Etterpå vises hva som lyktes og hva som fortsatt krever manuell retting.",
                    "Fortsett",
                    lambda: self._repair_reported_issues(guided=True),
                    danger=True,
                )
            elif answer == "repair":
                self._confirm("Starte feilende tjenester på nytt?",
                              "Dette kan avbryte aktive filoverføringer eller tjenester midlertidig. "
                              "SSH-tjenesten startes ikke på nytt.",
                              "Start på nytt", lambda: self._repair_health_services(repairs, guided=guided), danger=True)

        dlg.connect("response", response)
        dlg.present(self.get_root())

    def _clear_nas_logs(self, all_logs=False, sudo_password=None, guided=False):
        self.status_lbl.set_label(_t("Tømmer NAS-logger …"))

        def done(result):
            if isinstance(result, C.SudoPasswordRequired):
                self._ask_sudo(lambda pw: self._clear_nas_logs(all_logs, pw, guided))
            elif isinstance(result, Exception):
                self.status_lbl.set_label("✗ " + str(result))
            else:
                self._health_repair_summary = str(result)
                self._health_repair_title = "LOGGTØMMING"
                self._health_scan(sudo_password, guided)

        fn = C.clear_all_logs if all_logs else C.clear_system_error_log
        _bg(lambda: fn(sudo_password), done)

    def _repair_reported_issues(self, sudo_password=None, guided=True):
        self.status_lbl.set_label(_t("Forsøker å rette de rapporterte NAS-feilene …"))

        def done(result):
            if isinstance(result, C.SudoPasswordRequired):
                self._ask_sudo(lambda pw: self._repair_reported_issues(pw, guided))
            elif isinstance(result, Exception):
                self.status_lbl.set_label("✗ " + str(result))
            else:
                self._health_repair_summary = str(result)
                self._health_scan(sudo_password, guided)

        _bg(lambda: C.repair_reported_issues(sudo_password), done)

    def _repair_health_services(self, services, sudo_password=None, guided=False):
        self.status_lbl.set_label(_t("Forsøker å starte feilende tjenester på nytt …"))

        def done(result):
            if isinstance(result, C.SudoPasswordRequired):
                self._ask_sudo(lambda pw: self._repair_health_services(services, pw, guided))
            elif isinstance(result, Exception):
                self.status_lbl.set_label("✗ " + str(result))
            else:
                self._health_repair_summary = str(result)
                self._health_scan(sudo_password, guided)

        _bg(lambda: C.repair_failed_services(services, sudo_password), done)

    def _render_sys_card(self, st):
        c, i = _card(f"System – {st.get('hostname') or st.get('host')}")
        mem = st.get("mem") or {}
        mem_txt = f"{NF.human(mem['used'])} / {NF.human(mem['total'])}" if mem.get("total") else "?"
        load_txt = ", ".join(f"{x:.2f}" for x in (st.get("load") or [])) or "?"
        ts = st.get("tailscale") or {}
        ts_txt = (", ".join(ts.get("ips") or []) or _t("kjører")) if ts.get("running") else (
            _t("installert, ikke på") if ts.get("installed") else _t("ikke installert"))
        lines = [
            (_t("System"), f"{st.get('os') or 'Debian 12'} · kjerne {st.get('kernel') or '?'}"),
            (_t("Oppetid"), st.get("uptime") or "?"),
            (_t("CPU-last"), load_txt + (f"  ·  🌡️ {st['cpu_temp']:.1f} °C" if st.get("cpu_temp") is not None else "")),
            (_t("Minne (RAM)"), mem_txt),
            (_t("Nettverk"), (", ".join(st.get("ips") or []) or "?") + (f"  ·  MAC {st['mac']}" if st.get("mac") else "")),
            ("Tailscale", ts_txt),
        ]
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        for k, v in lines:
            row = Adw.ActionRow(title=k, subtitle=v)
            lb.append(row)
        i.append(lb)
        self.body.append(c)

    def _render_storage_card(self, st):
        c, i = _card("Disker, lagring og SMART-helse")
        mounts = st.get("mounts") or []
        if mounts:
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            for m in mounts:
                box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                              margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
                top = Gtk.Box(spacing=8)
                top.append(Gtk.Label(label=f"{m['mount']}  ({m['fs']})", xalign=0, hexpand=True))
                top.append(Gtk.Label(label=f"{NF.human(m['used'])} / {NF.human(m['size'])} ({m['pct']}) · "
                                           f"{NF.human(m['avail'])} ledig", xalign=1))
                frac = min(1.0, max(0.0, m["used"] / max(1, m["size"])))
                bar = Gtk.LevelBar(min_value=0.0, max_value=1.0, value=frac)
                box.append(top)
                box.append(bar)
                lb.append(Gtk.ListBoxRow(child=box, activatable=False))
            expander = Gtk.Expander(label=_t(f"Filsystemer ({len(mounts)})"), expanded=False)
            expander.set_child(lb)
            i.append(expander)
        disks = st.get("disks") or []
        if disks:
            dl = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            dl.add_css_class("boxed-list")
            for d in disks:
                parts = [NF.human(d["size"])]
                child_devs = {"/dev/" + n for n in d.get("children", [])}
                child_devs.add(d["dev"])
                attached = [m for m in mounts if m.get("realdev", m["dev"]) in child_devs]
                if attached:
                    data_mount = max(attached, key=lambda m: m["size"])
                    parts.append(f"{NF.human(data_mount['used'])} brukt · {NF.human(data_mount['avail'])} ledig")
                if d.get("tran"):
                    parts.append(d["tran"].upper())
                if d.get("smart"):
                    parts.append("SMART: " + d["smart"])
                if d.get("temp") is not None:
                    parts.append(f"{d['temp']} °C")
                if d.get("hours") is not None:
                    parts.append(f"{d['hours']} t")
                row = Adw.ActionRow(title=f"{d['dev']} – {d.get('model') or 'Disk'}",
                                    subtitle=" · ".join(parts))
                if attached:
                    row.add_suffix(StorageRing(data_mount["avail"], data_mount["size"]))
                dl.append(row)
            i.append(dl)
            if not st.get("sudo_nopass"):
                hint = Gtk.Label(label=_t("Tips: aktiver passordløs sudo for å lese SMART-helse og temperaturer automatisk."),
                                 xalign=0, wrap=True)
                hint.add_css_class("dim-label")
                hint.add_css_class("caption")
                i.append(hint)
        if st.get("raid"):
            rl = Gtk.Label(label=st["raid"], xalign=0, wrap=True, selectable=True)
            rl.add_css_class("monospace")
            rl.add_css_class("caption")
            i.append(rl)
        self.body.append(c)

    def _render_services_card(self, st):
        svcs = st.get("services") or []
        if not svcs:
            return
        c, i = _card("Tjenester (systemd)")
        lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        lb.add_css_class("boxed-list")
        for s in svcs:
            name = s["name"]
            row = Adw.ActionRow(
                title=name,
                subtitle=("● Kjører" if s["active"] else f"○ {s['state']}") +
                         (" · starter ved oppstart" if s["enabled"] else ""),
            )
            btns = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
            for act, lbl in (("start", "Start"), ("restart", "Restart"), ("stop", "Stopp")):
                if act == "start" and s["active"]:
                    continue
                if act == "stop" and not s["active"]:
                    continue
                b = Gtk.Button(label=_t(lbl))
                b.add_css_class("flat")
                b.connect("clicked", lambda *_a, n=name, a=act: self._run_ctl(
                    lambda pw, nn=n, aa=a: C.service_action(nn, aa, pw)))
                btns.append(b)
            row.add_suffix(btns)
            lb.append(row)
        i.append(lb)
        self.body.append(c)

    def _render_samba_card(self, st):
        c, i = _card("Samba-delinger og brukere")
        top = Gtk.Box(spacing=8)
        add_s = Gtk.Button(label=_t("+ Ny deling"))
        add_s.add_css_class("suggested-action")
        add_s.connect("clicked", lambda *_: self._share_dialog())
        proto_btn = Gtk.Button(label=_t("SMB-versjon"))
        proto_btn.connect("clicked", lambda *_: self._smb_protocol_dialog(st.get("smb_protocol") or {}))
        add_u = Gtk.Button(label=_t("+ SMB-bruker / passord"))
        add_u.connect("clicked", lambda *_: self._user_dialog())
        top.append(add_s)
        top.append(proto_btn)
        top.append(add_u)
        i.append(top)
        proto = st.get("smb_protocol") or {}
        mn, mx = proto.get("min"), proto.get("max")
        if mn and mx:
            allowed = "SMB 1" if mn == mx == "NT1" else (
                "SMB 2" if mn == "SMB2_02" and mx == "SMB2_10" else
                "SMB 3" if mn == "SMB3_00" and mx == "SMB3_11" else
                f"SMB {mn.removeprefix('SMB').split('_')[0]}–{mx.removeprefix('SMB').split('_')[0]}")
        else:
            allowed = _t("ukjent")
        if proto.get("active_known"):
            active = ", ".join(proto.get("active", [])) or _t("ingen aktive SMB-tilkoblinger")
            active_txt = _t("Forhandlet nå: ") + active
        else:
            active_txt = _t("Aktive klienters SMB-versjon er ikke tilgjengelig")
        protocol_label = Gtk.Label(label=_t("Tillatt: ") + allowed + "  ·  " + active_txt,
                                   xalign=0, wrap=True)
        protocol_label.add_css_class("dim-label")
        protocol_label.add_css_class("caption")
        i.append(protocol_label)
        shares = st.get("shares") or []
        if shares:
            lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            lb.add_css_class("boxed-list")
            for sh in shares:
                sub = f"{sh['path']} · {'lesing' if sh['read_only'] else 'les/skriv'}" + (
                    " · gjest på" if sh["guest_ok"] else "")
                writers = set(sh.get("write_users", []))
                readers = set(sh.get("read_users", []))
                if sh.get("valid_users"):
                    access = [f"{u} ({'les/skriv' if u in writers else 'kun lesing' if u in readers or sh['read_only'] else 'les/skriv'})"
                              for u in sh["valid_users"]]
                    sub += " · " + ", ".join(access)
                else:
                    if readers:
                        sub += " · kun lesing: " + ", ".join(sorted(readers))
                    if writers:
                        sub += " · les/skriv: " + ", ".join(sorted(writers))
                if sh.get("invalid_users"):
                    sub += " · blokkert: " + ", ".join(sh["invalid_users"])
                if sh.get("guest_only"):
                    sub += " · bare gjestetilgang"
                row = Adw.ActionRow(title=sh["name"], subtitle=sub)
                btns = Gtk.Box(spacing=4, valign=Gtk.Align.CENTER)
                eb = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text=_t("Endre deling"))
                eb.add_css_class("flat")
                eb.connect("clicked", lambda *_a, s=sh: self._share_dialog(s))
                pb = Gtk.Button(label=_t("Tilgang/passord"))
                pb.add_css_class("flat")
                pb.connect("clicked", lambda *_a, s=sh: self._share_password_dialog(s))
                db = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=_t("Fjern deling"))
                db.add_css_class("flat")
                db.connect("clicked", lambda *_a, nm=sh["name"]: self._confirm(
                    f"Fjerne delingen «{nm}»?",
                    "Fjerner seksjonen fra /etc/samba/smb.conf (selve filene på disken beholdes).",
                    "Fjern", lambda: self._run_ctl(lambda pw, n=nm: C.delete_share(n, pw))))
                btns.append(eb)
                btns.append(pb)
                btns.append(db)
                row.add_suffix(btns)
                lb.append(row)
            i.append(lb)
        if st.get("smb_users"):
            users_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
            users_box.add_css_class("boxed-list")
            for user in st["smb_users"]:
                row = Adw.ActionRow(title=user, subtitle=_t("SMB-bruker"))
                change = Gtk.Button(label=_t("Endre passord"), valign=Gtk.Align.CENTER)
                change.connect("clicked", lambda *_a, u=user: self._user_dialog(u))
                remove = Gtk.Button(label=_t("Slett"), valign=Gtk.Align.CENTER)
                remove.add_css_class("destructive-action")
                remove.connect("clicked", lambda *_a, u=user: self._confirm(
                    f"Slette SMB-brukeren «{u}»?",
                    "Fjerner Samba-påloggingen. Linux-brukeren og filene beholdes.",
                    "Slett SMB-bruker", lambda: self._run_ctl(lambda pw, name=u: C.delete_smb_user(name, pw))))
                row.add_suffix(change)
                row.add_suffix(remove)
                users_box.append(row)
            i.append(users_box)
        if st.get("smb_sessions"):
            sl = Gtk.Label(label=_t("Aktive SMB-tilkoblinger:\n") + "\n".join(st["smb_sessions"][:8]),
                           xalign=0, wrap=True, selectable=True)
            sl.add_css_class("monospace")
            sl.add_css_class("caption")
            i.append(sl)
        self.body.append(c)

    def _smb_protocol_dialog(self, protocol):
        mn, mx = protocol.get("min", ""), protocol.get("max", "")
        if mn == mx == "NT1":
            current = 1
        elif mn == "SMB2_02" and mx == "SMB2_10":
            current = 2
        elif mn == "SMB3_00" and mx == "SMB3_11":
            current = 3
        else:
            current = 0
        dlg = Adw.AlertDialog(heading=_t("SMB-versjon"),
                              body=_t("Velg hvilke SMB-versjoner NAS-en skal tillate. Automatisk anbefales for vanlig bruk."))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        version = Gtk.DropDown.new_from_strings([
            _t("Automatisk (SMB 2–3)"), _t("Kun SMB 1"), _t("Kun SMB 2"), _t("Kun SMB 3")
        ])
        version.set_selected(current)
        warning = Gtk.Label(label=_t("SMB 1 er gammelt og mindre sikkert. Bruk det bare hvis eldre utstyr krever det."),
                            xalign=0, wrap=True)
        warning.add_css_class("warning")
        warning.set_visible(current == 1)
        version.connect("notify::selected", lambda *_: warning.set_visible(version.get_selected() == 1))
        box.append(version)
        box.append(warning)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("save", _t("Lagre og last Samba på nytt"))
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def response(_dlg, answer):
            if answer == "save":
                self._run_ctl(lambda pw: C.set_smb_protocol(str(version.get_selected()), pw))

        dlg.connect("response", response)
        dlg.present(self.get_root())

    def _share_dialog(self, existing=None):
        dlg = Adw.AlertDialog(heading=_t("Endre Samba-deling" if existing else "Ny Samba-deling"),
                              body=_t("Valideres med testparm før /etc/samba/smb.conf oppdateres."))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name_e = Gtk.Entry(text=existing["name"] if existing else "", placeholder_text=_t("Navn (f.eks. Media)"))
        if existing:
            name_e.set_editable(False)
        path_e = Gtk.Entry(text=existing["path"] if existing else "/srv/nas/",
                           placeholder_text=_t("Mappe på NAS-en (f.eks. /srv/nas/Media)"))
        ro_chk = Gtk.CheckButton(label=_t("Kun lesing (read only)"),
                                 active=existing["read_only"] if existing else False)
        guest_chk = Gtk.CheckButton(label=_t("Tillat gjestetilgang (guest ok)"),
                                    active=existing["guest_ok"] if existing else False)
        guest_only_chk = Gtk.CheckButton(label=_t("Bare gjestetilgang – SMB-brukere sperret"),
                                         active=existing.get("guest_only", False) if existing else False)
        restrict_chk = Gtk.CheckButton(label=_t("Begrens tilgang til valgte SMB-brukere"),
                                       active=bool(existing.get("valid_users")) if existing else False)
        user_rows = []
        known_users = list((self._last or {}).get("smb_users") or [])
        current_users = set(existing.get("valid_users", [])) if existing else set()
        current_writers = set(existing.get("write_users", [])) if existing else set()
        current_readers = set(existing.get("read_users", [])) if existing else set()
        current_denied = set(existing.get("invalid_users", [])) if existing else set()
        known_users = set(known_users) | current_users | current_writers | current_readers | current_denied
        known_users = sorted(set(known_users) | current_users, key=str.lower)
        access_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        access_hint = Gtk.Label(label=_t("Velg Ingen tilgang for å sperre en bestemt bruker på denne delingen."),
                                xalign=0, wrap=True)
        access_hint.add_css_class("dim-label")
        access_hint.add_css_class("caption")
        access_box.append(access_hint)
        if known_users:
            for user in known_users:
                if user in current_denied or (current_users and user not in current_users):
                    right = 1
                elif user in current_writers:
                    right = 3
                elif user in current_readers:
                    right = 2
                else:
                    right = 0
                row = Gtk.Box(spacing=8)
                row.append(Gtk.Label(label=user, xalign=0, hexpand=True))
                rights = Gtk.DropDown.new_from_strings([
                    _t("Standard"), _t("Ingen tilgang"), _t("Kun lesing"), _t("Les og skriv")
                ])
                rights.set_selected(right)
                row.append(rights)
                access_box.append(row)
                user_rows.append((user, rights))
        else:
            hint = Gtk.Label(label=_t("Ingen SMB-brukere funnet. Opprett en SMB-bruker først."),
                             xalign=0, wrap=True)
            hint.add_css_class("dim-label")
            access_box.append(hint)

        def set_access_enabled(*_args):
            if guest_only_chk.get_active():
                restrict_chk.set_active(False)
                guest_chk.set_active(True)
            elif restrict_chk.get_active():
                guest_only_chk.set_active(False)
                guest_chk.set_active(False)
            restrict_chk.set_sensitive(not guest_only_chk.get_active())
            guest_chk.set_sensitive(not guest_only_chk.get_active() and not restrict_chk.get_active())
            for _user, rights in user_rows:
                rights.set_sensitive(not guest_only_chk.get_active())
            if restrict_chk.get_active():
                guest_chk.set_active(False)

        restrict_chk.connect("toggled", set_access_enabled)
        guest_only_chk.connect("toggled", set_access_enabled)
        set_access_enabled()
        for w in (name_e, path_e, ro_chk, guest_chk, guest_only_chk, restrict_chk, access_box):
            box.append(w)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Lagre"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def resp(_d, r):
            if r == "ok":
                nm, pt = name_e.get_text().strip(), path_e.get_text().strip()
                ro, gu = ro_chk.get_active(), guest_chk.get_active()
                restricted = restrict_chk.get_active()
                guest_only = guest_only_chk.get_active()
                selected = {user: rights.get_selected() for user, rights in user_rows}
                allowed = [user for user, right in selected.items() if right != 1]
                denied = [user for user, right in selected.items() if right == 1]
                readers = [user for user, right in selected.items() if right == 2]
                writers = [user for user, right in selected.items() if right == 3]
                if restricted and not allowed:
                    self.status_lbl.set_label(_t("Velg minst én SMB-bruker for delingen"))
                    return
                if guest_only:
                    allowed, denied, readers, writers = [], [], [], []
                self._run_ctl(lambda pw: C.save_share(nm, pt, ro, gu, pw,
                                                      allowed if restricted else [],
                                                      writers, readers, denied, guest_only))
        dlg.connect("response", resp)
        dlg.present(self.get_root())

    def _user_dialog(self, username=None):
        dlg = Adw.AlertDialog(heading=_t("Endre SMB-passord" if username else "Samba-bruker og passord"),
                              body=_t("Oppretter brukeren hvis den ikke finnes og setter Samba-passordet."))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        u_e = Gtk.Entry(text=username or "", placeholder_text=_t("Brukernavn"), editable=username is None)
        p_e = Gtk.PasswordEntry(placeholder_text=_t("Nytt SMB-passord"), show_peek_icon=True)
        box.append(u_e)
        box.append(p_e)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Lagre"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def resp(_d, r):
            if r == "ok":
                u, p = u_e.get_text().strip(), p_e.get_text()
                p_e.set_text("")
                if u and p:
                    self._run_ctl(lambda spw: C.set_smb_user(u, p, spw))
        dlg.connect("response", resp)
        dlg.present(self.get_root())

    def _share_password_dialog(self, share):
        dlg = Adw.AlertDialog(heading=_t("Sett passord på delingen"),
                              body=_t("Velg SMB-bruker og passord. Delingen begrenses til denne brukeren; andre brukere og gjestetilgang blokkeres."))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        user_e = Gtk.Entry(placeholder_text=_t("SMB-brukernavn"))
        password_e = Gtk.PasswordEntry(placeholder_text=_t("Nytt SMB-passord"), show_peek_icon=True)
        password2_e = Gtk.PasswordEntry(placeholder_text=_t("Gjenta SMB-passord"), show_peek_icon=True)
        for widget in (user_e, password_e, password2_e):
            box.append(widget)
        dlg.set_extra_child(box)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("save", _t("Lagre tilgang"))
        dlg.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)

        def response(_dlg, answer):
            if answer != "save":
                return
            user = user_e.get_text().strip()
            password = password_e.get_text()
            password2 = password2_e.get_text()
            password_e.set_text("")
            password2_e.set_text("")
            if not user or not password:
                self.status_lbl.set_label(_t("Skriv inn SMB-brukernavn og passord"))
                return
            if password != password2:
                self.status_lbl.set_label(_t("Passordene er ikke like"))
                return
            self._run_ctl(lambda sudo: C.set_share_password(
                share["name"], share["path"], user, password, share.get("read_only", False), sudo))

        dlg.connect("response", response)
        dlg.present(self.get_root())

    def _render_updates_power_card(self, st):
        upd = st.get("updates") or {}
        cnt = upd.get("count", 0)
        sec = upd.get("security", 0)
        reb = " · ⚠️ Omstart kreves" if upd.get("reboot") else ""
        sub = (_t("Alt er oppdatert ✓") if cnt == 0 else
               f"{cnt} oppdateringer klare ({sec} sikkerhet)") + reb
        c, i = _card("Debian 12-oppdateringer, brannmur og strøm", sub)
        if upd.get("packages"):
            pl = Gtk.Label(label=", ".join(upd["packages"][:25]) + (" …" if cnt > 25 else ""),
                           xalign=0, wrap=True)
            pl.add_css_class("dim-label")
            pl.add_css_class("caption")
            i.append(pl)
        fw = st.get("firewall") or {}
        if fw:
            fl = Gtk.Label(label=f"Brannmur ({fw.get('kind')}): " +
                                 (_t("aktiv") if fw.get("active") else _t("av")), xalign=0)
            fl.add_css_class("caption")
            i.append(fl)
        r1 = Gtk.Box(spacing=8)
        for lbl, fn, css in (
            ("Sjekk oppdateringer", lambda: self._run_ctl(C.apt_check), None),
            ("Installer oppdateringer", lambda: self._run_ctl(C.apt_upgrade), "suggested-action" if cnt else None),
            ("Systemfeillogg", self._show_journal, None),
        ):
            b = Gtk.Button(label=_t(lbl))
            if css:
                b.add_css_class(css)
            b.connect("clicked", lambda *_a, f=fn: f())
            r1.append(b)
        if fw.get("kind") == "ufw":
            ub = Gtk.Button(label=_t("Åpne SMB/SSH i UFW"))
            ub.connect("clicked", lambda *_: self._run_ctl(C.firewall_open_smb))
            r1.append(ub)
        i.append(r1)
        r2 = Gtk.Box(spacing=8)
        rb = Gtk.Button(label=_t("Start NAS på nytt"))
        rb.connect("clicked", lambda *_: self._confirm(
            "Starte NAS-en på nytt?", "Alle aktive filoverføringer avbrytes.", "Start på nytt",
            lambda: self._run_ctl(lambda pw: C.power("reboot", pw), refresh_after=False)))
        pb = Gtk.Button(label=_t("Slå av NAS"))
        pb.add_css_class("destructive-action")
        pb.connect("clicked", lambda *_: self._confirm(
            "Slå av NAS-en?", "NAS-en slås helt av og må vekkes med Wake-on-LAN eller strømknappen.", "Slå av",
            lambda: self._run_ctl(lambda pw: C.power("poweroff", pw), refresh_after=False)))
        r2.append(rb)
        r2.append(pb)
        i.append(r2)
        self.body.append(c)

    def _render_torrents_card(self):
        c, i = _card("Torrentfiler", "Styr Transmission på Debian-NAS-en. Fjerning fra listen beholder filene som allerede er lastet ned.")
        self.torrent_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        i.append(self.torrent_list)
        destrow = Gtk.Box(spacing=8)
        self.torrent_dest = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        save_dest = Gtk.Button(label=_t("Bruk nedlastingsmappe"))
        save_dest.connect("clicked", lambda *_: self._torrent_save_dir())
        destrow.append(self.torrent_dest)
        destrow.append(save_dest)
        i.append(destrow)
        addrow = Gtk.Box(spacing=8)
        self.torrent_uri = Gtk.Entry(placeholder_text=_t("Magnetlenke eller torrent-URL"), hexpand=True)
        add = Gtk.Button(label=_t("Legg til"))
        add.add_css_class("suggested-action")
        add.connect("clicked", lambda *_: self._torrent_add())
        refresh = Gtk.Button(label=_t("Oppdater"))
        refresh.connect("clicked", lambda *_: self._load_torrents())
        addrow.append(self.torrent_uri)
        addrow.append(add)
        addrow.append(refresh)
        i.append(addrow)
        self.body.append(c)
        self._load_torrents()

    def _load_torrents(self):
        if not hasattr(self, "torrent_list"):
            return
        _clear(self.torrent_list)
        self.torrent_list.append(Gtk.Label(label=_t("Henter torrentlisten …"), xalign=0))

        def done(result):
            _clear(self.torrent_list)
            if isinstance(result, Exception):
                self.torrent_list.append(Gtk.Label(label="✗ " + str(result), xalign=0, wrap=True))
                return
            destinations = result.get("destinations", [])
            self.torrent_dest.set_model(Gtk.StringList.new(destinations or [_t("Ingen mapper funnet")]))
            self.torrent_dest.set_selected(max(0, destinations.index(result.get("download_dir"))) if result.get("download_dir") in destinations else 0)
            torrents = result.get("torrents", [])
            if not torrents:
                self.torrent_list.append(Gtk.Label(label=_t("Ingen torrentfiler"), xalign=0))
                return
            states = ("Stoppet", "Venter på kontroll", "Kontrollerer", "Venter på nedlasting", "Laster ned", "Venter på deling", "Deler")
            for t in torrents:
                row = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
                title = Gtk.Label(label=f"{t.get('name', '')} · {round((t.get('percentDone') or 0) * 100)}%", xalign=0, wrap=True)
                sub = Gtk.Label(label=f"{states[t['status']] if isinstance(t.get('status'), int) and 0 <= t['status'] < len(states) else 'Ukjent'} · {NF.human(t.get('totalSize') or 0)} · ↓ {NF.human(t.get('rateDownload') or 0)}/s · ↑ {NF.human(t.get('rateUpload') or 0)}/s", xalign=0)
                sub.add_css_class("dim-label")
                row.append(title)
                row.append(sub)
                buttons = Gtk.Box(spacing=6)
                active = t.get("status") in (1, 2, 3, 4, 5, 6)
                toggle = Gtk.Button(label=_t("Sett på pause" if active else "Start"))
                toggle.connect("clicked", lambda *_a, tid=t["id"], action="stop" if active else "start":
                                self._torrent_do(action, tid))
                remove = Gtk.Button(label=_t("Fjern fra listen"))
                remove.connect("clicked", lambda *_a, tid=t["id"], name=t.get("name", ""): self._confirm(
                    "Fjerne torrenten?", f"{name}\nTorrenten fjernes fra Transmission, men de nedlastede filene blir liggende.",
                    "Fjern", lambda: self._torrent_do("remove", tid)))
                buttons.append(toggle)
                buttons.append(remove)
                row.append(buttons)
                row.add_css_class("card")
                self.torrent_list.append(row)
        _bg(C.torrents, done)

    def _torrent_save_dir(self):
        selected = self.torrent_dest.get_selected_item()
        path = selected.get_string() if selected and hasattr(selected, "get_string") else ""
        if not path or path == _t("Ingen mapper funnet"):
            return

        def done(result):
            self.status_lbl.set_label(("✗ " if isinstance(result, Exception) else "") + str(result))
            self._load_torrents()
        _bg(lambda: C.torrent_action("set_dir", path), done)

    def _torrent_do(self, action, tid):
        self.status_lbl.set_label(_t("Oppdaterer torrent …"))

        def done(result):
            self.status_lbl.set_label(("✗ " if isinstance(result, Exception) else "") + str(result))
            self._load_torrents()
        _bg(lambda: C.torrent_action(action, str(tid)), done)

    def _torrent_add(self):
        uri = self.torrent_uri.get_text().strip()
        if not uri:
            return
        self.torrent_uri.set_text("")
        self.status_lbl.set_label(_t("Legger til torrent …"))

        def done(result):
            self.status_lbl.set_label(("✗ " if isinstance(result, Exception) else "") + str(result))
            self._load_torrents()
        _bg(lambda: C.torrent_action("add", uri), done)

    def _show_journal(self):
        self._run_ctl(lambda pw: self._popup_log(C.journal_errors(40, pw)), refresh_after=False)

    def _popup_log(self, txt):
        def show():
            dlg = Adw.AlertDialog(heading=_t("Systemfeillogg på NAS-en (journalctl)"))
            tv = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
            tv.get_buffer().set_text(txt)
            sc = Gtk.ScrolledWindow(min_content_height=280, min_content_width=560, child=tv)
            dlg.set_extra_child(sc)
            dlg.add_response("ok", _t("Lukk"))
            dlg.present(self.get_root())
            return False
        GLib.idle_add(show)
        return "Viste systemfeillogg"

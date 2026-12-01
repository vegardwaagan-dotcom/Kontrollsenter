"""NAS-disken › Målinger, og NAS-kortet på Oversikt (skjult som standard – slås på under «Vis skjulte»)."""
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

import i18n  # noqa: E402
import nasstat as NS  # noqa: E402

_t = i18n.tr
REFRESH_MS = 2500
COLORS = {"cpu": (0.36, 0.55, 1.0), "mem": (0.6, 0.4, 0.95), "temp": (1.0, 0.55, 0.2), "disk": (0.2, 0.75, 0.5),
          "net": (0.15, 0.7, 0.85)}


class Spark(Gtk.DrawingArea):
    """Liten linjegraf (én eller to serier)."""

    def __init__(self, colors, fixed_max=None, height=46):
        super().__init__()
        self.colors = colors
        self.fixed_max = fixed_max
        self.data = [[] for _ in colors]
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    def set_data(self, *series):
        self.data = [list(s)[-120:] for s in series]
        self.queue_draw()

    def _draw(self, _a, cr, w, h):
        fg = self.get_color()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.06)
        cr.rectangle(0, 0, w, h)
        cr.fill()
        top = self.fixed_max or max([1.0] + [max(s) for s in self.data if s]) * 1.15
        for col, s in zip(self.colors, self.data):
            if len(s) < 2:
                continue
            n = len(s)
            step = w / max(n - 1, 1)
            cr.move_to(0, h)
            for i, v in enumerate(s):
                cr.line_to(i * step, h - min(v, top) / top * (h - 3))
            cr.line_to((n - 1) * step, h)
            cr.close_path()
            cr.set_source_rgba(*col, 0.18)
            cr.fill()
            for i, v in enumerate(s):
                (cr.move_to if i == 0 else cr.line_to)(i * step, h - min(v, top) / top * (h - 3))
            cr.set_source_rgba(*col, 0.95)
            cr.set_line_width(1.6)
            cr.stroke()


def _lab(css=(), xalign=0, **kw):
    lab = Gtk.Label(xalign=xalign, **kw)
    for c in css:
        lab.add_css_class(c)
    return lab


def _bar(frac):
    b = Gtk.LevelBar(min_value=0, max_value=1, value=max(0.0, min(1.0, frac)), hexpand=True,
                     valign=Gtk.Align.CENTER)
    b.remove_offset_value("low")
    b.remove_offset_value("high")
    b.add_offset_value("ks-ok", 0.8)
    return b


def _temp_txt(v):
    return f"{v:.0f} °C" if isinstance(v, (int, float)) else "–"


class _Tile(Gtk.Box):
    def __init__(self, title, color, fixed_max=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True)
        self.add_css_class("card")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for side, v in (("top", 10), ("bottom", 10), ("start", 12), ("end", 12)):
            getattr(inner, f"set_margin_{side}")(v)
        self.append(inner)
        inner.append(_lab(("caption", "dim-label"), label=_t(title)))
        self.val = _lab(("title-2", "numeric"))
        inner.append(self.val)
        self.sub = _lab(("caption", "numeric", "dim-label"), ellipsize=3)
        inner.append(self.sub)
        self.spark = Spark([color] if not isinstance(color[0], tuple) else list(color), fixed_max, 40)
        inner.append(self.spark)


class StatsPanel(Gtk.Box):
    """Fanen «Målinger»: alt nyttig fra NAS-en, oppdatert hvert 5. sekund mens fanen vises."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.state = _lab(("dim-label",), wrap=True)
        self.append(self.state)
        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, min_children_per_line=2,
                           max_children_per_line=3, column_spacing=12, row_spacing=12)
        self.t_cpu = _Tile("Prosessor", COLORS["cpu"], 100)
        self.t_mem = _Tile("Minne", COLORS["mem"], 100)
        self.t_temp = _Tile("Temperatur", COLORS["temp"], 100)
        self.t_disk = _Tile("Disk (les / skriv)", (COLORS["disk"], (0.9, 0.75, 0.2)))
        self.t_net = _Tile("Nettverk (inn / ut)", (COLORS["net"], (0.95, 0.4, 0.6)))
        self.t_up = _Tile("Oppetid og last", (0.6, 0.6, 0.6))
        for t in (self.t_cpu, self.t_mem, self.t_temp, self.t_disk, self.t_net, self.t_up):
            grid.append(t)
        self.append(grid)
        self.details = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=False, min_children_per_line=1,
                                   max_children_per_line=2, column_spacing=12, row_spacing=12)
        self.append(self.details)
        self._sections = {}
        for key, title in (("cpu", "Prosessor"), ("mem", "Minne"), ("disk", "Disk og helse"), ("space", "Plass"),
                           ("net", "Nettverk"), ("svc", "Tjenester"), ("top", "Mest aktive prosesser")):
            c = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            c.add_css_class("card")
            i = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            for side, v in (("top", 12), ("bottom", 12), ("start", 14), ("end", 14)):
                getattr(i, f"set_margin_{side}")(v)
            c.append(i)
            i.append(_lab(("heading",), label=_t(title)))
            body = Gtk.Grid(column_spacing=14, row_spacing=4)
            i.append(body)
            self._sections[key] = body
            self.details.append(c)
        note = _lab(("caption", "dim-label"), wrap=True,
                    label=_t("Målingene hentes bare mens du ser på dem (hvert 5. sekund, helse og plass hvert minutt), "
                             "så de belaster ikke NAS-en ellers."))
        self.append(note)
        self._timer = None
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if self._timer is None:
            self.refresh()
            self._timer = GLib.timeout_add(REFRESH_MS, self.refresh)

    def _stop(self):
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    def _rows(self, key, rows):
        g = self._sections[key]
        while (ch := g.get_first_child()):
            g.remove(ch)
        for r, (name, val, *extra) in enumerate(rows):
            g.attach(_lab(("dim-label",), label=_t(name)), 0, r, 1, 1)
            if extra and extra[0] is not None:
                box = Gtk.Box(spacing=8, hexpand=True)
                box.append(_bar(extra[0]))
                box.append(_lab(("numeric",), label=val))
                g.attach(box, 1, r, 1, 1)
            else:
                g.attach(_lab(("numeric",), label=val, wrap=True, hexpand=True), 1, r, 1, 1)

    def refresh(self):
        d = NS.snapshot()
        if not d["available"]:
            self.state.set_label(_t("Koble til NAS-en under fanen «Styring» (og slå på NAS-styring under Funksjoner) "
                                    "for å se målingene."))
            self.state.set_visible(True)
            return True
        c, s, h = d["cur"], d["slow"], d["hist"]
        if d["error"]:
            self.state.set_label("⚠️ " + _t("Får ikke kontakt med NAS-en: ") + d["error"])
        elif not c:
            self.state.set_label(_t("Henter målinger fra NAS-en …"))
        self.state.set_visible(bool(d["error"] or not c))
        if not c:
            return True
        fb, fr = NS.fmt_bytes, lambda n: NS.fmt_bytes(n, True)
        m = c["mem"]
        sm = s.get("smart") or {}
        self.t_cpu.val.set_label(f"{c['cpu']:.0f} %")
        self.t_cpu.sub.set_label(f"{_t('bruker')} {c['cpu_user']:.0f} % · {_t('system')} {c['cpu_sys']:.0f} %")
        self.t_cpu.spark.set_data(h["cpu"])
        self.t_mem.val.set_label(f"{c['mem_pct']:.0f} %")
        self.t_mem.sub.set_label(f"{fb(c['mem_used'])} / {fb(m['total'])}")
        self.t_mem.spark.set_data(h["mem"])
        self.t_temp.val.set_label(_temp_txt(c.get("soc_temp")))
        self.t_temp.sub.set_label(f"{_t('prosessor')} · {_t('disk')} {_temp_txt(sm.get('temp'))}")
        self.t_temp.spark.set_data(h["temp"])
        self.t_disk.val.set_label(f"{fr(c['rd'])}")
        self.t_disk.sub.set_label(f"{_t('skriver')} {fr(c['wr'])} · {_t('opptatt')} {c['disk_busy']:.0f} %")
        self.t_disk.spark.set_data(h["rd"], h["wr"])
        self.t_net.val.set_label(f"{fr(c['tx'])}")
        self.t_net.sub.set_label(f"{_t('ut')} · {_t('inn')} {fr(c['rx'])}")
        self.t_net.spark.set_data(h["rx"], h["tx"])
        self.t_up.val.set_label(NS.fmt_uptime(c["uptime"]))
        self.t_up.sub.set_label(_t("last") + " " + " / ".join(f"{x:.2f}" for x in c["load"]))
        self.t_up.spark.set_data(h["load"])
        psi = c.get("psi") or {}
        self._rows("cpu", [
            ("Bruk", f"{c['cpu']:.0f} %", c["cpu"] / 100),
            ("Bruker / system", f"{c['cpu_user']:.0f} % / {c['cpu_sys']:.0f} %"),
            ("Venter på disk", f"{c['cpu_iowait']:.0f} %"),
            ("Last (1 / 5 / 15 min)", " / ".join(f"{x:.2f}" for x in c["load"])),
            ("Press (CPU / disk)", f"{psi.get('cpu', {}).get('60', 0):.0f} % / {psi.get('io', {}).get('60', 0):.0f} %"),
            ("Avbrudd nettverk", f"{c.get('irq', 0):.0f} /s"),
            ("Tråder", str(c.get("procs") or "–")),
        ] + [(f"Temperatur {NS.temp_name(k).lower()}", _temp_txt(v)) for k, v in (c.get("temps") or {}).items()])
        self._rows("mem", [
            ("Brukt", f"{fb(c['mem_used'])} av {fb(m['total'])}", c["mem_pct"] / 100),
            ("Hurtigbuffer (filer)", fb(m["cache"])),
            ("Ledig nå", fb(m["avail"])),
            ("Swap brukt", f"{fb(m['swap_used'])} av {fb(m['swap_total'])}",
             m["swap_used"] / m["swap_total"] if m["swap_total"] else 0),
            ("Venter på å skrives", fb(m["dirty"])),
            ("Minnepress", f"{psi.get('memory', {}).get('60', 0):.1f} %"),
        ])
        if sm.get("standby"):
            disk_rows = [("Status", _t("Hviler (spinner ikke) – helse leses når den våkner"))]
        else:
            ok = all(not sm.get(k) for k in ("realloc", "pending", "uncorrect"))
            disk_rows = [
                ("Helse (SMART)", ("✓ " if sm.get("health") == "OK" and ok else "⚠️ ") +
                 (sm.get("health") or "–") + ("" if ok else _t(" – dårlige sektorer!"))),
                ("Temperatur", _temp_txt(sm.get("temp"))),
                ("Påslått", f"{sm['hours']:,} t ({sm['hours'] / 8766:.1f} år)".replace(",", " ")
                 if sm.get("hours") else "–"),
                ("Dårlige / ventende sektorer", f"{sm.get('realloc', '–')} / {sm.get('pending', '–')}"),
                ("Kabelfeil (CRC)", str(sm.get("crc", "–"))),
                ("Hodeparkeringer", f"{sm['load_cycles']:,}".replace(",", " ") if sm.get("load_cycles") else "–"),
            ]
        self._rows("disk", [("Disken", _t(s.get("spin") or "–")),
                            ("Leser / skriver", f"{fr(c['rd'])} / {fr(c['wr'])}"),
                            ("Opptatt", f"{c['disk_busy']:.0f} %", c["disk_busy"] / 100)] + disk_rows)
        self._rows("space", [(v["mount"], f"{fb(v['used'])} av {fb(v['size'])} ({fb(v['avail'])} ledig)",
                              v["used"] / v["size"] if v["size"] else 0) for v in s.get("volumes") or []]
                   or [("Plass", _t("hentes …"))])
        self._rows("net", [
            ("Hjemmenett", f"↓ {fr(c['rx'])}   ↑ {fr(c['tx'])}"),
            ("Linjefart", f"{s['link_mbit']} Mbit/s" if s.get("link_mbit") else "–"),
            ("Tailscale", f"↓ {fr(c['ts_rx'])}   ↑ {fr(c['ts_tx'])}" if c.get("ts_rx") is not None else _t("av")),
            ("Tailscale-maskiner på nett", str(s.get("ts_peers") if s.get("ts_peers") is not None else "–")),
        ])
        tor = s.get("torrent")
        self._rows("svc", [
            ("PC-er koblet til (SMB)", str(s.get("smb_clients") if s.get("smb_clients") is not None else "–")),
            ("Tjenester med feil", ("✓ 0" if s.get("failed_units") == 0 else f"⚠️ {s.get('failed_units', '–')}")),
            ("Torrent", (f"{tor['downloading']} {_t('laster ned')}, {tor['active']} {_t('aktive')} av {tor['total']} · "
                         f"↓ {fr(tor['down'])} ↑ {fr(tor['up'])}") if tor else "–"),
        ])
        self._rows("top", [(p["name"], f"{p['cpu']:.1f} % CPU · {fb(p['mem'])}") for p in s.get("top") or []]
                   or [("", _t("hentes …"))])
        return True


class NasCard(Gtk.Box):
    """Kort på Oversikt (av som standard): det viktigste fra NAS-en. Klikk åpner NAS-disken › Målinger."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.add_css_class("card")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side, v in (("top", 14), ("bottom", 14), ("start", 16), ("end", 16)):
            getattr(inner, f"set_margin_{side}")(v)
        self.append(inner)
        head = Gtk.Box(spacing=8)
        head.append(_lab(("heading",), label=_t("NAS-disken"), hexpand=True))
        self.status = _lab(("dim-label", "caption"), xalign=1)
        head.append(self.status)
        inner.append(head)
        row = Gtk.Box(spacing=8, homogeneous=True)
        self.v = {}
        for key, title in (("cpu", "CPU"), ("mem", "Minne"), ("temp", "Temp"), ("disk", "Disk")):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            col.append(_lab(("caption", "dim-label"), label=_t(title)))
            self.v[key] = _lab(("title-3", "numeric"))
            col.append(self.v[key])
            row.append(col)
        inner.append(row)
        self.spark = Spark([COLORS["cpu"], COLORS["mem"]], 100, 44)
        inner.append(self.spark)
        self.line = _lab(("caption", "numeric"), wrap=True)
        inner.append(self.line)
        self._timer = None
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if self._timer is None:
            self.refresh()
            self._timer = GLib.timeout_add(REFRESH_MS, self.refresh)

    def _stop(self):
        if self._timer is not None:
            GLib.source_remove(self._timer)
            self._timer = None

    def refresh(self):
        d = NS.snapshot()
        c, s, h = d["cur"], d["slow"], d["hist"]
        if not d["available"]:
            self.status.set_label(_t("ikke koblet til"))
            self.line.set_label(_t("Koble til under NAS-disken › Styring for å se målinger her."))
            return True
        if d["error"]:
            self.status.set_label("⚠️ " + _t("ingen kontakt"))
        if not c:
            self.line.set_label(_t("Henter …"))
            return True
        sm = s.get("smart") or {}
        self.status.set_label(("✓ " if sm.get("health") in ("OK", None) else "⚠️ ") + NS.fmt_uptime(c["uptime"]))
        self.v["cpu"].set_label(f"{c['cpu']:.0f} %")
        self.v["mem"].set_label(f"{c['mem_pct']:.0f} %")
        self.v["temp"].set_label(_temp_txt(c.get("soc_temp")))
        self.v["disk"].set_label(_temp_txt(sm.get("temp")) if sm.get("temp") else (_t(s.get("spin") or "–")))
        self.spark.set_data(h["cpu"], h["mem"])
        fr = lambda n: NS.fmt_bytes(n, True)  # noqa: E731
        data = next((v for v in s.get("volumes") or [] if v["mount"] == "Data"), None)
        parts = [f"↓ {fr(c['rx'])} ↑ {fr(c['tx'])}", f"{_t('disk')} {fr(c['rd'] + c['wr'])}"]
        if data:
            parts.append(f"{NS.fmt_bytes(data['avail'])} {_t('ledig')}")
        if s.get("spin"):
            parts.append(_t(s["spin"]))
        self.line.set_label(" · ".join(parts))
        return True


def open_stats(win):
    """Fra kortet på Oversikt: åpne NAS-disken › Målinger."""
    win.stack.set_visible_child_name("nas")

    def go():
        lz = getattr(win, "_lazy", {}).get("nas")
        page = lz[3] if lz else None
        if page is None:
            return True                                      # siden bygges fortsatt
        page.show_tab("maling")
        return False
    GLib.timeout_add(150, go)

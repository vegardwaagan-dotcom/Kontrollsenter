"""Fanen «Torrent» på NAS-siden: Transmission på NAS-en – legg til, følg med, styr og still inn."""
import threading

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

import i18n  # noqa: E402
import nasfiles as NF  # noqa: E402

_t = i18n.tr
FILTERS = ("Alle", "Aktive", "Ferdige", "På pause", "Feil")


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


def eta(sec):
    if sec is None or sec < 0:
        return ""
    if sec < 90:
        return f"{sec} s"
    if sec < 5400:
        return f"{sec // 60} min"
    if sec < 172800:
        return f"{sec // 3600} t {sec % 3600 // 60} min"
    return f"{sec // 86400} døgn"


def speed(n):
    return NF.human(n or 0) + "/s"


def short_dir(path):
    """/srv/dev-disk-by-uuid-…/Felles/Filmer -> Felles/Filmer"""
    parts = [p for p in (path or "").split("/") if p]
    if len(parts) >= 2 and parts[0] == "srv" and parts[1].startswith("dev-disk-by"):
        parts = parts[2:]
    return "/".join(parts) or path


def matches(t, flt):
    if flt == 1:
        return t.get("status") in (1, 2, 3, 4, 5, 6) and not t.get("done") or (t.get("rateDownload") or 0) > 0
    if flt == 2:
        return bool(t.get("done"))
    if flt == 3:
        return t.get("status") == 0
    if flt == 4:
        return bool(t.get("error") or t.get("hint"))
    return True


class TorrentPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.open_nas = None                    # settes av NAS-siden: open_nas(share, path)
        self.data, self.dests, self._busy, self._menu_open, self._timer = None, [], False, False, 0
        self._settings_loaded = False
        self._build_top()
        self._build_add()
        self._build_list()
        self._build_settings()
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop)
        self.add_controller(drop)
        self.connect("map", lambda *_: self._start())
        self.connect("unmap", lambda *_: self._stop())

    # ---------------------------------------------------------------- oppbygging
    def _build_top(self):
        c, i = _card("Torrent på NAS-en", "Nedlastingene går på NAS-en (Transmission) – PC-en kan være av. "
                                           "Dra en .torrent-fil hit for å legge den til.")
        self.stats = Gtk.Label(label=_t("Henter …"), xalign=0, wrap=True)
        i.append(self.stats)
        row = Gtk.Box(spacing=8)
        for lbl, fn in (("▶ Start alle", lambda *_: self._do("start", None)),
                        ("⏸ Pause alle", lambda *_: self._do("stop", None)),
                        ("↻ Oppdater", lambda *_: self.refresh())):
            b = Gtk.Button(label=_t(lbl))
            b.connect("clicked", fn)
            row.append(b)
        self.turtle = Gtk.ToggleButton(label=_t("🐢 Skilpaddefart"),
                                       tooltip_text=_t("Senk farten midlertidig (f.eks. når noen spiller eller strømmer)"))
        self.turtle_h = self.turtle.connect("toggled", self._turtle)
        row.append(self.turtle)
        i.append(row)
        self.msg = Gtk.Label(xalign=0, wrap=True)
        self.msg.add_css_class("caption")
        i.append(self.msg)
        self.append(c)

    def _build_add(self):
        c, i = _card("Legg til", "Lim inn en magnetlenke eller en lenke til en .torrent-fil – eller velg en fil fra PC-en.")
        row = Gtk.Box(spacing=8)
        self.uri = Gtk.Entry(placeholder_text=_t("magnet:?… eller https://…/fil.torrent"), hexpand=True)
        self.uri.connect("activate", lambda *_: self._add_uri())
        row.append(self.uri)
        add = Gtk.Button(label=_t("Legg til"))
        add.add_css_class("suggested-action")
        add.connect("clicked", lambda *_: self._add_uri())
        row.append(add)
        pick = Gtk.Button(label=_t("Velg .torrent-fil …"))
        pick.connect("clicked", self._pick_file)
        row.append(pick)
        i.append(row)
        row2 = Gtk.Box(spacing=8)
        row2.append(Gtk.Label(label=_t("Lagres i")))
        self.add_dest = Gtk.DropDown.new(Gtk.StringList.new([_t("Standardmappa")]), None)
        self.add_dest.set_hexpand(True)
        row2.append(self.add_dest)
        self.add_paused = Gtk.CheckButton(label=_t("Start på pause"))
        row2.append(self.add_paused)
        i.append(row2)
        self.append(c)

    def _build_list(self):
        c, i = _card("Nedlastinger")
        row = Gtk.Box(spacing=8)
        self.filter = Gtk.DropDown.new(Gtk.StringList.new([_t(f) for f in FILTERS]), None)
        self.filter.connect("notify::selected", lambda *_: self._render_list())
        row.append(self.filter)
        self.count = Gtk.Label(xalign=0, hexpand=True)
        self.count.add_css_class("dim-label")
        row.append(self.count)
        i.append(row)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        i.append(self.list)
        self.append(c)

    def _spin(self, grid, row, label, lo, hi, step, digits=0, tip=None):
        lb = Gtk.Label(label=_t(label), xalign=0, hexpand=True, wrap=True)
        sp = Gtk.SpinButton.new_with_range(lo, hi, step)
        sp.set_digits(digits)
        if tip:
            lb.set_tooltip_text(_t(tip))
        grid.attach(lb, 0, row, 1, 1)
        grid.attach(sp, 1, row, 1, 1)
        return sp

    def _build_settings(self):
        exp = Gtk.Expander(label=_t("Innstillinger og nettsiden"))
        c, i = _card("Fart og deling", "0 = ingen grense.")
        g = Gtk.Grid(column_spacing=12, row_spacing=8)
        self.s_down = self._spin(g, 0, "Maks nedlasting (kB/s)", 0, 1000000, 100)
        self.s_up = self._spin(g, 1, "Maks opplasting (kB/s)", 0, 1000000, 50)
        self.s_tdown = self._spin(g, 2, "🐢 Skilpaddefart ned (kB/s)", 1, 1000000, 50)
        self.s_tup = self._spin(g, 3, "🐢 Skilpaddefart opp (kB/s)", 1, 1000000, 10)
        self.s_ratio = self._spin(g, 4, "Slutt å dele ved delingsforhold", 0, 100, 0.5, 1,
                                  "Når du har delt så mye (2,0 = dobbelt så mye som du lastet ned), stopper delingen")
        self.s_idle = self._spin(g, 5, "Slutt å dele etter minutter uten aktivitet", 0, 100000, 10)
        self.s_queue = self._spin(g, 6, "Samtidige nedlastinger", 0, 50, 1, 0, "0 = ingen kø (alle samtidig)")
        g.attach(Gtk.Label(label=_t("Standardmappe for nye torrenter"), xalign=0), 0, 7, 1, 1)
        self.s_dir = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        g.attach(self.s_dir, 1, 7, 1, 1)
        self.s_start = Gtk.CheckButton(label=_t("Start nye torrenter med en gang"))
        g.attach(self.s_start, 0, 8, 2, 1)
        i.append(g)
        save = Gtk.Button(label=_t("Lagre innstillingene"), halign=Gtk.Align.START)
        save.add_css_class("suggested-action")
        save.connect("clicked", self._save_settings)
        i.append(save)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(c)
        c2, i2 = _card("Nettsiden (Transmission)", "Styr nedlastingene fra en nettleser på hjemmenettet. "
                                                    "Kontrollsenter har satt passordet.")
        self.web_lbl = Gtk.Label(label=_t("Trykk «Vis» for adresse og passord"), xalign=0, selectable=True, wrap=True)
        i2.append(self.web_lbl)
        r = Gtk.Box(spacing=8)
        for lbl, fn in (("Vis", self._web_show), ("Åpne nettsiden", self._web_open),
                        ("Lag nytt passord", self._web_reset)):
            b = Gtk.Button(label=_t(lbl))
            b.connect("clicked", fn)
            r.append(b)
        i2.append(r)
        box.append(c2)
        exp.set_child(box)
        self.append(exp)

    # ---------------------------------------------------------------- oppdatering
    def _start(self):
        self.refresh()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(5, self._auto)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _auto(self):
        if not self._menu_open and self.get_mapped():
            self.refresh(quiet=True)
        return True

    def refresh(self, quiet=False):
        if self._busy:
            return
        self._busy = True
        if not quiet and self.data is None:
            self.stats.set_label(_t("Henter fra NAS-en …"))
        import nastorrent

        def done(r):
            self._busy = False
            if isinstance(r, Exception):
                self.stats.set_label("✗ " + str(r))
                return
            self.data = r
            self._render()
        _bg(nastorrent.listing, done)

    def _render(self):
        d = self.data
        st, ses = d.get("stats") or {}, d.get("session") or {}
        free = d.get("free")
        self.stats.set_label(f"↓ {speed(st.get('down'))}   ↑ {speed(st.get('up'))}   ·   "
                             f"{st.get('active', 0)} aktive · {st.get('paused', 0)} på pause"
                             + (f"   ·   {NF.human(free)} ledig på NAS-en" if free is not None else "")
                             + (f"   ·   Transmission {str(ses.get('version') or '').split()[0]}" if ses.get("version") else ""))
        self.turtle.handler_block(self.turtle_h)
        self.turtle.set_active(bool(ses.get("alt-speed-enabled")))
        self.turtle.handler_unblock(self.turtle_h)
        dests = d.get("destinations") or []
        if dests != self.dests:
            self.dests = dests
            self.add_dest.set_model(Gtk.StringList.new([_t("Standardmappa")] + [short_dir(x) for x in dests]))
            self.s_dir.set_model(Gtk.StringList.new([short_dir(x) for x in dests]))
            self._settings_loaded = False
        if not self._settings_loaded:
            self._fill_settings(ses)
        self._render_list()

    def _fill_settings(self, ses):
        self._settings_loaded = True
        self.s_down.set_value(ses.get("speed-limit-down") if ses.get("speed-limit-down-enabled") else 0)
        self.s_up.set_value(ses.get("speed-limit-up") if ses.get("speed-limit-up-enabled") else 0)
        self.s_tdown.set_value(ses.get("alt-speed-down") or 50)
        self.s_tup.set_value(ses.get("alt-speed-up") or 50)
        self.s_ratio.set_value(ses.get("seedRatioLimit") if ses.get("seedRatioLimited") else 0)
        self.s_idle.set_value(ses.get("idle-seeding-limit") if ses.get("idle-seeding-limit-enabled") else 0)
        self.s_queue.set_value(ses.get("download-queue-size") if ses.get("download-queue-enabled") else 0)
        self.s_start.set_active(bool(ses.get("start-added-torrents", True)))
        if ses.get("download-dir") in self.dests:
            self.s_dir.set_selected(self.dests.index(ses["download-dir"]))

    def _render_list(self):
        if not self.data:
            return
        child = self.list.get_first_child()
        while child:
            nxt = child.get_next_sibling()
            self.list.remove(child)
            child = nxt
        all_t = sorted(self.data.get("torrents") or [], key=lambda t: (t.get("done", False), t.get("queuePosition", 0)))
        flt = self.filter.get_selected()
        shown = [t for t in all_t if matches(t, flt)]
        self.count.set_label(f"{len(shown)} av {len(all_t)}")
        if not shown:
            lb = Gtk.Label(label=_t("Ingen torrenter her ennå" if not all_t else "Ingen i dette utvalget"), xalign=0)
            lb.add_css_class("dim-label")
            self.list.append(lb)
            return
        for t in shown:
            self.list.append(self._row(t))

    def _row(self, t):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.add_css_class("card")
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        for side in ("top", "bottom", "start", "end"):
            getattr(inner, f"set_margin_{side}")(10)
        box.append(inner)
        top = Gtk.Box(spacing=8)
        name = Gtk.Label(label=t.get("name") or "?", xalign=0, hexpand=True, ellipsize=3)
        name.set_tooltip_text(t.get("name") or "")
        name.add_css_class("heading")
        top.append(name)
        pct = t.get("percentDone") or 0
        top.append(Gtk.Label(label=f"{pct * 100:.1f} %" if pct < 1 else "✓ 100 %"))
        inner.append(top)
        bar = Gtk.ProgressBar(fraction=min(1.0, max(0.0, pct)))
        if t.get("done"):
            bar.add_css_class("success")
        inner.append(bar)
        size = t.get("sizeWhenDone") or t.get("totalSize") or 0
        parts = [t.get("state", ""), f"{NF.human(size - (t.get('leftUntilDone') or 0))} av {NF.human(size)}"]
        if t.get("rateDownload"):
            parts.append("↓ " + speed(t["rateDownload"]))
        if t.get("rateUpload"):
            parts.append("↑ " + speed(t["rateUpload"]))
        if not t.get("done") and eta(t.get("eta")):
            parts.append("ferdig om " + eta(t.get("eta")))
        parts.append(f"delt {max(0, t.get('uploadRatio') or 0):.2f}×")
        parts.append(f"{t.get('peersConnected', 0)} tilkoblet"
                     + (f" · {t['seeds']} kilder" if (t.get("seeds") or -1) >= 0 else ""))
        sub = Gtk.Label(label=" · ".join(p for p in parts if p), xalign=0, wrap=True)
        sub.add_css_class("dim-label")
        sub.add_css_class("caption")
        inner.append(sub)
        warn = t.get("errorString") if t.get("error") else t.get("hint")
        if warn:
            w = Gtk.Label(label="⚠ " + warn, xalign=0, wrap=True)
            w.add_css_class("warning" if not t.get("error") else "error")
            w.add_css_class("caption")
            inner.append(w)
        btns = Gtk.Box(spacing=6)
        paused = t.get("status") == 0
        tb = Gtk.Button(label=_t("▶ Start" if paused else "⏸ Pause"))
        tb.connect("clicked", lambda *_a, i=t["id"], p=paused: self._do("start" if p else "stop", [i]))
        btns.append(tb)
        if t.get("nas") and self.open_nas:
            ob = Gtk.Button(label=_t("📁 Åpne mappa"), tooltip_text=short_dir(t.get("downloadDir")))
            ob.connect("clicked", lambda *_a, n=t["nas"]: self.open_nas(n[0], n[1]))
            btns.append(ob)
        mb = Gtk.MenuButton(label=_t("Mer …"))
        pop = Gtk.Popover()
        pb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        for lbl, fn in (
                ("⏩ Start nå (forbi køen)", lambda i=t["id"]: self._do("start-now", [i])),
                ("🔍 Kontroller filene", lambda i=t["id"]: self._do("verify", [i])),
                ("📡 Spør trackerne på nytt", lambda i=t["id"]: self._do("reannounce", [i])),
                ("⤒ Først i køen", lambda i=t["id"]: self._do("queue-top", [i])),
                ("⤓ Sist i køen", lambda i=t["id"]: self._do("queue-bottom", [i])),
                ("🗂 Velg filer …", lambda i=t["id"]: self._files_dialog(i)),
                ("➜ Flytt til mappe …", lambda tt=t: self._move_dialog(tt)),
                ("✕ Fjern fra listen", lambda tt=t: self._remove(tt, False)),
                ("🗑 Fjern og slett filene", lambda tt=t: self._remove(tt, True))):
            b = Gtk.Button(label=_t(lbl))
            b.add_css_class("flat")
            b.get_child().set_xalign(0)
            b.connect("clicked", lambda _b, f=fn, p=pop: (p.popdown(), f()))
            pb.append(b)
        pop.set_child(pb)
        pop.connect("show", lambda *_: setattr(self, "_menu_open", True))
        pop.connect("closed", lambda *_: setattr(self, "_menu_open", False))
        mb.set_popover(pop)
        btns.append(mb)
        inner.append(btns)
        return box

    # ---------------------------------------------------------------- handlinger
    def _say(self, r):
        self.msg.set_label(("✗ " if isinstance(r, Exception) else "") + str(r))

    def _run(self, fn, label=None):
        self.msg.set_label(_t(label or "Arbeider …"))

        def done(r):
            self._say(r)
            self.refresh(quiet=True)
        _bg(fn, done)

    def _do(self, op, ids):
        import nastorrent
        self._run(lambda: nastorrent.act(op, ids))

    def _turtle(self, btn):
        import nastorrent
        on = btn.get_active()
        self._run(lambda: nastorrent.set_session(**{"alt-speed-enabled": on}))

    def _chosen_dir(self):
        n = self.add_dest.get_selected()
        return self.dests[n - 1] if 0 < n <= len(self.dests) else None

    def _add_uri(self):
        import nastorrent
        uri, folder, paused = self.uri.get_text().strip(), self._chosen_dir(), self.add_paused.get_active()
        if not uri:
            return
        self.uri.set_text("")
        self._run(lambda: nastorrent.add(uri, folder=folder, paused=paused), "Legger til …")

    def _add_files(self, paths):
        import nastorrent
        folder, paused = self._chosen_dir(), self.add_paused.get_active()

        def work():
            out = [nastorrent.add_file(p, folder=folder, paused=paused) for p in paths]
            return " · ".join(out)
        self._run(work, "Legger til …")

    def _pick_file(self, *_):
        dlg = Gtk.FileDialog(title=_t("Velg .torrent-filer"))
        f = Gtk.FileFilter()
        f.set_name(_t("Torrent-filer"))
        f.add_pattern("*.torrent")
        store = Gio.ListStore.new(Gtk.FileFilter)
        store.append(f)
        dlg.set_filters(store)

        def done(d, res):
            try:
                files = d.open_multiple_finish(res)
            except GLib.Error:
                return
            paths = [files.get_item(i).get_path() for i in range(files.get_n_items())]
            if paths:
                self._add_files([p for p in paths if p])
        dlg.open_multiple(self.get_root(), None, done)

    def _on_drop(self, _t_, value, *_):
        paths = [f.get_path() for f in value.get_files() if f.get_path()]
        paths = [p for p in paths if p.lower().endswith(".torrent")]
        if not paths:
            self.msg.set_label(_t("Bare .torrent-filer kan slippes her"))
            return False
        self._add_files(paths)
        return True

    def _remove(self, t, delete):
        import nastorrent
        dlg = Adw.AlertDialog(heading=_t("Slette filene også?" if delete else "Fjerne fra listen?"),
                              body=(t.get("name") or "") + "\n\n" + _t(
                                  "Torrenten fjernes, og de nedlastede filene slettes fra NAS-en. Det kan ikke angres."
                                  if delete else "Torrenten fjernes fra listen. De nedlastede filene blir liggende."))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Slett" if delete else "Fjern"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "ok" and self._run(
            lambda: nastorrent.act("remove-data" if delete else "remove", [t["id"]])))
        dlg.present(self.get_root())

    def _move_dialog(self, t):
        import nastorrent
        if not self.dests:
            return
        dlg = Adw.AlertDialog(heading=_t("Flytt til mappe"),
                              body=(t.get("name") or "") + "\n" + _t("Filene flyttes på NAS-en, og delingen fortsetter."))
        dd = Gtk.DropDown.new(Gtk.StringList.new([short_dir(x) for x in self.dests]), None)
        if t.get("downloadDir") in self.dests:
            dd.set_selected(self.dests.index(t["downloadDir"]))
        dlg.set_extra_child(dd)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Flytt"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.connect("response", lambda _d, r: r == "ok" and self._run(
            lambda: nastorrent.move([t["id"]], self.dests[dd.get_selected()]), "Flytter …"))
        dlg.present(self.get_root())

    def _files_dialog(self, tid):
        import nastorrent

        def show(r):
            if isinstance(r, Exception):
                self._say(r)
                return
            dlg = Adw.AlertDialog(heading=_t("Velg filer"), body=r.get("name", ""))
            lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            checks = []
            for f in r.get("files", [])[:2000]:
                pct = (f["done"] / f["size"] * 100) if f["size"] else 100
                cb = Gtk.CheckButton(label=f"{f['name']}  ({NF.human(f['size'])}, {pct:.0f} %)", active=f["wanted"])
                checks.append((f, cb))
                lst.append(cb)
            sc = Gtk.ScrolledWindow(min_content_height=300, min_content_width=560, child=lst)
            dlg.set_extra_child(sc)
            dlg.add_response("cancel", _t("Avbryt"))
            dlg.add_response("ok", _t("Lagre"))
            dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

            def resp(_d, rr):
                if rr != "ok":
                    return
                want = [f["i"] for f, cb in checks if cb.get_active() and not f["wanted"]]
                drop = [f["i"] for f, cb in checks if not cb.get_active() and f["wanted"]]
                if want or drop:
                    self._run(lambda: nastorrent.set_files(tid, want, drop))
            dlg.connect("response", resp)
            dlg.present(self.get_root())
        self.msg.set_label(_t("Henter fillisten …"))
        _bg(lambda: nastorrent.files(tid), show)

    def _save_settings(self, *_):
        import nastorrent
        down, up = int(self.s_down.get_value()), int(self.s_up.get_value())
        ratio, idle, q = self.s_ratio.get_value(), int(self.s_idle.get_value()), int(self.s_queue.get_value())
        kw = {"speed-limit-down-enabled": down > 0, "speed-limit-up-enabled": up > 0,
              "alt-speed-down": int(self.s_tdown.get_value()), "alt-speed-up": int(self.s_tup.get_value()),
              "seedRatioLimited": ratio > 0, "idle-seeding-limit-enabled": idle > 0,
              "download-queue-enabled": q > 0, "start-added-torrents": self.s_start.get_active()}
        if down > 0:
            kw["speed-limit-down"] = down
        if up > 0:
            kw["speed-limit-up"] = up
        if ratio > 0:
            kw["seedRatioLimit"] = ratio
        if idle > 0:
            kw["idle-seeding-limit"] = idle
        if q > 0:
            kw["download-queue-size"] = q
        n = self.s_dir.get_selected()
        if 0 <= n < len(self.dests):
            kw["download-dir"] = self.dests[n]
        self._settings_loaded = False
        self._run(lambda: nastorrent.set_session(**kw), "Lagrer …")

    def _web_show(self, *_):
        import nastorrent

        def done(r):
            if isinstance(r, Exception):
                self.web_lbl.set_label("✗ " + str(r))
                return
            self._web = r
            self.web_lbl.set_label(f"{r['url']}\n{_t('Bruker')}: {r['user']}\n{_t('Passord')}: {r['password']}"
                                   if r.get("known") else _t("Passordet er ukjent – trykk «Lag nytt passord»"))
        _bg(nastorrent.web_info, done)

    def _web_open(self, *_):
        import nasctl
        url = f"http://{nasctl.cfg().get('host') or 'nas.local'}:{(self.data or {}).get('web_port', 9091)}/"
        Gtk.UriLauncher.new(url).launch(self.get_root(), None, None)

    def _web_reset(self, *_):
        import nasctl
        import nastorrent

        def run(pw=None):
            def done(r):
                if isinstance(r, nasctl.SudoPasswordRequired):
                    self._ask_sudo(run)
                    return
                self._say(r)
                if not isinstance(r, Exception):
                    self._web_show()
            _bg(lambda: nastorrent.setup(pw), done)
        dlg = Adw.AlertDialog(heading=_t("Lage nytt passord?"),
                              body=_t("Transmission startes på nytt med et nytt passord. Nedlastingene fortsetter. "
                                      "Andre programmer som er logget inn på nettsiden må bruke det nye passordet."))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Lag nytt"))
        dlg.connect("response", lambda _d, r: r == "ok" and run())
        dlg.present(self.get_root())

    def _ask_sudo(self, then):
        dlg = Adw.AlertDialog(heading=_t("Sudo-passord på NAS-en"),
                              body=_t("Dette krever administratorrettigheter på NAS-en."))
        pw = Gtk.PasswordEntry(show_peek_icon=True, activates_default=True)
        dlg.set_extra_child(pw)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Kjør"))
        dlg.set_default_response("ok")
        dlg.connect("response", lambda _d, r: r == "ok" and pw.get_text() and then(pw.get_text()))
        dlg.present(self.get_root())


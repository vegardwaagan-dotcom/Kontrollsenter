"""Fanene «Funksjoner» og «Sikkerhetskopi» på NAS-siden."""
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

import i18n  # noqa: E402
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
    i = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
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
    while (c := box.get_first_child()) is not None:
        box.remove(c)


def _lbl(text="", dim=False, small=False, sel=False):
    lb = Gtk.Label(label=text, xalign=0, wrap=True, selectable=sel)
    if dim:
        lb.add_css_class("dim-label")
    if small:
        lb.add_css_class("caption")
    return lb


def _btn(label, fn, css=None, tip=None):
    b = Gtk.Button(label=_t(label), halign=Gtk.Align.START, valign=Gtk.Align.CENTER)   # aldri strukket over hele kortet
    if css:
        b.add_css_class(css)
    if tip:
        b.set_tooltip_text(_t(tip))
    b.connect("clicked", lambda *_: fn())
    return b


def _switch(label, active, on_set):
    row = Gtk.Box(spacing=10)
    row.append(_lbl(_t(label)))
    row.get_first_child().set_hexpand(True)
    sw = Gtk.Switch(active=bool(active), valign=Gtk.Align.CENTER)
    sw.connect("notify::active", lambda s, _p: on_set(s.get_active()))
    row.append(sw)
    return row, sw


def _time_entry(value):
    e = Gtk.Entry(text=value, width_chars=5, max_width_chars=5, max_length=5, input_purpose=Gtk.InputPurpose.DIGITS,
                  hexpand=False, halign=Gtk.Align.START, xalign=0.5)
    return e


def _ago(t):
    if not t:
        return _t("aldri")
    d = time.time() - t
    if d < 90:
        return _t("nå nettopp")
    if d < 5400:
        return f"{int(d // 60)} min siden"
    if d < 129600:
        return f"{int(d // 3600)} t siden"
    return time.strftime("%d.%m %H:%M", time.localtime(t))


# ====================================================================== Funksjoner
class FunkPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.open_nas = None                       # settes av NAS-siden: open_nas(deling, mappe)
        self.st = None
        self.msg = _lbl(_t("Henter fra NAS-en …"), dim=True, small=True)
        self.append(self.msg)
        self.boxes = {}
        for key in ("bare", "finn", "papirkurv", "dlna", "torrent", "hent", "del", "disk", "plass", "sky", "leggetid",
                    "oppdater", "vekk", "logg"):
            b = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            self.boxes[key] = b
            self.append(b)
        self._loaded = False
        self._timer = 0
        self.connect("map", lambda *_: self._first())
        self.connect("unmap", lambda *_: self._stop())

    def _first(self):
        if not self._loaded:
            self._loaded = True
            self.refresh()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(6, self._tick)

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self):
        if getattr(self, "_hent_active", False) and self.get_mapped():
            self._load_hent()
        return True

    def say(self, r):
        self.msg.set_label(("✗ " if isinstance(r, Exception) else "") + str(r))

    def do(self, fn, then=None, label="Arbeider på NAS-en …"):
        self.msg.set_label(_t(label))

        def done(r):
            self.say(r if not isinstance(r, dict) else r.get("msg", "OK ✓"))
            if then and not isinstance(r, Exception):
                then()
        _bg(fn, done)

    def setting(self, **kw):
        import nasfunk
        self.do(lambda: (nasfunk.settings(**kw), "Lagret ✓")[1], self.refresh, "Lagrer på NAS-en …")

    def refresh(self):
        import nasfunk

        def done(st):
            if isinstance(st, Exception):
                self.say(st)
                return
            self.st = st
            self.msg.set_label("")
            bare = bool((st.get("conf") or {}).get("bare_deling"))
            for k in self.boxes:
                show = k == "bare" or not bare                  # «Bare deling»: bare bryteren vises
                self.boxes[k].set_visible(show)
                if show:
                    getattr(self, f"_r_{k}")(st)
        _bg(nasfunk.status, done)

    def _put(self, key, card):
        _clear(self.boxes[key])
        self.boxes[key].append(card)

    # ------------------------------------------------------------ bare deling
    def _r_bare(self, st):
        conf = st.get("conf") or {}
        on, tor = bool(conf.get("bare_deling")), bool(conf.get("bare_torrent"))
        c, i = _card("🧊 Bare deling (Samba og Tailscale)",
                     "Slår av alle NAS-funksjonene Kontrollsenter har lagt på: torrent, film på TV-en (DLNA), "
                     "delelenker, disk-varsler, nattjobber (opprydding, plakater, undertekster), leggetid, sky-backup og "
                     "søkeregisteret. Papirkurven og loggen i delingene slås også av. Fildeling (Samba), Tailscale, "
                     "SSH, nettvakten og Debian sine sikkerhetsoppdateringer kjører videre. Slår du den av igjen, "
                     "kommer alt tilbake slik det var.")
        row, _sw = _switch("Bare deling", on, lambda v: self._set_bare(bare_deling=v))
        i.append(row)
        row2, sw2 = _switch("Behold torrent (overstyrer «Bare deling»)", tor,
                            lambda v: self._set_bare(bare_torrent=v))
        sw2.set_sensitive(on)
        i.append(row2)
        if on:
            i.append(_lbl(_t("✓ NAS-en kjører bare fildeling og Tailscale" + (" – og torrent." if tor else ".")),
                          small=True))
        self._put("bare", c)

    def _set_bare(self, **kw):
        import nasfunk
        self.do(lambda: (nasfunk.settings(**kw), "Lagret ✓ – NAS-en er oppdatert")[1], self.refresh,
                "Slår av og på tjenester på NAS-en …")

    # ------------------------------------------------------------ søk
    def _r_finn(self, st):
        c, i = _card("🔎 Søk på NAS-en", "Finn filer og mapper på hele NAS-en på et øyeblikk.")
        row = Gtk.Box(spacing=8)
        e = Gtk.SearchEntry(hexpand=True, placeholder_text=_t("Filnavn, f.eks. «sommer 2024» eller «.pdf»"))
        row.append(e)
        i.append(row)
        res = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        i.append(res)

        def go(*_):
            import nasfunk
            q = e.get_text().strip()
            if len(q) < 2:
                return
            _clear(res)
            res.append(_lbl(_t("Søker …"), dim=True, small=True))

            def done(r):
                _clear(res)
                if isinstance(r, Exception):
                    res.append(_lbl("✗ " + str(r)))
                    return
                if not r:
                    res.append(_lbl(_t("Ingen treff"), dim=True))
                for h in r[:60]:
                    folder, _s, name = h["sti"].rpartition("/")
                    b = Gtk.Button(label=("📁 " if h["dir"] else "📄 ") + f"{h['deling']}/{h['sti']}")
                    b.add_css_class("flat")
                    b.get_child().set_xalign(0)
                    b.get_child().set_ellipsize(3)
                    target = h["sti"] if h["dir"] else folder
                    b.connect("clicked", lambda *_a, s=h["deling"], p=target: self.open_nas and self.open_nas(s, p))
                    res.append(b)
                if len(r) > 60:
                    res.append(_lbl(f"… og {len(r) - 60} til – søk mer presist", dim=True, small=True))
            _bg(lambda: nasfunk.finn(q), done)
        e.connect("activate", go)
        row.append(_btn("Søk", go, "suggested-action"))
        self._put("finn", c)

    # ------------------------------------------------------------ papirkurv
    def _r_papirkurv(self, st):
        import nasfunk
        conf = st["conf"]
        c, i = _card("🗑 Papirkurv", "Det som slettes fra delingene havner i en skjult papirkurv og kan hentes tilbake.")
        row, _sw = _switch("Papirkurv på", conf["papirkurv"], lambda v: self.setting(papirkurv=v))
        i.append(row)
        r2 = Gtk.Box(spacing=8)
        r2.append(_lbl(_t("Slett for godt etter (dager)")))
        sp = Gtk.SpinButton.new_with_range(1, 365, 1)
        sp.set_value(conf["papirkurv_dager"])
        r2.append(sp)
        r2.append(_btn("Lagre", lambda: self.setting(papirkurv_dager=int(sp.get_value()))))
        i.append(r2)
        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        i.append(lst)

        def load():
            def done(r):
                _clear(lst)
                if isinstance(r, Exception):
                    lst.append(_lbl("✗ " + str(r)))
                    return
                lst.append(_lbl(f"{r['antall']} filer · {NF.human(r['b'])}", dim=True, small=True))
                for f in r["filer"][:25]:
                    rr = Gtk.Box(spacing=6)
                    rr.append(_lbl(f"{f['deling']}/{f['sti'].split('/', 1)[-1]}  ·  {NF.human(f['b'])}  ·  "
                                   f"{_ago(f['t'])}", small=True))
                    rr.get_first_child().set_hexpand(True)
                    rr.get_first_child().set_ellipsize(3)
                    rr.append(_btn("Gjenopprett", lambda ff=f: self.do(
                        lambda: nasfunk.gjenopprett(ff["deling"], ff["sti"]), load)))
                    lst.append(rr)
            _bg(nasfunk.papirkurv, done)
        r3 = Gtk.Box(spacing=8)
        r3.append(_btn("Vis innhold", load))
        r3.append(_btn("Tøm papirkurven …", lambda: self._confirm(
            "Tømme papirkurven?", "Alt i papirkurvene slettes for godt.", "Tøm",
            lambda: self.do(nasfunk.papirkurv_tom, load)), "destructive-action"))
        i.append(r3)
        self._put("papirkurv", c)

    # ------------------------------------------------------------ DLNA
    def _r_dlna(self, st):
        conf, d = st["conf"], st.get("dlna") or {}
        c, i = _card("📺 Film og TV (DLNA)", "TV-en, PlayStation og Xbox finner NAS-en under «Medier» – filmer, serier, "
                                            "bilder og musikk spilles rett fra NAS-en uten ekstra app.")
        row, _sw = _switch("Del med TV-er på hjemmenettet", conf["dlna"], lambda v: self.setting(dlna=v))
        i.append(row)
        if conf["dlna"]:
            i.append(_lbl(f"{'● Kjører' if d.get('aktiv') else '○ Starter …'} som «{conf.get('dlna_navn', 'NAS')}» · "
                          f"{d.get('filmer') or 0} videoer · {d.get('bilder') or 0} bilder · {d.get('musikk') or 0} "
                          f"sanger", dim=True, small=True))
            i.append(_lbl(_t("Mapper: Felles/Filmer, Serier, Nedlastninger, Bilder og Musikk. Nye filer dukker opp "
                             "av seg selv."), dim=True, small=True))
        self._put("dlna", c)

    # ------------------------------------------------------------ torrent
    def _r_torrent(self, st):
        conf = st["conf"]
        c, i = _card("🧲 Torrent-automatikk")
        row, _ = _switch("Sorter ferdige nedlastinger (filmer → Filmer, serier → Serier/Navn/Sesong)",
                         conf["torrent_sorter"], lambda v: self.setting(torrent_sorter=v))
        i.append(row)
        row, _ = _switch("Slippmappe: .torrent-filer i Felles/Torrent starter av seg selv", conf["torrent_slippmappe"],
                         lambda v: self.setting(torrent_slippmappe=v))
        i.append(row)
        row, _ = _switch("🐢 Skilpaddefart etter tidsplan", conf["skilpadde_tidsplan"],
                         lambda v: self.setting(skilpadde_tidsplan=v))
        i.append(row)
        r2 = Gtk.Box(spacing=8)
        r2.append(_lbl(_t("Fra")))
        fra = _time_entry(conf["skilpadde_fra"])
        r2.append(fra)
        r2.append(_lbl(_t("til")))
        til = _time_entry(conf["skilpadde_til"])
        r2.append(til)
        r2.append(_btn("Lagre", lambda: self.setting(skilpadde_fra=fra.get_text(), skilpadde_til=til.get_text())))
        i.append(r2)
        self._put("torrent", c)

    # ------------------------------------------------------------ hent
    def _r_hent(self, st):
        import nasfunk
        c, i = _card("⬇️ Last ned fra lenke", "Lim inn en vanlig nedlastingslenke – NAS-en henter fila selv til "
                                              "Felles/Nedlastninger, også når PC-en og telefonen er av.")
        row = Gtk.Box(spacing=8)
        e = Gtk.Entry(hexpand=True, placeholder_text="https://…")
        row.append(e)

        def go(*_):
            url = e.get_text().strip()
            if url:
                e.set_text("")
                self._hent_active = True
                self.do(lambda: nasfunk.hent(url), self._load_hent)
        e.connect("activate", go)
        row.append(_btn("Last ned", go, "suggested-action"))
        i.append(row)
        self.hent_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        i.append(self.hent_list)
        self._put("hent", c)
        self._load_hent()

    def _load_hent(self):
        import nasfunk

        def done(r):
            if isinstance(r, Exception):
                return
            _clear(self.hent_list)
            self._hent_active = any(j["aktiv"] for j in r)
            for j in r[:8]:
                rr = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
                name = j.get("fil") or j["url"].rsplit("/", 1)[-1][:60]
                state = ("⏳ " + (f"{j['prosent']} %" if j.get("prosent") is not None else "starter …")) if j["aktiv"] \
                    else ("✗ " + (j.get("grunn") or "feilet")) if j["feil"] else "✓ ferdig"
                top = Gtk.Box(spacing=6)
                top.append(_lbl(f"{name}  ·  {state}", small=True))
                top.get_first_child().set_hexpand(True)
                if j["aktiv"]:
                    top.append(_btn("Stopp", lambda jid=j["id"]: self.do(lambda: nasfunk.hent_stopp(jid), self._load_hent)))
                rr.append(top)
                if j["aktiv"] and j.get("prosent") is not None:
                    rr.append(Gtk.ProgressBar(fraction=j["prosent"] / 100))
                self.hent_list.append(rr)
        _bg(nasfunk.hent_liste, done)

    # ------------------------------------------------------------ delelenker
    def _r_del(self, st):
        import nasfunk
        c, i = _card("🔗 Delelenker", "Lag en lenke til en fil under «Filer» (⋯ → Del lenke). Lenken virker hjemme og "
                                     "gjennom Tailscale, og slutter å virke av seg selv.")
        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        i.append(lst)

        def load():
            def done(r):
                _clear(lst)
                if isinstance(r, Exception):
                    lst.append(_lbl("✗ " + str(r)))
                    return
                if not r:
                    lst.append(_lbl(_t("Ingen aktive lenker"), dim=True, small=True))
                for x in r:
                    rr = Gtk.Box(spacing=6)
                    rr.append(_lbl(f"{x['navn']}  ·  utløper {time.strftime('%d.%m %H:%M', time.localtime(x['utloper']))}"
                                   f"  ·  hentet {x.get('hentet', 0)}×", small=True))
                    rr.get_first_child().set_hexpand(True)
                    rr.append(_btn("Kopier", lambda u=x["url"]: (Gdk.Display.get_default().get_clipboard().set(u),
                                                                self.say(_t("Lenken er kopiert")))))
                    rr.append(_btn("Slett", lambda tk=x["token"]: self.do(lambda: nasfunk.del_slett(tk), load)))
                    lst.append(rr)
            _bg(nasfunk.del_liste, done)
        self.load_del = load
        load()
        self._put("del", c)

    # ------------------------------------------------------------ diskhelse
    def _r_disk(self, st):
        import nasfunk
        conf = st["conf"]
        c, i = _card("🩺 Diskhelse", "Kort test hver natt kl. 02 og full test første søndag i måneden. Du får varsel "
                                    "hvis disken viser tegn til slitasje eller blir for varm.")
        lb = _lbl(_t("Henter …"), dim=True, small=True)
        i.append(lb)

        def done(r):
            if isinstance(r, Exception):
                lb.set_label("✗ " + str(r))
                return
            t = r.get("tester") or []
            lb.set_label(f"{'✓ Frisk' if r.get('ok') else '⚠ Sjekk disken'} · {r.get('temp')} °C · "
                         f"{(r.get('timer') or 0) // 24} døgn i drift · dårlige sektorer: {r.get('omallokert')} · "
                         f"ventende: {r.get('ventende')}" + (f"\nSiste test: {t[0]['type']} – {t[0]['status']}" if t else
                                                             "\nIngen tester kjørt ennå"))
        _bg(nasfunk.smart, done)
        r2 = Gtk.Box(spacing=8)
        r2.append(_btn("Start full test nå", lambda: self.do(nasfunk.smart_test)))
        r2.append(_lbl(_t("Spinn ned disken etter (min, 0 = aldri)")))
        sp = Gtk.SpinButton.new_with_range(0, 330, 10)
        sp.set_value(conf["spinndown_min"])
        r2.append(sp)
        r2.append(_btn("Lagre", lambda: self.setting(spinndown_min=int(sp.get_value()))))
        i.append(r2)
        i.append(_lbl(_t("Disken spinner bare ned når ingenting bruker den (ingen torrenter som deler, ingen film)."),
                      dim=True, small=True))
        self._put("disk", c)

    # ------------------------------------------------------------ plass, dubletter og kvoter
    def _r_plass(self, st):
        import nasfunk
        conf = st["conf"]
        c, i = _card("📊 Hva tar plass?", "Oppdateres hver natt (03:30).")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        i.append(box)

        def done(p):
            _clear(box)
            if isinstance(p, Exception) or not p.get("t"):
                box.append(_lbl(_t("Ikke laget ennå – trykk «Lag nå» (tar noen minutter)"), dim=True))
                return
            used = p["total"] - p["ledig"]
            box.append(_lbl(f"{NF.human(used)} brukt av {NF.human(p['total'])} · {NF.human(p['ledig'])} ledig · "
                             f"papirkurv {NF.human(p['papirkurv'])} · laget {_ago(p['t'])}", small=True))
            box.append(Gtk.ProgressBar(fraction=used / p["total"] if p["total"] else 0))
            kv = conf.get("kvoter") or {}
            for name, b in sorted(p["delinger"].items(), key=lambda kv_: -kv_[1]):
                lim = kv.get(name)
                txt = f"{name}: {NF.human(b)}" + (f" av {lim} GB" if lim else "")
                box.append(_lbl(txt, small=True))
                if lim:
                    pb = Gtk.ProgressBar(fraction=min(1, b / (lim * 1024 ** 3)))
                    if b > lim * 1024 ** 3 * 0.9:
                        pb.add_css_class("error")
                    box.append(pb)
            box.append(_lbl(_t("Største mapper:"), dim=True, small=True))
            for m in p["mapper"][:8]:
                b = Gtk.Button(label=f"{m['deling']}/{m['mappe']}  ·  {NF.human(m['b'])}")
                b.add_css_class("flat")
                b.get_child().set_xalign(0)
                b.connect("clicked", lambda *_a, s=m["deling"], f=m["mappe"]: self.open_nas and self.open_nas(s, f))
                box.append(b)
            if p["dubletter"]:
                spare = sum(d["b"] * (len(d["filer"]) - 1) for d in p["dubletter"])
                box.append(_lbl(f"Dubletter: {len(p['dubletter'])} (kan spare {NF.human(spare)})", dim=True, small=True))
                for d in p["dubletter"][:6]:
                    box.append(_lbl("• " + "  =  ".join(f.split("/", 1)[-1] for f in d["filer"][:3]) +
                                    f"  ({NF.human(d['b'])})", small=True, sel=True))
        _bg(lambda: nasfunk.plass(), done)
        r2 = Gtk.Box(spacing=8)
        r2.append(_btn("Lag nå", lambda: self.do(lambda: (nasfunk.plass(ny=True),
                                                          "Lager oversikten – kom tilbake om noen minutter")[1])))
        r2.append(_btn("Kvoter …", lambda: self._quota_dialog(conf)))
        i.append(r2)
        self._put("plass", c)

    def _quota_dialog(self, conf):
        dlg = Adw.AlertDialog(heading=_t("Plasskvoter"), body=_t("Maks GB per deling (0 = ingen grense). Du får varsel "
                                                                 "når en deling har brukt 90 %."))
        g = Gtk.Grid(column_spacing=10, row_spacing=6)
        spins = {}
        names = sorted(set((self.st.get("plass") or {}).get("delinger", {}) or {}) | set(conf.get("kvoter") or {})) or \
            ["Felles", "Vegard", "William", "Tiril"]
        for n, name in enumerate(names):
            g.attach(_lbl(name), 0, n, 1, 1)
            sp = Gtk.SpinButton.new_with_range(0, 10000, 50)
            sp.set_value((conf.get("kvoter") or {}).get(name, 0))
            g.attach(sp, 1, n, 1, 1)
            spins[name] = sp
        dlg.set_extra_child(g)
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Lagre"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.connect("response", lambda _d, r: r == "ok" and self.setting(
            kvoter={k: int(s.get_value()) for k, s in spins.items() if s.get_value() > 0}))
        dlg.present(self.get_root())

    # ------------------------------------------------------------ sky-backup
    def _r_sky(self, st):
        import nassky
        conf = st["conf"]
        c, i = _card("☁️ Sky-backup (kryptert)", "Valgte mapper sendes kryptert til skyen hver natt – NAS-en gjør det selv, "
                                                 "PC-en trenger ikke stå på. Beskytter mot brann, tyveri og diskkrasj.")
        lb = _lbl(_t("Henter …"), dim=True, small=True)
        i.append(lb)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        i.append(body)

        def got(s):
            _clear(body)
            if isinstance(s, Exception):
                lb.set_label("✗ " + str(s))
                return
            last = s.get("sist") or {}
            lb.set_label((f"● Koblet til {nassky.PROVIDERS.get(s.get('type'), s.get('type'))}" if s.get("koblet") else
                          "○ Ikke koblet til en skytjeneste") +
                         (" · ⏳ sender nå …" if s.get("kjorer") else "") +
                         (f" · sist {_ago(last.get('slutt'))}: {'✓ OK' if last.get('ok') else '✗ ' + '; '.join(last.get('feil') or [])}"
                          if last.get("slutt") else ""))
            row = Gtk.Box(spacing=8)
            keys = list(nassky.PROVIDERS)
            dd = Gtk.DropDown.new(Gtk.StringList.new([nassky.PROVIDERS[k] for k in keys]), None)
            if s.get("type") in keys:
                dd.set_selected(keys.index(s["type"]))
            row.append(dd)

            def connect():
                def done(r):
                    GLib.idle_add(lambda: (self.say(r), self.refresh(), False)[2])
                self.say(nassky.connect(keys[dd.get_selected()], done))
            row.append(_btn("Koble til …" if not s.get("koblet") else "Koble til på nytt …", connect,
                            None if s.get("koblet") else "suggested-action"))
            body.append(row)
            if not s.get("koblet"):
                return
            sw_row, _sw = _switch("Sky-backup på (kjører hver natt)", conf.get("sky", False),
                                  lambda v: self.setting(sky=v))
            body.prepend(sw_row)
            body.append(_lbl(_t("Mapper som sendes:"), small=True))
            flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
            body.append(flow)
            chosen, checks = set(conf.get("sky_mapper") or []), []

            def gotc(ch):
                for m in (ch if not isinstance(ch, Exception) else []):
                    cb = Gtk.CheckButton(label=m.rstrip("/"), active=m in chosen)
                    checks.append((m, cb))
                    flow.append(cb)
            _bg(nassky.choices, gotc)
            r2 = Gtk.Box(spacing=8)
            r2.append(_lbl(_t("Kl.")))
            kl = _time_entry(conf.get("sky_kl", "04:30"))
            r2.append(kl)
            r2.append(_lbl(_t("Maks fart (Mbit/s)")))
            sp = Gtk.SpinButton.new_with_range(1, 1000, 1)
            sp.set_value(conf.get("sky_fart_mbit", 8))
            r2.append(sp)
            body.append(r2)
            r3 = Gtk.Box(spacing=8)
            r3.append(_btn("Lagre", lambda: self.setting(sky_kl=kl.get_text(), sky_fart_mbit=int(sp.get_value()),
                                                        sky_mapper=[m for m, cb in checks if cb.get_active()]),
                           "suggested-action"))
            r3.append(_btn("Kjør nå", lambda: self.do(nassky.run_now)))
            r3.append(_btn("Vis krypteringspassord", lambda: self.do(
                lambda: "Krypteringspassord (ta vare på det): " + str(nassky.password()))))
            body.append(r3)
        _bg(nassky.status, got)
        self._put("sky", c)

    # ------------------------------------------------------------ leggetid
    def _r_leggetid(self, st):
        import nasfunk
        conf = st["conf"]
        c, i = _card("🌙 Leggetid for NAS-en", "Valgte PC-er og mobiler stenges ute fra NAS-en (filmer, serier, alt) i "
                                              "tidsrommet. Gjelder ikke de andre.")
        row, _ = _switch("Leggetid på", conf["leggetid"], lambda v: self.setting(leggetid=v))
        i.append(row)
        r2 = Gtk.Box(spacing=8)
        r2.append(_lbl(_t("Fra")))
        fra = _time_entry(conf["leggetid_fra"])
        r2.append(fra)
        r2.append(_lbl(_t("til")))
        til = _time_entry(conf["leggetid_til"])
        r2.append(til)
        i.append(r2)
        chosen = set(conf.get("leggetid_ip") or [])
        checks = []
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
        i.append(flow)

        def got(pcs):
            if isinstance(pcs, Exception):
                pcs = []
            for p in pcs:
                for ip in p["ips"][:1]:
                    cb = Gtk.CheckButton(label=f"{p['name']} ({ip})", active=ip in chosen)
                    checks.append((ip, cb))
                    flow.append(cb)
        _bg(nasfunk.pcs, got)
        extra = Gtk.Entry(placeholder_text=_t("Flere IP-adresser (mobiler), skilt med mellomrom"),
                          text=" ".join(ip for ip in chosen))
        i.append(extra)
        i.append(_lbl(("🌙 Stengt nå" if st.get("leggetid_aktiv") else ""), small=True))
        i.append(_btn("Lagre leggetid", lambda: self.setting(
            leggetid_fra=fra.get_text(), leggetid_til=til.get_text(),
            leggetid_ip=sorted({ip for ip, cb in checks if cb.get_active()} |
                               {x for x in extra.get_text().split() if x})), "suggested-action"))
        self._put("leggetid", c)

    # ------------------------------------------------------------ oppdateringer
    def _r_oppdater(self, st):
        conf = st["conf"]
        c, i = _card("🔄 Debian-oppdateringer om natta", "Sikkerhetsoppdateringer installeres av seg selv. NAS-en "
                                                         "startes på nytt bare når det trengs, på klokkeslettet under.")
        row, _ = _switch("Automatiske oppdateringer", conf["auto_oppdater"], lambda v: self.setting(auto_oppdater=v))
        i.append(row)
        r2 = Gtk.Box(spacing=8)
        r2.append(_lbl(_t("Omstart ved behov kl.")))
        kl = _time_entry(conf["omstart_kl"])
        r2.append(kl)
        r2.append(_btn("Lagre", lambda: self.setting(omstart_kl=kl.get_text())))
        i.append(r2)
        if st.get("sist_oppdatert"):
            i.append(_lbl(st["sist_oppdatert"].split(" ", 2)[-1][:200], dim=True, small=True))
        if st.get("omstart_trengs"):
            i.append(_lbl(_t("⚠ En oppdatering venter på omstart – skjer automatisk kl. ") + conf["omstart_kl"],
                          small=True))
        self._put("oppdater", c)

    # ------------------------------------------------------------ vekk PC
    def _r_vekk(self, st):
        import nasfunk
        c, i = _card("⏻ Vekk en PC", "NAS-en står alltid på og kan vekke PC-ene – også når du er borte (via Tailscale).")
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=4)
        i.append(flow)

        def got(pcs):
            if isinstance(pcs, Exception) or not pcs:
                i.append(_lbl(_t("Fant ingen PC-er med kjent MAC-adresse"), dim=True, small=True))
                return
            for p in pcs:
                if p.get("mac"):
                    flow.append(_btn("⏻ " + p["name"], lambda m=p["mac"]: self.do(lambda: nasfunk.vekk(m))))
        _bg(nasfunk.pcs, got)
        self._put("vekk", c)

    # ------------------------------------------------------------ logg
    def _r_logg(self, st):
        import nasfunk
        c, i = _card("📜 Hvem har gjort hva", "Slettet, flyttet eller nye mapper på delingene – med tidspunkt og hvilken "
                                             "enhet det kom fra.")
        lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        i.append(lst)

        def load():
            def done(res):
                _clear(lst)
                if isinstance(res, Exception):
                    lst.append(_lbl("✗ " + str(res)))
                    return
                r, pcs = res
                if not r:
                    lst.append(_lbl(_t("Ingenting registrert ennå"), dim=True, small=True))
                names = {ip: p["name"] for p in pcs for ip in p["ips"]}
                for h in r[:40]:
                    who = names.get(h["ip"], h["ip"])
                    lst.append(_lbl(f"{time.strftime('%d.%m %H:%M', time.localtime(h['t']))}  ·  {who}  ·  {h['hva']}: "
                                    f"{h['sti']}", small=True, sel=True))
            _bg(lambda: (nasfunk.logg(200), nasfunk.pcs()), done)
        i.append(_btn("Vis loggen", load))
        self._put("logg", c)

    def _confirm(self, heading, body, ok, fn, danger=True):
        dlg = Adw.AlertDialog(heading=_t(heading), body=_t(body))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t(ok))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if danger else
                                    Adw.ResponseAppearance.SUGGESTED)
        dlg.connect("response", lambda _d, r: r == "ok" and fn())
        dlg.present(self.get_root())


# ====================================================================== Sikkerhetskopi av PC-en
class BackupPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        import pcbackup
        c, i = _card("💾 Sikkerhetskopi av mapper på denne PC-en",
                     "Velg mapper og hvor ofte – Kontrollsenter kopierer dem til NAS-en av seg selv. Bare endringer "
                     "sendes. Var PC-en av, tas kopien så snart den er på igjen.")
        self.msg = _lbl(dim=True, small=True)
        i.append(self.msg)
        r = Gtk.Box(spacing=8)
        r.append(_btn("＋ Ny sikkerhetskopi", lambda: self._edit(None), "suggested-action"))
        r.append(_btn("↻", self.refresh, tip="Oppdater"))
        i.append(r)
        self.list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        i.append(self.list)
        i.append(_lbl(_t("Gamle og slettede filer tas vare på i «.versjoner» (Linux med NAS-styring). Uten NAS-styring "
                         "og på Windows slettes aldri noe på NAS-en."), dim=True, small=True))
        self.append(c)
        self.pc = pcbackup.pc_name()
        self._timer = 0
        self.connect("map", lambda *_: (self.refresh(), self._start()))
        self.connect("unmap", lambda *_: self._stop())

    def _start(self):
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(4, lambda: (self.refresh() if any(
                j.get("kjorer") for j in getattr(self, "_jobs", [])) else None, True)[1])

    def _stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def refresh(self):
        import pcbackup
        _clear(self.list)
        self._jobs = pcbackup.jobs()
        if not self._jobs:
            self.list.append(_lbl(_t("Ingen sikkerhetskopier ennå – trykk «＋ Ny sikkerhetskopi»."), dim=True))
        for j in self._jobs:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.add_css_class("card")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            for side in ("top", "bottom", "start", "end"):
                getattr(inner, f"set_margin_{side}")(10)
            box.append(inner)
            head = Gtk.Box(spacing=8)
            t = _lbl(("💾 " if j.get("aktiv", True) else "⏸ ") + j["navn"])
            t.add_css_class("heading")
            t.set_hexpand(True)
            head.append(t)
            sw = Gtk.Switch(active=j.get("aktiv", True), valign=Gtk.Align.CENTER, tooltip_text=_t("Automatisk på/av"))
            sw.connect("notify::active", lambda s, _p, jj=j: self._toggle(jj, s.get_active()))
            head.append(sw)
            inner.append(head)
            inner.append(_lbl(", ".join(j["mapper"]), small=True))
            when = j["intervall_navn"] + (f" kl. {j['kl']}" if j["intervall"] in ("dag", "uke") else "")
            state = ("⏳ Kopierer nå …" if j.get("kjorer") else
                     (("✓ " if j.get("sist_ok") else "✗ ") + f"Sist: {_ago(j.get('sist'))} – {j.get('melding', '')}"
                      if j.get("sist") else "Ikke kjørt ennå"))
            nxt = (" · Neste: " + time.strftime("%d.%m %H:%M", time.localtime(j["neste"]))) if j.get("neste") else ""
            inner.append(_lbl(f"{when} → {j.get('deling', 'Felles')}/{j['mappe']}{nxt}", dim=True, small=True))
            inner.append(_lbl(state, small=True))
            btns = Gtk.Box(spacing=6)
            btns.append(_btn("Kopier nå", lambda jj=j: self._run(jj), "suggested-action"))
            btns.append(_btn("Endre …", lambda jj=j: self._edit(jj)))
            btns.append(_btn("Åpne på NAS-en", lambda jj=j: getattr(self, "open_nas", None) and self.open_nas(
                jj.get("deling", "Felles"), jj["mappe"])))
            btns.append(_btn("Fjern", lambda jj=j: self._delete(jj)))
            inner.append(btns)
            self.list.append(box)

    def _toggle(self, j, on):
        import pcbackup
        if bool(j.get("aktiv", True)) != on:
            pcbackup.save_job({**j, "aktiv": on})
            self.refresh()

    def _run(self, j):
        import pcbackup
        try:
            self.msg.set_label(pcbackup.run_job(j["id"], notify=self._notify))
        except Exception as e:  # noqa: BLE001
            self.msg.set_label("✗ " + str(e))
        GLib.timeout_add(500, lambda: (self.refresh(), False)[1])

    def _notify(self, title, body):
        GLib.idle_add(lambda: (self.msg.set_label(f"✗ {title}: {body}"), False)[1])

    def _delete(self, j):
        import pcbackup
        dlg = Adw.AlertDialog(heading=_t("Fjerne sikkerhetskopien?"),
                              body=_t("Jobben fjernes. Kopien som allerede ligger på NAS-en blir liggende."))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Fjern"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "ok" and (self.msg.set_label(pcbackup.delete_job(j["id"])),
                                                             self.refresh()))
        dlg.present(self.get_root())

    def _edit(self, j):
        import pcbackup
        j = dict(j or {"navn": "", "mapper": pcbackup.suggestions()[:2], "intervall": "dag", "kl": "02:00",
                       "versjoner_dager": 30, "deling": "Felles"})
        dlg = Adw.AlertDialog(heading=_t("Sikkerhetskopi" if j.get("id") else "Ny sikkerhetskopi"))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        name = Gtk.Entry(text=j.get("navn", ""), placeholder_text=_t("Navn, f.eks. «Dokumenter og bilder»"))
        box.append(_lbl(_t("Navn"), small=True))
        box.append(name)
        box.append(_lbl(_t("Mapper"), small=True))
        folders = list(j.get("mapper") or [])
        flist = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.append(flist)

        def draw():
            _clear(flist)
            for f in folders:
                rr = Gtk.Box(spacing=6)
                rr.append(_lbl(f, small=True))
                rr.get_first_child().set_hexpand(True)
                rr.append(_btn("✕", lambda ff=f: (folders.remove(ff), draw())))
                flist.append(rr)
        draw()
        add = Gtk.Box(spacing=6)

        def pick():
            fd = Gtk.FileDialog(title=_t("Velg mappe"))

            def done(d, res):
                try:
                    f = d.select_folder_finish(res)
                except GLib.Error:
                    return
                if f and f.get_path() and f.get_path() not in folders:
                    folders.append(f.get_path())
                    draw()
            fd.select_folder(self.get_root(), None, done)
        add.append(_btn("＋ Legg til mappe …", pick))
        for s in pcbackup.suggestions():
            if s not in folders:
                add.append(_btn("＋ " + s.rsplit("/", 1)[-1], lambda ss=s: (folders.append(ss), draw())
                                if ss not in folders else None))
        sc = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC, vscrollbar_policy=Gtk.PolicyType.NEVER,
                                child=add)
        box.append(sc)
        box.append(_lbl(_t("Hvor ofte"), small=True))
        ivs = list(pcbackup.INTERVALS)
        iv = Gtk.DropDown.new(Gtk.StringList.new([pcbackup.INTERVALS[k][0] for k in ivs]), None)
        iv.set_selected(ivs.index(j.get("intervall", "dag")))
        r2 = Gtk.Box(spacing=8)
        r2.append(iv)
        r2.append(_lbl(_t("kl.")))
        kl = _time_entry(j.get("kl", "02:00"))
        r2.append(kl)
        box.append(r2)
        r3 = Gtk.Box(spacing=8)
        r3.append(_lbl(_t("Ta vare på gamle versjoner i (dager)")))
        vd = Gtk.SpinButton.new_with_range(0, 3650, 1)
        vd.set_value(j.get("versjoner_dager", 30))
        r3.append(vd)
        box.append(r3)
        box.append(_lbl(_t("Mål på NAS-en (deling og mappe)"), small=True))
        r4 = Gtk.Box(spacing=6)
        share = Gtk.Entry(text=j.get("deling", "Felles"), width_chars=10)
        r4.append(share)
        dest = Gtk.Entry(text=j.get("mappe", ""), hexpand=True,
                         placeholder_text=f"Sikkerhetskopi/{self.pc}/<navn>")
        r4.append(dest)
        box.append(r4)
        box.append(_lbl(_t("Tips: bruk din private deling (f.eks. «Vegard») for private filer – Felles kan alle se."),
                        dim=True, small=True))
        dlg.set_extra_child(Gtk.ScrolledWindow(child=box, min_content_height=420, min_content_width=520))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Lagre"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def resp(_d, r):
            if r != "ok":
                return
            try:
                self.msg.set_label(pcbackup.save_job({
                    "id": j.get("id"), "navn": name.get_text(), "mapper": folders, "intervall": ivs[iv.get_selected()],
                    "kl": kl.get_text(), "versjoner_dager": int(vd.get_value()), "deling": share.get_text().strip(),
                    "mappe": dest.get_text().strip(), "aktiv": j.get("aktiv", True)}))
            except (ValueError, OSError) as e:
                self.msg.set_label("✗ " + str(e))
            self.refresh()
        dlg.connect("response", resp)
        dlg.present(self.get_root())


# ====================================================================== Film og serier
class MediaPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        card, inner = _card("🎬 Filmer og serier")
        self.append(card)
        self.msg = _lbl(_t("Henter filmer og serier …"), dim=True, small=True)
        inner.append(self.msg)
        self.cont = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        inner.append(self.cont)
        top = Gtk.Box(spacing=8)
        self.search = Gtk.SearchEntry(placeholder_text=_t("Søk i filmer og serier"), hexpand=True)
        self.search.connect("search-changed", lambda *_: self._render())
        top.append(self.search)
        self.kind = Gtk.DropDown.new(Gtk.StringList.new([_t("Alt"), _t("Filmer"), _t("Serier")]), None)
        self.kind.connect("notify::selected", lambda *_: self._render())
        top.append(self.kind)
        top.append(_btn("↻", lambda: self.refresh(True), tip="Oppdater"))
        inner.append(top)
        self.grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8, min_children_per_line=2,
                                column_spacing=12, row_spacing=12, homogeneous=True)
        inner.append(self.grid)
        self.append(self._settings_card())
        self.items = []
        self._loaded = False
        self.connect("map", lambda *_: (not self._loaded) and self.refresh())

    def refresh(self, fresh=False):
        import nasmedia
        self._loaded = True
        self.msg.set_label(_t("Henter filmer og serier …"))

        def done(r):
            if isinstance(r, Exception):
                self.msg.set_label("✗ " + str(r))
                return
            self.items = r
            n_f = sum(1 for x in r if x["type"] == "Filmer")
            self.msg.set_label(f"{n_f} filmer · {len(r) - n_f} serier – i Felles/Filmer og Felles/Serier (torrenter "
                               "sorteres dit av seg selv)")
            self._render()
        _bg(lambda: nasmedia.media(fresh), done)

    def _render(self):
        _clear(self.cont)
        _clear(self.grid)
        q = self.search.get_text().strip().lower()
        kind = (None, "Filmer", "Serier")[self.kind.get_selected()]
        cont = [m for m in self.items if m.get("fortsett")]
        if cont and not q:
            self.cont.append(_lbl(_t("Fortsett å se"), small=True))
            row = Gtk.Box(spacing=8)
            for m in sorted(cont, key=lambda x: -x["fortsett"]["t"])[:6]:
                f = m["fortsett"]
                b = Gtk.Button(label=f"▶ {m['tittel']}  ·  {f['pos'] // 60} min" + (f" av {f['len'] // 60}" if f.get("len")
                                                                                     else ""))
                b.add_css_class("suggested-action")
                b.connect("clicked", lambda *_a, mm=m: self._play(mm["fortsett"]["fil"], mm["tittel"]))
                row.append(b)
            sc = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER, child=row, min_content_height=44)
            self.cont.append(sc)
        for m in self.items:
            if kind and m["type"] != kind:
                continue
            if q and q not in (m["tittel"] + " " + (m.get("aar") or "") + " " + m.get("beskrivelse", "")).lower():
                continue
            self.grid.append(self._tile(m))
        if not self.items:
            self.grid.append(_lbl(_t("Ingen filmer eller serier ennå. Legg dem i Felles/Filmer og Felles/Serier (én mappe "
                                     "per film/serie, f.eks. «Inception (2010)»), eller la torrent-sorteringen gjøre det."),
                                  dim=True))

    def _tile(self, m):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, width_request=150)
        pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True, height_request=210, width_request=150)
        pic.add_css_class("card")
        box.append(pic)
        if m.get("plakat"):
            import nasmedia

            def got(path):
                if not isinstance(path, Exception):
                    pic.set_filename(path)
            _bg(lambda: nasmedia.poster(m["mappe"]), got)
        t = _lbl(m["tittel"] + (f" ({m['aar']})" if m.get("aar") else ""), small=True)
        t.set_justify(Gtk.Justification.CENTER)
        t.set_xalign(0.5)
        box.append(t)
        if m.get("fortsett"):
            box.append(Gtk.ProgressBar(fraction=min(1, m["fortsett"]["pos"] / max(1, m["fortsett"].get("len") or 1))))
        btn = Gtk.Button(child=box)
        btn.add_css_class("flat")
        btn.connect("clicked", lambda *_: self._details(m))
        return btn

    def _details(self, m):
        dlg = Adw.AlertDialog(heading=m["tittel"] + (f" ({m['aar']})" if m.get("aar") else ""),
                              body=(m.get("beskrivelse") or _t("Ingen beskrivelse ennå – hentes om natta.")))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        f = m.get("fortsett")
        if f:
            box.append(_btn(f"▶ Fortsett ({f['pos'] // 60} min)", lambda: (dlg.close(), self._play(f["fil"], m["tittel"])),
                            "suggested-action"))
        files = m.get("filer") or []
        if len(files) == 1:
            box.append(_btn("▶ Spill av fra start", lambda: (dlg.close(), self._play(files[0], m["tittel"], 0))))
        else:
            lst = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            for fil in files[:300]:
                b = Gtk.Button(label="▶ " + fil.split("/", 2)[-1])
                b.add_css_class("flat")
                b.get_child().set_xalign(0)
                b.get_child().set_ellipsize(3)
                b.connect("clicked", lambda *_a, ff=fil: (dlg.close(), self._play(ff, m["tittel"])))
                lst.append(b)
            box.append(Gtk.ScrolledWindow(child=lst, min_content_height=min(360, 34 * max(1, len(files))),
                                          min_content_width=520))
        if not files:
            box.append(_lbl(_t("Fant ingen videofiler i mappa."), dim=True))
        box.append(_lbl(f"{m.get('undertekster', 0)} av {len(files)} har undertekst", dim=True, small=True))
        dlg.set_extra_child(box)
        dlg.add_response("close", _t("Lukk"))
        dlg.present(self.get_root())

    def _play(self, fil, title, start=None):
        import nasmedia
        self.msg.set_label(_t("Starter VLC …"))
        _bg(lambda: nasmedia.play(fil, title, start), lambda r: self.msg.set_label(
            ("✗ " if isinstance(r, Exception) else "") + str(r)))

    def _settings_card(self):
        import nasmedia
        c, i = _card("💬 Undertekster og plakater",
                     "Plakat og handling hentes fra Wikipedia hver natt. Undertekster (norsk, ellers engelsk) hentes fra "
                     "OpenSubtitles – lag en gratis API-nøkkel på opensubtitles.com (Profil › API consumers).")
        st = _lbl(dim=True, small=True)
        i.append(st)
        row = Gtk.Box(spacing=8)
        key = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text=_t("OpenSubtitles API-nøkkel"), hexpand=True)
        row.append(key)
        user = Gtk.Entry(placeholder_text=_t("Brukernavn (valgfritt – flere nedlastinger)"))
        row.append(user)
        pw = Gtk.PasswordEntry(show_peek_icon=True, placeholder_text=_t("Passord"))
        row.append(pw)
        i.append(row)
        r2 = Gtk.Box(spacing=8)

        def save():
            k, u, p = key.get_text(), user.get_text(), pw.get_text()
            key.set_text("")
            pw.set_text("")
            _bg(lambda: nasmedia.set_subtitle_key(k, u, p), lambda r: st.set_label(
                ("✗ " if isinstance(r, Exception) else "") + str(r)))
        r2.append(_btn("Lagre nøkkel", save, "suggested-action"))
        r2.append(_btn("Hent plakater og undertekster nå", lambda: st.set_label(nasmedia.fetch_now())))
        r2.append(_btn("Lag nøkkel …", lambda: Gtk.UriLauncher(uri="https://www.opensubtitles.com/en/consumers").launch(
            self.get_root(), None, None, None)))
        i.append(r2)
        _bg(nasmedia.subtitle_status, lambda r: st.set_label(
            "" if isinstance(r, Exception) else ("✓ API-nøkkel er lagt inn" + (f" ({r['bruker']})" if r.get("bruker") else "")
                                                 if r.get("nøkkel") else "Ingen API-nøkkel ennå – undertekster hentes ikke")))
        return c


# ====================================================================== Skylagring (Dropbox, Google Drive, OneDrive)
class SkyPanel(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        import skyfiles
        c, i = _card("☁️ Skylagring", "Bla i Dropbox, Google Drive og OneDrive og last ned til PC-en (Nedlastinger › "
                                     "Skylagring) eller rett til NAS-en (Felles/Nedlastninger).")
        top = Gtk.Box(spacing=8)
        self.acct = Gtk.DropDown.new(Gtk.StringList.new([]), None)
        self.acct.connect("notify::selected", lambda *_: self._acct_changed())
        top.append(self.acct)
        self.types = list(skyfiles.TYPES)
        self.add_dd = Gtk.DropDown.new(Gtk.StringList.new([skyfiles.TYPES[t] for t in self.types]), None)
        top.append(self.add_dd)
        top.append(_btn("＋ Koble til konto …", self._add, "suggested-action"))
        self.rm_btn = _btn("Fjern konto", self._remove)
        top.append(self.rm_btn)
        i.append(top)
        i.append(_btn("📷 Hent bildene fra Google Foto …", self._google_photos))
        bar = Gtk.Box(spacing=6)
        self.up = Gtk.Button(icon_name="go-up-symbolic", tooltip_text=_t("Opp én mappe"))
        self.up.connect("clicked", lambda *_: self._go(self.path.rpartition("/")[0]))
        bar.append(self.up)
        self.where = _lbl(small=True)
        self.where.set_hexpand(True)
        bar.append(self.where)
        bar.append(_btn("⬇ Hele mappa til PC", lambda: self._dl(self.path, True, False)))
        bar.append(_btn("→ Hele mappa til NAS", lambda: self._dl(self.path, True, True)))
        i.append(bar)
        self.msg = _lbl(dim=True, small=True)
        i.append(self.msg)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("boxed-list")
        self.list.connect("row-activated", lambda _l, r: getattr(r, "_act", lambda: None)())
        i.append(self.list)
        self.jobs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        i.append(self.jobs)
        self.append(c)
        self.accts, self.path, self._timer = [], "", 0
        self.connect("map", lambda *_: self._load_accts())

    def _load_accts(self, select=None):
        import skyfiles

        def done(r):
            self.accts = [] if isinstance(r, Exception) else r
            self.acct.set_model(Gtk.StringList.new([f"{a['label']} ({a['name']})" for a in self.accts]
                                                   or [_t("Ingen kontoer ennå")]))
            self.rm_btn.set_sensitive(bool(self.accts))
            if select:
                for n, a in enumerate(self.accts):
                    if a["name"] == select:
                        self.acct.set_selected(n)
            self._acct_changed()
        _bg(skyfiles.accounts, done)

    def _cur(self):
        n = self.acct.get_selected()
        return self.accts[n]["name"] if 0 <= n < len(self.accts) else None

    def _acct_changed(self):
        self.path = ""
        if self._cur():
            self._go("")
        else:
            _clear(self.list)
            self.where.set_label("")
            self.msg.set_label(_t("Velg tjeneste til høyre og trykk «Koble til konto …» – du logger inn i nettleseren."))

    def _go(self, path):
        import skyfiles
        acct = self._cur()
        if not acct:
            return
        self.path = path
        self.where.set_label("☁️ " + (self.accts[self.acct.get_selected()]["label"]) + (" › " + path.replace("/", " › ")
                                                                                         if path else ""))
        self.up.set_sensitive(bool(path))
        self.msg.set_label(_t("Henter …"))

        def done(r):
            _clear(self.list)
            if isinstance(r, Exception):
                self.msg.set_label("✗ " + str(r))
                return
            self.msg.set_label("" if r else _t("Mappa er tom"))
            for it in r:
                self.list.append(self._row(it))
        _bg(lambda: skyfiles.list_dir(acct, path), done)

    def _row(self, it):
        row = Gtk.ListBoxRow(activatable=it["dir"])
        b = Gtk.Box(spacing=10, margin_top=6, margin_bottom=6, margin_start=10, margin_end=6)
        b.append(Gtk.Image(icon_name="folder-symbolic" if it["dir"] else "text-x-generic-symbolic"))
        name = Gtk.Label(label=it["name"], xalign=0, hexpand=True, ellipsize=3)
        b.append(name)
        meta = Gtk.Label(label=("" if it["dir"] or not it["size"] else NF.human(it["size"]) + "  ·  ") +
                         (time.strftime("%d.%m.%Y", time.localtime(it["t"])) if it["t"] else ""), xalign=1)
        meta.add_css_class("dim-label")
        meta.add_css_class("caption")
        b.append(meta)
        full = f"{self.path}/{it['name']}" if self.path else it["name"]
        for lbl, nas in (("⬇ PC", False), ("→ NAS", True)):
            bt = Gtk.Button(label=_t(lbl), valign=Gtk.Align.CENTER, tooltip_text=_t(
                "Last ned til NAS-en (Felles/Nedlastninger)" if nas else "Last ned til PC-en (Nedlastinger › Skylagring)"))
            bt.add_css_class("flat")
            bt.connect("clicked", lambda *_a, f=full, d=it["dir"], n=nas: self._dl(f, d, n))
            b.append(bt)
        row.set_child(b)
        if it["dir"]:
            row._act = lambda: self._go(full)
        return row

    def _dl(self, path, is_dir, nas):
        import skyfiles
        acct = self._cur()
        if not acct:
            return
        try:
            (skyfiles.to_nas if nas else skyfiles.download)(acct, path, is_dir)
        except (ValueError, RuntimeError) as e:
            self.msg.set_label("✗ " + str(e))
            return
        self._draw_jobs()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(2, self._tick)

    def _tick(self):
        import skyfiles
        self._draw_jobs()
        if not any(not j["ferdig"] for j in skyfiles.jobs()):
            self._timer = 0
            return False
        return True

    def _draw_jobs(self):
        import skyfiles
        _clear(self.jobs)
        for j in skyfiles.jobs()[:6]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            state = ("⏳ " if not j["ferdig"] else "✓ " if j["ok"] else "✗ ") + j["navn"] + "  ·  " + str(j["msg"])
            top = Gtk.Box(spacing=6)
            lb = _lbl(state, small=True, sel=True)
            lb.set_hexpand(True)
            top.append(lb)
            if not j["ferdig"]:
                top.append(_btn("Stopp", lambda jid=j["id"]: (skyfiles.stop(jid), self._draw_jobs())))
            box.append(top)
            if not j["ferdig"]:
                box.append(Gtk.ProgressBar(fraction=j.get("pct", 0) / 100))
            self.jobs.append(box)

    def _google_photos(self):
        import skyfiles
        acct = self._cur()
        dlg = Adw.AlertDialog(
            heading=_t("Bildene fra Google Foto"),
            body=_t("Google Foto er ikke en del av Google Drive, og Google slipper ikke andre programmer inn i hele "
                    "bildebiblioteket lenger. Den offisielle veien er en eksport (Google Takeout):\n\n"
                    "1. Trykk «Bestill eksport». Velg Google Foto, «Legg til i Drive» som leveringsmåte, zip og 50 GB.\n"
                    "2. Vent på e-posten fra Google (noen timer for store bibliotek).\n"
                    "3. Trykk «Importer nå» – zip-filene sendes rett fra Drive til NAS-en (ingenting lagres på PC-en) og "
                    "pakkes ut til Felles/Bilder/Google Foto/<album> med riktig dato på hvert bilde."))
        st = _lbl(dim=True, small=True)
        dlg.set_extra_child(st)
        _bg(skyfiles.takeout_status, lambda r: st.set_label("" if isinstance(r, Exception) or not r else (
            f"Sist: {r.get('filer', 0)} bilder/videoer fra {r.get('zip', 0)} zip-filer" +
            (" – pakker ut nå …" if r.get("kjorer") else ""))))
        dlg.add_response("close", _t("Lukk"))
        dlg.add_response("order", _t("Bestill eksport"))
        dlg.add_response("import", _t("Importer nå"))
        dlg.set_response_appearance("import", Adw.ResponseAppearance.SUGGESTED)
        if not acct:
            dlg.set_response_enabled("import", False)

        def resp(_d, r):
            if r == "order":
                Gtk.UriLauncher(uri=skyfiles.TAKEOUT_URL).launch(self.get_root(), None, None, None)
            elif r == "import" and acct:
                skyfiles.takeout_import(acct)
                self._draw_jobs()
                if not self._timer:
                    self._timer = GLib.timeout_add_seconds(2, self._tick)
        dlg.connect("response", resp)
        dlg.present(self.get_root())

    def _add(self):
        import skyfiles
        typ = self.types[self.add_dd.get_selected()]

        def done(r):
            GLib.idle_add(lambda: (self.msg.set_label(("✗ " if isinstance(r, Exception) else "") + str(r)),
                                   self._load_accts(), False)[2])
        try:
            self.msg.set_label(skyfiles.add_account(typ, on_done=done))
        except Exception as e:  # noqa: BLE001
            self.msg.set_label("✗ " + str(e))

    def _remove(self):
        import skyfiles
        acct = self._cur()
        if not acct:
            return
        dlg = Adw.AlertDialog(heading=_t("Fjerne kontoen?"),
                              body=_t("Kontoen fjernes fra Kontrollsenter. Filene i skyen røres ikke."))
        dlg.add_response("cancel", _t("Avbryt"))
        dlg.add_response("ok", _t("Fjern"))
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.connect("response", lambda _d, r: r == "ok" and (self.msg.set_label(skyfiles.remove_account(acct)),
                                                             self._load_accts()))
        dlg.present(self.get_root())

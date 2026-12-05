"""«Se på» – se skjermen til en annen PC i huset live (som casting fra Meta Quest): bare visning, ingen styring.

* Bildet tas bare opp mens noen ser på, og stopper 8 sekunder etter at siste seer har gått.
* Den som blir sett på får et varsel (og KDE viser skjermdelingsikonet). Kan slås av: «La andre se skjermen min».
* Linux: skjermdelingsportalen (spør én gang, husker svaret) + GStreamer/PipeWire → JPEG.
  Windows: GDI-skjermkopi → JPEG via GdkPixbuf.
* Strømmen sendes som MJPEG (multipart/x-mixed-replace) – virker rett i <img> på telefonen og i Kontrollsenter.
* PC-ene stoler på hverandre med en felles husnøkkel på NAS-en; telefonen bruker sin vanlige paring, og
  PC-en den er koblet til henter bildet fra den andre PC-en og sender det videre.
"""
import json
import os
import secrets
import sys
import threading
import time

IS_WIN = sys.platform == "win32"
CFG = os.path.expanduser("~/.config/systemmonitor/se-pa.json")
FPS = 12
WIDTH = 1280
BOUNDARY = "ksframe"


def cfg():
    try:
        with open(CFG, encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    return {"allow": True, "key": "", "fps": FPS, "width": WIDTH, **c}


def save_cfg(c):
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    tmp = CFG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(c, f, indent=1)
    if not IS_WIN:
        os.chmod(tmp, 0o600)
    os.replace(tmp, CFG)


# --------------------------------------------------------------------------
# Husnøkkel: felles for PC-ene i huset (ligger på NAS-en, kopi lokalt)
# --------------------------------------------------------------------------
def house_key():
    c = cfg()
    if c["key"]:
        return c["key"]
    try:
        import lanupdate as L
        import tempfile
        if L.on_lan():
            d = tempfile.mkdtemp()
            f = os.path.join(d, "k")
            key = ""
            try:
                L._smb(f'cd "PC-er"; get ".husnokkel" "{f}"', 30)
                key = open(f).read().strip()
            except Exception:  # noqa: BLE001
                key = ""
            if len(key) < 32:                                  # første PC lager nøkkelen
                key = secrets.token_urlsafe(32)
                with open(f, "w") as fh:
                    fh.write(key)
                _h, _s, folder = L._split()
                L.smb_mkdir(f"{folder}/PC-er")
                L._smb(f'cd "PC-er"; put "{f}" ".husnokkel"', 30)
            c["key"] = key
            save_cfg(c)
            return key
    except Exception:  # noqa: BLE001
        pass
    return ""


def check_house_key(k):
    import hmac
    mine = house_key()
    return bool(mine and k and hmac.compare_digest(str(k), mine))


# --------------------------------------------------------------------------
# Opptak (deles av alle seere)
# --------------------------------------------------------------------------
class Capture:
    def __init__(self):
        self.frame = None
        self.seq = 0
        self.cond = threading.Condition()
        self.viewers = {}
        self.running = False
        self.error = None
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # --- seere ---
    def join(self, who, notify=None):
        with self._lock:
            first_time = who not in self.viewers
            self.viewers[who] = self.viewers.get(who, 0) + 1
            if not self.running:
                self.error = None
                self._stop.clear()
                self.running = True
                threading.Thread(target=self._run, daemon=True, name="se-pa").start()
        if first_time and notify:
            try:
                notify(who)
            except Exception:  # noqa: BLE001
                pass

    def leave(self, who):
        with self._lock:
            n = self.viewers.get(who, 1) - 1
            if n <= 0:
                self.viewers.pop(who, None)
            else:
                self.viewers[who] = n
            if not self.viewers:
                threading.Timer(8, self._maybe_stop).start()

    def _maybe_stop(self):
        with self._lock:
            if not self.viewers:
                self._stop.set()

    def warm(self, secs=180):
        """«Del skjermen» trykket: start opptaket nå, så skjermdelingsspørsmålet (KDE/GNOME) kommer mens du sitter
        ved PC-en – ikke midt i spillet når vennen trykker «Se på». Holdes i gang en stund for seerne."""
        self.join("_deling")
        threading.Timer(secs, lambda: self.leave("_deling")).start()

    def _waiting_hint(self, started_seq):
        """Ingen bilder etter 6 s: be den som deler om å godkjenne (vinduet kan ligge bak et spill)."""
        if self.running and self.seq == started_seq and not self.error and not IS_WIN:
            try:
                hint = ON_WAIT.get("fn")
                if hint:
                    hint()
            except Exception:  # noqa: BLE001
                pass

    def _push(self, jpeg):
        with self.cond:
            self.frame = jpeg
            self.seq += 1
            self.cond.notify_all()

    def wait_frame(self, last_seq, timeout=5):
        with self.cond:
            if self.seq == last_seq:
                self.cond.wait(timeout)
            return self.seq, self.frame

    def _run(self):
        threading.Timer(6, self._waiting_hint, args=(self.seq,)).start()
        try:
            if IS_WIN:
                self._run_windows()
            else:
                self._run_linux()
        except Exception as e:  # noqa: BLE001
            self.error = str(e) or type(e).__name__
            import applog
            applog.log.warning("Se på: %s", self.error)
            with self.cond:
                self.cond.notify_all()
        finally:
            self.running = False

    # --- Windows: GDI ---
    def _run_windows(self):
        import wincapture
        c = cfg()
        while not self._stop.is_set():
            t0 = time.time()
            self._push(wincapture.jpeg(c["width"], 70))
            time.sleep(max(0.0, 1 / c["fps"] - (time.time() - t0)))

    # --- Linux: skjermdelingsportalen + GStreamer ---
    def _run_linux(self):
        """GPU Screen Recorder først (skjermkortets egen opptaker – virker på NVIDIA, der GStreamer sin
        PipeWire-leser gir svart bilde med en strek), ellers skjermdelingsportalen + GStreamer."""
        try:
            import clips
            if clips.installed():
                return self._run_gsr()
        except Exception as e:  # noqa: BLE001
            import applog
            applog.log.info("Se på: GPU Screen Recorder virket ikke (%s) – prøver GStreamer", e)
        return self._run_portal()

    def _run_gsr(self):
        import subprocess
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        import clips
        Gst.init(None)
        c = cfg()
        w = int(c["width"])
        proc = subprocess.Popen(
            ["flatpak", "run", "--command=gpu-screen-recorder", clips.GSR_APP, "-w", "portal",
             "-restore-portal-session", "yes", "-f", str(int(c["fps"])), "-s", f"{w}x{w}", "-k", "h264",
             "-c", "mpegts", "-o", "/dev/stdout"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        pipe = Gst.parse_launch(
            f"fdsrc fd={proc.stdout.fileno()} ! tsdemux ! h264parse ! avdec_h264 ! videoconvert ! videoscale ! "
            f"video/x-raw,width={w},pixel-aspect-ratio=1/1 ! jpegenc quality=70 ! "
            "appsink name=out emit-signals=false max-buffers=1 drop=true sync=false")
        sink = pipe.get_by_name("out")
        pipe.set_state(Gst.State.PLAYING)
        got = False
        t0 = time.monotonic()
        try:
            while not self._stop.is_set():
                smp = sink.emit("try-pull-sample", 500 * Gst.MSECOND)
                if smp is None:
                    msg = pipe.get_bus().pop_filtered(Gst.MessageType.ERROR | Gst.MessageType.EOS)
                    if msg or proc.poll() is not None:
                        if got:
                            raise RuntimeError("opptaket stoppet")
                        raise RuntimeError("GPU Screen Recorder ga ikke bilde")
                    if not got and time.monotonic() - t0 > 130:   # første gang: tid til å godkjenne delingen
                        raise RuntimeError("skjermdelingen ble ikke godkjent på PC-en")
                    continue
                b = smp.get_buffer()
                ok, info = b.map(Gst.MapFlags.READ)
                if ok:
                    got = True
                    self._push(bytes(info.data))
                    b.unmap(info)
        finally:
            pipe.set_state(Gst.State.NULL)
            import signal
            for sig, wait in ((signal.SIGINT, 4), (signal.SIGKILL, 2)):     # hele gruppen – også opptakeren
                try:                                                          # inne i flatpak-sandkassen
                    os.killpg(proc.pid, sig)
                    proc.wait(wait)
                    break
                except (ProcessLookupError, subprocess.TimeoutExpired):
                    continue
                except OSError:
                    break

    def _run_portal(self):
        fd, node = _portal_screencast()
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        c = cfg()
        tail = (f"videoscale ! video/x-raw,width={c['width']},pixel-aspect-ratio=1/1 ! videorate ! "
                f"video/x-raw,framerate={c['fps']}/1 ! jpegenc quality=70 ! "
                "appsink name=out emit-signals=false max-buffers=1 drop=true sync=false")
        # Flere oppsett, prøves etter tur til ett gir bilder. Det første kopierer bildet fra GPU-minnet
        # (DMA-BUF) til vanlig minne – det løser «forhandlingsproblem» (not-negotiated) på de fleste maskiner.
        variants = [
            f"pipewiresrc fd={{fd}} path={node} do-timestamp=true always-copy=true ! video/x-raw ! videoconvert ! {tail}",
            f"pipewiresrc fd={{fd}} path={node} do-timestamp=true always-copy=true ! videoconvert ! {tail}",
            f"pipewiresrc fd={{fd}} target-object={node} do-timestamp=true always-copy=true ! video/x-raw ! "
            f"videoconvert ! {tail}",
            f"pipewiresrc fd={{fd}} path={node} do-timestamp=true keepalive-time=1000 ! videoconvert ! {tail}",
        ]
        good = c.get("variant")                       # start med oppsettet som virket sist
        if isinstance(good, int) and 0 <= good < len(variants):
            variants.insert(0, variants.pop(good))
            order = [good] + [n for n in range(len(variants)) if n != good]
        else:
            order = list(range(len(variants)))
        last_err = None
        try:
            for idx, v in zip(order, variants):
                if self._stop.is_set():
                    return
                pipe = Gst.parse_launch(v.format(fd=os.dup(fd)))
                sink = pipe.get_by_name("out")
                pipe.set_state(Gst.State.PLAYING)
                got = False
                checked = 0
                t0 = time.monotonic()
                try:
                    while not self._stop.is_set():
                        smp = sink.emit("try-pull-sample", 500 * Gst.MSECOND)
                        if smp is None:
                            msg = pipe.get_bus().pop_filtered(Gst.MessageType.ERROR)
                            if msg:
                                raise RuntimeError(msg.parse_error()[0].message)
                            if not got and time.monotonic() - t0 > 6:
                                raise RuntimeError("fikk ikke bilde fra skjermen")
                            continue
                        b = smp.get_buffer()
                        ok, info = b.map(Gst.MapFlags.READ)
                        if ok:
                            jpg = bytes(info.data)
                            b.unmap(info)
                            if not got:
                                checked += 1
                                black = _is_black(jpg)          # svart (med strek) → prøv neste oppsett
                                if black and checked < 8:
                                    continue
                                if black and v is not variants[-1]:
                                    raise RuntimeError("bare svarte bilder")
                                got = True
                                if c.get("variant") != idx:
                                    c2 = cfg()
                                    c2["variant"] = idx
                                    save_cfg(c2)
                            self._push(jpg)
                    return
                except RuntimeError as e:
                    last_err = e
                    if got:                                    # virket en stund, så feil – ikke prøv videre
                        raise
                    import applog
                    applog.log.info("Se på: prøver neste oppsett (%s)", e)
                finally:
                    pipe.set_state(Gst.State.NULL)
            raise last_err or RuntimeError("fikk ikke bilde fra skjermen")
        finally:
            try:
                os.close(fd)
            except OSError:
                pass
            _portal_close()


def _is_black(jpg):
    """Nesten bare svarte piksler (typisk feilavlest GPU-minne: svart med en tynn strek)."""
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        ld = GdkPixbuf.PixbufLoader()
        ld.set_size(64, 36)
        ld.write(jpg)
        ld.close()
        pb = ld.get_pixbuf()
        px = pb.get_pixels()
        step = pb.get_n_channels()
        vals = [px[i] + px[i + 1] + px[i + 2] for i in range(0, len(px) - 2, step)]
        dark = sum(1 for x in vals if x < 80)          # «svart» fra GStreamer er ofte 16,16,16
        return dark / max(1, len(vals)) > 0.97
    except Exception:  # noqa: BLE001
        return False


CAP = Capture()


def _wait_notify():
    """Varsel på PC-en som deler: skjermdelingsvinduet fra skrivebordet venter på et ja."""
    if os.environ.get("KS_ROBOT"):
        return
    from gi.repository import Gio, GLib

    def show():
        app = Gio.Application.get_default()
        if app:
            n = Gio.Notification.new("📺 Godkjenn skjermdelingen")
            n.set_body("Noen vil se skjermen din. Trykk «Del» / «Tillat» i skjermdelingsvinduet "
                       "(det kan ligge bak spillet – Alt+Tab). Valget huskes neste gang.")
            n.set_priority(Gio.NotificationPriority.URGENT)
            app.send_notification("watch-wait", n)
        return False
    GLib.idle_add(show)


ON_WAIT = {"fn": _wait_notify}   # varsler den som deler når skjermdelingen venter på godkjenning

# --------------------------------------------------------------------------
# Skjermdelingsportalen (org.freedesktop.portal.ScreenCast)
# --------------------------------------------------------------------------
_SESSION = {"handle": None}
TOKEN_FILE = os.path.expanduser("~/.config/systemmonitor/se-pa-portal")


def _portal_screencast():
    from gi.repository import Gio, GLib
    bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    try:                                         # samme app-ID hver gang → «husk valget» gjelder Kontrollsenter
        bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                      "org.freedesktop.host.portal.Registry", "Register",
                      GLib.Variant("(sa{sv})", ("no.waagan.Systemmonitor", {})), None, 0, 3000, None)
    except GLib.Error:
        pass                                     # allerede registrert (f.eks. av hurtigtasten for klipp)
    sender = bus.get_unique_name()[1:].replace(".", "_")
    n = [0]

    def request(method, args_fmt, args, opts):
        n[0] += 1
        tok = f"kssp{os.getpid()}x{n[0]}x{int(time.time())}"
        path = f"/org/freedesktop/portal/desktop/request/{sender}/{tok}"
        ev, res = threading.Event(), {}

        def on_resp(_c, _s, _p, _i, _sig, params):
            code, results = params.unpack()
            res["code"], res["r"] = code, results
            ev.set()
        sid = bus.signal_subscribe("org.freedesktop.portal.Desktop", "org.freedesktop.portal.Request", "Response",
                                   path, None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_resp)
        opts = dict(opts)
        opts["handle_token"] = GLib.Variant("s", tok)
        bus.call_sync("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                      "org.freedesktop.portal.ScreenCast", method,
                      GLib.Variant(args_fmt, (*args, opts)), None, 0, 10000, None)
        if not ev.wait(120):                                   # brukeren kan trenge litt tid første gang
            bus.signal_unsubscribe(sid)
            raise RuntimeError("skjermdelingen ble ikke godkjent på PC-en")
        bus.signal_unsubscribe(sid)
        if res["code"] != 0:
            raise RuntimeError("skjermdelingen ble avvist på PC-en")
        return res["r"]

    r = request("CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", f"kss{os.getpid()}")})
    session = r["session_handle"]
    _SESSION["handle"] = session
    sel = {"types": GLib.Variant("u", 1), "multiple": GLib.Variant("b", False),
           "cursor_mode": GLib.Variant("u", 2), "persist_mode": GLib.Variant("u", 2)}
    try:
        old = open(TOKEN_FILE).read().strip()
        if old:
            sel["restore_token"] = GLib.Variant("s", old)
    except OSError:
        pass
    request("SelectSources", "(oa{sv})", (session,), sel)
    r = request("Start", "(osa{sv})", (session, ""), {})
    if r.get("restore_token"):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        with open(TOKEN_FILE, "w") as f:
            f.write(r["restore_token"])
    streams = r.get("streams") or []
    if not streams:
        raise RuntimeError("ingen skjerm ble valgt")
    node = streams[0][0]
    res, fdl = bus.call_with_unix_fd_list_sync(
        "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop", "org.freedesktop.portal.ScreenCast",
        "OpenPipeWireRemote", GLib.Variant("(oa{sv})", (session, {})), None, 0, 10000, None, None)
    fd = fdl.get(res.unpack()[0])
    return fd, node


def _portal_close():
    from gi.repository import Gio
    h = _SESSION.get("handle")
    _SESSION["handle"] = None
    if not h:
        return
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync("org.freedesktop.portal.Desktop", h, "org.freedesktop.portal.Session", "Close",
                      None, None, 0, 3000, None)
    except Exception:  # noqa: BLE001
        pass


# --------------------------------------------------------------------------
# Strømmen (brukes av nettjenesten i remote.py)
# --------------------------------------------------------------------------
def stream_to(wfile, who, notify=None, stop=None, granted=False):
    """Skriv MJPEG til en HTTP-forbindelse til den lukkes. who = hvem som ser på (vises i varselet).
    granted = seeren har en delingsnøkkel fra «Del skjermen» i chatten (du har selv valgt å dele)."""
    if not granted and not cfg()["allow"]:
        raise PermissionError("Skjermdeling er slått av på denne PC-en")
    CAP.join(who, notify)
    seq = -1
    sent = 0
    try:
        t0 = time.time()
        while not (stop and stop.is_set()):
            seq, frame = CAP.wait_frame(seq, 5)
            if CAP.error:
                raise RuntimeError(CAP.error)
            if frame is None:
                if time.time() - t0 > 130:
                    raise RuntimeError("fikk ikke bilde fra skjermen")
                continue
            wfile.write(f"--{BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n".encode())
            wfile.write(frame)
            wfile.write(b"\r\n")
            sent += 1
    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
        pass
    finally:
        CAP.leave(who)
    return sent


def relay(url, wfile, stop=None):
    """Hent MJPEG fra en annen PC og send den videre (telefonen er bare paret med én PC)."""
    import urllib.request
    with urllib.request.urlopen(url, timeout=150) as r:
        while not (stop and stop.is_set()):
            chunk = r.read(65536)
            if not chunk:
                break
            wfile.write(chunk)


# --------------------------------------------------------------------------
# «Del skjermen» i chatten/talen: egen delingsnøkkel, virker også for venner utenfor hjemmet (Tailscale)
# --------------------------------------------------------------------------
GRANTS = os.path.expanduser("~/.config/systemmonitor/se-pa-deling.json")
GRANT_SECS = 4 * 3600                     # så lenge en «Se på»-knapp i chatten virker
_GL = threading.Lock()


def _grants():
    try:
        with open(GRANTS, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    now = time.time()
    return {k: v for k, v in d.items() if isinstance(v, (int, float)) and v > now}


def grant():
    """Ny delingsnøkkel (gjelder i 4 timer). Lagres bare her – sendes med «Se på»-kortet i chatten."""
    tok = secrets.token_urlsafe(18)
    with _GL:
        d = _grants()
        d[tok] = time.time() + GRANT_SECS
        os.makedirs(os.path.dirname(GRANTS), exist_ok=True)
        tmp = GRANTS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f)
        if not IS_WIN:
            os.chmod(tmp, 0o600)
        os.replace(tmp, GRANTS)
    return tok


def check_grant(tok):
    if not tok or len(tok) < 16:
        return False
    return any(secrets.compare_digest(str(tok), k) for k in _grants())


def my_addrs():
    """Adressene andre kan nå denne PC-en på: Tailscale først (virker utenfor hjemmet), så hjemmenettet."""
    out = []
    try:
        import friends
        t = friends.tailscale_self()
        out += [a for a in (t.get("ip"), t.get("dns")) if a]
        out += friends._lan_ips()
    except Exception:  # noqa: BLE001
        pass
    return list(dict.fromkeys(out))[:5]


def reachable(addrs, port=27100, timeout=2.5):
    """Første adresse som svarer på Kontrollsenter-porten (prøves samtidig, rekkefølgen avgjør ved likt)."""
    import socket
    addrs = [a for a in dict.fromkeys(addrs) if a]
    ok = {}

    def probe(a):
        try:
            with socket.create_connection((a, port), timeout=timeout):
                ok[a] = True
        except OSError:
            ok[a] = False
    ts = [threading.Thread(target=probe, args=(a,), daemon=True) for a in addrs]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout + 0.5)
    return next((a for a in addrs if ok.get(a)), None)


def pc_address(name):
    """IP-adressen til en annen PC fra statusen den deler på NAS-en."""
    import homepcs
    for p in homepcs.fetch() or []:
        if p.get("name") == name and not p.get("off"):
            ips = p.get("ips") or []
            if ips:
                return ips[0]
    return None

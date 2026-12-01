"""Levende målinger fra NAS-en: CPU, minne, temperatur, disk, nettverk, press, helse.

Lett for den lille NAS-en: hver måling er én SSH-kommando som bare leser noen få filer i /proc og /sys
(ingen Python der). Utregning av prosent og fart skjer her på PC-en. Måleren går bare mens noen ser på tallene
(NAS-fanen, kortet på Oversikt eller mobilappen) – den stopper av seg selv etter et halvt minutt uten interesse.
"""
import re
import threading
import time
from collections import deque

FAST_S = 5            # sekunder mellom raske målinger
SLOW_S = 60           # sekunder mellom tunge målinger (SMART, prosesser, plass, torrent)
KEEP = 360            # 30 minutter historikk
IDLE_STOP = 30        # stopp når ingen har spurt på så lenge

_FAST = ("grep -sH '' /proc/stat /proc/meminfo /proc/loadavg /proc/uptime /proc/diskstats /proc/net/dev "
         "/proc/pressure/cpu /proc/pressure/io /proc/pressure/memory /proc/interrupts "
         "/sys/class/hwmon/hwmon0/name /sys/class/hwmon/hwmon0/temp1_input "
         "/sys/class/hwmon/hwmon1/name /sys/class/hwmon/hwmon1/temp1_input "
         "/sys/class/hwmon/hwmon2/name /sys/class/hwmon/hwmon2/temp1_input")

_SLOW = r"""LC_ALL=C; export LC_ALL
sudo -n smartctl -n standby -A -H /dev/sda 2>/dev/null; echo @@
sudo -n hdparm -C /dev/sda 2>/dev/null; echo @@
df -B1 -P / /srv/dev-disk-by-uuid-* 2>/dev/null; echo @@
ps -eo pcpu,rss,comm --sort=-pcpu | head -8; echo @@
sudo -n smbstatus -b 2>/dev/null | grep -c 'SMB[23]'; echo @@
systemctl --failed --no-legend 2>/dev/null | wc -l; echo @@
cat /sys/class/net/eth0/speed 2>/dev/null; echo @@
tailscale status --self=false --peers 2>/dev/null | grep -cv offline
"""

_S = {"last_ask": 0, "thread": None, "prev": None, "slow": {}, "slow_t": 0, "error": None, "cur": {},
      "hist": {k: deque(maxlen=KEEP) for k in ("t", "cpu", "mem", "temp", "rd", "wr", "rx", "tx", "io", "load")}}
_LOCK = threading.Lock()


def _ssh(cmd, timeout):
    import nasctl
    r = nasctl._run(cmd, timeout=timeout)
    if r.returncode not in (0, 1, 2):
        raise RuntimeError((r.stderr or r.stdout or "").strip()[-200:] or "ingen svar fra NAS-en")
    return r.stdout or ""


def _parse_fast(txt):
    """Utdata fra ett «grep -H»: «fil:linje» for hver linje i hver fil (ett program på NAS-en i stedet for ti)."""
    f = {}
    for ln in txt.splitlines():
        path, sep, line = ln.partition(":")
        if sep:
            f.setdefault(path, []).append(line)
    d = {"t": time.time()}
    stat = (f.get("/proc/stat") or ["cpu 0 0 0 0 0 0 0 0"])[0]
    d["cpu_raw"] = [int(x) for x in stat.split()[1:9]]   # user nice system idle iowait irq softirq steal
    mi = {}
    for ln in f.get("/proc/meminfo", []):
        m = re.match(r"(\w+):\s+(\d+)", ln)
        if m:
            mi[m.group(1)] = int(m.group(2)) * 1024
    d["mem"] = {"total": mi.get("MemTotal", 0), "avail": mi.get("MemAvailable", 0), "free": mi.get("MemFree", 0),
                "cache": mi.get("Cached", 0) + mi.get("Buffers", 0), "swap_total": mi.get("SwapTotal", 0),
                "swap_used": mi.get("SwapTotal", 0) - mi.get("SwapFree", 0), "dirty": mi.get("Dirty", 0)}
    la = ((f.get("/proc/loadavg") or [""])[0]).split()
    d["load"] = [float(x) for x in la[:3]] if len(la) >= 3 else []
    d["procs"] = int(la[3].split("/")[1]) if len(la) > 3 and "/" in la[3] else None   # tråder i alt
    up = ((f.get("/proc/uptime") or ["0"])[0]).split()
    d["uptime"] = float(up[0]) if up else 0
    rd = wr = io_ms = 0
    for ln in f.get("/proc/diskstats", []):
        x = ln.split()
        if len(x) > 13 and re.fullmatch(r"sd[a-z]", x[2]):
            rd += int(x[5]) * 512
            wr += int(x[9]) * 512
            io_ms += int(x[12])
    d["disk_raw"] = (rd, wr, io_ms)
    net = {}
    for ln in f.get("/proc/net/dev", []):
        name, sep, rest = ln.partition(":")
        x = rest.split()
        if sep and name.strip() in ("eth0", "tailscale0") and len(x) >= 9:
            net[name.strip()] = (int(x[0]), int(x[8]))
    d["net_raw"] = net
    temps = {}
    for i in range(3):
        n = f.get(f"/sys/class/hwmon/hwmon{i}/name")
        v = f.get(f"/sys/class/hwmon/hwmon{i}/temp1_input")
        if n and v:
            try:
                temps[n[0].strip()] = int(v[0]) / 1000
            except ValueError:
                pass
    d["temps"] = temps
    psi = {}
    for kind in ("cpu", "io", "memory"):
        for ln in f.get(f"/proc/pressure/{kind}", []):
            m = re.match(r"some avg10=([\d.]+) avg60=([\d.]+)", ln)
            if m:
                psi[kind] = {"10": float(m.group(1)), "60": float(m.group(2))}
    d["psi"] = psi
    irq = None
    for ln in f.get("/proc/interrupts", []):
        if ln.rstrip().endswith("eth0"):
            m = re.match(r"\s*\d+:\s+(\d+)", ln)
            irq = int(m.group(1)) if m else None
    d["irq_raw"] = irq
    return d


def _parse_slow(txt):
    p = txt.split("@@")
    p += [""] * (8 - len(p))
    s = {}
    sm = p[0]
    if "STANDBY" in sm.upper() and "ID#" not in sm:
        s["smart"] = {"standby": True}
    else:
        attrs = {}
        for ln in sm.splitlines():
            f = ln.split()
            if len(f) >= 10 and f[0].isdigit():
                attrs[f[1]] = f[9]
        def num(k):
            try:
                return int(re.match(r"\d+", attrs.get(k, "")).group(0))
            except (AttributeError, ValueError):
                return None
        s["smart"] = {"health": "OK" if "PASSED" in sm else ("FEIL" if "FAILED" in sm else None),
                      "temp": num("Temperature_Celsius") or num("Airflow_Temperature_Cel"),
                      "hours": num("Power_On_Hours"), "realloc": num("Reallocated_Sector_Ct"),
                      "pending": num("Current_Pending_Sector"), "uncorrect": num("Offline_Uncorrectable"),
                      "crc": num("UDMA_CRC_Error_Count"), "load_cycles": num("Load_Cycle_Count"),
                      "starts": num("Start_Stop_Count")}
    m = re.search(r"drive state is:\s*(.+)", p[1])
    st = (m.group(1).strip() if m else "").lower()
    s["spin"] = ("spinner" if "active" in st or "idle" in st else "hviler" if "standby" in st or "sleep" in st
                 else None)
    vols = []
    for ln in p[2].strip().splitlines()[1:]:
        f = ln.split()
        if len(f) >= 6:
            vols.append({"mount": "System" if f[5] == "/" else "Data", "size": int(f[1]), "used": int(f[2]),
                         "avail": int(f[3])})
    s["volumes"] = vols
    top = []
    for ln in p[3].strip().splitlines()[1:]:
        f = ln.split(None, 2)
        if len(f) == 3 and f[2] not in ("ps", "sh", "head", "bash", "sshd"):
            top.append({"cpu": float(f[0]), "mem": int(f[1]) * 1024, "name": f[2][:24]})
    s["top"] = top[:6]

    def i(x):
        try:
            return int(x.strip())
        except ValueError:
            return None
    s["smb_clients"], s["failed_units"], s["link_mbit"], s["ts_peers"] = i(p[4]), i(p[5]), i(p[6]), i(p[7])
    try:
        import nasfunk
        import nastorrent
        if not nasfunk.torrent_on():
            raise RuntimeError("torrent er av")
        st = nastorrent._call({"a": "list"}, 30)
        stats = st.get("stats") or {}
        tl = st.get("torrents") or []
        s["torrent"] = {"down": stats.get("down", 0), "up": stats.get("up", 0),
                        "active": sum(1 for t in tl if t.get("status") in (4, 6)),
                        "downloading": sum(1 for t in tl if t.get("status") == 4), "total": len(tl)}
    except Exception:  # noqa: BLE001 – torrent er valgfritt
        s["torrent"] = None
    return s


def _derive(prev, cur):
    dt = max(0.5, cur["t"] - prev["t"])
    a, b = prev["cpu_raw"], cur["cpu_raw"]
    tot = sum(b) - sum(a) or 1
    idle = (b[3] - a[3]) + (b[4] - a[4])
    out = {"cpu": max(0.0, min(100.0, 100 * (tot - idle) / tot)),
           "cpu_user": 100 * ((b[0] - a[0]) + (b[1] - a[1])) / tot,
           "cpu_sys": 100 * ((b[2] - a[2]) + (b[5] - a[5]) + (b[6] - a[6])) / tot,
           "cpu_iowait": 100 * (b[4] - a[4]) / tot}
    (r0, w0, io0), (r1, w1, io1) = prev["disk_raw"], cur["disk_raw"]
    out["rd"], out["wr"] = max(0, r1 - r0) / dt, max(0, w1 - w0) / dt
    out["disk_busy"] = max(0.0, min(100.0, (io1 - io0) / (dt * 10)))
    e0, e1 = prev["net_raw"].get("eth0", (0, 0)), cur["net_raw"].get("eth0", (0, 0))
    out["rx"], out["tx"] = max(0, e1[0] - e0[0]) / dt, max(0, e1[1] - e0[1]) / dt
    t0, t1 = prev["net_raw"].get("tailscale0"), cur["net_raw"].get("tailscale0")
    out["ts_rx"], out["ts_tx"] = ((max(0, t1[0] - t0[0]) / dt, max(0, t1[1] - t0[1]) / dt) if t0 and t1
                                  else (None, None))
    if prev.get("irq_raw") is not None and cur.get("irq_raw") is not None:
        out["irq"] = max(0, cur["irq_raw"] - prev["irq_raw"]) / dt
    return out


def _sample_once():
    txt = _ssh(_FAST, 20)
    cur = _parse_fast(txt)
    with _LOCK:
        prev = _S["prev"]
        _S["prev"] = cur
    if not prev:
        return
    d = _derive(prev, cur)
    m = cur["mem"]
    used = m["total"] - m["avail"]
    soc = next((v for k, v in cur["temps"].items() if "thermal" in k), None)
    if soc is None and cur["temps"]:
        soc = max(cur["temps"].values())
    c = dict(d, mem=m, mem_pct=100 * used / m["total"] if m["total"] else 0, mem_used=used, load=cur["load"],
             uptime=cur["uptime"], temps=cur["temps"], soc_temp=soc, psi=cur["psi"], procs=cur["procs"], t=cur["t"])
    with _LOCK:
        _S["cur"] = c
        _S["error"] = None
        h = _S["hist"]
        h["t"].append(cur["t"])
        h["cpu"].append(round(c["cpu"], 1))
        h["mem"].append(round(c["mem_pct"], 1))
        h["temp"].append(round(soc or 0, 1))
        h["rd"].append(round(c["rd"]))
        h["wr"].append(round(c["wr"]))
        h["rx"].append(round(c["rx"]))
        h["tx"].append(round(c["tx"]))
        h["io"].append(round(c["disk_busy"], 1))
        h["load"].append(c["load"][0] if c["load"] else 0)


def _loop():
    while time.time() - _S["last_ask"] < IDLE_STOP:
        t0 = time.time()
        try:
            _sample_once()
            if time.time() - _S["slow_t"] > SLOW_S:
                _S["slow_t"] = time.time()
                s = _parse_slow(_ssh(_SLOW, 40))
                with _LOCK:
                    _S["slow"] = s
        except Exception as e:  # noqa: BLE001
            with _LOCK:
                _S["error"] = str(e) or type(e).__name__
                _S["prev"] = None
        time.sleep(max(0.5, FAST_S - (time.time() - t0)))
    with _LOCK:
        _S["thread"] = None
        _S["prev"] = None


def available():
    try:
        import funksjoner
        import nasctl
        return bool(funksjoner.nas_ctl_on() and nasctl.cfg().get("setup"))
    except Exception:  # noqa: BLE001
        return False


def want():
    """Si fra at noen ser på målingene (starter måleren om nødvendig)."""
    _S["last_ask"] = time.time()
    with _LOCK:
        if _S["thread"] is None and available():
            _S["thread"] = threading.Thread(target=_loop, daemon=True, name="nas-målinger")
            _S["thread"].start()


def snapshot(history=True):
    want()
    with _LOCK:
        out = {"available": available(), "cur": dict(_S["cur"]), "slow": dict(_S["slow"]), "error": _S["error"],
               "interval": FAST_S, "running": _S["thread"] is not None}
        if history:
            out["hist"] = {k: list(v) for k, v in _S["hist"].items()}
    return out


# ------------------------------------------------------------------ tekst (brukes av PC og mobil)
def fmt_bytes(n, rate=False):
    n = float(n or 0)
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if abs(n) < 1000 or unit == "TB":
            s = f"{n:.0f} {unit}" if unit in ("B", "kB") else f"{n:.1f} {unit}"
            return s + ("/s" if rate else "")
        n /= 1000
    return ""


def temp_name(key):
    k = key.lower()
    if "thermal" in k or "cpu" in k or "soc" in k:
        return "Prosessor"
    if "mdio" in k or "phy" in k or "eth" in k:
        return "Nettverkschip"
    if "drivetemp" in k or "sd" in k:
        return "Disk"
    return key


def fmt_uptime(s):
    s = int(s or 0)
    d, h, m = s // 86400, s % 86400 // 3600, s % 3600 // 60
    return f"{d} d {h} t" if d else f"{h} t {m} min" if h else f"{m} min"

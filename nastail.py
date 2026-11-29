"""Tailscale på selve NAS-en – NAS-en er med i Tailscale og kan nås fra PC-er og mobilen borte, uten at noen PC
hjemme står på.

* NAS-ens egen Tailscale-adresse (100.x / nas.<tailnet>.ts.net) virker med en gang – ingen godkjenning trengs.
* «Del hjemmenettet» (subnet route) gjør at hele hjemmenettet (f.eks. 192.168.1.3) kan nås – godkjennes én gang.
* «Utgang hjemme» (exit node) sender all trafikk hjemmefra – f.eks. på offentlig wifi.
Styres over SSH (samme nøkkel som NAS-styringen). Lokal status hentes fra Tailscale på denne PC-en.
"""
import json
import re
import shlex

import nasctl
import tailnas

ADMIN_URL = tailnas.ADMIN_URL
KEYS_URL = "https://login.tailscale.com/admin/settings/keys"

_PROBE = r'''import json, subprocess
def run(c):
    try: return subprocess.run(c, capture_output=True, text=True, timeout=15)
    except Exception: return None
out = {"installed": False}
v = run(["tailscale", "version"])
if v and v.returncode == 0:
    out["installed"] = True
    out["version"] = v.stdout.split()[0]
    s = run(["tailscale", "status", "--json"])
    try: d = json.loads(s.stdout)
    except Exception: d = {}
    me = d.get("Self") or {}
    out.update(state=d.get("BackendState"), auth_url=d.get("AuthURL") or "", host=me.get("HostName"),
               dns=(me.get("DNSName") or "").rstrip("."), ips=me.get("TailscaleIPs") or [],
               key_expiry=me.get("KeyExpiry"), primary=me.get("PrimaryRoutes") or [], tailnet=(d.get("CurrentTailnet") or {}).get("Name"))
    p = run(["sudo", "-n", "tailscale", "debug", "prefs"])
    try: pr = json.loads(p.stdout)
    except Exception: pr = None
    if pr is not None:
        out.update(routes=pr.get("AdvertiseRoutes") or [], auto_update=bool((pr.get("AutoUpdate") or {}).get("Apply")))
        out["exit"] = "0.0.0.0/0" in out["routes"]
        out["routes"] = [r for r in out["routes"] if r not in ("0.0.0.0/0", "::/0")]
try: out["forward"] = open("/proc/sys/net/ipv4/ip_forward").read().strip() == "1"
except OSError: out["forward"] = None
print(json.dumps(out))
'''

_FWD = ("printf 'net.ipv4.ip_forward = 1\\nnet.ipv6.conf.all.forwarding = 1\\n' > /etc/sysctl.d/99-tailscale.conf && "
        "echo 1 > /proc/sys/net/ipv4/ip_forward && echo 1 > /proc/sys/net/ipv6/conf/all/forwarding")


def _root(cmd, timeout=120):
    r = nasctl._run_root(cmd, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "kommandoen feilet på NAS-en")
    return r.stdout


def _local_peer(st=None):
    """NAS-en sett fra Tailscale på denne PC-en (eller None)."""
    st = st if st is not None else tailnas._status()
    if not st:
        return None
    want_ip = (nasctl.cfg().get("ts_ip") or "")
    for p in (st.get("Peer") or {}).values():
        ips = p.get("TailscaleIPs") or []
        name = (p.get("HostName") or "").lower()
        if (want_ip and want_ip in ips) or name in ("nas", "personalcloud"):
            return p
    return None


def status():
    sub = tailnas.home_subnet() or "192.168.1.0/24"
    r = nasctl._run("python3 -c " + shlex.quote(_PROBE), timeout=40)
    try:
        d = json.loads((r.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        raise RuntimeError((r.stderr or r.stdout or "").strip()[-300:] or "NAS-en svarte ikke") from None
    d["subnet"] = sub
    d["running"] = d.get("state") == "Running"
    d["sharing"] = sub in (d.get("routes") or [])
    d["approved"] = sub in (d.get("primary") or [])
    if d.get("ips"):                                    # husk adressen, så programmet finner NAS-en borte
        c = nasctl.cfg()
        if c.get("ts_ip") != d["ips"][0] or c.get("ts_dns") != d.get("dns"):
            c.update(ts_ip=d["ips"][0], ts_dns=d.get("dns"))
            nasctl._save(c)
    st = tailnas._status()
    peer = _local_peer(st)
    d["pc_ts"] = bool(st and st.get("BackendState") == "Running")
    d["pc_accept"] = tailnas.status().get("accept") if d["pc_ts"] else False
    if peer:
        d["exit_ok"] = bool(peer.get("ExitNodeOption"))
        d["approved"] = d["approved"] or sub in (peer.get("PrimaryRoutes") or [])
    return d


def share_home(on=True):
    sub = tailnas.home_subnet() or "192.168.1.0/24"
    st = status()
    routes = [r for r in (st.get("routes") or []) if r != sub] + ([sub] if on else [])
    args = "--advertise-routes=" + ",".join(routes)
    _root((_FWD + " && " if on else "") + "tailscale set " + shlex.quote(args), 60)
    return ("NAS-en deler hjemmenettet ✓ – godkjenn ruten én gang i Tailscale (åpnes nå)" if on
            else "NAS-en deler ikke hjemmenettet lenger")


def exit_node(on=True):
    _root((_FWD + " && " if on else "") + f"tailscale set --advertise-exit-node={'true' if on else 'false'}", 60)
    return ("NAS-en tilbys som utgang ✓ – godkjenn «Use as exit node» for nas i Tailscale (åpnes nå)" if on
            else "NAS-en er ikke utgang lenger")


def auto_update(on=True):
    _root(f"tailscale set --auto-update={'true' if on else 'false'}", 60)
    return "Tailscale på NAS-en oppdaterer seg selv ✓" if on else "Automatisk oppdatering av Tailscale er av"


def login():
    """Start innlogging (NAS-en ikke logget inn ennå) – returnerer lenken som må åpnes."""
    out = _root("timeout 20 tailscale up --hostname=nas 2>&1 || true", 40)
    m = re.search(r"https://login\.tailscale\.com/\S+", out)
    if m:
        return m.group(0)
    st = status()
    if st.get("auth_url"):
        return st["auth_url"]
    if st.get("running"):
        return ""
    raise RuntimeError("fikk ingen innloggingslenke fra Tailscale")


def install():
    _root("curl -fsSL https://tailscale.com/install.sh | sh && systemctl enable --now tailscaled", 900)
    return "Tailscale er installert på NAS-en ✓ – trykk «Logg inn»"


def addresses(st=None):
    """Adresser NAS-en kan nås på gjennom Tailscale."""
    c = nasctl.cfg()
    ip = (st or {}).get("ips", [None])[0] if st and st.get("ips") else c.get("ts_ip")
    dns = (st or {}).get("dns") or c.get("ts_dns")
    return [a for a in (dns, ip) if a]

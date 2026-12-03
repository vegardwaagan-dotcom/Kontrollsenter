"""«Fiks ventemodus og dvale» – finner og retter vanlige feil med hvilemodus (suspend) og dvale (hibernate).

Linux (alle distroer – rpm-ostree, dnf, apt, pacman, zypper; GRUB, systemd-boot, kernelstub):
  * hvilemodus/dvale skrudd av (maskerte systemd-mål, AllowSuspend=no i sleep.conf)
  * PC-en våkner med en gang: leser kjerneloggen etter falske vekkesignaler («PME: Spurious native interrupt»,
    «Wakeup pending») og tar bort vekkeretten fra akkurat de PCIe-portene (udev-regel, gjelder etter omstart også).
    På AMD-hovedkort uten spor i loggen: de kjente synderne GPP0/GPP8. USB (tastatur/mus) og av/på-knappen vekker fortsatt
  * NVIDIA: videominnet tas vare på (PreserveVideoMemoryAllocations) og nvidia-suspend/resume/hibernate er på
  * s2idle som feiler der «deep» (S3) finnes: kjerneparameter mem_sleep_default=deep
  * dvale: forklarer hvorfor den ikke går (Secure Boot, for lite swap) – endrer ikke disken
  * programmer som holder PC-en våken (inhibitorer) vises
Windows (powercfg, én administrator-forespørsel):
  * dvale av -> på, vekketidtakere av, nettverkskort og andre enheter som vekker PC-en (unntatt tastatur/mus) av,
    «tilkoblet standby» av (Modern Standby), og hva som vekket PC-en sist og hva som holder den våken nå
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys

IS_WIN = sys.platform == "win32"
UDEV = "/etc/udev/rules.d/62-kontrollsenter-vekking.rules"
SLEEPCONF = "/etc/systemd/sleep.conf.d/90-kontrollsenter.conf"
S3CONF = "/etc/systemd/sleep.conf.d/91-kontrollsenter-s3.conf"
NVCONF = "/etc/modprobe.d/kontrollsenter-nvidia-sleep.conf"
TARGETS = ("sleep.target", "suspend.target", "hibernate.target", "hybrid-sleep.target", "suspend-then-hibernate.target")


def _run(cmd, t=20):
    try:
        kw = {"creationflags": 0x08000000} if IS_WIN else {}
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=t, errors="replace", **kw)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except (OSError, subprocess.SubprocessError) as e:
        return 127, str(e)


def _read(p, d=""):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return d


def _item(key, ok, title, detail="", cmds=None, info=False):
    return {"key": key, "ok": bool(ok), "title": title, "detail": detail, "cmds": cmds or [], "info": info}


# ---------------------------------------------------------------------------------------------------------------
# Linux
# ---------------------------------------------------------------------------------------------------------------
def _journal_kernel(days=30):
    code, out = _run(["journalctl", "-k", "--no-pager", "-q", "-o", "short-unix", "--since", f"-{days}d", "-g",
                      r"PM: suspend (entry|exit)|PME: Spurious|Wakeup pending|failed to suspend|Some devices failed|"
                      r"Abort CPU freeze|PM: hibernation|not been configured for suspend-to-idle|Unsupported suspend state"],
                 30)
    return out if code == 0 else ""


def _suspend_stats(log):
    """Antall hvileforsøk, hvor mange som våknet med en gang (< 20 s), feilede, og PCI-adresser med falske signaler."""
    tries = quick = failed = 0
    exits = []
    last_entry = None
    spurious = set()
    fail_dev = set()
    for ln in log.splitlines():
        m = re.match(r"\s*(\d+\.\d+)\s", ln)
        t = float(m.group(1)) if m else 0
        if "PM: suspend entry" in ln:
            tries += 1
            last_entry = t
        if "PM: suspend exit" in ln:
            exits.append(t)
        if "PM: suspend exit" in ln and last_entry is not None:
            if t - last_entry < 20:
                quick += 1
            last_entry = None
        if "Some devices failed" in ln or "Abort CPU freeze" in ln:
            failed += 1
        sp = re.search(r"pcieport (\S+): PME: Spurious", ln)
        if sp:
            spurious.add(sp.group(1))
        fd = re.search(r"(\S+) (\S+): PM: failed to suspend", ln)
        if fd:
            fail_dev.add(f"{fd.group(1)} {fd.group(2)}")
    return {"tries": tries, "quick": quick, "failed": failed, "spurious": sorted(spurious), "fail_dev": sorted(fail_dev),
            "exits": exits}


def _acpi_wakeup():
    """[(navn, enabled, pci-adresse)] fra /proc/acpi/wakeup."""
    out = []
    for ln in _read("/proc/acpi/wakeup").splitlines()[1:]:
        f = ln.split()
        if len(f) >= 3:
            pci = next((x[4:] for x in f if x.startswith("pci:")), None)
            out.append((f[0], "*enabled" in ln, pci))
    return out


def _kernel_args_cmd(arg):
    """Root-kommando som legger til en kjerneparameter på denne distroen (None hvis vi ikke vet hvordan)."""
    q = arg.replace('"', '')
    if os.path.exists("/run/ostree-booted") and shutil.which("rpm-ostree"):
        return f"rpm-ostree kargs --append-if-missing={q}"
    if shutil.which("grubby"):
        return f"grubby --update-kernel=ALL --args={q}"
    if shutil.which("kernelstub"):
        return f"kernelstub -a {q}"
    if os.path.exists("/etc/kernel/cmdline") and shutil.which("kernel-install"):
        return (f"grep -qw '{q}' /etc/kernel/cmdline || sed -i 's/$/ {q}/' /etc/kernel/cmdline; "
                "for k in /usr/lib/modules/*/vmlinuz; do kernel-install add $(basename $(dirname $k)) $k; done")
    if os.path.exists("/etc/default/grub"):
        mk = ("update-grub" if shutil.which("update-grub") else
              "grub2-mkconfig -o /boot/grub2/grub.cfg" if shutil.which("grub2-mkconfig") else
              "grub-mkconfig -o /boot/grub/grub.cfg")
        return (f"grep -q '{q}' /etc/default/grub || sed -i 's/^GRUB_CMDLINE_LINUX_DEFAULT=\"/&{q} /' /etc/default/grub; {mk}")
    return None


def _initramfs_cmd():
    if os.path.exists("/run/ostree-booted"):
        return None
    for exe, cmd in (("dracut", "dracut -f --regenerate-all"), ("mkinitcpio", "mkinitcpio -P"),
                     ("update-initramfs", "update-initramfs -u -k all")):
        if shutil.which(exe):
            return cmd
    return None


def diagnose_linux():
    items = []
    # 1 – skrudd av i systemd
    masked = []
    for t in TARGETS:
        code, out = _run(["systemctl", "is-enabled", t], 5)
        if out.strip() == "masked":
            masked.append(t)
    items.append(_item("masked", not masked, "Hvilemodus og dvale er slått på i systemet",
                       ("Skrudd av (maskert): " + ", ".join(masked)) if masked else "",
                       ["systemctl unmask " + " ".join(masked)] if masked else None))
    confs = ["/etc/systemd/sleep.conf"] + sorted(glob.glob("/etc/systemd/sleep.conf.d/*.conf")) + \
        sorted(glob.glob("/usr/lib/systemd/sleep.conf.d/*.conf"))
    off = [f"{os.path.basename(p)}: {m.group(0)}" for p in confs for m in
           re.finditer(r"(?m)^\s*Allow(Suspend|Hibernation|HybridSleep|SuspendThenHibernate)\s*=\s*(no|false|0)", _read(p))]
    items.append(_item("sleepconf", not off, "Ingen innstilling forbyr hvilemodus", "; ".join(off),
                       [f"mkdir -p {os.path.dirname(SLEEPCONF)} && printf '[Sleep]\\nAllowSuspend=yes\\nAllowHibernation=yes\\n"
                        f"AllowHybridSleep=yes\\nAllowSuspendThenHibernate=yes\\n' > {SLEEPCONF}"] if off else None))
    # 2 – våkner med en gang
    log = _journal_kernel()
    st = _suspend_stats(log)
    wake = _acpi_wakeup()
    by_pci = {pci: (name, en) for name, en, pci in wake if pci}
    bad = [a for a in st["spurious"] if by_pci.get(a, ("", True))[1] or a not in by_pci]
    amd = "AuthenticAMD" in _read("/proc/cpuinfo")
    if not st["spurious"] and amd and (st["quick"] or st["failed"]):   # loggen peker ikke ut noen: de kjente synderne
        bad = [pci for name, en, pci in wake if en and pci and name in ("GPP0", "GPP8")]
    if os.path.exists(UDEV):
        have = re.findall(r'KERNEL=="([^"]+)"', _read(UDEV))
        bad = [a for a in bad if a not in have or _read(f"/sys/bus/pci/devices/{a}/power/wakeup").strip() != "disabled"]
    names = [f"{by_pci.get(a, ('?',))[0]} ({a})" for a in bad]
    rules = "".join(f'ACTION=="add", SUBSYSTEM=="pci", KERNEL=="{a}", ATTR{{power/wakeup}}="disabled"\\n' for a in bad)
    fixed = [a for a in st["spurious"] if _read(f"/sys/bus/pci/devices/{a}/power/wakeup").strip() == "disabled"]
    detail = (f"Siste 30 dager: {st['tries']} forsøk, {st['quick']} våknet med en gang, {st['failed']} feilet." +
              (f" Allerede rettet: {', '.join(by_pci.get(a, ('?',))[0] for a in fixed)}." if fixed else "") +
              (f" Falske vekkesignaler fra: {', '.join(names)}." if names else ""))
    items.append(_item("wake", not bad, "Ingen enheter vekker PC-en med en gang", detail,
                       [f"printf '# Kontrollsenter: disse PCIe-portene sendte falske vekkesignaler\\n{rules}' >> {UDEV}"] +
                       [f"echo disabled > /sys/bus/pci/devices/{a}/power/wakeup" for a in bad] if bad else None))
    # 3 – NVIDIA
    if os.path.isdir("/proc/driver/nvidia"):
        par = _read("/proc/driver/nvidia/params")
        preserve = re.search(r"PreserveVideoMemoryAllocations: 1", par) is not None
        notif = re.search(r"UseKernelSuspendNotifiers: 1", par) is not None
        svc_off = []
        for s in ("nvidia-suspend.service", "nvidia-resume.service", "nvidia-hibernate.service"):
            code, out = _run(["systemctl", "is-enabled", s], 5)
            if out.strip() in ("disabled", "masked"):
                svc_off.append(s)
        has_svc = any(_run(["systemctl", "cat", s], 5)[0] == 0 for s in ("nvidia-suspend.service",))
        hook = notif or (has_svc and not svc_off) or os.path.exists("/usr/lib/systemd/system-sleep/nvidia")
        cmds = []
        if not preserve:
            k = _kernel_args_cmd("nvidia.NVreg_PreserveVideoMemoryAllocations=1")
            cmds.append(f"printf 'options nvidia NVreg_PreserveVideoMemoryAllocations=1 NVreg_TemporaryFilePath=/var/tmp\\n' > {NVCONF}")
            if os.path.exists("/run/ostree-booted") and k:
                cmds.append(k)
            elif _initramfs_cmd():
                cmds.append(_initramfs_cmd())
        if svc_off:
            cmds.append("systemctl unmask " + " ".join(svc_off) + "; systemctl enable " + " ".join(svc_off))
        ok = preserve and (hook or not has_svc) and not svc_off
        items.append(_item("nvidia", ok, "NVIDIA tar vare på skjermbildet i hvilemodus",
                           "" if ok else ("Videominnet tas ikke vare på (svart skjerm etter hvilemodus)" if not preserve
                                          else "nvidia-suspend/resume/hibernate er av"), cmds))
    # 4 – s2idle som BIOS ikke støtter: bruk bare S3 (ellers prøver systemet s2idle når S3 avbrytes -> svart skjerm)
    ms = _read("/sys/power/mem_sleep").strip()
    no_s2idle = bool(re.search(r"not been configured for suspend-to-idle|Unsupported suspend state", log))
    s3_only = "SuspendState=mem" in _read(S3CONF)
    if no_s2idle and "deep" in ms:
        items.append(_item("s3only", s3_only, "Bruker bare S3 (BIOS-en støtter ikke s2idle)",
                           "" if s3_only else "Når S3 avbrytes, prøver systemet s2idle – det støtter ikke hovedkortet, "
                           "og skjermen kan bli svart etterpå",
                           None if s3_only else
                           [f"mkdir -p {os.path.dirname(S3CONF)} && printf '[Sleep]\\nSuspendState=mem\\n"
                            f"MemorySleepMode=deep\\n' > {S3CONF}", "echo deep > /sys/power/mem_sleep"]))
    if "[s2idle]" in ms and "deep" in ms and (st["failed"] or st["quick"]) and not no_s2idle:
        k = _kernel_args_cmd("mem_sleep_default=deep")
        items.append(_item("memsleep", False, "Bruker den mest stabile hvilemodusen (S3)",
                           "s2idle feiler – maskinen støtter S3 («deep»). Gjelder etter omstart.",
                           ["echo deep > /sys/power/mem_sleep"] + ([k] if k else [])))
    else:
        items.append(_item("memsleep", True, "Hvilemodus-typen er riktig", ms, info=True))
    # 5 – svart skjerm etter hvilemodus (skrivebordet fikk ikke skjermene tilbake)
    code, jl = _run(["journalctl", "--no-pager", "-q", "-o", "short-unix", "--since", "-30d", "-g",
                     r"Applying output configuration failed: EACCESS|failed to set mode|Atomic commit failed|"
                     r"Failed to page flip|GPU has fallen off the bus|NVRM: Xid"], 30)
    errs = [float(m.group(1)) for m in (re.match(r"\s*(\d+\.?\d*)", ln) for ln in (jl.splitlines() if code == 0 else []))
            if m]
    black = sum(1 for x in st["exits"] if any(0 <= e - x <= 120 for e in errs))   # bare rett etter at PC-en våknet
    if black:
        items.append(_item("black", False, "Svart skjerm etter hvilemodus",
                           f"Skjedd {black} gang(er) siste 30 dager: skjermen fikk ikke tegne etter et mislykket "
                           "hvileforsøk. Rettes av punktene over. Skjer det likevel: Ctrl+Alt+F3 og så Ctrl+Alt+F2 "
                           "(eller F1) henter skjermen tilbake uten omstart.", info=True))
    # 6 – feilende enheter (bare informasjon)
    if st["fail_dev"]:
        items.append(_item("faildev", False, "Enheter som har nektet å gå i hvilemodus",
                           ", ".join(st["fail_dev"]) + " – rettes oftest av at PC-en ikke vekkes med en gang (over). "
                           "Hjelper ikke det: oppdater BIOS og drivere.", info=True))
    # 6 – dvale
    code, out = _run(["busctl", "call", "org.freedesktop.login1", "/org/freedesktop/login1",
                      "org.freedesktop.login1.Manager", "CanHibernate"], 10)
    can = re.search(r'"(\w+)"', out)
    can = can.group(1) if can else "?"
    why = []
    if "[integrity]" in _read("/sys/kernel/security/lockdown") or "[confidentiality]" in _read(
            "/sys/kernel/security/lockdown"):
        why.append("Secure Boot (lockdown) blokkerer dvale")
    mem = int(re.search(r"MemTotal:\s+(\d+)", _read("/proc/meminfo")).group(1)) * 1024
    disk_swap = 0
    for ln in _read("/proc/swaps").splitlines()[1:]:
        f = ln.split()
        if len(f) >= 3 and "zram" not in f[0]:
            disk_swap += int(f[2]) * 1024
    if disk_swap < mem * 0.6:
        why.append(f"for lite swap på disken ({disk_swap / 1e9:.0f} GB – trenger rundt {mem / 1e9:.0f} GB; zram teller ikke)")
    items.append(_item("hibernate", can == "yes", "Dvale (hibernate) er mulig",
                       "Dvale virker." if can == "yes" else
                       "Dvale går ikke: " + ("; ".join(why) or "systemet sier nei") + ". Hvilemodus virker uansett. "
                       "Kontrollsenter endrer ikke disk eller Secure Boot for dette.", info=True))
    # 7 – hva holder PC-en våken nå
    code, out = _run(["systemd-inhibit", "--list", "--no-pager", "--no-legend", "--mode=block"], 10)
    hold = []
    for ln in out.splitlines():
        f = ln.split()
        if len(f) >= 6 and "sleep" in f[5].split(":"):
            hold.append(f"{f[4]} ({f[0]})")
    items.append(_item("inhibit", not hold, "Ingen programmer hindrer hvilemodus nå",
                       ("Holder PC-en våken: " + ", ".join(hold)) if hold else "", info=True))
    return items


# ---------------------------------------------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------------------------------------------
KEEP_WAKE = re.compile(r"keyboard|tastatur|mouse|mus\b|hid|bluetooth.*(keyboard|mouse)", re.I)


def diagnose_windows():
    items = []
    code, a = _run(["powercfg", "/a"], 20)
    hib_off = bool(re.search(r"Hibernation has not been enabled|Dvalemodus er ikke aktivert|dvalemodus er ikke aktivert", a, re.I))
    items.append(_item("hib", not hib_off, "Dvale er slått på", "Dvale er av i Windows" if hib_off else "",
                       ["powercfg /hibernate on"] if hib_off else None))
    code, q = _run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_SLEEP", "RTCWAKE"], 20)
    on = re.findall(r":\s*0x0*([0-9a-fA-F]+)\s*$", q, re.M)
    timers = any(v not in ("0",) for v in on[-2:]) if on else False
    items.append(_item("timers", not timers, "Vekketidtakere er av (Windows Update vekker ikke PC-en)",
                       "Programmer og oppdateringer kan vekke PC-en" if timers else "",
                       ["powercfg /setacvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 0",
                        "powercfg /setdcvalueindex SCHEME_CURRENT SUB_SLEEP RTCWAKE 0",
                        "powercfg /setactive SCHEME_CURRENT"] if timers else None))
    code, d = _run(["powercfg", "-devicequery", "wake_armed"], 20)
    devs = [x.strip() for x in d.splitlines() if x.strip() and not x.strip().upper().startswith("NONE")]
    off = [x for x in devs if not KEEP_WAKE.search(x)]
    items.append(_item("wakedev", not off, "Bare tastatur og mus kan vekke PC-en",
                       ("Kan også vekke PC-en: " + ", ".join(off)) if off else "",
                       [f'powercfg -devicedisablewake "{x}"' for x in off] if off else None))
    code, q2 = _run(["powercfg", "/q", "SCHEME_CURRENT", "SUB_PCIEXPRESS", "ASPM"], 20)
    aspm = re.findall(r":\s*0x0*([0-9a-fA-F]+)\s*$", q2, re.M)
    if aspm and aspm[0] != "0":
        items.append(_item("aspm", False, "PCIe-strømsparing er av (vanlig årsak til svart skjerm etter hvilemodus)",
                           "Skjermkortet kan bli stående i strømsparing og ikke våkne",
                           ["powercfg /setacvalueindex SCHEME_CURRENT SUB_PCIEXPRESS ASPM 0",
                            "powercfg /setactive SCHEME_CURRENT"]))
    if re.search(r"S0 Low Power Idle.*Network Connected|Standby \(S0 Low Power Idle\) Network Connected", a, re.I | re.S):
        items.append(_item("s0net", False, "Modern Standby uten nettverk (bruker ikke strøm i vesken)",
                           "Tilkoblet standby: PC-en holder nettet oppe og kan våkne",
                           ["powercfg /setacvalueindex SCHEME_CURRENT SUB_NONE F15576E8-98B7-4186-B944-EAFA664402D9 0",
                            "powercfg /setdcvalueindex SCHEME_CURRENT SUB_NONE F15576E8-98B7-4186-B944-EAFA664402D9 0",
                            "powercfg /setactive SCHEME_CURRENT"]))
    code, lw = _run(["powercfg", "/lastwake"], 20)
    src = re.findall(r"(?:Friendly Name|Vennlig navn|Description|Beskrivelse)\s*:\s*(.+)", lw)
    items.append(_item("lastwake", True, "Hva vekket PC-en sist", ", ".join(dict.fromkeys(s.strip() for s in src if s.strip()))
                       or "ukjent (av/på-knappen eller tastaturet)", info=True))
    items.append(_item("requests", True, "Hva som holder PC-en våken nå",
                       "Vises etter «Fiks alt» (krever administrator)", info=True))
    return items


# ---------------------------------------------------------------------------------------------------------------
def diagnose():
    return diagnose_windows() if IS_WIN else diagnose_linux()


def summary(items):
    bad = [i for i in items if not i["ok"] and i["cmds"]]
    note = [i for i in items if not i["ok"] and not i["cmds"]]
    return {"fixable": len(bad), "notes": len(note), "items": items}


def fix(items=None):
    """Rett alt som kan rettes (én passord-/administratorforespørsel). Returnerer (ok, melding)."""
    items = items if items is not None else diagnose()
    cmds = [c for i in items if not i["ok"] for c in i["cmds"]]
    if IS_WIN:
        import tempfile
        log = os.path.join(tempfile.gettempdir(), "ks-sleepfix.txt")
        ps = os.path.join(tempfile.gettempdir(), "ks-sleepfix.ps1")
        body = "\r\n".join(["$ErrorActionPreference='Continue'", f"Start-Transcript -Path '{log}' -Force | Out-Null"] +
                           cmds + ["'--- hva holder PC-en våken ---'", "powercfg /requests", "Stop-Transcript | Out-Null"])
        with open(ps, "w", encoding="utf-8-sig") as f:
            f.write(body)
        code, out = _run(["powershell", "-NoProfile", "-Command",
                          f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
                          f"'-NoProfile -ExecutionPolicy Bypass -File \"{ps}\"'"], 300)
        if code != 0:
            return False, "Avbrutt – godkjenn administrator-spørsmålet for å rette"
        req = _read(log)
        m = re.search(r"--- hva holder PC-en våken ---(.*)", req, re.S)
        busy = [ln.strip() for ln in (m.group(1) if m else "").splitlines()
                if ln.strip() and not ln.strip().endswith(":") and ln.strip().upper() != "NONE." and "Transcript" not in ln]
        return True, (f"Rettet {len(cmds)} ting ✓" if cmds else "Ingenting å rette ✓") + \
            (" · Holder PC-en våken: " + "; ".join(busy[:4]) if busy else "")
    if not cmds:
        return True, "Ingenting å rette – hvilemodus og dvale er satt opp riktig ✓"
    import tools
    ok, msg = tools.run_root(cmds + ["udevadm control --reload 2>/dev/null || true"])
    if not ok:
        return False, f"Ble ikke rettet: {msg or 'avbrutt'}"
    reboot = any("kargs" in c or "grub" in c or "kernelstub" in c or "kernel-install" in c or "initramfs" in c
                 or "dracut" in c or "mkinitcpio" in c for c in cmds)
    return True, "Rettet ✓" + (" – start PC-en på nytt for at alt skal gjelde" if reboot else
                               " – prøv hvilemodus nå")


def report_text(items):
    """Ren tekst (kopieres og sendes til den som hjelper)."""
    import platform
    head = f"Ventemodus og dvale – {platform.node()} ({'Windows' if IS_WIN else _read('/etc/os-release').split('PRETTY_NAME=')[-1].split(chr(10))[0].strip(chr(34))})"
    lines = [head]
    for i in items:
        lines.append(("OK  " if i["ok"] else "INFO" if i["info"] or not i["cmds"] else "FEIL") + "  " + i["title"])
        if i["detail"]:
            lines.append("      " + i["detail"])
    return "\n".join(lines)


def report(items):
    """Kort tekst til mobilen og AI-en."""
    return [{"ok": i["ok"], "title": i["title"], "detail": i["detail"], "fix": bool(i["cmds"]), "info": i["info"]}
            for i in items]


if __name__ == "__main__":
    print(json.dumps(report(diagnose()), ensure_ascii=False, indent=1))

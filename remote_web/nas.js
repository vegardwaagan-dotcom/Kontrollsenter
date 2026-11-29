// NAS-disken i appen: bla i NAS-en gjennom PC-en (virker også borte via Tailscale), last ned, last opp, ordne.
(() => {
  const esc2 = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const human = (n) => { const u = ["B", "kB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; };
  const card = document.createElement("div");
  card.className = "card"; card.id = "c-nas";
  card.innerHTML = '<h2>NAS-disken</h2><p class="dim small" id="nas-where">Trykk for å se NAS-en</p>'
    + '<div class="row wrap"><select id="nas-share"></select><button class="soft small" id="nas-up" aria-label="Opp">⬆️</button>'
    + '<button class="soft small" id="nas-new">＋ Mappe</button><label class="soft small btn-like" id="nas-upl">⤴ Last opp<input type="file" id="nas-file" multiple hidden></label>'
    + '<button class="soft small" id="nas-here" title="Bruk denne mappa for Kontrollsenter">📌 Bruk mappa</button>'
    + '<button class="soft small" id="nas-loc" title="Endre NAS-adresse / sti">⚙️</button></div>'
    + '<div class="dim small" id="nas-path"></div><div id="nas-login" hidden><input id="nas-user" placeholder="Brukernavn på NAS-en">'
    + '<input id="nas-pw" type="password" placeholder="Passord"><button class="primary small" id="nas-login-go">Logg inn</button></div>'
    + '<div id="nas-list" class="list"></div><div class="dim small" id="nas-msg"></div>';
  const host = document.querySelector("#kontroll .grid") || document.querySelector("#kontroll");
  if (!host) return;
  host.appendChild(card);
  const $n = (s) => card.querySelector(s);
  let share = "", path = "", curLoc = "", loaded = false;

  async function shares() {
    let r; try { r = await api("/api/nas/shares"); } catch (e) { $n("#nas-where").textContent = "✗ " + e.message; return; }
    curLoc = r.location || "";
    $n("#nas-where").textContent = (r.where === "hjemme" ? "● NAS-en er tilkoblet (hjemme)"
      : r.where === "lokal" ? "● NAS-en er tilkoblet (lokal sti)"
      : r.where === "tailscale" ? "● NAS-en er tilkoblet gjennom Tailscale" : "○ PC-en når ikke NAS-en nå")
      + (curLoc ? " · " + curLoc : "");
    const names = r.shares.map((s) => s.name).sort((a, b) => (a !== r.default) - (b !== r.default) || a.localeCompare(b));
    share = share || r.default;
    if (r.gate && window.KS && KS.setNasGate) { try { KS.setNasGate(JSON.stringify(r.gate)); } catch (e) {} }  // husk hjemmeporten
    $n("#nas-share").innerHTML = names.map((x) => '<option' + (x === share ? " selected" : "") + ">" + esc2(x) + "</option>").join("");
    if (r.where) go("");
  }
  async function go(p) {
    path = p; $n("#nas-path").textContent = "📁 " + share + (p ? " › " + p.split("/").join(" › ") : "");
    $n("#nas-msg").textContent = "Henter …";
    let r; try { r = await api("/api/nas/list?share=" + encodeURIComponent(share) + "&path=" + encodeURIComponent(p)); }
    catch (e) {
      $n("#nas-list").innerHTML = ""; $n("#nas-msg").textContent = "✗ " + e.message;
      $n("#nas-login").hidden = !/logg inn|passord/i.test(e.message); return;
    }
    $n("#nas-login").hidden = true;
    $n("#nas-msg").textContent = r.items.length ? "" : "Mappa er tom";
    $n("#nas-list").innerHTML = r.items.map((it, i) => '<div class="row between nas-it" data-i="' + i + '"><span>' + (it.dir ? "📁 " : "📄 ")
      + "<b>" + esc2(it.name) + "</b>" + (it.dir ? "" : ' <small class="dim">' + human(it.size) + "</small>") + "</span>"
      + '<button class="soft small" data-more="' + i + '">⋯</button></div>').join("");
    card.querySelectorAll(".nas-it").forEach((row) => {
      const it = r.items[+row.dataset.i], full = (p ? p + "/" : "") + it.name;
      row.onclick = (e) => { if (e.target.dataset.more !== undefined) return; it.dir ? go(full) : download(full, it.name); };
      row.querySelector("[data-more]").onclick = () => more(full, it);
    });
  }
  function fileUrl(full) {
    return location.origin + "/api/nas/file?share=" + encodeURIComponent(share) + "&path=" + encodeURIComponent(full) + "&k=" + encodeURIComponent(token);
  }
  function download(full, name) {
    if (window.KS && KS.download) { KS.download(fileUrl(full), name); toast("Lastes ned til telefonen: " + name); }
    else window.open(fileUrl(full), "_blank");
  }
  async function more(full, it) {
    const choice = prompt((it.dir ? "Mappe: " : "Fil: ") + it.name + "\nSkriv nytt navn – eller «slett» for å slette:", it.name);
    if (choice === null || choice.trim() === it.name) return;
    let r;
    if (choice.trim().toLowerCase() === "slett") {
      if (!(await confirmDlg("Slette «" + it.name + "» fra NAS-en? Det kan ikke angres."))) return;
      r = await act({ a: "nas", do: "delete", share, path: full, dir: it.dir });
    } else r = await act({ a: "nas", do: "rename", share, path: full, name: choice.trim() });
    if (r && r.msg) toast(r.msg);
    go(path);
  }
  async function upload(files) {
    for (const [n, f] of [...files].entries()) {
      $n("#nas-msg").textContent = "Laster opp " + (n + 1) + "/" + files.length + ": " + f.name + " …";
      try {
        const r = await fetch("/api/nas/upload?share=" + encodeURIComponent(share) + "&path=" + encodeURIComponent(path) + "&name=" + encodeURIComponent(f.name),
          { method: "POST", headers: { Authorization: "Bearer " + token, "Content-Type": "application/octet-stream" }, body: f });
        const j = await r.json();
        if (!r.ok || j.ok === false) throw new Error(j.error || r.statusText);
      } catch (e) { $n("#nas-msg").textContent = "✗ " + f.name + ": " + e.message; return; }
    }
    toast(files.length > 1 ? files.length + " filer lastet opp" : files[0].name + " er lastet opp");
    go(path);
  }
  $n("#nas-share").onchange = () => { share = $n("#nas-share").value; go(""); };
  $n("#nas-up").onclick = () => go(path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : "");
  $n("#nas-new").onclick = async () => {
    const name = prompt("Navnet på den nye mappa:"); if (!name || !name.trim()) return;
    const r = await act({ a: "nas", do: "mkdir", share, path, name: name.trim() }); if (r && r.msg) toast(r.msg); go(path);
  };
  $n("#nas-file").onchange = () => { const fs = $n("#nas-file").files; if (fs && fs.length) upload(fs); $n("#nas-file").value = ""; };
  $n("#nas-login-go").onclick = async () => {
    const r = await act({ a: "nas", do: "login", share, user: $n("#nas-user").value.trim(), password: $n("#nas-pw").value });
    $n("#nas-pw").value = ""; if (r && r.msg) toast(r.msg); go("");
  };
  $n("#nas-here").onclick = async () => {
    const where = share + (path ? "/" + path : "");
    if (!(await confirmDlg("Bruke «" + where + "» for Kontrollsenter?\nOppdateringer, installasjonsfiler, chat og familie legges her. Nå: " + curLoc))) return;
    const r = await act({ a: "nas", do: "use_here", share, path });
    if (r && r.msg) toast(r.msg);
    shares();
  };
  $n("#nas-loc").onclick = async () => {
    const v = prompt("Ny NAS-sti (f.eks. //nas.local/Felles/Programmer/kontrollpanel, lokal mappe, eller tom for standard):", curLoc);
    if (v === null) return;
    const r = await act({ a: "nas", do: "set_location", location: v.trim() });
    if (r && r.msg) toast(r.msg);
    share = ""; path = ""; shares();
  };
  // hentes første gang kortet vises
  new IntersectionObserver((es) => { if (!loaded && es.some((e) => e.isIntersecting)) { loaded = true; shares(); } }).observe(card);

  // NAS-styring (Debian 12) på eget kort
  const ctlCard = document.createElement("div");
  ctlCard.className = "card full-only"; ctlCard.id = "c-nas-ctl";
  ctlCard.innerHTML = '<div class="row between"><h2>NAS-styring (Debian 12)</h2><button class="soft small" id="nctl-ref">↻</button></div>'
    + '<p class="dim small" id="nctl-st">Trykk ↻ for å hente Debian 12-status</p>'
    + '<div class="row wrap" role="tablist" aria-label="NAS-styring">'
    + '<button class="soft small" id="nctl-tab-status" role="tab" aria-selected="true">Oversikt</button>'
    + '<button class="soft small" id="nctl-tab-torrents" role="tab" aria-selected="false">Torrentfiler</button></div>'
    + '<div id="nctl-body" role="tabpanel"></div><div id="nctl-torrents" role="tabpanel" hidden></div>';
  host.appendChild(ctlCard);
  const $c = (s) => ctlCard.querySelector(s);
  let ctlLoaded = false;
  let ctlTab = "status";

  function selectCtlTab(name) {
    ctlTab = name;
    $c("#nctl-body").hidden = name !== "status";
    $c("#nctl-torrents").hidden = name !== "torrents";
    $c("#nctl-tab-status").setAttribute("aria-selected", name === "status");
    $c("#nctl-tab-torrents").setAttribute("aria-selected", name === "torrents");
    $c("#nctl-tab-status").classList.toggle("on", name === "status");
    $c("#nctl-tab-torrents").classList.toggle("on", name === "torrents");
    if (name === "torrents") loadTorrents();
    else if (ctlLoaded) loadCtl();
  }

  async function loadTorrents() {
    const box = $c("#nctl-torrents");
    box.innerHTML = '<p class="dim small">Henter torrentlisten fra NAS-en …</p>';
    let data;
    try { data = await api("/api/nas/torrents"); }
    catch (e) { box.innerHTML = '<p class="dim small">✗ ' + esc2(e.message) + '</p><button class="soft small" id="tor-ref">Prøv igjen</button>'; box.querySelector("#tor-ref").onclick = loadTorrents; return; }
    const status = ["Stoppet", "Venter på kontroll", "Kontrollerer", "Venter på nedlasting", "Laster ned", "Venter på deling", "Deler"];
    const rows = (data.torrents || []).map((t) => {
      const pct = Math.max(0, Math.min(100, Math.round((t.percentDone || 0) * 100)));
      const active = [1, 2, 3, 4, 5, 6].includes(t.status);
      return '<div class="card"><div class="row between"><b>' + esc2(t.name) + '</b><span class="small">' + pct + '%</span></div>'
        + '<div class="dim small">' + esc2(status[t.status] || "Ukjent status") + ' · ' + human(t.totalSize || 0)
        + ' · ↓ ' + human(t.rateDownload || 0) + '/s · ↑ ' + human(t.rateUpload || 0) + '/s'
        + (t.errorString ? ' · ⚠ ' + esc2(t.errorString) : '') + '</div><div class="row wrap">'
        + '<button class="soft small" data-tor="' + t.id + '" data-tact="' + (active ? "stop" : "start") + '">' + (active ? "⏸ Sett på pause" : "▶ Start") + '</button>'
        + '<button class="soft small" data-tor="' + t.id + '" data-tact="remove">Fjern fra listen</button></div></div>';
    }).join("");
    const dests = data.destinations || [];
    box.innerHTML = '<div class="row wrap"><label class="small" for="tor-dir">Nedlastingssted for nye torrenter</label>'
      + '<select id="tor-dir" aria-label="Velg nedlastingsmappe">' + dests.map((d) => '<option' + (d === data.download_dir ? ' selected' : '') + '>' + esc2(d) + '</option>').join("") + '</select>'
      + '<button class="soft small" id="tor-dir-save">Bruk valgt mappe</button></div>'
      + '<div class="row wrap"><input id="tor-dir-custom" placeholder="Eller skriv mappebane på NAS-en, f.eks. /srv/disk/Nedlastinger" aria-label="Egendefinert nedlastingsmappe">'
      + '<button class="soft small" id="tor-dir-custom-save">Bruk mappebane</button></div>'
      + '<div class="dim small">Nåværende mappe: ' + esc2(data.download_dir || "ukjent") + ' · valget gjelder nye torrenter.</div>'
      + '<div class="row wrap"><input id="tor-uri" placeholder="Magnetlenke eller torrent-URL" aria-label="Magnetlenke eller torrent-URL">'
      + '<button class="primary small" id="tor-add">＋ Legg til</button><button class="soft small" id="tor-ref">↻ Oppdater</button></div>'
      + '<p class="dim small">' + (rows ? (data.torrents.length + ' torrent(er)') : 'Ingen torrentfiler')
      + ' · Fjerning fra listen beholder nedlastede filer på NAS-en.</p>' + rows;
    box.querySelector("#tor-ref").onclick = loadTorrents;
    box.querySelector("#tor-dir-save").onclick = () => saveTorrentDir(box.querySelector("#tor-dir").value);
    box.querySelector("#tor-dir-custom-save").onclick = () => saveTorrentDir(box.querySelector("#tor-dir-custom").value.trim());
    async function saveTorrentDir(path) {
      if (!path) return;
      const r = await act({ a: "nas", do: "torrent_action", action: "set_dir", value: path });
      if (r && r.msg) toast(r.msg);
      loadTorrents();
    }
    box.querySelector("#tor-add").onclick = async () => {
      const uri = box.querySelector("#tor-uri").value.trim(); if (!uri) return;
      const btn = box.querySelector("#tor-add"); btn.disabled = true;
      try { const r = await act({ a: "nas", do: "torrent_action", action: "add", value: uri }); if (r && r.msg) toast(r.msg); loadTorrents(); }
      catch (e) { toast("Kunne ikke legge til torrent: " + e.message); btn.disabled = false; }
    };
    box.querySelectorAll("[data-tor]").forEach((b) => b.onclick = async () => {
      const action = b.dataset.tact;
      if (action === "remove" && !(await confirmDlg("Fjerne torrenten fra listen? De nedlastede filene blir liggende på NAS-en."))) return;
      b.disabled = true;
      try { const r = await act({ a: "nas", do: "torrent_action", action, value: b.dataset.tor }); if (r && r.msg) toast(r.msg); loadTorrents(); }
      catch (e) { toast("Torrent-handlingen feilet: " + e.message); b.disabled = false; }
    });
  }

  async function loadCtl() {
    $c("#nctl-st").textContent = "Henter status fra NAS-en …";
    let d;
    try { d = await api("/api/nas/ctl"); }
    catch (e) {
      $c("#nctl-st").textContent = "✗ " + e.message;
      $c("#nctl-body").innerHTML = '<div class="row wrap"><button class="soft small" id="nctl-wol">⏻ Vekk NAS (WoL)</button></div>';
      const wb = $c("#nctl-wol");
      if (wb) wb.onclick = async () => { const r = await act({ a: "nas", do: "ctl_wake" }); if (r && r.msg) toast(r.msg); };
      return;
    }
    if (!d.setup) {
      $c("#nctl-st").textContent = "Koble til NAS-en med SSH under NAS-disken › Styring på PC-en først.";
      $c("#nctl-body").innerHTML = "";
      return;
    }
    if (ctlTab === "torrents") { loadTorrents(); return; }
    const mem = d.mem && d.mem.total ? human(d.mem.used) + " / " + human(d.mem.total) : "?";
    const load = (d.load || []).map((x) => x.toFixed(2)).join(", ") || "?";
    $c("#nctl-st").textContent = "● " + esc2(d.hostname || d.host) + " · " + esc2(d.os || "Debian 12")
      + (d.uptime ? " · " + esc2(d.uptime) : "");
    const mHtml = (d.mounts || []).slice(0, 6).map((m) =>
      '<div class="row between"><span class="small">' + esc2(m.mount) + ' <small class="dim">(' + esc2(m.fs) + ')</small></span>'
      + '<span class="small num">' + human(m.used) + " / " + human(m.size) + " (" + esc2(m.pct) + ")</span></div>").join("");
    const dHtml = (d.disks || []).map((x) =>
      '<div class="dim small">💽 ' + esc2(x.dev) + " " + human(x.size) + (x.smart ? " · SMART " + esc2(x.smart) : "")
      + (x.temp !== null && x.temp !== undefined ? " · " + x.temp + " °C" : "") + "</div>").join("");
    const sHtml = (d.services || []).map((s) =>
      '<div class="row between"><span class="small">' + (s.active ? "● " : "○ ") + esc2(s.name) + '</span>'
      + '<button class="soft small" data-svc="' + esc2(s.name) + '" data-act="' + (s.active ? "restart" : "start") + '">'
      + (s.active ? "Restart" : "Start") + "</button></div>").join("");
    const u = d.updates || {};
    $c("#nctl-body").innerHTML =
      '<div class="dim small">Last: ' + esc2(load) + (d.cpu_temp != null ? " · " + d.cpu_temp + " °C" : "")
      + " · RAM: " + mem + "</div>"
      + mHtml + dHtml
      + (sHtml ? '<div class="label">Tjenester</div>' + sHtml : "")
      + '<div class="label">Oppdateringer & strøm (' + (u.count || 0) + ' venter' + (u.reboot ? ', omstart kreves' : '') + ')</div>'
      + '<div class="row wrap">'
      + '<button class="soft small" id="nctl-chk">Sjekk apt</button>'
      + '<button class="soft small" id="nctl-upg">Oppdater Debian</button>'
      + '<button class="soft small" id="nctl-reb">Start på nytt</button>'
      + '<button class="danger small" id="nctl-off">Slå av</button>'
      + '</div>';
    $c("#nctl-body").querySelectorAll("[data-svc]").forEach((b) => {
      b.onclick = async () => {
        const r = await act({ a: "nas", do: "ctl_service", name: b.dataset.svc, action: b.dataset.act });
        if (r && r.msg) toast(r.msg); loadCtl();
      };
    });
    $c("#nctl-chk").onclick = async () => { const r = await act({ a: "nas", do: "ctl_apt_check" }); if (r && r.msg) toast(r.msg); loadCtl(); };
    $c("#nctl-upg").onclick = async () => {
      if (!(await confirmDlg("Installere Debian-oppdateringer på NAS-en?"))) return;
      const r = await act({ a: "nas", do: "ctl_apt_upgrade" }); if (r && r.msg) toast(r.msg); loadCtl();
    };
    $c("#nctl-reb").onclick = async () => {
      if (!(await confirmDlg("Starte NAS-en på nytt?"))) return;
      const r = await act({ a: "nas", do: "ctl_power", what: "reboot" }); if (r && r.msg) toast(r.msg);
    };
    $c("#nctl-off").onclick = async () => {
      if (!(await confirmDlg("Slå av NAS-en helt?"))) return;
      const r = await act({ a: "nas", do: "ctl_power", what: "poweroff" }); if (r && r.msg) toast(r.msg);
    };
  }
  $c("#nctl-ref").onclick = loadCtl;
  $c("#nctl-tab-status").onclick = () => selectCtlTab("status");
  $c("#nctl-tab-torrents").onclick = () => selectCtlTab("torrents");
  new IntersectionObserver((es) => { if (!ctlLoaded && es.some((e) => e.isIntersecting)) { ctlLoaded = true; loadCtl(); } }).observe(ctlCard);
})();

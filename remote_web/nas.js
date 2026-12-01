// NAS-disken i appen: bla i NAS-en gjennom PC-en (virker også borte via Tailscale), last ned, last opp, ordne.
(() => {
  const esc2 = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const human = (n) => { const u = ["B", "kB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; };
  const card = document.createElement("div");
  card.className = "card"; card.id = "c-nas";
  card.innerHTML = '<h2>NAS-disken</h2><p class="dim small" id="nas-where">Trykk for å se NAS-en</p>'
    + '<div class="toolbar"><select id="nas-share"></select><button class="soft small" id="nas-up" aria-label="Opp">⬆️</button>'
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
    + '<div class="toolbar"><button class="primary small" id="nctl-term">🖥 SSH-terminal</button>'
    + '<button class="soft small" id="nctl-term-set" aria-label="Brukernavn og passord">⚙️</button></div>'
    + '<p class="dim small" id="nctl-st">Trykk ↻ for å hente Debian 12-status</p>'
    + '<div class="chips" role="tablist" aria-label="NAS-styring">'
    + '<button class="soft small" id="nctl-tab-status" role="tab" aria-selected="true">Oversikt</button>'
    + '<button class="soft small" id="nctl-tab-stats" role="tab" aria-selected="false">Målinger</button>'
    + '<button class="soft small" id="nctl-tab-torrents" role="tab" aria-selected="false">Torrent</button></div>'
    + '<div id="nctl-body" role="tabpanel"></div><div id="nctl-stats" role="tabpanel" class="nasstat" hidden></div>'
    + '<div id="nctl-torrents" role="tabpanel" hidden></div>';
  host.appendChild(ctlCard);
  const $c = (s) => ctlCard.querySelector(s);
  let ctlLoaded = false;
  let ctlTab = "status";

  function selectCtlTab(name) {
    ctlTab = name;
    $c("#nctl-body").hidden = name !== "status";
    $c("#nctl-torrents").hidden = name !== "torrents";
    $c("#nctl-stats").hidden = name !== "stats";
    $c("#nctl-tab-stats").setAttribute("aria-selected", name === "stats");
    $c("#nctl-tab-stats").classList.toggle("on", name === "stats");
    if (window.nasStatsWatch) nasStatsWatch($c("#nctl-stats"), name === "stats", false);
    $c("#nctl-tab-status").setAttribute("aria-selected", name === "status");
    $c("#nctl-tab-torrents").setAttribute("aria-selected", name === "torrents");
    $c("#nctl-tab-status").classList.toggle("on", name === "status");
    $c("#nctl-tab-torrents").classList.toggle("on", name === "torrents");
    torAuto(name === "torrents");
    if (name === "torrents") loadTorrents();
    else if (ctlLoaded) loadCtl();
  }

  // ---- Torrent (Transmission på NAS-en) ----
  const torState = { filter: "alle", timer: 0, busy: false, menu: false };
  const torEta = (s) => s == null || s < 0 ? "" : s < 90 ? s + " s" : s < 5400 ? Math.round(s / 60) + " min"
    : s < 172800 ? Math.floor(s / 3600) + " t " + Math.round(s % 3600 / 60) + " min" : Math.round(s / 86400) + " døgn";
  const torShort = (p) => { const a = String(p || "").split("/").filter(Boolean); return (a[0] === "srv" && /^dev-disk/.test(a[1] || "") ? a.slice(2) : a).join("/") || p; };
  const torMatch = (t, f) => f === "aktive" ? (!t.done && t.status > 0) || t.rateDownload > 0 : f === "ferdige" ? t.done
    : f === "pause" ? t.status === 0 : f === "feil" ? !!(t.error || t.hint) : true;
  async function torDo(body, quiet) {
    const r = await act(Object.assign({ a: "nas", do: "torrent" }, body), true);
    if (r && !quiet) toast(r.ok ? r.msg : "Feil: " + (r.msg || "ukjent"));
    loadTorrents(true);
    return r;
  }
  function torAuto(on) {
    clearInterval(torState.timer); torState.timer = 0;
    if (on) torState.timer = setInterval(() => {
      if (document.hidden || ctlTab !== "torrents" || torState.menu || $c("#nctl-torrents").hidden) return;
      loadTorrents(true);
    }, 5000);
  }
  async function loadTorrents(quiet) {
    const box = $c("#nctl-torrents");
    if (torState.busy) return;
    torState.busy = true;
    if (!quiet) box.innerHTML = '<p class="dim small">Henter torrentlisten fra NAS-en …</p>';
    let data;
    try { data = await api("/api/nas/torrents", undefined, 45000); }
    catch (e) {
      torState.busy = false;
      box.innerHTML = '<p class="dim small">✗ ' + esc2(e.message) + '</p><button class="soft small" id="tor-ref">Prøv igjen</button>'
        + (/passord/i.test(e.message) ? ' <button class="soft small" id="tor-fix">Koble til på nytt</button>' : "");
      box.querySelector("#tor-ref").onclick = () => loadTorrents();
      const fx = box.querySelector("#tor-fix"); if (fx) fx.onclick = () => torDo({ op: "setup" });
      return;
    }
    torState.busy = false;
    if (data && data.off) { box.innerHTML = '<p class="dim small">Torrent er av («Bare deling» under NAS-funksjoner › Valg). Slå på «Behold torrent» der for å bruke den.</p>'; return; }
    if (torState.menu) return;                                  // ikke tegn på nytt mens en meny er åpen
    const st = data.stats || {}, ses = data.session || {}, dests = data.destinations || [];
    const list = (data.torrents || []).slice().sort((a, b) => (a.done - b.done) || (a.queuePosition - b.queuePosition));
    const shown = list.filter((t) => torMatch(t, torState.filter));
    const rows = shown.map((t) => {
      const pct = Math.max(0, Math.min(1, t.percentDone || 0)), size = t.sizeWhenDone || t.totalSize || 0;
      const bits = [esc2(t.state || ""), human(size - (t.leftUntilDone || 0)) + " av " + human(size)];
      if (t.rateDownload) bits.push("↓ " + human(t.rateDownload) + "/s");
      if (t.rateUpload) bits.push("↑ " + human(t.rateUpload) + "/s");
      if (!t.done && torEta(t.eta)) bits.push("ferdig om " + torEta(t.eta));
      bits.push("delt " + Math.max(0, t.uploadRatio || 0).toFixed(2) + "×");
      bits.push((t.peersConnected || 0) + " tilkoblet" + (t.seeds >= 0 ? " · " + t.seeds + " kilder" : ""));
      const warn = t.error ? t.errorString : t.hint;
      return '<div class="card tor-it"><div class="row between"><b class="tor-name">' + esc2(t.name) + '</b><span class="small num">'
        + (pct >= 1 ? "✓ 100 %" : (pct * 100).toFixed(1) + " %") + '</span></div>'
        + '<div class="tor-bar"><i style="width:' + (pct * 100).toFixed(1) + '%"' + (t.done ? ' class="ok"' : "") + '></i></div>'
        + '<div class="dim small">' + bits.join(" · ") + '</div>'
        + (warn ? '<div class="small tor-warn">⚠ ' + esc2(warn) + '</div>' : "")
        + '<div class="toolbar"><button class="soft small" data-t="' + t.id + '" data-op="' + (t.status === 0 ? "start" : "stop") + '">'
        + (t.status === 0 ? "▶ Start" : "⏸ Pause") + '</button>'
        + (t.nas ? '<button class="soft small" data-open="' + esc2(JSON.stringify(t.nas)) + '">📁 Åpne mappa</button>' : "")
        + '<select class="tor-more" data-t="' + t.id + '" aria-label="Flere valg"><option value="">Mer …</option>'
        + '<option value="start-now">⏩ Start nå (forbi køen)</option><option value="verify">🔍 Kontroller filene</option>'
        + '<option value="reannounce">📡 Spør trackerne på nytt</option><option value="queue-top">⤒ Først i køen</option>'
        + '<option value="queue-bottom">⤓ Sist i køen</option><option value="files">🗂 Velg filer …</option>'
        + '<option value="move">➜ Flytt til mappe …</option><option value="remove">✕ Fjern fra listen</option>'
        + '<option value="remove-data">🗑 Fjern og slett filene</option></select></div></div>';
    }).join("");
    const opt = (v, txt) => '<option value="' + v + '"' + (torState.filter === v ? " selected" : "") + ">" + txt + "</option>";
    box.innerHTML = '<div class="dim small">↓ ' + human(st.down || 0) + '/s · ↑ ' + human(st.up || 0) + '/s · ' + (st.active || 0)
      + ' aktive · ' + (st.paused || 0) + ' på pause' + (data.free != null ? ' · ' + human(data.free) + ' ledig' : "") + '</div>'
      + '<div class="toolbar"><button class="soft small" id="tor-all-start">▶ Start alle</button>'
      + '<button class="soft small" id="tor-all-stop">⏸ Pause alle</button>'
      + '<button class="soft small' + (ses["alt-speed-enabled"] ? " on" : "") + '" id="tor-turtle">🐢 Skilpaddefart' + (ses["alt-speed-enabled"] ? " (på)" : "") + '</button>'
      + '<button class="soft small" id="tor-ref">↻</button></div>'
      + '<div class="toolbar"><input id="tor-uri" placeholder="Magnetlenke eller https-lenke til .torrent" aria-label="Magnetlenke">'
      + '<button class="primary small" id="tor-add">＋ Legg til</button>'
      + '<label class="soft small btn-like">📄 .torrent-fil<input type="file" id="tor-file" accept=".torrent,application/x-bittorrent" multiple hidden></label></div>'
      + '<div class="toolbar"><select id="tor-dest" aria-label="Lagres i"><option value="">Lagres i standardmappa</option>'
      + dests.map((d, i) => '<option value="' + i + '">' + esc2(torShort(d)) + "</option>").join("") + '</select>'
      + '<label class="small"><input type="checkbox" id="tor-paused"> Start på pause</label></div>'
      + '<div class="toolbar"><select id="tor-filter" aria-label="Vis">' + opt("alle", "Alle") + opt("aktive", "Aktive") + opt("ferdige", "Ferdige")
      + opt("pause", "På pause") + opt("feil", "Feil") + '</select><span class="dim small">' + shown.length + " av " + list.length + '</span></div>'
      + (rows || '<p class="dim small">' + (list.length ? "Ingen i dette utvalget" : "Ingen torrenter ennå") + "</p>")
      + '<details id="tor-set"><summary class="small">⚙️ Fart, deling og nettsiden</summary>'
      + '<div class="tor-grid">'
      + '<label class="small">Maks nedlasting (kB/s, 0 = fri)<input type="number" min="0" id="ts-down" value="' + (ses["speed-limit-down-enabled"] ? ses["speed-limit-down"] : 0) + '"></label>'
      + '<label class="small">Maks opplasting (kB/s, 0 = fri)<input type="number" min="0" id="ts-up" value="' + (ses["speed-limit-up-enabled"] ? ses["speed-limit-up"] : 0) + '"></label>'
      + '<label class="small">🐢 ned (kB/s)<input type="number" min="1" id="ts-tdown" value="' + (ses["alt-speed-down"] || 50) + '"></label>'
      + '<label class="small">🐢 opp (kB/s)<input type="number" min="1" id="ts-tup" value="' + (ses["alt-speed-up"] || 50) + '"></label>'
      + '<label class="small">Slutt å dele ved forhold (0 = aldri)<input type="number" min="0" step="0.5" id="ts-ratio" value="' + (ses.seedRatioLimited ? ses.seedRatioLimit : 0) + '"></label>'
      + '<label class="small">Samtidige nedlastinger (0 = alle)<input type="number" min="0" id="ts-queue" value="' + (ses["download-queue-enabled"] ? ses["download-queue-size"] : 0) + '"></label>'
      + '<label class="small">Standardmappe<select id="ts-dir">' + dests.map((d, i) => '<option value="' + i + '"' + (d === ses["download-dir"] ? " selected" : "") + ">" + esc2(torShort(d)) + "</option>").join("") + "</select></label>"
      + '</div><div class="row wrap"><button class="primary small" id="ts-save">Lagre</button>'
      + '<button class="soft small" id="ts-web">Vis nettside og passord</button></div><div class="small" id="ts-webinfo"></div></details>';
    const q = (s) => box.querySelector(s);
    q("#tor-ref").onclick = () => loadTorrents();
    q("#tor-all-start").onclick = () => torDo({ op: "start" });
    q("#tor-all-stop").onclick = () => torDo({ op: "stop" });
    q("#tor-turtle").onclick = () => torDo({ op: "session", set: { "alt-speed-enabled": !ses["alt-speed-enabled"] } });
    q("#tor-filter").onchange = () => { torState.filter = q("#tor-filter").value; loadTorrents(true); };
    const destOf = () => { const v = q("#tor-dest").value; return v === "" ? "" : dests[+v]; };
    q("#tor-add").onclick = async () => {
      const uri = q("#tor-uri").value.trim(); if (!uri) return;
      await torDo({ op: "add", uri, dir: destOf(), paused: q("#tor-paused").checked });
    };
    q("#tor-file").onchange = async () => {
      const files = [...q("#tor-file").files], dir = destOf(), paused = q("#tor-paused").checked;
      for (const f of files) {
        try {
          const r = await fetch("/api/nas/torrentfile?dir=" + encodeURIComponent(dir) + "&paused=" + (paused ? 1 : 0),
            { method: "POST", headers: { Authorization: "Bearer " + token, "Content-Type": "application/x-bittorrent" }, body: f });
          const j = await r.json(); toast(j.ok === false || !r.ok ? "✗ " + f.name + ": " + (j.error || r.statusText) : j.msg);
        } catch (e) { toast("✗ " + f.name + ": " + e.message); }
      }
      loadTorrents(true);
    };
    const det = q("#tor-set");
    det.ontoggle = () => { torState.menu = det.open; };
    q("#ts-save").onclick = () => {
      const n = (id) => Math.max(0, +q(id).value || 0), down = n("#ts-down"), up = n("#ts-up"), ratio = n("#ts-ratio"), qs = n("#ts-queue");
      const set = { "speed-limit-down-enabled": down > 0, "speed-limit-up-enabled": up > 0, "alt-speed-down": Math.max(1, n("#ts-tdown")),
        "alt-speed-up": Math.max(1, n("#ts-tup")), seedRatioLimited: ratio > 0, "download-queue-enabled": qs > 0 };
      if (down) set["speed-limit-down"] = down; if (up) set["speed-limit-up"] = up;
      if (ratio) set.seedRatioLimit = ratio; if (qs) set["download-queue-size"] = qs;
      if (dests.length) set["download-dir"] = dests[+q("#ts-dir").value];
      torState.menu = false; torDo({ op: "session", set });
    };
    q("#ts-web").onclick = async () => {
      const r = await act({ a: "nas", do: "torrent", op: "web" }, true);
      if (!r || !r.ok) return;
      const w = JSON.parse(r.msg);
      q("#ts-webinfo").innerHTML = w.known ? '<a href="' + esc2(w.url) + '" target="_blank" rel="noopener">' + esc2(w.url) + "</a><br>Bruker: <b>"
        + esc2(w.user) + "</b> · Passord: <b>" + esc2(w.password) + "</b>" : "Passordet er ukjent – trykk «Prøv igjen» etter at PC-en har koblet til.";
    };
    box.querySelectorAll("button[data-op]").forEach((b) => b.onclick = () => torDo({ op: b.dataset.op, ids: [+b.dataset.t] }));
    box.querySelectorAll("[data-open]").forEach((b) => b.onclick = () => {
      const [s, p] = JSON.parse(b.dataset.open); share = s; $n("#nas-share").value = s; go(p || "");
      card.scrollIntoView({ behavior: "smooth" });
    });
    box.querySelectorAll(".tor-more").forEach((sel) => {
      sel.onfocus = () => { torState.menu = true; };
      sel.onblur = () => { torState.menu = false; };
      sel.onchange = async () => {
        const op = sel.value, id = +sel.dataset.t, t = list.find((x) => x.id === id) || {};
        sel.value = ""; torState.menu = false;
        if (!op) return;
        if (op === "remove" || op === "remove-data") {
          if (!(await confirmDlg(op === "remove" ? "Fjerne «" + t.name + "» fra listen? Filene blir liggende."
            : "Fjerne «" + t.name + "» OG slette de nedlastede filene fra NAS-en? Det kan ikke angres."))) return;
          return torDo({ op, ids: [id] });
        }
        if (op === "move") {
          const names = dests.map((d, i) => (i + 1) + ") " + torShort(d)).join("\n");
          const v = prompt("Flytt til hvilken mappe? Skriv nummeret:\n" + names); const d = dests[(+v || 0) - 1];
          if (d) torDo({ op: "move", ids: [id], dir: d });
          return;
        }
        if (op === "files") return torFiles(id);
        torDo({ op, ids: [id] });
      };
    });
  }
  async function torFiles(id) {
    const r = await act({ a: "nas", do: "torrent", op: "files", id }, true);
    if (!r || !r.ok) return;
    const f = JSON.parse(r.msg), box = $c("#nctl-torrents");
    torState.menu = true;
    const div = document.createElement("div"); div.className = "card";
    div.innerHTML = "<b>" + esc2(f.name) + '</b><p class="dim small">Kryss av filene som skal lastes ned.</p>'
      + f.files.slice(0, 1500).map((x) => '<label class="small row"><input type="checkbox" data-i="' + x.i + '"' + (x.wanted ? " checked" : "") + "> "
        + esc2(x.name) + ' <span class="dim">(' + human(x.size) + ", " + (x.size ? Math.round(x.done / x.size * 100) : 100) + " %)</span></label>").join("")
      + '<div class="row"><button class="primary small" id="tf-save">Lagre</button><button class="soft small" id="tf-cancel">Avbryt</button></div>';
    box.prepend(div);
    div.scrollIntoView({ behavior: "smooth" });
    div.querySelector("#tf-cancel").onclick = () => { torState.menu = false; div.remove(); };
    div.querySelector("#tf-save").onclick = () => {
      const want = [], drop = [];
      div.querySelectorAll("input[data-i]").forEach((c) => { const x = f.files[+c.dataset.i]; if (c.checked && !x.wanted) want.push(x.i); if (!c.checked && x.wanted) drop.push(x.i); });
      torState.menu = false; div.remove();
      if (want.length || drop.length) torDo({ op: "files-set", id, wanted: want, unwanted: drop });
    };
  }

  async function loadCtl(fresh) {
    $c("#nctl-st").textContent = "Henter status fra NAS-en …";
    let d;
    try { d = await api("/api/nas/ctl" + (fresh === true ? "?fresh=1" : ""), undefined, 60000); }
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
        if (r && r.msg) toast(r.msg); loadCtl(true);
      };
    });
    $c("#nctl-chk").onclick = async () => { const r = await act({ a: "nas", do: "ctl_apt_check" }); if (r && r.msg) toast(r.msg); loadCtl(true); };
    $c("#nctl-upg").onclick = async () => {
      if (!(await confirmDlg("Installere Debian-oppdateringer på NAS-en?"))) return;
      const r = await act({ a: "nas", do: "ctl_apt_upgrade" }); if (r && r.msg) toast(r.msg); loadCtl(true);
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
  $c("#nctl-ref").onclick = () => loadCtl(true);
  // SSH-terminal: åpner SSH-appen på telefonen (Termius, JuiceSSH …) med brukernavnet ferdig utfylt
  let term = null;
  async function termInfo() { try { term = await api("/api/nas/terminal"); $c("#nctl-term").textContent = "🖥 SSH-terminal"; $c("#nctl-term").title = term.login; } catch (e) {} }
  termInfo();
  $c("#nctl-term").onclick = async () => {
    if (!term) await termInfo();
    if (!term) return toast("Fikk ikke hentet innstillingene fra PC-en");
    try { window.open(term.url, "_blank"); } catch (e) { location.href = term.url; }
    toast("Åpner " + term.login + " – trenger en SSH-app (f.eks. Termius eller JuiceSSH)");
  };
  $c("#nctl-term-set").onclick = async () => {
    if (!term) await termInfo();
    const u = prompt("Brukernavn@adresse for SSH-terminalen:", term ? term.login : "Waagan@192.168.1.3");
    if (u === null) return;
    const pw = prompt("Passord (lagres trygt på PC-en). La stå tomt for å beholde det gamle:", "");
    if (pw === null) return;
    const [user, host] = u.includes("@") ? u.split("@") : [u, term ? term.host : ""];
    const r = await act({ a: "nas", do: "terminal_set", user: user.trim(), host: (host || "").trim(), password: pw }, true);
    toast(r && r.ok ? r.msg : "Feil: " + ((r && r.msg) || "ukjent"));
    termInfo();
  };
  $c("#nctl-tab-status").onclick = () => selectCtlTab("status");
  $c("#nctl-tab-torrents").onclick = () => selectCtlTab("torrents");
  $c("#nctl-tab-stats").onclick = () => selectCtlTab("stats");
  window.nasOpenStats = () => { setTab("kontroll"); selectCtlTab("stats"); setTimeout(() => ctlCard.scrollIntoView({ behavior: "smooth" }), 80); };
  new IntersectionObserver((es) => { if (!ctlLoaded && es.some((e) => e.isIntersecting)) { ctlLoaded = true; loadCtl(); } }).observe(ctlCard);
  // ---- Tailscale på NAS-en (utenfor hjemmet) ----
  const tsCard = document.createElement("div");
  tsCard.className = "card full-only"; tsCard.id = "c-nas-ts";
  tsCard.innerHTML = '<div class="row between"><h2>Tailscale på NAS-en</h2><button class="soft small" id="nts-ref">↻</button></div>'
    + '<p class="dim small">NAS-en er selv med i Tailscale – nå den borte uten at noen PC hjemme står på.</p>'
    + '<div id="nts-body" class="small">Trykk ↻ for å hente status</div><div class="toolbar" id="nts-btns"></div>';
  host.appendChild(tsCard);
  const $t = (s) => tsCard.querySelector(s);
  async function tsDo(op, on) {
    $t("#nts-body").textContent = "Arbeider på NAS-en …";
    const r = await act({ a: "nas", do: "ts", op, on }, true);
    if (r && r.ok && /^https?:/.test(r.msg || "")) window.open(r.msg, "_blank");
    else if (r) toast(r.ok ? r.msg : "Feil: " + (r.msg || "ukjent"));
    setTimeout(loadTs, 1500);
  }
  async function loadTs() {
    let d;
    try { d = await api("/api/nas/ts", undefined, 45000); }
    catch (e) { $t("#nts-body").textContent = "✗ " + e.message; $t("#nts-btns").innerHTML = ""; return; }
    const b = [], L = [];
    const add = (label, fn, cls) => b.push([label, fn, cls]);
    if (!d.installed) { L.push("Tailscale er ikke installert på NAS-en – installer det fra NAS-siden på PC-en."); }
    else if (!d.running) { L.push("Tailscale på NAS-en er ikke logget inn."); add("Logg inn NAS-en", () => tsDo("login"), "primary"); }
    else {
      const ip4 = (d.ips || []).find((x) => !x.includes(":")) || "";
      L.push("● Med i Tailscale som <b>" + esc2(d.dns || d.host) + "</b> (" + esc2(ip4) + ")");
      L.push("✓ PC-ene finner NAS-en gjennom Tailscale når de er borte.");
      if (d.approved) L.push("✓ Deler hjemmenettet (" + esc2(d.subnet) + ").");
      else if (d.sharing) L.push("⏳ Tilbyr hjemmenettet (" + esc2(d.subnet) + "), men ruten må godkjennes i Tailscale: finn «nas» › Edit route settings.");
      if (d.exit) L.push(d.exit_ok ? "✓ Kan brukes som utgang: velg «nas» som exit node i Tailscale-appen." : "⏳ Utgang venter på godkjenning i Tailscale.");
      if (d.key_expiry) L.push("🔑 Innloggingen utløper " + esc2(String(d.key_expiry).slice(0, 10)) + " – slå av «Key expiry» for «nas».");
      if ((d.addresses || [])[0]) L.push('Adresse: <span class="num">smb://' + esc2(d.addresses[0]) + "/Felles</span>");
      add(d.sharing ? "Slutt å dele hjemmenettet" : "Del hjemmenettet", () => tsDo("share", !d.sharing), d.sharing ? "" : "primary");
      add(d.exit ? "Slutt å være utgang" : "Bruk hjemmet som utgang (VPN)", () => tsDo("exit", !d.exit));
      if ((d.sharing && !d.approved) || (d.exit && !d.exit_ok) || d.key_expiry) add("Godkjenn i Tailscale", () => window.open(d.admin, "_blank"));
    }
    $t("#nts-body").innerHTML = L.join("<br>");
    $t("#nts-btns").innerHTML = "";
    b.forEach(([label, fn, cls]) => { const x = document.createElement("button"); x.className = (cls || "soft") + " small"; x.textContent = label; x.onclick = fn; $t("#nts-btns").appendChild(x); });
  }
  $t("#nts-ref").onclick = loadTs;
  new IntersectionObserver((es, ob) => { if (es.some((e) => e.isIntersecting)) { ob.disconnect(); loadTs(); } }).observe(tsCard);
})();

// NAS-funksjoner i mobilappen: søk, papirkurv, last ned fra lenke, delelenker, plass og diskhelse, TV/DLNA,
// torrent-automatikk, leggetid, vekk PC, endringslogg og sikkerhetskopi av PC-mapper.
(() => {
  const host = document.querySelector("#kontroll .grid") || document.querySelector("#kontroll");
  if (!host) return;
  const esc3 = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const hum = (n) => { const u = ["B", "kB", "MB", "GB", "TB"]; let i = 0; n = n || 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; };
  const ago = (t) => { if (!t) return "aldri"; const d = Date.now() / 1000 - t; return d < 90 ? "nå nettopp" : d < 5400 ? Math.round(d / 60) + " min siden" : d < 129600 ? Math.round(d / 3600) + " t siden" : new Date(t * 1000).toLocaleString("nb-NO", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }); };
  const tabs = [["film", "🎬 Film"], ["bilder", "📷 Bilder"], ["sky", "☁️ Sky"], ["finn", "🔎 Søk"], ["kurv", "🗑 Papirkurv"], ["hent", "⬇️ Last ned"], ["del", "🔗 Lenker"], ["plass", "📊 Plass"],
    ["valg", "⚙️ Valg"], ["vekk", "⏻ Vekk PC"], ["logg", "📜 Logg"], ["kopi", "💾 Sikkerhetskopi"]];
  const card = document.createElement("div");
  card.className = "card full-only"; card.id = "c-nas-funk";
  card.innerHTML = '<h2>NAS-funksjoner</h2><div class="chips" role="tablist">' + tabs.map(([k, n]) =>
    `<button class="soft small" data-nf="${k}" role="tab">${n}</button>`).join("") + '</div><div id="nf-body" class="small">Velg over</div>';
  host.appendChild(card);
  const $f = (s) => card.querySelector(s);
  const body = () => $f("#nf-body");
  const get = (w, extra) => api("/api/nas/funk?w=" + w + (extra || ""), undefined, 60000);
  async function doF(op, args, quiet) {
    const body = Object.assign({ a: "nas", do: "funk", op }, args || {});
    let r;
    if (op === "set") {                       // NAS-en starter/stopper tjenester – kan ta et minutt
      toast("Lagrer på NAS-en …");
      try { r = await api("/api/action", body, 300000); } catch (e) { r = { ok: false, msg: e.message }; }
    } else r = await act(body, true);
    if (r && !quiet) toast(r.ok ? r.msg : "Feil: " + (r.msg || "ukjent"));
    return r;
  }
  let cur = "";
  async function show(k) {
    cur = k;
    card.querySelectorAll("[data-nf]").forEach((b) => b.classList.toggle("on", b.dataset.nf === k));
    body().innerHTML = '<p class="dim">Henter …</p>';
    try { await views[k](); } catch (e) { body().innerHTML = '<p class="dim">✗ ' + esc3(e.message) + "</p>"; }
  }
  async function playMedia(fil, title, fromStart) {
    const r = await act({ a: "nas", do: "media_url", fil, fortsett: !fromStart }, true);
    if (!r || !r.ok) return toast("Feil: " + ((r && r.msg) || "ukjent"));
    const j = JSON.parse(r.msg);
    if (window.KS && KS.playVideo) KS.playVideo(j.url, (j.pos || 0) * 1000, title || "");
    else window.open(j.url, "_blank");
    toast("Åpner " + (title || "videoen") + (j.pos ? " fra " + Math.floor(j.pos / 60) + " min" : ""));
  }
  let skyAcct = "", skyPath = "";
  const views = {
    async sky(acct, path) {
      if (typeof acct === "string") { skyAcct = acct; skyPath = path || ""; }
      const q = skyAcct ? "?acct=" + encodeURIComponent(skyAcct) + "&path=" + encodeURIComponent(skyPath) : "";
      const r = await api("/api/sky/list" + q, undefined, 120000);
      const acs = r.accounts || [];
      if (!skyAcct && acs.length) return views.sky(acs[0].name, "");
      const furl = (p) => `${location.origin}/api/sky/file?acct=${encodeURIComponent(skyAcct)}&path=${encodeURIComponent(p)}&k=${encodeURIComponent(token)}`;
      const items = r.items || [];
      body().innerHTML = (acs.length ? `<div class="toolbar"><select id="nf-acct">${acs.map((a) => `<option value="${esc3(a.name)}"${a.name === skyAcct ? " selected" : ""}>${esc3(a.label)} (${esc3(a.name)})</option>`).join("")}</select>` +
          (skyPath ? '<button class="soft small" id="nf-skyup">‹ Opp</button>' : "") + '<button class="soft small" id="nf-tk">📷 Google Foto</button>' + `</div><p class="dim">☁️ ${esc3(skyPath || "/")}</p>` +
          (skyPath ? `<button class="soft small" data-sn="${esc3(skyPath)}" data-dir="1">→ Hele mappa til NAS</button>` : "") +
          items.map((it, i) => `<div class="row between"><span>${it.dir ? `<a href="#" data-open="${i}">📁 ${esc3(it.name)}</a>` : "📄 " + esc3(it.name) + ` <small class="dim">${hum(it.size)}</small>`}</span><span class="acts">` +
            (it.dir ? "" : `<button class="soft small" data-ph="${i}">⬇ Telefon</button>`) + `<button class="soft small" data-sn="${esc3((skyPath ? skyPath + "/" : "") + it.name)}"${it.dir ? ' data-dir="1"' : ""}>→ NAS</button></span></div>`).join("")
        : '<p class="dim">Ingen skykontoer ennå. Koble til Dropbox, Google Drive eller OneDrive på PC-en: NAS-disken › Skylagring.</p>') +
        ((r.jobs || []).length ? '<p class="dim">Pågår / ferdig:</p>' + r.jobs.slice(0, 5).map((j) => `<div class="small">${j.ferdig ? (j.ok ? "✓" : "✗") : "⏳ " + (j.pct || 0) + " %"} ${esc3(j.navn)} · ${esc3(j.msg)}${j.ferdig ? "" : ` <button class="soft small" data-stop="${esc3(j.id)}">Stopp</button>`}</div>`).join("") : "");
      const sel = $f("#nf-acct"); if (sel) sel.onchange = () => views.sky(sel.value, "");
      const tk = $f("#nf-tk"); if (tk) tk.onclick = async () => {
        if (!(await confirmDlg("Bildene i Google Foto må eksporteres med Google Takeout først (velg Google Foto og «Legg til i Drive»). Er eksporten ferdig? Trykk OK for å hente den til NAS-en – Avbryt åpner Google Takeout."))) { window.open("https://takeout.google.com/settings/takeout/custom/photos", "_blank"); return; }
        const x = await act({ a: "nas", do: "sky_takeout", acct: skyAcct }, true); toast(x && x.ok ? x.msg : "Feil: " + ((x && x.msg) || "")); setTimeout(() => cur === "sky" && views.sky(skyAcct, skyPath), 3000);
      };
      card.querySelectorAll("[data-stop]").forEach((b) => b.onclick = async () => { await act({ a: "nas", do: "sky_stopp", id: b.dataset.stop }, true); views.sky(skyAcct, skyPath); });
      if ((r.jobs || []).some((j) => !j.ferdig)) setTimeout(() => cur === "sky" && views.sky(skyAcct, skyPath), 3000);
      const up = $f("#nf-skyup"); if (up) up.onclick = () => views.sky(skyAcct, skyPath.split("/").slice(0, -1).join("/"));
      card.querySelectorAll("[data-open]").forEach((a) => a.onclick = (e) => { e.preventDefault(); views.sky(skyAcct, (skyPath ? skyPath + "/" : "") + items[+a.dataset.open].name); });
      card.querySelectorAll("[data-ph]").forEach((b) => b.onclick = () => {
        const it = items[+b.dataset.ph], p = (skyPath ? skyPath + "/" : "") + it.name;
        if (window.KS && KS.download) { KS.download(furl(p), it.name); toast("Lastes ned til telefonen: " + it.name); } else window.open(furl(p), "_blank");
      });
      card.querySelectorAll("[data-sn]").forEach((b) => b.onclick = async () => {
        const x = await act({ a: "nas", do: "sky_dl", acct: skyAcct, path: b.dataset.sn, dir: !!b.dataset.dir, nas: true }, true);
        toast(x && x.ok ? x.msg : "Feil: " + ((x && x.msg) || "")); setTimeout(() => cur === "sky" && views.sky(skyAcct, skyPath), 4000);
      });
    },
    async bilder(sti) {
      sti = typeof sti === "string" ? sti : "Bilder/Familie";
      let ctl = "";
      if (window.KS && KS.photoBackup) {
        let st = {}; try { st = JSON.parse(KS.photoStatus()); } catch (e) {}
        ctl = `<div class="card"><b>📤 Bildebackup fra denne telefonen</b><p class="small">${st.on ? "● På – nye bilder og videoer sendes til Felles/Bilder/Familie/År/Måned på wifi (hver time)" : "○ Av"}${st.count ? " · " + st.count + " sendt" : ""}${st.msg ? " · " + esc3(st.msg) : ""}</p>` +
          (st.on ? '<button class="soft small" data-fb="av">Slå av</button>' : '<button class="primary small" data-fb="nye">Slå på (nye bilder)</button><button class="soft small" data-fb="alle">Slå på og send alle</button>') + "</div>";
      }
      let r; try { r = await api("/api/nas/list?share=Felles&path=" + encodeURIComponent(sti), undefined, 60000); }
      catch (e) { r = { items: [] }; }
      const items = r.items || [];
      const dirs = items.filter((x) => x.dir), pics = items.filter((x) => !x.dir && /\.(jpe?g|png|webp|heic|gif)$/i.test(x.name));
      const vids = items.filter((x) => !x.dir && /\.(mp4|mov|mkv|3gp|webm)$/i.test(x.name));
      const file = (n) => `/api/nas/file?share=Felles&path=${encodeURIComponent(sti + "/" + n)}&k=${encodeURIComponent(token)}`;
      body().innerHTML = ctl + `<p class="dim">📁 ${esc3(sti)}</p>` + (sti !== "Bilder/Familie" ? '<button class="soft small" id="nf-up">‹ Opp</button>' : "") +
        dirs.sort((a, b) => b.name.localeCompare(a.name)).map((d) => `<button class="soft small" data-d="${esc3(d.name)}">📁 ${esc3(d.name)}</button>`).join(" ") +
        '<div class="nf-grid">' + pics.slice(0, 120).map((p) => `<a href="${file(p.name)}" target="_blank"><img loading="lazy" class="nf-pic" src="${file(p.name)}" alt=""></a>`).join("") +
        vids.slice(0, 40).map((v) => `<a href="${file(v.name)}" target="_blank" class="nf-noimg">▶</a>`).join("") + "</div>" +
        (!dirs.length && !pics.length && !vids.length ? '<p class="dim">Ingen bilder her ennå.</p>' : "");
      card.querySelectorAll("[data-d]").forEach((b) => b.onclick = () => views.bilder(sti + "/" + b.dataset.d));
      if ($f("#nf-up")) $f("#nf-up").onclick = () => views.bilder(sti.split("/").slice(0, -1).join("/"));
      card.querySelectorAll("[data-fb]").forEach((b) => b.onclick = () => {
        const r2 = KS.photoBackup(b.dataset.fb);
        if (r2 === "perm") toast("Gi appen lov til å lese bilder og videoer");
        else toast(r2 === "av" ? "Bildebackup er slått av" : "Bildebackup er på – første sending starter snart");
        setTimeout(() => views.bilder(sti), 600);
      });
    },
    async film() {
      const r = await api("/api/nas/media", undefined, 60000);
      const list = r.media || [];
      const poster = (m) => m.plakat ? `/api/nas/file?share=Felles&path=${encodeURIComponent(m.mappe + "/poster.jpg")}&k=${encodeURIComponent(token)}` : "";
      const cont = list.filter((m) => m.fortsett).sort((a, b) => b.fortsett.t - a.fortsett.t).slice(0, 5);
      body().innerHTML = (cont.length ? '<p class="dim">Fortsett å se</p>' + cont.map((m, i) => `<button class="primary small" data-c="${i}">▶ ${esc3(m.tittel)} · ${Math.floor(m.fortsett.pos / 60)} min</button>`).join(" ") : "") +
        '<div class="nf-grid">' + list.map((m, i) => `<div class="nf-tile" data-m="${i}">${m.plakat ? `<img loading="lazy" src="${poster(m)}" alt="">` : '<div class="nf-noimg">🎬</div>'}<div class="small">${esc3(m.tittel)}${m.aar ? " (" + m.aar + ")" : ""}</div></div>`).join("") + "</div>" +
        (list.length ? "" : '<p class="dim">Ingen filmer eller serier ennå (Felles/Filmer og Felles/Serier).</p>');
      card.querySelectorAll("[data-c]").forEach((b) => b.onclick = () => { const m = cont[+b.dataset.c]; playMedia(m.fortsett.fil, m.tittel); });
      card.querySelectorAll("[data-m]").forEach((d) => d.onclick = () => {
        const m = list[+d.dataset.m];
        body().innerHTML = `<button class="soft small" id="nf-back">‹ Tilbake</button><h3>${esc3(m.tittel)}${m.aar ? " (" + m.aar + ")" : ""}</h3>` +
          (m.plakat ? `<img src="${poster(m)}" style="max-width:160px;float:right;margin:0 0 8px 8px;border-radius:8px" alt="">` : "") +
          `<p>${esc3(m.beskrivelse || "Ingen beskrivelse ennå.")}</p>` +
          (m.fortsett ? `<button class="primary small" id="nf-cont">▶ Fortsett (${Math.floor(m.fortsett.pos / 60)} min)</button>` : "") +
          (m.filer || []).slice(0, 300).map((f, i) => `<div class="row between"><span class="small">${esc3(f.split("/").slice(2).join("/"))}</span><span class="acts"><button class="soft small" data-p="${i}">▶ Mobil</button><button class="soft small" data-pc="${i}">🖥 PC</button></span></div>`).join("");
        $f("#nf-back").onclick = () => show("film");
        if (m.fortsett) $f("#nf-cont").onclick = () => playMedia(m.fortsett.fil, m.tittel);
        card.querySelectorAll("[data-p]").forEach((b) => b.onclick = () => playMedia(m.filer[+b.dataset.p], m.tittel));
        card.querySelectorAll("[data-pc]").forEach((b) => b.onclick = async () => { const x = await act({ a: "nas", do: "media_play_pc", fil: m.filer[+b.dataset.pc], tittel: m.tittel }, true); toast(x && x.ok ? x.msg : "Feil: " + ((x && x.msg) || "")); });
      });
    },
    async finn() {
      body().innerHTML = '<div class="toolbar"><input id="nf-q" placeholder="Filnavn, f.eks. sommer 2024"><button class="primary small" id="nf-go">Søk</button></div><div id="nf-res"></div>';
      const go = async () => {
        const q = $f("#nf-q").value.trim(); if (q.length < 2) return;
        $f("#nf-res").innerHTML = '<p class="dim">Søker …</p>';
        const r = await get("finn", "&q=" + encodeURIComponent(q));
        $f("#nf-res").innerHTML = (r.items || []).slice(0, 80).map((h) => `<div class="nf-hit" data-s="${esc3(h.deling)}" data-p="${esc3(h.dir ? h.sti : h.sti.split("/").slice(0, -1).join("/"))}">${h.dir ? "📁" : "📄"} ${esc3(h.deling + "/" + h.sti)}</div>`).join("") || '<p class="dim">Ingen treff</p>';
        card.querySelectorAll(".nf-hit").forEach((d) => d.onclick = () => { const sel = document.querySelector("#nas-share"); if (sel) { sel.value = d.dataset.s; sel.dispatchEvent(new Event("change")); } document.querySelector("#c-nas")?.scrollIntoView({ behavior: "smooth" }); toast("Åpne mappa i NAS-disken: " + d.dataset.s + "/" + d.dataset.p); });
      };
      $f("#nf-go").onclick = go; $f("#nf-q").onkeydown = (e) => { if (e.key === "Enter") go(); };
    },
    async kurv() {
      const r = await get("papirkurv");
      body().innerHTML = `<p class="dim">${r.antall} filer · ${hum(r.b)} – slettes for godt etter en stund (se Valg)</p>` +
        (r.filer || []).slice(0, 40).map((f, i) => `<div class="row between"><span>${esc3(f.deling + "/" + f.sti.split("/").slice(1).join("/"))} <small class="dim">${hum(f.b)} · ${ago(f.t)}</small></span><button class="soft small" data-g="${i}">Gjenopprett</button></div>`).join("") +
        '<button class="soft small danger" id="nf-tom">Tøm papirkurven</button>';
      card.querySelectorAll("[data-g]").forEach((b) => b.onclick = async () => { const f = r.filer[+b.dataset.g]; await doF("gjenopprett", { deling: f.deling, sti: f.sti }); show("kurv"); });
      $f("#nf-tom").onclick = async () => { if (await confirmDlg("Tømme papirkurven? Alt slettes for godt.")) { await doF("papirkurv_tom"); show("kurv"); } };
    },
    async hent() {
      const r = await get("hent");
      body().innerHTML = '<div class="toolbar"><input id="nf-url" placeholder="https://… (NAS-en henter fila selv)"><button class="primary small" id="nf-dl">Last ned</button></div>' +
        (r.items || []).slice(0, 10).map((j) => `<div>${esc3(j.fil || j.url.split("/").pop())} · ${j.aktiv ? "⏳ " + (j.prosent != null ? j.prosent + " %" : "starter") : j.feil ? "✗ " + esc3(j.grunn || "feilet") : "✓ ferdig"}${j.aktiv ? ` <button class="soft small" data-stop="${j.id}">Stopp</button>` : ""}</div>`).join("");
      $f("#nf-dl").onclick = async () => { const u = $f("#nf-url").value.trim(); if (u) { await doF("hent", { url: u }); setTimeout(() => cur === "hent" && show("hent"), 3000); } };
      card.querySelectorAll("[data-stop]").forEach((b) => b.onclick = async () => { await doF("hent_stopp", { id: b.dataset.stop }); show("hent"); });
      if ((r.items || []).some((j) => j.aktiv)) setTimeout(() => cur === "hent" && show("hent"), 5000);
    },
    async del() {
      const r = await get("del");
      body().innerHTML = '<p class="dim">Lag lenker fra PC-en (NAS-disken › Filer › ⋯ › Del lenke).</p>' + ((r.items || []).map((x) =>
        `<div class="row between"><span>${esc3(x.navn)} <small class="dim">til ${new Date(x.utloper * 1000).toLocaleString("nb-NO", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })} · ${x.hentet || 0}×</small></span><span class="acts"><button class="soft small" data-cp="${esc3(x.url)}">Kopier</button><button class="soft small" data-rm="${esc3(x.token)}">Slett</button></span></div>`).join("") || '<p class="dim">Ingen aktive lenker</p>');
      card.querySelectorAll("[data-cp]").forEach((b) => b.onclick = () => { navigator.clipboard.writeText(b.dataset.cp).then(() => toast("Kopiert")).catch(() => prompt("Lenke:", b.dataset.cp)); });
      card.querySelectorAll("[data-rm]").forEach((b) => b.onclick = async () => { await doF("del_slett", { token: b.dataset.rm }); show("del"); });
    },
    async plass() {
      const [p, s] = await Promise.all([get("plass"), get("smart").catch(() => ({}))]);
      const used = (p.total || 0) - (p.ledig || 0);
      body().innerHTML = (s.temp != null ? `<p>${s.ok ? "✓ Disken er frisk" : "⚠ Disken bør sjekkes"} · ${s.temp} °C · dårlige sektorer: ${s.omallokert}</p>` : "") +
        (p.t ? `<p>${hum(used)} brukt av ${hum(p.total)} · ${hum(p.ledig)} ledig · laget ${ago(p.t)}</p><div class="tor-bar"><i style="width:${(used / p.total * 100).toFixed(1)}%"></i></div>` +
          Object.entries(p.delinger || {}).sort((a, b) => b[1] - a[1]).map(([n, b]) => `<div>${esc3(n)}: ${hum(b)}</div>`).join("") +
          '<p class="dim">Største mapper:</p>' + (p.mapper || []).slice(0, 8).map((m) => `<div>${esc3(m.deling + "/" + m.mappe)} · ${hum(m.b)}</div>`).join("") +
          ((p.dubletter || []).length ? `<p class="dim">${p.dubletter.length} dubletter</p>` : "")
          : '<p class="dim">Ikke laget ennå.</p>') +
        '<div class="toolbar"><button class="soft small" id="nf-ny">Lag oversikt nå</button><button class="soft small" id="nf-test">Full disktest</button></div>';
      $f("#nf-ny").onclick = () => doF("plass_ny");
      $f("#nf-test").onclick = () => doF("smart_test");
    },
    async valg() {
      const st = await get("status"); const c = st.conf || {};
      const sw = (k, label) => `<label class="row between"><span>${label}</span><input type="checkbox" data-k="${k}"${c[k] ? " checked" : ""}></label>`;
      const tm = (k) => `<input type="time" data-t="${k}" value="${esc3(c[k] || "")}" style="width:7em">`;
      const bare = '<div class="nf-bare"><label class="row between"><b>🧊 Bare deling (Samba og Tailscale)</b><input type="checkbox" id="nf-bare"' + (c.bare_deling ? " checked" : "") + "></label>"
        + '<label class="row between"><span>Behold torrent (overstyrer)</span><input type="checkbox" id="nf-baretor"' + (c.bare_torrent ? " checked" : "") + (c.bare_deling ? "" : " disabled") + "></label>"
        + '<p class="dim small">Slår av torrent, DLNA, delelenker, disk-varsler, nattjobber, leggetid, sky-backup og søk. Fildeling, Tailscale og sikkerhetsoppdateringer kjører videre.</p></div>';
      const bareWire = () => {
        $f("#nf-bare").onchange = async (e) => { const on = e.target.checked;
          if (on && !(await confirmDlg("Slå av alle NAS-funksjonene og bare bruke fildeling og Tailscale?"))) { e.target.checked = false; return; }
          await doF("set", { set: { bare_deling: on } }); show("valg"); };
        $f("#nf-baretor").onchange = async (e) => { await doF("set", { set: { bare_torrent: e.target.checked } }); show("valg"); };
      };
      if (c.bare_deling) { body().innerHTML = bare + '<p>✓ NAS-en kjører bare fildeling og Tailscale' + (c.bare_torrent ? " – og torrent" : "") + ".</p>"; bareWire(); return; }
      body().innerHTML = bare + sw("papirkurv", "🗑 Papirkurv") + sw("dlna", `📺 Film på TV-en (DLNA)${st.dlna && st.dlna.filmer != null ? " – " + st.dlna.filmer + " videoer" : ""}`) +
        sw("torrent_sorter", "🧲 Sorter ferdige torrenter") + sw("torrent_slippmappe", "📂 Slippmappe Felles/Torrent") +
        sw("skilpadde_tidsplan", "🐢 Skilpaddefart") + `<div class="row">fra ${tm("skilpadde_fra")} til ${tm("skilpadde_til")}</div>` +
        sw("leggetid", "🌙 Leggetid" + (st.leggetid_aktiv ? " (stengt nå)" : "")) + `<div class="row">fra ${tm("leggetid_fra")} til ${tm("leggetid_til")}</div>` +
        `<input id="nf-ips" placeholder="IP-adresser som stenges ute, med mellomrom" value="${esc3((c.leggetid_ip || []).join(" "))}">` +
        sw("sky", "☁️ Sky-backup hver natt") + sw("auto_oppdater", "🔄 Debian-oppdateringer om natta") + sw("ukesrapport", "📬 Ukesrapport søndag") +
        '<button class="primary small" id="nf-save">Lagre</button><div id="nf-sky" class="small dim">☁️ Sky-backup: henter …</div>';
      get("sky").then((s) => { const l = s.sist || {}; $f("#nf-sky").innerHTML = "☁️ Sky-backup: " + (s.koblet ? "koblet til " + esc3(s.type) + (l.slutt ? " · sist " + ago(l.slutt) + (l.ok ? " ✓" : " ✗") : "") + ' <button class="soft small" id="nf-skyrun">Kjør nå</button>' : "ikke satt opp (gjøres på PC-en: NAS-disken › Funksjoner)"); const b = $f("#nf-skyrun"); if (b) b.onclick = () => doF("sky_kjor"); }).catch(() => {});
      $f("#nf-save").onclick = async () => {
        const set = {};
        card.querySelectorAll("[data-k]").forEach((i) => set[i.dataset.k] = i.checked);
        card.querySelectorAll("[data-t]").forEach((i) => { if (i.value) set[i.dataset.t] = i.value; });
        set.leggetid_ip = $f("#nf-ips").value.split(/\s+/).filter(Boolean);
        await doF("set", { set }); show("valg");
      };
      bareWire();
    },
    async vekk() {
      const r = await get("pcs");
      const pcs = (r.items || []).filter((p) => p.mac);
      body().innerHTML = pcs.map((p, i) => `<button class="soft small" data-w="${i}">⏻ ${esc3(p.name)}</button>`).join(" ") || '<p class="dim">Ingen PC-er med kjent MAC-adresse</p>';
      card.querySelectorAll("[data-w]").forEach((b) => b.onclick = () => doF("vekk", { mac: pcs[+b.dataset.w].mac }));
    },
    async logg() {
      const r = await get("logg");
      body().innerHTML = (r.items || []).slice(0, 50).map((h) => `<div>${new Date(h.t * 1000).toLocaleString("nb-NO", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })} · ${esc3(h.ip)} · ${esc3(h.hva)}: ${esc3(h.sti)}</div>`).join("") || '<p class="dim">Ingenting registrert ennå</p>';
    },
    async kopi() {
      const r = await api("/api/nas/kopi");
      body().innerHTML = `<p class="dim">Sikkerhetskopi av mapper på ${esc3(r.pc)} – sett opp på PC-en (NAS-disken › Sikkerhetskopi).</p>` +
        (r.jobber || []).map((j) => `<div class="card"><b>${esc3(j.navn)}</b> <small class="dim">${esc3(j.intervall_navn)}</small><div class="small">${j.kjorer ? "⏳ Kopierer nå" : j.sist ? (j.sist_ok ? "✓ " : "✗ ") + ago(j.sist) + " – " + esc3(j.melding || "") : "Ikke kjørt ennå"}</div><button class="soft small" data-run="${esc3(j.id)}">Kopier nå</button></div>`).join("") || '<p class="dim">Ingen sikkerhetskopier satt opp</p>';
      card.querySelectorAll("[data-run]").forEach((b) => b.onclick = async () => { const x = await act({ a: "nas", do: "kopi_kjor", id: b.dataset.run }, true); toast(x && x.ok ? x.msg : "Feil"); setTimeout(() => cur === "kopi" && show("kopi"), 3000); });
    },
  };
  card.querySelectorAll("[data-nf]").forEach((b) => b.onclick = () => show(b.dataset.nf));
  window.ksPhotoPermission = (ok) => { toast(ok ? "Bildebackup er på – første sending starter snart" : "Fikk ikke lov til å lese bildene"); if (cur === "bilder") show("bilder"); };
})();

// Funksjonsvalget på PC-en (velkomstskjermen / Innstillinger › Funksjoner): skjul NAS-kortene når NAS-disken er av
setTimeout(async () => {
  let f; try { f = await X("funk"); } catch (e) { return; }
  const on = new Set(f.on || []);
  const set = (id, off) => { const el = document.getElementById(id); if (el) el.classList.toggle("ks-feat-off", off); };
  set("c-nas", !on.has("nas"));
  for (const id of ["c-nas-ctl", "c-nas-ts", "c-nas-funk"]) set(id, !(on.has("nas") && on.has("nas_styring")));
}, 1500);

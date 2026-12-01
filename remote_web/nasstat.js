// NAS-målinger på mobilen: kortet «NAS-disken» på Oversikt (skjult som standard) og NAS › Styring › Målinger.
// Henter /api/nas/stats hvert 5. sekund bare mens noe av dette faktisk vises.
"use strict";
(function () {
  const fB = (n) => { n = +n || 0; const u = ["B", "kB", "MB", "GB", "TB"]; let i = 0; while (Math.abs(n) >= 1000 && i < 4) { n /= 1000; i++; } return (i < 2 ? Math.round(n) : n.toFixed(1)) + " " + u[i]; };
  const fR = (n) => fB(n) + "/s";
  const tC = (v) => (typeof v === "number" ? Math.round(v) + " °C" : "–");
  const up = (s) => { s = +s || 0; const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60); return d ? `${d} d ${h} t` : h ? `${h} t ${m} min` : `${m} min`; };
  const tName = (k) => (/thermal|cpu|soc/i.test(k) ? "prosessor" : /mdio|phy|eth/i.test(k) ? "nettverkschip" : k);
  const pct = (a) => { const m = Math.max(1, ...a); return a.map((v) => (100 * v) / m); };
  const bar = (f) => `<span class="ns-bar"><i style="width:${Math.max(0, Math.min(100, f * 100)).toFixed(0)}%"></i></span>`;
  const rows = (list) => '<div class="kv">' + list.map(([k, v, f]) => `<div><b>${esc(k)}</b><span class="ns-v">${f != null ? bar(f) : ""}${esc(v)}</span></div>`).join("") + "</div>";
  const tile = (name, val, sub, svg) => `<div class="ns-tile"><div class="dim small">${esc(name)}</div><div class="ns-big">${esc(val)}</div><div class="dim small">${esc(sub)}</div>${svg || ""}</div>`;

  function state(d) {
    if (!d || !d.available) return '<p class="dim small">Koble til NAS-en under NAS-disken › Styring på PC-en (og slå på NAS-styring under Funksjoner).</p>';
    if (d.error) return '<p class="dim small">⚠️ Får ikke kontakt med NAS-en: ' + esc(d.error) + "</p>";
    if (!d.cur || !d.cur.cpu_raw && d.cur.cpu == null) return '<p class="dim small">Henter målinger fra NAS-en …</p>';
    return "";
  }

  function mini(d) {
    const st = state(d); if (st) return st;
    const c = d.cur, s = d.slow || {}, h = d.hist || {}, sm = s.smart || {};
    const data = (s.volumes || []).find((v) => v.mount === "Data");
    return '<div class="ns-row">'
      + `<div><div class="dim small">CPU</div><b>${Math.round(c.cpu)} %</b></div>`
      + `<div><div class="dim small">Minne</div><b>${Math.round(c.mem_pct)} %</b></div>`
      + `<div><div class="dim small">Temp</div><b>${tC(c.soc_temp)}</b></div>`
      + `<div><div class="dim small">Disk</div><b>${sm.temp ? tC(sm.temp) : esc(s.spin || "–")}</b></div></div>`
      + spark(h.cpu || [], "var(--c1)")
      + `<div class="dim small">↓ ${fR(c.rx)} ↑ ${fR(c.tx)} · disk ${fR(c.rd + c.wr)}${data ? " · " + fB(data.avail) + " ledig" : ""} · oppe ${up(c.uptime)}`
      + `${sm.health && sm.health !== "OK" ? " · ⚠️ disken" : ""}</div>`;
  }

  function full(d) {
    const st = state(d); if (st) return st;
    const c = d.cur, s = d.slow || {}, h = d.hist || {}, m = c.mem || {}, sm = s.smart || {}, psi = c.psi || {};
    let html = '<div class="ns-tiles">'
      + tile("Prosessor", Math.round(c.cpu) + " %", `bruker ${Math.round(c.cpu_user)} % · system ${Math.round(c.cpu_sys)} %`, spark(h.cpu || [], "var(--c1)"))
      + tile("Minne", Math.round(c.mem_pct) + " %", fB(c.mem_used) + " / " + fB(m.total), spark(h.mem || [], "var(--c2)"))
      + tile("Temperatur", tC(c.soc_temp), "disk " + tC(sm.temp), spark(h.temp || [], "#f80"))
      + tile("Disk", fR(c.rd), "skriver " + fR(c.wr), spark(pct((h.rd || []).map((v, i) => v + ((h.wr || [])[i] || 0))), "#3b8"))
      + tile("Nettverk", fR(c.tx), "ut · inn " + fR(c.rx), spark(pct((h.tx || []).map((v, i) => v + ((h.rx || [])[i] || 0))), "#2bd"))
      + tile("Oppetid", up(c.uptime), "last " + (c.load || []).map((x) => x.toFixed(2)).join(" / "))
      + "</div>";
    html += "<h3>Prosessor</h3>" + rows([["Bruk", Math.round(c.cpu) + " %", c.cpu / 100], ["Venter på disk", Math.round(c.cpu_iowait) + " %"],
      ["Last", (c.load || []).map((x) => x.toFixed(2)).join(" / ")], ["Press CPU / disk", `${Math.round((psi.cpu || {})["60"] || 0)} % / ${Math.round((psi.io || {})["60"] || 0)} %`],
      ["Avbrudd nettverk", Math.round(c.irq || 0) + " /s"], ["Tråder", String(c.procs || "–")]]
      .concat(Object.entries(c.temps || {}).map(([k, v]) => ["Temp " + tName(k), tC(v)])));
    html += "<h3>Minne</h3>" + rows([["Brukt", fB(c.mem_used) + " av " + fB(m.total), c.mem_pct / 100], ["Hurtigbuffer", fB(m.cache)], ["Ledig nå", fB(m.avail)],
      ["Swap", fB(m.swap_used) + " av " + fB(m.swap_total), m.swap_total ? m.swap_used / m.swap_total : 0], ["Minnepress", ((psi.memory || {})["60"] || 0).toFixed(1) + " %"]]);
    const ok = !sm.realloc && !sm.pending && !sm.uncorrect;
    html += "<h3>Disk og helse</h3>" + rows([["Disken", s.spin || "–"], ["Leser / skriver", fR(c.rd) + " / " + fR(c.wr)], ["Opptatt", Math.round(c.disk_busy) + " %", c.disk_busy / 100]]
      .concat(sm.standby ? [["Status", "Hviler – helse leses når den våkner"]] : [
        ["Helse (SMART)", (sm.health === "OK" && ok ? "✓ " : "⚠️ ") + (sm.health || "–") + (ok ? "" : " – dårlige sektorer!")],
        ["Temperatur", tC(sm.temp)], ["Påslått", sm.hours ? sm.hours + " t (" + (sm.hours / 8766).toFixed(1) + " år)" : "–"],
        ["Dårlige / ventende sektorer", `${sm.realloc ?? "–"} / ${sm.pending ?? "–"}`], ["Kabelfeil (CRC)", String(sm.crc ?? "–")],
        ["Hodeparkeringer", sm.load_cycles != null ? String(sm.load_cycles) : "–"]]));
    html += "<h3>Plass</h3>" + rows((s.volumes || []).map((v) => [v.mount, `${fB(v.used)} av ${fB(v.size)}`, v.size ? v.used / v.size : 0]));
    const t = s.torrent;
    html += "<h3>Nettverk og tjenester</h3>" + rows([["Hjemmenett", `↓ ${fR(c.rx)} ↑ ${fR(c.tx)}`], ["Linjefart", s.link_mbit ? s.link_mbit + " Mbit/s" : "–"],
      ["Tailscale", c.ts_rx != null ? `↓ ${fR(c.ts_rx)} ↑ ${fR(c.ts_tx)}` : "av"], ["Tailscale-maskiner", String(s.ts_peers ?? "–")],
      ["PC-er koblet til", String(s.smb_clients ?? "–")], ["Tjenester med feil", s.failed_units === 0 ? "✓ 0" : "⚠️ " + (s.failed_units ?? "–")],
      ["Torrent", t ? `${t.downloading} laster ned, ${t.active} aktive · ↓ ${fR(t.down)} ↑ ${fR(t.up)}` : "–"]]);
    if ((s.top || []).length) html += "<h3>Mest aktive prosesser</h3>" + rows(s.top.map((p) => [p.name, p.cpu.toFixed(1) + " % · " + fB(p.mem)]));
    return html + '<p class="dim small">Målingene hentes bare mens du ser på dem.</p>';
  }

  const watched = new Map();       // element -> kompakt?
  let timer = null, last = null;
  async function tick() {
    const els = [...watched.keys()].filter((el) => el.isConnected && !el.hidden && el.offsetParent !== null && !el.closest(".dhid"));
    if (!els.length || document.hidden) return;
    try { last = await api("/api/nas/stats"); } catch (e) { last = { available: true, error: String(e.message || e), cur: {} }; }
    els.forEach((el) => { el.innerHTML = watched.get(el) ? mini(last) : full(last); });
  }
  window.nasStatsWatch = function (el, on, compact) {
    if (!el) return;
    if (on) { watched.set(el, !!compact); if (last) el.innerHTML = compact ? mini(last) : full(last); tick(); }
    else watched.delete(el);
    if (watched.size && !timer) timer = setInterval(tick, 5000);
    if (!watched.size && timer) { clearInterval(timer); timer = null; }
  };
  const card = document.getElementById("nasstat-mini");
  if (card) nasStatsWatch(card, true, true);     // tick() hopper over kortet når det er skjult eller en annen fane vises
  const nc = document.getElementById("c-nasstat");
  if (nc) nc.addEventListener("click", () => {
    if (typeof dashEditing !== "undefined" && dashEditing) return;        // tilpass-modus: ikke bytt fane
    if (window.nasOpenStats) nasOpenStats();
  });
})();

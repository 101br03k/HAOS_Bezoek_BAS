/* Bezoek BAS – verwacht baangebruik card (no external dependencies) */
const BB_VERSION = "1.5.0";

const RUNWAYS = {
  polderbaan:        { x1: 35,  y1: 12,  x2: 35,  y2: 150, label: "Polderbaan",   lx: 43,  ly: 24 },
  zwanenburgbaan:    { x1: 118, y1: 28,  x2: 118, y2: 150, label: "Zwanenburgbaan", lx: 126, ly: 40 },
  aalsmeerbaan:      { x1: 172, y1: 92,  x2: 172, y2: 182, label: "Aalsmeerbaan", lx: 180, ly: 176 },
  kaagbaan:          { x1: 105,  y1: 180, x2: 157, y2: 145, label: "Kaagbaan",     lx: 60,  ly: 165 },
  buitenveldertbaan: { x1: 132, y1: 78,  x2: 270, y2: 78,  label: "Buitenveldertbaan", lx: 190, ly: 70 },
  oostbaan:          { x1: 214, y1: 150, x2: 265, y2: 95, label: "Oostbaan",     lx: 230, ly: 150 },
};

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const hm = (d) => d.toLocaleTimeString("nl-NL", { hour: "2-digit", minute: "2-digit" });

class BezoekbasCard extends HTMLElement {
  static getStubConfig() { return { entity: "sensor.bezoekbas_laatste_publicatie" }; }

  setConfig(config) {
    this._config = { show_map: true, show_details: true, hide_past: false, new_hours: 3, ...config };
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const st = hass.states[this._entityId()];
    if (st !== this._state) { this._state = st; this._render(); }
  }

  getCardSize() { return 8; }

  connectedCallback() {
    this._timer = setInterval(() => this._tick(), 1000);
  }
  disconnectedCallback() { clearInterval(this._timer); }

  _entityId() {
    if (this._config?.entity) return this._config.entity;
    const found = Object.keys(this._hass?.states || {}).find((id) =>
      id.startsWith("sensor.") && this._hass.states[id].attributes?.slots &&
      String(this._hass.states[id].attributes.attribution || "").includes("bezoekbas"));
    return found || "sensor.bezoekbas_laatste_publicatie";
  }

  _tick() {
    const now = new Date();
    const clock = this.shadowRoot?.getElementById("clock");
    if (clock) clock.textContent = now.toLocaleTimeString("nl-NL");
    if (now.getMinutes() !== this._lastMin) { this._lastMin = now.getMinutes(); this._render(); }
  }

  _chips(rws, cls) {
    if (!rws?.length) return `<span class="muted">–</span>`;
    return rws.map((r) => `<span class="chip ${cls}" title="${esc(r.name)}"><b>${esc(r.code)}</b> ${esc(r.name)}</span>`).join("");
  }

  _map(slot) {
    const roles = {};
    (slot?.landing || []).forEach((r) => (roles[r.name.toLowerCase()] = { role: "land", code: r.code }));
    (slot?.takeoff || []).forEach((r) => {
      const k = r.name.toLowerCase();
      roles[k] = roles[k] ? { role: "both", code: roles[k].code + "/" + r.code } : { role: "start", code: r.code };
    });
    const lines = Object.entries(RUNWAYS).map(([key, g]) => {
      const a = roles[key];
      const cls = a ? `rw ${a.role}` : "rw";
      const lbl = a ? `<text x="${g.lx}" y="${g.ly}" class="rwl on">${esc(g.label)} ${esc(a.code)}</text>`
                    : `<text x="${g.lx}" y="${g.ly}" class="rwl">${esc(g.label)}</text>`;
      return `<line x1="${g.x1}" y1="${g.y1}" x2="${g.x2}" y2="${g.y2}" class="${cls}"/>${lbl}`;
    }).join("");
    return `<svg viewBox="0 0 300 195" class="map" role="img" aria-label="Schematische kaart actieve banen">
      <rect x="128" y="92" width="34" height="34" rx="5" class="term"/>
      <text x="145" y="112" class="termt" fill="#b0b0b0">✈</text>${lines}</svg>`;
  }

  _render() {
    if (!this.shadowRoot || !this._config) return;
    const st = this._state;
    if (!st || !st.attributes?.slots) {
      this.shadowRoot.innerHTML = `${this._style()}<ha-card><div class="pad">Entiteit <code>${esc(this._entityId())}</code> niet gevonden of nog geen gegevens.</div></ha-card>`;
      return;
    }
    const a = st.attributes;
    const now = new Date();
    const slots = a.slots.map((s) => ({ ...s, s: new Date(s.start), e: new Date(s.end) }));
    const cur = slots.find((s) => s.s <= now && now < s.e);
    const next = slots.find((s) => s.s > now);
    const pub = a.published ? new Date(a.published) : null;
    const isNew = pub && (now - pub) / 36e5 < this._config.new_hours;

    const badges = [
      isNew ? `<span class="badge new">NIEUW</span>` : "",
      a.is_update ? `<span class="badge upd">UPDATE</span>` : "",
      a.revised ? `<span class="badge upd" title="Inhoud aangepast sinds eerste publicatie">AANGEPAST</span>` : "",
      a.changes_vs_previous ? `<span class="badge chg">${a.changes_vs_previous}× gewijzigd t.o.v. vorige</span>` : "",
    ].join("");

    let hero;
    if (cur) {
      const pct = Math.min(100, Math.max(0, ((now - cur.s) / (cur.e - cur.s)) * 100));
      const left = Math.max(0, Math.round((cur.e - now) / 60000));
      hero = `<div class="hero ${cur.changes?.length ? "changed" : ""}">
        <div class="herohead"><span>Nu · ${esc(cur.start_time)}–${esc(cur.end_time)}</span><span class="muted">nog ${left} min</span></div>
        <div class="row"><span class="lbl">🛬 Landen</span>${this._chips(cur.landing, "land")}</div>
        <div class="row"><span class="lbl">🛫 Starten</span>${this._chips(cur.takeoff, "start")}</div>
        ${!cur.landing.length && !cur.takeoff.length ? `<div>${esc(cur.text)}</div>` : ""}
        ${(cur.alternatives || []).map((x) => `<div class="alt">🔄 Mogelijk alternatief: ${esc(x.text)}</div>`).join("")}
        ${(cur.changes || []).map((c) => `<div class="chgbox">⚠️ Gewijzigd (${c.kind === "update" ? "in update" : "t.o.v. vorige verwachting"}) – was: ${esc(c.previous.join(" | "))}</div>`).join("")}
        <div class="bar"><div style="width:${pct}%"></div></div></div>`;
    } else if (!slots.length) {
      hero = `<div class="hero changed"><b>⚠️ Kon geen tijdvakken uit dit bericht lezen.</b>
        <div class="muted">Lijst: ${esc(a.source || "?")} · inhoud: ${esc(a.content_source || "?")} · zie <code>config/bezoekbas_debug/</code></div>
        ${(a.notes || []).map((n) => `<div>${esc(n)}</div>`).join("")}</div>`;
    } else {
      hero = `<div class="hero idle"><b>Geen verwachting voor dit moment.</b>
        ${next ? `<div class="muted">Volgende: ${esc(next.start_time)} – ${esc(next.text)}</div>` : ""}
        ${(a.notes || []).map((n) => `<div class="muted">${esc(n)}</div>`).join("")}</div>`;
    }

    const rows = slots.filter((s) => !(this._config.hide_past && s.e <= now)).map((s) => {
      const state = s === cur ? "cur" : s.e <= now ? "past" : "";
      const tags = [
        s.marker ? `<span class="tag alt" title="${esc((s.alternatives || []).map((x) => x.text).join(" | "))}">${esc(s.marker)} alternatief</span>` : "",
        ...(s.changes || []).map((c) => `<span class="tag chg" title="Was: ${esc(c.previous.join(" | "))}">${c.kind === "update" ? "update" : "gewijzigd"}</span>`),
      ].join("");
      return `<div class="slot ${state}">
        <div class="time">${esc(s.start_time)}<br><span>${esc(s.end_time)}</span></div>
        <div class="rws">${s.landing.length || s.takeoff.length
          ? `<div>🛬 ${this._chips(s.landing, "land sm")}</div><div>🛫 ${this._chips(s.takeoff, "start sm")}</div>`
          : esc(s.text)}</div>
        <div class="tags">${state === "cur" ? `<span class="tag now">NU</span>` : ""}${tags}</div></div>`;
    }).join("");

    const altBox = (a.alternatives || []).filter((g) => g.items?.length).map((g) => `
      <div class="altgroup"><div>🔄 ${esc(g.note)}</div><ul>${g.items.map((i) => `<li><b>${esc(i.start_time)}–${esc(i.end_time)}</b> ${esc(i.text)}</li>`).join("")}</ul></div>`).join("");

    const details = this._config.show_details ? `
      ${a.weather ? `<details><summary>☁️ Weersverwachting</summary><p>${esc(a.weather)}</p></details>` : ""}
      ${a.maintenance ? `<details><summary>🛠️ Onderhoud</summary><p>${esc(a.maintenance)}</p></details>` : ""}` : "";

    this.shadowRoot.innerHTML = `${this._style()}<ha-card>
      <div class="pad">
        <div class="head">
          <img class="logo" src="/bezoekbas/bezoekbas-icon.png" alt="" onerror="this.remove()">
          <div class="hl"><div class="title">${esc(this._config.title || st.state)}</div>
          <div class="muted">Gepubliceerd ${pub ? pub.toLocaleString("nl-NL", { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "?"}</div>
          <div class="badges">${badges}</div></div>
          <div class="clock" id="clock">${now.toLocaleTimeString("nl-NL")}</div>
        </div>
        ${hero}
        ${this._config.show_map ? this._map(cur) : ""}
        <div class="slots">${rows}</div>
        ${(a.notes || []).length && cur ? `<div class="notes">${a.notes.map((n) => `<div>ℹ️ ${esc(n)}</div>`).join("")}</div>` : ""}
        ${altBox}
        ${details}
        <div class="foot"><a href="${esc(a.url)}" target="_blank" rel="noopener">Bekijk op bezoekbas.nl ↗</a>
        <span class="legend"><i class="dot land"></i>landen <i class="dot start"></i>starten <i class="dot both"></i>beide</span></div>
      </div></ha-card>`;
  }

  _style() {
    return `<style>
      :host{--bb-land:#1f57d5;--bb-start:#e8740c;--bb-both:#8e44ad;--bb-alt:#c9a400;--bb-chg:#d93025;}
      .pad{padding:16px}
      .head{display:flex;align-items:flex-start;gap:10px}
      .hl{flex:1;min-width:0}.logo{width:40px;height:40px;flex:none}
      .title{font-size:1.10em;font-weight:600}
      .muted{color:var(--secondary-text-color);font-size:.85em}
      .clock{font-size:1.9em;font-weight:700;font-variant-numeric:tabular-nums;letter-spacing:.5px}
      .badges{margin-top:4px;display:flex;gap:4px;flex-wrap:wrap}
      .badge{font-size:.7em;font-weight:700;padding:2px 7px;border-radius:10px;color:#fff}
      .badge.new{background:#2e7d32}.badge.upd{background:var(--bb-chg)}.badge.chg{background:var(--bb-start)}
      .hero{margin:12px 0;padding:12px;border-radius:12px;border:2px solid var(--bb-land);
        background:color-mix(in srgb,var(--bb-land) 9%,transparent)}
      .hero.changed{border-color:var(--bb-chg)}
      .hero.idle{border-color:var(--divider-color);background:none}
      .herohead{display:flex;justify-content:space-between;font-weight:700;margin-bottom:8px}
      .row{display:flex;align-items:center;flex-wrap:wrap;gap:6px;margin:4px 0}
      .lbl{min-width:84px;font-weight:600}
      .chip{display:inline-flex;gap:4px;align-items:center;padding:3px 9px;border-radius:14px;color:#fff;font-size:.90em}

      .chip b{font-size:1.1em}
      .chip.sm{padding:1px 7px;font-size:.78em}.chip.sm b{font-size:1em}
      .chip.land{background:var(--bb-land)}.chip.start{background:var(--bb-start)}
      .alt{margin-top:6px;padding:6px 8px;border-left:4px solid var(--bb-alt);background:color-mix(in srgb,var(--bb-alt) 14%,transparent);border-radius:4px;font-size:.88em}
      .chgbox{margin-top:6px;padding:6px 8px;border-left:4px solid var(--bb-chg);background:color-mix(in srgb,var(--bb-chg) 12%,transparent);border-radius:4px;font-size:.88em}
      .bar{height:5px;border-radius:3px;background:var(--divider-color);margin-top:10px;overflow:hidden}
      .bar div{height:100%;background:var(--bb-land)}
      .map{width:100%;max-height:210px;margin:4px 0 8px}
      .rw{stroke:var(--divider-color,#ccc);stroke-width:6;stroke-linecap:round}
      .rw.land{stroke:var(--bb-land);stroke-width:9}.rw.start{stroke:var(--bb-start);stroke-width:9}.rw.both{stroke:var(--bb-both);stroke-width:9}
      .rwl{font-size:9px;fill:var(--secondary-text-color)}.rwl.on{font-weight:700;fill:var(--primary-text-color)}
      .term{fill:var(--secondary-background-color,#eee);stroke:var(--divider-color)}.termt{font-size:14px;text-anchor:middle;dominant-baseline:middle}
      .slots{display:flex;flex-direction:column;gap:4px}
      .slot{display:grid;grid-template-columns:52px 1fr auto;gap:8px;align-items:center;padding:6px 8px;border-radius:8px;border:1px solid var(--divider-color)}
      .slot.cur{border:2px solid var(--bb-land);background:color-mix(in srgb,var(--bb-land) 9%,transparent)}
      .slot.past{opacity:.45}
      .time{font-weight:700;font-variant-numeric:tabular-nums;line-height:1.15}.time span{font-weight:400;color:var(--secondary-text-color);font-size:.85em}
      .rws div{display:flex;align-items:center;flex-wrap:wrap;gap:4px;margin:2px 0}

      .tags{display:flex;flex-direction:column;gap:3px;align-items:flex-end}
      .tag{font-size:.68em;font-weight:700;padding:1px 6px;border-radius:8px;white-space:nowrap}
      .tag.now{background:var(--bb-land);color:#fff}.tag.alt{background:var(--bb-alt);color:#000}.tag.chg{background:var(--bb-chg);color:#fff}
      .notes{margin-top:8px;font-size:.85em}
      .altgroup{margin-top:10px;padding:8px 10px;border-left:4px solid var(--bb-alt);background:color-mix(in srgb,var(--bb-alt) 10%,transparent);border-radius:4px;font-size:.85em}
      .altgroup ul{margin:4px 0 0;padding-left:18px}
      details{margin-top:8px;font-size:.88em}summary{cursor:pointer;font-weight:600}
      .foot{display:flex;justify-content:space-between;flex-wrap:wrap;gap:6px;margin-top:12px;font-size:.8em}
      .foot a{color:var(--primary-color)}
      .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin:0 3px 0 8px}
      .dot.land{background:var(--bb-land)}.dot.start{background:var(--bb-start)}.dot.both{background:var(--bb-both)}
    </style>`;
  }
}

if (!customElements.get("bezoekbas-card")) customElements.define("bezoekbas-card", BezoekbasCard);
window.customCards = window.customCards || [];
if (!window.customCards.find((c) => c.type === "bezoekbas-card"))
  window.customCards.push({ type: "bezoekbas-card", name: "Bezoek BAS baangebruik",
    description: "Verwacht baangebruik Schiphol met actuele tijd, banen en wijzigingen", preview: false });
console.info(`%c BEZOEKBAS-CARD %c v${BB_VERSION} `, "background:#1f57d5;color:#fff", "");

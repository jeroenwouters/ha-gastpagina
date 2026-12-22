/*
 * Gastpagina: the "Prijzen" page in the sidebar (admins only).
 * Edits the same `prijzen:` block as gastpagina.yaml: basic prices, the seasons and
 * the promotions (acties).
 * Websocket: gastpagina/prijzen, /opslaan, /wissen, /voorbeeld.
 * Nothing is saved until "Opslaan"; the server checks everything again.
 */
const DAYS = ["ma", "di", "wo", "do", "vr", "za", "zo"];
const BASICS = [
  ["standaard", "Standaardprijs per nacht", "€", "Leeg = enkel seizoensprijzen"],
  ["weekendtoeslag_pct", "Weekendtoeslag (vr- en za-nacht)", "%", "Niet op seizoensprijzen"],
  ["schoonmaak", "Schoonmaak per verblijf", "€", "Altijd volledig, zonder korting"],
  ["extra_gast_pn", "Per nacht per extra gast", "€", ""],
  ["inbegrepen_gasten", "Gasten inbegrepen", "", ""],
  ["weekkorting_pct", "Weekkorting (vanaf 7 nachten)", "%", ""],
  ["toeristenbelasting_pp_pn", "Toeristenbelasting pp/pn", "€", "0 = inbegrepen in de prijs"],
];

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else if (key === "value") el.value = value;
    else if (key === "checked") el.checked = Boolean(value);
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function euro(value) {
  const n = Number(value);
  if (Number.isNaN(n)) return "";
  return n.toLocaleString("nl-BE", { style: "currency", currency: "EUR" });
}

function num(text) {
  const t = String(text ?? "").trim().replace(",", ".");
  if (t === "") return undefined;
  const n = Number(t);
  return Number.isNaN(n) ? t : n;
}

function clean(obj) {
  for (const key of Object.keys(obj)) {
    const v = obj[key];
    if (v === undefined || v === "" || (Array.isArray(v) && v.length === 0)) delete obj[key];
    else if (v && typeof v === "object" && !Array.isArray(v)) {
      clean(v);
      if (Object.keys(v).length === 0) delete obj[key];
    }
  }
  return obj;
}

/* One colour per season, the same in the calendar and in the list. */
function seasonColor(i, alpha = 0.22) {
  if (i === null || i === undefined) return "transparent";
  return `hsla(${(i * 47 + 200) % 360}, 70%, 55%, ${alpha})`;
}

function isoIn(days) {
  const d = new Date();
  d.setDate(d.getDate() + days);
  return d.toISOString().slice(0, 10);
}

const STYLE = `
  :host { display: block; background: var(--primary-background-color); min-height: 100vh;
          color: var(--primary-text-color); font-family: var(--paper-font-body1_-_font-family, sans-serif); }
  .top { display: flex; align-items: center; gap: 12px; height: 56px; padding: 0 16px;
         background: var(--app-header-background-color, var(--primary-color));
         color: var(--app-header-text-color, #fff); font-size: 20px; }
  .wrap { max-width: 1100px; margin: 0 auto; padding: 16px; }
  .card { background: var(--card-background-color); border-radius: 12px; padding: 16px;
          margin-bottom: 16px; box-shadow: var(--ha-card-box-shadow, 0 1px 3px rgba(0,0,0,.15)); }
  h2 { font-size: 1.1em; margin: 0 0 4px; }
  .sub { color: var(--secondary-text-color); font-size: .9em; margin: 0 0 12px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); gap: 12px; }
  label.f { display: flex; flex-direction: column; gap: 4px; font-size: .9em; }
  label.f small { color: var(--secondary-text-color); }
  .unit { display: flex; align-items: center; gap: 6px; }
  input, select { font: inherit; padding: 6px 8px; border-radius: 8px; min-width: 0;
                  border: 1px solid var(--divider-color); background: var(--card-background-color);
                  color: var(--primary-text-color); }
  input[type=checkbox] { width: 18px; height: 18px; }
  .season { border: 1px solid var(--divider-color); border-left-width: 8px; border-radius: 10px; padding: 10px;
             margin-bottom: 10px; scroll-margin: 80px; transition: box-shadow .3s; }
  .flash { box-shadow: 0 0 0 3px var(--primary-color); }
  .legend span { cursor: pointer; }
  .legend span:hover { text-decoration: underline; }
  #basics { scroll-margin: 80px; transition: box-shadow .3s; }
  .srow { display: grid; grid-template-columns: 1.4fr 1fr 1fr .8fr .7fr auto; gap: 8px; align-items: end; }
  .srow label.f { font-size: .8em; }
  details { margin-top: 8px; font-size: .9em; }
  summary { cursor: pointer; color: var(--primary-color); }
  .days { display: flex; gap: 4px; flex-wrap: wrap; margin: 4px 0 8px; }
  .day { padding: 3px 8px; border-radius: 12px; border: 1px solid var(--divider-color);
         cursor: pointer; user-select: none; font-size: .85em; }
  .day.on { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: transparent; }
  .icons { display: flex; gap: 2px; }
  button { font: inherit; border-radius: 18px; padding: 7px 16px; cursor: pointer;
           border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color); }
  button.icon { padding: 4px 9px; border-radius: 8px; }
  button.main { background: var(--primary-color); color: var(--text-primary-color, #fff); border-color: transparent; }
  button.danger { color: var(--error-color, #db4437); border-color: var(--error-color, #db4437); }
  button:disabled { opacity: .5; cursor: default; }
  .bar { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
  .msg { padding: 8px 12px; border-radius: 8px; margin: 8px 0; }
  .msg.err { background: rgba(219,68,55,.12); color: var(--error-color, #db4437); }
  .msg.ok { background: rgba(67,160,71,.12); color: var(--success-color, #43a047); }
  .preview dl { display: grid; grid-template-columns: auto auto; gap: 4px 16px; margin: 8px 0 0; }
  .preview dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; }
  .total { font-weight: 600; }
  .sticky { position: sticky; bottom: 0; background: var(--card-background-color); padding: 12px 16px;
            border-top: 1px solid var(--divider-color); display: flex; gap: 8px; align-items: center;
            justify-content: flex-end; flex-wrap: wrap; }
  .months { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 16px; }
  .month h3 { font-size: .95em; margin: 0 0 6px; text-transform: capitalize; }
  .mgrid { display: grid; grid-template-columns: repeat(7, 1fr); gap: 2px; }
  .mgrid .wd { font-size: .7em; color: var(--secondary-text-color); text-align: center; }
  .cell { border-radius: 5px; padding: 2px 1px 3px; text-align: center; font-size: .72em; line-height: 1.2;
          cursor: pointer; border: 1px solid transparent; font-variant-numeric: tabular-nums; }
  .cell .n { color: var(--secondary-text-color); font-size: .9em; }
  .cell .p { font-weight: 600; }
  .cell.promo { box-shadow: inset 0 -3px 0 #e8590c; }
  .cell.promo .p::after { content: "%"; color: #e8590c; font-size: .85em; margin-left: 1px; }
  .promo-card .season { border-left-color: #e8590c; }
  .prow { display: grid; grid-template-columns: 1fr 1fr auto; gap: 8px; align-items: end; margin-top: 6px; }
  .tag { display: inline-block; padding: 2px 8px; border-radius: 10px; font-size: .8em; margin-left: 6px; }
  .tag.on { background: rgba(67,160,71,.15); color: var(--success-color, #43a047); }
  .tag.off { background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .cell.past { opacity: .35; }
  .cell.busy { background-image: repeating-linear-gradient(135deg, transparent 0 4px, rgba(127,127,127,.28) 4px 6px); }
  .cell.today { border-color: var(--primary-color); }
  .cell.none .p { color: var(--error-color, #db4437); }
  .legend { display: flex; flex-wrap: wrap; gap: 6px 14px; margin: 4px 0 12px; font-size: .85em; }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .sw { width: 14px; height: 14px; border-radius: 4px; display: inline-block; border: 1px solid var(--divider-color); }
  @media (max-width: 700px) { .srow { grid-template-columns: 1fr 1fr; } }
`;

class GastpaginaPrijzen extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._loaded = false;
    this._dirty = false;
    this._message = null;
    this._preview = { aankomst: isoIn(30), vertrek: isoIn(33), personen: 2, result: null, error: null };
  }

  set hass(hass) {
    this._hass = hass;
    if (!this._loaded) {
      this._loaded = true;
      this._load();
    }
  }

  set narrow(_value) {}
  set panel(_value) {}

  async _load() {
    try {
      const data = await this._hass.callWS({ type: "gastpagina/prijzen" });
      this._apply(data);
      this._message = null;
    } catch (err) {
      this._message = { kind: "err", text: err.message || "Kon de prijzen niet laden" };
    }
    this._render();
    this._updatePreview();
    this._updateCalendar();
  }

  _apply(data) {
    this._source = data.bron;
    this._prices = JSON.parse(JSON.stringify(data.prijzen || {}));
    this._prices.seizoenen = this._prices.seizoenen || [];
    this._prices.acties = this._prices.acties || [];
    this._showBreakdown = data.toon_opsplitsing !== false;
    this._dirty = false;
  }

  _changed() {
    this._dirty = true;
    this._renderBar();
    clearTimeout(this._timer);
    this._timer = setTimeout(() => { this._updatePreview(); this._updateCalendar(); }, 400);
  }

  _payload() {
    const prices = JSON.parse(JSON.stringify(this._prices));
    prices.seizoenen = (prices.seizoenen || []).map((s) => clean(s));
    prices.acties = (prices.acties || []).map((a) => {
      a.verblijf = (a.verblijf || []).map((v) => clean(v));
      return clean(a);
    });
    return clean(prices);
  }

  async _save() {
    this._busy = true;
    this._renderBar();
    try {
      const data = await this._hass.callWS({
        type: "gastpagina/prijzen/opslaan",
        prijzen: this._payload(),
        toon_opsplitsing: this._showBreakdown,
      });
      this._apply(data);
      this._message = { kind: "ok", text: "Opgeslagen. De website gebruikt de nieuwe prijzen meteen." };
    } catch (err) {
      this._message = { kind: "err", text: `Niet opgeslagen: ${err.message || err.code}` };
    }
    this._busy = false;
    this._render();
  }

  async _clear() {
    if (!confirm("De prijzen in Home Assistant wissen? Daarna gelden opnieuw die uit gastpagina.yaml.")) return;
    try {
      this._apply(await this._hass.callWS({ type: "gastpagina/prijzen/wissen" }));
      this._message = { kind: "ok", text: "Gewist: de prijzen uit gastpagina.yaml gelden weer." };
    } catch (err) {
      this._message = { kind: "err", text: err.message || "Wissen mislukt" };
    }
    this._render();
    this._updatePreview();
  }

  async _updatePreview() {
    const p = this._preview;
    try {
      p.result = await this._hass.callWS({
        type: "gastpagina/prijzen/voorbeeld",
        prijzen: this._payload(),
        aankomst: p.aankomst,
        vertrek: p.vertrek,
        personen: Number(p.personen) || 2,
      });
      p.error = null;
    } catch (err) {
      p.result = null;
      p.error = err.message || err.code;
    }
    this._renderPreview();
  }

  /* --- rendering ------------------------------------------------------------ */

  _render() {
    const root = this.shadowRoot;
    root.textContent = "";
    root.append(h("style", {}, STYLE));
    root.append(h("div", { class: "top" }, "Prijzen"));
    const wrap = h("div", { class: "wrap" });
    root.append(wrap);
    if (this._message) wrap.append(h("div", { class: `msg ${this._message.kind}` }, this._message.text));
    if (!this._prices) return;
    wrap.append(this._sourceCard(), this._basicsCard());
    this._calendarBox = h("div", { class: "card" });
    wrap.append(this._calendarBox, this._seasonsCard(), this._promotionsCard());
    this._previewBox = h("div", { class: "card preview" });
    wrap.append(this._previewBox);
    this._bar = h("div", { class: "sticky" });
    root.append(this._bar);
    this._renderPreview();
    this._renderCalendar();
    this._renderBar();
  }

  /* --- calendar: the night price of every day --------------------------------- */

  async _updateCalendar() {
    try {
      this._calendar = await this._hass.callWS({
        type: "gastpagina/prijzen/kalender", prijzen: this._payload(), maanden: 12,
      });
      this._calendarError = null;
    } catch (err) {
      this._calendarError = err.message || err.code;
    }
    this._renderCalendar();
  }

  _renderCalendar() {
    const box = this._calendarBox;
    if (!box) return;
    box.textContent = "";
    box.append(h("h2", {}, "Kalender: prijs per nacht"),
      h("p", { class: "sub" }, "Wat één nacht kost die dag begint, met weekendtoeslag, zonder schoonmaak of extra gasten. ",
        "Gearceerd = al bezet. Klik op een dag of op een seizoen in de legende om naar de instellingen van die periode te gaan. Dubbelklik op een dag om die als aankomst in het voorbeeld te zetten. Volgt je wijzigingen, ook vóór je opslaat."));
    if (this._calendarError) { box.append(h("div", { class: "msg err" }, this._calendarError)); return; }
    const cal = this._calendar;
    if (!cal) return;
    const color = (i) => seasonColor(i);
    box.append(h("div", { class: "legend" },
      h("span", { onclick: () => this._goTo(null) }, h("i", { class: "sw" }), "standaardprijs"),
      cal.seizoenen.map((name, i) => h("span", { onclick: () => this._goTo(i) }, h("i", { class: "sw", style: `background:${color(i)}` }), name))));
    const months = h("div", { class: "months" });
    const fmtMonth = new Intl.DateTimeFormat("nl-BE", { month: "long", year: "numeric" });
    let grid = null;
    for (const day of cal.dagen) {
      const date = new Date(`${day.d}T12:00:00`);
      if (date.getDate() === 1 || !grid) {
        grid = h("div", { class: "mgrid" }, ["ma", "di", "wo", "do", "vr", "za", "zo"].map((d) => h("div", { class: "wd" }, d)));
        for (let k = 0; k < (date.getDay() + 6) % 7; k++) grid.append(h("div", {}));
        months.append(h("div", { class: "month" }, h("h3", {}, fmtMonth.format(date)), grid));
      }
      const cls = ["cell", day.a ? "promo" : "", day.b ? "busy" : "", day.d < cal.vandaag ? "past" : "", day.d === cal.vandaag ? "today" : "", day.p === null ? "none" : ""];
      const season = day.s === null ? "standaardprijs" : cal.seizoenen[day.s];
      grid.append(h("div", {
        class: cls.filter(Boolean).join(" "),
        style: `background-color:${color(day.s)}`,
        title: `${day.d}: ${day.p === null ? "geen prijs" : euro(day.p)} · ${season} · min. ${day.m} nachten${day.a ? ` · actie −${day.a} %` : ""}${day.b ? " · bezet" : ""}`,
        onclick: () => this._goTo(day.s),
        ondblclick: () => this._pickArrival(day.d),
      }, h("div", { class: "n" }, date.getDate()), h("div", { class: "p" }, day.p === null ? "–" : Math.round(day.p))));
    }
    box.append(months);
  }

  /* Jump to the settings of a season (index), or to the basic prices (null). */
  _goTo(index) {
    const root = this.shadowRoot;
    const target = index === null || index === undefined
      ? root.querySelector("#basics")
      : root.querySelector(`.season[data-season="${index}"]`);
    if (!target) return;
    target.scrollIntoView({ behavior: "smooth", block: "start" });
    target.classList.add("flash");
    setTimeout(() => target.classList.remove("flash"), 1600);
    const field = target.querySelector("input[type=number]");
    if (field) setTimeout(() => field.focus({ preventScroll: true }), 400);
  }

  _pickArrival(iso) {
    const p = this._preview;
    const nights = Math.max(1, Math.round((new Date(p.vertrek) - new Date(p.aankomst)) / 86400000)) || 3;
    const end = new Date(`${iso}T12:00:00`);
    end.setDate(end.getDate() + nights);
    p.aankomst = iso;
    p.vertrek = end.toISOString().slice(0, 10);
    this._updatePreview();
    this._previewBox.scrollIntoView({ behavior: "smooth", block: "center" });
  }

  _sourceCard() {
    const text = {
      ha: "Deze prijzen staan in Home Assistant. Het prijzenblok in gastpagina.yaml telt niet meer.",
      bestand: "Deze prijzen komen nu uit gastpagina.yaml. Sla je hier op, dan nemen de prijzen in Home Assistant het over.",
      geen: "Er zijn nog geen prijzen. Vul ze in en sla op: de website toont ze dan meteen.",
    }[this._source] || "";
    return h("div", { class: "card" },
      h("h2", {}, "Waar komen de prijzen vandaan?"),
      h("p", { class: "sub" }, text),
      h("p", { class: "sub" }, "Alle bedragen zijn inclusief btw: de gast ziet een prijs waarin alles inbegrepen is."),
      this._source === "ha" ? h("button", { class: "danger", onclick: () => this._clear() }, "Terug naar gastpagina.yaml") : null);
  }

  _numberField(obj, key, label, unit, hint, step = "any") {
    const input = h("input", {
      type: "number", min: "0", step, value: obj[key] ?? "",
      oninput: (e) => { obj[key] = num(e.target.value); this._changed(); },
    });
    return h("label", { class: "f" }, label, h("span", { class: "unit" }, input, unit), hint ? h("small", {}, hint) : null);
  }

  _basicsCard() {
    const p = this._prices;
    const rate = p.niet_annuleerbaar || {};
    const early = rate.vroegboek || {};
    const setRate = () => {
      const pct = num(rate.korting_pct);
      if (!pct) { delete p.niet_annuleerbaar; } else {
        p.niet_annuleerbaar = { korting_pct: pct };
        if (num(early.korting_pct) && early.tot) p.niet_annuleerbaar.vroegboek = { korting_pct: num(early.korting_pct), tot: early.tot };
      }
      this._changed();
    };
    const grid = h("div", { class: "grid" },
      BASICS.map(([key, label, unit, hint]) => this._numberField(p, key, label, unit, hint)),
      h("label", { class: "f" }, "Korting niet-annuleerbaar",
        h("span", { class: "unit" }, h("input", { type: "number", min: "0", max: "90", value: rate.korting_pct ?? "",
          oninput: (e) => { rate.korting_pct = e.target.value; setRate(); } }), "%"),
        h("small", {}, "0 of leeg = enkel het flexibele tarief")),
      h("label", { class: "f" }, "Vroegboekkorting niet-annuleerbaar",
        h("span", { class: "unit" }, h("input", { type: "number", min: "0", max: "90", value: early.korting_pct ?? "",
          oninput: (e) => { early.korting_pct = e.target.value; setRate(); } }), "%")),
      h("label", { class: "f" }, "Vroegboeken tot en met",
        h("input", { type: "date", value: early.tot ?? "", onchange: (e) => { early.tot = e.target.value; setRate(); } })),
      h("label", { class: "f" }, "Opsplitsing tonen op de website",
        h("span", { class: "unit" }, h("input", { type: "checkbox", checked: this._showBreakdown,
          onchange: (e) => { this._showBreakdown = e.target.checked; this._changed(); } }),
          "verblijf, schoonmaak, … apart"),
        h("small", {}, "Uit = enkel de totaalprijs, alles inbegrepen")));
    return h("div", { class: "card", id: "basics" }, h("h2", {}, "Basisprijzen"), grid);
  }

  _seasonsCard() {
    const list = this._prices.seizoenen;
    const card = h("div", { class: "card" },
      h("h2", {}, "Seizoenen en feestdagen"),
      h("p", { class: "sub" },
        "Het eerste passende seizoen telt: zet korte periodes (Hemelvaart, Pinksteren) boven de langere. ",
        "Datum als MM-DD geldt elk jaar (bv. 12-19), als JJJJ-MM-DD enkel die keer. Tot = de laatste nacht."),
      list.map((season, i) => this._seasonRow(season, i, redraw)),
      h("button", { onclick: () => { list.push({ van: "", tot: "" }); this._changed(); redraw(); } }, "+ Seizoen toevoegen"));
    function redraw() { card.replaceWith(self._seasonsCard()); }
    const self = this;
    return card;
  }

  /* --- promotions: a temporary discount, e.g. during Airbnb Days ------------------ */

  _promotionsCard() {
    const list = this._prices.acties;
    const today = new Date().toISOString().slice(0, 10);
    const self = this;
    const card = h("div", { class: "card promo-card" },
      h("h2", {}, "Acties"),
      h("p", { class: "sub" },
        "Een tijdelijke korting op de nachtprijs (niet op schoonmaak of extra gasten). Ze geldt voor boekingen ",
        "tussen 'boeken van' en 'boeken tot' en voor de nachten in de verblijfsperiodes. Ze gaat vanzelf aan en uit. ",
        "Nachten = de weekdag van de nacht: zo t/m do is midweek. In de kalender krijgen die nachten een oranje streep."),
      list.map((promo, i) => {
        promo.verblijf = promo.verblijf || [];
        const text = (obj, key, label, type, placeholder) => h("label", { class: "f" }, label, h("input", {
          type, value: obj[key] ?? "", placeholder,
          onchange: (e) => { obj[key] = e.target.value.trim(); this._changed(); redraw(); },
        }));
        const on = (!promo.boeken_van || promo.boeken_van <= today) && (!promo.boeken_tot || today <= promo.boeken_tot);
        const over = promo.boeken_tot && promo.boeken_tot < today;
        return h("div", { class: "season" },
          h("div", { style: "font-weight:600;margin-bottom:6px" }, promo.naam || `Actie ${i + 1}`,
            h("span", { class: `tag ${on ? "on" : "off"}` }, on ? "loopt nu" : over ? "voorbij" : "nog niet begonnen")),
          h("div", { class: "srow", style: "grid-template-columns:1.4fr .7fr 1fr 1fr 1fr auto" },
            text(promo, "naam", "Naam (enkel voor jou)", "text", "bv. Airbnb Days"),
            this._numberField(promo, "korting_pct", "Korting", "%", ""),
            text(promo, "boeken_van", "Boeken van", "date"),
            text(promo, "boeken_tot", "Boeken tot en met", "date"),
            h("label", { class: "f" }, "Enkel bij volledige betaling",
              h("span", { class: "unit" }, h("input", { type: "checkbox", checked: promo.enkel_volledig_betaald,
                onchange: (e) => { promo.enkel_volledig_betaald = e.target.checked; this._changed(); } }), "niet-annuleerbaar"),
              h("small", {}, "Uit = ook op het flexibele tarief")),
            h("div", { class: "icons" },
              h("button", { class: "icon danger", title: "Actie verwijderen", onclick: () => { list.splice(i, 1); this._changed(); redraw(); } }, "✕"))),
          promo.verblijf.map((period, j) => h("div", {},
            h("div", { class: "prow" },
              text(period, "van", "Eerste nacht", "date"),
              text(period, "tot", "Laatste nacht", "date"),
              h("div", { class: "icons" },
                h("button", { class: "icon danger", title: "Periode verwijderen", onclick: () => { promo.verblijf.splice(j, 1); this._changed(); redraw(); } }, "✕"))),
            this._days(period, "nachten"))),
          h("button", { onclick: () => { promo.verblijf.push({ van: "", tot: "" }); this._changed(); redraw(); } }, "+ Verblijfsperiode"));
      }),
      h("button", { onclick: () => { list.push({ korting_pct: 15, verblijf: [{ van: "", tot: "" }] }); this._changed(); redraw(); } }, "+ Actie toevoegen"));
    function redraw() { card.replaceWith(self._promotionsCard()); }
    return card;
  }

  _days(obj, key) {
    const chosen = new Set(obj[key] || []);
    return h("div", { class: "days" }, DAYS.map((d) => h("span", {
      class: `day${chosen.has(d) ? " on" : ""}`,
      onclick: (e) => {
        if (chosen.has(d)) chosen.delete(d); else chosen.add(d);
        e.target.classList.toggle("on");
        obj[key] = DAYS.filter((x) => chosen.has(x));
        this._changed();
      },
    }, d)), h("small", { style: "color:var(--secondary-text-color);align-self:center" }, "geen = elke dag"));
  }

  _seasonRow(season, i, redraw) {
    const list = this._prices.seizoenen;
    const text = (key, label, placeholder) => h("label", { class: "f" }, label, h("input", {
      type: "text", value: season[key] ?? "", placeholder,
      oninput: (e) => { season[key] = e.target.value.trim(); this._changed(); },
    }));
    const move = (to) => { list.splice(i, 1); list.splice(to, 0, season); this._changed(); redraw(); };
    season.kort = season.kort || {};
    const hasRules = season.aankomstdagen || season.vertrekdagen || season.kort_vanaf_dagen !== undefined;
    return h("div", { class: "season", "data-season": i, style: `border-left-color:${seasonColor(i, 0.9)};background:${seasonColor(i, 0.08)}` },
      h("div", { class: "srow" },
        text("naam", "Naam (enkel voor jou)", "bv. Kerst"),
        text("van", "Van", "MM-DD of JJJJ-MM-DD"),
        text("tot", "Tot en met", "MM-DD of JJJJ-MM-DD"),
        this._numberField(season, "per_nacht", "Per nacht", "€", ""),
        this._numberField(season, "min_nachten", "Min. nachten", "", "", "1"),
        h("div", { class: "icons" },
          h("button", { class: "icon", title: "Omhoog", disabled: i === 0, onclick: () => move(i - 1) }, "↑"),
          h("button", { class: "icon", title: "Omlaag", disabled: i === list.length - 1, onclick: () => move(i + 1) }, "↓"),
          h("button", { class: "icon danger", title: "Verwijderen", onclick: () => { list.splice(i, 1); this._changed(); redraw(); } }, "✕"))),
      h("details", { open: hasRules ? true : undefined },
        h("summary", {}, "Aankomst- en vertrekdagen, kort vooraf"),
        h("div", {}, "Aankomstdagen"), this._days(season, "aankomstdagen"),
        h("div", {}, "Vertrekdagen"), this._days(season, "vertrekdagen"),
        h("div", { class: "grid" },
          this._numberField(season, "kort_vanaf_dagen", "Kort vooraf: vanaf … dagen voor aankomst", "dagen", "Dan gelden de regels hieronder (bv. midweek of weekend)", "1"),
          this._numberField(season.kort, "min_nachten", "Kort vooraf: min. nachten", "", "", "1")),
        h("div", {}, "Kort vooraf: aankomstdagen"), this._days(season.kort, "aankomstdagen"),
        h("div", {}, "Kort vooraf: vertrekdagen"), this._days(season.kort, "vertrekdagen")));
  }

  _renderPreview() {
    const box = this._previewBox;
    if (!box) return;
    const p = this._preview;
    box.textContent = "";
    const field = (key, label, type) => h("label", { class: "f" }, label, h("input", {
      type, value: p[key], min: type === "number" ? "1" : undefined,
      onchange: (e) => { p[key] = e.target.value; this._updatePreview(); },
    }));
    box.append(h("h2", {}, "Voorbeeld: wat ziet de gast?"),
      h("p", { class: "sub" }, "Met de prijzen hierboven, ook als ze nog niet opgeslagen zijn."),
      h("div", { class: "grid" }, field("aankomst", "Aankomst", "date"), field("vertrek", "Vertrek", "date"), field("personen", "Personen", "number")));
    if (p.error) { box.append(h("div", { class: "msg err" }, p.error)); return; }
    const r = p.result;
    if (!r) return;
    const rows = [
      [`Verblijf, ${r.nachten} ${r.nachten === 1 ? "nacht" : "nachten"}`, r.logies],
      [r.actie ? `Actie: ${r.actie}` : "Actiekorting", -r.actiekorting],
      ["Extra gasten", r.extra_gasten], ["Weekkorting", -r.weekkorting],
      ["Schoonmaak", r.schoonmaak], ["Toeristenbelasting", r.toeristenbelasting],
    ].filter((row, idx) => idx === 0 || row[1]);
    const dl = h("dl", {});
    for (const [label, value] of rows) dl.append(h("dt", {}, label), h("dd", {}, euro(value)));
    dl.append(h("dt", { class: "total" }, r.tarieven ? "Totaal flexibel" : "Totaal"), h("dd", { class: "total" }, euro(r.totaal)));
    const nr = r.tarieven && r.tarieven.niet_annuleerbaar;
    if (nr && nr.actiekorting) dl.append(h("dt", {}, `Actie bij volledige betaling${nr.actie ? `: ${nr.actie}` : ""}`), h("dd", {}, euro(-nr.actiekorting)));
    if (nr) dl.append(h("dt", { class: "total" }, `Totaal niet-annuleerbaar (−${nr.korting_pct} %${nr.vroegboek ? ", vroegboek" : ""})`), h("dd", { class: "total" }, euro(nr.totaal)));
    box.append(dl, h("p", { class: "sub" },
      `Seizoen: ${r.seizoen || "geen (standaardprijs)"} · minimum ${r.min_nachten} nachten`,
      r.volledig_vooraf ? " · binnen 6 weken: één tarief, alles vooraf" : ""));
  }

  _renderBar() {
    const bar = this._bar;
    if (!bar) return;
    bar.textContent = "";
    bar.append(
      h("span", { class: "sub", style: "margin:0;flex:1" }, this._dirty ? "Niet-opgeslagen wijzigingen" : ""),
      h("button", { disabled: !this._dirty || this._busy, onclick: () => this._load() }, "Annuleren"),
      h("button", { class: "main", disabled: (!this._dirty && this._source === "ha") || this._busy, onclick: () => this._save() }, "Opslaan"));
  }
}

customElements.define("gastpagina-prijzen", GastpaginaPrijzen);

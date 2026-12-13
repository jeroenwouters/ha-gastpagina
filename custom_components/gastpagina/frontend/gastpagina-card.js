/*
 * Gastpagina: dashboard card for the owner.
 * Shows website requests waiting for a decision (Bevestigen / Weigeren) and the
 * coming stays. Data: websocket `gastpagina/overzicht` (admins only).
 * Guest text is untrusted: everything goes in with textContent, never innerHTML.
 */
const CARD_TYPE = "gastpagina-card";
const REFRESH_MS = 60000;

const fmtDay = new Intl.DateTimeFormat("nl-BE", {
  weekday: "short", day: "numeric", month: "short", year: "numeric",
});
const fmtShort = new Intl.DateTimeFormat("nl-BE", {
  weekday: "short", day: "numeric", month: "short",
});
const fmtTime = new Intl.DateTimeFormat("nl-BE", { hour: "2-digit", minute: "2-digit" });
const TARIFF = { flexibel: "flexibel", niet_annuleerbaar: "niet-annuleerbaar" };

function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === undefined || child === null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

function range(item, short = false) {
  const a = new Date(item.aankomst);
  const v = new Date(item.vertrek);
  const nights = item.nachten === 1 ? "1 nacht" : `${item.nachten} nachten`;
  const fmt = short && v - Date.now() < 300 * 86400000 ? fmtShort : fmtDay;
  return `${fmt.format(a)} → ${fmt.format(v)} · ${nights}`;
}

function expires(iso) {
  if (!iso) return "";
  const ms = new Date(iso) - Date.now();
  if (ms <= 0) return "vervalt zo";
  const hours = Math.floor(ms / 3600000);
  if (hours >= 1) return `vervalt over ${hours} u`;
  return `vervalt over ${Math.max(1, Math.round(ms / 60000))} min`;
}

function warnings(item) {
  const notes = item.let_op || [];
  return notes.length ? h("div", { class: "warn" }, `⚠ Let op: ${notes.join(" · ")}`) : null;
}

function euro(value) {
  const n = Number(value);
  if (!value || Number.isNaN(n)) return "";
  return n.toLocaleString("nl-BE", { style: "currency", currency: "EUR" });
}

const STYLE = `
  ha-card { padding: 16px; }
  .head { display: flex; align-items: baseline; justify-content: space-between; margin-bottom: 8px; }
  .title { font-size: 1.25em; font-weight: 500; }
  .sub { color: var(--secondary-text-color); font-size: 0.9em; }
  h3 { font-size: 0.8em; font-weight: 600; letter-spacing: .06em; text-transform: uppercase;
       color: var(--secondary-text-color); margin: 16px 0 8px; }
  .req { border: 1px solid var(--divider-color); border-left: 4px solid var(--warning-color, #ffa600);
         border-radius: 10px; padding: 12px; margin-bottom: 10px; }
  .name { font-weight: 600; font-size: 1.05em; }
  .row { margin-top: 4px; }
  .muted { color: var(--secondary-text-color); }
  .msg { margin-top: 8px; padding: 8px 10px; border-radius: 8px; white-space: pre-wrap;
         background: var(--secondary-background-color); font-style: italic; }
  .contact a { color: var(--primary-color); text-decoration: none; }
  .actions { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; align-items: center; }
  button { font: inherit; border-radius: 18px; padding: 7px 16px; cursor: pointer;
           border: 1px solid var(--divider-color); background: none; color: var(--primary-text-color); }
  button.ok { background: var(--success-color, #43a047); border-color: transparent; color: #fff; }
  button.no { color: var(--error-color, #db4437); border-color: var(--error-color, #db4437); }
  button.no.fill { background: var(--error-color, #db4437); color: #fff; }
  button:disabled { opacity: .5; cursor: default; }
  input { font: inherit; flex: 1 1 180px; padding: 7px 10px; border-radius: 8px;
          border: 1px solid var(--divider-color); background: var(--card-background-color);
          color: var(--primary-text-color); }
  .badge { display: inline-block; font-size: .75em; padding: 1px 8px; border-radius: 10px;
           background: var(--secondary-background-color); color: var(--secondary-text-color); }
  .stay { padding: 10px 0; border-top: 1px solid var(--divider-color); }
  .stay-top { display: flex; justify-content: space-between; gap: 8px; }
  .stay .actions { margin-top: 8px; }
  .paid { color: var(--success-color, #43a047); font-size: .9em; margin-top: 2px; }
  .warn { color: var(--warning-color, #e65100); font-size: .9em; margin-top: 4px; font-weight: 500; }
  .late { color: var(--error-color, #db4437); font-size: .9em; margin-top: 2px; font-weight: 500; }
  .stay .muted + .muted { font-size: .9em; }
  button.small { padding: 4px 12px; font-size: .9em; }
  .stay:first-of-type { border-top: none; }
  .empty { color: var(--secondary-text-color); padding: 4px 0; }
  .error { color: var(--error-color, #db4437); margin-top: 8px; }
`;

class GastpaginaCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._data = null;
    this._error = "";
    this._busy = new Set();
    this._asking = new Map(); // uid -> "bevestig" | "weiger"
    this._reasons = new Map();
    this._watched = undefined;
  }

  static getStubConfig() {
    return { titel: "Verhuur" };
  }

  setConfig(config) {
    this._config = { titel: "Verhuur", verblijven: true, ...config };
    this._render();
  }

  getCardSize() {
    return 3 + (this._data ? this._data.aanvragen.length * 3 : 0);
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    // Refetch when the integration's request counter changes (new, confirmed, expired).
    const id = Object.keys(hass.states).find(
      (e) => e.startsWith("sensor.") && e.includes("openstaande_aanvragen"),
    );
    const state = id ? hass.states[id].last_updated : null;
    if (first || state !== this._watched) {
      this._watched = state;
      this._load();
    }
  }

  connectedCallback() {
    this._timer = setInterval(() => this._load(), REFRESH_MS);
    if (this._hass) this._load();
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  async _load() {
    if (!this._hass) return;
    try {
      this._data = await this._hass.callWS({ type: "gastpagina/overzicht" });
      this._error = "";
    } catch (err) {
      this._error = err && err.code === "unauthorized"
        ? "Alleen beheerders zien de aanvragen."
        : `Kan de aanvragen niet lezen: ${(err && err.message) || err}`;
    }
    this._render();
  }

  async _decide(item, action) {
    const data = { booking: item.uid || item.titel };
    if (action === "weiger" || action === "annuleer") {
      const reason = (this._reasons.get(item.uid) || "").trim();
      if (reason) data.reden = reason;
    }
    if (action === "annuleer" && item.betaling && item.betaling.te_laat) {
      data.oorzaak = "niet_betaald";
    }
    this._busy.add(item.uid);
    this._render();
    try {
      await this._hass.callService("gastpagina", action, data);
      this._asking.delete(item.uid);
      this._reasons.delete(item.uid);
      this._error = "";
    } catch (err) {
      this._error = `Dat lukte niet: ${(err && err.message) || err}`;
    }
    this._busy.delete(item.uid);
    await this._load();
  }

  _ask(uid, action) {
    if (action) this._asking.set(uid, action);
    else this._asking.delete(uid);
    this._render();
  }

  _request(item) {
    const busy = this._busy.has(item.uid);
    const asking = this._asking.get(item.uid);
    const details = [
      item.personen ? `${item.personen} pers.` : "",
      TARIFF[item.tarief] || item.tarief,
      euro(item.bedrag),
      item.babybedje ? "babybedje" : "",
    ].filter(Boolean).join(" · ");
    let actions;
    if (asking === "bevestig") {
      actions = [
        h("span", { class: "muted" }, "Bevestigen en de betaalmail sturen?"),
        h("button", { class: "ok", disabled: busy, onclick: () => this._decide(item, "bevestig") },
          "Ja, bevestigen"),
        h("button", { disabled: busy, onclick: () => this._ask(item.uid) }, "Annuleer"),
      ];
    } else if (asking === "weiger") {
      const input = h("input", {
        placeholder: "Reden voor de gast (optioneel)",
        maxlength: "200",
        oninput: (e) => this._reasons.set(item.uid, e.target.value),
      });
      input.value = this._reasons.get(item.uid) || "";
      actions = [
        input,
        h("button", { class: "no fill", disabled: busy, onclick: () => this._decide(item, "weiger") },
          "Weigeren"),
        h("button", { disabled: busy, onclick: () => this._ask(item.uid) }, "Annuleer"),
      ];
    } else {
      actions = [
        h("button", { class: "ok", disabled: busy, onclick: () => this._ask(item.uid, "bevestig") },
          "Bevestigen"),
        h("button", { class: "no", disabled: busy, onclick: () => this._ask(item.uid, "weiger") },
          "Weigeren"),
        h("span", { class: "muted" }, expires(item.vervalt)),
      ];
    }
    return h("div", { class: "req" },
      h("div", { class: "name" }, item.naam),
      h("div", { class: "row" }, range(item)),
      details && h("div", { class: "row muted" }, details),
      h("div", { class: "row contact" },
        item.email && h("a", { href: `mailto:${item.email}` }, item.email),
        item.email && item.telefoon && " · ",
        item.telefoon && h("a", { href: `tel:${item.telefoon}` }, item.telefoon)),
      warnings(item),
      item.bericht && h("div", { class: "msg" }, item.bericht),
      h("div", { class: "actions" }, actions),
    );
  }

  _payment(pay) {
    if (!pay) return null;
    if (!pay.fase) return h("div", { class: "paid" }, "✓ Volledig betaald");
    const what = { voorschot: "Voorschot", volledig: "Volledig bedrag", saldo: "Saldo" }[pay.fase];
    const due = pay.termijn ? fmtShort.format(new Date(`${pay.termijn}T12:00:00`)) : "";
    const amount = pay.bedrag ? ` ${euro(pay.bedrag)}` : "";
    if (pay.te_laat) {
      return h("div", { class: "late" }, `⚠ ${what}${amount} niet ontvangen (termijn ${due})`);
    }
    return h("div", { class: "muted" },
      `${what}${amount} te betalen tegen ${due} · code werkt pas na volledige betaling`);
  }

  _stayActions(item) {
    const pay = item.betaling;
    const busy = this._busy.has(item.uid);
    const asking = this._asking.get(item.uid);
    if (asking === "annuleer") {
      const late = pay && pay.te_laat;
      const refund = !late && pay && Number(pay.betaald_bedrag) > 0
        ? `De gast krijgt ${euro(pay.betaald_bedrag)} terug.`
        : "";
      const question = late ? "Annuleren omdat er niet betaald is? De gast krijgt een mail."
        : `Annuleren en de gast mailen? ${refund}`;
      const input = h("input", {
        placeholder: "Reden voor de gast (optioneel)",
        maxlength: "200",
        oninput: (e) => this._reasons.set(item.uid, e.target.value),
      });
      input.value = this._reasons.get(item.uid) || "";
      input.dataset.uid = item.uid;
      return h("div", {},
        h("div", { class: "row muted" },
          item.email ? question : "Annuleren? De afspraak verdwijnt uit de kalender."),
        h("div", { class: "actions" },
          item.email && input,
          h("button", { class: "no fill", disabled: busy, onclick: () => this._decide(item, "annuleer") },
            "Ja, annuleren"),
          h("button", { disabled: busy, onclick: () => this._ask(item.uid) }, "Terug")));
    }
    if (asking === "betaald") {
      return h("div", { class: "actions" },
        h("span", { class: "muted" }, "Betaling ontvangen?"),
        h("button", { class: "ok", disabled: busy, onclick: () => this._decide(item, "betaald") },
          "Ja, betaald"),
        h("button", { disabled: busy, onclick: () => this._ask(item.uid) }, "Terug"));
    }
    const buttons = [];
    if (pay && pay.fase) {
      buttons.push(h("button", { class: "ok small", disabled: busy,
        onclick: () => this._ask(item.uid, "betaald") }, "Betaald"));
    }
    if (item.annuleerbaar) {
      buttons.push(h("button", { class: "no small", disabled: busy,
        onclick: () => this._ask(item.uid, "annuleer") }, "Annuleren"));
    }
    return buttons.length ? h("div", { class: "actions" }, buttons) : null;
  }

  _stay(item) {
    return h("div", { class: "stay" },
      h("div", { class: "stay-top" },
        h("div", {},
          h("div", {}, item.naam, item.personen ? ` · ${item.personen} pers.` : "",
            item.babybedje ? " · babybedje" : ""),
          h("div", { class: "muted" }, range(item, true)),
          this._payment(item.betaling),
          warnings(item)),
        h("div", { style: "text-align:right; white-space:nowrap" },
          item.bron && h("span", { class: "badge" }, item.bron),
          h("div", { class: "muted" }, fmtTime.format(new Date(item.aankomst))))),
      this._stayActions(item),
    );
  }

  _render() {
    if (!this._config) return;
    // Keep the focus (and caret) of a reason field across a re-render.
    const active = this.shadowRoot.activeElement;
    const focusUid = active && active.tagName === "INPUT" ? active.dataset.uid : null;

    const data = this._data;
    const requests = data ? data.aanvragen : [];
    const stays = data ? data.verblijven : [];
    const card = h("ha-card", {},
      h("div", { class: "head" },
        h("div", { class: "title" }, this._config.titel),
        data && h("div", { class: "sub" },
          requests.length === 1 ? "1 aanvraag" : `${requests.length} aanvragen`)),
      this._error && h("div", { class: "error" }, this._error),
      h("h3", {}, "Te bevestigen"),
      data && !requests.length && h("div", { class: "empty" }, "Geen openstaande aanvragen."),
      requests.map((item) => {
        const el = this._request(item);
        const input = el.querySelector("input");
        if (input) input.dataset.uid = item.uid;
        return el;
      }),
      this._config.verblijven && h("h3", {}, "Komende verblijven"),
      this._config.verblijven && data && !stays.length
        && h("div", { class: "empty" }, "Geen verblijven gepland."),
      this._config.verblijven && h("div", {}, stays.map((item) => this._stay(item))),
    );
    this.shadowRoot.replaceChildren(h("style", {}, STYLE), card);
    if (focusUid) {
      const input = this.shadowRoot.querySelector(`input[data-uid="${CSS.escape(focusUid)}"]`);
      if (input) {
        input.focus();
        input.setSelectionRange(input.value.length, input.value.length);
      }
    }
  }
}

if (!customElements.get(CARD_TYPE)) {
  customElements.define(CARD_TYPE, GastpaginaCard);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: CARD_TYPE,
    name: "Gastpagina: aanvragen en verblijven",
    description: "Bevestig of weiger aanvragen van de website en zie wie er komt.",
  });
}

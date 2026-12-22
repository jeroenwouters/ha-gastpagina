/* ’t Zeemonster — website behaviour: the peeking monster, the photo viewer and the booking request. */
(function () {
  "use strict";

  /* --- The monster peeks only in the illustration closest to the middle of the screen --- */
  function spots() {
    var els = document.querySelectorAll("[data-spot]");
    var mid = window.innerHeight / 2, best = null, bestD = Infinity;
    for (var i = 0; i < els.length; i++) {
      var r = els[i].getBoundingClientRect();
      if (r.bottom < 0 || r.top > window.innerHeight || r.height === 0) continue;
      var d = Math.abs((r.top + r.bottom) / 2 - mid);
      if (d < bestD) { bestD = d; best = els[i].getAttribute("data-spot"); }
    }
    if (!best) return;
    var mv = document.querySelectorAll("[data-mv]");
    for (var j = 0; j < mv.length; j++) {
      mv[j].style.opacity = mv[j].getAttribute("data-mv") === best ? "1" : "0";
    }
  }
  var ticking = false;
  function onScroll() {
    if (ticking) return;
    ticking = true;
    window.requestAnimationFrame(function () { ticking = false; spots(); });
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll);

  /* --- Photo viewer --- */
  var SETS = {
    gal: [
      { n: "05", src: "img/tafel-keuken.jpg", alt: "Keukenboog met de gedekte eettafel", cap: "Aan tafel, met de keuken erbij" },
      { n: "06", src: "img/kookeiland.jpg", alt: "Het eiken kookeiland onder de boog", cap: "Het kookeiland" },
      { n: "03", src: "img/zithoek.jpg", alt: "Leren bank, oranje fauteuil en een eiken salontafel", cap: "De zithoek, met de oranje fauteuil" },
      { n: "08", src: "img/tv-duin.jpg", alt: "Bank voor een tv met een duinbeeld", cap: "Het duin staat op de tv. Niet achter het raam." },
      { n: "02", src: "img/leefruimte.jpg", alt: "Overzicht van de leefruimte met eettafel en zithoek", cap: "De leefruimte in één keer" }
    ],
    slaap: [
      { n: "Slaapkamer · 1/3", src: "img/slaapkamer-1.jpg", alt: "Dubbel bed met ingebouwde kasten", cap: "De slaapkamer" },
      { n: "Slaapkamer · 2/3", src: "img/slaapkamer-2.jpg", alt: "De slaapkamer met dubbel bed en ingebouwde kasten", cap: "Een queensize bed, 160 cm breed." },
      { n: "Slaapkamer · 3/3", src: "img/slaapkamer-3.jpg", alt: "Kussens en dekbed van dichtbij", cap: "Het bed, van dichtbij" }
    ],
    ruimte: [
      { n: "Slaapruimte · 1/3", src: "img/slaapruimte-1.jpg", alt: "Grenen stapelbed met geruit beddengoed", cap: "Een stapelbed. Boven of onder, jullie kiezen." },
      { n: "Slaapruimte · 2/3", src: "img/slaapruimte-2.jpg", alt: "Stapelbed naast de deur en een smalle binnenruit", cap: "Compact, met ventilatie." },
      { n: "Slaapruimte · 3/3", src: "img/slaapruimte-3.jpg", alt: "Stapelbed met de smalle binnenruit ernaast", cap: "Geen raam naar buiten." }
    ],
    bad: [
      { n: "Badkamer · 1/3", src: "img/badkamer-1.jpg", alt: "Waskom voor terracotta tegels en een verlichte ronde spiegel", cap: "De ronde spiegel" },
      { n: "Badkamer · 2/3", src: "img/badkamer-2.jpg", alt: "Badkamer met waskom en inloopdouche", cap: "Waskom en douche" },
      { n: "Badkamer · 3/3", src: "img/badkamer-3.jpg", alt: "Inloopdouche", cap: "De inloopdouche" }
    ]
  };
  var viewer = document.querySelector(".zm-viewer");
  var current = { set: "gal", i: 0 }, opener = null;
  function part(name) { return viewer.querySelector('[data-viewer="' + name + '"]'); }
  function show() {
    var photo = SETS[current.set][current.i];
    part("n").textContent = photo.n;
    part("cap").textContent = photo.cap;
    part("img").src = photo.src;
    part("img").alt = photo.alt;
  }
  function open(set, i, from) {
    current = { set: set, i: i };
    opener = from;
    show();
    viewer.hidden = false;
    part("close").focus();
  }
  function close() {
    viewer.hidden = true;
    if (opener) opener.focus();
  }
  function step(delta) {
    var n = SETS[current.set].length;
    current.i = (current.i + delta + n) % n;
    show();
  }
  if (viewer) {
    document.querySelectorAll("[data-set]").forEach(function (button) {
      button.addEventListener("click", function () {
        open(button.getAttribute("data-set"), Number(button.getAttribute("data-photo")) || 0, button);
      });
    });
    part("close").addEventListener("click", close);
    part("prev").addEventListener("click", function () { step(-1); });
    part("next").addEventListener("click", function () { step(1); });
    document.addEventListener("keydown", function (e) {
      if (viewer.hidden) return;
      if (e.key === "Escape") close();
      else if (e.key === "ArrowLeft") step(-1);
      else if (e.key === "ArrowRight") step(1);
    });
  }

  /* --- Booking request --- */
  /* Same server by default; a copy of the site on its own domain names its Home
     Assistant in <meta name="gastpagina-api" content="https://home.example.be">. */
  var apiMeta = document.querySelector('meta[name="gastpagina-api"]');
  var API = (apiMeta ? apiMeta.content.replace(/\/+$/, "") : "") + "/api/gastpagina/";
  var form = document.getElementById("aanvraag");
  if (!form) { spots(); return; }
  var info = null, priced = false, sending = false;
  var captcha = null, captchaToken = ""; // Cloudflare Turnstile, when verhuur: turnstile is set
  var submit = form.querySelector("[data-submit]");
  var msgDates = form.querySelector('[data-msg="datums"]');
  var msgForm = form.querySelector('[data-msg="form"]');
  var priceBox = form.querySelector("[data-price]");
  var contact = form.querySelector("[data-contact]");
  var ERRORS = {
    bezet: "Die nachten zijn helaas al bezet. Kies andere data.",
    te_kort: "Dat verblijf is te kort voor die periode.",
    personen: "Er kunnen hoogstens vier gasten logeren.",
    te_ver: "Zo ver vooruit kun je nog niet boeken.",
    verleden: "Die datum is al voorbij.",
    te_laat: "Zo kort op voorhand kunnen we niet meer bevestigen. Bel of mail ons even.",
    aankomstdag: "Op die dag kun je niet aankomen.",
    vertrekdag: "Op die dag kun je niet vertrekken.",
    tarief: "Dat tarief bieden we niet aan. Kies het flexibele tarief.",
    datums: "Kies een vertrek na je aankomst.",
    te_veel_aanvragen: "Er staat al een aanvraag van jou open, of er kwamen net te veel aanvragen binnen. Probeer het later opnieuw of mail ons.",
    niet_beschikbaar: "Boeken lukt nu even niet online. Probeer het later opnieuw of mail ons.",
    controle: "De controle tegen spam lukte niet. Probeer het opnieuw, of mail ons.",
    geen_prijs: "Voor die periode hebben we nog geen prijs. Stuur gerust een aanvraag."
  };
  var FIELDS = { naam: "Vul je naam in.", email: "Kijk je e-mailadres na.", telefoon: "Kijk je telefoonnummer na." };
  var DAYS = { ma: "maandag", di: "dinsdag", wo: "woensdag", "do": "donderdag", vr: "vrijdag", za: "zaterdag", zo: "zondag" };
  var RATES = {
    flexibel: { name: "Flexibel", text: "Je betaalt 30 % voorschot. Plannen gewijzigd? Tot 6 weken voor aankomst annuleer je zonder extra kosten, alleen het voorschot houden we dan." },
    niet_annuleerbaar: { name: "Niet-annuleerbaar", text: "Je betaalt alles in één keer bij de boeking, aan de laagste prijs. Annuleren of verzetten kan bij dit tarief niet." }
  };
  var rate = "flexibel";
  var missingDates = null; // set by the calendar

  function dayList(days) {
    var names = days.map(function (d) { return DAYS[d] || d; });
    return names.length > 1 ? names.slice(0, -1).join(", ") + " of " + names[names.length - 1] : names[0];
  }
  /* The server's error, with the allowed days when it names them. */
  function errorText(body) {
    body = body || {};
    if (body.error === "aankomstdag" && body.aankomstdagen) return "In die periode kun je alleen op " + dayList(body.aankomstdagen) + " aankomen.";
    if (body.error === "vertrekdag" && body.vertrekdagen) return "In die periode kun je alleen op " + dayList(body.vertrekdagen) + " vertrekken.";
    return ERRORS[body.error] || ERRORS.niet_beschikbaar;
  }

  function say(el, text, kind) { el.textContent = text || ""; el.setAttribute("data-kind", kind || ""); }
  function euro(v) {
    var n = Math.abs(Number(v)), cents = Math.round(n * 100) % 100 ? 2 : 0; // € 403,20, not € 403,2
    return (v < 0 ? "− € " : "€ ") + n.toLocaleString("nl-BE", { minimumFractionDigits: cents, maximumFractionDigits: 2 });
  }
  function value(name) { return (form.elements[name].value || "").trim(); }
  function nightsFree(a, b) {
    if (!info) return true;
    return !info.bezet.some(function (r) { return r[0] < b && a < r[1]; });
  }
  function setButton(text) { submit.firstChild.nodeValue = text + " "; }
  function reset() {
    priced = false;
    rate = "flexibel";
    priceBox.hidden = true;
    contact.hidden = true;
    setButton("Reserveren");
    say(msgForm, "");
  }

  fetch(API + "beschikbaarheid", { headers: { Accept: "application/json" } })
    .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
    .then(function (data) {
      info = data;
      if (data.turnstile) loadCaptcha(data.turnstile);
      if (data.contact_email) { // the address set in verhuur: contact_email
        document.querySelectorAll("[data-email]").forEach(function (a) {
          a.href = "mailto:" + data.contact_email;
          a.textContent = data.contact_email;
        });
      }
      if (data.contact_whatsapp) { // the number set in verhuur: contact_whatsapp
        document.querySelectorAll("[data-whatsapp]").forEach(function (a) {
          a.href = "https://wa.me/" + data.contact_whatsapp + "?text=" +
            encodeURIComponent("Hallo, ik heb een vraag over ’t Zeemonster.");
        });
      }
      form.elements.aankomst.min = data.van;
      form.elements.vertrek.min = data.van;
      form.elements.aankomst.max = data.tot;
      form.elements.vertrek.max = data.tot;
      var rules = "Inchecken vanaf " + data.inchecken + ", uitchecken tot " + data.uitchecken +
        ". Minimum " + data.min_nachten + " nachten";
      var seasons = data.seizoenen || [];
      if (seasons.some(function (s) { return s.min_nachten; })) rules += ", in sommige periodes langer";
      if (seasons.some(function (s) { return s.aankomstdagen; })) rules += ". In sommige periodes kom je op een vaste dag aan";
      if (seasons.some(function (s) { return s.kort_vanaf_dagen != null; })) rules += ". Kort voor aankomst kan een korter verblijf soms toch";
      document.querySelectorAll("[data-rules]").forEach(function (el) { el.textContent = rules + "."; });
      if (data.dagen && data.regels) calendar(data);
    })
    .catch(function () { say(msgDates, ERRORS.niet_beschikbaar, "fout"); });

  /* --- Availability calendar: the server says per day whether the night is free,
     whether a stay can start and which rules hold; a departure is valid when it keeps
     to the arrival day's rules and every night in between is free. --- */
  var MONTHS = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"];
  var WD = ["zo", "ma", "di", "wo", "do", "vr", "za"];
  function iso2utc(s) { var p = s.split("-"); return Date.UTC(+p[0], +p[1] - 1, +p[2]); }
  function utc2iso(t) { return new Date(t).toISOString().slice(0, 10); }
  function addDays(s, n) { return utc2iso(iso2utc(s) + n * 864e5); }
  function diff(a, b) { return Math.round((iso2utc(b) - iso2utc(a)) / 864e5); }
  function weekday(s) { return WD[new Date(iso2utc(s)).getUTCDay()]; }
  function nice(s) {
    var d = new Date(iso2utc(s));
    return DAYS[WD[d.getUTCDay()]] + " " + d.getUTCDate() + " " + MONTHS[d.getUTCMonth()];
  }

  function shortDay(s) {
    var d = new Date(iso2utc(s));
    return WD[d.getUTCDay()] + " " + d.getUTCDate() + " " + (d.getUTCMonth() === 2 ? "mrt" : MONTHS[d.getUTCMonth()].slice(0, 3));
  }

  /* How long: the guest picks a kind of stay and then only the arrival day, or both days
     themselves. `day` is the fixed arrival weekday; a weekend grows to the minimum stay. */
  var STAYS = {
    weekend: { name: "Weekend", sub: "vanaf vrijdag", one: "weekend", day: "vr", nights: function (min) { return min <= 3 ? Math.max(2, min) : 0; } },
    midweek: { name: "Midweek", sub: "ma tot vr", one: "midweek", day: "ma", nights: function (min) { return min <= 4 ? 4 : 0; } },
    week: { name: "Week", sub: "7 nachten", one: "week", nights: function (min) { return min <= 7 ? 7 : 0; } },
    zelf: { name: "Zelf kiezen", sub: "vrije data" }
  };

  function calendar(data) {
    var days = data.dagen, first = data.van, count = days.nacht_vrij.length;
    var start = null, end = null, view = first.slice(0, 7);
    var kind = "zelf", step = "aankomst"; // step: aankomst, vertrek, or "" once both are known
    var box = document.createElement("div");
    box.className = "zm-cal";
    box.innerHTML =
      '<fieldset class="zm-stays"><legend>Hoe lang blijf je?</legend><div>' + Object.keys(STAYS).map(function (k) {
        return '<label class="zm-stay"><input type="radio" name="duur" value="' + k + '"' + (k === kind ? " checked" : "") + ">" +
          "<strong>" + STAYS[k].name + "</strong><span>" + STAYS[k].sub + "</span></label>";
      }).join("") + "</div></fieldset>" +
      '<div class="zm-dates">' + ["aankomst", "vertrek"].map(function (k) {
        return '<button type="button" class="zm-date" data-date="' + k + '"><span>' + (k === "aankomst" ? "Aankomst" : "Vertrek") +
          "</span><strong></strong></button>";
      }).join("") + "</div>" +
      '<p class="zm-cal-tip" data-cal="tip" aria-live="polite"></p>' +
      '<div class="zm-cal-body"><div class="zm-cal-head"><button type="button" class="zm-cal-nav" data-cal="prev" aria-label="Vorige maand">‹</button>' +
      '<button type="button" class="zm-cal-nav" data-cal="next" aria-label="Volgende maand">›</button></div>' +
      '<div class="zm-cal-months" data-cal="months"></div></div>' +
      '<div class="zm-cal-legend" aria-hidden="true"><span><i class="lg-can"></i><span data-cal="can"></span></span>' +
      '<span><i class="lg-busy"></i>Bezet</span><span><i class="lg-no"></i><span data-cal="no"></span></span>' +
      '<span data-cal="mine"><i class="lg-sel"></i>Jouw verblijf</span></div>' +
      '<div class="zm-cal-foot"><button type="button" class="zm-cal-link" data-cal="clear">Data wissen</button></div>';
    var grid = form.querySelector(".zm-form-grid");
    grid.parentNode.insertBefore(box, grid);
    [form.elements.aankomst, form.elements.vertrek].forEach(function (input) {
      input.closest("label").hidden = true;
    });
    grid.classList.add("zm-form-grid-1");
    function part(name) { return box.querySelector('[data-cal="' + name + '"]'); }
    var months = part("months"), tip = part("tip");

    function idx(s) { return diff(first, s); }
    function rule(s) { return data.regels[days.regel[idx(s)]]; }
    function nightFree(s) { var i = idx(s); return i >= 0 && i < count && days.nacht_vrij[i] === "1"; }
    function canArrive(s) { var i = idx(s); return i >= 0 && i < count && days.aankomst[i] === ""; }
    function blocked(a, b) {
      for (var d = a; d < b; d = addDays(d, 1)) if (!nightFree(d)) return true;
      return false;
    }
    /* Why a stay from `a` to `b` does not work, or "" if it does. */
    function departWhy(a, b) {
      var r = rule(a), n = diff(a, b);
      if (blocked(a, b)) return "Er zit een bezette nacht tussen. Kies een vroeger vertrek of een andere aankomst.";
      if (n < r.min_nachten) return "Vanaf " + nice(a) + " blijf je minstens " + r.min_nachten + " nachten.";
      if (n > 60) return "Voor een verblijf van meer dan 60 nachten mail je ons best even.";
      if (r.vertrekdagen && r.vertrekdagen.indexOf(weekday(b)) < 0) return "In die periode vertrek je op " + dayList(r.vertrekdagen) + ".";
      return "";
    }
    /* The departure of the chosen kind of stay when it starts on `s`, or null if it does not fit. */
    function fixedEnd(s) {
      var k = STAYS[kind];
      if (!k.nights || !canArrive(s) || (k.day && weekday(s) !== k.day)) return null;
      var n = k.nights(rule(s).min_nachten), b = n && addDays(s, n);
      return b && departWhy(s, b) === "" ? b : null;
    }
    /* With both dates known a tap changes the stay: [arrival, departure, kind of stay], or
       null if it cannot. A departure of null means a new stay starts on `d`. */
    function change(d) {
      if (d === start || d === end) return null;
      var other = fixedEnd(d);
      if (STAYS[kind].day && other) return [d, other, kind]; // another weekend or midweek
      if (d > start && departWhy(start, d) === "") return [start, d, "zelf"];
      if (d < start && canArrive(d) && departWhy(d, end) === "") return [d, end, "zelf"];
      if (canArrive(d) && (d < start || blocked(start, d))) return other ? [d, other, kind] : [d, null, "zelf"];
      return null;
    }
    function selectable(d) {
      if (step === "") return !!change(d);
      if (kind !== "zelf") return !!fixedEnd(d);
      if (step === "vertrek") return d > start && departWhy(start, d) === "";
      return canArrive(d);
    }
    function arriveWhy(s) {
      var why = days.aankomst[idx(s)], r = rule(s), k = STAYS[kind];
      if (why === "bezet") return "De nacht van " + nice(s) + " is al bezet.";
      if (why === "te_laat") return ERRORS.te_laat;
      if (k.day && weekday(s) !== k.day) return "Een " + k.one + " start op " + DAYS[k.day] + ". Andere dagen? Kies ‘Zelf kiezen’.";
      if (why === "aankomstdag") return "In die periode kom je aan op " + dayList(r.aankomstdagen || []) + (r.min_nachten >= 7 ? " en verblijf je per week." : ".");
      if (k.nights && !k.nights(r.min_nachten)) return "In die periode blijf je minstens " + r.min_nachten + " nachten. Kies een langer verblijf.";
      if (why === "te_kort") return "Vanaf " + nice(s) + " past geen verblijf van " + r.min_nachten + " nachten meer" +
        (r.vertrekdagen ? " met vertrek op " + dayList(r.vertrekdagen) : "") + " vóór de volgende bezette nacht.";
      if (k.nights) return "Vanaf " + nice(s) + " past er geen " + k.one + ". Kies een andere dag of ‘Zelf kiezen’.";
      return "";
    }
    function visible(d) { return d.slice(0, 7) >= view && d.slice(0, 7) <= monthAdd(view, perView() - 1); }
    /* The first day a stay of this kind can start, from the shown month on. */
    function firstArrival() {
      var from = view + "-01";
      for (var i = Math.max(0, idx(from)); i < count; i++) {
        var d = addDays(first, i);
        if (kind === "zelf" ? canArrive(d) : fixedEnd(d)) return d;
      }
      return null;
    }
    /* Fixed arrival days that hold in the shown months, e.g. ["za"] in summer. */
    function fixedDays() {
      for (var i = 0; i < count; i++) {
        if (days.aankomst[i] === "aankomstdag" && visible(addDays(first, i))) return data.regels[days.regel[i]].aankomstdagen;
      }
      return null;
    }
    function hint() {
      var k = STAYS[kind], r;
      tip.textContent = "";
      if (step === "") {
        var n = diff(start, end);
        say(tip, n + (n === 1 ? " nacht" : " nachten") + ", prijs onderaan. Wijzigen? Tik op een andere dag.", "ok");
      } else if (step === "vertrek") {
        r = rule(start);
        say(tip, "Tik nu op je vertrekdag. Je blijft minstens " + r.min_nachten + (r.min_nachten === 1 ? " nacht" : " nachten") +
          (r.vertrekdagen ? " en vertrekt op " + dayList(r.vertrekdagen) : "") + ".");
      } else {
        var next = firstArrival(), fixed = kind === "zelf" && fixedDays();
        if (next && visible(next)) {
          say(tip, k.day ? "Tik op de " + DAYS[k.day] + " dat je aankomt." : "Tik op de dag dat je aankomt." +
            (fixed ? " In sommige weken kan dat alleen op " + dayList(fixed) + "." : ""));
        } else {
          say(tip, (kind === "zelf" ? "Hier kun je niet aankomen. " : "Hier is geen " + k.one + " vrij. ") + (next ? "" : "Probeer een vroegere maand of een andere duur."));
          if (next) {
            var jump = document.createElement("button");
            jump.type = "button";
            jump.className = "zm-cal-link";
            jump.textContent = "Ga naar " + nice(next) + " →";
            jump.addEventListener("click", function () { view = next.slice(0, 7); draw(); });
            tip.appendChild(jump);
          }
        }
      }
    }
    function fields() {
      box.querySelectorAll("[data-date]").forEach(function (b) {
        var name = b.getAttribute("data-date"), day = name === "aankomst" ? start : end;
        b.lastChild.textContent = day ? shortDay(day) : name === step ? "Kies een dag" : kind === "zelf" ? "Daarna" : "Volgt vanzelf";
        b.classList.toggle("is-active", name === step);
        b.classList.toggle("is-empty", !day && name !== step);
        if (name === step) b.setAttribute("aria-current", "step"); else b.removeAttribute("aria-current");
      });
      part("can").textContent = step === "vertrek" ? "Vertrek mogelijk" : step ? "Aankomst mogelijk" : "Wijzigen mogelijk";
      part("no").textContent = step === "vertrek" ? "Geen vertrek" : step ? "Geen aankomst" : "Niet mogelijk";
      part("mine").hidden = !start;
      part("clear").hidden = !start;
    }
    /* Dates changed: pass them to the form and ask the price once both are known. */
    function setDates(a, b) {
      start = a; end = b;
      step = !a ? "aankomst" : b ? "" : "vertrek";
      form.elements.aankomst.value = a || "";
      form.elements.vertrek.value = b || "";
      reset();
      asked++; // a price still on its way is for the old dates
      submit.disabled = false;
      say(msgDates, "");
      draw();
      if (a && b) showPrice(false);
    }
    function monthAdd(ym, n) {
      var y = +ym.slice(0, 4), m = +ym.slice(5, 7) - 1 + n;
      y += Math.floor(m / 12); m = ((m % 12) + 12) % 12;
      return y + "-" + (m < 9 ? "0" : "") + (m + 1);
    }
    function perView() { return box.clientWidth >= 600 ? 2 : 1; }
    var lastMonth = addDays(first, count).slice(0, 7);

    function draw() {
      var active = document.activeElement, focused = months.contains(active) ? active.getAttribute("data-day") : null;
      months.textContent = "";
      for (var m = 0; m < perView(); m++) {
        var ym = monthAdd(view, m);
        if (ym > lastMonth) break;
        var wrap = document.createElement("div"), title = document.createElement("p"), table = document.createElement("div");
        wrap.className = "zm-cal-month";
        title.className = "zm-cal-title";
        title.textContent = MONTHS[+ym.slice(5, 7) - 1] + " " + ym.slice(0, 4);
        table.className = "zm-cal-grid";
        ["ma", "di", "wo", "do", "vr", "za", "zo"].forEach(function (w) {
          var h = document.createElement("span"); h.className = "zm-cal-wd"; h.textContent = w; table.appendChild(h);
        });
        var d1 = ym + "-01", offset = (new Date(iso2utc(d1)).getUTCDay() + 6) % 7;
        for (var e = 0; e < offset; e++) table.appendChild(document.createElement("span"));
        for (var d = d1; d.slice(0, 7) === ym; d = addDays(d, 1)) table.appendChild(cell(d));
        wrap.appendChild(title); wrap.appendChild(table);
        months.appendChild(wrap);
      }
      part("prev").disabled = view <= first.slice(0, 7);
      part("next").disabled = monthAdd(view, perView() - 1) >= lastMonth;
      fields();
      hint();
      var again = focused && months.querySelector('[data-day="' + focused + '"]');
      if (again) again.focus({ preventScroll: true }); // redrawn: keep the keyboard where it was
    }
    function cell(d) {
      var b = document.createElement("button"), i = idx(d);
      b.type = "button";
      b.textContent = String(+d.slice(8));
      b.className = "zm-day";
      b.setAttribute("data-day", d);
      if (i < 0 || i > count) { b.disabled = true; b.className += " is-out"; return b; }
      var label = nice(d);
      if (selectable(d)) { b.className += " is-can"; label += step === "vertrek" ? ", vertrek kan" : step ? ", aankomst kan" : ", wijzigen kan"; }
      else if (i < count && !nightFree(d)) { b.className += " is-busy"; label += ", bezet"; }
      else { b.className += " is-no"; label += step === "vertrek" ? ", geen vertrek" : step ? ", geen aankomst" : ", niet mogelijk"; }
      if (d === start) { b.className += " is-start"; label = nice(d) + ", je aankomst"; }
      else if (d === end) { b.className += " is-end"; label = nice(d) + ", je vertrek"; }
      else if (end && d > start && d < end) b.className += " is-in";
      b.setAttribute("aria-label", label);
      b.setAttribute("aria-pressed", start && (d === start || d === end) ? "true" : "false");
      return b;
    }
    function setKind(k) {
      kind = k;
      box.querySelector('[name="duur"][value="' + k + '"]').checked = true;
    }
    function pick(d) {
      var why;
      if (step === "") {
        var to = change(d);
        if (to) { setKind(to[2]); setDates(to[0], to[1]); return; }
        if (d === start || d === end) return;
        draw();
        say(tip, d > start && !blocked(start, d) ? departWhy(start, d) : arriveWhy(d), "fout");
        return;
      }
      if (kind === "zelf" && step === "vertrek" && d > start) {
        why = departWhy(start, d);
        if (why === "") { setDates(start, d); return; }
        // Past a busy night only a new arrival makes sense; otherwise say what is wrong.
        if (!blocked(start, d) || !canArrive(d)) { draw(); say(tip, why, "fout"); return; }
      }
      if (step === "vertrek" && d === start) { if (!end) setDates(null, null); return; }
      if (idx(d) >= count) return;
      if (kind !== "zelf" ? !fixedEnd(d) : !canArrive(d)) { draw(); say(tip, arriveWhy(d), "fout"); return; }
      if (kind !== "zelf") { setDates(d, fixedEnd(d)); return; }
      // Only the arrival changes: keep the departure when it still fits.
      var keep = end && d < end && departWhy(d, end) === "";
      setDates(d, keep ? end : null);
    }
    months.addEventListener("click", function (e) {
      var b = e.target.closest("[data-day]");
      if (b && !b.disabled) pick(b.getAttribute("data-day"));
    });
    /* Show the stay a click would give. */
    function preview(e) {
      var b = e.target.closest("[data-day]"), over = b && b.getAttribute("data-day"), a = null, z = null;
      if (step && over && !b.disabled && selectable(over)) {
        if (kind !== "zelf") { a = over; z = fixedEnd(over); }
        else if (step === "vertrek") { a = start; z = over; }
      }
      months.querySelectorAll("[data-day]").forEach(function (c) {
        var d = c.getAttribute("data-day");
        c.classList.toggle("is-hover", !!a && d >= a && d <= z);
      });
    }
    if (window.matchMedia("(hover: hover)").matches) {
      months.addEventListener("mouseover", preview);
      months.addEventListener("mouseleave", preview);
    }
    box.querySelectorAll('[name="duur"]').forEach(function (input) {
      input.addEventListener("change", function () {
        if (!input.checked) return;
        kind = input.value;
        if (kind === "zelf") { draw(); return; } // dates already chosen stay
        var b = start && fixedEnd(start);
        setDates(b ? start : null, b || null);
      });
    });
    box.querySelector('[data-date="aankomst"]').addEventListener("click", function () { step = "aankomst"; draw(); });
    box.querySelector('[data-date="vertrek"]').addEventListener("click", function () {
      if (!start) { draw(); say(tip, "Kies eerst je aankomstdag.", "fout"); return; }
      setKind("zelf"); // another departure than the fixed one
      step = "vertrek";
      draw();
    });
    part("prev").addEventListener("click", function () { view = monthAdd(view, -1); draw(); });
    part("next").addEventListener("click", function () { view = monthAdd(view, 1); draw(); });
    part("clear").addEventListener("click", function () { setDates(null, null); });
    var shown = perView();
    window.addEventListener("resize", function () { if (perView() !== shown) { shown = perView(); draw(); } });
    draw();
    /* For the rest of the form: point at the calendar when the dates are missing. */
    missingDates = function () {
      say(tip, start ? "Kies nog je vertrekdag." : "Kies eerst je aankomstdag.", "fout");
      box.querySelector(".zm-dates").scrollIntoView({ block: "center" });
      box.querySelector('[data-date="' + (start ? "vertrek" : "aankomst") + '"]').focus({ preventScroll: true });
    };
  }

  ["aankomst", "vertrek", "personen"].forEach(function (name) {
    form.elements[name].addEventListener("change", function () {
      if (name === "aankomst" && value("aankomst")) {
        form.elements.vertrek.min = value("aankomst");
        if (value("vertrek") && value("vertrek") <= value("aankomst")) form.elements.vertrek.value = "";
      }
      reset();
      var a = value("aankomst"), b = value("vertrek");
      if (a && b && !nightsFree(a, b)) say(msgDates, ERRORS.bezet, "fout");
      else if (a && b && b > a) showPrice(false); // the price follows dates and guests at once
      else say(msgDates, "");
    });
  });

  function checkDates() {
    var a = value("aankomst"), b = value("vertrek");
    if ((!a || !b) && missingDates) { missingDates(); return false; }
    if (!a || !b) { say(msgDates, "Kies je aankomst en vertrek.", "fout"); return false; }
    if (b <= a) { say(msgDates, ERRORS.datums, "fout"); return false; }
    if (!nightsFree(a, b)) { say(msgDates, ERRORS.bezet, "fout"); return false; }
    return true;
  }

  /* Two rates side by side; the guest picks one, flexible by default. */
  function rateChoice(rates) {
    var box = document.createElement("fieldset");
    box.className = "zm-rates";
    var legend = document.createElement("legend");
    legend.textContent = "Kies je tarief";
    box.appendChild(legend);
    ["flexibel", "niet_annuleerbaar"].forEach(function (key) {
      var r = rates[key];
      if (!r) return;
      var label = document.createElement("label"), input = document.createElement("input");
      var head = document.createElement("span"), name = document.createElement("strong"), amount = document.createElement("strong");
      var text = document.createElement("span");
      label.className = "zm-rate";
      input.type = "radio"; input.name = "tarief"; input.value = key; input.checked = key === rate;
      input.addEventListener("change", function () { if (input.checked) rate = key; });
      head.className = "zm-rate-head";
      name.textContent = RATES[key].name;
      amount.textContent = euro(r.totaal);
      head.appendChild(name); head.appendChild(amount);
      text.className = "zm-rate-text";
      text.textContent = RATES[key].text;
      if (key === "niet_annuleerbaar" && r.korting_pct) {
        text.textContent = r.korting_pct + (r.vroegboek ? " % vroegboekkorting. " : " % korting. ") + text.textContent;
      }
      if (key === "niet_annuleerbaar" && r.actiekorting) {
        text.textContent = "Inclusief " + euro(r.actiekorting) + " actiekorting. " + text.textContent;
      }
      label.appendChild(input); label.appendChild(head); label.appendChild(text);
      box.appendChild(label);
    });
    return box;
  }

  /* The price as soon as dates and guests are known; `focus` moves on to the name field. */
  var asked = 0;
  function showPrice(focus) {
    var q = "aankomst=" + value("aankomst") + "&vertrek=" + value("vertrek") + "&personen=" + value("personen");
    var mine = ++asked;
    submit.disabled = true;
    return fetch(API + "prijs?" + q, { headers: { Accept: "application/json" } })
      .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
      .then(function (res) {
        if (mine !== asked) return; // dates or guests changed meanwhile
        if (!res.ok && res.body.error !== "geen_prijs") { say(msgDates, errorText(res.body), "fout"); return; }
        var n = res.ok ? res.body.nachten : 0;
        say(msgDates, (n ? n + (n === 1 ? " nacht" : " nachten") + ", vrij. " : "Vrij. ") + "Vul je gegevens in en klik op Reserveren.", "ok");
        priceBox.textContent = "";
        if (res.ok) {
          var p = res.body, dl = document.createElement("dl");
          var totalOnly = !!info && info.toon_opsplitsing === false; // all-in price, no breakdown
          if (!totalOnly) [["Verblijf, " + p.nachten + (p.nachten === 1 ? " nacht" : " nachten"), p.logies],
           ["Actiekorting", p.actiekorting ? -p.actiekorting : 0],
           ["Extra gasten", p.extra_gasten],
           ["Weekkorting", p.weekkorting ? -p.weekkorting : 0],
           ["Schoonmaak", p.schoonmaak],
           ["Toeristenbelasting", p.toeristenbelasting]].forEach(function (row) {
            if (!row[1] && row[0].indexOf("Verblijf") !== 0) return; // all-in: no empty rows
            var dt = document.createElement("dt"), dd = document.createElement("dd");
            dt.textContent = row[0]; dd.textContent = euro(row[1]); dl.appendChild(dt); dl.appendChild(dd);
          });
          var dt = document.createElement("dt"), dd = document.createElement("dd");
          dt.textContent = totalOnly
            ? "Totaal voor " + p.nachten + (p.nachten === 1 ? " nacht" : " nachten") + (p.tarieven ? ", flexibel" : "") + ", alles inbegrepen"
            : p.tarieven ? "Totaal flexibel (indicatief)" : "Totaal (indicatief)";
          dd.textContent = euro(p.totaal);
          dt.className = dd.className = "zm-total"; dl.appendChild(dt); dl.appendChild(dd);
          priceBox.appendChild(dl);
          if (totalOnly && p.actiekorting) {
            var promo = document.createElement("p");
            promo.className = "zm-promo";
            promo.style.cssText = "margin:8px 0 0;font-size:14px;line-height:1.45;color:#B4490C;font-weight:600";
            promo.textContent = "Inclusief " + euro(p.actiekorting) + " actiekorting.";
            priceBox.appendChild(promo);
          }
          if (p.tarieven) priceBox.appendChild(rateChoice(p.tarieven));
          else rate = "flexibel";
          if (p.volledig_vooraf) {
            var note = document.createElement("p");
            note.style.cssText = "margin:12px 0 0;font-size:14px;line-height:1.45;color:#3B4954";
            note.textContent = "Je komt al binnen 6 weken, dus je betaalt het volledige bedrag na onze bevestiging. Annuleren kan dan helaas niet meer kosteloos.";
            priceBox.appendChild(note);
          }
          priceBox.hidden = false;
        }
        contact.hidden = false;
        priced = true;
        if (focus) form.elements.naam.focus();
      })
      .catch(function () { if (mine === asked) say(msgDates, ERRORS.niet_beschikbaar, "fout"); })
      .then(function () { if (mine === asked) submit.disabled = false; });
  }

  function loadCaptcha(siteKey) {
    var box = document.createElement("div");
    box.setAttribute("data-turnstile", "");
    box.style.minHeight = "0";
    submit.parentNode.insertBefore(box, submit);
    var script = document.createElement("script");
    script.src = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    script.onload = function () {
      captcha = window.turnstile.render(box, {
        sitekey: siteKey,
        language: "nl",
        appearance: "interaction-only",
        callback: function (token) { captchaToken = token; },
        "expired-callback": function () { captchaToken = ""; },
        "error-callback": function () { captchaToken = ""; }
      });
    };
    document.head.appendChild(script);
  }

  function resetCaptcha() {
    captchaToken = "";
    if (captcha !== null && window.turnstile) window.turnstile.reset(captcha);
  }

  function send() {
    var missing = ["naam", "email", "telefoon"].filter(function (n) { return !form.elements[n].checkValidity() || !value(n); });
    if (missing.length) { say(msgForm, FIELDS[missing[0]], "fout"); form.elements[missing[0]].focus(); return; }
    if (info && info.turnstile && !captchaToken) {
      say(msgForm, "Nog even: we controleren of je geen robot bent. Probeer zo opnieuw.");
      return;
    }
    sending = true;
    submit.disabled = true;
    say(msgForm, "Even geduld…");
    var body = {
      naam: value("naam"), email: value("email"), telefoon: value("telefoon"),
      personen: Number(value("personen")), aankomst: value("aankomst"), vertrek: value("vertrek"),
      bericht: form.elements.bericht.value, website: form.elements.website.value,
      babybedje: form.elements.babybedje.checked,
      tarief: rate,
      turnstile: captchaToken
    };
    fetch(API + "aanvraag", {
      method: "POST",
      // text/plain keeps this a simple request: no CORS preflight when the site is elsewhere.
      headers: { "Content-Type": "text/plain;charset=UTF-8", Accept: "application/json" },
      body: JSON.stringify(body)
    })
      .then(function (r) { return r.json().then(function (b) { return { status: r.status, body: b }; }); })
      .then(function (res) {
        if (res.status === 201) {
          form.innerHTML = "";
          var h = document.createElement("p"), p = document.createElement("p");
          h.textContent = "Dank je, " + body.naam.split(" ")[0] + ".";
          h.style.cssText = "margin:0;font-family:Fraunces,Georgia,serif;font-size:34px;font-weight:700;line-height:1.1";
          p.textContent = "We houden de nachten voor je vast en mailen je zo snel mogelijk een bevestiging met de betaalgegevens.";
          p.style.cssText = "margin:0;font-size:17px";
          form.appendChild(h); form.appendChild(p);
          return;
        }
        resetCaptcha(); // a token works only once
        var b = res.body || {};
        if (b.veld && FIELDS[b.veld]) say(msgForm, FIELDS[b.veld], "fout");
        else say(msgForm, errorText(b), "fout");
        if (b.error === "bezet") { reset(); say(msgDates, ERRORS.bezet, "fout"); }
      })
      .catch(function () { resetCaptcha(); say(msgForm, ERRORS.niet_beschikbaar, "fout"); })
      .then(function () { sending = false; submit.disabled = false; });
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (sending) return;
    if (!checkDates()) return;
    if (!priced) showPrice(true); else send();
  });

  spots();
})();

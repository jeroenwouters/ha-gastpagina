# Gastpagina

Home Assistant-integratie waarmee gasten licht, rolluiken, verwarming en radio
bedienen via de huisgids-pagina, **met hun boekingscode** en zonder
Home Assistant-account. Werkt lokaal en via Nabu Casa. De code werkt alleen
tijdens de boeking, en een gast bereikt alleen de toestellen uit
`gastpagina.yaml`.

Vereist Home Assistant 2026.9 of nieuwer. Geen externe Python-pakketten.

## Hoe het werkt

- Een boeking is een afspraak in een HA-kalender (bv. de Local Calendar "Gasten").
  De integratie zet er zelf een code in, als regel `code: <code>` onderaan de
  beschrijving.
- De pagina (`/local/huisgids.html`) praat met `/api/gastpagina/...` op dezelfde
  HA-server. Na een geldige code krijgt de gast een eigen sessietoken, dat
  meegaat in de header `X-Gast-Token`. Er komt nooit een HA-token in de browser.
- De integratie voert alleen een vaste lijst acties uit op de toestellen uit
  `gastpagina.yaml`. De pagina kent geen entiteit-id's, alleen sleutels zoals
  `living.plafond`.

## Installatie

1. Kopieer `custom_components/gastpagina/` naar `/config/custom_components/`
   (of installeer via HACS als custom repository).
2. Kopieer `config/gastpagina.yaml` naar `/config/gastpagina.yaml` en pas de
   entiteiten aan voor het pand.
3. Kopieer `www/huisgids.html` naar `/config/www/huisgids.html`.
4. Herstart Home Assistant.
5. **Kalender aanmaken**: Instellingen → Apparaten & diensten → Integratie
   toevoegen → *Local Calendar*, naam `Gasten` (entiteit `calendar.gasten`).
6. **Integratie toevoegen**: Instellingen → Apparaten & diensten → Integratie
   toevoegen → *Gastpagina*. Kies de kalender en het venster:
   - code geldig vanaf X uur vóór de start (standaard 24);
   - code geldig tot Y uur na het einde (standaard 0);
   - minimale codelengte (standaard 10);
   - foute pogingen per 15 minuten per adres (standaard 5);
   - codes automatisch aanmaken (standaard aan);
   - voorvoegsel voor codes, max. 6 letters/cijfers (standaard leeg; met `ZM`
     wordt een code `ZM-DUIN-0937-KREEFT`);
   - melding bij een nieuwe code (standaard aan);
   - vooruit kijken: hoeveel dagen vooraf een boeking een code krijgt
     (standaard 90).

   Deze instellingen kun je later wijzigen via *Configureren*.

## Een boeking toevoegen

Maak in de kalender "Gasten" een afspraak **met aankomst- en vertrekuur** (geen
hele-dag-afspraak). Binnen een minuut zet de integratie er een code in, onderaan
de beschrijving:

```
Familie Peeters, 2 volwassenen
code: ZEE-4821-MONSTER
```

De rest van de afspraak blijft zoals ze was. Bij een nieuwe code komt er een
melding in HA ("Code aangemaakt voor Familie Peeters (03-11-2026)"); de code
zelf staat alleen in de afspraak, en in het event `gastpagina_code_created`
(zie verder) om ze door te sturen.

- **Geen code nodig** (poetsdag, eigen gebruik): zet `code: geen` (of `code: -`)
  in de beschrijving. Die afspraak krijgt nooit een code en geeft geen toegang.
- **Hele-dag- of herhalende afspraken** krijgen geen code; je krijgt een
  repair-melding. Geef aankomst- en vertrekuur, of zet `code: geen`.
- **Eigen code**: staat er al een regel `code: …`, dan blijft die. Ze moet
  minstens 10 tekens hebben (zonder spaties en streepjes), anders
  repair-melding "Code te kort voor boeking …" en werkt ze niet.
- **Code gelekt**: service `gastpagina.generate_code` met `booking` (titel of
  uid). De oude code werkt meteen niet meer, gasten van die boeking zijn
  afgemeld, en het antwoord bevat de nieuwe code.
- **Niet wachten**: `gastpagina.fill_codes` vult nu meteen alle ontbrekende
  codes aan (anders gebeurt dat elke minuut).
- Een kalender die niet beschreven kan worden (bv. een iCal-feed) krijgt geen
  automatische codes; je krijgt één repair-melding en eigen codes blijven
  werken.
- Hoofdletters, spaties en streepjes tellen niet: `zee 4821 monster` werkt ook.
- Local Calendar bewaart een gewijzigde afspraak in lokale tijd zonder
  tijdzone-label; het uur blijft hetzelfde. Dat doet ze ook bij elke wijziging
  in de HA-interface.
- Twee overlappende boekingen met dezelfde code werken allebei niet (en geven
  een repair-melding).
- Wijzigingen in de kalender gelden binnen een minuut. Verwijder je de afspraak
  of verander je de code, dan zijn alle sessies van die boeking binnen een
  minuut ongeldig. Verleng je het verblijf, dan blijven ze geldig tot het
  nieuwe einde.

## Toestellen (`gastpagina.yaml`)

Ruimtes met lichten (`light.*` of `switch.*`, `dimmable` voor dimbare
lichten), rolluiken (`cover.*`), één thermostaat per ruimte (`climate.*`), één
radio (`media_player.*`) met zenders, temperatuurgrenzen en scènes. Zie
`config/gastpagina.yaml` voor ’t Zeemonster.

- Per ruimte kunnen schakelaars (`switches`: `input_boolean.*` of `switch.*`,
  met optioneel een `hint` van max. 160 tekens) voor een instelling zoals
  "kamer in gebruik". Een scène of "Alles uit hier" raakt ze nooit aan.
- Per ruimte kan een korte uitleg (`note`, max. 200 tekens), bv. voor iets dat
  niet via de pagina gaat; die staat als kadertje boven de toestellen.
- Na een wijziging: service `gastpagina.reload` (geen herstart nodig).
- Fouten per toestel (verkeerd soort entiteit, dubbele sleutel, ongeldige
  regel) geven een repair-melding; de rest blijft werken. Een entiteit die niet
  bestaat staat op de pagina als "even niet bereikbaar".
- Is het hele bestand onleesbaar, dan blijven de vorige toestellen werken.

## Beheer in Home Assistant

Onder het apparaat **Gastpagina**:

| Entiteit | Betekenis |
|---|---|
| `binary_sensor.gastpagina_boeking_actief` | aan als er nu een geldige boeking is |
| `sensor.gastpagina_actieve_sessies` | aantal ingelogde toestellen van gasten |
| `sensor.gastpagina_eigenaarssessies` | aantal ingelogde toestellen met een eigenaarscode |
| `sensor.gastpagina_foute_pogingen` | foute codes in het laatste uur |
| `switch.gastpagina_toegang` | hoofdschakelaar: uit = gasten kunnen niets (de pagina toont nog de labels); eigenaarscodes blijven werken |

Services: `gastpagina.reload`, `gastpagina.revoke_sessions` (zonder veld:
alle gasten afmelden; met `booking`: de titel of uid van één afspraak; met
`owner: true` ook alle eigenaars), `gastpagina.generate_code` (`booking`),
`gastpagina.fill_codes`, en voor eigenaarscodes `add_owner_code`,
`remove_owner_code` en `list_owner_codes` (zie hieronder).

Events voor automatiseringen: `gastpagina_login` (`role`, en bij eigenaars
`owner`), `gastpagina_action` (`device`, `action`, `role`, en bij eigenaars
`owner`) en `gastpagina_code_created` (`booking`, `start`, `end`, `code`).
`role` is `guest` of `owner`. Het logboek toont acties als "Gastpagina" of
"Gastpagina (eigenaar Jeroen)", nooit als een gebruiker.

## Eigenaarscode instellen

Met een eigenaarscode kun je de bediening altijd gebruiken: ook zonder boeking,
voor en na een verblijf, en ook als `switch.gastpagina_toegang` uit staat (zo
kun je testen terwijl gasten buitengesloten zijn). Het telt niet als boeking:
`binary_sensor.gastpagina_boeking_actief` verandert niet. Je kunt precies
hetzelfde als een gast, met dezelfde grenzen (16–22 °C, maximaal volume).

1. Ontwikkelhulpmiddelen → **Acties** → `gastpagina.add_owner_code`.
2. Vul een **naam** in (bv. `Jeroen`) en laat **code** leeg.
3. Klik op *Actie uitvoeren*. Het antwoord bevat de nieuwe code, bv.
   `DUIN-0937-KREEFT`. **Bewaar ze meteen in je wachtwoordbeheerder**: ze
   wordt alleen gehasht bewaard en is daarna nergens meer op te vragen.
4. Vul de code in op de pagina. Bovenaan staat dan het label "Eigenaar".

- Zelf een code kiezen kan ook (veld **code**, minstens de ingestelde
  codelengte, niet gelijk aan een boekingscode of de code van een andere
  eigenaar).
- Dezelfde naam opnieuw toevoegen geeft die eigenaar een nieuwe code; de
  oude werkt meteen niet meer.
- `gastpagina.remove_owner_code` (naam) verwijdert een code en meldt die
  eigenaar meteen af. `gastpagina.list_owner_codes` toont namen,
  aanmaakdatum en laatst gebruikt, nooit de codes. De namen staan ook bij
  Gastpagina → *Configureren*.
- Een eigenaar blijft aangemeld tot 30 dagen na het laatste gebruik.
- Foute codes tellen mee voor de blokkade, net als bij gasten.
- Een boeking waarvan de code toevallig gelijk is aan een eigenaarscode,
  werkt niet (repair-melding); de automatische codes vermijden dat zelf.

Bij een blokkade (te veel foute codes vanaf één adres, of 50 in een uur in
totaal: dan is aanmelden 15 minuten dicht) komt er een melding. Diagnostics
(Gastpagina → ⋮ → Diagnostiek downloaden) tonen instellingen, aantallen en de
laatste fouten, zonder codes, tokens, namen of stream-url's.

## De code doorsturen

`gastpagina_code_created` is de enige plek buiten de kalender waar de code
staat. Deze automatisering stuurt elke nieuwe code naar de app van de eigenaar
(vervang `mobile_app_mijn_telefoon` door je eigen notify-dienst):

```yaml
alias: Gastpagina – nieuwe code naar mijn telefoon
mode: queued
triggers:
  - trigger: event
    event_type: gastpagina_code_created
actions:
  - action: notify.mobile_app_mijn_telefoon
    data:
      title: "Code voor {{ trigger.event.data.booking }}"
      message: >-
        {{ trigger.event.data.code }}
        ({{ as_timestamp(trigger.event.data.start) | timestamp_custom('%d-%m %H:%M') }}
        tot {{ as_timestamp(trigger.event.data.end) | timestamp_custom('%d-%m %H:%M') }})
```

Let op:

- HA bewaart events in zijn database, ook dit event met de code. Wil je dat
  niet, sluit het uit (de automatisering werkt gewoon verder):

  ```yaml
  recorder:
    exclude:
      event_types:
        - gastpagina_code_created
  ```

- Een pushmelding gaat via de diensten van Apple of Google; een e-mail via je
  mailprovider. Kies wat voor jou veilig genoeg is.
- Zet debug-logging van `homeassistant.core` niet aan: die schrijft alle events
  in het log, ook dit.

## De pagina

- Op `/local/huisgids.html` gebruikt de pagina de echte koppeling. Met `?demo`,
  of geopend buiten Home Assistant, draait een simulatie met voorbeeldpaneel.
- Codescherm onder *Bediening*; het token blijft bewaard op het toestel
  (localStorage). Na het verblijf: "Je verblijf is afgelopen. Tot een volgende
  keer."
- Live updates via Server-Sent Events, met terugval op elke 5 s pollen.
- De QR-code mag naar de Nabu Casa-url wijzen
  (`https://<id>.ui.nabu.casa/local/huisgids.html#bediening`): die werkt binnen
  én buiten.

## Kanalenhub en website (v0.4)

De kalender **Gasten** is de enige bron van waarheid. Airbnb en Booking.com worden elke
10 minuten ingelezen; elk kanaal krijgt één feed terug zonder zijn eigen boekingen.
Requirements: `claude/gastpagina-boekingen-requirements.md` in het project.

### Kanalen koppelen

1. Airbnb → Agenda → Beschikbaarheid → *Agenda's koppelen* → **Agenda exporteren**: kopieer de link.
   Booking.com → Tarieven en beschikbaarheid → *Agenda synchroniseren* → **Exporteren**.
2. Instellingen → Integraties → Gastpagina → **Configureren**: plak beide links, kijk in- en
   uitcheckuur na (16:00 en 10:00) en hoe lang een aanvraag openblijft (48 u).
3. Ontwikkelhulpmiddelen → Acties → `gastpagina.feed_links` geeft de links terug die je
   **in** Airbnb en Booking.com importeert (*Agenda importeren*). Elke link bevat een geheim; deel ze niet.
   Gelekt? `gastpagina.rotate_feed_token` maakt een nieuwe (en de oude werkt niet meer).
4. `gastpagina.sync_now` leest meteen in. Daarna toont `binary_sensor.gastpagina_feed_airbnb_ok`
   of het lukt.

### Je eigen agenda op je telefoon

`gastpagina.feed_links` geeft ook een link `agenda`
(`…/api/gastpagina/agenda/<token>/gasten.ics`). Abonneer je daarop in je agenda-app
(iPhone: Instellingen → Agenda → Accounts → Voeg account toe → Andere → *Voeg agenda-abonnement
toe*; Google Agenda: *Andere agenda's* → *Via URL*). Je ziet elke boeking met naam, data, status
(optie of bevestigd), kanaal, aantal personen en betaalstatus; nooit e-mail, telefoon of code.
Blokkades van Airbnb/Booking staan er niet in. Airbnb geeft geen gastnaam door: een Airbnb-boeking heet
*Airbnb-gast (tel. …8782)*, met de reservatielink in de notities. Geef je de afspraak in de
HA-kalender de naam van de gast (bv. *Jan Peeters*), dan blijft die staan en toont de agenda
*Airbnb: Jan Peeters*. De agenda is alleen-lezen en ververst om de
15 minuten tot enkele uren, afhankelijk van de app. Gebruik de link via `home.…` (de
Cloudflare-regel op het hoofddomein laat dit pad niet door). Gelekt?
`gastpagina.rotate_feed_token` met `kanaal: agenda` maakt een nieuwe link; zonder kanaal blijft
de agenda-link ongemoeid.

Wat de importer doet: een Airbnb-boeking wordt een afspraak *Airbnb - 4821* van 16:00 tot
10:00 met `bron: airbnb`, `extern: …`, `tel4: …` en `reservatie: …`; de code komt er vanzelf
bij. Gewijzigde data schuiven mee, de code blijft. Verdwijnt een toekomstige boeking uit de
feed, dan gaat de afspraak weg en krijg je een melding. Vallen er ineens meer dan drie weg,
dan gebeurt er niets en komt er een reparatie. Afspraken zonder `bron:`/`extern:` van dat kanaal
raakt de importer nooit aan.

Facebook of telefonisch: maak zelf een afspraak met aankomst- en vertrekuur en zet
`bron: facebook` in de beschrijving. `blokkeert: nee` houdt een afspraak uit de feeds.

Twee boekingen die een nacht delen → kritieke reparatie *Dubbele boeking* en een melding.
Er wordt niets automatisch verwijderd.

### Website

1. De site zit in de integratie (`custom_components/gastpagina/site/`) en komt mee met elke update.
   Een bestand in `/config/gastpagina_site/` met hetzelfde pad gaat voor: zo vervang je teksten of
   pagina's zonder de integratie aan te passen.
2. Zet de foto's in `/config/gastpagina_site/img/` (lijst: `docs/website-fotos.md`). Foto's horen
   niet in de repo.
3. Voeg de sectie `verhuur:` toe aan `gastpagina.yaml` (zie `config/gastpagina.yaml`) en roep
   `gastpagina.reload` aan.
4. De site staat op `https://<nabu-casa>/verhuur/`.

#### De site op een eigen domein (bv. `hetzeemonster.be`)

HA blijft op zijn eigen (sub)domein, bv. `home.hetzeemonster.be` via Nabu Casa. Een kopie van de
site draait als statische site op het hoofddomein en praat met de API van HA:

1. Zet de site in `gastpagina.yaml` op de lijst en roep `gastpagina.reload` aan:

   ```yaml
   verhuur:
     websites: [https://hetzeemonster.be, https://www.hetzeemonster.be]
   ```

   Alleen die adressen krijgen een `Access-Control-Allow-Origin`; nooit met cookies of login.
   Zet ze **niet** ook in `http: cors_allowed_origins` van HA.
2. Bouw de kopie (haalt de foto's van `/verhuur/img/` op HA):

   ```sh
   python scripts/build_site.py --api https://home.hetzeemonster.be \
       --domain hetzeemonster.be --out ../hetzeemonster-site
   ```

   Dat zet `<meta name="gastpagina-api">` en een Content-Security-Policy in elke pagina en
   schrijft `CNAME` voor GitHub Pages.
3. Publiceer de map (GitHub Pages, Netlify, gewone webhosting) en wijs het domein ernaar.

Bouw opnieuw na elke wijziging aan de site of de foto's. `/verhuur/` op HA blijft werken.

**Prijzen instellen in Home Assistant.** Zonder YAML kan het ook:

- *Prijzen* in de zijbalk (alleen voor beheerders): basisprijzen en seizoenen. Per seizoen een
  naam (alleen voor jou), van/tot, prijs per nacht, minimum nachten, aankomst- en vertrekdagen
  en de regels voor kort vooraf. Met ↑/↓ zet je de volgorde (het eerste passende seizoen telt).
  Onderaan rekent een voorbeeld uit wat de gast betaalt, ook vóór je opslaat.
  Een kalender toont 12 maanden met de prijs per nacht (met weekendtoeslag, zonder schoonmaak
  of extra gasten), gekleurd per seizoen zoals in de lijst; bezette nachten zijn gearceerd. Klik
  op een dag of in de legende om naar dat seizoen te gaan; dubbelklik zet de dag in het voorbeeld.
- *Instellingen → Apparaten & diensten → Gastpagina → Configureren*, vink *Prijzen aanpassen*
  aan: de basisprijzen op een tweede pagina; de seizoenen blijven ongewijzigd.

Opgeslagen prijzen staan in `.storage/gastpagina.prijzen` en vervangen het `prijzen:`-blok en
`toon_opsplitsing` uit `gastpagina.yaml`; de rest van `verhuur:` (minimum nachten, websites, …)
blijft uit het bestand komen. Ze gelden meteen, zonder herstart. Ook zonder `verhuur:` in het
bestand zet opslaan de website-API aan. *Terug naar gastpagina.yaml* op de pagina wist ze weer.
Websocket: `gastpagina/prijzen`, `/opslaan`, `/wissen`, `/voorbeeld` en `/kalender`.

Prijzen (`verhuur:` → `prijzen:`) zijn een indicatie op de website; Airbnb en Booking stel je
daar zelf in. Een nacht kost `standaard`, op vrijdag- en zaterdagnacht verhoogd met
`weekendtoeslag_pct` (afgerond op hele euro's, zoals Airbnb). Een seizoen met `per_nacht` gaat
daar altijd voor, ook in het weekend. `extra_gast_pn` geldt per nacht voor elke gast boven
`inbegrepen_gasten` (standaard 2). Vanaf 7 nachten gaat `weekkorting_pct` af van de nachten en
de extra gasten. `schoonmaak` komt er één keer per verblijf bij, altijd volledig: geen
weekkorting en geen korting voor niet-annuleerbaar, zodat je de schoonmaak zonder verlies kunt
uitbesteden. Zet er het bedrag incl. btw: wat een consument ziet, is alles inbegrepen.

**E-mailadres.** `verhuur: contact_email: jij@voorbeeld.be` zet je adres op de website, onder het
formulier ("Liever mailen?") en onderaan, op elke plaats met `data-email`. Zonder deze instelling
blijft het adres staan dat in de HTML staat.

**WhatsApp.** `verhuur: contact_whatsapp: "+32 451 06 50 27"` (met landcode) laat de links
"chat met ons via WhatsApp" onder het formulier en onderaan naar `wa.me/<nummer>` gaan, met een
vooringevuld bericht. Zonder deze instelling blijft het nummer staan dat in de HTML staat.

**Spam en oplichters.** Het formulier heeft een verborgen lokveld (bots vullen het in en krijgen
een nep-"gelukt"), een limiet van 3 aanvragen per uur per IP en 20 per dag, en max. 1 open
aanvraag per e-mailadres. Daarbovenop:

- *Cloudflare Turnstile* (gratis). Maak in Cloudflare (Turnstile → Add widget, domeinen
  `hetzeemonster.be` en `home.hetzeemonster.be`, modus Managed) een widget en zet
  `verhuur: turnstile: { site_key: 0x4…, secret: !secret turnstile_secret }`. De site toont
  dan een controle (meestal onzichtbaar) en Home Assistant laat elke aanvraag nakijken bij
  Cloudflare. Is Cloudflare onbereikbaar, dan komt de aanvraag toch door, met een waarschuwing.
- *Waarschuwingen.* Bij elke aanvraag noteert de hub `land:` (het land van de bezoeker volgens
  Cloudflare, header `CF-IPCountry`) en zo nodig `let_op:`: last minute (aankomst binnen 3 dagen),
  wegwerp-mailadres, telefoonnummer uit een ander land dan de bezoeker, bezoeker uit een
  ongewoon land of via Tor. Ze staan op de kaart, in de melding en in het event
  (`let_op`, `land`). Er wordt niets geweigerd: jij beslist.
- *Code pas na betaling.* De code van een boeking via de website werkt pas als ze volledig
  betaald is (`betaald: volledig`, knop Betaald op de kaart). Wie boekt en niet betaalt, komt
  niet binnen. Boekingen van Airbnb/Booking en die je zelf intikt, werken zoals voorheen.

**Enkel de totaalprijs.** Met `verhuur: toon_opsplitsing: false` toont de website alleen
"Totaal voor N nachten, alles inbegrepen" (en per tarief het totaal), zonder de rijen voor
verblijf, extra gasten en schoonmaak. De API, de aanvraag en de kalender houden de details.

**Seizoenen.** `van`/`tot` als `MM-DD` gelden elk jaar (en mogen over Nieuwjaar lopen);
als `JJJJ-MM-DD` alleen in die periode. Beide grenzen hebben dezelfde vorm. Het eerste seizoen
in de lijst dat een dag dekt, telt. Een seizoen kan `per_nacht`, `min_nachten`,
`aankomstdagen` en `vertrekdagen` hebben (`ma` … `zo`). Het seizoen van de aankomstdag beslist
over de minimumduur en de toegelaten aankomst- en vertrekdagen. Zonder die velden geldt
`verhuur: aankomstdagen` / `vertrekdagen` (of elke dag). Een weigering heeft code `aankomstdag`
of `vertrekdag` met de toegelaten dagen erbij, bv. `{"error": "aankomstdag", "aankomstdagen": ["za"]}`.

```yaml
seizoenen:
  - { van: "2027-07-10", tot: "2027-08-15", per_nacht: 150, min_nachten: 7,
      aankomstdagen: [za], vertrekdagen: [za] }   # zomer 2027: van zaterdag tot zaterdag
  - { van: "11-08", tot: "12-18", per_nacht: 75, min_nachten: 2 }   # elk jaar
```

**Gefaseerd vrijgeven.** Met `kort_vanaf_dagen` en `kort` (altijd samen) verkoop je eerst
volle weken. Vanaf zoveel dagen vóór de aankomstdag gelden de regels onder `kort` in plaats van
die van het seizoen. Wat in `kort` ontbreekt, valt terug op de globale instelling, niet op die
van het seizoen. Zo vul je de weken die nog vrij zijn met midweek of weekend:

```yaml
  - { van: "2027-07-10", tot: "2027-08-15", per_nacht: 150, min_nachten: 7,
      aankomstdagen: [za], vertrekdagen: [za], kort_vanaf_dagen: 14,
      kort: { min_nachten: 3, aankomstdagen: [ma, vr, za], vertrekdagen: [ma, vr, za] } }
```

**Flexibel of niet-annuleerbaar.** Met `prijzen: niet_annuleerbaar:` kiest de gast tussen twee
tarieven:

- *flexibel*: de gewone prijs, 30 % voorschot (nooit terugbetaald); wie ten laatste 6 weken vooraf annuleert, betaalt het saldo niet;
- *niet-annuleerbaar*: `korting_pct` af van nachten en extra gasten (niet van de schoonmaak of
  de toeristenbelasting), volledig bedrag bij boeking, geen terugbetaling. Wie boekt tot en met
  `vroegboek: tot` krijgt `vroegboek: korting_pct` in de plaats.

```yaml
niet_annuleerbaar: { korting_pct: 7, vroegboek: { korting_pct: 10, tot: "2027-02-15" } }
```

De prijs-API geeft dan `tarieven.flexibel` en `tarieven.niet_annuleerbaar` (totaal, korting,
`vroegboek`). Vanaf 6 weken voor aankomst is er maar één tarief: het volledige bedrag
is meteen verschuldigd, dus geen keuze en geen korting (`volledig_vooraf: true`, een aanvraag wordt
altijd *flexibel*). Een aanvraag stuurt `tarief: flexibel|niet_annuleerbaar` mee (standaard flexibel);
het tarief en het bedrag komen als `tarief:` en `bedrag:` in de afspraak en in de events. Zonder
deze sectie blijft alles zoals voorheen. Annuleringen en betalingen regel je zelf; de
integratie bewaart alleen de keuze.

**Acties.** Een tijdelijke korting op de nachtprijs, bv. tijdens Airbnb Days. Ze geldt voor
boekingen gemaakt tussen `boeken_van` en `boeken_tot` (beide inbegrepen) en voor de nachten in
`verblijf`; `nachten` beperkt tot weekdagen van de nacht (zo–do = midweek). Ze gaat vanzelf aan
en uit. Schoonmaak, extra gasten en toeristenbelasting krijgen geen actiekorting; de korting
niet-annuleerbaar komt bovenop wat overblijft. Met `enkel_volledig_betaald: true` geldt de
actie alleen voor wie alles in één keer betaalt (niet-annuleerbaar, of binnen 6 weken voor
aankomst); het flexibele tarief blijft dan ongewijzigd. Instellen kan ook op de pagina Prijzen.

```yaml
acties:
  - naam: Airbnb Days
    korting_pct: 15
    boeken_van: "2027-01-11"
    boeken_tot: "2027-01-24"
    verblijf:
      - { van: "2027-05-18", tot: "2027-06-30", nachten: [zo, ma, di, wo, do] }
      - { van: "2027-07-01", tot: "2027-07-09" }
```

De prijs-API geeft dan `actiekorting` en `actie` (de naam); een aanvraag krijgt `actie:` in de
afspraak.

Geen scripts, lettertypes of widgets van derden toevoegen: de site draait op hetzelfde adres
als HA. `/verhuur/` stuurt een strikte Content-Security-Policy mee.

Een aanvraag wordt een **optie** in de kalender (`status: optie`): de nachten zijn meteen
geblokkeerd in de feeds, maar er komt nog geen code. Je beslist met:

- `gastpagina.bevestig` (booking: titel, bv. *An Peeters (website)*) → `status: bevestigd`,
  de code volgt, event `gastpagina_aanvraag_bevestigd`.
- `gastpagina.weiger` (+ optionele `reden`) → afspraak weg, event `gastpagina_aanvraag_geweigerd`.
- In de kalender zelf (handig als je de melding mist): open de afspraak in **Gasten**, pas in de
  beschrijving `status: optie` aan naar `status: bevestigd` (of `ja`, `ok`) of
  `status: geweigerd` (of `nee`), eventueel met een regel `reden: …` voor de gast. Binnen een
  minuut doet de integratie hetzelfde als de acties hierboven (zelfde events en mails); een
  bevestiging krijgt `bevestigd_op:` erbij.
- Met de dashboardkaart **Gastpagina: aanvragen en verblijven** (`type: custom:gastpagina-card`,
  zit in de kaartkiezer zodra de integratie geladen is, alleen voor beheerders): elke aanvraag met
  knoppen Bevestigen en Weigeren (met optionele reden), plus de komende verblijven. Opties:
  `titel` (standaard *Verhuur*) en `verblijven: false` om die lijst te verbergen.
- Niets doen → na 48 u vervalt de optie (event `gastpagina_aanvraag_vervallen`).

**Betalingen.** Een bevestigde boeking van de website volgt het schema van de bevestigingsmail:
flexibel 30 % binnen 7 dagen en de rest 6 weken voor aankomst; niet-annuleerbaar of bevestigd
minder dan 7 weken voor aankomst: alles binnen 7 dagen, en altijd uiterlijk de dag voor aankomst. HA ziet je rekening niet, dus je duidt een
betaling aan met de knop **Betaald** op de kaart of `gastpagina.betaald` (`deel`: voorschot of
volledig); in de afspraak komt `betaald:`. Is een termijn voorbij zonder betaling, dan komt één keer
het event `gastpagina_betaling_te_laat` (naam, e-mail, `fase`, `bedrag`, `termijn`). Je beslist zelf:
`gastpagina.verleng_termijn` (`dagen`, standaard 3) of `gastpagina.annuleer`.

**Annuleren.** `gastpagina.annuleer` (of de knop op de kaart) verwijdert een boeking die niet van
Airbnb of Booking komt (die annuleer je daar). Event `gastpagina_boeking_geannuleerd_door_ons` met
`oorzaak` (`eigenaar`: alles wat betaald is gaat terug, in `terugbetaling`; `niet_betaald`: niets
terug), `reden`, `betaald_bedrag`, naam, e-mail en data, voor de mail aan de gast.

Voorbeeld: melding met knoppen bij een nieuwe aanvraag (pas `notify.mobile_app_…` aan):

```yaml
- alias: Gastpagina – nieuwe aanvraag
  triggers:
    - trigger: event
      event_type: gastpagina_aanvraag
  actions:
    - action: notify.mobile_app_iphone_jeroen
      data:
        title: "Aanvraag: {{ trigger.event.data.naam }}"
        message: >-
          {{ trigger.event.data.personen }} pers., {{ as_datetime(trigger.event.data.aankomst).strftime('%d/%m') }}
          – {{ as_datetime(trigger.event.data.vertrek).strftime('%d/%m') }},
          € {{ trigger.event.data.prijs }}.{{ ' Babybedje.' if trigger.event.data.babybedje }}
          {{ trigger.event.data.bericht }}
        data:
          actions:
            - action: "GP_OK|{{ trigger.event.data.naam }} (website)"
              title: Bevestigen
            - action: "GP_NEE|{{ trigger.event.data.naam }} (website)"
              title: Weigeren
- alias: Gastpagina – knop op de melding
  triggers:
    - trigger: event
      event_type: mobile_app_notification_action
  conditions:
    - "{{ trigger.event.data.action.startswith('GP_') }}"
  actions:
    - action: "gastpagina.{{ 'bevestig' if trigger.event.data.action.startswith('GP_OK') else 'weiger' }}"
      data:
        booking: "{{ trigger.event.data.action.split('|', 1)[1] }}"
```

Mails aan de gast (ontvangen, bevestigd met betaalgegevens, geweigerd) stuur je met een
automatisering op dezelfde events, bv. met `notify.smtp`.

**Betaal-QR-code.** `gastpagina.betaal_qr` (naam, iban, bedrag, mededeling) maakt een
EPC/SEPA-QR-code die Belgische en andere Europese bank-apps lezen, als PNG in
`<media>/gastpagina/` (codes ouder dan een week worden opgeruimd). Het antwoord geeft `pad`
en `cid`; zet in de html-mail `<img src="{{ qr.cid }}">` en geef `images: ["{{ qr.pad }}"]` mee
aan `notify.smtp`:

```yaml
- action: gastpagina.betaal_qr
  data: { naam: "Jan Peeters", iban: "{{ states('input_text.verhuur_iban') }}",
          bedrag: 381.6, mededeling: "Peeters 04/01/2027" }
  response_variable: qr
```

Privacy: e-mail, telefoon en de laatste 4 cijfers verdwijnen 30 dagen na vertrek uit de
afspraak; de titel wordt *Boeking (website)*.

Nieuwe entiteiten: `sensor.gastpagina_volgende_boeking`, `sensor.gastpagina_openstaande_aanvragen`,
per kanaal `binary_sensor.gastpagina_feed_<kanaal>_ok` en `sensor.gastpagina_feed_<kanaal>_laatste_sync`.

### Eerst via de eigen site verkopen

Wil je een periode eerst alleen via de eigen site verkopen, zet ze dan op Airbnb dicht
(niet beschikbaar) en zet ze hier:

```yaml
verhuur:
  eigen_verkoop:
    - { van: "2027-03-01", tot: "2027-11-12" }   # laatste nacht inbegrepen
```

In die periode tellen blokkades uit de Airbnb- en Booking-feed (`soort: blokkade`) niet mee
op de website: de kalender toont ze als vrij en aanvragen gaan door. Echte reservaties, opties
en je eigen blokkades blijven bezet. Een aanvraag van de site gaat via de feed meteen naar de
kanalen, dus wanneer je Airbnb later openzet, zijn die nachten daar al dicht.

### Website-API

| Methode | Pad | |
|---|---|---|
| GET | `/api/gastpagina/beschikbaarheid?van=&tot=` | bezette nachten (alleen datums), de regels en per dag `dagen` (nacht vrij, kan je aankomen of waarom niet, welke `regels`) voor de kalender |
| GET | `/api/gastpagina/prijs?aankomst=&vertrek=&personen=` | indicatieve prijs (met `tarieven` als niet-annuleerbaar aan staat) |
| POST | `/api/gastpagina/aanvraag` | `naam, email, telefoon, personen, aankomst, vertrek, bericht, babybedje, tarief` → `201` / `409 bezet` / `400` / `429` |

De body van `aanvraag` is JSON, ook als `Content-Type: text/plain` (zo stuurt de site het, zodat de
browser geen CORS-preflight doet). Sites onder `verhuur: websites:` krijgen CORS-headers.
| GET | `/api/gastpagina/ical/<token>/<kanaal>.ics` | uitgaande feed (fout token → `404`) |
| GET | `/api/gastpagina/agenda/<token>/gasten.ics` | eigen agenda-feed (fout token → `404`) |

## Testen

Ontwikkelomgeving (Python 3.14):

```bash
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python pytest-homeassistant-custom-component ruff
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

Testen op het pand na installatie:

1. Maak een testafspraak "Test" van nu tot over een uur, zonder code. Binnen
   een minuut staat er een code in de beschrijving (of roep
   `gastpagina.fill_codes` aan).
2. Open `/local/huisgids.html#bediening` op een telefoon (wifi én 4G), vul de
   code in en bedien een lamp. Het logboek toont "Gastpagina".
3. Probeer zes keer een foute code: de zesde geeft "Even wachten".
4. Zet `switch.gastpagina_toegang` uit: de bediening staat uit.
5. Verwijder de afspraak: binnen een minuut verschijnt het codescherm weer.

## API

Alle antwoorden JSON met `Cache-Control: no-store`. Zonder geldige sessie:
`401 {"error":"sessie"}`; met toegang uit: `503 {"error":"uit"}`.

| Methode | Pad | Sessie |
|---|---|---|
| POST | `/api/gastpagina/login` `{code}` → `{token, expires_at}` (eigenaar: ook `role: "owner"`) · 401 · 429 · 503 (gastcode met toegang uit) | nee |
| POST | `/api/gastpagina/logout` → 204 | header |
| GET | `/api/gastpagina/config` | nee |
| GET | `/api/gastpagina/state` | ja |
| POST | `/api/gastpagina/stream-ticket` → `{ticket, expires_in}` (30 s, één keer) | ja |
| GET | `/api/gastpagina/stream` (header of `?ticket=`) | ja |
| POST | `/api/gastpagina/action` `{device, action, value?}` → `{ok}` · 400 · 409 | ja |

Acties: lichten `on`/`off`/`toggle`, dimbaar ook `brightness` (1–100);
rolluiken `open`/`close`/`stop`; thermostaat `target` (afgerond en begrensd) en
`power` (`on`/`off`); radio `play` (zendersleutel), `stop`, `volume` (0–1,
begrensd); scènes als `{device: "scene", action: "slaapwel"}`, het antwoord
bevat `previous` voor "ongedaan maken".

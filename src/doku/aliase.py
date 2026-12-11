"""Modul 2, Aliase: Schreibweisen derselben Person oder Organisation zusammenführen. Nur Regeln, kein LLM.

Quelle sind Absender und Empfänger aus Modul 1. Jede Schreibweise bekommt einen Schlüssel (klein, ohne
Umlaute, Rechtsform, Titel). Sicher zusammengeführt wird bei gleichem Schlüssel, gleicher Mail-Domain
oder fast gleicher Schreibweise (Tippfehler/OCR). Ähnliche, aber nicht sichere Paare werden Vorschläge
für „Prüfen“ (Reiter „Aliase“). Deine Entscheidungen (zusammen / getrennt / allein) haben Vorrang.
"""

import email.utils
import re
import unicodedata
from collections import Counter, defaultdict

from rapidfuzz import fuzz, process

from .felder import FIRMA

FREEMAIL = re.compile(r"(^|\.)(gmail|googlemail|web|gmx|t-online|yahoo|hotmail|outlook|live|icloud|me|mac|aol|"
                      r"freenet|posteo|mailbox|arcor|online|protonmail|proton|msn)\.[a-z.]+$")
GENERISCH = {"service", "kundenservice", "kundendienst", "info", "information", "noreply", "no-reply",
             "donotreply", "team", "support", "newsletter", "kontakt", "mail", "post", "office", "buchhaltung",
             "rechnung", "rechnungen", "billing", "invoice", "notification", "notifications", "benachrichtigung",
             "mailer-daemon", "admin", "hallo", "hello", "kundenbetreuung", "versand", "shop", "bestellung"}
RECHTSFORM = {"gmbh", "mbh", "ag", "se", "kg", "co", "ohg", "ug", "ev", "kgaa", "haftungsbeschraenkt", "ltd",
              "inc", "sa", "bv", "nv", "plc", "llc", "gbr", "eg", "vvag", "a", "g", "v", "e", "und"}
TITEL = {"dr", "prof", "herr", "herrn", "frau", "dipl", "ing", "med", "rer", "nat", "mag", "rechtsanwalt",
         "rechtsanwaeltin", "ra"}
ABKUERZUNG = {"fa": "finanzamt", "lra": "landratsamt", "stb": "steuerberater", "vers": "versicherung"}
ORG_WORT = re.compile(r"(amt|kasse|bank|versicherung|verwaltung|verband|verein|zentrum|klinik|praxis|schule|"
                      r"universit|gericht|stadt|gemeinde|kreis|werke|service|gesellschaft|institut|stiftung|"
                      r"agentur|kanzlei|steuerberat|hausverwaltung|apotheke|krankenhaus|bundes|landes|post|"
                      r"telekom|energie|immobilien|club|online|shop|group|gruppe)", re.I)
DOPPEL_TLD = {"co.uk", "com.au", "co.at", "or.at", "gv.at", "ac.at", "com.br", "co.jp"}

SICHER_RATIO = 93      # fuzz.ratio auf den Schlüsseln: Tippfehler/OCR -> sicher
VORSCHLAG_RATIO = 85   # darunter nichts; dazwischen oder Teilmenge -> Vorschlag


def _ascii(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).lower()
    s = s.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"}))
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def schluessel(name: str, person: bool = False) -> str:
    """'Finanzamt Musterstadt' / 'FA Musterstadt' -> 'finanzamt musterstadt';
    'Müller, Dr. Hans' -> 'hans mueller' (Personen: Wörter sortiert)."""
    s = _ascii(name)
    if person and "," in s:
        nach, _, vor = s.partition(",")
        s = vor + " " + nach
    toks = [ABKUERZUNG.get(t, t) for t in re.split(r"[^a-z0-9]+", s) if t]
    weg = RECHTSFORM | TITEL | (set() if person else GENERISCH)
    toks = [t for t in toks if t not in weg] or toks
    return " ".join(sorted(toks) if person else toks)


def domain(adresse: str) -> str:
    d = adresse.rpartition("@")[2].lower().strip(">. ")
    teile = d.split(".")
    n = 3 if ".".join(teile[-2:]) in DOPPEL_TLD else 2
    return ".".join(teile[-n:])


def _personenname(s: str) -> bool:
    s = re.sub(r"^(Herrn?|Frau|Dr\.?|Prof\.?)\s+", "", s.strip())
    if FIRMA.search(s) or ORG_WORT.search(s) or re.search(r"\d|@", s):
        return False
    w = [x for x in re.split(r"[\s,]+", s) if x]
    return 2 <= len(w) <= 4 and all(x[0].isupper() for x in w if len(x) > 2)


def nennungen(roh: str, typ: str) -> list[dict]:
    """Ein Absender-/Empfängerfeld aus Modul 1 in Nennungen zerlegen:
    {name, schluessel, art (Person|Organisation), domain, adresse}."""
    roh = (roh or "").strip()
    if not roh:
        return []
    if typ == "mail" and "@" in roh:
        erg = []
        for name, adr in email.utils.getaddresses([roh]):
            if "@" not in adr:
                continue
            adr = adr.lower()
            lokal, dom = adr.split("@", 1)[0], domain(adr)
            name = " ".join(name.replace('"', "").split())
            if name.lower() == adr or name.lower() == lokal:
                name = ""
            frei = bool(FREEMAIL.search(dom))
            if frei or (name and _personenname(name)):
                if not name and re.fullmatch(r"[a-z]{2,}[._-][a-z]{2,}", lokal):
                    name = " ".join(t.capitalize() for t in re.split(r"[._-]", lokal))
                name = name or adr
                art = "Person"
            else:
                art = "Organisation"
                if not name or schluessel(name) in GENERISCH or name.lower() in GENERISCH:
                    name = dom
            n = {"name": name, "art": art, "adresse": adr}
            if art == "Organisation":
                n["domain"] = dom
            if name == adr:
                n["schluessel"] = adr
            elif name == dom:
                n["schluessel"] = schluessel(dom.rsplit(".", 1)[0])  # "huk-coburg.de" -> "huk coburg"
            else:
                n["schluessel"] = schluessel(name, art == "Person")
            erg.append(n)
        return erg
    name = " ".join(roh.split())
    person = bool(re.match(r"^(Herrn?|Frau)\b", name)) or _personenname(name)
    name = re.sub(r"^(Herrn?|Frau)\s+", "", name)
    k = schluessel(name, person)
    return [{"name": name, "art": "Person" if person else "Organisation", "schluessel": k}] if k else []


class _Gruppen:
    """Union-Find über Schlüssel, mit Verboten (getrennt) und gesperrten Schlüsseln (allein)."""

    def __init__(self, getrennt, allein):
        self.p = {}
        self.getrennt = getrennt
        self.allein = allein

    def finden(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def vereinen(self, a, b, manuell=False) -> bool:
        ra, rb = self.finden(a), self.finden(b)
        if ra == rb:
            return True
        if not manuell and (a in self.allein or b in self.allein):
            return False
        for x, y in self.getrennt:
            rx, ry = self.finden(x), self.finden(y)
            if {rx, ry} == {ra, rb}:
                return False
        self.p[rb] = ra
        return True


def stamm_schluessel(e: dict) -> list[str]:
    """Schlüssel, unter denen ein Stammdaten-Eintrag (Person/Organisation) in Absender/Empfänger vorkommen kann.
    Der erste ist der Hauptschlüssel. Orte, Fahrzeuge und Verträge haben einen eigenen Schlüssel „§…“, der in
    Dokumenten nie vorkommt."""
    if e["art"] not in ("Person", "Organisation"):
        return [f"§{e['art'].lower()}:{e['id']}"]
    person = e["art"] == "Person"
    ks = [schluessel(e["name"], person)]
    for n in [e["name"], *e["schreibweisen"]]:
        if "@" in n:
            ks.append(n.strip().lower())
        elif " " not in n.strip() and re.fullmatch(r"[\w.-]+\.[a-z]{2,}", n.strip().lower()):
            ks.append(schluessel(domain(n).rsplit(".", 1)[0]))
        else:
            ks += [schluessel(n, person), schluessel(n, not person)]
    return [k for k in dict.fromkeys(ks) if k]


def bilden(nennungen_je_dok: dict, entscheidungen: list[tuple], iban_je_dok: dict | None = None,
           stamm: list[dict] | None = None):
    """nennungen_je_dok = {dok_id: [(rolle, nennung), …]}; entscheidungen = [(a, b, 'zusammen'|'getrennt'|'allein')];
    stamm = Einträge aus den Stammdaten (gesetzte Wahrheit, gehen vor Regeln und Entscheidungen).
    Gibt (akteure, zuordnung, vorschlaege) zurück:
      akteure     = {akteur_id: {art, name, aliase[], domains[], schluessel[], stamm?}}
      zuordnung   = {schluessel: akteur_id}
      vorschlaege = [(schluessel_a, schluessel_b, grund, punkte)] – noch nicht entschiedene Paare."""
    stamm = stamm or []
    zusammen = [(a, b) for a, b, e in entscheidungen if e == "zusammen"]
    getrennt = [(a, b) for a, b, e in entscheidungen if e == "getrennt"]
    allein = {a for a, _, e in entscheidungen if e == "allein"}
    entschieden = {frozenset((a, b)) for a, b, e in entscheidungen if e in ("zusammen", "getrennt")}

    namen = defaultdict(Counter)   # schluessel -> Counter(name)
    arten = defaultdict(Counter)
    doms = defaultdict(set)
    for liste in nennungen_je_dok.values():
        for _, n in liste:
            namen[n["schluessel"]][n["name"]] += 1
            arten[n["schluessel"]][n["art"]] += 1
            if n.get("domain"):
                doms[n["schluessel"]].add(n["domain"])
    # Stammdaten: Hauptschlüssel immer anlegen (Akteur auch ohne Dokument), weitere nur, wenn sie vorkommen
    stamm_ks = {}
    for e in stamm:
        ks = stamm_schluessel(e)
        namen[ks[0]][e["name"]] += 0
        arten[ks[0]][e["art"]] += 0
        stamm_ks[e["id"]] = [ks[0]] + [k for k in ks[1:] if k in namen]
    fest = {k for ks in stamm_ks.values() for k in ks}
    allein -= fest  # eine Schreibweise aus den Stammdaten lässt sich nicht abtrennen
    keys = sorted(namen)
    g = _Gruppen(getrennt, allein)
    for k in keys:
        g.finden(k)
    haupt = [ks[0] for ks in stamm_ks.values()]
    getrennt += [(a, b) for i, a in enumerate(haupt) for b in haupt[i + 1:]]  # zwei Einträge nie zusammen
    for ks in stamm_ks.values():
        for k in ks[1:]:
            g.vereinen(ks[0], k, manuell=True)
    for a, b in zusammen:
        if a in namen and b in namen and a not in allein and b not in allein:  # abgetrennt bleibt abgetrennt
            g.vereinen(a, b, manuell=True)

    def art(k):
        return arten[k].most_common(1)[0][0]

    # sicher: gleiche Mail-Domain (Organisationen)
    je_domain = defaultdict(list)
    for k in keys:
        for d in doms[k]:
            if art(k) == "Organisation":
                je_domain[d].append(k)
    for d, ks in je_domain.items():
        for k in ks[1:]:
            g.vereinen(ks[0], k)

    # Organisationen: Ähnlichkeit der Schlüssel
    vorschlaege = {}
    ks = [k for k in keys if art(k) == "Organisation" and "@" not in k]
    if len(ks) > 1:
        ratio = process.cdist(ks, ks, scorer=fuzz.ratio, score_cutoff=VORSCHLAG_RATIO, workers=-1)
        teil = process.cdist(ks, ks, scorer=fuzz.token_set_ratio, score_cutoff=100, workers=-1)
        for i, j in zip(*((ratio > 0) | (teil > 0)).nonzero()):
            if i >= j:
                continue
            a, b, r = ks[i], ks[j], ratio[i][j]
            if r >= SICHER_RATIO and min(len(a), len(b)) >= 6:
                g.vereinen(a, b)
            elif teil[i][j] and min(len(a), len(b)) >= 4:
                vorschlaege[(a, b)] = ("Teil der anderen Schreibweise", int(max(r, 90)))
            elif r:
                vorschlaege[(a, b)] = ("ähnliche Schreibweise", int(r))

    # Personen: nie nur nach Ähnlichkeit (Christina/Christine); gleicher Nachname + passende Initiale -> Vorschlag
    je_wort = defaultdict(set)
    for k in keys:
        if art(k) == "Person" and "@" not in k:
            for t in k.split():
                if len(t) > 2:
                    je_wort[t].add(k)
    for ks in je_wort.values():
        ks = sorted(ks)
        for i, a in enumerate(ks):
            for b in ks[i + 1:]:
                if _personen_vertraeglich(a, b):
                    vorschlaege[(a, b)] = ("gleicher Nachname, passende Vornamen", 85)

    # Domain einer Mail-Organisation im Namen einer Brief-Organisation ("huk-coburg.de" ~ "HUK-COBURG")
    for d, ks in je_domain.items():
        dom_stamm = schluessel(d.rsplit(".", 1)[0])
        if len(dom_stamm) < 4:
            continue
        for k in keys:
            if art(k) == "Organisation" and not doms[k] and (k == dom_stamm or k.startswith(dom_stamm + " ")):
                if k == stamm:
                    g.vereinen(ks[0], k)
                else:
                    vorschlaege[(ks[0], k)] = ("Mail-Domain passt zum Namen", 90)

    # gleiche IBAN in Dokumenten genau zweier Absender
    if iban_je_dok:
        je_iban = defaultdict(set)
        for dok, ibans in iban_je_dok.items():
            for rolle, n in nennungen_je_dok.get(dok, []):
                if rolle == "absender":
                    for i in ibans:
                        je_iban[i].add(n["schluessel"])
        for i, ks in je_iban.items():
            wurzeln = {g.finden(k): k for k in sorted(ks)}
            if len(wurzeln) == 2:
                a, b = sorted(wurzeln.values())
                vorschlaege.setdefault((a, b), ("gleiche IBAN", 80))

    # Akteure aus den Gruppen
    gruppen = defaultdict(list)
    for k in keys:
        gruppen[g.finden(k)].append(k)
    akteure, zuordnung, belegt = {}, {}, Counter()
    eintrag_von = {g.finden(ks[0]): e for e in stamm for ks in [stamm_ks[e["id"]]]}
    from .stammdaten import akteur_id as stamm_id
    reserviert = {stamm_id(e) for e in stamm}
    for ks in sorted(gruppen.values(), key=lambda ks: (-sum(sum(namen[k].values()) for k in ks), ks)):
        alle = Counter()
        for k in ks:
            alle.update(namen[k])
        art_g = Counter()
        for k in ks:
            art_g.update(arten[k])
        domains = sorted({d for k in ks for d in doms[k]})
        # Hauptname: häufigste Schreibweise, Domains und Adressen nur, wenn nichts anderes da ist
        name = sorted(alle.items(), key=lambda kv: ("." in kv[0] or "@" in kv[0], -kv[1],
                                                    bool(set(_ascii(kv[0]).split()) & GENERISCH),
                                                    -len(kv[0]), kv[0]))[0][0]
        a_art = art_g.most_common(1)[0][0]
        e = eintrag_von.get(g.finden(ks[0]))
        if e:  # Stammdaten: Name, Art und ID stehen fest
            name, a_art, akteur_id = e["name"], e["art"], stamm_id(e)
            alle.update({s: 0 for s in [e["name"], *e["schreibweisen"]] if s not in alle})
        else:
            basis = _slug(name) or "unbekannt"
            while True:
                belegt[basis] += 1
                akteur_id = ("personen/" if a_art == "Person" else "organisationen/") + \
                    (basis if belegt[basis] == 1 else f"{basis}-{belegt[basis]}")
                if akteur_id not in reserviert:
                    break
        akteure[akteur_id] = {"art": a_art, "name": name, "aliase": sorted(alle), "domains": domains,
                              "schluessel": sorted(ks)}
        if e:
            akteure[akteur_id]["eintrag"] = e["id"]
        for k in ks:
            zuordnung[k] = akteur_id

    offen = []
    for (a, b), (grund, punkte) in sorted(vorschlaege.items()):
        if g.finden(a) != g.finden(b) and frozenset((a, b)) not in entschieden \
                and a not in allein and b not in allein:
            offen.append((a, b, grund, punkte))
    # je Akteurpaar nur der stärkste Vorschlag
    bester = {}
    for a, b, grund, punkte in offen:
        paar = frozenset((zuordnung[a], zuordnung[b]))
        if paar not in bester or punkte > bester[paar][3]:
            bester[paar] = (a, b, grund, punkte)
    return akteure, zuordnung, sorted(bester.values(), key=lambda v: -v[3])


def _personen_vertraeglich(a: str, b: str) -> bool:
    """Personen nur vorschlagen, wenn ein Nachname gleich ist und die übrigen Teile als Initialen passen."""
    ta, tb = set(a.split()), set(b.split())
    gemeinsam = {t for t in ta & tb if len(t) > 1}
    if not gemeinsam:
        return False
    ra, rb = ta - gemeinsam, tb - gemeinsam
    def passt(x, y):  # "h" ~ "hans", aber nicht "christina" ~ "christine"
        return x == y or (min(len(x), len(y)) <= 2 and x[0] == y[0])
    return all(any(passt(x, y) for y in rb) for x in ra) if ra and rb else True


def _slug(s: str) -> str:
    s = _ascii(s)
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60].rstrip("-")

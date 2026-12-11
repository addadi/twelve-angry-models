#!/usr/bin/env python3
"""Fetch the v3 federal-money graph inputs into data/v3/. Every raw HTTP response is cached
under data/v3/raw/ (keyed by a hash of the request), so reruns are instant and offline.

Stages (python tools/fetch_v3.py <stage>|all):
  usaspending  top contract recipients FY2024-25 + their largest awards -> recipients.json, awards.json
  resolve      recipient -> Wikidata QID (wbsearchentities + type check)  -> resolved.json
  entities     org claims: parents (P749/P127, 3 hops), execs/board/founders -> org_edges.json, person_org.json
  people       P108 employer history for those people                     -> person_employers.json
  officials    federal agency heads/deputies (P39) + their P108 history   -> officials.json
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
V3 = ROOT / "data" / "v3"
RAW = V3 / "raw"
UA = "federal-graph-hackathon/1.0 (research script; polite rate limits)"

PERIOD = [{"start_date": "2023-10-01", "end_date": "2025-09-30"}]  # FY2024 + FY2025
CONTRACT_CODES = ["A", "B", "C", "D"]
N_RECIPIENTS = 1000
AWARDS_PER_RECIPIENT_PER_AGENCY = 5

_lock = threading.Lock()
_last: dict[str, float] = {}


def throttle(host: str, gap: float) -> None:
    with _lock:
        now = time.time()
        wait = _last.get(host, 0) + gap - now
        _last[host] = max(now, _last.get(host, 0) + gap)
    if wait > 0:
        time.sleep(wait)


def http(url: str, *, data: bytes | None = None, headers: dict | None = None, gap: float = 0.2,
         tries: int = 6, timeout: int = 120) -> str:
    """Cached HTTP. Cache key = hash(url + body). Retries with backoff on 429/5xx."""
    key = hashlib.sha1(url.encode() + (data or b"")).hexdigest()
    path = RAW / f"{key}.json"
    if path.exists():
        return path.read_text()
    host = urllib.parse.urlparse(url).netloc
    h = {"User-Agent": UA, **(headers or {})}
    for attempt in range(tries):
        throttle(host, gap)
        try:
            req = urllib.request.Request(url, data=data, headers=h)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read().decode()
            RAW.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
            return body
        except urllib.error.HTTPError as e:
            retry = int(e.headers.get("Retry-After", 0) or 0)
            if e.code in (429, 502, 503, 504) or (e.code == 400 and False):
                time.sleep(max(retry, 2 ** attempt * 2))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(2 ** attempt * 2)
    raise RuntimeError(f"giving up on {url}")


def jpost(url: str, payload: dict, gap: float = 0.15) -> dict:
    return json.loads(http(url, data=json.dumps(payload).encode(),
                           headers={"Content-Type": "application/json"}, gap=gap))


def save(name: str, obj) -> None:
    V3.mkdir(parents=True, exist_ok=True)
    (V3 / name).write_text(json.dumps(obj, indent=1, ensure_ascii=False))


def load(name: str):
    return json.loads((V3 / name).read_text())


# ---------------------------------------------------------------- 1. USAspending
USA = "https://api.usaspending.gov/api/v2"


def stage_usaspending() -> None:
    recipients: list[dict] = []
    page = 1
    while len(recipients) < N_RECIPIENTS:
        d = jpost(f"{USA}/search/spending_by_category/recipient/", {
            "filters": {"award_type_codes": CONTRACT_CODES, "time_period": PERIOD},
            "limit": 100, "page": page})
        recipients += [r for r in d["results"] if r.get("uei") and r["name"]]
        if not d["page_metadata"]["hasNext"]:
            break
        page += 1
    recipients = recipients[:N_RECIPIENTS]
    save("recipients.json", recipients)
    print(f"recipients: {len(recipients)}")

    def awards_for(rec: dict) -> list[dict]:
        out: list[dict] = []
        d = jpost(f"{USA}/search/spending_by_award/", {
            "filters": {"award_type_codes": CONTRACT_CODES, "time_period": PERIOD,
                        "recipient_search_text": [rec["uei"]]},
            "fields": ["Award ID", "Recipient Name", "Recipient UEI", "Award Amount",
                       "Awarding Agency", "Start Date", "generated_internal_id"],
            "sort": "Award Amount", "order": "desc", "limit": 100, "page": 1})
        per_agency: dict[str, int] = {}
        for a in d.get("results", []):
            if a.get("Recipient UEI") != rec["uei"] or not a.get("Awarding Agency"):
                continue
            n = per_agency.get(a["Awarding Agency"], 0)
            if n >= AWARDS_PER_RECIPIENT_PER_AGENCY:
                continue
            per_agency[a["Awarding Agency"]] = n + 1
            out.append({
                "award_id": a["Award ID"], "amount": a["Award Amount"], "agency": a["Awarding Agency"],
                "start_date": a["Start Date"], "recipient_uei": rec["uei"], "recipient_name": rec["name"],
                "source_url": f"https://www.usaspending.gov/award/{a['generated_internal_id']}"})
        return out

    awards: list[dict] = []
    with ThreadPoolExecutor(6) as ex:
        for i, res in enumerate(ex.map(awards_for, recipients)):
            awards += res
            if i % 100 == 0:
                print(f"  awards {i}/{len(recipients)} -> {len(awards)}", flush=True)
    save("awards.json", awards)
    print(f"awards: {len(awards)}  agencies: {len({a['agency'] for a in awards})}")

WDQS = "https://query.wikidata.org/sparql"


def sparql(query: str) -> list[dict]:
    body = http(WDQS, data=urllib.parse.urlencode({"query": query}).encode(),
                headers={"Accept": "application/sparql-results+json",
                         "Content-Type": "application/x-www-form-urlencoded"}, gap=2.0, timeout=90)
    return json.loads(body)["results"]["bindings"]


def qid(b: dict, k: str) -> str | None:
    return b[k]["value"].rsplit("/", 1)[1] if k in b else None


def val(b: dict, k: str) -> str | None:
    return b[k]["value"] if k in b else None


def day(b: dict, k: str) -> str | None:
    v = val(b, k)
    return v[:10] if v else None


def batches(xs, n):
    xs = sorted(xs)
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def pmap(fn, items, workers=2):
    """Map fn over batches; a batch whose query times out (HTTP 500) is split in half and retried."""
    def safe(b):
        try:
            return fn(b)
        except urllib.error.HTTPError as e:
            if e.code != 500 or len(b) == 1:
                print(f"  ! dropping batch of {len(b)}: HTTP {e.code}", file=sys.stderr)
                return []
            h = len(b) // 2
            return safe(b[:h]) + safe(b[h:])
    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(safe, items))


# ---------------------------------------------------------------- 2. resolve recipients to Wikidata
# instance-of classes that count as an organisation a federal contract can go to
ORG_CLASSES = ("Q4830453 Q783794 Q891723 Q167037 Q6881511 Q658255 Q163740 Q3918 Q43229 Q1269299 Q875538 Q15911314 "
               "Q2659904 Q31855 Q484652 Q245065 Q1156199 Q2085381 Q327333 Q1664720 Q170584 Q15265344 Q1589009 "
               "Q4164871 Q7210356 Q21980538 Q270791 Q1058914 Q11033 Q431289 Q219577 Q1127126 Q38723")
ORG_FILTER = ("FILTER EXISTS { { ?%(v)s wdt:P31 ?c%(v)s . VALUES ?c%(v)s { %(cls)s } } UNION { ?%(v)s wdt:P452 [] } "
              "UNION { ?%(v)s wdt:P414 [] } UNION { ?%(v)s wdt:P749 [] } }")


def org_filter(v: str) -> str:
    return ORG_FILTER % {"v": v, "cls": " ".join("wd:" + c for c in ORG_CLASSES.split())}


SUFFIX = re.compile(r"\b(llc|l l c|inc|incorporated|corp|corporation|co|company|ltd|limited|lp|llp|plc|"
                    r"the|pllc|pc|na|sa|nv|ag|gmbh|holdings?|group|international|intl|services|svcs)\b")
KEEP_SUFFIX = re.compile(r"\b(inc|corporation|corp|company|llc|ltd|co)\b\.?", re.I)


def norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = SUFFIX.sub(" ", s)
    return re.sub(r"\s+", " ", s).strip()


def _case(t: str) -> str:
    t = t.title().replace("'S", "'s")
    t = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), t)
    return re.sub(r"\b(Llc|Lp|Llp|Ii|Iii|Iv|Usa|Us|Ibm|Cgi|Bae|Ge|Hii|Ucl?a?)\b", lambda m: m.group(1).upper(), t)


def name_variants(name: str) -> list[str]:
    """Candidate Wikidata labels for a USAspending legal name (labels are case-sensitive)."""
    base = re.sub(r"\s+", " ", re.sub(r"[,.]", "", name)).strip()
    base = re.sub(r"^THE\s+", "", base, flags=re.I)
    stripped = re.sub(r"\s+", " ", KEEP_SUFFIX.sub(" ", base)).strip()
    out = []
    for v in (stripped, base):
        t = _case(v)
        out += [t, t.replace(" And ", " and ").replace(" Of ", " of ").replace(" For ", " for "), t.replace(" And ", " & ")]
        if len(v) <= 6:
            out.append(v)
    for suf in (" Corporation", " Inc.", " Company", " Incorporated", " Corp.", " Inc", " LLC"):
        out.append(_case(stripped) + suf)
    return [x for x in dict.fromkeys(out) if x]


def prefix_variants(name: str) -> list[str]:
    """Parent roll-up candidates: leading 1-2 words (e.g. HUMANA GOVERNMENT BUSINESS INC -> Humana)."""
    words = re.sub(r"[,.]", "", re.sub(r"^THE\s+", "", name, flags=re.I)).split()
    out = []
    for n in (2, 1):
        if len(words) > n:
            w = " ".join(words[:n])
            if len(w) >= 5:
                out.append(_case(w))
    return out


def stage_resolve() -> None:
    recipients = load("recipients.json")
    exact_v = {r["uei"]: name_variants(r["name"]) for r in recipients}
    prefix_v = {r["uei"]: prefix_variants(r["name"]) for r in recipients}
    # explicit, documented aliases: USAspending legal name -> Wikidata label
    for r in recipients:
        k = norm(r["name"])
        for needle, lab in ALIASES.items():
            if k.startswith(needle):
                exact_v[r["uei"]] = exact_v[r["uei"]] + [lab]

    def run(names: list[str], extra: str) -> dict[str, set[str]]:
        def one(batch: list[str]) -> list[tuple[str, str]]:
            vals = " ".join('"%s"@en' % n.replace("\\", "\\\\").replace('"', '\\"') for n in batch)
            q = ("SELECT DISTINCT ?name ?item WHERE { VALUES ?name { %s } "
                 "{ ?item rdfs:label ?name } UNION { ?item skos:altLabel ?name } %s %s }" % (vals, org_filter("item"), extra))
            return [(b["name"]["value"], qid(b, "item")) for b in sparql(q)]
        hits: dict[str, set[str]] = {}
        for res in pmap(one, batches(names, 40), workers=1):
            for n, q in res:
                hits.setdefault(n, set()).add(q)
        return hits

    ex_hits = run(sorted({v for vs in exact_v.values() for v in vs}), "")
    pre_hits = run(sorted({v for vs in prefix_v.values() for v in vs}),
                   "FILTER EXISTS { ?item wdt:P414 [] }")  # roll-ups only to exchange-listed parents
    resolved, stats = [], {"exact": 0, "prefix_rollup": 0, "ambiguous": 0, "none": 0}
    for r in recipients:
        u = r["uei"]
        for method, variants, hits in (("exact_label_or_alias", exact_v[u], ex_hits), ("prefix_rollup_listed_parent", prefix_v[u], pre_hits)):
            cands = {q for v in variants for q in hits.get(v, ())}
            if len(cands) == 1:
                q = next(iter(cands))
                how = next(v for v in variants if q in hits.get(v, ()))
                stats["exact" if method.startswith("exact") else "prefix_rollup"] += 1
                resolved.append({"uei": u, "name": r["name"], "qid": q, "label": how, "amount": r["amount"],
                                 "method": method, "matched_variant": how})
                break
            if len(cands) > 1:
                stats["ambiguous"] += 1
                break
        else:
            stats["none"] += 1
    save("resolved.json", resolved)
    print(f"resolved {len(resolved)}/{len(recipients)}  {stats}")


ALIASES = {"space exploration technologies": "SpaceX", 
           "rtx": "RTX Corporation", "raytheon": "RTX Corporation", "huntington ingalls": "Huntington Ingalls Industries",
           "northrop grumman": "Northrop Grumman", "johns hopkins university": "Johns Hopkins University"}


# ---------------------------------------------------------------- 3. parents + people
EXEC_PROPS = {"P169": "CEO_OF", "P3320": "BOARD_MEMBER_OF", "P488": "BOARD_MEMBER_OF", "P112": "FOUNDED"}
LABEL = 'SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }'


WD_API = "https://www.wikidata.org/w/api.php"
REST_UA = {"User-Agent": "relate-hackathon-research/1.0"}
QLEVER = "https://qlever.dev/api/wikidata"
ORG_CLASS_SET = set(ORG_CLASSES.split())
BUSINESS_PROPS = ("P452", "P414", "P749", "P159", "P1128")


def get_entities(qids, props="claims|labels") -> dict[str, dict]:
    """Wikidata REST wbgetentities, 50 ids per call, ~1s apart, cached by URL in data/v3/raw."""
    out: dict[str, dict] = {}
    for chunk in batches(set(qids), 50):
        qs = urllib.parse.urlencode({"action": "wbgetentities", "ids": "|".join(chunk), "props": props,
                                     "languages": "en", "format": "json"}, safe="|")
        out.update(json.loads(http(f"{WD_API}?{qs}", headers=REST_UA, gap=1.0)).get("entities", {}))
    return out


def claim_ids(e: dict, prop: str) -> list[str]:
    out = []
    for c in e.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and "id" in v:
            out.append(v["id"])
    return out


def wd_date(snaks) -> str | None:
    for sn in snaks or []:
        v = sn.get("datavalue", {}).get("value")
        if isinstance(v, dict) and "time" in v:
            t = v["time"].lstrip("+")[:10]
            prec = v.get("precision", 11)
            if prec <= 9:
                t = t[:4] + "-01-01"
            elif prec == 10:
                t = t[:7] + "-01"
            return t if not t.startswith("0000") else None
    return None


def qualified(e: dict, prop: str) -> list[tuple[str, str | None, str | None]]:
    out = []
    for c in e.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and "id" in v:
            q = c.get("qualifiers", {})
            out.append((v["id"], wd_date(q.get("P580")), wd_date(q.get("P582"))))
    return out


def lbl(e: dict) -> str:
    return e.get("labels", {}).get("en", {}).get("value", "")


def is_orgish(e: dict) -> bool:
    p31 = set(claim_ids(e, "P31"))
    return "Q5" not in p31 and (bool(p31 & ORG_CLASS_SET) or any(e.get("claims", {}).get(x) for x in BUSINESS_PROPS))


def stage_entities() -> None:
    seeds = {r["qid"] for r in load("resolved.json")}
    ents: dict[str, dict] = {}
    known, frontier = set(seeds), set(seeds)
    cand_edges: dict[tuple[str, str], str] = {}
    for hop in range(3):
        got = get_entities(frontier)
        ents.update(got)
        new = set()
        for q, e in got.items():
            for prop in ("P749", "P127"):
                for p in claim_ids(e, prop):
                    if p != q:
                        cand_edges.setdefault((q, p), prop)
                        new.add(p)
        pe = get_entities(new - set(ents))
        ents.update(pe)
        new = {p for p in new if p in ents and is_orgish(ents[p])}
        frontier = new - known
        known |= new
        print(f"hop {hop + 1}: {len(frontier)} new parent orgs", flush=True)
    org_edges = [{"child": c, "parent": p, "via": v} for (c, p), v in cand_edges.items()
                 if c in known and p in known]
    save("org_edges.json", org_edges)
    save("org_labels.json", {q: lbl(ents[q]) or q for q in known if q in ents})

    exec_props = {"P169": "CEO_OF", "P3320": "BOARD_MEMBER_OF", "P488": "BOARD_MEMBER_OF", "P112": "FOUNDED"}
    person_org = []
    for q in known:
        for prop, rel in exec_props.items():
            for pid, st, en in qualified(ents.get(q, {}), prop):
                person_org.append({"person": pid, "org": q, "rel": rel, "prop": prop, "start": st, "end": en})
    pents = get_entities({r["person"] for r in person_org})
    humans = {p for p, e in pents.items() if "Q5" in claim_ids(e, "P31")}
    person_org = [r for r in person_org if r["person"] in humans]
    emp = [{"person": p, "org": o, "start": st, "end": en} for p in humans for o, st, en in qualified(pents[p], "P108")]
    pos = [{"person": p, "position": o, "start": st, "end": en} for p in humans for o, st, en in qualified(pents[p], "P39")]
    save("person_org.json", person_org)
    save("person_labels.json", {p: lbl(pents[p]) or p for p in humans})
    save("person_employers.json", emp)
    save("person_positions.json", pos)
    print(f"orgs {len(known)}, parent edges {len(org_edges)}, exec/board/founder edges {len(person_org)}, "
          f"people {len(humans)}, P108 {len(emp)}, P39 {len(pos)}")


DEPTS = ["Defense", "State", "the Treasury", "the Interior", "Agriculture", "Commerce", "Labor",
         "Health and Human Services", "Housing and Urban Development", "Transportation", "Energy",
         "Education", "Veterans Affairs", "Homeland Security", "the Army", "the Navy", "the Air Force"]
# position-label regex -> USAspending toptier agency name (first match wins)
POSITION_AGENCY = [
    (r"secretary of (the )?(army|navy|air force)|chief of staff of the (army|air force)|chief of naval operations|"
     r"commandant of the marine corps|chief of space operations|chairman of the joint chiefs|vice chairman of the joint chiefs|"
     r"chief of the national guard bureau|secretary of defense|under secretary of defense|deputy secretary of defense|"
     r"under secretary of the (army|navy|air force)|(under|assistant) secretary of (the )?(army|navy|air force|defense)|"
     r"director of the (defense|national geospatial|missile defense)|director of the defense", "Department of Defense"),
    (r"secretary of state|under secretary of state|deputy secretary of state", "Department of State"),
    (r"secretary of the treasury|under secretary of the treasury|deputy secretary of the treasury|commissioner of internal revenue|comptroller of the currency", "Department of the Treasury"),
    (r"secretary of the interior|deputy secretary of the interior|under secretary of the interior", "Department of the Interior"),
    (r"secretary of agriculture|deputy secretary of agriculture|under secretary of agriculture", "Department of Agriculture"),
    (r"secretary of commerce|deputy secretary of commerce|under secretary of commerce", "Department of Commerce"),
    (r"secretary of labor|deputy secretary of labor|under secretary of labor", "Department of Labor"),
    (r"secretary of health|deputy secretary of health|under secretary of health|commissioner of food and drugs|director of the centers for disease|director of the national institutes of health|administrator of the centers for medicare", "Department of Health and Human Services"),
    (r"secretary of housing|deputy secretary of housing", "Department of Housing and Urban Development"),
    (r"secretary of transportation|deputy secretary of transportation|administrator of the federal aviation", "Department of Transportation"),
    (r"secretary of energy|deputy secretary of energy|under secretary of energy", "Department of Energy"),
    (r"secretary of education|deputy secretary of education|under secretary of education", "Department of Education"),
    (r"secretary of veterans affairs|deputy secretary of veterans affairs|under secretary of veterans", "Department of Veterans Affairs"),
    (r"secretary of homeland security|deputy secretary of homeland security|under secretary of homeland security|commandant of the coast guard|"
     r"administrator of the federal emergency|director of u\.s\. immigration|director of u\.s\. citizenship|director of the cybersecurity|"
     r"administrator of the transportation security|commissioner of u\.s\. customs|director of the u\.s\. secret service", "Department of Homeland Security"),
    (r"attorney general|director of the federal bureau of investigation|deputy director of the federal bureau|administrator of the drug enforcement|"
     r"solicitor general|director of the bureau of alcohol", "Department of Justice"),
    (r"administrator of nasa|deputy administrator of nasa", "National Aeronautics and Space Administration"),
    (r"administrator of the environmental protection|deputy administrator of the environmental", "Environmental Protection Agency"),
    (r"administrator of the small business", "Small Business Administration"),
    (r"administrator of general services|administrator of the general services", "General Services Administration"),
    (r"commissioner of social security", "Social Security Administration"),
    (r"administrator of the agency for international development|administrator of the u\.s\. agency for international development", "Agency for International Development"),
    (r"director of the office of management and budget", "Executive Office of the President"),
    (r"director of the national science foundation", "National Science Foundation"),
    (r"director of the office of personnel management", "Office of Personnel Management"),
    (r"chair(man|woman|person)? of the (securities and exchange|federal trade|federal communications|nuclear regulatory|commodity futures)", None),
]
POSITION_AGENCY_RES = [(re.compile(p, re.I), a) for p, a in POSITION_AGENCY]
AGENCY_CHAIRS = {"securities and exchange": "Securities and Exchange Commission", "federal trade": "Federal Trade Commission",
                 "federal communications": "Federal Communications Commission", "nuclear regulatory": "Nuclear Regulatory Commission",
                 "commodity futures": "Commodity Futures Trading Commission"}


def agency_for_position(lbl: str) -> str | None:
    for rx, ag in POSITION_AGENCY_RES:
        m = rx.search(lbl)
        if m:
            if ag is None:
                for k, v in AGENCY_CHAIRS.items():
                    if k in lbl.lower():
                        return v
                return None
            return ag
    return None



def qlever(query: str) -> list[dict]:
    body = http(QLEVER, data=urllib.parse.urlencode({"query": query}).encode(),
                headers={"Accept": "application/sparql-results+json", "User-Agent": REST_UA["User-Agent"],
                         "Content-Type": "application/x-www-form-urlencoded"}, gap=2.0, timeout=300)
    return json.loads(body)["results"]["bindings"]


def stage_officials() -> None:
    # (1) holders of US-jurisdiction positions, from QLever (QLever returns full IRIs / typed literals)
    q = """PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX p: <http://www.wikidata.org/prop/>
PREFIX ps: <http://www.wikidata.org/prop/statement/>
PREFIX pq: <http://www.wikidata.org/prop/qualifier/>
SELECT ?pos ?label ?person ?start ?end WHERE {
  ?pos wdt:P1001 wd:Q30 . ?pos rdfs:label ?label . FILTER(LANG(?label) = "en")
  FILTER(REGEX(?label, "secretary|administrator of|director of the (federal bureau|central intel|national science|national institutes|office of management|national security agency|defense|centers)|chief of|commandant|attorney general|chair(man|woman|person)? of the (joint|securities|federal trade|federal communications|nuclear|commodity)|commissioner of (social|food|internal)|solicitor general|comptroller of the currency", "i"))
  ?person p:P39 ?s . ?s ps:P39 ?pos . ?person wdt:P31 wd:Q5 .
  OPTIONAL { ?s pq:P580 ?start } OPTIONAL { ?s pq:P582 ?end }
}"""
    rows = qlever(q)
    terms = {}
    for b in rows:
        title = val(b, "label")
        ag = agency_for_position(title)
        if not ag:
            continue
        person, pos = qid(b, "person"), qid(b, "pos")
        terms[(person, pos, day(b, "start"))] = {"person": person, "position": pos, "title": title, "agency": ag,
                                                  "start": day(b, "start"), "end": day(b, "end")}
    print(f"QLever rows {len(rows)}, mapped agency terms {len(terms)}")
    # (2) people from step 1 whose P39 maps to an agency
    labels = {}
    pp = load("person_positions.json")
    posents = get_entities({r["position"] for r in pp}, props="labels")
    known_people = 0
    for r in pp:
        title = lbl(posents.get(r["position"], {}))
        ag = agency_for_position(title) if title else None
        if ag and (r["person"], r["position"], r["start"]) not in terms:
            terms[(r["person"], r["position"], r["start"])] = {**r, "title": title, "agency": ag}
            known_people += 1
    print(f"+{known_people} terms from step-1 people")
    people = sorted({t["person"] for t in terms.values()})
    pents = get_entities(people)
    humans = {p for p in people if p in pents and "Q5" in claim_ids(pents[p], "P31")}
    out_pos = [{**t, "source_url": f"https://www.wikidata.org/wiki/{t['person']}"} for t in terms.values() if t["person"] in humans]
    emp = [{"person": p, "org": o, "start": st, "end": en} for p in humans for o, st, en in qualified(pents[p], "P108")]
    save("officials.json", {"positions": out_pos, "employers": emp, "labels": {p: lbl(pents[p]) or p for p in humans}})
    print(f"official terms {len(out_pos)}, people {len(humans)}, P108 statements {len(emp)}")


STAGES = {"usaspending": stage_usaspending, "resolve": stage_resolve, "entities": stage_entities, "officials": stage_officials}

if __name__ == "__main__":
    which = sys.argv[1] if len(sys.argv) > 1 else "all"
    for name, fn in STAGES.items():
        if which in ("all", name):
            print(f"== {name}")
            fn()

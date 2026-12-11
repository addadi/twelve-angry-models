#!/usr/bin/env python3
"""Pull a bounded ownership + people subgraph from Wikidata (SPARQL, no key).

Three edge families, each a single query over a fixed seed set:

  OWNED_BY   (subsidiary) -> (parent)         P127, 2 hops up from seeds
  SUBSIDIARY (parent) -> (subsidiary)         reverse, kept separately for clarity
  BOARD_OF / CEO_OF / EMPLOYS (person) -> (org)  P3320 / P169 / P108
  INDUSTRY / COUNTRY (org) -> (concept)       P452 / P17

Everything is written as plain JSON so the loader is independent of the network.
Re-run any time; the output is deterministic for a given Wikidata snapshot.
"""
from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "data"
OUT.mkdir(exist_ok=True)

UA = "relate-hackathon/0.1 (who-benefits; research; contact: guy)"
ENDPOINTS = [  # tried in order; a 429 from the first switches to the next for the rest of the run
    ("https://qlever.dev/api/wikidata", 1.5, "qlever"),                           # mirror; fast, but throttles per IP
    ("https://query.wikidata.org/sparql", 65.0, "wikidata"),                      # canonical; 1 req/min during outages
]
_endpoint_idx = 0
ENDPOINT = ENDPOINTS[0][0]
PREFIXES = ("PREFIX wdt: <http://www.wikidata.org/prop/direct/> "
            "PREFIX wd: <http://www.wikidata.org/entity/> "
            "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#> ")

# Seed organizations: defence primes, AI labs, and the private-equity firms
# that sit above hundreds of defence suppliers. Deliberately small so the
# graph stays readable and the pull takes seconds, not minutes.
SEEDS: dict[str, str] = {
    # QIDs resolved with the Wikidata search API (wbsearchentities) — never hand-typed.
    "Q7240": "Lockheed Martin",
    "Q880942": "Blackstone Inc.",
    "Q926806": "The Carlyle Group",
    "Q5531717": "General Atlantic",
    "Q2047336": "Palantir Technologies",
    "Q21708200": "OpenAI",
    "Q116758847": "Anthropic",
    "Q193701": "SpaceX",
    "Q66": "Boeing",
    "Q89368734": "RTX",                      # labelled "RTX" in Wikidata; "RTX Corporation" on USAspending
    "Q329953": "Northrop Grumman Corporation",
    "Q502940": "General Dynamics",
    "Q30291091": "L3Harris Technologies",
    "Q61918830": "Anduril Industries",
    "Q739416": "BAE Systems",
}


_last_call = 0.0
MIN_INTERVAL = ENDPOINTS[0][1]


def _switch_endpoint() -> bool:
    """Fall back to the next endpoint; returns False when none are left."""
    global _endpoint_idx, ENDPOINT, MIN_INTERVAL
    if _endpoint_idx + 1 >= len(ENDPOINTS):
        return False
    _endpoint_idx += 1
    ENDPOINT, MIN_INTERVAL, name = ENDPOINTS[_endpoint_idx]
    print(f"  endpoint -> {name} (pacing {MIN_INTERVAL:.0f}s)", file=sys.stderr)
    return True


def sparql(query: str, retries: int = 5) -> list[dict]:
    """Run a query and return bindings with plain values (labels in English)."""
    global _last_call
    if "PREFIX" not in query:
        query = PREFIXES + query
    # POST the query: VALUES clauses with hundreds of QIDs exceed GET URL limits.
    body = urllib.parse.urlencode({"format": "json", "query": query}).encode()
    req = urllib.request.Request(ENDPOINT, data=body, headers={
        "User-Agent": UA, "Accept": "application/sparql-results+json",
        "Content-Type": "application/x-www-form-urlencoded"})
    for attempt in range(retries):
        wait = MIN_INTERVAL - (time.monotonic() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()
        try:
            t0 = time.time()
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.load(resp)
            print(f"  query ok in {time.time()-t0:.1f}s -> {len(data['results']['bindings'])} rows", file=sys.stderr)
            break
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and attempt < retries - 1:
                if _switch_endpoint():
                    continue
                retry_after = exc.headers.get("Retry-After")
                wait = int(retry_after) if retry_after and retry_after.isdigit() else 120
                print(f"  429 rate-limited, sleeping {wait}s", file=sys.stderr)
                time.sleep(wait)
                continue
            raise
        except Exception as exc:  # 500 / timeout: back off and retry
            if attempt == retries - 1:
                raise
            wait = 15 * (attempt + 1)
            print(f"  retry in {wait}s after {exc.__class__.__name__}: {exc}", file=sys.stderr)
            time.sleep(wait)
    rows = []
    head = data["head"].get("vars", [])
    for b in data["results"]["bindings"]:
        rows.append({k: b[k]["value"] if k in b else "" for k in head})
    return rows


def seed_values() -> str:
    return " ".join(f"wd:{q}" for q in SEEDS)


def labels(*vars: str) -> str:
    """English labels via rdfs:label (works on QLever; no wikibase:label service)."""
    return "\n".join(f'OPTIONAL {{ ?{v} rdfs:label ?{v}Label . FILTER(lang(?{v}Label) IN ("en", "mul")) }}' for v in vars)


LABEL_SERVICE = labels("child", "parent")  # default; each query overrides below


def fetch_orgs_and_ownership() -> tuple[list[dict], list[dict]]:
    """Corporate structure (P749 parent organisation) and stakes (P127 owned by),
    two hops around the seeds. Each edge carries kind=parent_org|owned_by."""
    q = f"""
    SELECT DISTINCT ?child ?childLabel ?parent ?parentLabel ?kind WHERE {{
      VALUES ?seed {{ {seed_values()} }}
      {{ ?child wdt:P749 ?parent . ?parent wdt:P749 ?seed . BIND("parent_org" AS ?kind) }}
      UNION {{ ?child wdt:P749 ?seed . BIND(?seed AS ?parent) . BIND("parent_org" AS ?kind) }}
      UNION {{ ?seed wdt:P749 ?parent . BIND(?seed AS ?child) . BIND("parent_org" AS ?kind) }}
      UNION {{ ?child wdt:P127 ?parent . ?parent wdt:P127 ?seed . BIND("owned_by" AS ?kind) }}
      UNION {{ ?child wdt:P127 ?parent . ?parent wdt:P749 ?seed . BIND("owned_by" AS ?kind) }}
      UNION {{ ?child wdt:P127 ?seed . BIND(?seed AS ?parent) . BIND("owned_by" AS ?kind) }}
      UNION {{ ?seed wdt:P127 ?parent . BIND(?seed AS ?child) . BIND("owned_by" AS ?kind) }}
      OPTIONAL {{ ?child rdfs:label ?childLabel . FILTER(lang(?childLabel) IN ("en", "mul")) }}
      OPTIONAL {{ ?parent rdfs:label ?parentLabel . FILTER(lang(?parentLabel) IN ("en", "mul")) }}
    }}
    """
    edges = sparql(q)
    orgs: dict[str, dict] = {}
    for e in edges:
        for qid, label in ((e["child"], e.get("childLabel", "")), (e["parent"], e.get("parentLabel", ""))):
            qid = qid.rsplit("/", 1)[-1]
            orgs.setdefault(qid, {"qid": qid, "name": label or qid})
        e["child"] = e["child"].rsplit("/", 1)[-1]
        e["parent"] = e["parent"].rsplit("/", 1)[-1]
        e.pop("childLabel", None); e.pop("parentLabel", None)
    for qid, name in SEEDS.items():  # a seed with no ownership edges is still an org
        orgs.setdefault(qid, {"qid": qid, "name": name})
    return list(orgs.values()), edges


def wbgetentities(qids: list[str]) -> dict[str, dict]:
    """Entity claims + English labels via the wikidata REST API (50 ids per call)."""
    out: dict[str, dict] = {}
    for i in range(0, len(qids), 50):
        chunk = qids[i:i + 50]
        url = ("https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode({
            "action": "wbgetentities", "ids": "|".join(chunk), "props": "claims|labels",
            "languages": "en|mul", "format": "json"}))
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.load(resp)
        for qid, ent in data.get("entities", {}).items():
            if "missing" not in ent:
                out[qid] = ent
        time.sleep(0.4)
    return out


def first_claim_qid(ent: dict, prop: str) -> str | None:
    for c in ent.get("claims", {}).get(prop, []):
        dv = c.get("mainsnak", {}).get("datavalue", {})
        if dv.get("type") == "wikibase-entityid":
            return "Q" + str(dv["value"]["id"]) if not str(dv["value"]["id"]).startswith("Q") else str(dv["value"]["id"])
    return None


def fetch_org_facts(qids: list[str]) -> list[dict]:
    """Industry, country, ticker, inception and instance-of types for every org.
    Tries the wikidata REST API first (wbgetentities, 50 ids/call, cheap), and falls
    back to lean SPARQL chunks when the API rate-limits."""
    try:
        return _facts_via_api(qids)
    except urllib.error.HTTPError as exc:
        print(f"  REST API {exc.code}; falling back to SPARQL chunks", file=sys.stderr)
    return _facts_via_sparql(qids)


def _facts_via_api(qids: list[str]) -> list[dict]:
    ents = wbgetentities(qids)
    concept_qids = sorted({q for e in ents.values() for p in ("P452", "P17", "P31") if (q := first_claim_qid(e, p))})
    clabels = {}
    for q, e in (wbgetentities(concept_qids).items() if concept_qids else []):
        labs = e.get("labels", {}); clabels[q] = (labs.get("en") or labs.get("mul") or {}).get("value", q)
    org_labels = {o["qid"]: o["name"] for o in ORG_NAMES}
    out = []
    for qid, e in ents.items():
        ind, ctry = first_claim_qid(e, "P452"), first_claim_qid(e, "P17")
        ticker = next((c["mainsnak"]["datavalue"]["value"] for c in e.get("claims", {}).get("P249", [])
                       if c.get("mainsnak", {}).get("datavalue", {}).get("type") == "string"), "")
        incep = next((c["mainsnak"]["datavalue"]["value"].get("time", "") for c in e.get("claims", {}).get("P571", [])
                      if c.get("mainsnak", {}).get("datavalue", {}).get("type") == "time"), "").lstrip("+")[:10]
        # all P31 values ("instance of"), not just the first
        types = [clabels.get(first_claim_qid({"claims": {"P31": [c]}}, "P31"), "?") for c in e.get("claims", {}).get("P31", [])]
        _labs = e.get("labels", {})
        out.append({"org": qid, "orgLabel": org_labels.get(qid) or ( _labs.get("en") or _labs.get("mul") or {}).get("value", ""),
                    "industryLabel": clabels.get(ind, ind or ""), "countryLabel": clabels.get(ctry, ctry or ""),
                    "ticker": ticker, "inception": incep, "types": [t for t in types if t != "?"]})
    print(f"  facts for {len(out)} orgs via REST ({len(concept_qids)} concepts)", file=sys.stderr)
    return out


def _facts_via_sparql(qids: list[str]) -> list[dict]:
    rows: list[dict] = []
    ql = list(qids)
    for i in range(0, len(ql), 250):
        vals = " ".join(f"wd:{q}" for q in ql[i:i + 250])
        q = f"""SELECT ?org ?industry ?country ?ticker ?inception ?type WHERE {{
          VALUES ?org {{ {vals} }}
          OPTIONAL {{ ?org wdt:P452 ?industry }}
          OPTIONAL {{ ?org wdt:P17 ?country }}
          OPTIONAL {{ ?org wdt:P249 ?ticker }}
          OPTIONAL {{ ?org wdt:P571 ?inception }}
          OPTIONAL {{ ?org wdt:P31 ?type }}
        }}"""
        rows += sparql(q)
    concepts = sorted({r[k].rsplit("/", 1)[-1] for r in rows for k in ("industry", "country", "type") if r.get(k)})
    clabels: dict[str, str] = {}
    for i in range(0, len(concepts), 300):
        vals = " ".join(f"wd:{c}" for c in concepts[i:i + 300])
        q = f"""SELECT ?c ?l WHERE {{ VALUES ?c {{ {vals} }} ?c rdfs:label ?l . FILTER(lang(?l) IN ("en", "mul")) }}"""
        for r in sparql(q):
            clabels[r["c"].rsplit("/", 1)[-1]] = r["l"]
    org_labels = {o["qid"]: o["name"] for o in ORG_NAMES}
    by_org: dict[str, dict] = {}
    for r in rows:
        oq = r["org"].rsplit("/", 1)[-1]
        o = by_org.setdefault(oq, {"org": oq, "orgLabel": org_labels.get(oq, ""), "types": []})
        ind = r.get("industry", "").rsplit("/", 1)[-1] if r.get("industry") else ""
        ctry = r.get("country", "").rsplit("/", 1)[-1] if r.get("country") else ""
        if ind: o["industryLabel"] = clabels.get(ind, ind)
        if ctry: o["countryLabel"] = clabels.get(ctry, ctry)
        if r.get("ticker"): o["ticker"] = r["ticker"]
        if r.get("inception"): o["inception"] = r["inception"].lstrip("+")[:10]
        if r.get("type"):
            tq = r["type"].rsplit("/", 1)[-1]
            if clabels.get(tq, tq) not in o["types"]: o["types"].append(clabels.get(tq, tq))
    out = []
    for o in by_org.values():
        for k in ("industryLabel", "countryLabel", "ticker", "inception"): o.setdefault(k, "")
        out.append(o)
    print(f"  facts for {len(out)} orgs via SPARQL", file=sys.stderr)
    return out


ORG_NAMES: list[dict] = []  # filled in main() before fetch_org_facts so labels can be attached


def fetch_people() -> tuple[list[dict], list[dict]]:
    """Board members, CEOs and employees of every org in scope, plus the
    people's other board seats (the interlock edges)."""
    values = " ".join(f"wd:{q}" for q in SEEDS)
    q = f"""
    SELECT DISTINCT ?person ?personLabel ?org ?orgLabel ?role WHERE {{
      VALUES ?org {{ {values} }}
      {{ ?org wdt:P3320 ?person . BIND("BOARD_MEMBER" AS ?role) }}
      UNION {{ ?org wdt:P169 ?person . BIND("CEO" AS ?role) }}
      UNION {{ ?org wdt:P108 ?person . BIND("EMPLOYEE" AS ?role) }}
      {labels("person", "org")}
    }}
    """
    rels = sparql(q)
    people: dict[str, dict] = {}
    for r in rels:
        r["person"] = r["person"].rsplit("/", 1)[-1]
        r["org"] = r["org"].rsplit("/", 1)[-1]
        people.setdefault(r["person"], {"qid": r["person"], "name": r.get("personLabel", "")})
        r.pop("personLabel"); r.pop("orgLabel")
    # Second pass: where else do these people sit? That's the interlock.
    rels2 = []
    plist = list(people)
    for i in range(0, len(plist), 60):
        pv = " ".join(f"wd:{q}" for q in plist[i:i + 60])
        rels2 += sparql(PEOPLE_SECOND_PASS.format(pv=pv, labels=labels("person", "org")))
        time.sleep(1.0)
    for r in rels2:
        r["person"] = r["person"].rsplit("/", 1)[-1]
        r["org"] = r["org"].rsplit("/", 1)[-1]
        orgs_extra.setdefault(r["org"], {"qid": r["org"], "name": r.get("orgLabel", "")})
    return list(people.values()), rels + rels2


orgs_extra: dict[str, dict] = {}


PEOPLE_SECOND_PASS = """
    SELECT DISTINCT ?person ?personLabel ?org ?orgLabel ?role WHERE {{
      VALUES ?person {{ {pv} }}
      {{ ?person wdt:P108 ?org . BIND("EMPLOYEE" AS ?role) }}
      UNION {{ ?person ^wdt:P3320 ?org . BIND("BOARD_MEMBER" AS ?role) }}
      UNION {{ ?person ^wdt:P169 ?org . BIND("CEO" AS ?role) }}
      {labels}
    }}
    """


def fetch_contracts() -> list[dict]:
    """USAspending: FY2025 federal contract obligations to seed-named recipients."""
    out = []
    for qid, name in SEEDS.items():
        body = json.dumps({
            "filters": {
                "award_type_codes": ["A", "B", "C", "D"],
                "time_period": [{"start_date": "2025-01-01", "end_date": "2025-12-31"}],
                "keywords": [name],
            },
            "fields": ["Recipient Name", "Awarding Agency", "Awarding Sub Agency", "Award Amount", "Award Description", "Award ID"],
            "limit": 40, "page": 1,
        }).encode()
        req = urllib.request.Request(
            "https://api.usaspending.gov/api/v2/search/spending_by_award/",
            data=body, headers={"Content-Type": "application/json", "User-Agent": UA},
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.load(resp)
        except Exception as exc:
            print(f"  usaspending: {name}: {exc}", file=sys.stderr)
            continue
        for r in data.get("results", []):
            amt = r.get("Award Amount") or 0
            try:
                amt = float(amt)
            except (TypeError, ValueError):
                amt = 0.0
            out.append({
                "seed_qid": qid, "seed_name": name,
                "recipient": r.get("Recipient Name"),
                "agency": r.get("Awarding Agency"),
                "sub_agency": r.get("Awarding Sub Agency"),
                "amount": amt,
                "description": (r.get("Award Description") or "")[:300],
                "award_id": r.get("Award ID"),
            })
        time.sleep(0.3)
    return out


NON_ORG_TYPES = ("patent", "trademark", "website", "software", "film", "song", "book", "musical work", "video game")


def drop_non_orgs(orgs: list[dict], edges: list[dict], facts: list[dict]) -> tuple[list[dict], list[dict]]:
    """Wikidata uses P127 for patent/trademark ownership too. Keep only organisations."""
    types = {f["org"]: [t.lower() for t in f.get("types", [])] for f in facts}
    def is_org(q):
        return not any(any(k in t for k in NON_ORG_TYPES) for t in types.get(q, []))
    kept_orgs = [o for o in orgs if is_org(o["qid"])]
    kept_edges = [e for e in edges if is_org(e["child"]) and is_org(e["parent"])]
    print(f"  dropped {len(orgs)-len(kept_orgs)} non-organisation entities (patents etc.), "
          f"{len(edges)-len(kept_edges)} edges", file=sys.stderr)
    return kept_orgs, kept_edges


def repair_labels(orgs: list[dict]) -> int:
    """Give every org whose name is still its QID a proper English label."""
    todo = [o["qid"] for o in orgs if o["name"] == o["qid"]]
    if not todo:
        return 0
    labels: dict[str, str] = {}
    try:
        for q, e in wbgetentities(todo).items():
            labs = e.get("labels", {})
            l = (labs.get("en") or labs.get("mul") or {}).get("value")
            if l: labels[q] = l
    except urllib.error.HTTPError as exc:
        print(f"  REST API {exc.code}; labels via SPARQL", file=sys.stderr)
        for i in range(0, len(todo), 300):
            vals = " ".join(f"wd:{q}" for q in todo[i:i + 300])
            q = f"SELECT ?x ?l WHERE {{ VALUES ?x {{ {vals} }} ?x rdfs:label ?l . FILTER(lang(?l) IN (\"en\", \"mul\")) }}"
            for r in sparql(q):
                labels[r["x"].rsplit("/", 1)[-1]] = r["l"]
    fixed = 0
    for o in orgs:
        if o["name"] == o["qid"] and o["qid"] in labels:
            o["name"] = labels[o["qid"]]; fixed += 1
    print(f"  labels repaired for {fixed}/{len(todo)} orgs", file=sys.stderr)
    return fixed


def dump(name: str, obj) -> None:
    (OUT / name).write_text(json.dumps(obj, indent=1))
    print(f"  wrote data/{name} ({len(obj)} rows)", file=sys.stderr)


def main() -> None:
    if "--repair-labels" in sys.argv:  # operate on existing data/*.json only
        orgs = json.loads((OUT / "orgs.json").read_text()); facts = json.loads((OUT / "org_facts.json").read_text())
        ORG_NAMES[:] = orgs
        orgs, _ = drop_non_orgs(orgs, [], facts)
        repair_labels(orgs)
        names = {o["qid"]: o["name"] for o in orgs}
        for f in facts:
            if f.get("orgLabel") == f["org"]: f["orgLabel"] = names.get(f["org"], f["orgLabel"])
        edges = json.loads((OUT / "owned_by.json").read_text())
        _, edges = drop_non_orgs(orgs, edges, facts)
        dump("orgs.json", orgs); dump("org_facts.json", facts); dump("owned_by.json", edges)
        return
    print("wikidata: orgs + ownership (2 hops from seeds)...", file=sys.stderr)
    orgs, owned = fetch_orgs_and_ownership()
    dump("owned_by.json", owned); dump("orgs.json", orgs)
    print(f"  {len(orgs)} orgs, {len(owned)} OWNED_BY edges", file=sys.stderr)

    print("wikidata: org facts...", file=sys.stderr)
    ORG_NAMES[:] = orgs
    facts = fetch_org_facts([o["qid"] for o in orgs])
    dump("org_facts.json", facts)

    orgs, owned = drop_non_orgs(orgs, owned, facts)
    dump("orgs.json", orgs); dump("owned_by.json", owned)
    repair_labels(orgs)
    for f in facts:
        if f.get("orgLabel") == f["org"]:
            f["orgLabel"] = next((o["name"] for o in orgs if o["qid"] == f["org"]), f["orgLabel"])
    dump("orgs.json", orgs); dump("org_facts.json", facts)

    print("wikidata: people + interlocks...", file=sys.stderr)
    people, person_rels = fetch_people()
    for o in orgs_extra.values():
        if o["qid"] not in {x["qid"] for x in orgs}:
            orgs.append(o)
    dump("people.json", people); dump("person_org.json", person_rels); dump("orgs.json", orgs)
    print(f"  {len(people)} people, {len(person_rels)} person->org edges", file=sys.stderr)

    print("usaspending: FY2025 contracts to seed recipients...", file=sys.stderr)
    contracts = fetch_contracts()
    dump("contracts.json", contracts)
    print("done -> data/", file=sys.stderr)


if __name__ == "__main__":
    main()

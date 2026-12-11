#!/usr/bin/env python3
"""Load data/*.json into a Relate store. Idempotent: safe to run repeatedly.

Model (names come from the domain, not the files):

  (:Org {qid, name, ticker, inception})
  (:Person {qid, name})
  (:Agency {name})                          USAspending awarding agency / sub-agency
  (:Contract {award_id, amount, description, fiscal_year, sub_agency})
  (:Industry {name}), (:Country {name})

  (child)-[:SUBSIDIARY_OF {via}]->(parent)  corporate structure: Wikidata P749, or P127 when the
                                            holder is the sole recorded owner (via = sole_holder)
  (child)-[:OWNED_BY {owner_kind}]->(owner) stakes: holder = one of several (:Org:Holder),
                                            person = founder/executive stake (:Person)
  (person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF|MEMBER_OF]->(org)
  (org)-[:IN_INDUSTRY]->(industry), (org)-[:IN_COUNTRY]->(country)
  (contract)-[:AWARDED_TO]->(org)           recipient name -> Org (normalized match)
  (contract)-[:ISSUED_BY]->(agency)

Usage:
    python tools/load.py --store ./store/who-benefits        # directory form
    python tools/load.py --store ./store/who-benefits.rl     # single-file bundle
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

BATCH = 500

# USAspending uses legal names; Wikidata often the trading name. Documented, explicit, few.
ALIASES = {
    "space exploration technologies": "SpaceX",   # SPACE EXPLORATION TECHNOLOGIES CORP.
    "anduril": "Anduril Industries",
}


def rows(name: str) -> list[dict]:
    p = DATA / name
    if not p.exists():
        print(f"  ! {p} missing — run tools/fetch_wikidata.py first", file=sys.stderr)
        return []
    return json.loads(p.read_text())


def norm(s: str | None) -> str:
    """Normalize an organization name for matching (USAspending vs Wikidata)."""
    s = (s or "").lower()
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = re.sub(r"\b(inc|llc|ltd|plc|corp|corporation|co|company|sa|nv|the|group|holdings?)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


PROBE = os.environ.get("WHO_PROBE")  # e.g. WHO_PROBE=Q66 to watch for duplicates per statement


def run(db, query: str, params: dict | None = None, label: str = "") -> int:
    t = time.time()
    cur = db.execute(query, params or {})
    cur.consume()
    if PROBE:
        n = db.execute("MATCH (o:Org {qid: $p}) RETURN count(o) AS n", {"p": PROBE}).fetchone()["n"]
        m = db.execute("MATCH (o:Org) WHERE o.qid = $p RETURN count(o) AS n", {"p": PROBE}).fetchone()["n"]
        flag = "  <-- DUP" if m > 1 or n != m else ""
        print(f"    probe {PROBE}: index={n} scan={m}  after: {" ".join(l.strip() for l in query.strip().splitlines()[1:3])[:90]}{flag}", file=sys.stderr)
    n = cur.stats.get("nodes_created", 0) + cur.stats.get("relationships_created", 0) if hasattr(cur, "stats") else 0
    if label:
        print(f"  {label:<34} {time.time()-t:5.2f}s")
    return n


def chunks(xs: list, n: int):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def main() -> None:
    global DATA
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "store" / "who-benefits"))
    ap.add_argument("--data", default=str(DATA), help="Directory holding orgs.json etc.")
    ap.add_argument("--rebuild", action="store_true", help="MATCH (n) DETACH DELETE n first")
    args = ap.parse_args()
    DATA = Path(args.data)

    db = relate.connect(args.store)
    db.autocommit = False
    print(f"store: {args.store}")

    if args.rebuild:
        run(db, "MATCH (n) DETACH DELETE n", label="rebuild: wipe")

    # --- indexes first so MERGE lookups are indexed ---------------------------
    for q in (
        "CREATE INDEX org_qid IF NOT EXISTS FOR (o:Org) ON (o.qid)",
        "CREATE INDEX org_name IF NOT EXISTS FOR (o:Org) ON (o.name)",
        "CREATE INDEX person_qid IF NOT EXISTS FOR (p:Person) ON (p.qid)",
        "CREATE INDEX contract_id IF NOT EXISTS FOR (c:Contract) ON (c.award_id)",
    ):
        run(db, q)
    print("  indexes                             ok")

    # --- load inputs -------------------------------------------------------------
    orgs = rows("orgs.json")
    # Seeds are orgs even when Wikidata records no ownership edges for them.
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        from fetch_wikidata import SEEDS
        have = {o["qid"] for o in orgs}
        for qid, name in SEEDS.items():
            if qid not in have:
                orgs.append({"qid": qid, "name": name})
    except Exception as exc:
        print(f"  ! could not import SEEDS: {exc}", file=sys.stderr)
    people = rows("people.json")
    contracts = rows("contracts.json")
    facts = rows("org_facts.json")
    owned = rows("owned_by.json")
    person_org = rows("person_org.json")

    # org facts -> one record per org (industry, country, ticker, inception, types)
    seen: dict[str, dict] = {}
    for f in facts:
        o = seen.setdefault(f["org"], {})
        for k_src, k_dst in (("industryLabel", "industry"), ("countryLabel", "country"), ("ticker", "ticker")):
            if f.get(k_src) and k_dst not in o:
                o[k_dst] = f[k_src]
        if f.get("inception") and "inception" not in o:
            o["inception"] = f["inception"][:10]
        o.setdefault("types", [])
        for t in f.get("types", []):
            if t not in o["types"]:
                o["types"].append(t)

    # Wikidata records patent/trademark ownership with P127 too: never load those.
    NON_ORG = ("patent", "trademark", "website", "software", "film", "song", "book", "video game")

    def is_org(qid: str) -> bool:
        return not any(k in t.lower() for t in seen.get(qid, {}).get("types", []) for k in NON_ORG)

    orgs = [o for o in orgs if is_org(o["qid"])]
    owned = [r for r in owned if is_org(r["child"]) and is_org(r["parent"])]
    print(f"  organisations after dropping patents etc. {len(orgs)}")

    # --- nodes ----------------------------------------------------------------
    for b in chunks(orgs, BATCH):
        run(db, "UNWIND $rows AS r MERGE (o:Org {qid: r.qid}) SET o.name = coalesce(o.name, r.name)", {"rows": b})
    print(f"  Org nodes                           {len(orgs)}")
    for b in chunks(people, BATCH):
        run(db, "UNWIND $rows AS r MERGE (p:Person {qid: r.qid}) SET p.name = coalesce(p.name, r.name)", {"rows": b})
    print(f"  Person nodes                        {len(people)}")

    org_qids = {o["qid"] for o in orgs}
    for b in chunks([kv for kv in seen.items() if kv[0] in org_qids], BATCH):
        run(db, """UNWIND $rows AS r
                   MATCH (o:Org {qid: r[0]})
                   SET o.ticker = r[1].ticker, o.inception = r[1].inception
                   FOREACH (i IN CASE WHEN r[1].industry IS NULL THEN [] ELSE [r[1].industry] END |
                       MERGE (x:Industry {name: i}) MERGE (o)-[:IN_INDUSTRY]->(x))
                   FOREACH (c IN CASE WHEN r[1].country IS NULL THEN [] ELSE [r[1].country] END |
                       MERGE (x:Country {name: c}) MERGE (o)-[:IN_COUNTRY]->(x))""", {"rows": b})
    print(f"  Org facts (industry/country)        {len(org_qids)}")

    # --- relationships ----------------------------------------------------------
    # Corporate structure vs stakes. Wikidata's P749 ("parent organisation") is the
    # structure; P127 ("owned by") also records listed shareholders and founders.
    # A P127 holder *controls* when it is also the P749 parent or the sole recorded
    # holder (Blackstone -> Merlin Entertainments). Controlling edges become
    # SUBSIDIARY_OF (with `via` provenance); the rest become OWNED_BY stakes whose
    # target is :Org:Holder (one of several) or :Person (founder/executive stake).
    # "Who benefits" therefore walks one relationship type: SUBSIDIARY_OF.
    from collections import defaultdict
    holders_by_child: dict[str, int] = defaultdict(int)
    for r in owned:
        if r.get("kind") != "parent_org":
            holders_by_child[r["child"]] += 1
    structure = {(r["child"], r["parent"]) for r in owned if r.get("kind") == "parent_org"}
    parent_rows, owned_rows = [], []
    for r in owned:
        if r.get("kind") == "parent_org":
            parent_rows.append({"child": r["child"], "parent": r["parent"], "via": "p749"})
            continue
        if "human" in [t.lower() for t in seen.get(r["parent"], {}).get("types", [])]:
            owned_rows.append({"child": r["child"], "parent": r["parent"], "kind": "person"})
        elif (r["child"], r["parent"]) in structure:
            pass  # already a SUBSIDIARY_OF via p749
        elif holders_by_child[r["child"]] == 1:
            parent_rows.append({"child": r["child"], "parent": r["parent"], "via": "sole_holder"})
        else:
            owned_rows.append({"child": r["child"], "parent": r["parent"], "kind": "holder"})
    for b in chunks(parent_rows, BATCH):
        run(db, """UNWIND $rows AS r
                   MERGE (c:Org {qid: r.child}) SET c.name = coalesce(c.name, r.child)
                   MERGE (p:Org {qid: r.parent}) SET p.name = coalesce(p.name, r.parent)
                   MERGE (c)-[e:SUBSIDIARY_OF]->(p) SET e.via = r.via""", {"rows": b})
    print(f"  SUBSIDIARY_OF  p749={sum(r['via']=='p749' for r in parent_rows)} sole_holder={sum(r['via']=='sole_holder' for r in parent_rows)}")
    for k, label in (("holder", "Holder"), ("person", "Person")):
        part = [r for r in owned_rows if r["kind"] == k]
        for b in chunks(part, BATCH):
            # MERGE on the base label only (MERGE with two labels would not match an
            # existing :Org and would create a duplicate), then add the label with SET.
            base = "Org" if label == "Holder" else "Person"
            run(db, f"""UNWIND $rows AS r
                        MERGE (c:Org {{qid: r.child}}) SET c.name = coalesce(c.name, r.child)
                        MERGE (p:{base} {{qid: r.parent}})
                        SET p:{label}, p.name = coalesce(p.name, r.parent)
                        MERGE (c)-[e:OWNED_BY {{owner_kind: r.kind}}]->(p)""", {"rows": b})
    print(f"  OWNED_BY stakes: holder={sum(r['kind']=='holder' for r in owned_rows)} person={sum(r['kind']=='person' for r in owned_rows)}")

    role_rels = [r for r in person_org if r["role"] in ("BOARD_MEMBER", "CEO", "EMPLOYEE", "MEMBER_OF")]
    for role, typ in (("BOARD_MEMBER", "BOARD_MEMBER_OF"), ("CEO", "CEO_OF"), ("EMPLOYEE", "EMPLOYEE_OF"), ("MEMBER_OF", "MEMBER_OF")):
        part = [r for r in role_rels if r["role"] == role]
        for b in chunks(part, BATCH):
            run(db, f"""UNWIND $rows AS r
                        MATCH (p:Person {{qid: r.person}})
                        MERGE (o:Org {{qid: r.org}}) SET o.name = coalesce(o.name, r.org)
                        MERGE (p)-[:{typ}]->(o)""", {"rows": b})
    print(f"  person->org roles                   {len(role_rels)}")

    # --- contracts: match recipients to Orgs by normalized name -------------------
    # Resolve against the Orgs that actually exist in the store (never against a
    # lookup table that may disagree with the store), and verify the edge count.
    name_index: dict[str, list[str]] = {}
    cur = db.execute("MATCH (o:Org) RETURN o.qid AS qid, o.name AS name")
    for r in cur.fetchall():
        name_index.setdefault(norm(r["name"]), []).append(r["qid"])

    by_len = sorted(name_index.items(), key=lambda kv: -len(kv[0]))

    for alias, target in ALIASES.items():
        if alias not in name_index and norm(target) in name_index:
            name_index[alias] = name_index[norm(target)]

    def resolve(recipient: str) -> tuple[str | None, str]:
        """Exact normalised name first; else the longest org name that prefixes the
        recipient (a subsidiary rolls up to its known parent). The raw recipient name
        stays on the Contract node either way, and the match quality is stored on the edge."""
        key = norm(recipient)
        if key in name_index:
            return name_index[key][0], "exact"
        for org_key, qids in by_len:
            if len(org_key) >= 6 and key.startswith(org_key + " "):
                return qids[0], "prefix"
        return None, "none"

    matched, unmatched = 0, {}
    for c in contracts:
        qid, how = resolve(c["recipient"])
        if qid:
            c["_qid"], c["_match"] = qid, how
            matched += 1
        else:
            unmatched[c["recipient"]] = unmatched.get(c["recipient"], 0) + 1
    exact = sum(1 for c in contracts if c.get("_match") == "exact")
    print(f"  contracts matched to an Org         {matched}/{len(contracts)}  (exact {exact}, prefix {matched - exact})")
    if unmatched:
        top = sorted(unmatched.items(), key=lambda kv: -kv[1])[:5]
        print(f"    unmatched (top): {top}")

    crows = [{k: v for k, v in c.items() if not k.startswith("_") and k not in ("seed_qid", "seed_name")}
             | {"qid": c["_qid"], "match": c["_match"]} for c in contracts if "_qid" in c]
    for b in chunks(crows, BATCH):
        run(db, """UNWIND $rows AS r
                   MERGE (c:Contract {award_id: r.award_id})
                   SET c.amount = r.amount, c.description = r.description,
                       c.sub_agency = r.sub_agency, c.fiscal_year = 2025, c.recipient_name = r.recipient
                   MERGE (a:Agency {name: r.agency})
                   MERGE (c)-[:ISSUED_BY]->(a)
                   MATCH (o:Org {qid: r.qid})
                   MERGE (c)-[e:AWARDED_TO]->(o) SET e.match = r.match""", {"rows": b})
    print(f"  Contract nodes + AWARDED_TO/ISSUED_BY {len(crows)}")

    cur = db.execute("MATCH (c:Contract)-[:AWARDED_TO]->() RETURN count(c) AS n")
    linked = cur.fetchone()["n"]
    if linked != len(crows):
        print(f"  !! only {linked}/{len(crows)} contracts got an AWARDED_TO edge — investigate", file=sys.stderr)

    db.commit()

    cur = db.execute("MATCH (n) RETURN count(n) AS n")
    n = cur.fetchone()["n"]
    cur = db.execute("MATCH ()-[r]->() RETURN count(r) AS n")
    m = cur.fetchone()["n"]
    print(f"done: {n} nodes, {m} relationships")
    db.close()


if __name__ == "__main__":
    main()

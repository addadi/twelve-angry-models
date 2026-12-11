#!/usr/bin/env python3
"""Build store/federal.rl from data/v3/*.json. Idempotent (MERGE on key / relationship id).

Schema (shared with other agents):
  (:Agency {key,name})
  (:Contract {key,award_id,amount,fiscal_year,start_date,source_url})-[:ISSUED_BY]->(:Agency)
  (:Contract)-[:AWARDED_TO]->(:Org {key,name,qid,uei})
  (:Org)-[:SUBSIDIARY_OF {id,source_url}]->(:Org)
  (:Person {key,name,qid})-[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED {id,start,end,source_url}]->(:Org)
  (:Person)-[:HELD_POSITION {id,title,start,end,source_url}]->(:Agency)
Org.key = Wikidata QID when resolved, else "uei:<UEI>". Every relationship has a unique `id`.

Usage: python tools/load_v3.py [--store store/federal.rl] [--rebuild]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent.parent
V3 = ROOT / "data" / "v3"
BATCH = 500
WD = "https://www.wikidata.org/wiki/"


def load(name: str, default=None):
    p = V3 / name
    if not p.exists():
        print(f"  ! {p} missing", file=sys.stderr)
        return default
    return json.loads(p.read_text())


def chunks(xs: list, n: int = BATCH):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def fiscal_year(d: str | None) -> int | None:
    if not d or len(d) < 7:
        return None
    y, m = int(d[:4]), int(d[5:7])
    return y + 1 if m >= 10 else y


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "store" / "federal.rl"))
    ap.add_argument("--rebuild", action="store_true")
    args = ap.parse_args()

    awards = load("awards.json", [])
    resolved = load("resolved.json", [])
    recipients = load("recipients.json", [])
    org_labels = load("org_labels.json", {})
    org_edges = load("org_edges.json", [])
    person_org = load("person_org.json", [])
    person_labels = load("person_labels.json", {})
    person_emp = load("person_employers.json", [])
    officials = load("officials.json", {"positions": [], "employers": [], "labels": {}})

    # ---- orgs -------------------------------------------------------------------
    orgs: dict[str, dict] = {}
    uei_key: dict[str, str] = {}
    for q, n in org_labels.items():
        orgs[q] = {"key": q, "name": n or q, "qid": q, "uei": None}
    for r in sorted(resolved, key=lambda r: -r["amount"]):  # largest recipient's UEI is primary
        o = orgs.setdefault(r["qid"], {"key": r["qid"], "name": r["label"], "qid": r["qid"], "uei": None})
        o["uei"] = o["uei"] or r["uei"]
        uei_key[r["uei"]] = r["qid"]
    for r in recipients:
        if r["uei"] not in uei_key:
            k = f"uei:{r['uei']}"
            orgs[k] = {"key": k, "name": r["name"], "qid": None, "uei": r["uei"]}
            uei_key[r["uei"]] = k
    org_keys = set(orgs)

    # ---- people ---------------------------------------------------------------
    people: dict[str, dict] = {}
    for q, n in {**person_labels, **officials.get("labels", {})}.items():
        people[q] = {"key": q, "name": n or q, "qid": q}

    # ---- relationships -------------------------------------------------------
    def rel(rtype, a, b, **props):
        rid = f"{rtype}:{a}:{b}:{props.get('start') or ''}:{props.get('title') or ''}"
        return {"id": rid, "a": a, "b": b, **props}

    sub = {}
    for e in org_edges:
        if e["child"] in org_keys and e["parent"] in org_keys:
            r = rel("SUBSIDIARY_OF", e["child"], e["parent"], source_url=WD + e["child"] + "#" + {"P749": "P749", "P127": "P127"}[e["via"]])
            sub[r["id"]] = r
    role: dict[str, dict[str, dict]] = {t: {} for t in ("CEO_OF", "BOARD_MEMBER_OF", "EMPLOYEE_OF", "FOUNDED")}
    for r in person_org:
        if r["person"] in people and r["org"] in org_keys:
            x = rel(r["rel"], r["person"], r["org"], start=r["start"], end=r["end"], source_url=WD + r["org"])
            role[r["rel"]][x["id"]] = x
    emp_count_skipped = 0
    for r in person_emp + officials.get("employers", []):
        if r["person"] in people and r["org"] in org_keys:
            x = rel("EMPLOYEE_OF", r["person"], r["org"], start=r["start"], end=r["end"], source_url=WD + r["person"])
            role["EMPLOYEE_OF"][x["id"]] = x
        else:
            emp_count_skipped += 1
    held = {}
    agencies: dict[str, dict] = {}
    for a in awards:
        agencies[a["agency"]] = {"key": a["agency"], "name": a["agency"]}
    for p in officials["positions"]:
        if p["person"] in people:
            agencies.setdefault(p["agency"], {"key": p["agency"], "name": p["agency"]})
            x = rel("HELD_POSITION", p["person"], p["agency"], title=p["title"], start=p["start"], end=p["end"], source_url=p["source_url"])
            held[x["id"]] = x
    contracts = {}
    for a in awards:
        key = a["source_url"].rsplit("/", 1)[-1]
        contracts[key] = {"key": key, "award_id": a["award_id"], "amount": a["amount"],
                          "fiscal_year": fiscal_year(a["start_date"]), "start_date": a["start_date"],
                          "source_url": a["source_url"], "agency": a["agency"], "org": uei_key.get(a["recipient_uei"])}
    crows = [c for c in contracts.values() if c["org"]]

    # ---- write ------------------------------------------------------------------
    db = relate.connect(args.store)
    db.autocommit = False
    if args.rebuild:
        db.execute("MATCH (n) DETACH DELETE n").consume()
    for q in ("CREATE INDEX agency_key IF NOT EXISTS FOR (n:Agency) ON (n.key)",
              "CREATE INDEX org_key IF NOT EXISTS FOR (n:Org) ON (n.key)",
              "CREATE INDEX org_qid IF NOT EXISTS FOR (n:Org) ON (n.qid)",
              "CREATE INDEX org_uei IF NOT EXISTS FOR (n:Org) ON (n.uei)",
              "CREATE INDEX person_key IF NOT EXISTS FOR (n:Person) ON (n.key)",
              "CREATE INDEX contract_key IF NOT EXISTS FOR (n:Contract) ON (n.key)"):
        db.execute(q).consume()

    def run(label: str, q: str, rows: list):
        t = time.time()
        for b in chunks(rows):
            db.execute(q, {"rows": b}).consume()
        print(f"  {label:<26} {len(rows):>7}  {time.time() - t:5.1f}s", flush=True)

    run("Agency", "UNWIND $rows AS r MERGE (n:Agency {key: r.key}) SET n.name = r.name", list(agencies.values()))
    run("Org", "UNWIND $rows AS r MERGE (n:Org {key: r.key}) SET n.name = r.name, n.qid = r.qid, n.uei = r.uei", list(orgs.values()))
    run("Person", "UNWIND $rows AS r MERGE (n:Person {key: r.key}) SET n.name = r.name, n.qid = r.qid", list(people.values()))
    run("Contract+ISSUED_BY+AWARDED_TO", """UNWIND $rows AS r
        MERGE (c:Contract {key: r.key})
        SET c.award_id = r.award_id, c.amount = r.amount, c.fiscal_year = r.fiscal_year,
            c.start_date = r.start_date, c.source_url = r.source_url
        WITH c, r
        MATCH (a:Agency {key: r.agency}) MATCH (o:Org {key: r.org})
        MERGE (c)-[:ISSUED_BY]->(a)
        MERGE (c)-[:AWARDED_TO]->(o)""", crows)
    run("SUBSIDIARY_OF", """UNWIND $rows AS r MATCH (a:Org {key: r.a}) MATCH (b:Org {key: r.b})
        MERGE (a)-[e:SUBSIDIARY_OF {id: r.id}]->(b) SET e.source_url = r.source_url""", list(sub.values()))
    for t, d in role.items():
        run(t, f"""UNWIND $rows AS r MATCH (p:Person {{key: r.a}}) MATCH (o:Org {{key: r.b}})
            MERGE (p)-[e:{t} {{id: r.id}}]->(o) SET e.start = r.start, e.end = r.end, e.source_url = r.source_url""", list(d.values()))
    run("HELD_POSITION", """UNWIND $rows AS r MATCH (p:Person {key: r.a}) MATCH (g:Agency {key: r.b})
        MERGE (p)-[e:HELD_POSITION {id: r.id}]->(g) SET e.title = r.title, e.start = r.start, e.end = r.end, e.source_url = r.source_url""",
        list(held.values()))
    # Institutional holders (index funds, banks, state funds) own stakes, they do not control:
    # P127 to them is a stake, not a parent. Keep it as OWNED_BY so the loop search ignores it.
    HOLDERS = ["BlackRock", "The Vanguard Group", "Capital Group Companies", "State Street Corporation",
               "Fidelity Investments", "Geode Capital Management", "JPMorgan Chase", "Bank of America"]
    db.execute("""MATCH (c:Org)-[s:SUBSIDIARY_OF]->(p:Org) WHERE p.name IN $h
        MERGE (c)-[o:OWNED_BY {id: s.id}]->(p) SET o.source_url = s.source_url DELETE s""", {"h": HOLDERS})
    # Projection: one weighted PAYS edge per agency->recipient (sum of its contracts), derived in Cypher.
    db.execute("MATCH ()-[p:PAYS]->() DELETE p")
    db.execute("""MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)
        WITH a, o, sum(c.amount) AS usd, count(c) AS n
        CREATE (a)-[:PAYS {id: 'pays|' + a.key + '|' + o.key, usd: usd, contracts: n}]->(o)""")
    db.commit()
    n = db.execute("MATCH (n) RETURN count(n) AS n").fetchone()["n"]
    m = db.execute("MATCH ()-[r]->() RETURN count(r) AS n").fetchone()["n"]
    print(f"done: {n} nodes, {m} relationships  (employer statements skipped, org not in graph: {emp_count_skipped})")
    db.close()


if __name__ == "__main__":
    main()

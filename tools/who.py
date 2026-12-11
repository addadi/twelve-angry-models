#!/usr/bin/env python3
"""who.py — ask "who benefits?" in plain English. Wraps the Relate store.

    python tools/who.py brief  <award-id>      everything about one contract, plus the
                                                conflicts the graph can see (shared owners,
                                                shared directors with other recipients of
                                                the same agency)
    python tools/who.py org    <org name>       ownership chain up, board, who paid
    python tools/who.py chain  <org name>       just the ultimate-owner chain (one line)
    python tools/who.py interlocks [a] [b]      directors linking two organisations
    python tools/who.py agency <agency name>    what an agency paid, grouped by ultimate owner
    python tools/who.py --json ...              machine output (for agents)

Every subcommand is a Cypher query from queries/ or defined here; the graph does
the work, this file only formats.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STORE = ROOT / "store" / "who-benefits.rl"


def q(db, cypher, **params):
    cur = db.execute(cypher, params)
    return cur.fetchall()


def name_of(n, fallback="?"):
    return n or fallback


# ---------------------------------------------------------------------------

def brief(db, award_id: str) -> dict:
    rows = q(db, """
      MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract {award_id: $id})-[:AWARDED_TO]->(o:Org)
      MATCH p = (o)-[:SUBSIDIARY_OF]->{0,8}(top)
      WHERE NOT (top)-[:SUBSIDIARY_OF]->()
      RETURN c.amount AS usd, c.description AS description, c.sub_agency AS sub_agency,
             a.name AS agency, o.name AS recipient, top.name AS ultimate_owner,
             [n IN nodes(p) | n.name] AS chain""", id=award_id)
    if not rows:
        return {"award": award_id, "error": "no contract with that award_id is linked to an organisation in the store"}
    r = rows[0]
    # Who *holds* the recipient without controlling it (listed shareholders, founders).
    r["holders"] = q(db, """MATCH (o:Org {name: $org})-[e:OWNED_BY]->(h)
                            WHERE e.owner_kind IN ['holder', 'person']
                            RETURN e.owner_kind AS kind, collect(h.name) AS names""", org=r["recipient"])
    # Conflicts: other recipients of the SAME agency that share an owner (any level)
    # or a director/CEO with this recipient.
    conflicts = q(db, """
      MATCH (a:Agency)<-[:ISSUED_BY]-(:Contract)-[:AWARDED_TO]->(o:Org {name: $org})
      MATCH (a)<-[:ISSUED_BY]-(c2:Contract)-[:AWARDED_TO]->(other:Org) WHERE other.name <> $org
      OPTIONAL MATCH up = (o)-[:SUBSIDIARY_OF*0..6]->(shared:Org) <-[:SUBSIDIARY_OF*0..6]-(other)
          OPTIONAL MATCH (p:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(o), (p)-[:BOARD_MEMBER_OF|CEO_OF]->(other)
      WITH other, count(DISTINCT c2) AS their_awards, collect(DISTINCT shared.name) AS shared_owners, collect(DISTINCT p.name) AS shared_directors
      WHERE size(shared_owners) > 0 OR size(shared_directors) > 0
      RETURN other.name AS other_recipient, their_awards AS their_awards_from_same_agency,
             shared_owners, shared_directors
      ORDER BY their_awards_from_same_agency DESC""", org=r["recipient"])
    r["conflicts"] = conflicts
    return r


def org(db, name: str) -> dict:
    chain = q(db, """MATCH p=(o:Org {name:$n})-[:SUBSIDIARY_OF]->{0,8}(top)
                   WHERE NOT (top)-[:SUBSIDIARY_OF]->()
                   RETURN [x IN nodes(p)|x.name] AS chain""", n=name)
    people = q(db, "MATCH (p:Person)-[r:BOARD_MEMBER_OF|CEO_OF]->(o:Org {name:$n}) RETURN type(r) AS role, collect(p.name) AS people", n=name)
    paid = q(db, "MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org {name:$n}) RETURN a.name AS agency, count(c) AS awards, sum(c.amount) AS usd ORDER BY usd DESC", n=name)
    owns = q(db, "MATCH (o:Org {name:$n})<-[:SUBSIDIARY_OF*1..3]-(s) RETURN count(DISTINCT s) AS subsidiaries", n=name)
    return {"org": name, "chain": chain[0]["chain"] if chain else [name], "people": people,
            "paid_by": paid, "subsidiaries": owns[0]["subsidiaries"] if owns else 0}


def interlocks(db, a: str | None, b: str | None) -> list[dict]:
    cypher = """MATCH (p:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(x:Org), (p)-[:BOARD_MEMBER_OF|CEO_OF]->(y:Org)
                WHERE id(x) < id(y) AND ($a IS NULL OR x.name = $a OR y.name = $a)
                              AND ($b IS NULL OR x.name = $b OR y.name = $b)
                RETURN p.name AS person, x.name AS org_a, y.name AS org_b ORDER BY person"""
    return q(db, cypher, a=a, b=b)


def agency(db, name: str) -> list[dict]:
    return q(db, """MATCH (a:Agency {name:$n})<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)
                    MATCH p=(o)-[:SUBSIDIARY_OF]->{0,8}(top)
      WHERE NOT (top)-[:SUBSIDIARY_OF]->()
                    RETURN top.name AS ultimate_owner, count(DISTINCT o) AS recipients, count(c) AS awards, sum(c.amount) AS usd
                    ORDER BY usd DESC""", n=name)


# ---------------------------------------------------------------------------

def fmt_money(usd) -> str:
    if usd is None:
        return "-"
    if usd >= 1e9:
        return f"${usd/1e9:.2f}B"
    if usd >= 1e6:
        return f"${usd/1e6:.1f}M"
    return f"${usd:,.0f}"


def print_brief(r: dict) -> None:
    if "error" in r:
        print(r["error"]); return
    print(f"CONTRACT   {r.get('award','')}  {fmt_money(r['usd'])}  {r['description'] or ''}".rstrip())
    print(f"PAID BY    {r['agency']}" + (f" / {r['sub_agency']}" if r.get('sub_agency') else ""))
    print(f"RECIPIENT  {r['recipient']}")
    print(f"OWNED BY   {'  ←  '.join(r['chain'])}")
    print(f"ULTIMATE   {r['ultimate_owner']}")
    for h in r.get("holders", []):
        label = "LISTED HOLDERS (per Wikidata)" if h["kind"] == "holder" else "FOUNDERS / PEOPLE WITH A STAKE"
        print(f"{label:<34}  {', '.join(h['names'])}")
    if r["conflicts"]:
        print("\nCONFLICTS THE GRAPH CAN SEE  (other recipients of the same agency)")
        for c in r["conflicts"]:
            why = []
            if c["shared_owners"]:
                why.append(f"shared owner: {', '.join(c['shared_owners'][:3])}")
            if c["shared_directors"]:
                why.append(f"shared director: {', '.join(c['shared_directors'][:3])}")
            print(f"  • {c['other_recipient']:<40} {c['their_awards_from_same_agency']} award(s)  — " + "; ".join(why))
    else:
        print("\nNo shared owners or directors with other recipients of this agency in the store.")


def main() -> None:
    ap = argparse.ArgumentParser(prog="who", description="Who benefits? — ask the graph.")
    ap.add_argument("--store", default=str(DEFAULT_STORE))
    ap.add_argument("--json", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("brief", help="one contract: chain + conflicts"); p.add_argument("award_id")
    p = sub.add_parser("org", help="one organisation: chain, board, who paid"); p.add_argument("name")
    p = sub.add_parser("chain", help="ultimate-owner chain only"); p.add_argument("name")
    p = sub.add_parser("interlocks", help="directors linking organisations"); p.add_argument("a", nargs="?"); p.add_argument("b", nargs="?")
    p = sub.add_parser("agency", help="what an agency paid, by ultimate owner"); p.add_argument("name")
    args = ap.parse_args()

    db = relate.connect(args.store)
    if args.cmd == "brief":
        r = brief(db, args.award_id)
        if args.json: print(json.dumps(r, indent=1, default=str))
        else: print_brief(r)
    elif args.cmd == "org":
        r = org(db, args.name)
        if args.json: print(json.dumps(r, indent=1, default=str)); return
        print("CHAIN     ", "  ←  ".join(r["chain"]))
        for grp in r["people"]: print(f"{grp['role']:<10}", ", ".join(grp["people"]))
        print("PAID BY   ", "; ".join(f"{x['agency']} ({x['awards']}, {fmt_money(x['usd'])})" for x in r["paid_by"]) or "-")
        print("SUBSIDIARIES", r["subsidiaries"])
    elif args.cmd == "chain":
        r = org(db, args.name)["chain"]
        print(json.dumps(r) if args.json else "  ←  ".join(r))
    elif args.cmd == "interlocks":
        rows = interlocks(db, args.a, args.b)
        if args.json: print(json.dumps(rows, indent=1, default=str)); return
        for x in rows: print(f"{x['person']:<28} {x['org_a']}  ⟷  {x['org_b']}")
        if not rows: print("no shared director/CEO found")
    elif args.cmd == "agency":
        rows = agency(db, args.name)
        if args.json: print(json.dumps(rows, indent=1, default=str)); return
        print(f"{'ultimate owner':<36}{'recipients':>11}{'awards':>8}{'usd':>10}")
        for x in rows: print(f"{x['ultimate_owner']:<36}{x['recipients']:>11}{x['awards']:>8}{fmt_money(x['usd']):>10}")


if __name__ == "__main__":
    main()

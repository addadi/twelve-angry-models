#!/usr/bin/env python3
"""Assert the shipped store matches what the README claims.

Exits non-zero on any mismatch, so `make quickstart` cannot lie.
"""
from __future__ import annotations

import argparse
import sys

import relate

# Keep these in sync with README.md ("Where the data lives").
EXPECTED_MIN = {"nodes": 900, "relationships": 1500}  # floor, not exact: data refreshes move it


def one(db, q, params=None):
    return db.execute(q, params or {}).fetchone()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="store/who-benefits.rl")
    args = ap.parse_args()
    db = relate.connect(args.store, read_only=True)

    n = one(db, "MATCH (n) RETURN count(n) AS n")["n"]
    m = one(db, "MATCH ()-[r]->() RETURN count(r) AS n")["n"]
    ok = True
    print(f"nodes {n}  relationships {m}")
    for k, v in (("nodes", n), ("relationships", m)):
        if v < EXPECTED_MIN[k]:
            print(f"  FAIL {k} {v} < {EXPECTED_MIN[k]}"); ok = False

    labels = [r["label"] for r in db.execute("CALL db.labels() YIELD label RETURN label")]
    for need in ("Org", "Person", "Contract", "Agency"):
        if need not in labels:
            print(f"  FAIL label {need} missing; have {labels}"); ok = False
    types = [r["relationshipType"] for r in db.execute("CALL db.relationshipTypes() YIELD relationshipType RETURN relationshipType")]
    for need in ("OWNED_BY", "SUBSIDIARY_OF", "AWARDED_TO", "ISSUED_BY", "BOARD_MEMBER_OF"):
        if need not in types:
            print(f"  FAIL relationship type {need} missing; have {types}"); ok = False

    linked = one(db, "MATCH (c:Contract)-[:AWARDED_TO]->() RETURN count(c) AS n")["n"]
    total = one(db, "MATCH (c:Contract) RETURN count(c) AS n")["n"]
    print(f"contracts {total}, linked to an Org {linked}")
    if linked < total * 0.5:
        print("  FAIL fewer than half of contracts link to an Org"); ok = False

    # The demo finding must be reproducible from the shipped store.
    chain = one(db, """MATCH p = (l:Org {name: 'London Eye'})-[:SUBSIDIARY_OF]->{1,4}(top)
                       WHERE NOT (top)-[:SUBSIDIARY_OF]->()
                       RETURN [n IN nodes(p) | n.name] AS chain""")
    print("demo chain:", chain["chain"] if chain else None)
    if not chain or "Blackstone Inc." not in chain["chain"]:
        print("  FAIL demo finding (London Eye -> Merlin -> Blackstone) not reproducible"); ok = False

    depth = one(db, "MATCH p = (:Contract)-[:AWARDED_TO]->(:Org)-[:SUBSIDIARY_OF*..8]->(:Org) RETURN max(length(p)) AS d")["d"]
    print(f"deepest contract-to-owner chain: {depth} hops")
    if not depth or depth < 2:
        print("  FAIL no multi-hop ownership chain reachable from a contract"); ok = False

    print("VERIFY OK" if ok else "VERIFY FAILED")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

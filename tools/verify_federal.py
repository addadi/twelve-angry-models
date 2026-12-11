#!/usr/bin/env python3
"""Assert store/federal.rl matches the README: counts, and the loop query results (read-only)."""
import re, sys, time, relate
db = relate.connect(sys.argv[1] if len(sys.argv) > 1 else "store/federal.rl", read_only=True)
n = db.execute("MATCH (n) RETURN count(n) AS n").fetchone()["n"]
m = db.execute("MATCH ()-[r]->() RETURN count(r) AS n").fetchone()["n"]
src = open("web/explorer.js").read()
ROLES = re.search(r"const ROLES\s*=\s*[\"'`]([^\"'`]+)", src).group(1)
q = lambda name: src.split(f"const {name} = `")[1].split("`;")[0].replace("${ROLES}", ROLES)
t = time.time()
inter = {(r["agency"], r["x"], r["y"], r["person"]) for r in db.execute(q("INTERLOCK_Q"), {"struck": []}).fetchall()}
rev = {(r["agency"], r["x"], r["person"]) for r in db.execute(q("REVOLVING_Q"), {"struck": []}).fetchall()}
people = {k[3] for k in inter} | {k[2] for k in rev}
print(f"federal.rl: {n} nodes, {m} relationships; loops: {len(inter)} interlock + {len(rev)} revolving = "
      f"{len(inter) + len(rev)}, {len(people)} people ({time.time() - t:.1f}s, same Cypher as the browser)")
ok = n == 15377 and m == 30755 and len(inter) + len(rev) > 150
print("FEDERAL OK" if ok else "FEDERAL MISMATCH"); sys.exit(0 if ok else 1)

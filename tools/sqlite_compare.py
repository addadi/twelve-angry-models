#!/usr/bin/env python3
"""Measured Relate-vs-SQLite comparison for the conflict-loop workload.

Exports a Relate store to an in-memory SQLite (node + typed edge table), runs
queries/loops-*.cypher against Relate and queries/loops-*.sql against SQLite,
asserts the loop sets are identical (keyed by the ordered edge ids of each
path), and prints counts, query-size metrics, runtimes (median of 5) and the
edit cost of two schema/pattern changes.

  .venv/bin/python tools/sqlite_compare.py [--store store/who-benefits.rl] [--json]
  .venv/bin/python tools/sqlite_compare.py --synthetic   # tiny dated fixture
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sqlite3
import statistics
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

import relate

QUERIES = Path(__file__).resolve().parent.parent / "queries"
KIND_PRIORITY = ("Agency", "Contract", "Org", "Person")
RUNS = 5

SCHEMA = """
CREATE TABLE node (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT);
CREATE TABLE edge (id INTEGER PRIMARY KEY, type TEXT NOT NULL,
                   src INTEGER NOT NULL, dst INTEGER NOT NULL,
                   title TEXT, start TEXT, "end" TEXT);
CREATE INDEX edge_type_src ON edge(type, src);
CREATE INDEX edge_type_dst ON edge(type, dst);
CREATE INDEX edge_src ON edge(src);
CREATE INDEX edge_dst ON edge(dst);
"""


def export_to_sqlite(db) -> sqlite3.Connection:
    lite = sqlite3.connect(":memory:")
    lite.executescript(SCHEMA)
    nodes = []
    for r in db.execute("MATCH (n) RETURN id(n) AS id, labels(n) AS l, n.name AS name"):
        kind = next((k for k in KIND_PRIORITY if k in r["l"]), r["l"][0])
        nodes.append((r["id"], kind, r["name"]))
    lite.executemany("INSERT INTO node VALUES (?,?,?)", nodes)
    props = set()
    for r in db.execute("MATCH ()-[r]->() RETURN DISTINCT keys(r) AS k"):
        props.update(r["k"])
    sel = ", ".join(f"r.{p} AS {p}" for p in ("title", "start", "end") if p in props)
    extra = [p for p in ("title", "start", "end") if p in props]
    edges = []
    for r in db.execute(f"MATCH (a)-[r]->(b) RETURN id(r) AS id, type(r) AS t, id(a) AS s, id(b) AS d"
                        + (f", {sel}" if sel else "")):
        edges.append((r["id"], r["t"], r["s"], r["d"], r["title"] if "title" in extra else None,
                      r["start"] if "start" in extra else None, r["end"] if "end" in extra else None))
    lite.executemany("INSERT INTO edge VALUES (?,?,?,?,?,?,?)", edges)
    lite.commit()
    return lite


def read(name: str) -> str:
    return (QUERIES / name).read_text().strip().rstrip(";")


def run_relate(db, cypher, params):
    return [dict(r) for r in db.execute(cypher, params)]


def run_sqlite(lite, sql, params):
    lite.row_factory = sqlite3.Row
    return [dict(r) for r in lite.execute(sql, params)]


def keys_of(rows, sql_side):
    if sql_side:
        return Counter(tuple(int(x) for x in r["path_ids"].split(",")) for r in rows)
    return Counter(tuple(r["path_ids"]) for r in rows)


def median_ms(fn) -> float:
    ts = []
    for _ in range(RUNS):
        t = time.perf_counter()
        fn()
        ts.append((time.perf_counter() - t) * 1000)
    return statistics.median(ts)


def strip_comments(text: str, line_prefix: str) -> str:
    return "\n".join(l for l in text.splitlines() if l.strip() and not l.strip().startswith(line_prefix))


def metrics(cypher: str, sql: str) -> dict:
    c, s = strip_comments(cypher, "//"), strip_comments(sql, "--")
    s_nocomment = "\n".join(l.split("  --")[0] for l in s.splitlines())
    return {
        "cypher_lines": len(c.splitlines()), "cypher_chars": len(c),
        "cypher_relationship_patterns": len(re.findall(r"\[", c)),
        "sql_lines": len(s_nocomment.splitlines()), "sql_chars": len(s_nocomment),
        "sql_joins": len(re.findall(r"\bJOIN\b", s_nocomment)),
        "sql_ctes": len(re.findall(r"(?im)^(?:WITH RECURSIVE\s+)?\w+(?:\([^)]*\))?\s+AS\s*\(", s_nocomment)),
    }


def edit_cost(before: str, after: str) -> dict:
    a, b = before.splitlines(), after.splitlines()
    changed = sum(1 for l in difflib.ndiff(a, b) if l[:2] in ("+ ", "- "))
    return {"changed_lines": changed // 2 if len(a) == len(b) else changed,
            "chars_delta": len(after) - len(before)}


def sql_variants(sql: str) -> dict:
    return {
        "fourth_hop": sql.replace("l.hops < 3", "l.hops < 4"),
        "new_role_type": sql.replace("'FOUNDED')", "'FOUNDED','ADVISOR_OF')"),
    }


def cypher_variants(cy: str) -> dict:
    return {
        "fourth_hop": cy.replace("{0,3}", "{0,4}"),
        "new_role_type": cy.replace("|FOUNDED]", "|FOUNDED|ADVISOR_OF]"),
    }


def build_synthetic(path: str):
    db = relate.connect(path)
    db.execute("""
      CREATE (a:Agency {name:'Dept A'}), (a2:Agency {name:'Dept B'}),
             (x:Org {name:'X Corp'}), (xp:Org {name:'X Parent'}), (xg:Org {name:'X Grand'}),
             (xgg:Org {name:'X GreatGrand'}), (y:Org {name:'Y Corp'}), (z:Org {name:'Z Corp'}),
             (p:Person {name:'Pat'}), (q:Person {name:'Quinn'}),
             (c1:Contract {name:'c1'}), (c2:Contract {name:'c2'}), (c3:Contract {name:'c3'}),
             (c1)-[:ISSUED_BY]->(a), (c1)-[:AWARDED_TO]->(x),
             (c2)-[:ISSUED_BY]->(a), (c2)-[:AWARDED_TO]->(y),
             (c3)-[:ISSUED_BY]->(a2), (c3)-[:AWARDED_TO]->(z),
             (x)-[:SUBSIDIARY_OF]->(xp), (xp)-[:SUBSIDIARY_OF]->(xg), (xg)-[:SUBSIDIARY_OF]->(xgg),
             (p)-[:CEO_OF {start:'2019-01-01'}]->(xgg), (p)-[:BOARD_MEMBER_OF]->(y),
             (p)-[:HELD_POSITION {title:'Deputy Secretary', start:'2015-01-01', end:'2019-06-30'}]->(a),
             (q)-[:HELD_POSITION {title:'Counsel', start:'2010-01-01', end:'2012-12-31'}]->(a),
             (q)-[:EMPLOYEE_OF {start:'2016-01-01'}]->(y)""")
    return db


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="store/who-benefits.rl")
    ap.add_argument("--synthetic", action="store_true", help="use a tiny dated fixture instead of --store")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    tmp = None
    if args.synthetic:
        tmp = tempfile.TemporaryDirectory()
        db = build_synthetic(str(Path(tmp.name) / "synthetic.rl"))
        store = "synthetic fixture"
    else:
        db = relate.connect(args.store, read_only=True)
        store = args.store
    lite = export_to_sqlite(db)
    out: dict = {"store": store,
                 "nodes": lite.execute("SELECT count(*) FROM node").fetchone()[0],
                 "edges": lite.execute("SELECT count(*) FROM edge").fetchone()[0],
                 "workloads": {}}
    ok = True

    def compare(name, cy_file, sql_file, cy_params=None, sql_params=None):
        nonlocal ok
        cy, sql = read(cy_file), read(sql_file)
        cy_params, sql_params = cy_params or {}, sql_params or {}
        rc, rs = run_relate(db, cy, cy_params), run_sqlite(lite, sql, sql_params)
        kc, ks = keys_of(rc, False), keys_of(rs, True)
        same = kc == ks
        if name == "revolving-door":  # the overlap flag must also agree
            same = same and {tuple(r["path_ids"]): bool(r["overlap"]) for r in rc} == \
                            {tuple(int(x) for x in r["path_ids"].split(",")): bool(r["overlap"]) for r in rs}
        ok &= same
        w = {"identical": same, "relate_rows": len(rc), "sqlite_rows": len(rs),
             "distinct_people": len({r["person"] for r in rc}),
             "relate_ms_median5": round(median_ms(lambda: run_relate(db, cy, cy_params)), 2),
             "sqlite_ms_median5": round(median_ms(lambda: run_sqlite(lite, sql, sql_params)), 2),
             **metrics(read(cy_file) + ";", read(sql_file) + ";")}
        # metrics() above counts comment-stripped text; reload with comments intact
        w.update(metrics((QUERIES / cy_file).read_text(), (QUERIES / sql_file).read_text()))
        if name == "revolving-door":
            w["overlapping"] = sum(1 for r in rc if r["overlap"])
        out["workloads"][name] = w
        return rc

    base = compare("interlock", "loops-interlock.cypher", "loops-interlock.sql")
    if name_rows := base:
        # strike the 3 most-used edges of the loop set: a deterministic, non-trivial strike
        use = Counter(i for r in base for i in r["path_ids"])
        struck = [i for i, _ in sorted(use.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
    else:
        struck = []
    out["struck"] = struck
    after = compare("strike", "loops-strike.cypher", "loops-strike.sql",
                    {"struck": struck}, {"struck": json.dumps(struck)})
    out["workloads"]["strike"]["rows_before"] = len(base)
    out["workloads"]["strike"]["struck_edges_remaining_in_results"] = sum(
        1 for r in after if set(r["path_ids"]) & set(struck))
    compare("revolving-door", "loops-revolving-door.cypher", "loops-revolving-door.sql")

    # Change cost, and do the changed queries still agree?
    cy, sql = read("loops-interlock.cypher"), read("loops-interlock.sql")
    out["changes"] = {}
    for key in ("fourth_hop", "new_role_type"):
        cy2, sql2 = cypher_variants(cy)[key], sql_variants(sql)[key]
        rc, rs = run_relate(db, cy2, {}), run_sqlite(lite, sql2, {})
        same = keys_of(rc, False) == keys_of(rs, True)
        ok &= same
        out["changes"][key] = {"cypher_edit": edit_cost(cy, cy2), "sql_edit": edit_cost(sql, sql2),
                               "relate_rows": len(rc), "sqlite_rows": len(rs), "identical": same}

    out["all_identical"] = ok
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"store: {store}  nodes {out['nodes']}  edges {out['edges']}")
        for name, w in out["workloads"].items():
            print(f"\n[{name}] identical={w['identical']} relate_rows={w['relate_rows']} sqlite_rows={w['sqlite_rows']}")
            for k, v in w.items():
                if k not in ("identical", "relate_rows", "sqlite_rows"):
                    print(f"  {k}: {v}")
        print("\nstruck edge ids:", out["struck"])
        for k, v in out["changes"].items():
            print(f"change {k}: {v}")
        print("\nALL IDENTICAL" if ok else "\nMISMATCH")
    if tmp:
        tmp.cleanup()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

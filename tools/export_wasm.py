#!/usr/bin/env python3
"""export_wasm.py — dump a Relate .rl store (read-only) to web/data/graph.json
for the in-browser explorer (web/explorer.html), where Relate runs as WebAssembly.

    python tools/export_wasm.py                       # store/who-benefits.rl
    python tools/export_wasm.py --store store/federal.rl

Output: {nodes:[{key,label,name,props}], rels:[{id,type,from,to,props}]}
Only the shared schema is exported (Agency, Contract, Org, Person and their
relationships). Relationships without an `id` property get a stable synthetic one.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import relate

ROOT = Path(__file__).resolve().parent.parent
LABELS = ("Agency", "Contract", "Org", "Person")
RELS = ("PAYS", "OWNED_BY", "ISSUED_BY", "AWARDED_TO", "SUBSIDIARY_OF", "CEO_OF", "BOARD_MEMBER_OF",
        "EMPLOYEE_OF", "FOUNDED", "HELD_POSITION")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default=str(ROOT / "store" / "who-benefits.rl"))
    ap.add_argument("--out", default=str(ROOT / "web" / "data" / "graph.json"))
    args = ap.parse_args()
    db = relate.connect(args.store, read_only=True)

    nodes, keys = [], set()
    for label in LABELS:
        for r in db.execute(f"MATCH (n:{label}) RETURN id(n) AS i, properties(n) AS p").fetchall():
            key = f"n{r['i']}"
            props = dict(r["p"])
            nodes.append({"key": key, "label": label,
                          "name": str(props.get("name") or props.get("award_id") or key),
                          "props": props})
            keys.add(key)

    rels = []
    for t in RELS:
        for r in db.execute(
            f"MATCH (a)-[r:{t}]->(b) RETURN id(r) AS i, id(a) AS f, id(b) AS t, properties(r) AS p"
        ).fetchall():
            f, to = f"n{r['f']}", f"n{r['t']}"
            if f not in keys or to not in keys:
                continue
            props = dict(r["p"])
            rid = str(props.pop("id", None) or f"r{r['i']}")
            rels.append({"id": rid, "type": t, "from": f, "to": to, "props": props})

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps({"nodes": nodes, "rels": rels,
                                           "has_verdicts": (Path(args.out).parent / "verdicts.json").exists()}, default=str, separators=(",", ":")))
    print(f"{args.store}: {len(nodes)} nodes, {len(rels)} relationships -> {args.out}")


if __name__ == "__main__":
    main()

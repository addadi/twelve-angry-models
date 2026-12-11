#!/usr/bin/env python3
"""Render a path query from the store as an interactive graph (HTML).

    python tools/graph-view.py --out docs/finding.html                 # demo finding
    python tools/graph-view.py --org "Blackstone Inc." --out docs/blackstone.html

Uses relate.viz.to_visualization_graph (neo4j-viz). The HTML loads neovis.js
from a CDN, so open it in a browser with network access.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import relate
from relate.viz import to_visualization_graph

NODES = "nodes"; EDGES = "relationships"


def html_for(graph) -> str:
    """Return standalone HTML: inline the data, load neovis from CDN."""
    data = {
        "nodes": [dict(n) if not hasattr(n, "__dict__") else vars(n) for n in getattr(graph, "nodes", [])],
        "relationships": [dict(r) if not hasattr(r, "__dict__") else vars(r) for r in getattr(graph, "relationships", [])],
    }
    # Fall back to the library's own renderer output if attribute access fails.
    try:
        rendered = graph.render()
        return getattr(rendered, "data", None) or str(rendered)
    except Exception:
        return ("<!doctype html><meta charset=utf-8><title>Who Benefits? — graph</title>"
                "<body style='font-family:sans-serif'><h3>Who Benefits? — ownership path</h3>"
                f"<pre>{json.dumps(data, indent=1, default=str)[:20000]}</pre></body>")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="store/who-benefits.rl")
    ap.add_argument("--org", help="Show everything this org owns / is owned by (default: the demo finding)")
    ap.add_argument("--cypher", help="Render exactly this query (must RETURN p, a path)")
    ap.add_argument("--title", default="Who Benefits?")
    ap.add_argument("--out", default="docs/finding.html")
    args = ap.parse_args()

    db = relate.connect(args.store)
    title = args.title
    title = args.title
    if args.cypher:
        cur = db.execute(args.cypher, {})
        g = to_visualization_graph(cur)
    elif args.org:
        cur = db.execute("MATCH p = (o:Org {name: $org})-[:SUBSIDIARY_OF*..2]-() RETURN p LIMIT 200", {"org": args.org})
        g = to_visualization_graph(cur)
        title = args.org
    else:
        cur = db.execute("MATCH p = (l:Org {name: 'London Eye'})-[:SUBSIDIARY_OF*..4]->(top) WHERE NOT (top)-[:SUBSIDIARY_OF]->() RETURN p", {})
        g = to_visualization_graph(cur)
        title = "London Eye → Merlin Entertainments → Blackstone"
    try:
        g.set_node_captions("name")
    except Exception:
        pass
    # Caption contract nodes with "AWARD-ID ($M)"; enlarge agencies a little.
    try:
        caps = {r["id"]: f"{r['a']}\n(${(r['m'] or 0)/1e6:,.0f}M)" for r in db.execute(
            "MATCH (c:Contract) RETURN id(c) AS id, c.award_id AS a, c.amount AS m").fetchall()}
        for n in g.nodes:
            if n.id in caps:
                n.caption = caps[n.id]
    except Exception as exc:
        print("caption pass skipped:", exc, file=sys.stderr)
    html = html_for(g)
    out = Path(args.out); out.parent.mkdir(exist_ok=True, parents=True)
    out.write_text(html)
    print(f"wrote {out} ({len(html)} bytes) — {title}")


if __name__ == "__main__":
    main()

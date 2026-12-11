#!/usr/bin/env python3
"""Scripted agent that reads the court verdict through Relate's read-only MCP server.

    python3 tools/court_agent.py > docs/agent-transcript-court.md

Spawns `relate serve --database store/court.rl --read-only --mcp stdio`, speaks JSON-RPC
(initialize, tools/list, tools/call get_schema / read_cypher), and runs a fixed investigation.
Label and relationship-type names are NOT hard-coded: they are derived structurally from the
get_schema result (see discover()). Output is deterministic markdown on stdout.
"""
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "store", "court.rl")
BAR, GUILTY_MIN, HUNG_MIN = 0.5, 9, 6  # verdict rule, same as tools/court.py


class Mcp:
    def __init__(self):
        self.p = subprocess.Popen(
            ["relate", "serve", "--database", DB, "--read-only", "--mcp", "stdio"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.n = 0

    def send(self, method, params=None, notify=False):
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        if not notify:
            self.n += 1
            msg["id"] = self.n
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        if notify:
            return None
        resp = json.loads(self.p.stdout.readline())
        if "error" in resp:
            raise RuntimeError(resp["error"])
        return resp["result"]

    def tool(self, name, arguments):
        res = self.send("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            raise RuntimeError(res["content"][0]["text"])
        return json.loads(res["content"][0]["text"])

    def close(self):
        self.p.stdin.close()
        self.p.wait(timeout=10)


OUT = []


def say(s=""):
    OUT.append(s)


def short(v, n=700):
    t = json.dumps(v, ensure_ascii=False)
    return t if len(t) <= n else t[:n] + f"… ({len(t)} chars)"


def cypher(mcp, title, stmt, params=None, show_rows=True, brief=None):
    """One read_cypher tool call, logged with its Cypher, parameters and result."""
    params = params or {}
    res = mcp.tool("read_cypher", {"statement": stmt, "parameters": params})
    say(f"#### {title}")
    say("`tools/call read_cypher` — parameters: `" + json.dumps(params) + "`")
    say("```cypher\n" + stmt.strip() + "\n```")
    rows = res["rows"]
    if show_rows:
        say(f"Result ({len(rows)} rows):")
        say("```json\n" + (json.dumps(brief(rows) if brief else rows, ensure_ascii=False, indent=1)) + "\n```")
    say()
    return rows


def discover(schema):
    """Derive roles from structure only: fact relationships carry source_url; everything else follows."""
    edges = []  # (src_label, type, dst_label, is_fact)
    for lab, d in schema.items():
        for t, rd in d.get("relationships", {}).items():
            for dst in rd["labels"]:
                edges.append((lab, t, dst, "source_url" in rd.get("properties", {})))
    fact = [e for e in edges if e[3]]
    org = next(d for s, t, d, _ in fact if s == d)                       # fact self-loop target
    subsidiary = next(t for s, t, d, _ in fact if s == d == org)
    case, about, agency = next((s, t, d) for s, t, d, f in edges if not f and s != d
                               and "headline" in schema[s]["properties"])
    mission = next(s for s, t, d, _ in fact if d == org and s != org
                   and len([e for e in fact if e[0] == s]) == 1)
    operated_by = next(t for s, t, d, _ in fact if s == mission and d == org)
    agency_srcs = {s for s, t, d, _ in fact if d == agency}
    contract = next(s for s in sorted(agency_srcs) if {e[2] for e in fact if e[0] == s} == {agency, org})
    issued_by = next(t for s, t, d, _ in fact if s == contract and d == agency)
    awarded_to = next(t for s, t, d, _ in fact if s == contract and d == org)
    person = next(s for s in sorted(agency_srcs) if s != contract)
    administrator = next(t for s, t, d, _ in fact if s == person and d == agency)
    commanded = next(t for s, t, d, _ in fact if s == person and d == mission)
    roles = sorted(t for s, t, d, _ in fact if s == person and d == org)
    scored = next((s, t, d) for s, t, d, f in edges if not f and "p" in schema[s].get("relationships", {}).get(t, {}).get("properties", {}))
    juror, scored_t, path = scored
    return dict(org=org, subsidiary=subsidiary, case=case, about=about, agency=agency, mission=mission,
                operated_by=operated_by, contract=contract, issued_by=issued_by, awarded_to=awarded_to,
                person=person, administrator=administrator, commanded=commanded, roles="|".join(roles),
                juror=juror, scored=scored_t, path=path)


def legs(n, case_filter):
    """Conflict-path patterns (closed loops from the paying agency back to itself), as UNION ALL legs."""
    link_role = f"(g)<-[:{n['roles']}]-(per:{n['person']})"
    link_mis = f"(g)<-[:{n['operated_by']}]-(:{n['mission']})<-[:{n['commanded']}]-(per:{n['person']})"
    close_admin = (f"(per)-[:{n['administrator']}]->(ag)", "")
    close_loop = (f"(per)-[:{n['roles']}]->(g2:{n['org']})-[:{n['subsidiary']}*0..3]-(o2:{n['org']})"
                  f"<-[:{n['awarded_to']}]-(c2:{n['contract']})-[:{n['issued_by']}]->(ag)",
                  "AND c2.amount < c.amount AND o2 <> o")
    out = []
    for link in (link_role, link_mis):
        for closing, where in (close_admin, close_loop):
            pattern = link + closing[len("(per)"):]
            out.append(
                f"MATCH (k:{n['case']})-[:{n['about']}]->(ag:{n['agency']}) WHERE {case_filter} "
                f"MATCH p = (ag)<-[:{n['issued_by']}]-(c:{n['contract']})-[:{n['awarded_to']}]->(o:{n['org']})"
                f"-[:{n['subsidiary']}*0..3]-{pattern} WHERE true {where} "
                f"RETURN k.id AS case, relationships(p) AS rels")
    return " UNION ALL ".join(out)


def build_queries(n):
    key = "reduce(key = '', r IN rels | key + r.id + '|')"
    lf = legs(n, "k.id = $case")
    paths = f"""CALL {{ {lf} }}
WITH rels
RETURN DISTINCT {key} AS key,
       [r IN rels | {{id: r.id, type: type(r), src: startNode(r).name, dst: endNode(r).name, source_url: r.source_url, text: r.text}}] AS hops
ORDER BY key"""
    verdict = f"""CALL {{ {lf} }}
WITH rels WHERE none(r IN rels WHERE r.id IN $struck)
WITH collect(DISTINCT {key}) AS alive
MATCH (j:{n['juror']})
OPTIONAL MATCH (j)-[s:{n['scored']}]->(pp:{n['path']}) WHERE pp.case = $case AND pp.key IN alive
WITH alive, j, count(pp) AS n, 1 - reduce(q = 1.0, x IN collect(s.p) | q * (1 - x)) AS pj
WITH size(alive) AS surviving, collect({{j: j.id, p: pj, n: n}}) AS votes
WITH surviving, votes, size([v IN votes WHERE v.p > $bar]) AS conflict
RETURN surviving, votes, conflict, size(votes) - conflict AS clear,
       CASE WHEN conflict >= {GUILTY_MIN} THEN 'GUILTY' WHEN conflict >= {HUNG_MIN} THEN 'HUNG' ELSE 'NOT GUILTY' END AS verdict"""
    cases = f"MATCH (k:{n['case']}) RETURN k.id AS id, k.title AS title, k.headline AS headline ORDER BY k.ord"
    facts = ("MATCH ()-[r]->() WHERE r.case = $case AND r.id IS NOT NULL "
             "RETURN r.id AS id, type(r) AS type, r.source_url AS source_url, r.text AS text ORDER BY r.exhibit, r.id")
    return cases, paths, verdict, facts


def cite(h):
    return f"[{h['id']}]({h['source_url']})"


def main():
    mcp = Mcp()
    init = mcp.send("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                   "clientInfo": {"name": "court-agent", "version": "1"}})
    mcp.send("notifications/initialized", notify=True)
    say("# Agent transcript: reading the court verdict over Relate's read-only MCP server")
    say()
    say("Reproduce (deterministic; no model involved — the agent is a script):")
    say()
    say("```sh\npython3 tools/court_agent.py > docs/agent-transcript-court.md\n```")
    say()
    say("The script spawns `relate serve --database store/court.rl --read-only --mcp stdio` and speaks "
        "newline-delimited JSON-RPC to it. The server opens the store read-only (every write fails), so the "
        "agent can only *read* the verdict. Label and relationship names in the Cypher below are derived "
        "from the `get_schema` result, not hard-coded. The verdict query is the same noisy-OR Cypher as "
        "`VERDICT` in `tools/court.py` (a juror votes *conflict* if noisy-OR p > 0.5; ≥9 of 12 = GUILTY).")
    say()
    say("## 1. Handshake")
    say()
    say("`initialize` → server `" + json.dumps(init["serverInfo"]) + "`, protocol `" + init["protocolVersion"] + "`")
    tools = mcp.send("tools/list")["tools"]
    say()
    say("`tools/list` → " + ", ".join(f"`{t['name']}`" + (" (read-only)" if t.get("annotations", {}).get("readOnlyHint") else "")
                                      for t in tools))
    say()
    say("## 2. Discover the schema")
    say()
    schema = mcp.tool("get_schema", {})
    say("`tools/call get_schema` → node labels / relationship types:")
    say()
    say("```")
    for lab, d in schema.items():
        say(f"({lab}) props={list(d.get('properties', {}))}")
        for t, rd in d.get("relationships", {}).items():
            ev = "  [evidence: has source_url]" if "source_url" in rd.get("properties", {}) else ""
            say(f"   -[:{t}]-> {rd['labels']}{ev}")
    say("```")
    say()
    n = discover(schema)
    say("Reading of the schema (structural rules: *evidence* relationships carry `source_url`; the self-loop "
        "among evidence relationships is the ownership chain; a node with `headline` pointing at a "
        "non-evidence edge is the case, etc.):")
    say()
    say("```json\n" + json.dumps(n, indent=1) + "\n```")
    say()
    cases_q, paths_q, verdict_q, facts_q = build_queries(n)
    say("## 3. List cases")
    say()
    cases = cypher(mcp, "Cases", cases_q)

    for c in cases:
        cid = c["id"]
        say(f"## Case `{cid}` — {c['title']}")
        say()
        say(f"> {c['headline']}")
        say()
        paths = cypher(mcp, "Conflict paths (traversal)", paths_q, {"case": cid},
                       brief=lambda rows: [{"key": r["key"], "hops": [{k: h[k] for k in ("id", "type", "src", "dst")} for h in r["hops"]]} for r in rows])
        facts = cypher(mcp, "Evidence relationships in this case", facts_q, {"case": cid},
                       brief=lambda rows: [{"id": r["id"], "type": r["type"], "source_url": r["source_url"]} for r in rows])
        say("#### Verdict with nothing struck")
        base = cypher(mcp, "Verdict (struck = [])", verdict_q, {"case": cid, "struck": [], "bar": BAR},
                      brief=lambda rows: [{**r, "votes": [(v["j"], round(v["p"], 3)) for v in r["votes"]]} for r in rows])[0]
        say(f"**{base['verdict']} {base['conflict']}-{base['clear']}** over {base['surviving']} surviving conflict paths.")
        say()
        say("#### Strike each evidence relationship singly")
        say()
        say("Same verdict Cypher as above, one `read_cypher` call per relationship id in `$struck`:")
        say()
        say("| struck | surviving paths | conflict-clear | verdict |")
        say("|---|---|---|---|")
        table = []
        for f in facts:
            res = mcp.tool("read_cypher", {"statement": verdict_q,
                                           "parameters": {"case": cid, "struck": [f["id"]], "bar": BAR}})["rows"][0]
            table.append((f, res))
            say(f"| `{f['id']}` | {res['surviving']} | {res['conflict']}-{res['clear']} | {res['verdict']} |")
        say()
        # Hinge = same rule as tools/court.py: the strike that moves the most jurors while some path
        # still survives (strikes leaving 0 paths merely sever the whole chain, they are not informative).
        flips = [(f, r) for f, r in table if r["verdict"] != base["verdict"] and r["surviving"] > 0]
        hinge = max(flips, key=lambda x: (abs(x[1]["conflict"] - base["conflict"]), x[0]["id"]), default=None)
        severing = [f for f, r in table if r["surviving"] == 0]

        say("#### Cross-examination")
        say()
        by_id = {h["id"]: h for r in paths for h in r["hops"]}
        def line(h):
            return f"{h['text']} ({cite(h)})"
        say(f"1. The agent traversed {len(paths)} conflict path(s) for this case; each is a chain of cited "
            f"relationships. Under the full record the jury votes **{base['verdict']} {base['conflict']}-{base['clear']}**.")
        top = paths[0]
        say("2. Example path, read hop by hop: " + " → ".join(line(h) for h in top["hops"]) + ".")
        if hinge:
            f, r = hinge
            hid = f["id"]
            through = [p for p in paths if any(h["id"] == hid for h in p["hops"])]
            say(f"3. **Hinge:** striking the single relationship `{hid}` — \"{f['text']}\" ([{hid}]({f['source_url']})) — "
                f"moves the verdict from {base['verdict']} {base['conflict']}-{base['clear']} to "
                f"**{r['verdict']} {r['conflict']}-{r['clear']}**.")
            say(f"4. Why: `{hid}` lies on {len(through)} of the {len(paths)} paths; removing it leaves "
                f"{r['surviving']} surviving paths. The paths it carries: ")
            for p in through:
                say("   - " + "; ".join(f"{h['id']}" for h in p["hops"]) + " — sources: " +
                    ", ".join(sorted({h['source_url'] for h in p["hops"]})))
            if severing:
                say("   (Striking any of " + ", ".join(f"`{x['id']}`" for x in severing) +
                    " leaves zero paths — those are links every path shares, so the claim collapses trivially; "
                    "they are not the hinge.)")
            say(f"5. Cross-examination question to the claimant: is the source for `{hid}` "
                f"(<{f['source_url']}>) reliable? If it fails, the verdict falls; striking it flips the verdict while other paths remain alive, so the jury is split on this one fact.")
        else:
            ids = ", ".join(f"`{f['id']}`" for f, _ in table)
            say(f"3. **No hinge:** striking any one of {len(table)} relationships ({ids}) individually leaves the verdict at "
                f"{base['verdict']} {base['conflict']}-{base['clear']}, because independent paths remain "
                f"(minimum surviving paths after one strike: {min(r['surviving'] for _, r in table)} of {len(paths)}).")
            say("4. Evidence for that claim, per relationship: " +
                "; ".join(f"`{f['id']}` ({r['surviving']} paths left, {r['conflict']}-{r['clear']}, [source]({f['source_url']}))" for f, r in table) + ".")
            say("5. The verdict does not depend on trusting any one source document.")
        say()
    say("## Read-only check")
    say()
    try:
        mcp.tool("read_cypher", {"statement": "CREATE (:Probe {x:1})", "parameters": {}})
        say("write attempt: **unexpectedly accepted**")
    except RuntimeError as e:
        say("write attempt `CREATE (:Probe {x:1})` via `read_cypher` → rejected: `" + str(e)[:200].replace("\n", " ") + "`")
    mcp.close()
    sys.stdout.write("\n".join(OUT) + "\n")


if __name__ == "__main__":
    main()

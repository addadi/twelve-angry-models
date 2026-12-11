#!/usr/bin/env python3
"""Twelve Angry Models — the court backend.

  build    typed fact graph (store/who-benefits.rl + manual facts) -> store/court.rl,
           then a Cypher query enumerates conflict PATHS and stores each as (:Path)
  jury     replay the cached scores of every bench into the store (no model needed):
           -> (:Juror)-[:SCORED {bench, p, model, prompt_hash}]->(:Path)
           bench d3   = vllm-sr/d3-edge decision model (data/jury-scores-d3.json, written by tools/jury_d3.py / make jury-d3)
           bench qwen = 12 persona prompts on Ollama qwen3.5:2b logprobs (data/jury-scores.json; live only with JURY=qwen)
           also the model-alone arm: (:Juror)-[:SCORED_ALONE {p}]->(:Case)
  dump-d3  data/jury-d3-input.json: the states + persona questions tools/jury_d3.py sends to d3-edge
  verdict  CASE [--strike ID ...]   verdict computed in Cypher (re-match paths, drop struck, noisy-OR)
  hinge    CASE                     which single fact relationship the verdict hangs on (Cypher, one strike at a time)
  export   web/case.json — every number read back from Relate
  verify   web/case.json == a fresh Cypher recomputation on the read-only store
"""
import argparse, hashlib, json, math, os, sys, urllib.request
import relate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORE = os.environ.get("COURT_STORE") or os.path.join(ROOT, "store", "court.rl")  # COURT_STORE: build elsewhere, keep the shipped file untouched
FACTS_STORE = os.path.join(ROOT, "store", "who-benefits.rl")
SRC = os.path.join(ROOT, "web", "sample-case.json")
CACHE = os.path.join(ROOT, "data", "jury-scores.json")
OUT = os.path.join(ROOT, "web", "case.json")
PROMPT_ID = "path-v1"  # bump when ask() wording changes: part of the score cache key
D3_CACHE = os.path.join(ROOT, "data", "jury-scores-d3.json")
D3_INPUT = os.path.join(ROOT, "data", "jury-d3-input.json")
D3_PROMPT_ID = "d3-v2"   # d3-v1 (JSON state with URLs) scored 0.02-0.14 everywhere; replaced after a format probe
BENCH_MODELS = {"d3": "vllm-sr/d3-edge", "qwen": os.environ.get("JURY_MODEL", "qwen3.5:2b")}
BENCH = os.environ.get("JURY", "d3")   # the bench that drives web/case.json top level and the UI
if BENCH not in BENCH_MODELS:
    sys.exit(f"JURY must be one of {sorted(BENCH_MODELS)}")
MODEL = BENCH_MODELS[BENCH]

# Verdict rule — fixed before any score was seen.
BAR = 0.5          # a juror finds a conflict when noisy-OR p > 0.5
GUILTY_MIN = 9     # >= 9 of 12 conflict -> GUILTY ; 6-8 -> HUNG ; <= 5 -> NOT GUILTY
HUNG_MIN = 6

JURORS = [
    ("skeptic", "The Skeptic", "You demand proof of influence; proximity and money alone are not a conflict."),
    ("regulator", "The Ex-Regulator", "You spent 20 years enforcing federal ethics rules; structural ties worry you."),
    ("engineer", "The Engineer", "You judge only verifiable mechanisms: who controls whom, who pays whom."),
    ("journalist", "The Journalist", "You follow the money; overlapping roles between payer and payee are a story."),
    ("defense", "The Defense Lawyer", "You presume innocence; every inference must be airtight."),
    ("ethicist", "The Ethicist", "You care about appearance of conflict as much as actual conflict."),
    ("auditor", "The Auditor", "You walk the money path edge by edge and weigh documented links only."),
    ("economist", "The Economist", "Large vendors win large contracts; you discount size as evidence."),
    ("contrarian", "The Contrarian", "You assume markets, not malice, unless the link is direct."),
    ("watchdog", "The Watchdog", "You work for a government-integrity NGO; revolving doors are your beat."),
    ("judge", "The Retired Judge", "You weigh whether a reasonable person would see divided loyalty."),
    ("rookie", "The Rookie", "First time on a jury; you read each exhibit at face value."),
]

REL_TYPES = {"ISSUED_BY", "AWARDED_TO", "SUBSIDIARY_OF", "CEO_OF", "BOARD_MEMBER_OF", "EMPLOYEE_OF",
             "ADMINISTRATOR_OF", "COMMANDED", "OPERATED_BY"}
PERSON_RELS = {"CEO_OF", "BOARD_MEMBER_OF", "EMPLOYEE_OF", "ADMINISTRATOR_OF", "COMMANDED"}
NODE_LABELS = {"Agency", "Contract", "Org", "Person", "Mission"}

# ---------------------------------------------------------------- the path query
# A conflict path is a closed loop that starts and ends at the paying agency:
#   agency <-ISSUED_BY- contract -AWARDED_TO-> company -(subsidiary chain 0..3)- group
#   <-role/mission- person  --(ADMINISTRATOR_OF-> agency   |   role-> group2 -(chain 0..3)- recipient2 <-AWARDED_TO- contract2 -ISSUED_BY-> agency)
# Recipient-to-recipient loops are enumerated once: from the larger award to the smaller one.
_ROLE = "[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF]"
_LINKS = [f"(g)<-{_ROLE}-(per:Person)",
          "(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)"]
_CLOSES = [("(per)-[:ADMINISTRATOR_OF]->(ag)", "", "[c.award_year]"),
           (f"(per)-{_ROLE}->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag)",
            "AND c2.amount < c.amount AND o2 <> o", "[c.award_year, c2.award_year]")]


def _legs(case_filter):
    legs = []
    for link in _LINKS:
        for close, where, years in _CLOSES:
            legs.append(
                f"MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE {case_filter} "
                f"MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-{_chain(link, close)} "
                f"WHERE true {where} "
                f"RETURN k.id AS case, relationships(p) AS rels, {years} AS years")
    return legs


def _chain(link, close):
    """link is '(g)<-...-(per:Person)' and close is '(per)-...'; join them into one path pattern."""
    return link + close[len("(per)"):]


LEGS = " UNION ALL ".join(_legs("true"))
LEGS_FOR_CASE = " UNION ALL ".join(_legs("k.id = $case"))

PATH_KEY = "reduce(key = '', r IN rels | key + r.id + '|')"

PATHS = f"""
CALL {{ {LEGS} }}
WITH case, rels, years
WITH case, years, {PATH_KEY} AS key,
     [r IN rels | {{id: r.id, type: type(r), src: startNode(r).name, dst: endNode(r).name, since: r.since, url: r.source_url}}] AS hops,
     [r IN rels WHERE r.since IS NOT NULL | r.since] AS sinces
RETURN DISTINCT case, key, hops, years, sinces,
       any(y IN years WHERE any(s IN sinces WHERE y < toInteger(substring(s, 0, 4)))) AS award_before_role
ORDER BY case, key
"""

# The verdict re-matches the path pattern on the live graph, keeps only paths none of whose
# relationships is struck, joins to the jurors' SCORED p, and combines per juror by noisy-OR:
# p_juror = 1 - prod(1 - p_path).  Votes: conflict if p_juror > $bar.
VERDICT = f"""
CALL {{ {LEGS_FOR_CASE} }}
WITH rels WHERE none(r IN rels WHERE r.id IN $struck)
WITH collect(DISTINCT {PATH_KEY}) AS alive
MATCH (j:Juror)
OPTIONAL MATCH (j)-[s:SCORED]->(pp:Path) WHERE s.bench = $bench AND pp.case = $case AND pp.key IN alive
WITH alive, j, count(pp) AS n, 1 - reduce(q = 1.0, x IN collect(s.p) | q * (1 - x)) AS pj
WITH size(alive) AS surviving, collect({{j: j.id, p: pj, n: n}}) AS votes
WITH surviving, votes, size([v IN votes WHERE v.p > $bar]) AS conflict
RETURN surviving, votes, conflict, size(votes) - conflict AS clear,
       reduce(t = 0.0, v IN votes | t + v.p) / size(votes) AS p,
       CASE WHEN conflict >= {GUILTY_MIN} THEN 'GUILTY' WHEN conflict >= {HUNG_MIN} THEN 'HUNG' ELSE 'NOT GUILTY' END AS verdict
"""

# Model-alone arm: the same jurors, same bar, but the case is only "who paid whom; which people" (no chain).
ALONE = f"""
MATCH (j:Juror)-[s:SCORED_ALONE]->(:Case {{id: $case}})
WITH collect(s.p) AS ps
WITH ps, size([x IN ps WHERE x > $bar]) AS conflict
RETURN conflict, size(ps) - conflict AS clear, reduce(t = 0.0, x IN ps | t + x) / size(ps) AS p,
       CASE WHEN conflict >= {GUILTY_MIN} THEN 'GUILTY' WHEN conflict >= {HUNG_MIN} THEN 'HUNG' ELSE 'NOT GUILTY' END AS verdict
"""

# Graph-alone arm: no model. Counts the stored conflict paths; weighted = sum of 1/hops (shorter chain = more direct).
# Pre-declared rule: GUILTY iff at least one closed loop exists.
GRAPH_ALONE = """
MATCH (p:Path {case: $case})
WITH count(p) AS paths, sum(1.0 / size(p.rel_ids)) AS weighted, size([x IN collect(p) WHERE x.award_before_role]) AS before_role
RETURN paths, weighted, before_role, CASE WHEN paths >= 1 THEN 'GUILTY' ELSE 'NOT GUILTY' END AS verdict
"""

SENTENCE = {
    "ISSUED_BY": "{a} was issued by {b}", "AWARDED_TO": "{a} pays {b}",
    "SUBSIDIARY_OF": "{a} is a subsidiary of {b}", "CEO_OF": "{a} is the CEO of {b}",
    "BOARD_MEMBER_OF": "{a} sits on the board of {b}", "EMPLOYEE_OF": "{a} is an employee of {b}",
    "ADMINISTRATOR_OF": "{a} is the administrator of {b}", "COMMANDED": "{a} commanded {b}",
    "OPERATED_BY": "{a} was operated by {b}",
}


def narrate(hops, years, sinces, flagged):
    """Path text generated from the traversed relationships, in traversal order."""
    parts = []
    for h in hops:
        s = SENTENCE[h["type"]].format(a=h["src"], b=h["dst"])
        s = s[0].upper() + s[1:]
        parts.append(s + (f" (since {h['since']})" if h["since"] else "") + ".")
    if flagged:
        early = sorted({y for y in years if any(y < int(s[:4]) for s in sinces)})
        parts.append(f"Note: award year {', '.join(map(str, early))} precedes the role start "
                     f"{', '.join(sorted(sinces))} on this path.")
    return " ".join(parts)


# ---------------------------------------------------------------- jury
def ask(persona, text):
    prompt = (f"{persona}\nDocumented relationships:\n{text}\n"
              "Does this chain of documented relationships create a conflict of interest? Answer Yes or No.")
    body = {"model": MODEL, "messages": [{"role": "user", "content": prompt}], "think": False,
            "stream": False, "logprobs": True, "top_logprobs": 10,
            "options": {"temperature": 0, "num_predict": 1}}
    req = urllib.request.Request("http://localhost:11434/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=120))
    tops = d["logprobs"][0]["top_logprobs"]
    y = sum(math.exp(t["logprob"]) for t in tops if t["token"].strip().strip('"*').lower() == "yes")
    n = sum(math.exp(t["logprob"]) for t in tops if t["token"].strip().strip('"*').lower() == "no")
    return round(y / (y + n), 4) if y + n else 0.5, hashlib.sha1(prompt.encode()).hexdigest()[:10]


def connect(read_only=False):
    return relate.connect(STORE, read_only=read_only)


# ---------------------------------------------------------------- build
def _store_node(facts, n):
    """Look the node up in the who-benefits store; return its properties or exit loudly."""
    label = n["label"]
    if label == "Contract":
        q, p = "MATCH (x:Contract {award_id:$v}) RETURN properties(x) AS p", {"v": n["award_id"]}
    elif label in ("Agency", "Org", "Person"):
        q, p = f"MATCH (x:{label} {{name:$v}}) RETURN properties(x) AS p", {"v": n["name"]}
    else:
        sys.exit(f"{n['key']}: label {label} cannot have provenance 'store'")
    rows = facts.execute(q, p).fetchall()
    if len(rows) != 1:
        sys.exit(f"{n['key']}: expected exactly one {label} in store/who-benefits.rl, found {len(rows)}")
    return rows[0]["p"]


def _check_store_edge(facts, f, nodes):
    a, b = nodes[f["from"]], nodes[f["to"]]
    def sel(n, v):
        return f"(:{n['label']} {{award_id:${v}}})" if n["label"] == "Contract" else f"(:{n['label']} {{name:${v}}})"
    va = a["award_id"] if a["label"] == "Contract" else a["name"]
    vb = b["award_id"] if b["label"] == "Contract" else b["name"]
    t = f.get("store_type", f["type"])
    rows = facts.execute(f"MATCH {sel(a, 'a')}-[:{t}]->{sel(b, 'b')} RETURN count(*) AS n", {"a": va, "b": vb}).fetchone()
    if rows["n"] < 1:
        sys.exit(f"{f['id']}: {a['key']} -{t}-> {b['key']} is not in store/who-benefits.rl")


def build(_):
    src = json.load(open(SRC))["cases"]
    facts = relate.connect(FACTS_STORE, read_only=True)
    if os.path.exists(STORE):
        os.remove(STORE)
    db = connect()
    for ordinal, c in enumerate(src):
        nodes = {n["key"]: n for n in c["nodes"]}
        db.execute("CREATE (:Case {id:$id, title:$t, headline:$h, amount:$a, ord:$o})",
                   {"id": c["id"], "t": c["title"], "h": c["headline"], "a": c["amount"], "o": ordinal})
        for n in c["nodes"]:
            assert n["label"] in NODE_LABELS, n
            props = {"key": n["key"], "provenance": n["provenance"]}
            if n["provenance"] == "store":
                sp = _store_node(facts, n)
                props["name"] = sp.get("name")
                if "qid" in sp:
                    props["qid"] = sp["qid"]
                if n["label"] == "Contract":
                    props.update(award_id=sp["award_id"], amount=sp["amount"], fiscal_year=sp["fiscal_year"],
                                 award_year=n["award_year"])
                    props["name"] = f"award {sp['award_id']} (${sp['amount']:,.0f})"
            else:
                props["name"] = n["name"]
            n["_qid"] = props.get("qid")
            db.execute(f"CREATE (:{n['label']} $p)", {"p": props})
        db.execute("MATCH (k:Case {id:$c}), (a:Agency {key:$a}) CREATE (k)-[:ABOUT]->(a)",
                   {"c": c["id"], "a": c["agency"]})
        for i, f in enumerate(c["facts"]):
            assert f["type"] in REL_TYPES, f
            a, b = nodes[f["from"]], nodes[f["to"]]
            if f["provenance"] == "store":
                _check_store_edge(facts, f, nodes)
            url = f.get("source_url")
            if not url:
                sys.exit(f"{f['id']}: every fact needs a source_url")
            props = dict(id=f["id"], case=c["id"], exhibit=chr(ord("A") + i), source_url=url, text=f["text"],
                         provenance=f["provenance"], **f.get("props", {}))
            db.execute(f"MATCH (x:{a['label']} {{key:$f}}), (y:{b['label']} {{key:$t}}) "
                       f"CREATE (x)-[:{f['type']} $p]->(y)", {"f": f["from"], "t": f["to"], "p": props})
    for jid, name, persona in JURORS:
        db.execute("CREATE (:Juror {id:$id, name:$n, persona:$p})", {"id": jid, "n": name, "p": persona})
    # Paths: enumerated by Cypher traversal; stored only so jurors can score them.
    n_paths = {}
    for r in db.execute(PATHS).fetchall():
        n_paths[r["case"]] = n_paths.get(r["case"], 0) + 1
        pid = f"{r['case']}-p{n_paths[r['case']]}"
        text = narrate(r["hops"], r["years"], r["sinces"], r["award_before_role"])
        db.execute("CREATE (:Path {id:$id, case:$c, key:$k, text:$t, rel_ids:$ids, award_before_role:$f, hops:$h})",
                   {"id": pid, "c": r["case"], "k": r["key"], "t": text, "h": json.dumps(r["hops"]),
                    "ids": [h["id"] for h in r["hops"]], "f": r["award_before_role"]})
    # model-alone state: who paid which company, which people appear on the paths -- no chain
    for k in db.execute("MATCH (k:Case)-[:ABOUT]->(a:Agency) RETURN k.id AS id, a.name AS agency").fetchall():
        hops = [h for r in db.execute(PATHS).fetchall() if r["case"] == k["id"] for h in r["hops"]]
        state = alone_state(k["agency"], sorted({h["dst"] for h in hops if h["type"] == "AWARDED_TO"}),
                            sorted({h["src"] for h in hops if h["type"] in PERSON_RELS}))
        db.execute("MATCH (c:Case {id:$c}) SET c.alone_state = $s", {"c": k["id"], "s": state})
    db.commit()
    print(f"built {STORE}: " + ", ".join(f"{k}: {v} paths" for k, v in n_paths.items()))


D3_QUESTION = "Does this chain of documented relationships create a conflict of interest for the paying agency?"
D3_ALONE_QUESTION = "Does this create a conflict of interest for the paying agency?"


def d3_hash(state, instructions):
    return hashlib.sha1((state + "\n" + instructions).encode()).hexdigest()[:10]


def d3_key(persona_id, item):
    return f"{BENCH_MODELS['d3']}|{D3_PROMPT_ID}|{persona_id}|{item}"


def _sentence(h):
    s = SENTENCE[h["type"]].format(a=h["src"], b=h["dst"])
    return s[0].upper() + s[1:] + "."


def alone_state(agency, companies, people):
    """Chain-free plain-English facts: who paid whom and which people appear, no relationships between them."""
    return (f"{agency} paid {' and '.join(companies)}. "
            f"People connected to the case: {', '.join(people)}.")


def d3_items(db):
    """What d3-edge is asked: per Path the documented hops as plain English, per Case the chain-free facts."""
    items = []
    for r in db.execute("MATCH (p:Path) RETURN p.id AS id, p.case AS case, p.key AS key, p.hops AS hops ORDER BY p.id"):
        state = " ".join(_sentence(h) for h in json.loads(r["hops"]))
        items.append(dict(kind="path", id=r["id"], case=r["case"], item=r["key"], state=state, question=D3_QUESTION))
    for r in db.execute("MATCH (c:Case) RETURN c.id AS id, c.alone_state AS s ORDER BY c.ord"):
        items.append(dict(kind="alone", id=r["id"], case=r["id"], item="alone:" + r["id"], state=r["s"],
                          question=D3_ALONE_QUESTION))
    return items


def dump_d3(_):
    db = connect(read_only=True)
    out = dict(model=BENCH_MODELS["d3"], prompt_id=D3_PROMPT_ID,
               jurors=[dict(id=j, persona=p) for j, _, p in JURORS], items=d3_items(db))
    json.dump(out, open(D3_INPUT, "w"), indent=1)
    print(f"wrote {D3_INPUT}: {len(out['items'])} items x {len(JURORS)} personas")


def _link(db, bench, jid, pid, p, h):
    db.execute("MATCH (j:Juror {id:$j}), (e:Path {id:$e}) CREATE (j)-[:SCORED {bench:$b, p:$p, model:$m, prompt_hash:$h}]->(e)",
               {"j": jid, "e": pid, "b": bench, "p": p, "m": BENCH_MODELS[bench], "h": h})


def jury_d3(db):
    cache = json.load(open(D3_CACHE)) if os.path.exists(D3_CACHE) else {}
    for it in d3_items(db):
        for jid, _, persona in JURORS:
            instr = f"{persona} {it['question']}"
            e = cache.get(d3_key(jid, it["item"]))
            if not e or e["prompt_hash"] != d3_hash(it["state"], instr):
                sys.exit(f"d3 score missing/stale for {jid} / {it['id']}: run `make jury-d3` (needs the d3 model once)")
            if it["kind"] == "path":
                _link(db, "d3", jid, it["id"], e["p"], e["prompt_hash"])
            else:
                db.execute("MATCH (j:Juror {id:$j}), (k:Case {id:$k}) CREATE (j)-[:SCORED_ALONE {p:$p, model:$m, prompt_hash:$h}]->(k)",
                           {"j": jid, "k": it["id"], "p": e["p"], "m": BENCH_MODELS["d3"], "h": e["prompt_hash"]})


def jury_qwen(db, live):
    """Old bench. Replays data/jury-scores.json; calls Ollama for misses only when live (JURY=qwen)."""
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    model = BENCH_MODELS["qwen"]
    rows = db.execute("MATCH (p:Path) RETURN p.id AS id, p.text AS text ORDER BY p.id").fetchall()
    keys = {(jid, r["id"]): f"{model}|{PROMPT_ID}|{jid}|{r['id']}|{hashlib.sha1(r['text'].encode()).hexdigest()[:8]}"
            for jid, _, _ in JURORS for r in rows}
    if not live and not all(k in cache for k in keys.values()):
        print("qwen bench: cache incomplete, skipped (run JURY=qwen make court to fill it)")
        return False
    used = {}
    for jid, name, persona in JURORS:
        for r in rows:
            key = keys[(jid, r["id"])]
            if key not in cache:
                cache[key] = ask(persona, r["text"])
                print(f"  {name:<18} {r['id']:<20} p={cache[key][0]}", flush=True)
            used[key] = cache[key]
            _link(db, "qwen", jid, r["id"], *cache[key])
    if live:
        json.dump(used, open(CACHE, "w"), indent=1, sort_keys=True)
    return True


def jury(_):
    db = connect()
    jury_d3(db)
    ok = jury_qwen(db, live=BENCH == "qwen")
    db.commit()
    print("scored benches: d3" + (", qwen" if ok else "") + f"; {len(JURORS)} jurors; model-alone arm stored")


# ---------------------------------------------------------------- verdict / hinge
def verdict(db, case, struck=(), bench=None):
    return db.execute(VERDICT, {"case": case, "struck": list(struck), "bar": BAR, "bench": bench or BENCH}).fetchone()


def fact_ids(db, case):
    return [r["id"] for r in db.execute(
        "MATCH ()-[r]->() WHERE r.case = $c AND r.id IS NOT NULL RETURN r.id AS id, r.exhibit AS ex ORDER BY ex", {"c": case})]


def strike_table(db, case, bench=None):
    base = verdict(db, case, (), bench)
    rows = []
    for i in fact_ids(db, case):
        v = verdict(db, case, [i], bench)
        rows.append(dict(id=i, conflict=v["conflict"], verdict=v["verdict"], surviving=v["surviving"],
                         delta=abs(v["conflict"] - base["conflict"]), dp=round(abs(v["p"] - base["p"]), 4)))
    return rows


def hinge(db, case, table=None, bench=None):
    table = table or strike_table(db, case, bench)
    # the fact the verdict hangs on: prefer a strike that flips votes while some path still stands
    # (striking the award itself trivially erases every path), then the largest swing
    best = max(table, key=lambda r: (r["delta"] > 0 and r["surviving"] > 0, r["delta"], r["dp"], r["id"]))
    return {"fact_id": best["id"], "delta": best["delta"], "dp": best["dp"],
            "verdict_after": best["verdict"], "conflict_after": best["conflict"]}


# ---------------------------------------------------------------- export / verify
def snapshot(db, cid):
    """Everything about one case, read back from the store (shared by export and verify)."""
    seen, edges, evidence = {}, [], []
    for r in db.execute(
            "MATCH (a)-[r]->(b) WHERE r.case = $c AND r.id IS NOT NULL RETURN r.id AS id, a.key AS f, b.key AS t, type(r) AS ty, "
            "r.exhibit AS ex, r.text AS tx, r.source_url AS u, r.provenance AS pv, r.since AS since, "
            "labels(a)[0] AS al, a.name AS an, a.provenance AS apv, labels(b)[0] AS bl, b.name AS bn, b.provenance AS bpv "
            "ORDER BY r.exhibit", {"c": cid}):
        seen[r["f"]] = dict(id=r["f"], label=r["al"], name=r["an"], provenance=r["apv"])
        seen[r["t"]] = dict(id=r["t"], label=r["bl"], name=r["bn"], provenance=r["bpv"])
        e = dict(id=r["id"], **{"from": r["f"], "to": r["t"]}, type=r["ty"], exhibit=r["ex"], provenance=r["pv"])
        if r["since"]:
            e["since"] = r["since"]
        edges.append(e)
        evidence.append(dict(id=r["id"], exhibit=r["ex"], type=r["ty"], text=r["tx"], source_url=r["u"],
                             provenance=r["pv"], cites_edge_ids=[r["id"]]))
    paths = [dict(id=r["id"], rel_ids=r["ids"], text=r["t"], award_before_role=r["f"]) for r in db.execute(
        "MATCH (p:Path {case:$c}) RETURN p.id AS id, p.rel_ids AS ids, p.text AS t, p.award_before_role AS f ORDER BY p.id", {"c": cid})]
    return list(seen.values()), edges, evidence, paths


def benches_in_store(db):
    have = {r["b"] for r in db.execute("MATCH ()-[s:SCORED]->() RETURN DISTINCT s.bench AS b")}
    return [BENCH] + sorted(have - {BENCH}) if BENCH in have else sorted(have)


def bench_view(db, cid, bench):
    """One bench's jury result on one case, all from Cypher."""
    scores = {}
    for r in db.execute("MATCH (j:Juror)-[s:SCORED {bench:$b}]->(p:Path {case:$c}) RETURN j.id AS j, p.id AS e, s.p AS p",
                        {"b": bench, "c": cid}):
        scores.setdefault(r["j"], {})[r["e"]] = r["p"]
    v = verdict(db, cid, (), bench)
    table = strike_table(db, cid, bench)
    return dict(model=BENCH_MODELS[bench], scores=scores,
                baseline=dict(conflict=v["conflict"], clear=v["clear"], verdict=v["verdict"],
                              p=round(v["p"], 4), surviving=v["surviving"]),
                strikes=table, hinge=hinge(db, cid, table, bench))


def arms(db, cid):
    """Three arms on the d3 bench: graph alone (no model), model alone (no chain), model + graph."""
    g = db.execute(GRAPH_ALONE, {"case": cid}).fetchone()
    m = db.execute(ALONE, {"case": cid, "bar": BAR}).fetchone()
    both = verdict(db, cid, (), "d3")
    return dict(
        model=BENCH_MODELS["d3"],
        graph_alone=dict(paths=g["paths"], weighted=round(g["weighted"], 4), before_role=g["before_role"], verdict=g["verdict"]),
        model_alone=dict(conflict=m["conflict"], clear=m["clear"], p=round(m["p"], 4), verdict=m["verdict"]),
        model_graph=dict(conflict=both["conflict"], clear=both["clear"], p=round(both["p"], 4), verdict=both["verdict"]))


def export(_):
    db = connect(read_only=True)
    jur = [dict(id=r["id"], name=r["n"], persona=r["p"], model=MODEL) for r in db.execute(
        "MATCH (j:Juror) RETURN j.id AS id, j.name AS n, j.persona AS p ORDER BY j.id")]
    out = []
    for c in db.execute("MATCH (c:Case) RETURN c ORDER BY c.ord").fetchall():
        c = c["c"]; cid = c["id"]
        nodes, edges, ev, paths = snapshot(db, cid)
        views = {b: bench_view(db, cid, b) for b in benches_in_store(db)}
        main = views[BENCH]
        out.append(dict(id=cid, title=c["title"], headline=c["headline"], amount=c["amount"],
                        graph=dict(nodes=nodes, edges=edges), evidence=ev, paths=paths, jurors=jur,
                        bench=BENCH, model=MODEL, scores=main["scores"],
                        bar=BAR, guilty_min=GUILTY_MIN, hung_min=HUNG_MIN,
                        baseline=main["baseline"], strikes=main["strikes"], hinge=main["hinge"],
                        benches=views, arms=arms(db, cid)))
    json.dump({"source": "store/court.rl", "bench": BENCH, "model": MODEL, "cases": out}, open(OUT, "w"), indent=1)
    for c in out:
        a = c["arms"]
        print(f"{c['id']} [{BENCH}]: {c['baseline']}  hinge={c['hinge']}")
        print(f"   arms: graph-alone={a['graph_alone']}  model-alone={a['model_alone']}  model+graph={a['model_graph']}")
        for b, v in c["benches"].items():
            print(f"   bench {b} ({v['model']}): {v['baseline']['verdict']} {v['baseline']['conflict']}-{v['baseline']['clear']}")


def check(_):
    """Assert web/case.json equals a fresh Cypher recomputation on the read-only store."""
    db = connect(read_only=True)
    shipped_doc = json.load(open(OUT))
    global BENCH, MODEL
    BENCH = shipped_doc["bench"]; MODEL = BENCH_MODELS[BENCH]   # replay the bench the file was exported with
    bad = 0
    for c in shipped_doc["cases"]:
        cid = c["id"]
        nodes, edges, ev, paths = snapshot(db, cid)
        views = {b: bench_view(db, cid, b) for b in benches_in_store(db)}
        main = views[BENCH]
        got = main["baseline"]
        # the stored Paths must be exactly what the path query enumerates now
        fresh = {r["key"] for r in db.execute(PATHS).fetchall() if r["case"] == cid}
        stored = {r["k"] for r in db.execute("MATCH (p:Path {case:$c}) RETURN p.key AS k", {"c": cid})}
        checks = {"baseline": got == c["baseline"], "strikes": main["strikes"] == c["strikes"],
                  "hinge": main["hinge"] == c["hinge"], "scores": main["scores"] == c["scores"],
                  "benches": views == c["benches"], "arms": arms(db, cid) == c["arms"],
                  "paths": paths == c["paths"] and fresh == stored,
                  "evidence": ev == c["evidence"] and edges == c["graph"]["edges"]
                              and sorted(map(json.dumps, nodes)) == sorted(map(json.dumps, c["graph"]["nodes"]))}
        ok = all(checks.values())
        print(f"{'OK  ' if ok else 'FAIL'} {cid}: {got['verdict']} {got['conflict']}-{got['clear']} p={got['p']} "
              f"hinge={c['hinge']['fact_id']} bench={BENCH}" + ("" if ok else f"  failed: {[k for k, x in checks.items() if not x]}"))
        bad += not ok
    sys.exit(1 if bad else 0)


def main():
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("build"); sp.add_parser("jury"); sp.add_parser("export"); sp.add_parser("verify"); sp.add_parser("dump-d3")
    v = sp.add_parser("verdict"); v.add_argument("case"); v.add_argument("--strike", nargs="*", default=[])
    h = sp.add_parser("hinge"); h.add_argument("case")
    a = ap.parse_args()
    if a.cmd == "verdict":
        r = verdict(connect(read_only=True), a.case, a.strike)
        print(f"{r['verdict']} {r['conflict']}-{r['clear']}  p={r['p']:.3f}  surviving paths={r['surviving']}")
    elif a.cmd == "hinge":
        print(hinge(connect(read_only=True), a.case))
    else:
        {"build": build, "jury": jury, "export": export, "verify": check, "dump-d3": dump_d3}[a.cmd](a)


if __name__ == "__main__":
    main()

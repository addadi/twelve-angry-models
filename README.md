# Twelve Angry Models

**Every federal dollar has a path back to a person. We put those paths on trial.**
For procurement reporters and inspector-general analysts, who today cross USAspending, filings and
Wikidata by hand, one hop at a time.
15,377 nodes of real US federal spending in one committed Relate file; one Cypher pattern finds
**178 conflict loops** live in your browser (Relate compiled to WebAssembly, no server); strike one
fact and the same query re-runs; a 0.59B open-weight decision model judges each loop; the verdict
is computed in Cypher.

▶ **Demo video (1:42):** https://youtu.be/4b592lxQD50 ·
**Slides:** [`docs/deck/index.html`](docs/deck/index.html) (open in a browser, ← →)

![Relate Explorer: 178 conflict loops on the federal graph](docs/explorer.png)

## Judge run — 3 commands, no keys, no server, no model

```bash
curl -sSfL https://relatedb.ai/install.sh | bash && export PATH="$HOME/.local/bin:$PATH"   # Relate CLI 1.6.0+, if missing
git clone https://github.com/addadi/twelve-angry-models && cd twelve-angry-models
make setup && make court && make court-verify && make verify-federal   # Python 3.10+, git, make
python3 -m http.server -d web 8000
#  http://localhost:8000/explorer.html  15k-node graph, Relate running as WebAssembly in the tab
#  http://localhost:8000/court.html     the jury: open-weight decision model, verdict in Cypher
```

Expected: `make court-verify` prints `OK boeing-rtx-dod … OK spacex-nasa …`; `make verify-federal` prints
`… 178, 65 people … FEDERAL OK` (it re-runs the browser's exact Cypher natively); the explorer status
bar shows `loaded 15377 nodes / 30755 relationships into Relate (WASM)`; **Find conflict loops**
lists 178 loops (96 interlock · 82 revolving-door · 65 people). Any Cypher can be typed into the
in-page console.

## Where the data lives and how to refresh it

| Store | Built from | Rebuild |
|---|---|---|
| `store/federal.rl` | `data/v3/*.json` (processed USAspending + Wikidata, committed) | `make federal` (≈2 s load + export of `web/data/graph.json`); re-fetch with `.venv/bin/python tools/fetch_v3.py` (rate-limited, ~30–60 min; raw cache `data/v3/raw/` is gitignored) |
| `store/court.rl` | `web/sample-case.json` + `data/jury-scores-d3.json` | `make rebuild-court`; re-score with `make jury-d3` |
| `store/who-benefits.rl` | `data/*.json` | `make load bundle` |

Prerequisites: Relate CLI **1.6.0+**, Python **3.10+** (tested 3.14), any modern browser for the explorer (WebGL + WebAssembly).

**Clean-room check (Dec 11):** a fresh `ubuntu:24.04` container with only `git make curl python3 python3-venv`
ran exactly these commands (Relate v1.6.0 from the official installer, Python 3.12): both `OK` lines,
`FEDERAL OK`, a clean `git status`; from the host browser the explorer loaded 15,377 nodes into
Relate WASM in 3.2 s, found 178 loops, the console answered a query, and the court flipped
GUILTY 12–0 → NOT GUILTY 3–9 on the Shotwell objection, with zero console errors.

## The numbers (all read back from the committed stores)

| | |
|---|---|
| `store/federal.rl` | **15,377 nodes · 30,755 relationships** — 11,956 FY24–25 contract awards to the top 1,000 recipients across 56 agencies (USAspending), 999 orgs, 2,366 people, 2,234 dated government posts (Wikidata). Details: [`docs/data-v3.md`](docs/data-v3.md) |
| Conflict loops | **178**: 96 interlocks (one person holds roles at two companies the same agency pays, through ≤3 subsidiary hops, same corporate family excluded) + 82 revolving doors (a former official with a role at a company their agency pays; date overlap flagged) |
| Relate vs SQLite | Identical 39,098 loop paths. **Relate 0.86 s vs tuned SQLite 25.1 s (29×)**; strike query 0.84 s vs 24.1 s; revolving door 6 ms vs 408 ms (69×). Untuned SQLite ran >300 s (bad join order). 9 lines of Cypher vs 31 lines / 12 joins of recursive SQL. [`docs/why-relate.md`](docs/why-relate.md), raw log [`docs/sqlite-compare-federal.log`](docs/sqlite-compare-federal.log) |
| In the browser | Relate WASM loads the full graph in ~3 s; loop queries ~4.4 s (interlock) and ~0.25 s (revolving door) |
| The jury | `vllm-sr/d3-edge`, 0.59B, Apache-2.0 — from names alone it acquits SpaceX × NASA 0–12 (p 0.24); reading the 8 graph paths it convicts 12–0 (p 0.85); strike the Shotwell exhibit → 3–9 |

**Modelling notes, stated honestly.** Index funds and banks recorded on Wikidata as "owned by"
(BlackRock, Vanguard, State Street, …) are kept as `OWNED_BY` stakes, not parents — otherwise
every defense prime "shares" BlackRock's CEO. `(:Agency)-[:PAYS {usd, contracts}]->(:Org)` is a
projection computed in Cypher from the contracts so loop search is fast enough for the browser.
Dollar figures on a loop are what the agency paid both companies in total, not money tied to the
conflict. Only 290 of 1,000 recipients resolved to Wikidata (~47% of dollars); unresolved
recipients have no people and so can't form loops.

## Who this is for and what they do today

A procurement or accountability reporter, or an inspector-general analyst, today cross-checks
USAspending award records, Wikidata / SEC officer and board data, and agency bios **by hand, one
hop at a time**. This repo takes the same public facts, enumerates every money → company →
person → agency path as a Cypher query, puts each path on trial before twelve jurors, and shows
which single fact the conclusion depends on. Not a finding of wrongdoing — a map of what the
record would have to support, and how fragile that support is.

**The insight: what the jury does with a documented chain depends on the model — and the court shows which single fact it hangs on.**
The jury is `vllm-sr/d3-edge`, an open-weight decision model (see below). Results, same fixed rule everywhere:

| case | graph alone (Cypher, no model) | model alone (d3-edge, no chain) | model + graph (d3-edge) | old bench: qwen3.5:2b + graph |
|---|---|---|---|---|
| Boeing × RTX (2 paths) | GUILTY (2 closed loops) | NOT GUILTY 0–12 (mean p 0.19) | **NOT GUILTY 3–9** (mean p 0.41) | GUILTY 10–2 |
| SpaceX × NASA (8 paths) | GUILTY (8 closed loops) | NOT GUILTY 0–12 (mean p 0.24) | **GUILTY 12–0** (mean p 0.85) | GUILTY 12–0 |

- **SpaceX × NASA** is convicted 12–0 by d3-edge only once it sees the chains (alone: 0–12). But it is
  not robust: striking the Shotwell exhibits (`e-shotwell-spx`, `e-shotwell-aero`) drops it to
  **NOT GUILTY 3–9**; the court names `e-shotwell-spx` as the hinge. Striking either NASA award
  exhibit (`c1-*`) gives 7–5 (HUNG).
- **Boeing × RTX**: d3-edge returns **NOT GUILTY 3–9**; striking the Ortberg RTX board seat takes it to
  0–12. The graph alone says "two loops exist" — the model says that is not enough.
- **Honest reading:** the graph supplies the candidate chains, the model supplies a calibrated
  "does this look like a conflict" signal, and neither alone gives these verdicts. The old
  qwen3.5:2b bench (kept in the store as `SCORED {bench:'qwen'}`; `JURY=qwen`) convicts both cases and makes
  SpaceX unshakeable — a different small model, a different verdict, which is why we publish both.

![The Twelve Angry Models courtroom: the exhibit graph, objectionable exhibits, twelve jury seats and the verdict band — all read from store/court.rl](docs/court.png)

## In 30 seconds

- **The store.** `store/court.rl` — one committed Relate bundle: 46 nodes, 293 relationships,
  two cases. A **typed fact graph** — `(:Agency)<-[:ISSUED_BY]-(:Contract {award_id, amount})-[:AWARDED_TO]->(:Org)`,
  `(:Org)-[:SUBSIDIARY_OF]->(:Org)`, `(:Person)-[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF]->(:Org)`,
  `(:Person)-[:ADMINISTRATOR_OF {since}]->(:Agency)`, `(:Person)-[:COMMANDED]->(:Mission)-[:OPERATED_BY]->(:Org)` —
  where **the exhibits are the relationships**: each carries `{exhibit, id, source_url, text}`.
  Boeing/RTX/Ortberg/DoD and SpaceX/NASA facts are checked against `store/who-benefits.rl` at build time;
  Isaacman facts are `provenance:'manual'` with a `source_url`.
- **The paths are what jurors judge.** A Cypher query enumerates *conflict paths* — money →
  company → (subsidiary chain, `*0..3`) → person → back to the paying agency or to another
  recipient of the same agency — and stores each as `(:Path {id, case, text, rel_ids})`. Path
  text is generated from the traversed relationships. 10 paths: 2 Boeing × RTX, 8 SpaceX × NASA.
- **The jurors.** Twelve persona prompts over **`vllm-sr/d3-edge`** (0.59B parameters, Apache-2.0,
  open weights, a "system one" decision model that returns probabilities, not text). For each path the
  state is the chain as plain English (one sentence per documented relationship, no URLs or ids) and each
  persona is a yes/no `noul` question: persona text + *"Does this chain of documented relationships create
  a conflict of interest for the paying agency?"*. `p` is the model's P(true), stored as
  `(:Juror)-[:SCORED {bench:'d3', p, model, prompt_hash}]->(:Path)` — 120 edges, plus 120 for the old
  qwen3.5:2b bench and 24 `SCORED_ALONE` edges for the model-alone arm. Scored once on CPU
  (~10 min, ~1 min per path with 12 questions batched); judges replay from `data/jury-scores-d3.json`.
- **The court is Cypher (rule fixed before any score was seen).** The query keeps the paths none
  of whose relationships is in `$struck`, joins them to `SCORED`, and combines each juror's
  surviving paths by **noisy-OR**, `1 − ∏(1 − p)`. A juror finds a conflict if that is **> 0.5**.
  ≥9 of 12 → GUILTY, 6–8 → HUNG, ≤5 → NOT GUILTY.
- **Results as run (not tuned, no hand edits).**

  | Case | As filed (d3-edge) | Single strikes (d3-edge) | qwen bench as filed |
  |---|---|---|---|
  | Boeing × RTX (2 paths) | **NOT GUILTY 3–9** (p = 0.408) | `e-ortberg-rtx` → 0–12 (hinge); either award, `e-ortberg-ceo` → 0–12; Rockwell/Collins chain facts → 0–12 | GUILTY 10–2 (p = 0.639) |
  | SpaceX × NASA (8 paths) | **GUILTY 12–0** (p = 0.847) | `e-shotwell-spx` / `e-shotwell-aero` → NOT GUILTY 3–9 (hinge); `c1-*` → 7–5; `c2-*`, `ae1-*` → 11–1; `ae2-*` → 12–0 with 6 paths | GUILTY 12–0 (no strike moves a juror) |

  Robustness is a property of the rule (noisy-OR over redundant paths), reported as such. The
  Musk/Alphabet/Swarm facts lie on no closed conflict path and move nothing.
- **Scores depend on the prompt — disclosed.** Every `SCORED` edge carries its `prompt_hash`;
  the shipped d3-edge run uses prompt `d3-v2` (`D3_PROMPT_ID` in `tools/court.py`; the qwen bench uses `path-v1`).
- **Reproducible offline.** `make court` rebuilds the graph into a temp copy (the committed `store/court.rl` stays untouched; `make rebuild-court` rewrites it), enumerates the paths and replays the
  committed score cache — no model, no API key, no network.

## An agent cross-examines the court over MCP

`relate serve --mcp stdio` exposes the store read-only, so an agent can cross-examine the court
itself: discover the schema, read the paths, strike a fact, re-run the verdict query, and report
which fact the conclusion hangs on. `docs/agent-transcript-court.md` is a recorded run; reproduce
it with `.venv/bin/python tools/court_agent.py`. (An earlier transcript against the base store
is in `docs/agent-transcript.md`.)

## Tools, AI use and prior work

**Relate 1.6.0 features used:** single-file `.rl` stores (`store/federal.rl`, `store/court.rl`, opened read-only);
**Relate WebAssembly** (`@relate/relate-wasm`) running the loop Cypher in the browser;
Cypher 25 quantified paths (`-[:SUBSIDIARY_OF*0..3]-`) for path enumeration; query parameters
(`$case`, `$struck`) for the counterfactual; the read-only MCP server (`relate serve --mcp stdio`);
and the Python client `relate-db`.

**Third-party components:**

- **`vllm-sr/d3-edge`** (Apache-2.0, 0.59B) via `transformers==5.17.0` + torch on CPU — the jury.
  **Judges need no key and no model:** `make court` replays the committed cache
  `data/jury-scores-d3.json`. To re-score: `make jury-d3` (creates `.venv-d3`, downloads the model).
  **Needs:** ~1.2 GB for the model (`models/d3-edge`) + ~1.3 GB for `.venv-d3` (CPU-only torch); measured 4 min 13 s for a cold `JURY_D3_LIMIT=1 make jury-d3`; ~10–15 min on CPU for all
  12 items (~50 s each, 12 personas batched; model load ~2 s from a warm cache; a cold run adds the pip install and download).
  `D3_MODEL=/path` reuses a local copy. **Quick check:** `JURY_D3_LIMIT=1 make jury-d3` loads the model, re-scores the
  first item (~1 min) and compares it with the committed cache (identical to 4 decimals in our run), writing nothing.
  Without the limit it re-scores only cache misses, then runs `make court`; run `make rebuild-court` to ship the result.
- **Ollama + `qwen3.5:2b`** — the earlier jury bench (`JURY=qwen`), still replayable from `data/jury-scores.json`.
- **Disclosure — prompt format.** The first d3-edge run (prompt `d3-v1`, the chain as JSON with source URLs)
  scored every path 0.02–0.14. A probe on a hand-written two-sentence Ortberg example showed the model is
  format-sensitive (plain English 0.91, the JSON 0.02–0.14, an obvious non-conflict 0.04), so the state was
  changed to plain-English sentences (`d3-v2`). That decision was made before any `d3-v2` verdict was seen;
  the `d3-v1` scores are kept in the cache but unused.
- **vis-network 9.1.9** — vendored in `web/vendor/` (Apache-2.0 / MIT).
- **@relate/relate-wasm 1.6.0** (Relate compiled to WebAssembly), **sigma.js 3.0.3** and **graphology 0.26** (MIT) — vendored in `web/vendor/` for the explorer.
- **Piper TTS** (MIT) with the `en_US-ryan-high` voice — narration of the demo video, generated locally.
- **Data:** [Wikidata](https://www.wikidata.org) (CC0) and [USAspending.gov](https://www.usaspending.gov) (public domain).

**AI tools used:** the project was built with AI coding agents (Claude Sonnet and Opus, and GLM,
through the pi coding harness) for code, docs and data checks, directed and reviewed by the
author. The jury itself is the local open-weight d3-edge model, not a cloud API.

**Prior work:** none of the author's earlier code is reused; work started after Nov 11, 2026.
Open-source libraries are those listed above. No API keys are committed.

## How we use Relate — and why

- **Mode: a single-file `.rl` bundle.** The courtroom ships as `store/court.rl`, one file you
  commit, copy, `curl`, and open read-only. The whole trial — facts, exhibits, per-juror
  probabilities, verdict — lives *in* the file, so an audit never needs our machine, a server, or
  a model:

  ```
  $ relate info -d store/court.rl
  layout: .rl bundle
  codec: parquet
  format version: 9
  total bytes: 135168
  nodes (at checkpoint LSN 341): 46
  relationships (at checkpoint LSN 341): 293
  ```

  Development builds into a directory store; `relate clone` exports the bundle. The committed
  `data/jury-scores.json` cache means the scored run replays anywhere, byte for byte.
- **Why it has to be a graph.** "Which single fact carries the verdict?" is *delete one edge,
  re-run one aggregate* — a graph question. The jurors' opinions are properties **on edges**, so
  disagreement is queryable instead of averaged away in a Python float.

## The foundation: Who Benefits? (same repo, same pipeline)

The courtroom stands on our **Who Benefits** data pipeline — the base store
`store/who-benefits.rl` (90 KB, **915 nodes, 1,613 relationships**): FY2025 US federal contract
awards from [USAspending.gov](https://api.usaspending.gov), corporate ownership and boards from
Wikidata (`P749` parent, `P127` owned by, `P169` CEO, `P3320` board member), 15 seed
organisations, two hops of corporate tree. The Boeing × RTX interlock is the shipped finding of
`queries/11-conflicts.cypher` on that store: **Boeing's CEO sits on RTX's board, and the
Department of Defense paid both in FY2025.**

The court's exhibits quote the same sources — award `FA812426FB003` obligates the Pentagon to
pay RTX **$494,190,439**; award `W58RGZ23F0347` obligates it to pay Boeing **$62,080,616**; the
SpaceX exposure is awards `NNK17MA01T` (**$3,549,243,793**) + `80KSC020C0012`
(**$139,924,073**). Every exhibit's `source_url` points at the USAspending award page or the
Wikidata entity it restates. Base-store questions still run: `make quickstart`, `make demo`.

## Quickstart

**Prerequisites:** the [Relate](https://relatedb.ai) CLI (**v1.6.0 or newer**) and Python 3.10+.
**No server, no account, no API keys, no Ollama** for the shipped verdicts.

```bash
git clone https://github.com/addadi/twelve-angry-models && cd twelve-angry-models
curl -sSfL https://relatedb.ai/install.sh | bash        # Relate, if you don't have it

# 1. The courtroom, offline: rebuilds a temp copy of the court store, replays the committed jury cache, exports web/case.json
make setup && make court

# 2. The courtroom UI: verdicts, Objection! buttons, the hinge
python3 -m http.server -d web 8000                      # -> http://localhost:8000/court.html
```

What you should see at the end of `make court`:

```
boeing-rtx-dod [d3]: {'conflict': 3, 'clear': 9, 'verdict': 'NOT GUILTY', 'p': 0.4077, 'surviving': 2}  hinge={'fact_id': 'e-ortberg-rtx', 'delta': 3, ...}
spacex-nasa [d3]: {'conflict': 12, 'clear': 0, 'verdict': 'GUILTY', 'p': 0.8474, 'surviving': 8}  hinge={'fact_id': 'e-shotwell-spx', 'delta': 9, 'dp': 0.4909, ...}
```

In the browser: *United States v. Boeing × RTX* opens **NOT GUILTY 3–9** with 2 conflict paths
standing; any strike on its chain takes it to 0–12. *United States v. SpaceX* opens **GUILTY 12–0**
with 8 paths; Objection! on a Shotwell exhibit → **NOT GUILTY 3–9**, which the hinge button names.

```bash
.venv/bin/python tools/court.py verdict boeing-rtx-dod                          # NOT GUILTY 3-9  p=0.408  surviving paths=2
.venv/bin/python tools/court.py verdict boeing-rtx-dod --strike e-ortberg-rtx   # NOT GUILTY 0-12
.venv/bin/python tools/court.py verdict spacex-nasa --strike e-shotwell-spx     # NOT GUILTY 3-9 (4 paths left)
.venv/bin/python tools/court.py hinge boeing-rtx-dod
.venv/bin/python tools/court.py verify                                          # web/case.json == fresh Cypher recomputation
```

**Re-score with d3-edge (optional).** `make jury-d3` (see Tools). **Old qwen bench with a live Ollama model:**

```bash
ollama pull qwen3.5:2b                 # or your choice, e.g. llama3.2:3b
JURY_MODEL=llama3.2:3b make court      # cache hits per model are reused; new pairs are scored live
rm data/jury-scores.json && make court # full re-score from scratch
```

## Architecture

```
  store/court.rl  ── typed fact graph · sourced exhibit relationships · :Path nodes · SCORED edges
        ▲                                         ▲
        │ tools/court.py build                    │ writes p per juror × path
  web/sample-case.json (cases, exhibits,   12 JURORS — persona prompts over one local model
  source URLs; checked vs who-benefits)    (d3-edge system_one, plain-English state; old bench: qwen3.5:2b via Ollama):
                                           p = Σexp(lp "yes") / (Σ"yes" + Σ"no")   else 0.5
        │
        ▼ COURT — Cypher: surviving paths → noisy-OR per juror → count(p > 0.5) → ≥9 / 6–8 / ≤5
```

**The verdict is a Cypher query** (`VERDICT` in `tools/court.py`, which matches the live path
pattern in four legs; the runnable form over the stored `:Path` nodes is shown below):

```cypher
MATCH (p:Path {case:$case})
WHERE none(i IN p.rel_ids WHERE i IN $struck)            // struck relationships kill paths
WITH collect(p.id) AS alive
MATCH (j:Juror)
OPTIONAL MATCH (j)-[s:SCORED]->(pp:Path) WHERE pp.case = $case AND pp.id IN alive
WITH j, 1 - reduce(q = 1.0, x IN collect(s.p) | q * (1 - x)) AS pj   // noisy-OR per juror
RETURN count(CASE WHEN pj > 0.5 THEN 1 END) AS conflict, count(*) AS jurors
```

**The hinge.** `tools/court.py hinge CASE` strikes each fact relationship singly, re-runs the
verdict, and reports the strike that moves the most jurors **while at least one conflict path still
stands** (striking an award erases every path, which is trivially true and not informative).
Boeing × RTX (d3-edge): hinge `e-ortberg-rtx` (3 jurors move, → 0–12).
SpaceX (d3-edge): hinge `e-shotwell-spx` → 3–9 (9 jurors move). Under the qwen bench no single strike moved any juror.

**Exports.** `tools/court.py export` reads every number back out of the store into
`web/case.json` — the browser never re-computes a probability; it re-tallies what the database
already concluded.

## Ask the store your own questions

Every query below was run against the shipped store with
`relate query -d store/court.rl --mode table`; the outputs quoted match.

**The docket — what is on trial:**

```bash
relate query -d store/court.rl --mode table <<'CYPHER'
MATCH (c:Case)-[:ABOUT]->(a:Agency)
MATCH (p:Path {case:c.id})
RETURN c.id AS case_id, c.title AS title, a.name AS agency, count(p) AS paths
CYPHER
# boeing-rtx-dod | United States v. Boeing × RTX | Department of Defense | 2
# spacex-nasa    | United States v. SpaceX        | National Aeronautics and Space Administration | 8
```

**Twelve named verdicts on one path** (every row carries the model and prompt hash):

```bash
relate query -d store/court.rl --mode table <<'CYPHER'
MATCH (j:Juror)-[s:SCORED]->(p:Path {id:'boeing-rtx-dod-p2'})
RETURN j.name AS juror, s.p AS p, s.model AS model, s.prompt_hash AS prompt_hash
ORDER BY p DESC
CYPHER
# The Watchdog 0.543 … The Contrarian 0.2705
```

**The Boeing × RTX paths and the relationships each one stands on:**

```bash
relate query -d store/court.rl --mode table <<'CYPHER'
MATCH (p:Path {case:'boeing-rtx-dod'})
RETURN p.id AS path, p.award_before_role AS award_before_role, p.rel_ids AS rel_ids
ORDER BY path
CYPHER
# p1: e-rtx-issued, e-rtx-awarded, e-collins-rtx, e-rockwell-collins, e-ortberg-rockwell, e-ortberg-ceo, e-boeing-awarded, e-boeing-issued
# p2: e-rtx-issued, e-rtx-awarded, e-ortberg-rtx, e-ortberg-ceo, e-boeing-awarded, e-boeing-issued
```

**The verdict, by hand** (save the query above as `verdict.cypher`):

```bash
R="relate query -d store/court.rl --mode table"
$R --param case='boeing-rtx-dod' --param struck='[]'                < verdict.cypher   # conflict 10 of 12
$R --param case='boeing-rtx-dod' --param struck='["e-ortberg-rtx"]' < verdict.cypher   # conflict 2  (NOT GUILTY)
$R --param case='boeing-rtx-dod' --param struck='["e-rtx-issued"]'  < verdict.cypher   # conflict 0
$R --param case='spacex-nasa'    --param struck='["e-shotwell-spx"]' < verdict.cypher  # conflict 12 (unmoved)
```

## What this is NOT

- **Not a legal finding.** "Guilty" means twelve persona instances of a small model scored the
  paths in the record; it is a structured, auditable second opinion, not a determination of fact.
- **A small model is a noisy juror — and that is the point.** On the qwen bench the same Boeing path scores 0.54 from
  The Watchdog and 0.27 from The Contrarian. Noisy-OR amplifies: eight paths each below the bar
  jointly convict (SpaceX 12–0). The rule was fixed before scores were seen.
- **Scores depend on the prompt.** Every edge stores `prompt_hash`; the shipped d3-edge run is prompt
  `d3-v2` (qwen bench: `path-v1`). Change the prompt and verdicts can move; the prompt id is part of the cache key.
- **Not twelve different models.** One 0.59B model wearing twelve persona prompts (`JURY=qwen` runs the old bench).
  It is also format-sensitive (see the disclosure above).
- **Not a truth engine.** Jurors score *the record as stored* — USAspending awards, Wikidata
  claims — each with a source URL. Wikidata lags the world.
- **Not a chatbot and not agent memory.** One verdict query you can run by hand; no conclusion
  is stored that the query can't reproduce.

## What was built during the contest window

Everything here was built inside the Relate by Neo4j Hackathon window (started after Nov 11,
2026):

- **Dec 2 — Who Benefits foundation:** Wikidata + USAspending pipeline, loader, CLI, 13 Cypher
  queries, and `store/who-benefits.rl`.
- **Dec 11 — scale-up:** `tools/fetch_v3.py`/`load_v3.py` → `store/federal.rl` (15k nodes), the WASM explorer
  (`web/explorer.*`, `tools/export_wasm.py`), the measured SQLite comparison (`tools/sqlite_compare.py`).
- **Dec 9–10 — the courtroom:** `web/court.html`, `tools/court.py`, the twelve jurors, the path
  court, the cached scored run (120 d3-edge `SCORED` edges, prompt `d3-v2`; plus the qwen bench), `web/case.json`.

## Demo video

**▶ https://youtu.be/4b592lxQD50** — 1:42: the full federal graph in the browser → Find conflict loops (178) → strike Akerson's board seat, the loop
breaks → Relate vs SQLite (29×) → SpaceX × NASA: model alone 0–12, model reading the graph's paths GUILTY 12–0 →
Objection on a Shotwell exhibit → NOT GUILTY 3–9. Narration is a local Piper TTS voice (en_US-ryan, MIT).

## Try it

Clone and run (everything is static files over a local web server):

```bash
make setup && make court && python3 -m http.server -d web 8000   # -> /explorer.html and /court.html
```


## Repository layout

```
tools/court.py            the court backend: build | jury | verdict | hinge | export | verify
web/court.html            the courtroom UI (Objection! / hinge / verdict band, no backend)
web/case.json             every number the UI shows, exported from the store
web/sample-case.json      the two hand-authored cases (charge, exhibits, sources)
store/court.rl            the shipped courtroom: 46 nodes, 293 relationships, ~130 KB
store/who-benefits.rl     the foundation store: 915 nodes, 1,613 relationships, 90 KB
data/jury-scores.json     the committed jury cache (model|juror|case|path -> [p, prompt_hash])  (qwen bench)
data/jury-scores-d3.json  the committed d3-edge cache (model|prompt|persona|path -> {p, prompt_hash})
tools/jury_d3.py          scores paths with d3-edge (run via `make jury-d3`, d3 venv)
queries/*.cypher          base-store questions (who benefits, conflicts, interlocks)
tools/fetch_wikidata.py   Wikidata + USAspending -> data/*.json
docs/                     slides (deck/), agent transcripts, data and SQLite notes, screenshots
```

### Troubleshooting

| Symptom | Fix |
|---|---|
| `unsupported snapshot version` opening `store/court.rl` | Your Relate CLI is older than the store's format; update: `curl -sSfL https://relatedb.ai/install.sh \| bash` (v1.6.0). |
| `make jury-d3` is slow | ~1 min per path on CPU (12 personas batched); results cache per item, so it resumes. |
| UI source chip shows `(fallback)` | `web/case.json` is missing — run `make court`. |
| `relate: command not found` | Add `~/.local/bin` to `PATH`. |
| `git status` shows `store/court.rl` modified after queries | Opening the bundle appends WAL bytes; `git checkout -- store/court.rl` restores it. |

## Honest scope

- **Two cases, hand-authored by us.** The charge and exhibits are an editorial act with a source
  URL on every exhibit. The court does not discover cases; it tries them.
- **The verdict bands are a documented choice.** ≥9 convicts, 6–8 hangs, ≤5 acquits; a juror
  finds a conflict above 0.5. Move the rule and the verdicts move.
- **Coverage** inherits the base store's: 15 seed organisations, FY2025 awards, Wikidata as
  edited by the community.

---
Built for the [Relate by Neo4j Hackathon](https://relate.devpost.com/).

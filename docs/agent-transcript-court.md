# Agent transcript: reading the court verdict over Relate's read-only MCP server

Reproduce (deterministic; no model involved — the agent is a script):

```sh
python3 tools/court_agent.py > docs/agent-transcript-court.md
```

The script spawns `relate serve --database store/court.rl --read-only --mcp stdio` and speaks newline-delimited JSON-RPC to it. The server opens the store read-only (every write fails), so the agent can only *read* the verdict. Label and relationship names in the Cypher below are derived from the `get_schema` result, not hard-coded. The verdict query is the same noisy-OR Cypher as `VERDICT` in `tools/court.py` (a juror votes *conflict* if noisy-OR p > 0.5; ≥9 of 12 = GUILTY).

## 1. Handshake

`initialize` → server `{"name": "relate-mcp", "version": "1.6.0"}`, protocol `2025-03-26`

`tools/list` → `read_cypher` (read-only), `get_schema` (read-only)

## 2. Discover the schema

`tools/call get_schema` → node labels / relationship types:

```
(Agency) props=['key', 'name', 'provenance']
(Case) props=['alone_state', 'amount', 'headline', 'id', 'ord', 'title']
   -[:ABOUT]-> ['Agency']
(Contract) props=['amount', 'award_id', 'award_year', 'fiscal_year', 'key', 'name', 'provenance']
   -[:AWARDED_TO]-> ['Org']  [evidence: has source_url]
   -[:ISSUED_BY]-> ['Agency']  [evidence: has source_url]
(Juror) props=['id', 'name', 'persona']
   -[:SCORED]-> ['Path']
   -[:SCORED_ALONE]-> ['Case']
(Mission) props=['key', 'name', 'provenance']
   -[:OPERATED_BY]-> ['Org']  [evidence: has source_url]
(Org) props=['key', 'name', 'provenance', 'qid']
   -[:SUBSIDIARY_OF]-> ['Org']  [evidence: has source_url]
(Path) props=['award_before_role', 'case', 'hops', 'id', 'key', 'rel_ids', 'text']
(Person) props=['key', 'name', 'provenance', 'qid']
   -[:ADMINISTRATOR_OF]-> ['Agency']  [evidence: has source_url]
   -[:BOARD_MEMBER_OF]-> ['Org']  [evidence: has source_url]
   -[:CEO_OF]-> ['Org']  [evidence: has source_url]
   -[:COMMANDED]-> ['Mission']  [evidence: has source_url]
   -[:EMPLOYEE_OF]-> ['Org']  [evidence: has source_url]
```

Reading of the schema (structural rules: *evidence* relationships carry `source_url`; the self-loop among evidence relationships is the ownership chain; a node with `headline` pointing at a non-evidence edge is the case, etc.):

```json
{
 "org": "Org",
 "subsidiary": "SUBSIDIARY_OF",
 "case": "Case",
 "about": "ABOUT",
 "agency": "Agency",
 "mission": "Mission",
 "operated_by": "OPERATED_BY",
 "contract": "Contract",
 "issued_by": "ISSUED_BY",
 "awarded_to": "AWARDED_TO",
 "person": "Person",
 "administrator": "ADMINISTRATOR_OF",
 "commanded": "COMMANDED",
 "roles": "BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF",
 "juror": "Juror",
 "scored": "SCORED",
 "path": "Path"
}
```

## 3. List cases

#### Cases
`tools/call read_cypher` — parameters: `{}`
```cypher
MATCH (k:Case) RETURN k.id AS id, k.title AS title, k.headline AS headline ORDER BY k.ord
```
Result (2 rows):
```json
[
 {
  "id": "boeing-rtx-dod",
  "title": "United States v. Boeing × RTX",
  "headline": "The Pentagon paid Boeing $1.64B and RTX $596M — through one shared boardroom. Conflict of interest?"
 },
 {
  "id": "spacex-nasa",
  "title": "United States v. SpaceX",
  "headline": "NASA paid SpaceX $3.69 billion. Conflict of interest?"
 }
]
```

## Case `boeing-rtx-dod` — United States v. Boeing × RTX

> The Pentagon paid Boeing $1.64B and RTX $596M — through one shared boardroom. Conflict of interest?

#### Conflict paths (traversal)
`tools/call read_cypher` — parameters: `{"case": "boeing-rtx-dod"}`
```cypher
CALL { MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels }
WITH rels
RETURN DISTINCT reduce(key = '', r IN rels | key + r.id + '|') AS key,
       [r IN rels | {id: r.id, type: type(r), src: startNode(r).name, dst: endNode(r).name, source_url: r.source_url, text: r.text}] AS hops
ORDER BY key
```
Result (2 rows):
```json
[
 {
  "key": "e-rtx-issued|e-rtx-awarded|e-collins-rtx|e-rockwell-collins|e-ortberg-rockwell|e-ortberg-ceo|e-boeing-awarded|e-boeing-issued|",
  "hops": [
   {
    "id": "e-rtx-issued",
    "type": "ISSUED_BY",
    "src": "award FA812426FB003 ($494,190,439)",
    "dst": "Department of Defense"
   },
   {
    "id": "e-rtx-awarded",
    "type": "AWARDED_TO",
    "src": "award FA812426FB003 ($494,190,439)",
    "dst": "RTX"
   },
   {
    "id": "e-collins-rtx",
    "type": "SUBSIDIARY_OF",
    "src": "Collins Aerospace",
    "dst": "RTX"
   },
   {
    "id": "e-rockwell-collins",
    "type": "SUBSIDIARY_OF",
    "src": "Rockwell Collins",
    "dst": "Collins Aerospace"
   },
   {
    "id": "e-ortberg-rockwell",
    "type": "EMPLOYEE_OF",
    "src": "Kelly Ortberg",
    "dst": "Rockwell Collins"
   },
   {
    "id": "e-ortberg-ceo",
    "type": "CEO_OF",
    "src": "Kelly Ortberg",
    "dst": "Boeing"
   },
   {
    "id": "e-boeing-awarded",
    "type": "AWARDED_TO",
    "src": "award W58RGZ23F0347 ($62,080,616)",
    "dst": "Boeing"
   },
   {
    "id": "e-boeing-issued",
    "type": "ISSUED_BY",
    "src": "award W58RGZ23F0347 ($62,080,616)",
    "dst": "Department of Defense"
   }
  ]
 },
 {
  "key": "e-rtx-issued|e-rtx-awarded|e-ortberg-rtx|e-ortberg-ceo|e-boeing-awarded|e-boeing-issued|",
  "hops": [
   {
    "id": "e-rtx-issued",
    "type": "ISSUED_BY",
    "src": "award FA812426FB003 ($494,190,439)",
    "dst": "Department of Defense"
   },
   {
    "id": "e-rtx-awarded",
    "type": "AWARDED_TO",
    "src": "award FA812426FB003 ($494,190,439)",
    "dst": "RTX"
   },
   {
    "id": "e-ortberg-rtx",
    "type": "BOARD_MEMBER_OF",
    "src": "Kelly Ortberg",
    "dst": "RTX"
   },
   {
    "id": "e-ortberg-ceo",
    "type": "CEO_OF",
    "src": "Kelly Ortberg",
    "dst": "Boeing"
   },
   {
    "id": "e-boeing-awarded",
    "type": "AWARDED_TO",
    "src": "award W58RGZ23F0347 ($62,080,616)",
    "dst": "Boeing"
   },
   {
    "id": "e-boeing-issued",
    "type": "ISSUED_BY",
    "src": "award W58RGZ23F0347 ($62,080,616)",
    "dst": "Department of Defense"
   }
  ]
 }
]
```

#### Evidence relationships in this case
`tools/call read_cypher` — parameters: `{"case": "boeing-rtx-dod"}`
```cypher
MATCH ()-[r]->() WHERE r.case = $case AND r.id IS NOT NULL RETURN r.id AS id, type(r) AS type, r.source_url AS source_url, r.text AS text ORDER BY r.exhibit, r.id
```
Result (9 rows):
```json
[
 {
  "id": "e-rtx-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_FA812426FB003_9700_FA812418D0001_9700"
 },
 {
  "id": "e-rtx-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_FA812426FB003_9700_FA812418D0001_9700"
 },
 {
  "id": "e-boeing-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_W58RGZ23F0347_9700_W58RGZ21D0077_9700"
 },
 {
  "id": "e-boeing-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_W58RGZ23F0347_9700_W58RGZ21D0077_9700"
 },
 {
  "id": "e-ortberg-ceo",
  "type": "CEO_OF",
  "source_url": "https://www.wikidata.org/wiki/Q109767256"
 },
 {
  "id": "e-ortberg-rtx",
  "type": "BOARD_MEMBER_OF",
  "source_url": "https://www.wikidata.org/wiki/Q109767256"
 },
 {
  "id": "e-ortberg-rockwell",
  "type": "EMPLOYEE_OF",
  "source_url": "https://www.wikidata.org/wiki/Q109767256"
 },
 {
  "id": "e-rockwell-collins",
  "type": "SUBSIDIARY_OF",
  "source_url": "https://en.wikipedia.org/wiki/Rockwell_Collins"
 },
 {
  "id": "e-collins-rtx",
  "type": "SUBSIDIARY_OF",
  "source_url": "https://www.wikidata.org/wiki/Q89368734"
 }
]
```

#### Verdict with nothing struck
#### Verdict (struck = [])
`tools/call read_cypher` — parameters: `{"case": "boeing-rtx-dod", "struck": [], "bar": 0.5}`
```cypher
CALL { MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels }
WITH rels WHERE none(r IN rels WHERE r.id IN $struck)
WITH collect(DISTINCT reduce(key = '', r IN rels | key + r.id + '|')) AS alive
MATCH (j:Juror)
OPTIONAL MATCH (j)-[s:SCORED]->(pp:Path) WHERE pp.case = $case AND pp.key IN alive
WITH alive, j, count(pp) AS n, 1 - reduce(q = 1.0, x IN collect(s.p) | q * (1 - x)) AS pj
WITH size(alive) AS surviving, collect({j: j.id, p: pj, n: n}) AS votes
WITH surviving, votes, size([v IN votes WHERE v.p > $bar]) AS conflict
RETURN surviving, votes, conflict, size(votes) - conflict AS clear,
       CASE WHEN conflict >= 9 THEN 'GUILTY' WHEN conflict >= 6 THEN 'HUNG' ELSE 'NOT GUILTY' END AS verdict
```
Result (1 rows):
```json
[
 {
  "surviving": 2,
  "votes": [
   [
    "skeptic",
    0.781
   ],
   [
    "regulator",
    0.922
   ],
   [
    "engineer",
    0.806
   ],
   [
    "journalist",
    0.839
   ],
   [
    "defense",
    0.722
   ],
   [
    "ethicist",
    0.779
   ],
   [
    "auditor",
    0.623
   ],
   [
    "economist",
    0.837
   ],
   [
    "contrarian",
    0.601
   ],
   [
    "watchdog",
    0.893
   ],
   [
    "judge",
    0.786
   ],
   [
    "rookie",
    0.757
   ]
  ],
  "conflict": 12,
  "clear": 0,
  "verdict": "GUILTY"
 }
]
```

**GUILTY 12-0** over 2 surviving conflict paths.

#### Strike each evidence relationship singly

Same verdict Cypher as above, one `read_cypher` call per relationship id in `$struck`:

| struck | surviving paths | conflict-clear | verdict |
|---|---|---|---|
| `e-rtx-issued` | 0 | 0-12 | NOT GUILTY |
| `e-rtx-awarded` | 0 | 0-12 | NOT GUILTY |
| `e-boeing-issued` | 0 | 0-12 | NOT GUILTY |
| `e-boeing-awarded` | 0 | 0-12 | NOT GUILTY |
| `e-ortberg-ceo` | 0 | 0-12 | NOT GUILTY |
| `e-ortberg-rtx` | 1 | 7-5 | HUNG |
| `e-ortberg-rockwell` | 1 | 10-2 | GUILTY |
| `e-rockwell-collins` | 1 | 10-2 | GUILTY |
| `e-collins-rtx` | 1 | 10-2 | GUILTY |

#### Cross-examination

1. The agent traversed 2 conflict path(s) for this case; each is a chain of cited relationships. Under the full record the jury votes **GUILTY 12-0**.
2. Example path, read hop by hop: Award FA812426FB003 (FY2026 id) was issued by the Department of Defense (Department of the Air Force). ([e-rtx-issued](https://www.usaspending.gov/award/CONT_AWD_FA812426FB003_9700_FA812418D0001_9700)) → Award FA812426FB003 obligates $494,190,439 to RTX Corporation. ([e-rtx-awarded](https://www.usaspending.gov/award/CONT_AWD_FA812426FB003_9700_FA812418D0001_9700)) → Collins Aerospace is a subsidiary of RTX Corporation. ([e-collins-rtx](https://www.wikidata.org/wiki/Q89368734)) → Rockwell Collins was merged into Collins Aerospace after its 2018 acquisition by United Technologies. ([e-rockwell-collins](https://en.wikipedia.org/wiki/Rockwell_Collins)) → Kelly Ortberg is recorded as an employee of Rockwell Collins (he ran it until its 2018 acquisition). ([e-ortberg-rockwell](https://www.wikidata.org/wiki/Q109767256)) → Kelly Ortberg is Chief Executive Officer of Boeing (since August 2024, per Boeing's announcement). ([e-ortberg-ceo](https://www.wikidata.org/wiki/Q109767256)) → Award W58RGZ23F0347 obligates $62,080,616 to The Boeing Company. ([e-boeing-awarded](https://www.usaspending.gov/award/CONT_AWD_W58RGZ23F0347_9700_W58RGZ21D0077_9700)) → Award W58RGZ23F0347 (FY2023 id) was issued by the Department of Defense (Department of the Army). ([e-boeing-issued](https://www.usaspending.gov/award/CONT_AWD_W58RGZ23F0347_9700_W58RGZ21D0077_9700)).
3. **Hinge:** striking the single relationship `e-ortberg-rtx` — "Kelly Ortberg is recorded as a member of RTX's board (Wikidata; the record carries no dates and may be stale)." ([e-ortberg-rtx](https://www.wikidata.org/wiki/Q109767256)) — moves the verdict from GUILTY 12-0 to **HUNG 7-5**.
4. Why: `e-ortberg-rtx` lies on 1 of the 2 paths; removing it leaves 1 surviving paths. The paths it carries: 
   - e-rtx-issued; e-rtx-awarded; e-ortberg-rtx; e-ortberg-ceo; e-boeing-awarded; e-boeing-issued — sources: https://www.usaspending.gov/award/CONT_AWD_FA812426FB003_9700_FA812418D0001_9700, https://www.usaspending.gov/award/CONT_AWD_W58RGZ23F0347_9700_W58RGZ21D0077_9700, https://www.wikidata.org/wiki/Q109767256
   (Striking any of `e-rtx-issued`, `e-rtx-awarded`, `e-boeing-issued`, `e-boeing-awarded`, `e-ortberg-ceo` leaves zero paths — those are links every path shares, so the claim collapses trivially; they are not the hinge.)
5. Cross-examination question to the claimant: is the source for `e-ortberg-rtx` (<https://www.wikidata.org/wiki/Q109767256>) reliable? If it fails, the verdict falls; striking it flips the verdict while other paths remain alive, so the jury is split on this one fact.

## Case `spacex-nasa` — United States v. SpaceX

> NASA paid SpaceX $3.69 billion. Conflict of interest?

#### Conflict paths (traversal)
`tools/call read_cypher` — parameters: `{"case": "spacex-nasa"}`
```cypher
CALL { MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels }
WITH rels
RETURN DISTINCT reduce(key = '', r IN rels | key + r.id + '|') AS key,
       [r IN rels | {id: r.id, type: type(r), src: startNode(r).name, dst: endNode(r).name, source_url: r.source_url, text: r.text}] AS hops
ORDER BY key
```
Result (8 rows):
```json
[
 {
  "key": "e-c1-issued|e-c1-awarded|e-insp4-spacex|e-isaacman-insp4|e-isaacman-admin|",
  "hops": [
   {
    "id": "e-c1-issued",
    "type": "ISSUED_BY",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c1-awarded",
    "type": "AWARDED_TO",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "SpaceX"
   },
   {
    "id": "e-insp4-spacex",
    "type": "OPERATED_BY",
    "src": "Inspiration4 (2021)",
    "dst": "SpaceX"
   },
   {
    "id": "e-isaacman-insp4",
    "type": "COMMANDED",
    "src": "Jared Isaacman",
    "dst": "Inspiration4 (2021)"
   },
   {
    "id": "e-isaacman-admin",
    "type": "ADMINISTRATOR_OF",
    "src": "Jared Isaacman",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c1-issued|e-c1-awarded|e-polaris-spacex|e-isaacman-polaris|e-isaacman-admin|",
  "hops": [
   {
    "id": "e-c1-issued",
    "type": "ISSUED_BY",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c1-awarded",
    "type": "AWARDED_TO",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "SpaceX"
   },
   {
    "id": "e-polaris-spacex",
    "type": "OPERATED_BY",
    "src": "Polaris Dawn (2024)",
    "dst": "SpaceX"
   },
   {
    "id": "e-isaacman-polaris",
    "type": "COMMANDED",
    "src": "Jared Isaacman",
    "dst": "Polaris Dawn (2024)"
   },
   {
    "id": "e-isaacman-admin",
    "type": "ADMINISTRATOR_OF",
    "src": "Jared Isaacman",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c1-issued|e-c1-awarded|e-shotwell-spx|e-shotwell-aero|e-ae1-awarded|e-ae1-issued|",
  "hops": [
   {
    "id": "e-c1-issued",
    "type": "ISSUED_BY",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c1-awarded",
    "type": "AWARDED_TO",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-spx",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-aero",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae1-awarded",
    "type": "AWARDED_TO",
    "src": "award 80LARC23F0058 ($313,392)",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae1-issued",
    "type": "ISSUED_BY",
    "src": "award 80LARC23F0058 ($313,392)",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c1-issued|e-c1-awarded|e-shotwell-spx|e-shotwell-aero|e-ae2-awarded|e-ae2-issued|",
  "hops": [
   {
    "id": "e-c1-issued",
    "type": "ISSUED_BY",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c1-awarded",
    "type": "AWARDED_TO",
    "src": "award NNK17MA01T ($3,549,243,793)",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-spx",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-aero",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80LARC26F7002 ($83,366)",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae2-issued",
    "type": "ISSUED_BY",
    "src": "award 80LARC26F7002 ($83,366)",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c2-issued|e-c2-awarded|e-insp4-spacex|e-isaacman-insp4|e-isaacman-admin|",
  "hops": [
   {
    "id": "e-c2-issued",
    "type": "ISSUED_BY",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "SpaceX"
   },
   {
    "id": "e-insp4-spacex",
    "type": "OPERATED_BY",
    "src": "Inspiration4 (2021)",
    "dst": "SpaceX"
   },
   {
    "id": "e-isaacman-insp4",
    "type": "COMMANDED",
    "src": "Jared Isaacman",
    "dst": "Inspiration4 (2021)"
   },
   {
    "id": "e-isaacman-admin",
    "type": "ADMINISTRATOR_OF",
    "src": "Jared Isaacman",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c2-issued|e-c2-awarded|e-polaris-spacex|e-isaacman-polaris|e-isaacman-admin|",
  "hops": [
   {
    "id": "e-c2-issued",
    "type": "ISSUED_BY",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "SpaceX"
   },
   {
    "id": "e-polaris-spacex",
    "type": "OPERATED_BY",
    "src": "Polaris Dawn (2024)",
    "dst": "SpaceX"
   },
   {
    "id": "e-isaacman-polaris",
    "type": "COMMANDED",
    "src": "Jared Isaacman",
    "dst": "Polaris Dawn (2024)"
   },
   {
    "id": "e-isaacman-admin",
    "type": "ADMINISTRATOR_OF",
    "src": "Jared Isaacman",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c2-issued|e-c2-awarded|e-shotwell-spx|e-shotwell-aero|e-ae1-awarded|e-ae1-issued|",
  "hops": [
   {
    "id": "e-c2-issued",
    "type": "ISSUED_BY",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-spx",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-aero",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae1-awarded",
    "type": "AWARDED_TO",
    "src": "award 80LARC23F0058 ($313,392)",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae1-issued",
    "type": "ISSUED_BY",
    "src": "award 80LARC23F0058 ($313,392)",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 },
 {
  "key": "e-c2-issued|e-c2-awarded|e-shotwell-spx|e-shotwell-aero|e-ae2-awarded|e-ae2-issued|",
  "hops": [
   {
    "id": "e-c2-issued",
    "type": "ISSUED_BY",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "National Aeronautics and Space Administration"
   },
   {
    "id": "e-c2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80KSC020C0012 ($139,924,073)",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-spx",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "SpaceX"
   },
   {
    "id": "e-shotwell-aero",
    "type": "EMPLOYEE_OF",
    "src": "Gwynne Shotwell",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae2-awarded",
    "type": "AWARDED_TO",
    "src": "award 80LARC26F7002 ($83,366)",
    "dst": "The Aerospace Corporation"
   },
   {
    "id": "e-ae2-issued",
    "type": "ISSUED_BY",
    "src": "award 80LARC26F7002 ($83,366)",
    "dst": "National Aeronautics and Space Administration"
   }
  ]
 }
]
```

#### Evidence relationships in this case
`tools/call read_cypher` — parameters: `{"case": "spacex-nasa"}`
```cypher
MATCH ()-[r]->() WHERE r.case = $case AND r.id IS NOT NULL RETURN r.id AS id, type(r) AS type, r.source_url AS source_url, r.text AS text ORDER BY r.exhibit, r.id
```
Result (18 rows):
```json
[
 {
  "id": "e-c1-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000"
 },
 {
  "id": "e-c1-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000"
 },
 {
  "id": "e-c2-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_80KSC020C0012_8000_-NONE-_-NONE-"
 },
 {
  "id": "e-c2-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/award/CONT_AWD_80KSC020C0012_8000_-NONE-_-NONE-"
 },
 {
  "id": "e-ae1-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/keyword_search/80LARC23F0058"
 },
 {
  "id": "e-ae1-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/keyword_search/80LARC23F0058"
 },
 {
  "id": "e-ae2-issued",
  "type": "ISSUED_BY",
  "source_url": "https://www.usaspending.gov/keyword_search/80LARC26F7002"
 },
 {
  "id": "e-ae2-awarded",
  "type": "AWARDED_TO",
  "source_url": "https://www.usaspending.gov/keyword_search/80LARC26F7002"
 },
 {
  "id": "e-musk-ceo",
  "type": "CEO_OF",
  "source_url": "https://www.wikidata.org/wiki/Q317521"
 },
 {
  "id": "e-alphabet-owns",
  "type": "SUBSIDIARY_OF",
  "source_url": "https://www.wikidata.org/wiki/Q193701"
 },
 {
  "id": "e-swarm-sub",
  "type": "SUBSIDIARY_OF",
  "source_url": "https://www.wikidata.org/wiki/Q103484515"
 },
 {
  "id": "e-shotwell-spx",
  "type": "EMPLOYEE_OF",
  "source_url": "https://www.wikidata.org/wiki/Q1557944"
 },
 {
  "id": "e-shotwell-aero",
  "type": "EMPLOYEE_OF",
  "source_url": "https://www.wikidata.org/wiki/Q1557944"
 },
 {
  "id": "e-isaacman-admin",
  "type": "ADMINISTRATOR_OF",
  "source_url": "https://www.nasa.gov/people/jared-isaacman/"
 },
 {
  "id": "e-isaacman-insp4",
  "type": "COMMANDED",
  "source_url": "https://en.wikipedia.org/wiki/Inspiration4"
 },
 {
  "id": "e-isaacman-polaris",
  "type": "COMMANDED",
  "source_url": "https://en.wikipedia.org/wiki/Polaris_Dawn"
 },
 {
  "id": "e-insp4-spacex",
  "type": "OPERATED_BY",
  "source_url": "https://en.wikipedia.org/wiki/Inspiration4"
 },
 {
  "id": "e-polaris-spacex",
  "type": "OPERATED_BY",
  "source_url": "https://en.wikipedia.org/wiki/Polaris_Dawn"
 }
]
```

#### Verdict with nothing struck
#### Verdict (struck = [])
`tools/call read_cypher` — parameters: `{"case": "spacex-nasa", "struck": [], "bar": 0.5}`
```cypher
CALL { MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:ADMINISTRATOR_OF]->(ag) WHERE true  RETURN k.id AS case, relationships(p) AS rels UNION ALL MATCH (k:Case)-[:ABOUT]->(ag:Agency) WHERE k.id = $case MATCH p = (ag)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)-[:SUBSIDIARY_OF*0..3]-(g)<-[:OPERATED_BY]-(:Mission)<-[:COMMANDED]-(per:Person)-[:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(g2:Org)-[:SUBSIDIARY_OF*0..3]-(o2:Org)<-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(ag) WHERE true AND c2.amount < c.amount AND o2 <> o RETURN k.id AS case, relationships(p) AS rels }
WITH rels WHERE none(r IN rels WHERE r.id IN $struck)
WITH collect(DISTINCT reduce(key = '', r IN rels | key + r.id + '|')) AS alive
MATCH (j:Juror)
OPTIONAL MATCH (j)-[s:SCORED]->(pp:Path) WHERE pp.case = $case AND pp.key IN alive
WITH alive, j, count(pp) AS n, 1 - reduce(q = 1.0, x IN collect(s.p) | q * (1 - x)) AS pj
WITH size(alive) AS surviving, collect({j: j.id, p: pj, n: n}) AS votes
WITH surviving, votes, size([v IN votes WHERE v.p > $bar]) AS conflict
RETURN surviving, votes, conflict, size(votes) - conflict AS clear,
       CASE WHEN conflict >= 9 THEN 'GUILTY' WHEN conflict >= 6 THEN 'HUNG' ELSE 'NOT GUILTY' END AS verdict
```
Result (1 rows):
```json
[
 {
  "surviving": 8,
  "votes": [
   [
    "skeptic",
    0.998
   ],
   [
    "regulator",
    1.0
   ],
   [
    "engineer",
    0.997
   ],
   [
    "journalist",
    0.999
   ],
   [
    "defense",
    0.991
   ],
   [
    "ethicist",
    0.997
   ],
   [
    "auditor",
    0.991
   ],
   [
    "economist",
    1.0
   ],
   [
    "contrarian",
    0.983
   ],
   [
    "watchdog",
    1.0
   ],
   [
    "judge",
    0.999
   ],
   [
    "rookie",
    0.994
   ]
  ],
  "conflict": 12,
  "clear": 0,
  "verdict": "GUILTY"
 }
]
```

**GUILTY 12-0** over 8 surviving conflict paths.

#### Strike each evidence relationship singly

Same verdict Cypher as above, one `read_cypher` call per relationship id in `$struck`:

| struck | surviving paths | conflict-clear | verdict |
|---|---|---|---|
| `e-c1-issued` | 4 | 12-0 | GUILTY |
| `e-c1-awarded` | 4 | 12-0 | GUILTY |
| `e-c2-issued` | 4 | 12-0 | GUILTY |
| `e-c2-awarded` | 4 | 12-0 | GUILTY |
| `e-ae1-issued` | 6 | 12-0 | GUILTY |
| `e-ae1-awarded` | 6 | 12-0 | GUILTY |
| `e-ae2-issued` | 6 | 12-0 | GUILTY |
| `e-ae2-awarded` | 6 | 12-0 | GUILTY |
| `e-musk-ceo` | 8 | 12-0 | GUILTY |
| `e-alphabet-owns` | 8 | 12-0 | GUILTY |
| `e-swarm-sub` | 8 | 12-0 | GUILTY |
| `e-shotwell-spx` | 4 | 12-0 | GUILTY |
| `e-shotwell-aero` | 4 | 12-0 | GUILTY |
| `e-isaacman-admin` | 4 | 12-0 | GUILTY |
| `e-isaacman-insp4` | 6 | 12-0 | GUILTY |
| `e-isaacman-polaris` | 6 | 12-0 | GUILTY |
| `e-insp4-spacex` | 6 | 12-0 | GUILTY |
| `e-polaris-spacex` | 6 | 12-0 | GUILTY |

#### Cross-examination

1. The agent traversed 8 conflict path(s) for this case; each is a chain of cited relationships. Under the full record the jury votes **GUILTY 12-0**.
2. Example path, read hop by hop: Award NNK17MA01T (FY2017 id) was issued by NASA. ([e-c1-issued](https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000)) → Award NNK17MA01T obligates $3,549,243,793 to Space Exploration Technologies Corp. — the largest NASA award in the store. ([e-c1-awarded](https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000)) → Inspiration4 flew on a Falcon 9 and Crew Dragon operated by SpaceX. ([e-insp4-spacex](https://en.wikipedia.org/wiki/Inspiration4)) → Jared Isaacman commanded Inspiration4 (September 2021), a crewed mission he funded. ([e-isaacman-insp4](https://en.wikipedia.org/wiki/Inspiration4)) → Jared Isaacman has been NASA Administrator since December 18, 2025 (Senate-confirmed December 17). ([e-isaacman-admin](https://www.nasa.gov/people/jared-isaacman/)).
3. **No hinge:** striking any one of 18 relationships (`e-c1-issued`, `e-c1-awarded`, `e-c2-issued`, `e-c2-awarded`, `e-ae1-issued`, `e-ae1-awarded`, `e-ae2-issued`, `e-ae2-awarded`, `e-musk-ceo`, `e-alphabet-owns`, `e-swarm-sub`, `e-shotwell-spx`, `e-shotwell-aero`, `e-isaacman-admin`, `e-isaacman-insp4`, `e-isaacman-polaris`, `e-insp4-spacex`, `e-polaris-spacex`) individually leaves the verdict at GUILTY 12-0, because independent paths remain (minimum surviving paths after one strike: 4 of 8).
4. Evidence for that claim, per relationship: `e-c1-issued` (4 paths left, 12-0, [source](https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000)); `e-c1-awarded` (4 paths left, 12-0, [source](https://www.usaspending.gov/award/CONT_AWD_NNK17MA01T_8000_NNK14MA74C_8000)); `e-c2-issued` (4 paths left, 12-0, [source](https://www.usaspending.gov/award/CONT_AWD_80KSC020C0012_8000_-NONE-_-NONE-)); `e-c2-awarded` (4 paths left, 12-0, [source](https://www.usaspending.gov/award/CONT_AWD_80KSC020C0012_8000_-NONE-_-NONE-)); `e-ae1-issued` (6 paths left, 12-0, [source](https://www.usaspending.gov/keyword_search/80LARC23F0058)); `e-ae1-awarded` (6 paths left, 12-0, [source](https://www.usaspending.gov/keyword_search/80LARC23F0058)); `e-ae2-issued` (6 paths left, 12-0, [source](https://www.usaspending.gov/keyword_search/80LARC26F7002)); `e-ae2-awarded` (6 paths left, 12-0, [source](https://www.usaspending.gov/keyword_search/80LARC26F7002)); `e-musk-ceo` (8 paths left, 12-0, [source](https://www.wikidata.org/wiki/Q317521)); `e-alphabet-owns` (8 paths left, 12-0, [source](https://www.wikidata.org/wiki/Q193701)); `e-swarm-sub` (8 paths left, 12-0, [source](https://www.wikidata.org/wiki/Q103484515)); `e-shotwell-spx` (4 paths left, 12-0, [source](https://www.wikidata.org/wiki/Q1557944)); `e-shotwell-aero` (4 paths left, 12-0, [source](https://www.wikidata.org/wiki/Q1557944)); `e-isaacman-admin` (4 paths left, 12-0, [source](https://www.nasa.gov/people/jared-isaacman/)); `e-isaacman-insp4` (6 paths left, 12-0, [source](https://en.wikipedia.org/wiki/Inspiration4)); `e-isaacman-polaris` (6 paths left, 12-0, [source](https://en.wikipedia.org/wiki/Polaris_Dawn)); `e-insp4-spacex` (6 paths left, 12-0, [source](https://en.wikipedia.org/wiki/Inspiration4)); `e-polaris-spacex` (6 paths left, 12-0, [source](https://en.wikipedia.org/wiki/Polaris_Dawn)).
5. The verdict does not depend on trusting any one source document.

## Read-only check

write attempt `CREATE (:Probe {x:1})` via `read_cypher` → rejected: `Only MATCH queries are allowed for read-query`

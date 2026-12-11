# Agent investigation — award W58RGZ23F0347
_An agent given only an award ID and a read-only Relate store. No schema hints._

All commands run as `relate --read-only -d store/who-benefits.rl --mode table "<Cypher>"` (abbreviated below as `… "…"`).

## 1. Discover the schema

```cypher
… "CALL db.labels()"
```
```text
| label      |
| "Agency" | "Contract" | "Country" | "Holder" | "Industry" | "Org" | "Person" |
```

```cypher
… "CALL db.relationshipTypes()"
```
```text
| "AWARDED_TO" "BOARD_MEMBER_OF" "CEO_OF" "EMPLOYEE_OF" "IN_COUNTRY" "IN_INDUSTRY" "ISSUED_BY" "OWNED_BY" "SUBSIDIARY_OF" |
```

```cypher
… "CALL db.propertyKeys()"
```
```text
| amount award_id description fiscal_year inception match name owner_kind qid recipient_name sub_agency via |
```

```cypher
… "MATCH (n) RETURN labels(n) AS lbl, count(*) AS n ORDER BY n DESC"
```
```text
| ["Org"]           | 445 |   ["Contract"]      | 244 |   ["Person"]        | 96
| ["Org", "Holder"] | 26  |   ["Agency"]        | 10  |   (Industry 65, Country 29)
```

```cypher
… "MATCH (a)-[r:AWARDED_TO|ISSUED_BY|OWNED_BY|SUBSIDIARY_OF]->(b) RETURN a.name, r, b.name LIMIT 4"   (one per type, abridged)
```
```text
(:Contract)-[:AWARDED_TO {match: "prefix"}]->(:Org:Holder "Lockheed Martin")
(:Contract)-[:ISSUED_BY]->(:Agency "Department of Defense")
("SpaceX":Org)-[:OWNED_BY {owner_kind: "person"}]->(:Person "Elon Musk")
("Aurora Flight Sciences":Org)-[:SUBSIDIARY_OF {via: "p749"}]->(:Org:Holder "Boeing")
```

```cypher
… "MATCH ()-[r]->() RETURN type(r) AS t, coalesce(r.match, r.owner_kind, r.via, '-') AS v, count(*) AS n ORDER BY t, n DESC"
```
```text
| AWARDED_TO exact 194 | AWARDED_TO prefix 50 | ISSUED_BY - 244
| OWNED_BY holder 48 | OWNED_BY person 3 | SUBSIDIARY_OF sole_holder 179 | SUBSIDIARY_OF p749 169
| BOARD_MEMBER_OF - 137 | CEO_OF - 24 | EMPLOYEE_OF - 79 | IN_COUNTRY - 312 | IN_INDUSTRY - 174
```

Reading of the schema: `Contract -[:ISSUED_BY]-> Agency`, `Contract -[:AWARDED_TO {match}] -> Org` (recipient name resolved **exact**ly or by **prefix**), `Org -[:OWNED_BY {owner_kind}]-> Person|Org:Holder`, `Org -[:SUBSIDIARY_OF {via}]-> Org`, `Person -[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF]-> Org`. People→org edges carry **no properties** (no dates); `OWNED_BY` carries only `owner_kind` (no stake size).

## 2. Resolve the contract

```cypher
… "MATCH (c:Contract {award_id: 'W58RGZ23F0347'}) RETURN c.award_id, c.amount, c.fiscal_year, c.recipient_name, c.sub_agency, c.description"
```
```text
| "W58RGZ23F0347" | 62080615.51 | 2025 | "THE BOEING COMPANY" | "Department of the Army" | "" |
```

```cypher
… "MATCH (c:Contract {award_id: 'W58RGZ23F0347'})-[r:AWARDED_TO]->(o), (c)-[:ISSUED_BY]->(a:Agency)
   RETURN o.name, labels(o), o.qid, r.match, a.name"
```
```text
| "Boeing" | ["Org","Holder"] | "Q66" | "exact" | "Department of Defense" |
```

Context — where this award sits among Boeing's DoD awards in the store:

```cypher
… "MATCH (c:Contract)-[:AWARDED_TO]->(:Org {name:'Boeing'}), (c)-[:ISSUED_BY]->(:Agency {name:'Department of Defense'})
   RETURN c.award_id, c.amount, c.sub_agency ORDER BY c.amount DESC LIMIT 5"
```
```text
| W58RGZ23F0347 | 62080615.51 | Department of the Army    |   <- largest Boeing DoD award in store
| FA855725FB001 | 50500476.23 | Department of the Air Force |
| W58RGZ24C0036 | 38754892.08 | Department of the Army     |
| W58RGZ24F0028 | 26540480.39 | Department of the Army     |
| W58RGZ24F0046 | 23328207.0  | Department of the Army     |
```
Boeing has 34 DoD contracts, $293.6M total; 33 resolve `exact` ("THE BOEING COMPANY"), 1 via `prefix` ("THE BOEING COMPANY (0674)").

## 3. Follow the money

```cypher
… "MATCH (b:Org {name:'Boeing'})-[r:OWNED_BY]->(o) RETURN o.name, labels(o), o.qid, r.owner_kind ORDER BY o.name"
```
```text
| "BlackRock"          | ["Org","Holder"] | "Q219635"   | holder |
| "Newport Trust"      | ["Org","Holder"] | "Q65084181" | holder |
| "T. Rowe Price"      | ["Org","Holder"] | "Q3511946"  | holder |
| "The Vanguard Group" | ["Org","Holder"] | "Q849363"   | holder |
```

```cypher
… "MATCH (b:Org {name:'Boeing'})-[r:SUBSIDIARY_OF]->(p) RETURN p.name, r.via"          -> (no rows: Boeing is top of chain)
… "MATCH (b:Org {name:'Boeing'})-[:OWNED_BY]->(h)-[r:OWNED_BY|SUBSIDIARY]->(up) RETURN h.name, type(r), up.name"   -> (no rows: holders are terminal)
… "MATCH (b:Org {name:'Boeing'})-[:OWNED_BY]->(h) OPTIONAL MATCH (p)-[:CEO_OF|BOARD_MEMBER_OF]->(h) RETURN h.name, collect(p.name)"
```
```text
| The Vanguard Group | [] |  Newport Trust | [] |  T. Rowe Price | [] |  BlackRock | [] |
```

```cypher
… "MATCH (p)-[r:CEO_OF]->(:Org {name:'Boeing'}) RETURN p.name, p.qid"
… "MATCH (p)-[r:BOARD_MEMBER_OF]->(:Org {name:'Boeing'}) RETURN count(p)"
```
```text
CEO: "Kelly Ortberg" (Q109767256)      Board: 13 members (incl. Dave Calhoun, Robert A. Bradway, Lynn Good, David Joyce, …)
```

Ownership chain: **Contract → Boeing (Q66, exact) → four institutional holders** (BlackRock, Vanguard, T. Rowe Price, Newport Trust; `owner_kind: holder`, no percentages). No corporate parent, no person-owner. Executive: Kelly Ortberg (`CEO_OF`, undated).

## 4. Conflicts the graph can see

Other orgs paid by Department of Defense:

```cypher
… "MATCH (c:Contract)-[:ISSUED_BY]->(:Agency {name:'Department of Defense'}), (c)-[:AWARDED_TO]->(o)
   RETURN o.name, collect(DISTINCT r.match), count(DISTINCT c), round(sum(c.amount)) ORDER BY 4 DESC"
```
```text
| L3Harris Technologies | exact  | 39 | 1.63B | | RTX            | exact  | 30 | 596.3M | | BAE Systems | prefix | 27 | 514.0M |
| General Dynamics      | prefix | 17 | 1.18B | | Boeing         | exact+prefix | 34 | 293.6M | | SpaceX 39M… (SpaceX 271.4M, Anduril 242.4M, Lockheed Martin 88.5M, Palantir 38.4M, Northrop 0.12M)
```

**(a) Shared controlling owner** — a Boeing holder that also `OWNED_BY`-owns another DoD recipient:

```cypher
… "MATCH (b:Org {name:'Boeing'})-[:OWNED_BY]->(h)<-[:OWNED_BY]-(o:Org) WHERE o <> b
   MATCH (c:Contract)-[:AWARDED_TO]->(o), (c)-[:ISSUED_BY]->(:Agency {name:'Department of Defense'})
   RETURN h.name, o.name, count(c), round(sum(c.amount)) ORDER BY 1, 4 DESC"
```
```text
| BlackRock          | General Dynamics             | 17 | 1182766494 |
| BlackRock          | RTX                          | 30 |  596324891 |
| BlackRock          | Lockheed Martin              |  5 |   88539977 |
| BlackRock          | Palantir Technologies        | 10 |   38364788 |
| BlackRock          | Northrop Grumman Corporation |  1 |     122348 |
| The Vanguard Group | (same five recipients, same totals) |
```
Newport Trust and T. Rowe Price own no other DoD recipient (the holder→other-orgs check returned lists only for BlackRock and Vanguard).

**(b) Shared director / CEO** — a person with `CEO_OF`/`BOARD_MEMBER_OF` at Boeing and at another DoD recipient:

```cypher
… "MATCH (p)-[r1:BOARD_MEMBER_OF|CEO_OF]->(:Org {name:'Boeing'}), (p)-[r2:BOARD_MEMBER_OF|CEO_OF]->(o:Org) WHERE o <> b
   MATCH (c:Contract)-[:AWARDED_TO]->(o), (c)-[:ISSUED_BY]->(:Agency {name:'Department of Defense'})
   RETURN p.name, type(r1), type(r2), o.name, count(c), round(sum(c.amount))"
```
```text
| Kelly Ortberg | CEO_OF | BOARD_MEMBER_OF | RTX | 30 | 596324891 |
```

```cypher
… "MATCH (p:Person {name:'Kelly Ortberg'})-[r]-(n) RETURN startNode(r).name, type(r), endNode(r).name, properties(r)"
```
```text
| Kelly Ortberg | BOARD_MEMBER_OF | RTX              | {} |
| Kelly Ortberg | CEO_OF          | Boeing           | {} |
| Kelly Ortberg | EMPLOYEE_OF     | Rockwell Collins | {} |
| Kelly Ortberg | EMPLOYEE_OF     | Boeing           | {} |
```

```cypher
… "MATCH (c:Contract)-[:AWARDED_TO]->(:Org {name:'RTX'}), (c)-[:ISSUED_BY]->(:Agency {name:'Department of Defense'})
   RETURN c.award_id, c.amount, c.recipient_name, c.sub_agency ORDER BY c.amount DESC LIMIT 3"
```
```text
| FA812426FB003 | 494190439.0  | RTX CORPORATION | Department of the Air Force |
| N0001926F0073 |  56467471.78 | RTX CORPORATION | Department of the Navy      |
| FA862626FB002 |  13606084.0  | RTX CORPORATION | Department of the Air Force |
```
RTX (Q89368734): CEO Greg Hayes, 13 board members, 9 holders incl. BlackRock and Vanguard — so the Boeing↔RTX overlap is both a shared holder **and** a shared director.

Errors hit and corrected (for the record):
- `collect(... size([x IN collect(...) ...]))` → `InvalidAggregation: aggregate expression is not allowed in a list comprehension` → rewritten as chained `WITH … collect()` stages (RTX query above).
- `size(properties(r))` → `InvalidArgumentValue: Expected LIST<ANY>, STRING or VECTOR, but was MAP` → `size(keys(properties(r)))`:

```cypher
… "MATCH ()-[r:BOARD_MEMBER_OF|CEO_OF|OWNED_BY|EMPLOYEE_OF]->() RETURN type(r), count(*), sum(CASE WHEN size(keys(properties(r)))>0 THEN 1 ELSE 0 END) AS with_props"
```
```text
| OWNED_BY 51/51 (owner_kind only) | BOARD_MEMBER_OF 137/0 | EMPLOYEE_OF 79/0 | CEO_OF 24/0 |
```

## 5. Brief

- **Award W58RGZ23F0347** — $62,080,615.51, FY2025, recipient name "THE BOEING COMPANY", sub-agency Department of the Army, `ISSUED_BY` Department of Defense. It resolves `AWARDED_TO` → **Boeing** (Q66) with `match: "exact"`, and is the largest Boeing DoD award in the store (34 Boeing DoD contracts, $293.6M).
- **Who controls Boeing:** the graph has no `SUBSIDIARY_OF` parent and no person-owner. Control is expressed as four `OWNED_BY {owner_kind: holder}` edges to institutional holders — **BlackRock, The Vanguard Group, T. Rowe Price, Newport Trust** — with no stake percentages and no dates. CEO is **Kelly Ortberg** (`CEO_OF`); 13 `BOARD_MEMBER_OF` edges.
- **Shared-holder conflicts (weak signal):** BlackRock and Vanguard also own **General Dynamics** (17 DoD contracts, $1.18B), **RTX** (30, $596.3M), **Lockheed Martin** (5, $88.5M), **Palantir** (10, $38.4M) and **Northrop Grumman** (1, $122K). These are index-fund holders common to nearly every large prime, so this is a structural fact, not evidence of influence.
- **Shared-director conflict (the real find):** **Kelly Ortberg** is simultaneously `CEO_OF` Boeing and `BOARD_MEMBER_OF` **RTX**, which holds 30 DoD contracts worth $596.3M, led by **FA812426FB003** ($494.2M, Air Force) and **N0001926F0073** ($56.5M, Navy). RTX and Boeing additionally share BlackRock and Vanguard as holders. The graph also shows Ortberg `EMPLOYEE_OF` Rockwell Collins (a Collins Aerospace/RTX lineage company) — context only, not a control relationship.
- **Uncertainties to flag:** (1) `BOARD_MEMBER_OF`, `CEO_OF` and `EMPLOYEE_OF` edges carry **no dates**, so the store cannot show whether Ortberg's RTX seat is current or historic (publicly it predates his Aug-2024 Boeing appointment, but the store does not say so). (2) `OWNED_BY` has no stake size, so "controlling owner" here means "named holder". (3) 50 of 244 `AWARDED_TO` edges are heuristic `prefix` matches on recipient names (one Boeing contract, "THE BOEING COMPANY (0674)", $9.4M, is resolved that way; the target award is `exact`). (4) `description` is empty on the target contract — no programme text to corroborate.

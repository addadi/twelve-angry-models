# Relate vs SQLite on the conflict-loop workload

Measured, not marketed. Reproduce: `.venv/bin/python tools/sqlite_compare.py` (add `--store`, `--json`, or `--synthetic`).
Store: `store/who-benefits.rl` (915 nodes, 1613 edges), exported to in-memory SQLite.

**SQL design:** one `node(id, kind, name)` table plus one typed `edge(id, type, src, dst, title, start, end)` table, indexed on (type, src) and (type, dst). A table per edge type would need a `UNION ALL` of every role table in the loop and a SQL edit for each new relationship type; the single typed table makes SQL as flexible as it can be, at the cost of losing per-type constraints. This is the best case for SQL here.

## Loop: interlock (side by side)

Cypher (9 lines):
```cypher
// Conflict loop: an agency awards contract c1 to org X and contract c2 to org Y,
// and one person holds a role at (an owner of) X and at (an owner of) Y.
// Ownership ladders are 0..3 SUBSIDIARY_OF hops on each side.
MATCH loop = (a:Agency)<-[:ISSUED_BY]-(c1:Contract)-[:AWARDED_TO]->(x:Org)
      -[:SUBSIDIARY_OF]->{0,3}(x2:Org)
      <-[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]-(p:Person)
      -[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]->(o:Org)
      -[:SUBSIDIARY_OF]->{0,3}(y:Org)
      <-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(a)
WHERE c1 <> c2 AND x <> y
RETURN a.name AS agency, p.name AS person, x.name AS x, y.name AS y,
       [r IN relationships(loop) | id(r)] AS path_ids;
```

SQLite (31 code lines):
```sql
-- Same loop as loops-interlock.cypher, over the sqlite_compare.py export
-- (node(id, kind, name), edge(id, type, src, dst, start, end)).
-- `ladder` = every SUBSIDIARY_OF walk of 0..3 hops; the instr() test is the
-- cycle guard (an edge may appear once per walk).
-- CROSS JOIN pins the join order: SQLite planned a per x edge cross product without it.
WITH RECURSIVE ladder(src, dst, hops, path) AS (
  SELECT id, id, 0, ',' FROM node WHERE kind = 'Org'
  UNION ALL
  SELECT l.src, e.dst, l.hops + 1, l.path || e.id || ','
  FROM ladder l
  JOIN edge e ON e.src = l.dst AND e.type = 'SUBSIDIARY_OF'
  WHERE l.hops < 3 AND instr(l.path, ',' || e.id || ',') = 0
)
SELECT ag.name AS agency, per.name AS person, ox.name AS x, oy.name AS y,
       iss1.id || ',' || aw1.id || l1.path || r1.id || ',' || r2.id || l2.path
         || aw2.id || ',' || iss2.id AS path_ids
FROM edge iss1
CROSS JOIN node ag   ON ag.id = iss1.dst AND ag.kind = 'Agency'
CROSS JOIN edge aw1  ON aw1.src = iss1.src AND aw1.type = 'AWARDED_TO'
CROSS JOIN node ox   ON ox.id = aw1.dst
CROSS JOIN ladder l1 ON l1.src = ox.id
CROSS JOIN edge r1   ON r1.dst = l1.dst
              AND r1.type IN ('CEO_OF','BOARD_MEMBER_OF','EMPLOYEE_OF','FOUNDED')
CROSS JOIN node per  ON per.id = r1.src AND per.kind = 'Person'
CROSS JOIN edge r2   ON r2.src = per.id AND r2.id <> r1.id
              AND r2.type IN ('CEO_OF','BOARD_MEMBER_OF','EMPLOYEE_OF','FOUNDED')
CROSS JOIN ladder l2 ON l2.src = r2.dst
CROSS JOIN node oy   ON oy.id = l2.dst
CROSS JOIN edge aw2  ON aw2.dst = oy.id AND aw2.type = 'AWARDED_TO' AND aw2.src <> aw1.src
CROSS JOIN edge iss2 ON iss2.src = aw2.src AND iss2.type = 'ISSUED_BY' AND iss2.dst = ag.id
WHERE iss1.type = 'ISSUED_BY' AND ox.id <> oy.id
  -- Cypher's relationship-uniqueness: the two ladders may not share an edge
  AND (l1.hops = 0 OR l2.hops = 0 OR NOT EXISTS (
    SELECT 1 FROM edge s
    WHERE s.type = 'SUBSIDIARY_OF'
      AND instr(l1.path, ',' || s.id || ',') > 0
      AND instr(l2.path, ',' || s.id || ',') > 0));

```

## Results

Both engines return **identical loop sets** (compared as multisets of ordered edge-id paths), including after both edits below.

| Workload | Relate rows | SQLite rows | Cypher lines/chars | SQL lines/chars | SQL joins / CTEs | Relate ms (median of 5) | SQLite ms (median of 5) |
|---|---|---|---|---|---|---|---|
| interlock | 5714 (4 people) | 5714 | 9 / 482 | 31 / 1589 | 12 / 1 | 89 | 160 |
| strike (3 most-used edges struck) | 1634 | 1634 | 10 / 542 | 36 / 1948 | 12 / 2 | 72 | 164 |
| revolving-door | 0 | 0 | 7 / 443 | 13 / 717 | 6 / 0 | 0.09 | 0.00 |

Counts exclude comment lines. Timings include result materialisation into Python dicts, one machine, warm.

Revolving-door returns 0 rows on this store because it has no `HELD_POSITION` data. Its logic (date-overlap flag, open-ended nulls) was checked only on a tiny synthetic fixture (`--synthetic`: 2 rows, 1 overlapping, identical in both). On that fixture SQLite is faster (0.01 ms vs 0.14 ms). It is not yet validated on the federal store.

### Change cost
| Change | Cypher | SQL |
|---|---|---|
| 4th hop (`{0,3}`→`{0,4}`) | 2 lines (the bound appears twice) | 1 line (`hops < 3`→`4`) |
| New role type | 2 lines, +22 chars | 2 lines, +26 chars |

Honest reading: the edit cost is **equal**. Because the SQL uses one typed edge table and one shared `ladder` CTE, adding a role type or a hop is a trivial edit there too. On this store the 4th hop adds no rows. The difference is in what you must write the first time, not in these edits.

## Honest notes

**Where SQL is fine:** simple joins (revolving-door is 13 lines and runs as fast or faster); one shared recursive CTE handles the ownership ladder; with the right indexes it is correct and the same result set. SQLite is also faster on the small synthetic fixtures. Relate was faster on the two heavy queries here (about 1.8x and 2.3x), at this scale only; we did not test larger graphs and do not claim the gap persists.

**Where SQL is painful:**
- ~3.4x more lines and ~3.3x more characters for interlock; the loop is a 12-join chain you must keep aligned by hand.
- Path tracking is manual: edge ids are concatenated into a string (`path`) and cycle guards use `instr()`. Cypher gives `relationships(loop)` for free.
- Cypher's relationship-uniqueness has to be re-implemented: two ladders must not share an edge (the `NOT EXISTS ... instr` clause). Missing it gives different results.
- Strike has to be threaded into the recursion and into six fixed edges separately; Cypher is one `none(r IN relationships(loop) WHERE id(r) IN $struck)`.
- The planner needed help: without `CROSS JOIN` pinning the join order, SQLite chose a plan that did not finish in 5 minutes. With it, 160 ms. That is a tuning cost, not a Cypher advantage per se, but a real one.

**Embedded / no server / WASM / MCP:** Both are embedded and serverless; SQLite does not lose here and is far more mature and ubiquitous. Relate's claim is narrower: the same in-process, single-file model while speaking a graph query language, with a WASM build and an MCP server so an agent can query the graph directly. SQLite also has WASM builds; we did not benchmark either WASM build.

**Caveats:** one dataset, one machine, one SQL formulation (others may be faster); the Relate store is a single process-local file read read-only; the loop definition is ours.

## At federal scale (store/federal.rl, 15,377 nodes / 30,755 relationships)

Same scripts, `tools/sqlite_compare.py --store store/federal.rl` (raw log: `docs/sqlite-compare-federal.log`):

| Query | Rows (identical in both) | Relate (median of 5) | SQLite, tuned (median of 5) | Ratio |
|---|---|---|---|---|
| Interlock loops | 39,098 | 0.86 s | 25.1 s | 29× |
| Strike (3 facts removed) | 26,810 | 0.84 s | 24.1 s | 29× |
| Revolving door | 948 | 6 ms | 408 ms | 69× |

The gap grows with the graph (it was ~2× on the 915-node store). Cost of change (4th hop, new role
type) stays about equal in both languages.

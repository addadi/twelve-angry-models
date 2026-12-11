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

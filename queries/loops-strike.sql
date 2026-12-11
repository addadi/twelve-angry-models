-- Same loop as loops-strike.cypher. :struck is a JSON array of edge ids; a struck
-- edge is excluded wherever it could be used (ladder recursion + 6 fixed edges).
-- CROSS JOIN pins the join order: SQLite planned a per x edge cross product without it.
WITH RECURSIVE struck(id) AS (SELECT value FROM json_each(:struck)),
ladder(src, dst, hops, path) AS (
  SELECT id, id, 0, ',' FROM node WHERE kind = 'Org'
  UNION ALL
  SELECT l.src, e.dst, l.hops + 1, l.path || e.id || ','
  FROM ladder l
  JOIN edge e ON e.src = l.dst AND e.type = 'SUBSIDIARY_OF'
  WHERE l.hops < 3 AND instr(l.path, ',' || e.id || ',') = 0
    AND e.id NOT IN (SELECT id FROM struck)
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
  AND iss1.id NOT IN (SELECT id FROM struck) AND aw1.id NOT IN (SELECT id FROM struck)
  AND r1.id NOT IN (SELECT id FROM struck)   AND r2.id NOT IN (SELECT id FROM struck)
  AND aw2.id NOT IN (SELECT id FROM struck)  AND iss2.id NOT IN (SELECT id FROM struck)
  AND (l1.hops = 0 OR l2.hops = 0 OR NOT EXISTS (
    SELECT 1 FROM edge s
    WHERE s.type = 'SUBSIDIARY_OF'
      AND instr(l1.path, ',' || s.id || ',') > 0
      AND instr(l2.path, ',' || s.id || ',') > 0));

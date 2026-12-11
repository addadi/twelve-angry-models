-- Same as loops-revolving-door.cypher. Dates are ISO strings (NULL = open-ended).
SELECT per.name AS person, ag.name AS agency, o.name AS org, h.title AS title,
       ((h.start IS NULL OR r.end IS NULL OR h.start <= r.end)
        AND (r.start IS NULL OR h.end IS NULL OR r.start <= h.end)) AS overlap,
       h.id || ',' || i.id || ',' || w.id || ',' || r.id AS path_ids
FROM edge h
JOIN node per ON per.id = h.src AND per.kind = 'Person'
JOIN node ag  ON ag.id = h.dst  AND ag.kind = 'Agency'
JOIN edge i   ON i.dst = ag.id AND i.type = 'ISSUED_BY'
JOIN edge w   ON w.src = i.src AND w.type = 'AWARDED_TO'
JOIN node o   ON o.id = w.dst
JOIN edge r   ON r.src = per.id AND r.dst = o.id
             AND r.type IN ('CEO_OF','BOARD_MEMBER_OF','EMPLOYEE_OF','FOUNDED')
WHERE h.type = 'HELD_POSITION';

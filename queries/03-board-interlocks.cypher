// Board interlocks: people who sit on the board of two different organisations.
// With $a and $b set, asks whether those two share a director.
MATCH (p:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(x:Org), (p)-[:BOARD_MEMBER_OF|CEO_OF]->(y:Org)
WHERE id(x) < id(y)
  AND ($a IS NULL OR x.name = $a) AND ($b IS NULL OR y.name = $b OR $a IS NULL)
RETURN p.name AS person, x.name AS on_board_of, y.name AS also_on_board_of
ORDER BY person LIMIT 50;

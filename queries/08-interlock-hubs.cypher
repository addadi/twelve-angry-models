// Who connects the most organisations through board seats?
MATCH (p:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(o:Org)
WITH p, collect(DISTINCT o.name) AS orgs, count(DISTINCT o) AS seats WHERE seats >= 2
RETURN p.name AS person, seats, orgs ORDER BY seats DESC LIMIT 20;

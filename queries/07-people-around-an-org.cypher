// The people around an organisation and where else they sit.
MATCH (p:Person)-[r:BOARD_MEMBER_OF|CEO_OF|EMPLOYEE_OF]->(o:Org {name: $org})
OPTIONAL MATCH (p)-[r2:BOARD_MEMBER_OF|CEO_OF]->(other:Org) WHERE other <> o
RETURN p.name AS person, type(r) AS role_here, collect(DISTINCT other.name) AS other_boards
ORDER BY size(other_boards) DESC;

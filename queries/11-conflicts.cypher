// Pairs of recipients of the SAME agency that share a controlling owner or a director.
MATCH (a:Agency)<-[:ISSUED_BY]-(:Contract)-[:AWARDED_TO]->(x:Org), (a)<-[:ISSUED_BY]-(:Contract)-[:AWARDED_TO]->(y:Org)
WHERE id(x) < id(y)
OPTIONAL MATCH (x)-[:SUBSIDIARY_OF*0..6]->(shared:Org)<-[:SUBSIDIARY_OF*0..6]-(y)
OPTIONAL MATCH (p:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(x), (p)-[:BOARD_MEMBER_OF|CEO_OF]->(y)
WITH a.name AS agency, x.name AS x, y.name AS y, collect(DISTINCT shared.name) AS shared_owner, collect(DISTINCT p.name) AS shared_director
WHERE size(shared_owner) > 0 OR size(shared_director) > 0
RETURN agency, x, y, shared_owner, shared_director ORDER BY agency, x;

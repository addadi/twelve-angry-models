// Concentration: per agency, how much FY2025 money went to recipients that share a
// controlling owner or a director with ANOTHER recipient of the same agency?
MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)
WITH a, sum(c.amount) AS total_usd, collect(DISTINCT o) AS recipients
UNWIND recipients AS x
OPTIONAL MATCH (y) WHERE y IN recipients AND id(y) <> id(x)
OPTIONAL MATCH (x)-[:SUBSIDIARY_OF*0..6]->(shared:Org)<-[:SUBSIDIARY_OF*0..6]-(y)
OPTIONAL MATCH (p2:Person)-[:BOARD_MEMBER_OF|CEO_OF]->(x), (p2)-[:BOARD_MEMBER_OF|CEO_OF]->(y)
WITH a, total_usd, x, (count(DISTINCT shared) + count(DISTINCT p2)) > 0 AS linked
WITH a, total_usd, [z IN collect(DISTINCT CASE WHEN linked THEN x END) WHERE z IS NOT NULL] AS linked
OPTIONAL MATCH (a)<-[:ISSUED_BY]-(c2:Contract)-[:AWARDED_TO]->(l) WHERE l IN linked
WITH a, total_usd, size(linked) AS linked_recipients, sum(c2.amount) AS linked_usd
RETURN a.name AS agency, total_usd, linked_recipients, coalesce(linked_usd, 0) AS linked_usd,
       round(100.0 * coalesce(linked_usd, 0) / total_usd) AS pct_linked
ORDER BY total_usd DESC LIMIT 15;

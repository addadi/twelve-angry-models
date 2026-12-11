// One line per ultimate parent: how many recipients and how much FY2025 money sits under it?
MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org)
MATCH p = (o)-[:SUBSIDIARY_OF]->{0,8}(top)
WHERE NOT (top)-[:SUBSIDIARY_OF]->()
WITH top, o, sum(c.amount) AS usd, count(c) AS awards, collect(DISTINCT a.name) AS agencies
RETURN top.name AS ultimate_parent, count(DISTINCT o) AS recipients, sum(usd) AS total_usd,
       sum(awards) AS awards, size(agencies) AS agencies, agencies[0..3] AS sample_agencies
ORDER BY total_usd DESC LIMIT 20;

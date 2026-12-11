// Agency footprint of one organisation: who paid it, how much, how many awards.
MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org {name: $org})
RETURN a.name AS agency, count(c) AS awards, sum(c.amount) AS usd,
       collect(c.sub_agency)[0..3] AS via_sub_agencies
ORDER BY usd DESC;

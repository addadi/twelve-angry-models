// Downward corporate tree from one parent (3 hops), with what the US paid each one.
// Quantified-path bounds must be literal integers in Relate; edit {1,3} to go deeper.
MATCH p = (parent:Org {name: $org})<-[:SUBSIDIARY_OF]-{1,3}(sub:Org)
OPTIONAL MATCH (c:Contract)-[:AWARDED_TO]->(sub)
RETURN sub.name AS owned, length(p) AS hops_down, count(c) AS fy25_awards, sum(c.amount) AS fy25_usd
ORDER BY hops_down, fy25_usd DESC LIMIT 60;

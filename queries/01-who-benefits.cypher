// Who benefits? Follow a contract's recipient up the corporate chain to the
// ultimate parent (no further SUBSIDIARY_OF).
// Cypher 25 quantified path; stakes (OWNED_BY) are shown separately (02b).
//   relate query -d store/who-benefits.rl --param org="Palantir Technologies" --mode table < queries/01-who-benefits.cypher
MATCH (a:Agency)<-[:ISSUED_BY]-(c:Contract)-[:AWARDED_TO]->(o:Org {name: $org})
MATCH p = (o)-[:SUBSIDIARY_OF]->{0,8}(top)
WHERE NOT (top)-[:SUBSIDIARY_OF]->()
RETURN c.award_id AS award, c.amount AS usd, a.name AS agency,
       [n IN nodes(p) | n.name] AS chain, top.name AS ultimate_parent
ORDER BY usd DESC LIMIT 25;

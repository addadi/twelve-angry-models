// The demo finding: a London landmark, two hops below a US private-equity firm.
MATCH p = (landmark:Org {name: "London Eye"})-[:SUBSIDIARY_OF]->{1,4}(top)
WHERE NOT (top)-[:SUBSIDIARY_OF]->()
RETURN [n IN nodes(p) | n.name] AS chain;

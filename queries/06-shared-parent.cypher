// Do two organisations share a controlling owner? Shortest path between them
// through corporate-structure edges in either direction (up to a common parent, down).
// Only controlling edges count: two stocks both held by Vanguard is not a conflict.
MATCH (a:Org {name: $a}), (b:Org {name: $b})
MATCH p = shortestPath((a)-[:SUBSIDIARY_OF*..12]-(b))
RETURN [n IN nodes(p) | n.name] AS path_between_them, length(p) AS hops;

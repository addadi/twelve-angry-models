// Conflict loop: an agency awards contract c1 to org X and contract c2 to org Y,
// and one person holds a role at (an owner of) X and at (an owner of) Y.
// Ownership ladders are 0..3 SUBSIDIARY_OF hops on each side.
MATCH loop = (a:Agency)<-[:ISSUED_BY]-(c1:Contract)-[:AWARDED_TO]->(x:Org)
      -[:SUBSIDIARY_OF]->{0,3}(x2:Org)
      <-[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]-(p:Person)
      -[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]->(o:Org)
      -[:SUBSIDIARY_OF]->{0,3}(y:Org)
      <-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(a)
WHERE c1 <> c2 AND x <> y
RETURN a.name AS agency, p.name AS person, x.name AS x, y.name AS y,
       [r IN relationships(loop) | id(r)] AS path_ids;

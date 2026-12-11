// Same loop as loops-interlock, with $struck (list of relationship ids) removed:
// any path that uses a struck relationship is dropped.
MATCH loop = (a:Agency)<-[:ISSUED_BY]-(c1:Contract)-[:AWARDED_TO]->(x:Org)
      -[:SUBSIDIARY_OF]->{0,3}(x2:Org)
      <-[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]-(p:Person)
      -[:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]->(o:Org)
      -[:SUBSIDIARY_OF]->{0,3}(y:Org)
      <-[:AWARDED_TO]-(c2:Contract)-[:ISSUED_BY]->(a)
WHERE c1 <> c2 AND x <> y
  AND none(r IN relationships(loop) WHERE id(r) IN $struck)
RETURN a.name AS agency, p.name AS person, x.name AS x, y.name AS y,
       [r IN relationships(loop) | id(r)] AS path_ids;

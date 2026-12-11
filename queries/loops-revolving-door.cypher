// A person who held a position at an agency also holds a role at an org that
// agency awarded a contract to. `overlap` = tenure and role dates intersect
// (a missing start/end is treated as open-ended).
MATCH (per:Person)-[h:HELD_POSITION]->(a:Agency),
      (a)<-[i:ISSUED_BY]-(c:Contract)-[w:AWARDED_TO]->(o:Org),
      (per)-[r:CEO_OF|BOARD_MEMBER_OF|EMPLOYEE_OF|FOUNDED]->(o)
RETURN per.name AS person, a.name AS agency, o.name AS org, h.title AS title,
       (h.start IS NULL OR r.end IS NULL OR h.start <= r.end)
       AND (r.start IS NULL OR h.end IS NULL OR r.start <= h.end) AS overlap,
       [id(h), id(i), id(w), id(r)] AS path_ids;

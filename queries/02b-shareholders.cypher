// Who *holds* the recipient, as opposed to who controls it? Wikidata P127 also
// records listed shareholders (labelled :Holder) and founders with stakes (:Person).
MATCH (o:Org {name: $org})-[e:OWNED_BY]->(holder)
RETURN e.owner_kind AS kind, holder.name AS holder ORDER BY kind;

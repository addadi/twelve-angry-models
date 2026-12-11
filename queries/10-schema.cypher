// What the graph models (also what an agent should read first).
CALL db.labels() YIELD label RETURN collect(label) AS labels;

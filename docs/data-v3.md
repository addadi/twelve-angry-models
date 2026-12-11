# Federal-money graph (v3) — `store/federal.rl`

Pipeline: `tools/fetch_v3.py {usaspending|resolve|entities|officials}` → `data/v3/*.json` (raw responses cached in `data/v3/raw/`) → `tools/load_v3.py --rebuild` → `store/federal.rl`.

## Sources
- USAspending API: top 1,000 contract recipients (types A–D), 2023-10-01..2025-09-30 (FY24+FY25); up to 5 largest awards per recipient per agency. Award start dates can predate FY24 (award *period overlaps*, not first obligation).
- Wikidata: WDQS (label/alias resolution, 3-hop P749/P127 chains), the REST `wbgetentities` API (CEO P169, board P3320, chair P488, founder P112, P108, P39 with P580/P582), QLever (US-jurisdiction positions → holders).

## Counts (store)
15,377 nodes, 27,219 relationships. Agency 56, Org 999, Person 2,366, Contract 11,956 (each with ISSUED_BY + AWARDED_TO).
SUBSIDIARY_OF 173, CEO_OF 150, BOARD_MEMBER_OF 485, EMPLOYEE_OF 167, FOUNDED 98, HELD_POSITION 2,234 (1,766 officials).

## Match rates
Recipients→Wikidata: 290/1,000 resolved (205 exact label/alias, 85 prefix roll-up to a listed parent), 186 distinct QIDs, ~47% of recipient dollars. 51 ambiguous (dropped), 659 unmatched (kept as `uei:` orgs without people/parent edges).
The earlier SPARQL per-org-facts approach hit HTTP 500s (8 batches dropped); it was replaced by the REST API, so no batches are dropped in the final data.

## Loop queries (`queries/loops-*.cypher`)
- Interlock: 49,470 paths, 38 people, 18 agencies. Paths multiply by contract pairs, so path count is not a count of distinct conflicts. Top by combined $: Brad Smith (Amazon Web Services / Humana via DoD), Sikorsky/Lockheed (Taiclet, Sikorsky, Jeh Johnson) ≈ $46.7B.
- Revolving door: 948 rows / 32 people / 11 orgs; 330 rows / 23 people with overlapping tenure and role dates. Top: Dunford, Stewart, Augustine ↔ Lockheed Martin (DoD); Giambastiani, Richardson ↔ Boeing; Steven Chu ↔ Stanford (DOE).

## Limitations
- Only 29% of recipients resolve; many large primes (Boeing subsidiaries, RTX, Northrop etc.) are partly missed or rolled up by name prefix.
- Dollar sums join every matching contract, so figures per row repeat across title/term rows and are not deduplicated; amounts are award totals, not FY24–25 obligations.
- Wikidata roles are sparse, undated or historical; P108 employer statements for 1,300 people/org pairs point at orgs not in the graph and were skipped.
- Roles at an org that merely overlap in time with an agency term are an indicator, not evidence of impropriety.
- Position→agency mapping is regex-based (`POSITION_AGENCY`) and may mis-assign or miss positions.

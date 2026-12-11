# Who Benefits? — fetch, load, bundle, verify, serve.
# First result in under two minutes:  make quickstart
SHELL := /bin/bash
PY   := .venv/bin/python
STORE_DIR := store/who-benefits
STORE_RL  := store/who-benefits.rl

.PHONY: verify-federal federal serve jury-d3 rebuild-court court court-verify quickstart setup fetch load bundle verify demo mcp view clean all

setup: ## install the relate CLI + python deps into .venv
	@test -d .venv || python3 -m venv .venv
	$(PY) -m pip install -q "relate-db==1.6.0" pyyaml jsonschema
	@command -v relate >/dev/null || (echo "install relate: curl -sSfL https://relatedb.ai/install.sh | bash" && exit 1)
	@relate --version

fetch: ## pull Wikidata + USAspending into data/*.json (rate-limited; ~15 min)
	$(PY) tools/fetch_wikidata.py

load: ## build the directory store from data/*.json (idempotent)
	$(PY) tools/load.py --store $(STORE_DIR) --rebuild

bundle: load ## export the directory store to the single-file .rl bundle judges open
	@rm -f $(STORE_RL)
	relate clone $(STORE_DIR) $(STORE_RL)
	@relate info -d $(STORE_RL)

verify: setup ## assert the shipped store matches the README's numbers and the demo finding
	$(PY) tools/verify.py --store $(STORE_RL)

quickstart: verify ## clone-to-wow: verify the bundle then run the headline query
	@relate query --read-only -d $(STORE_RL) --param org="Palantir Technologies" --mode table < queries/01-who-benefits.cypher
	@relate query --read-only -d $(STORE_RL) --mode table < queries/09-demo-finding.cypher

view: ## render the demo finding as an interactive graph (docs/finding.html)
	$(PY) tools/graph-view.py --store $(STORE_RL) --out docs/finding.html
	@echo "open docs/finding.html in a browser"

demo: ## the queries from the video, in order
	@for q in 09-demo-finding 01-who-benefits 02-ultimate-owner 11-conflicts 03-board-interlocks 05-what-does-x-own; do \
	  echo; echo "== $$q"; param=""; case $$q in 01*|04*|05*|07*) param='--param org="Palantir Technologies"';; esac; \
	  relate query --read-only -d $(STORE_RL) $$param --mode table < queries/$$q.cypher | sed -n '1,14p'; done

mcp: ## serve the store read-only over MCP (stdio) for an agent host
	relate serve --database $(STORE_RL) --read-only --mcp stdio

clean:
	rm -rf $(STORE_DIR) $(STORE_RL)

court: setup ## replay the cached jury into a temp copy of the court store (shipped store/court.rl stays untouched), export web/case.json
	@d=$$(mktemp -d) && trap 'rm -rf $$d' EXIT && export COURT_STORE=$$d/court.rl && \
	  $(PY) tools/court.py build && $(PY) tools/court.py jury && $(PY) tools/court.py export
	@echo "open: python3 -m http.server -d web 8000  ->  http://localhost:8000/court.html"

rebuild-court: setup ## rebuild store/court.rl in place from web/sample-case.json + cached jury (rewrites the committed file)
	$(PY) tools/court.py build
	$(PY) tools/court.py jury
	$(PY) tools/court.py export

court-verify: ## assert web/case.json equals a fresh Cypher recomputation on store/court.rl
	$(PY) tools/court.py verify

D3_VENV := .venv-d3
# JURY_D3_LIMIT=1 make jury-d3: load the model and re-score only the first N items, compare with the cache, write nothing
jury-d3: setup ## re-score every path with vllm-sr/d3-edge (CPU, ~15 min cold; creates .venv-d3, downloads the 0.59B model ~1.2 GB)
	@test -d $(D3_VENV) || python3 -m venv $(D3_VENV)
	$(D3_VENV)/bin/pip install -q --extra-index-url https://download.pytorch.org/whl/cpu "transformers==5.17.0" torch torchvision pillow safetensors accelerate huggingface_hub
	@# D3_MODEL=/path/to/d3-edge reuses an existing download; otherwise it is fetched from the Hub
	@test -n "$$D3_MODEL" || test -d models/d3-edge || $(D3_VENV)/bin/python -c "from huggingface_hub import snapshot_download as d; d('vllm-sr/d3-edge', local_dir='models/d3-edge')"
	$(PY) tools/court.py dump-d3
	D3_MODEL=$${D3_MODEL:-models/d3-edge} D3_LIMIT=$(JURY_D3_LIMIT) $(D3_VENV)/bin/python tools/jury_d3.py
	@test -n "$(JURY_D3_LIMIT)" || { $(MAKE) court; }

verify-federal: setup ## assert store/federal.rl counts and re-run the browser's loop Cypher natively (read-only, ~3 s)
	$(PY) tools/verify_federal.py

federal: setup ## rebuild store/federal.rl from data/v3/*.json and re-export web/data/graph.json for the explorer
	$(PY) tools/load_v3.py
	$(PY) tools/export_wasm.py --store store/federal.rl

serve: ## serve web/ -> http://localhost:8000/explorer.html and /court.html
	python3 -m http.server -d web 8000

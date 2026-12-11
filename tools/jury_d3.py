#!/usr/bin/env python3
"""Score every conflict path (and the chain-free "model alone" case facts) with vllm-sr/d3-edge.

Runs under the d3 venv (transformers 5.17 + torch), NOT the project venv; it does not import relate.
Input : data/jury-d3-input.json   (written by `tools/court.py dump-d3`)
Output: data/jury-scores-d3.json  keyed  model|prompt_id|persona|item  ->  {p, prompt_hash}
One system_one call per item answers all 12 personas as 12 "noul" questions (p = P(true)).
Model: env D3_MODEL = local dir (default ~/models/d3-edge if present, else HF id vllm-sr/d3-edge).
"""
import hashlib, json, os, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT = os.path.join(ROOT, "data", "jury-d3-input.json")
CACHE = os.path.join(ROOT, "data", "jury-scores-d3.json")


def model_path():
    if os.environ.get("D3_MODEL"):
        return os.environ["D3_MODEL"]
    local = os.path.expanduser("~/models/d3-edge")
    return local if os.path.isdir(local) else "vllm-sr/d3-edge"


def prompt_hash(state, instructions):  # must equal court.py d3_hash
    return hashlib.sha1((state + "\n" + instructions).encode()).hexdigest()[:10]


def main():
    spec = json.load(open(INPUT))
    cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    key = lambda jid, item: f"{spec['model']}|{spec['prompt_id']}|{jid}|{item}"
    todo = []
    for it in spec["items"]:
        need = {}
        for j in spec["jurors"]:
            instr = f"{j['persona']} {it['question']}"
            h = prompt_hash(it["state"], instr)
            e = cache.get(key(j["id"], it["item"]))
            if not e or e["prompt_hash"] != h:
                need[j["id"]] = (instr, h)
        if need:
            todo.append((it, need))
    limit = int(os.environ.get("D3_LIMIT") or 0)
    if limit:  # smoke check: re-score the first N items from scratch, compare with the cache, write nothing
        todo = [(it, {j["id"]: (f"{j['persona']} {it['question']}", prompt_hash(it["state"], f"{j['persona']} {it['question']}"))
                      for j in spec["jurors"]}) for it in spec["items"][:limit]]
    print(f"{len(spec['items'])} items x {len(spec['jurors'])} personas; {len(todo)} items to score", flush=True)
    if not todo:
        return
    from transformers import AutoModel
    path = model_path()
    t0 = time.time()
    model = AutoModel.from_pretrained(path, trust_remote_code=True, device_map="cpu")
    print(f"loaded {path} in {time.time() - t0:.1f}s", flush=True)
    t_all = time.time()
    for n, (it, need) in enumerate(todo, 1):
        qs = {jid: {"type": "noul", "instructions": instr} for jid, (instr, _) in need.items()}
        t = time.time()
        ans = model.system_one(state=it["state"], questions=qs)["answers"]
        if limit:
            new = [float(ans[j]["noul"]) for j in need]
            old = [cache[key(j, it["item"])]["p"] for j in need]
            print(f"  {it['id']}: {time.time() - t:.1f}s  new p min/max {min(new):.3f}/{max(new):.3f}  cached {min(old):.3f}/{max(old):.3f}  max|diff| {max(abs(a - b) for a, b in zip(new, old)):.4f}", flush=True)
            continue
        for jid, (_, h) in need.items():
            cache[key(jid, it["item"])] = {"p": round(float(ans[jid]["noul"]), 6), "prompt_hash": h}
        json.dump(cache, open(CACHE, "w"), indent=1, sort_keys=True)
        ps = [cache[key(j, it['item'])]["p"] for j in need]
        print(f"  [{n}/{len(todo)}] {it['id']:<22} {time.time() - t:5.1f}s  p min/max {min(ps):.3f}/{max(ps):.3f}", flush=True)
    print(f"scored in {time.time() - t_all:.1f}s total (model load excluded)")


if __name__ == "__main__":
    sys.exit(main())

"""Measure embedded (non-reference) nodes carrying created_by in LUX merged.lmdb (read-only)."""
import hashlib, json, sys, zlib, time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
import lmdb

STORE = "/Users/rs2668/Development/lux/instance/data/merged.lmdb"
KEY = b"lae-i403"
FRACTION = float(sys.argv[1]) if len(sys.argv) > 1 else 0.01

def open_store():
    return lmdb.open(STORE, max_dbs=3, readonly=True, lock=False, subdir=True)

def scan():
    env = open_store()
    idx = env.open_db(b"index", dupsort=True, create=False)
    thr = int((1 << 64) * FRACTION)
    out = {}
    classes = Counter()
    with env.begin(db=idx) as txn:
        for cn, packed in txn.cursor().iternext(keys=True, values=True):
            for s in range(0, len(packed), 16):
                u = packed[s:s+16]
                classes[cn.decode()] += 1
                if int.from_bytes(hashlib.blake2b(u, digest_size=8, key=KEY).digest(), "big") < thr:
                    out.setdefault(u, cn.decode())
    env.close()
    return out, classes

REF_KEYS = {"id", "type", "_label"}

def walk(node, path, top, found, embedded_other):
    if isinstance(node, dict):
        for k, v in node.items():
            vals = v if isinstance(v, list) else [v]
            for x in vals:
                if isinstance(x, dict):
                    p = path + (k,)
                    if "created_by" in x and path != ():
                        pass
                    if "created_by" in x:
                        found.append((p, x))
                    walk(x, p, top, found, embedded_other)

def part(uuids):
    env = open_store()
    data = env.open_db(b"data", create=False)
    st = {
        "records": Counter(), "records_with": Counter(), "paths": Counter(), "node_types": Counter(),
        "keys": Counter(), "n_parts": Counter(), "part_types": Counter(), "part_keys": Counter(),
        "creation_keys": Counter(), "name_count": Counter(), "label_absent": 0, "name_absent": 0,
        "label_eq_name": Counter(), "has_id": Counter(), "name_keys": Counter(), "name_cls": Counter(),
        "per_record": Counter(), "nodes": 0, "equiv": Counter(), "examples": defaultdict(list),
        "name_lang": Counter(), "sep": Counter(), "part_sig": Counter(), "nested": 0, "pairs": [],
        "cls_keys": Counter(), "joined_eq": Counter(), "joined_eq_norm": Counter(), "mismatch": [], "clsex": [], "dupe_parts": 0, "label_parts_eq_seps": Counter(),
    }
    with env.begin(db=data, buffers=True) as txn:
        for u in uuids:
            v = txn.get(u)
            if v is None: continue
            rec = json.loads(zlib.decompress(v))
            top = rec.get("type")
            st["records"][top] += 1
            found = []
            walk(rec, (), top, found, None)
            found = [(p, x) for p, x in found]
            if not found: continue
            n_here = 0
            for p, x in found:
                cr = x.get("created_by")
                if not isinstance(cr, dict): continue
                infl = cr.get("influenced_by")
                paths = "/".join(p)
                if infl is None:
                    st["paths"][(top, paths, x.get("type"), "no-influenced_by")] += 1
                    continue
                n_here += 1
                st["nodes"] += 1
                st["paths"][(top, paths, x.get("type"), "influenced_by")] += 1
                st["node_types"][x.get("type")] += 1
                st["keys"][tuple(sorted(x.keys()))] += 1
                st["has_id"]["id" in x] += 1
                st["creation_keys"][tuple(sorted(cr.keys()))] += 1
                infl = infl if isinstance(infl, list) else [infl]
                st["n_parts"][len(infl)] += 1
                ids = [i.get("id") for i in infl]
                if len(set(ids)) != len(ids): st["dupe_parts"] += 1
                for i in infl:
                    st["part_types"][i.get("type")] += 1
                    st["part_keys"][tuple(sorted(i.keys()))] += 1
                    if set(i.keys()) - {"id", "type", "_label", "equivalent"}: st["nested"] += 1
                st["part_sig"][tuple(i.get("type") for i in infl)] += 1
                names = x.get("identified_by") or []
                st["name_count"][len(names)] += 1
                if "_label" not in x: st["label_absent"] += 1
                if not names: st["name_absent"] += 1
                for nm in names:
                    st["name_keys"][tuple(sorted(nm.keys()))] += 1
                    st["name_lang"][len(nm.get("language") or [])] += 1
                    for c in nm.get("classified_as") or []:
                        eq = [e.get("id") for e in c.get("equivalent") or []]
                        st["name_cls"][tuple(eq) or c.get("id")] += 1
                if names:
                    c0 = names[0].get("content")
                    st["label_eq_name"][x.get("_label") == c0] += 1
                    joined = "--".join(str(i.get("_label")) for i in infl)
                    eqj = joined == c0
                    st["joined_eq"][eqj] += 1
                    if not eqj:
                        norm = lambda t: "".join(ch for ch in t.lower() if ch.isalnum())
                        st["joined_eq_norm"][norm(joined) == norm(c0)] += 1
                        if len(st["mismatch"]) < 40: st["mismatch"].append((c0, joined))
                    if "classified_as" in p[-1:] and len(st["clsex"]) < 3: st["clsex"].append(x)
                    if isinstance(c0, str):
                        st["label_parts_eq_seps"][c0.count("--") + 1 == len(infl)] += 1
                st["equiv"][len(x.get("equivalent") or [])] += 1
                for c in x.get("classified_as") or []:
                    st["cls_keys"][tuple(e.get("id") for e in c.get("equivalent") or []) or c.get("id")] += 1
                if len(st["pairs"]) < 150 and names:
                    st["pairs"].append((names[0].get("content"), ids))
                k = (top, paths)
                if len(st["examples"][k]) < 2:
                    st["examples"][k].append(rec.get("id"))
            if n_here:
                st["records_with"][top] += 1
                st["per_record"][min(n_here, 20)] += 1
    env.close()
    st["examples"] = dict(st["examples"])
    return st

def merge(a, b):
    for k, v in b.items():
        if isinstance(v, Counter): a[k].update(v)
        elif isinstance(v, int): a[k] += v
        elif isinstance(v, list): a[k].extend(v)
        elif isinstance(v, dict):
            for kk, vv in v.items(): a[k].setdefault(kk, vv)
    return a

if __name__ == "__main__":
    t = time.time()
    cand, classes = scan()
    print("store classes", dict(classes.most_common()), file=sys.stderr)
    ordered = sorted(cand)
    print("sampled", len(ordered), "scan s", round(time.time() - t, 1), file=sys.stderr)
    W = 4
    size = -(-len(ordered) // W)
    chunks = [ordered[i:i+size] for i in range(0, len(ordered), size)]
    with ProcessPoolExecutor(W) as pool:
        res = list(pool.map(part, chunks))
    tot = res[0]
    for r in res[1:]: merge(tot, r)
    out = {"fraction": FRACTION, "sampled": len(ordered), "store_classes": dict(classes)}
    for k, v in tot.items():
        if isinstance(v, Counter): out[k] = [[str(a), b] for a, b in v.most_common(60)]
        else: out[k] = v if not isinstance(v, dict) else {str(a): b for a, b in v.items()}
    Path(sys.argv[2]).write_text(json.dumps(out, indent=1, ensure_ascii=False))
    print("done s", round(time.time() - t, 1), file=sys.stderr)

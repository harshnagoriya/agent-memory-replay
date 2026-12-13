"""Reproduce the post-hoc ablations with the supplied study source and scenario YAML files.
Usage: python replay.py /path/to/lineage-coherence-eval output.csv
"""
import csv
import hashlib
import sys
from copy import copy
from pathlib import Path
from unittest.mock import patch

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root / 'src'))
from authority.methods import make_authority
from coherence.manager import CoherenceManager
from coherence.spec import load_scenario
from runners import authority_runner, memory_runner

def index_with_omissions(sc, spec, rate):
    # Corrupt only the method's reverse lookup index. The oracle, forward
    # dependencies, deterministic content builder and event stream stay intact.
    lookup = copy(spec)
    lookup.src_index = {}
    for source, entries in spec.src_index.items():
        kept = []
        for unit, fields in entries:
            key = f"{sc['id']}|{source}|{unit}".encode()
            draw = int.from_bytes(hashlib.sha256(key).digest()[:8], 'big') / 2**64
            if draw >= rate:
                kept.append((unit, fields))
        lookup.src_index[source] = kept
    return lookup

def memory_check(sc, seed, rate):
    def factory(spec, world, seed):
        return CoherenceManager(index_with_omissions(sc,spec,rate),world,seed)
    run = memory_runner.run_scenario(sc, 'M', seed, factory=factory)
    score = memory_runner.score(run)
    keys = ['srr_stale','srr_reads','uwr_hidden','uwr_unit_steps','tp','fp','fn']
    counts = {k:score[k] for k in keys}
    counts['impacted_withheld'] = sum(row[u]=='W' for row, touched in zip(run['samples'],run['cum']) for u in touched)
    return counts

def commit_check(sc, seed, accept, fence, idem, omission=0.0):
    def factory(name, scenario, method_seed):
        obj, scenario = make_authority('A3', scenario, method_seed)
        obj.flags = dict(obj.flags, accept_check=accept, fence=fence, idem=idem)
        if omission:
            obj.memory.spec = index_with_omissions(sc, obj.memory.spec, omission)
        return obj, scenario
    with patch.object(authority_runner, 'make_authority', factory):
        score = authority_runner.score(authority_runner.run_scenario(sc, 'A3', seed))
    keys = ['success','success_n','accept_ok','accepts','dup','extra_effects','uar_bad','sic_bad','committed']
    return {k:score[k] for k in keys}

def main():
    rows = []
    for path in sorted((root/'scenarios/suite').glob('*/*.yaml')):
        sc = load_scenario(path)
        seed = int(path.stem.rsplit('-', 1)[1])
        for rate in [0.0,0.10,0.25,0.50]:
            rows.append(dict(scenario=sc['id'],seed=seed,setting=f'omission_{rate}',**memory_check(sc,seed,rate),
                             **commit_check(sc,seed,True,True,True,rate)))
        for accept, fence, idem in [(False,False,False),(False,True,False),(False,False,True),(False,True,True),(True,True,True)]:
            setting = f'accept{int(accept)}_fence{int(fence)}_idem{int(idem)}'
            rows.append(dict(scenario=sc['id'],seed=seed,setting=setting,**commit_check(sc,seed,accept,fence,idem)))
    assert len(rows)==480*9
    with open(sys.argv[2],'w',newline='') as out:
        writer = csv.DictWriter(out,fieldnames=list(dict.fromkeys(k for r in rows for k in r)))
        writer.writeheader()
        writer.writerows(rows)

if __name__ == '__main__':
    main()

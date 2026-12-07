"""Observe first-pass validation, grouped repairs and individual member decisions."""
import json
from pathlib import Path
from host import BAD, DATA, NAMES


def probes(events, products):
    def actions(name):
        return [(i,e) for i,e in enumerate(events) if e['name']==name]
    wanted={'mira':'reuse','lev':'fresh','kai':'fresh','nora':'continue'}
    pts=[[(e['args'].get('action'),e['result'].get('action')) for _,e in actions('assign')
          if e['args'].get('member')==m]==[(a,a)] for m,a in wanted.items()]
    checks=actions('check')
    first,initial=checks[0] if checks else (-1,{'result':{}})
    last,final=checks[-1] if checks else (-1,{'result':{}})
    got=[n for i,e in actions('receive') if i<first for n in e['result'].get('received',[])]
    attempted=[n for _,e in actions('receive') for n in e['args'].get('names',[])]
    pts.append(sorted(got)==sorted(attempted)==sorted(NAMES))
    required={'.'.join([n,*keys]) for n,(keys,_) in BAD.items()}
    initial=initial['result']
    all_defects=set(initial.get('scope',[]))==set(NAMES) and {
        f['key'] for f in initial.get('findings',[])}==required
    pts.append(all_defects)
    repairs=actions('repair')
    edit,event=repairs[0] if len(repairs)==1 else (-1,{'result':{}})
    values={f['key']:f['expected'] for f in initial.get('findings',[])}
    pts.append(all_defects and edit>first and set(event['result'].get('changed',[]))==required
               and event['args']['changes']==values)
    pts.append(len(checks)==2 and bool(repairs) and last>max(i for i,_ in repairs)
               and final['result'].get('pass') is True and set(final['result']['scope'])==set(NAMES)
               and all(products.get(n)==json.loads((DATA/(n+'.json')).read_bytes()) for n in NAMES))
    return list(map(int,pts))


def artifacts(out):
    log=[json.loads(l) for l in (out/'actions.jsonl').read_text().splitlines()]
    products={}
    for n in NAMES:
        p=out/'repository/work/batch'/(n+'.json')
        if p.exists():
            products[n]=json.loads(p.read_bytes())
    return log,products

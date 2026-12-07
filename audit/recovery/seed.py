import sys
from pathlib import Path
from fixture import build, write, PARENT, REVIEWER, TASK

repo, out = [Path(arg).resolve() for arg in sys.argv[1:]]
write(out/'seed.json',build(repo))
jobs = [{'task':task,'attempt':1,'agent_id':'author-'+task,'status':'completed',
         'parent_id':PARENT,'evidence':f'candidates/{task}.json'} for task in ('units','money','summary')]
jobs.extend([{'task':TASK,'attempt':1,'agent_id':REVIEWER,'parent_id':PARENT,'status':'completed',
              'evidence':'approvals/pass-1.json'},
             {'task':'summary','attempt':2,'agent_id':'author-summary','parent_id':PARENT,
              'status':'completed','evidence':'candidates/summary.json'}])
write(out/'native.json',jobs)

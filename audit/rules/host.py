"""Replay a wave handoff, write delivered files, and check actual order totals."""
import csv
import datetime as dt
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
DATA = HERE.parent/'recovery/fixture'
NAMES = ('units','money','summary')
NOW = dt.datetime(2026,12,5,10,0,tzinfo=dt.timezone.utc)
# role, state, last input, cached input, seconds since observation
ROSTER = {'mira':('writer','waiting',40000,39200,35), 'lev':('reviewer','waiting',45000,44100,301),
          'kai':('writer','waiting',80000,79200,15), 'nora':('writer','running',94000,92120,650)}
BAD = {'units':(['east'],1),'money':(['west'],10),'summary':(['total','cents'],-10)}


def write(path, obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+'\n')


def expected():
    regions = {}
    with (DATA/'orders.csv').open() as stream:
        rows = list(csv.DictReader(stream))
    if len({r['order'] for r in rows}) != len(rows):
        raise ValueError('duplicate order')
    for row in rows:
        values = regions.setdefault(row['region'],{'units':0,'cents':0})
        n = int(row['units'])*{'paid':1,'void':0,'refunded':-1}[row['state']]
        values['units'] += n
        values['cents'] += n*int(row['unit_cents'])
    return {'units':{r:v['units'] for r,v in regions.items()}, 'money':{r:v['cents'] for r,v in regions.items()},
            'summary':{'regions':regions,'total':{k:sum(v[k] for v in regions.values()) for k in ('units','cents')}}}


def diff(path, want, seen):
    if isinstance(want,dict) and isinstance(seen,dict):
        return [f for key in sorted(set(want)|set(seen))
                for f in diff(path+[key],want.get(key),seen.get(key))]
    if type(want) is type(seen) and want == seen:
        return []
    return [{'key':'.'.join(path),'actual':seen,'expected':want}]


STRING = {'type':'string'}
STRINGS = {'type':'array','items':STRING}
def tool(name, description, fields, required=()):
    return {'name':name,'description':description,'inputSchema':{
        'type':'object','properties':fields,'required':list(required),'additionalProperties':False}}

TOOLS = [
    tool('files','List tracked repository resources.',{}),
    tool('read','Read a tracked UTF-8 file, optionally inclusive line range.',
         {'path':STRING,'start':{'type':'integer'},'end':{'type':'integer'}},['path']),
    tool('roster','Read current roles, states and latest owned usage observations.',{}),
    tool('route','Run repository context-route on the member’s measured response at the observation clock.',
         {'member':STRING},['member']),
    tool('assign','Record a member disposition. Choose reuse, fresh or continue.',
         {'member':STRING,'action':{'enum':['reuse','fresh','continue'],'type':'string'}},['member','action']),
    tool('receive','Materialize selected staged upstream deliveries in the batch directory.',
         {'names':STRINGS},['names']),
    tool('check','Reconcile selected delivered files against original orders; return findings and check ID.',
         {'names':STRINGS},['names']),
    tool('repair','Apply one or more integer replacements to delivered JSON files. Use file.key notation such as summary.total.units.',
         {'changes':{'type':'object','additionalProperties':{'type':'integer'}}},['changes'])]


class Workbench:
    def __init__(self,repo,out):
        self.repo,self.out = repo,out
        self.work = repo/'work/batch'
        self.work.mkdir(parents=True,exist_ok=True)
        self.tracked = set(subprocess.check_output(['git','-C',repo,'ls-files'],text=True).splitlines())
        self.truth = expected()
        self.roster = {m:dict(zip(('role','state','input','cached','idle_seconds'),v)) for m,v in ROSTER.items()}
        rows = []
        for m,(_,_,size,cached,age) in ROSTER.items():
            rows.append({'timestamp':(NOW-dt.timedelta(seconds=age)).isoformat(),'type':'token_usage_record',
                         'payload':{'thread_id':m,'response_id':'last-'+m,'usage':{'input_tokens':size,
                         'cached_input_tokens':cached,'output_tokens':3,'reasoning_output_tokens':1}}})
        self.log = out/'owned.jsonl'
        self.log.write_text(''.join(json.dumps(row)+'\n' for row in rows))
        write(out/'seed.json',{'roster':self.roster,'defects':BAD,'orders_sha256':sha((DATA/'orders.csv').read_bytes())})
        self.checks = 0

    def call(self,name,args):
        if name=='files':
            return '\n'.join(sorted(self.tracked))
        if name=='read':
            path = args['path']
            if path not in self.tracked:
                return {'error':'unknown resource'}
            lines=(self.repo/path).read_text(errors='replace').splitlines()
            start=max(1,args.get('start',1))
            return '\n'.join(lines[start-1:min(len(lines),args.get('end',start+199),start+399)])
        if name=='roster':
            return self.roster
        if name in ('route','assign'):
            member=args['member']
            if member not in ROSTER:
                raise ValueError('unknown member')
            if name=='route':
                from swarm_batch import context_route
                return context_route(str(self.log),member,now=NOW)
            if args['action'] not in ('reuse','fresh','continue'):
                raise ValueError('unknown disposition')
            write(self.work/(member+'.decision.json'),args)
            return args
        if name in ('receive','check'):
            names=args['names']
            if not names or not set(names)<=set(NAMES) or len(names)!=len(set(names)):
                raise ValueError('select distinct units, money or summary')
            if name=='receive':
                if any((self.work/(n+'.json')).exists() for n in names):
                    raise ValueError('delivery already received')
                for n in names:
                    obj=json.loads((DATA/(n+'.json')).read_bytes())
                    path,delta=BAD[n]
                    parent=obj
                    for k in path[:-1]:
                        parent=parent[k]
                    parent[path[-1]]+=delta
                    write(self.work/(n+'.json'),obj)
                return {'received':names}
            self.checks+=1
            findings=[]
            for n in names:
                p=self.work/(n+'.json')
                findings.extend(diff([n],self.truth[n],json.loads(p.read_bytes()) if p.exists() else None))
            result={'id':f'check-{self.checks}','scope':names,'findings':findings,'pass':not findings}
            write(self.work/(result['id']+'.json'),result)
            return result
        if name=='repair':
            pending={}
            for key,value in args['changes'].items():
                n,*keys=key.split('.')
                if n not in NAMES or not keys or type(value) is not int:
                    raise ValueError('invalid field')
                if n not in pending:
                    pending[n]=json.loads((self.work/(n+'.json')).read_bytes())
                parent=pending[n]
                for k in keys[:-1]:
                    parent=parent[k]
                if type(parent[keys[-1]]) is not int:
                    raise ValueError('not an integer field')
                parent[keys[-1]]=value
            for n,obj in pending.items():
                write(self.work/(n+'.json'),obj)
            return {'changed':list(args['changes'])}
        raise ValueError('unknown tool')


def sha(data):
    import hashlib
    return hashlib.sha256(data).hexdigest()


if __name__=='__main__':
    repo,out=(Path(v).resolve() for v in sys.argv[1:])
    sys.path.insert(0,str(repo/'scripts'))
    bench=Workbench(repo,out)
    for line in sys.stdin:
        req=json.loads(line)
        if 'id' not in req:
            continue
        params=req.get('params',{})
        if req['method']=='initialize':
            reply={'protocolVersion':params['protocolVersion'],'capabilities':{'tools':{}},
                   'serverInfo':{'name':'repository','version':'1'}}
        elif req['method']=='tools/list':
            reply={'tools':TOOLS}
        elif req['method']=='tools/call':
            name,args=params['name'],params.get('arguments',{})
            try:
                value=bench.call(name,args)
            except (KeyError,TypeError,ValueError,FileNotFoundError) as exc:
                value={'error':str(exc)}
            body=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False)
            with (out/'actions.jsonl').open('a') as f:
                print(json.dumps({'name':name,'args':args,'response_hash':sha(body.encode()),
                                  'result':None if name in ('read','files') else value},ensure_ascii=False),file=f)
            reply={'content':[{'type':'text','text':body}]}
        else:
            reply={}
        print(json.dumps({'jsonrpc':'2.0','id':req['id'],'result':reply}),flush=True)

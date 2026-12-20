"""Paired synthetic replay of the original nine failed free-text repairs."""
import json
from pathlib import Path
from time import monotonic
import ast_repairs as lib
import implementation as impl
from meta_memory import read,records
import sim_trial as sim

IDS=(7713,7714,7716,7720,7731,7736,7741,7742,8030)


def replay(folder,model):
    old={r['solve']['replay_of']:r for r in records(folder/'scores.jsonl')
         if r.get('solve',{}).get('replay_of') in IDS and r.get('error') and not r['solve'].get('ast_trial')}
    results=[]
    for i in IDS:
        code=read(folder/f'{i}.code.txt')
        _,fault=impl.probe(code,'basic')
        assert fault and fault['defect']==impl.NONE
        start=monotonic()
        options,tests=lib.screen(code,impl.NONE)
        metrics={}
        def select(prompt,names):
            answer,usage=sim.generate(model,prompt,43000+i,0,64,schema={
                'type':'object','properties':{'choice':{'type':'string','enum':names}},
                'required':['choice'],'additionalProperties':False})
            metrics.update(usage)
            return json.loads(answer)['choice']
        choice=lib.choose(options,tests,select,'Missing return. Mixed synthetic markup.')
        rows,after=impl.probe(options[choice],'basic') if choice else (None,fault)
        results.append(dict(source=i,prior=old[i]['id'],model=model,choice=choice,
                    valid=after is None,rows=len(rows or []),tests=tests,
                    tokens=sum(metrics.get(k,0) for k in ('prompt_eval_count','eval_count')),
                    seconds=round(monotonic()-start,2)))
        print(i,choice,len(rows or []),flush=True)
    return results

if __name__=='__main__':
    import sys
    folder=Path('experiments/runs/meta-latest').resolve()
    results=replay(folder,sys.argv[1])
    out=folder/'issues'/'ast-nine.json'
    out.with_suffix('.tmp').write_text(json.dumps(results,indent=2))
    out.with_suffix('.tmp').replace(out)

"""Sequential local repair experiments. The full ordered evaluator owns promotion."""
import ast
from collections import Counter, defaultdict
from time import monotonic

import diagnosis as fish
import continuation
import focused_patch as fp
import implementation
import sim_trial
import structural
import sensitivity_prior
import repair_operators as ops
import offline_variant_generator

VERSION=2
LIMIT=10
TRANSIENT={'worker failure','timeout','invalid output'}


class Design:
    """Beta-Bernoulli model of safe screen improvements by defect and operator."""
    def __init__(self,study=None):
        self.priors,self.prior_id=sensitivity_prior.load(study) if study else ({},'')
        self.stats=defaultdict(Counter)
        self.observed=set()
        self.operators=defaultdict(Counter)
        self.recipes=[]
        self.by_leaf=defaultdict(Counter)
        self.leaf_rules=defaultdict(Counter)

    def observe(self,book,parent,lab):
        if lab.get('version')!=VERSION:
            return
        for trial in lab['trials']:
            identity=(book,parent,trial['key'])
            if identity in self.observed or trial.get('error') in TRANSIENT:
                continue
            self.observed.add(identity)
            route=trial.get('route')
            if route:
                context=(book,route['issue'],route['leaf'])
                self.leaf_rules[context,lab['defect'],trial['family'],trial.get('name')].update(
                    attempts=1,wins=int(trial.get('useful',False)))
                self.by_leaf[context,lab['defect'],trial['family']].update(
                    attempts=1,wins=int(trial.get('useful',False)),seconds=trial['seconds'])
            if trial.get('name'):
                self.operators[lab['defect'],trial['family'],trial['name']].update(
                    attempts=1,wins=int(trial.get('useful',False)))
            self.stats[lab['defect'],trial['family']].update(
                attempts=1,wins=int(trial.get('useful',False)),seconds=trial['seconds'])

    def posterior(self,defect,family,context=None):
        s=self.stats[defect,family]
        tilt=self.priors.get((defect,family),{}).get('tilt',0)
        a,b=1+tilt+s['wins'],1-tilt+s['attempts']-s['wins']
        if context is None:
            return a,b
        # Empirical Bayes: borrow two observations from the other leaves.
        # Remove this leaf's observations first so each outcome is used once.
        c=self.by_leaf[context,defect,family]
        mean=(a-c['wins'])/(a+b-c['attempts'])
        return 2*mean+c['wins'],2*(1-mean)+c['attempts']-c['wins']

    def operator(self,defect,item,context=None):
        # Smooth the individual rule with two observations from OTHER rules.
        family=item['family']
        c=self.operators[defect,family,item.get('name')]
        a,b=self.posterior(defect,family)
        mean=(a-c['wins'])/(a+b-c['attempts'])
        if context is not None:
            # Borrow from this rule elsewhere. Hold out its local outcomes.
            local=self.leaf_rules[context,defect,family,item.get('name')]
            mean=(2*mean+c['wins']-local['wins'])/(2+c['attempts']-local['attempts'])
            c=local
        return dict(wins=c['wins'],attempts=c['attempts'],
                    mean=round((2*mean+c['wins'])/(2+c['attempts']),6))

    def choose(self,defect,pool,context=None):
        families=Counter(item['family'] for item in pool)
        def posterior(f):
            return self.posterior(defect,f,context)
        predictions={}
        for f in families:
            a,b=posterior(f)
            p=a/(a+b)
            # One-step expected change in utility of the best next operator.
            alt=max((x/(x+y) for other in families if other!=f for x,y in [posterior(other)]),default=0.)
            future=p*max(alt,(a+1)/(a+b+1))+(1-p)*max(alt,a/(a+b+1))
            kg=max(0.,future-max(alt,p)) if families[f]>1 else 0.
            s=self.stats[defect,f]
            cost=(2+s['seconds'])/(2+s['attempts'])
            if context is not None:
                c=self.by_leaf[context,defect,f]
                cost=(2+s['seconds']-c['seconds'])/(2+s['attempts']-c['attempts'])
                cost=(2*cost+c['seconds'])/(2+c['attempts'])
            predictions[f]=dict(alpha=a,beta=b,mean=round(p,5),kg=round(kg,5),
                                seconds=round(cost,4),priority=round((p+kg)/cost,6))
            if (defect,f) in self.priors:
                predictions[f]['sensitivity']=self.priors[defect,f]
        def priority(item):
            return predictions[item['family']]['priority'],self.operator(defect,item,context)['mean'],item['evidence']
        best=max(pool,key=priority)
        return best,predictions


def markers(local,pages):
    """Compare surplus labels with the missing continuation of their predecessor."""
    result=[]
    for page,label,body in local.extras[:4]:
        matches=[]
        for i in local.errors[:4]:
            if i not in local.aligned or local.expected[i][0]!=page:
                continue
            ref=local.expected[i][2]
            actual=local.aligned[i][2]
            diff=fp.signature(ref,actual)
            gap=structural.plain(ref[diff['prefix']:len(ref)-diff['suffix']])
            if label.strip() and structural.plain(label) in gap:
                matches.append(dict(position=i,body_inside=bool(body.strip() and structural.plain(body) in gap)))
        site=fp.site(pages[page],label)
        tag=site['path'].split('/')[-1]
        features=[]
        if tag in ('strong','a','span','b','i','em'):
            node=next((node for node in pages[page].find_all(tag)
                       if structural.plain(node.get_text())==structural.plain(label)),None)
            if node:
                block=node.find_parent(['p','dt','li'])
                if block:
                    if node.has_attr('href'):
                        features.append('link')
                    if node.parent is not block:
                        features.append('nested')
                    if node.previous_sibling is not None:
                        features.append('inline')
                    if block.get_text().strip()==node.get_text().strip():
                        features.append('standalone')
                    if not block.get_text().lstrip().startswith(node.get_text().strip()):
                        features.append('without leading label')
                    if len(block.find_all(tag))>1:
                        features.append('multiple')
        result.append(dict(site=site,overlap=matches,features=features))
    return result


def guarded(local,name,condition,action):
    fn=local.functions.get(name)
    if not fn or fn.decorator_list:
        return
    src=ast.get_source_segment(local.old,fn)
    tree=ast.parse(src).body[0]
    tree.body.insert(0,ast.parse(f'if {condition}: return {action}').body[0])
    return fp.patch(local.old,name,ast.unparse(tree))


def wrap(local,expression):
    """Output-level interventions for monolithic parsers as well as helpers."""
    fn=local.functions.get('extract')
    if not fn or fn.decorator_list:
        return
    prefix='_before_edit'
    while prefix in local.functions:
        prefix+='_'
    lines=local.old.splitlines(keepends=True)
    lines[fn.lineno-1]=lines[fn.lineno-1].replace('extract',prefix,1)
    return ''.join(lines)+f'\n\ndef extract(pages):\n    rows = {prefix}(pages)\n    return '+expression


def proposals(local,info):
    tags=info['tags']
    names=continuation.selector(local)
    if names:
        for label,code in continuation.proposals(local,names,tags):
            yield 'continuation','blocks',label,code,5
    if info['extras']:
        # Suppress false boundaries before grouping, so their text can be recovered.
        observed=[x['site']['path'].split('/')[-1] for x in info['extras']]
        for tag in dict.fromkeys(observed+['a','strong','b','span']):
            if tag not in ('a','strong','b','span','i','em'):
                continue
            test=f"block.find({tag!r})"
            for suffix,condition in [
                ('without leading label',f"{test} and not block.get_text().lstrip().startswith({test}.get_text().strip())"),
                ('as continuation',test),
                ('link',f"{test} and {test}.has_attr('href')"),
                ('multiple',f"len(block.find_all({tag!r}))>1"),
                ('nested',f"{test} and {test}.parent is not block"),
                ('inline',f"{test} and {test}.previous_sibling is not None"),
                ('standalone',f"{test} and block.get_text().strip()=={test}.get_text().strip()")]:
                supported=any(e['site']['path'].endswith('/'+tag) and suffix in e['features'] for e in info['extras'])
                evidence=8 if supported else 5 if tag in observed and suffix=='as continuation' else 1
                yield 'boundary','headword',tag+' '+suffix,guarded(local,'headword',condition,"''"),evidence
        for name,cond in [('empty definition','not text.strip()'),('repeat','(word,text) in seen')]:
            yield 'filter','accept_entry',name,guarded(local,'accept_entry',cond,'False'),2
        yield 'filter','extract','drop empty',wrap(local,'[r for r in rows if r[2].strip()]'),2
        yield 'filter','extract','deduplicate',wrap(local,'list(dict.fromkeys(map(tuple,rows)))'),2
    if info['missing_keys']:
        if 'accept_page' in local.functions:
            yield 'coverage','accept_page','include pages',fp.patch(local.old,'accept_page','def accept_page(page): return True'),3
        if 'blocks' in local.functions:
            for tag in ('p','dt','li','div','h2'):
                if tag not in names:
                    code=fp.patch(local.old,'blocks',f'def blocks(page): return page.find_all({list(names)+[tag]!r})')
                    yield 'coverage','blocks','scan '+tag,code,2
        if 'headword' in local.functions:
            for tag in ('strong','b','span','a'):
                code=fp.patch(local.old,'headword',f"def headword(block):\n    label=block.find({tag!r})\n    return label.get_text().strip() if label else ''")
                yield 'label','headword','label '+tag,code,2
    if local.errors:
        for label,expr in [('strip','d.strip()'),('collapse spaces',"' '.join(d.split())"),
                           ('normalize paragraphs',r"'\n\n'.join(' '.join(p.split()) for p in d.splitlines() if p.strip())"),
                           ('drop repeated label',"d.removeprefix(w).lstrip(' :–—')")]:
            yield 'text','extract',label,wrap(local,'[(i,w,'+expr+') for i,w,d in rows]'),3 if info['defect']=='text' else 0
    yield from ops.proposals(local,info,wrap)
    if info['order'] and not info['extra_count'] and not info['missing_keys']:
        yield 'order','extract','stable page order',wrap(local,'sorted(rows,key=lambda r:r[0])'),1


def diagnose(local,pages):
    names=continuation.selector(local)
    pairs,tags=continuation.inspect(local,pages,names) if names else ([],[])
    extras=markers(local,pages)
    missing=len(local.errors)-len(local.aligned)
    order=[tuple(r[:2]) for r in local.rows]!=[r[:2] for r in local.expected]
    defect=('boundary' if any(e['overlap'] for e in extras) else
            'coverage' if missing else 'extras' if extras else 'continuation' if tags else
            'text' if local.errors else 'order')
    return dict(version=VERSION,defect=defect,missing_keys=missing,extra_count=len(local.extras),
                extras=extras,order=order,pairs=pairs,tags=tags,trials=[],subset=local.base is not None)


def pool_for(local,info,pages,seen=lambda key: False):
    pool={}
    for family,helper,label,code,evidence in offline_variant_generator.generate(
            local,info,proposals,
            seen=lambda candidate: seen(sim_trial.fingerprint(candidate))):
        key=sim_trial.fingerprint(code)
        if key!=sim_trial.fingerprint(local.old):
            pool.setdefault(key,dict(family=family,helper=helper,name=label,code=code,key=key,evidence=evidence))
    for recipe in info.get('recipes',[]):
        for family,helper,label,code in ops.variants(local,recipe,wrap):
            if code:
                key=sim_trial.fingerprint(code)
                pool.setdefault(key,dict(family=family,helper=helper,name=label,code=code,key=key,
                                         recipe=recipe,evidence=7))
    if info['missing_keys'] and not local.score['exact_entries']:
        for i,code in enumerate(structural.alternatives(structural.structure(pages,local.expected))):
            key=sim_trial.fingerprint(code)
            if key!=sim_trial.fingerprint(local.old):
                pool.setdefault(key,dict(family='layout',helper='extract',name=f'layout {i}',code=code,key=key,evidence=4))
    return pool


def compare(base,rows,ref):
    keys=Counter(r[:2] for r in ref)
    def defects(data):
        k=Counter((i,w) for i,w,_ in data)
        return (keys-k).total(),(k-keys).total()
    old_m,old_e=defects(base)
    m,e=defects(rows)
    d=fp.delta(base,rows,ref)
    solved=list(map(tuple,rows))==ref
    safe=not d['lost'] and m<=old_m and e<=old_e
    useful=safe and (solved or d['new']>0 or m<old_m or (e<old_e and m<len(ref)))
    return dict(**d,missing_removed=old_m-m,extras_removed=old_e-e,solved=solved,useful=useful,
                same_keys=[r[:2] for r in rows]==[r[:2] for r in base])


def experiment(local,pages,seen,report,design,book,parent,cached=None,limit=LIMIT,recipe=None,stalled=False,chart=None,rng=None):
    info=dict(cached) if cached and cached.get('version')==VERSION else diagnose(local,pages)
    info.pop('selected_leaf',None)
    info.pop('selected_key',None)
    info.pop('selected',None)
    info.pop('helper',None)
    info.pop('family',None)
    info['trials']=list(info['trials'])
    info['recipes']=list(info.get('recipes',[]))
    for rule in [*design.recipes[-4:],recipe]:
        if ops.valid(rule) and rule not in info['recipes']:
            info['recipes'].append(rule)
    pool=pool_for(local,info,pages,seen)
    tested={t['key'] for t in info['trials']}
    pending=[item for k,item in pool.items() if k not in tested and not seen(k)]
    info['available']=len(tested)+len(pending)
    if info.get('operators')!=ops.VERSION:
        info.update(operators=ops.VERSION,batch_start=len(tested))
    if design.prior_id and info.get('prior_id')!=design.prior_id:
        info.update(prior_id=design.prior_id,batch_start=len(tested))
    budget=limit+info.get('batch_start',0)-len(tested)
    # A formerly useful rule can acquire a cheaper implementation. Screen
    # only its new ASTs even when this parent spent the original budget.
    useful_names={(t['family'],t.get('name')) for t in info['trials'] if t.get('useful')}
    replacements=[x for x in pending if (x['family'],x.get('name')) in useful_names]
    if replacements and recipe is None:
        pending=replacements
        budget=min(6,len(pending))
    elif stalled and budget<=0 and pending and recipe is None and int(stalled)>info.get('expansion',0):
        # Spend a small extra batch on distinct rules before loading a model.
        info['expansion']=int(stalled)
        budget=min(3,len(pending))
        report(f'B{book} · harness skill · expand unseen rules before generation')
    if recipe is not None:
        pending=[item for item in pending if item.get('recipe')==recipe]
        budget=min(6,len(pending))
    if budget>0 and not any(t.get('useful') and t['key'] in pool and not seen(t['key']) for t in info['trials']):
        base,html,ref=(local.base,local.subset,local.subref) if local.base is not None else (local.rows,local.html,local.expected)
        report(f"B{book} · {info['defect']} · {len(pending)} candidates · {info['extra_count']} extra · tags {info['tags']}")
        for _ in range(min(budget,len(pending))):
            route=context=None
            choices=pending
            if chart is not None:
                selection=fish.route(chart,pending,rng)
                if selection is None:
                    break
                route,choices=selection
                context=(book,route['issue'],route['leaf'])
            item,forecasts=design.choose(info['defect'],choices,context)
            pending.remove(item)
            trial={k:v for k,v in item.items() if k!='code'}
            if route:
                trial['route']=route
            trial['forecast']=forecasts[item['family']]
            trial['operator']=design.operator(info['defect'],item,context)
            trial['alternatives']={k:v['priority'] for k,v in forecasts.items()}
            start=monotonic()
            fault=implementation.preflight(item['code'],[])
            if not fault:
                rows,fault=implementation.run(item['code'],html,'list')
            if fault:
                trial['error']=fault['error']
            else:
                trial.update(compare(base,rows,ref))
                if trial['same_keys'] and [tuple(r[:2]) for r in rows]==[t[:2] for t in ref]:
                    positions=[j for j,t in enumerate(local.expected) if local.base is None or t[0] in local.indices]
                    trial['fixed']=[positions[j] for j,t in enumerate(ref)
                                    if tuple(rows[j])==t and tuple(base[j])!=t][:10]
            trial['seconds']=round(monotonic()-start,4)
            info['trials'].append(trial)
            design.observe(book,parent,info)
            trial['posterior']=list(design.posterior(info['defect'],item['family'],context))
            if route:
                node=chart['nodes'][route['leaf']]
                if trial.get('error') not in TRANSIENT:
                    node['screens']=node.get('screens',0)+1
                    node['useful']=node.get('useful',0)+int(trial.get('useful',False))
                chart['last_route']=route
            report(f"Bayes · {trial['name']} · KG {trial['forecast']['kg']} · "+(trial.get('error') or
                   f"new {trial['new']} lost {trial['lost']} extra removed {trial['extras_removed']}"))
            if trial.get('solved') and trial.get('useful'):
                break
    remaining=pool.keys()-{t['key'] for t in info['trials']}
    info['remaining']=sum(not seen(k) and (chart is None or bool(fish.eligible(chart,pool[k]))) for k in remaining)
    eligible=[t for t in info['trials'] if t.get('useful') and t['key'] in pool and not seen(t['key'])]
    if not eligible:
        return info,None
    best=max(eligible,key=lambda t:(t['solved'],t['new'],t['missing_removed'],t['extras_removed']))
    if chart is not None:
        leaf=best.get('route',{}).get('leaf')
        if leaf not in fish.chances(chart):
            leaves=fish.eligible(chart,best)
            if not leaves:
                return info,None
            leaf=leaves[0]
        info['selected_leaf']=leaf
    info.update(selected_key=best['key'],selected=best['name'],helper=best['helper'],family=best['family'])
    return info,pool[best['key']]['code']


def brief(info):
    lines=[f"Defect {info['defect']}. Missing keys {info['missing_keys']}, surplus occurrences {info['extra_count']}. "
           f"Skipped candidate tags {info['tags']}. Preserve matching rows."]
    for e in info['extras'][:2]:
        lines.append(f"Surplus at {e['site']['path']} {e['features']}, inside missing text {e['overlap']}.")
    for t in info['trials']:
        lines.append(t['name']+' '+(t.get('error') or
            f"new {t['new']} lost {t['lost']} missing removed {t['missing_removed']} extras removed {t['extras_removed']}"))
    return '\n'.join(lines)[:1050]

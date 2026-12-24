"""Issue-led whole-parser repairs. The score ledger is the restart boundary."""
import ast
from collections import Counter,defaultdict
import copy
import importlib
import json
from pathlib import Path
import random
import sys
from time import monotonic

import diagnosis as fish
import warmup
import learning
from learning_trial import add_usage
import meta_trial as meta
from meta_memory import read,records
from mutation_tests import pages_from
import sim_trial as sim
import structural
import compact_dom
import continuation
import repair_design as design
import focused_value
import focused_patch as fp
import recovery
import plan_contract as contracts
import implementation as impl
import ast_repairs as library
import soup_feedback
import skill_session as skills
import hopper
from harness import Context
from harness.roles import policy_for, configure as configure_roles
from harness.config import load as load_runtime_config
from harness.prompts import apply_role_prompt
from harness.contracts import get_contract, planner_contract, test_spec_contract, validate as validate_contract
from harness.feedback import Inbox
from harness.circuit import CircuitBreaker

TEST_BRIEF = """Test specialist. Use a minimal synthetic fixture and one observable behavior.
Arrange invented HTML, act by calling extract, assert exact ordered rows. Cover a boundary
or failure, no book strings, no code or tools. Return pages as HTML strings wrapped in
<body> tags, and expected rows as objects with page (zero based), word and text."""
TOOLS = ['plan','tree','dom','css','code','previous','reports','tests','fishbone','sample','harness','peer',
         'skill','sim_search','test_query','boundaries','soup_tests']
PLAN_TOOLS = TOOLS+['add_bone','add_leaf']


def schema(fields):
    return dict(type='object',properties={k:(dict(type='string') if v is None else
        dict(type='string',enum=v)) for k,v in fields.items()},required=list(fields),additionalProperties=False)


def unpack(answer):
    try:
        obj = json.loads(answer)
        return obj if isinstance(obj,dict) else {}
    except (ValueError,RecursionError):
        return {}


def issue(row):
    if not row or row.get('error') or row.get('recall',0)<.95:
        return 'coverage'
    if row.get('precision',0)<.97:
        return 'extras'
    if row.get('exact_entries',0)<row.get('expected',1):
        return 'definitions'
    return 'order'


def rank(row):
    if not row or row.get('error'):
        return (-1,)
    return (int(row.get('passed',False)),row.get('exact_entries',0),
            row.get('recall',0),row.get('definition_f1',0),row.get('precision',0))


def surplus_regression(prior,row):
    # Older ledgers used distinct keys. Compare occurrence counts only.
    if not prior or row.get('passed') or not prior.get('exact_entries'):
        return False
    if row.get('exact_entries',0)>prior['exact_entries']:
        return False
    if not all('matched_occurrences' in r and 'returned' in r for r in (row,prior)):
        return False
    return (row['returned']-row['matched_occurrences'] >
            prior['returned']-prior['matched_occurrences'])


def summary(row):
    if not row:
        return 'No baseline'
    if row.get('error'):
        return str(row['error'])[:90]
    return (f"exact {row['exact_entries']}/{row['expected']}, keys "
            f"{row['correct_page_and_word']}, recall {row['recall']:.3f}, "
            f"precision {row['precision']:.3f}, definition F1 {row['definition_f1']:.3f}")


def fixture(obj):
    pages = pages_from(json.dumps(obj.get('pages')))
    rows = obj.get('rows')
    if not pages or not isinstance(rows,list) or not 1<=len(rows)<=8:
        return None
    expected = []
    for r in rows:
        if not isinstance(r,dict) or type(r.get('page'))!=int or not 0<=r['page']<len(pages):
            return None
        if not all(isinstance(r.get(k),str) and 0<len(r[k])<=250 for k in ('word','text')):
            return None
        expected.append([r['page'],r['word'],r['text']])
    return dict(pages=pages,expected=expected)


def run_test(case,code):
    if not code:
        return 'unavailable'
    rows = meta.trial.execute(code,case['pages'])
    if isinstance(rows,str):
        return 'error'
    return 'pass' if rows==case['expected'] else 'fail'


def test_pair(ask,title,claim,old,alpha,rng,existing):
    row_schema = schema(dict(word=None,text=None,page=None))
    row_schema['properties']['page'] = dict(type='integer',minimum=0,maximum=5)
    form = test_spec_contract()
    variants = [dict(existing)] if existing else []
    regenerate = rng.random()<alpha
    for index in range(len(variants),1+int(regenerate)):
        focus = 'edge case' if index else 'minimal example'
        obj = ask('test',TEST_BRIEF+f'\n{title}. {claim}. Design a fresh {focus}.',form,300)
        case = fixture(obj)
        if case and not any(c['pages']==case['pages'] for c in variants):
            variants.append(case)
    for case in variants:
        case.update(title=title,after='unavailable')
    return variants


def valid(code):
    try:
        body = ast.parse(code).body
        return bool(body) and all(isinstance(f,ast.FunctionDef) for f in body) and any(
            f.name=='extract' and len(f.args.args)==1 for f in body)
    except (SyntaxError,ValueError,RecursionError):
        return False


class Solver:
    def __init__(self,s):
        self.s = s
        runtime_path = s.config.get('runtime_config', 'harness.runtime.yaml')
        self.prompt_path = Path(s.config.get(
            'prompt_config', Path(__file__).resolve().with_name('harness.prompts.json')))
        try:
            self.runtime_config = load_runtime_config(runtime_path)
            configure_roles(self.runtime_config.get('roles', {}))
        except (FileNotFoundError, ValueError, RuntimeError):
            self.runtime_config = {}
        # Deterministic execution tools are loaded once per solver episode.
        # This keeps the migration boundary explicit without changing their
        # behavior or repeatedly constructing plugin state in inner loops.
        self.tool_context = Context()
        self.tool_context.plugin('plugins:preflight_plugin')
        self.tool_context.plugin('plugins:structural_plugin')
        self.preflight_tool = self.tool_context.get('preflight_plugin')
        self.structural_tool = self.tool_context.get('structural_plugin')
        self.focus=fp.Investigation(s.config)
        self.pause=''
        self.local_cache=None
        self.continuations={}
        self.design=design.Design(s.folder)
        self.screened=set()
        self.worker_failures=Counter()
        self.model_failures=Counter()
        self.tool_context.plugin('plugins:policy_plugin', {
            'models': s.models, 'seed': 17,
            'policy': 'sticky_hopper' if s.config.get('hopper') else 'graceful_hopper',
            'half_life': s.config.get('thompson_half_life', 30),
            'folder': str(s.folder),
        })
        self.tool_context.plugin('plugins:event_plugin',
                                 {'path': str(s.folder/'runtime-events.jsonl')})
        self.hopper = self.tool_context.get('policy_plugin')
        self.events = self.tool_context.get('event_plugin')
        self.tool_context.plugin('plugins:orchestration_plugin',
                                 {'folder': str(s.folder), 'events': self.events})
        self.orchestration = self.tool_context.get('orchestration_plugin')
        self.calibration=warmup.Calibration(s.folder)
        self.load_cost=Counter()
        self.working_cost=Counter()
        self.model_calls=Counter()
        self.archive = skills.Archive()
        self.tool_context.plugin('plugins:evidence_plugin', {'archive': self.archive})
        self.evidence_tool = self.tool_context.get('evidence_plugin')
        self.tool_context.plugin('plugins:fishbone_plugin')
        self.tool_context.plugin('plugins:skill_plugin')
        self.tool_context.plugin('plugins:compact_dom_plugin')
        self.fishbone_tool = self.tool_context.get('fishbone_plugin')
        self.skill_tool = self.tool_context.get('skill_plugin')
        self.dom_tool = self.tool_context.get('compact_dom_plugin')
        self.value = focused_value.Shadow(s.folder)
        self.dom_seen=set()
        self.dom_reports={}
        self.witness = defaultdict(dict)
        self.charts = {}
        self.reports = defaultdict(list)
        self.best = {}
        self.tests = {}
        self.visits = Counter()
        self.stale = Counter()
        self.last = {}
        self.seen = set()
        self.queue = []
        self.defects = fish.tree('Implementation')
        self.regressions = json.loads(read(s.folder/'issues'/'typeerror-regressions.json') or '[]')
        self.regression = {x['source']:x for x in self.regressions}
        self.synthetic = fish.tree('Synthetic regressions')
        for case in self.regressions:
            impl.record(self.synthetic,case['source'],case['fixture'],case['defect'],case['valid'],
                        'AST' if case['patched'] else 'unresolved')
        self.feedback = soup_feedback.Feedback()
        self.feedback_inbox = Inbox(s.folder/'harness-feedback.jsonl')
        self.circuit = CircuitBreaker()
        self.circuit_blocked = set()
        self.nine = {x['source']:x for x in json.loads(read(s.folder/'issues'/'ast-nine.json') or '[]')}
        self.pairs = {}
        self.covered = set()
        self.probes = defaultdict(set)
        self.trials = Counter()
        self.hits = Counter()
        self.cached = None
        self.harness = fish.tree('harness')
        self.model = None
        self.model_turns = 0
        self.earned,self.spent = Counter(),Counter()
        for r in records(s.folder/'scores.jsonl'):
            n = r['book']
            self.value.observe(r)
            if r.get('sha256') and not r.get('error'):
                self.seen.add((n,r['sha256']))
            if r.get('solve'):
                self.restore(r)
            else:
                self.index(r)
            if not r.get('solve') and r.get('expected') and not r.get('error') and rank(r)>rank(self.best.get(n)):
                if (s.folder/f"{r['id']}.code.txt").is_file():
                    self.best[n] = r

        if getattr(s,'config',{}).get('replay_rejected'):
            self.queue = [(row,code) for row,code,error in recovery.rejected(s.folder)
                          if not error and row['book'] not in s.winners]
            s.report(f'Queued {len(self.queue)} recovered parsers for reference scoring')

        if getattr(s,'config',{}).get('replay_typeerrors'):
            for row in records(s.folder/'scores.jsonl'):
                if (row['id'] in self.regression and row.get('error')=='TypeError'
                        and row['id'] not in self.covered and row['book'] not in s.winners):
                    saved = read(s.folder/f"{row['id']}.code.txt")
                    if saved and valid(saved):
                        self.queue.append((row,saved))
            self.queue.sort(key=lambda pair:pair[0]['book'])
            if not self.regressions:
                s.report('No frozen regression report available. Run replay_typeerrors.py in the original study.')
            s.report(f'Queued {len(self.queue)} recoveries including saved TypeErrors')

        if getattr(s,'config',{}).get('replay_ast'):
            if not self.nine:
                raise ValueError('Run replay_nine.py with a local model before replay-ast')
            for row in records(s.folder/'scores.jsonl'):
                if row['id'] in self.nine and row['id'] not in self.pairs and row.get('error')=='TypeError':
                    saved = read(s.folder/f"{row['id']}.code.txt")
                    if saved and valid(saved):
                        self.queue.append((row,saved))
            self.queue.sort(key=lambda pair:pair[0]['book'])
            s.report(f'Queued {len(self.queue)} candidates including AST choices')

    def hot_reload_from_patch(self, changed_files):
        """Adopt a compatible solve_mode.py edit without rebuilding solver state."""
        if 'solve_mode.py' not in set(changed_files or ()):
            return False, 'patch did not change solve_mode.py'
        module = sys.modules.get(__name__)
        if module is None:
            return False, 'solve_mode module is not registered'
        old_type = type(self)
        try:
            new_module = importlib.reload(module)
            new_type = getattr(new_module, 'Solver')
            if (old_type.__basicsize__ != new_type.__basicsize__
                    or old_type.__itemsize__ != new_type.__itemsize__):
                return False, 'solver object layout changed; live state cannot be preserved'
            self.__class__ = new_type
        except Exception as exc:
            return False, f'{type(exc).__name__}: {str(exc)[:240]}'
        return True, 'reloaded solve_mode.Solver methods with live state preserved'

    def index(self,r):
        self.archive.observe(r)
        for side in ('first','last'):
            if (r.get('checks') or {}).get(side+'_ok') and not r.get('error'):
                best = self.witness[r['book']].get(side)
                if not best or rank(r)>rank(best):
                    self.witness[r['book']][side] = r

    def restore(self,r):
        # Keep the historical ledger intact, but don't teach an old false verdict.
        review=r.get('review') or {}
        if (not r.get('passed') and r.get('expected') and not r.get('error')
                and review.get('conclusion') and not review['conclusion'].startswith('Unsolved.')):
            checked=continuation.review(r,r.get('checks') or {},review)
            if review['conclusion'] not in checked['conclusion']:
                card=r['solve']
                report=card['report'].split(' | ')[0]+' | '+checked['conclusion']+' | '+checked['fix']
                r=dict(r,review=checked,solve=dict(card,report=report))
        self.index(r)
        n,card = r['book'],r['solve']
        self.hopper.observe(r.get('model'), r.get('improvement',0)>0, r.get('seconds',0))
        if (r.get('error')=='invalid parser' and
                card.get('pipeline',{}).get('rejection') in ('incomplete helper','incomplete repair')):
            self.model_failures[n,r.get('model')] += 1
        elif r.get('passed'):
            self.model_failures[n,r.get('model')] = 0
        incumbent=self.best.get(n)
        if (card['accepted'] and card.get('investigation') and incumbent and
                card.get('parent')==incumbent['id'] and surplus_regression(incumbent,r)):
            self.s.report(f"B{n} · skipping historical promotion #{r['id']} · surplus regression · retaining #{incumbent['id']}")
            card=dict(card,accepted=False,investigation=dict(card['investigation'],decision='surplus regression'))
            r=dict(r,solve=card)
        self.focus.observe(r)
        investigation=card.get('investigation',{})
        if investigation.get('continuation'):
            self.design.observe(n,card.get('parent'),investigation['continuation'])
        if investigation.get('continuation',{}).get('version')==design.VERSION:
            lab=investigation['continuation']
            self.continuations[card['parent']]=lab
            if card['accepted'] and r['policy'].endswith(' mutation'):
                for trial in lab['trials']:
                    recipe=trial.get('recipe')
                    if (trial['key']==lab.get('selected_key') and design.ops.valid(recipe)
                            and recipe not in self.design.recipes):
                        self.design.recipes.append(recipe)
            if r['policy'].endswith(' mutation'):
                identity=(n,r['sha256'])
                if r.get('error') in design.TRANSIENT:
                    self.worker_failures[identity]+=1
                if r.get('error') not in design.TRANSIENT or self.worker_failures[identity]>=2:
                    self.screened.add(identity)
        if r['id'] in self.regression and 'runtime' not in card:
            defect=self.regression[r['id']]['defect']
            self.feedback.observe(dict(r,policy='historical coder',solve=dict(card,runtime=[dict(defect=defect)])))
        else:
            self.feedback.observe(r)
        if card.get('dom_version'):
            self.dom_seen.add(n)
            if n not in self.dom_reports:
                saved=read(self.s.folder/'issues'/f'B{n}.dom.json')
                if saved:
                    self.dom_reports[n]=json.loads(saved)
        if card.get('replay_of') in self.nine and r['id']==self.nine[card['replay_of']]['prior']:
            self.nine[card['replay_of']]['oldTokens']=card['pipeline'].get('repair_tokens',0)
        if card.get('ast_trial'):
            self.pairs[card['replay_of']]=dict(id=r['id'],scored='error' not in r,returned=r.get('returned',0),
                exact=r.get('exact_entries',0),gain=card['exact_gain'],error=r.get('error'))
        impl.update(self.defects,r)
        if card.get('replay_of'):
            self.covered.add(card['replay_of'])
        for q in card['requests']:
            if q['tool']=='css':
                self.probes[n].add(q['argument'])
        # Rebuild pre-fix counts once per snapshot using only measured outcomes.
        if not r.get('error') and not card.get('replay_of'):
            self.trials[card['title']] += 1
            self.hits[card['title']] += int(card['accepted'])
        if 'pipeline' not in card:
            for name,chart in card['charts'].items():
                for key,node in chart['nodes'].items():
                    title = f'B{n}/{name}/{key}'
                    node.update(tries=self.trials[title],gains=self.hits[title])
                    if not node['tries']:
                        node.pop('report',None)
        self.charts[n] = card['charts']
        self.harness = card['harness']
        self.reports[n].append(card['report'])
        self.calibration.observe(r)
        if card['calls']:
            m = r['model']
            load=r.get('load_seconds',0)
            self.load_cost[m]=max(self.load_cost[m],load)
            self.working_cost[m]+=max(0,r['seconds']-load)
            self.model_calls[m]+=1
            self.model_turns = self.model_turns+1 if self.model==m else 1
            self.model = m
            self.earned[m] += (r['credit'] if r['policy']!='structure template' else 0)
            self.spent[m] += r['seconds']
        self.visits[n] += 1
        self.last[n] = r['id']
        self.stale[n] = 0 if card['accepted'] else self.stale[n]+1
        if not r.get('error'):
            self.seen.add((n,r['sha256']))
        if card['accepted'] and (rank(r)>rank(self.best.get(n)) or
                (card.get('investigation') and card.get('parent')==self.best.get(n,{}).get('id'))):
            self.best[n] = r
        verified = [case for case in card['tests'] if not case.get('advisory')
                    and (case['after']=='pass' or case['before']=='pass')]
        if verified:
            self.tests[card['title']] = max(verified,key=lambda c:
                (c['before']=='fail' and c['after']=='pass',c['before']!=c['after']))

    def choose(self):
        s = self.s
        pending = [int(k) for k in s.config['sources'] if int(k) not in s.winners and int(k) not in s.bad]
        if self.focus.enabled:
            selected=self.focus.select(pending,self.best,s.config['solve'])
            if not selected:
                self.pause=self.focus.stop
            return selected
        if not pending:
            return None
        focus = s.config['solve']
        if focus in pending and self.visits[focus]<6:
            return focus
        if s.cached in pending and s.cached!=focus and self.visits[s.cached]%4 and self.stale[s.cached]<4:
            return s.cached
        def priority(n):
            r = self.best.get(n,{})
            return self.last.get(n,0),-r.get('exact_entries',0)/max(1,r.get('expected',0)),n
        return min(pending,key=priority)

    def block_size(self,model):
        # Amortize observed cold loads over about 9x as much useful work.
        # Cap the block so an unproductive model cannot monopolize rotation.
        import math
        typical=self.working_cost[model]/max(1,self.model_calls[model])
        return min(12,max(4,math.ceil(9*self.load_cost[model]/max(1,typical))))

    def branch_state(self,n):
        if self.focus.enabled:
            return self.focus.branch,self.focus.stale
        # Rotation carries an independent stagnation counter for each book.
        return divmod(self.stale[n],3)

    def attempt(self,log,events):
        s = self.s
        replay = self.queue[0] if self.queue and not self.focus.enabled else None
        n = replay[0]['book'] if replay else self.choose()
        if n is None:
            return False
        i = s.turn+1
        start,executions = monotonic(),meta.trial.executions
        s.book(n)
        if self.cached!=n:
            self.structure = self.structural_tool.structure(s.current_pages,s.task[1])
            self.landmarks = self.structural_tool.landmarks(s.current_pages,s.task[1])
            if n not in self.dom_reports:
                self.dom_reports[n]=self.dom_tool.scan(s.current_pages,s.task[1])
            self.dom = self.dom_reports[n]
            self.cached = n
        rng = random.Random(i+1515)
        branch,stalled=self.branch_state(n)
        prior = self.best.get(n)
        old = read(s.folder/f"{prior['id']}.code.txt") if prior else ''
        local=None
        trace={}
        if self.focus.enabled or (not replay and prior and old):
            trace=dict(id=self.focus.id if self.focus.enabled else None,reason=self.focus.reason or 'rotation',schema=3,
                       next_probe='Compare a failing label path and its passing neighbor. Check text spacing and boundaries.')
            if prior and not old:
                self.pause='Missing incumbent. No model calls made.'
                return False
            if old:
                try:
                    if not self.local_cache or self.local_cache[0]!=prior['id']:
                        self.local_cache=(prior['id'],fp.Local(old,prior,s.current_pages,s.task,self.focus.stale))
                    local=self.local_cache[1]
                except (ValueError,SyntaxError) as exc:
                    reason=str(exc) if isinstance(exc,fp.ReplayFailure) else type(exc).__name__
                    s.report(f"B{n} · incumbent #{prior['id']} replay failed · {reason}")
                    if not self.focus.enabled:
                        s.bad.add(n)
                        s.report(f'B{n} · incumbent replay failed · skipping for this rotation session')
                        return True
                    self.pause=f"Incumbent #{prior['id']} replay failed · {reason}. No generation attempted."
                    return False
                if local.targets:
                    local.target=local.targets[branch%len(local.targets)]
                prior=dict(prior,**local.score)
                prior['checks']=meta.tests(local.rows,s.task[1],prior)
                trace.update(cases=local.evidence,helper=local.target,subset=local.base is not None,
                             target_count=len(local.targets),clusters=dict(local.clusters))

        charts=copy.deepcopy(self.charts.get(n,{}))
        lab=mutation=None
        if local:
            def tried(k):
                return (n,k) in self.seen or (n,k) in self.screened
            planner=copy.deepcopy(self.design)
            previous=self.continuations.get(prior['id'])
            if not previous or previous.get('version')!=design.VERSION:
                previous=design.diagnose(local,s.current_pages)
            symptom={'boundary':'definitions','text':'definitions','coverage':'coverage',
                     'extras':'extras','order':'order','continuation':'definitions'}[previous['defect']]
            chart=charts.setdefault(symptom,fish.tree(symptom))
            chart['resolved']=False
            lab,mutation=design.experiment(local,s.current_pages,tried,s.report,planner,n,
                                        prior['id'],previous,chart=chart,rng=rng,limit=24 if self.focus.enabled else design.LIMIT,
                                        stalled=self.stale[n]//3)
            trace['continuation']=lab
            trace['next_probe']='Compare surplus labels and skipped nodes with controls using dom gaps.'
            order={'boundary':['headword','blocks','definition','accept_entry'],
                   'coverage':['blocks','headword'],'extras':['accept_entry','headword'],
                   'continuation':['blocks','definition'],'text':['definition','normalize']}.get(lab['defect'],[])
            local.targets=[k for k in dict.fromkeys(order+local.targets) if k in local.targets]
            local.target=lab.get('helper') if mutation else (
                local.targets[branch%len(local.targets)] if local.targets else None)
            trace.update(helper=local.target,target_count=len(local.targets))
        if local:
            s.report(f"Focus B{n} · {self.focus.reason} · parent #{prior['id']} · {local.target} · {len(local.errors)} unmatched")
        baseline = (prior or {}).get('checks') or {}
        missing = [k for k in ('first','last') if not baseline.get(k+'_ok')]
        target = missing[self.visits[n]%len(missing)] if missing else 'preserve both'
        boundary = (f"Subtask: {target} ordered endpoint. Recover complete first and last entries. "
                    +str({k:baseline.get(k,'exact' if baseline.get(k+'_ok') else 'unchecked or failed')
                          for k in ('first','last')})+' '+json.dumps(self.landmarks))
        if local and local.target:
            target=local.target
            boundary=('Repair '+target+'. Preserve all passing controls and endpoints. Anonymous differences '+
                      json.dumps(local.evidence,ensure_ascii=False)[:1500]+' Previous outcomes '+str(self.focus.last))
        if lab:
            boundary=design.brief(lab)+'\n'+boundary
        if not lab:
            symptom=issue(prior)
        harness = copy.deepcopy(self.harness)
        primary = symptom
        subissues = [c for c in charts.values() if c.get('parent') and not c['resolved']]
        if not lab and subissues and self.visits[n]%3==2:
            symptom = min(subissues,key=lambda c:sum(v['tries'] for v in c['nodes'].values()))['issue']
        chart = charts.setdefault(symptom,fish.tree(symptom))
        chart['resolved'] = False
        if not fish.chances(chart):
            self.fishbone_tool.add(chart,'Check an untested layout')
        leaf = lab.get('selected_leaf') if mutation else fish.explore(chart,rng)
        rollback = copy.deepcopy(charts)
        original_leaf = leaf
        pipeline = dict(plan=False,repair=False,growth='none',guides=[])
        growth_allowed = fish.growth_ready(chart)
        ast_trial = bool(replay and s.config.get('replay_ast') and replay[0]['id'] in self.nine)
        nudge = None
        if replay:
            source, recovered = replay
            s.report(f"#{i} · B{n} · replay #{source['id']}")
        # Block calls on the same loaded model. Prefer productive models per second.
        model_order = sorted(s.models,key=lambda m:('qwen2.5-coder' not in m,'ornith' not in m,'9b' not in m))
        if self.focus.enabled and s.config.get('focus_model'):
            model=s.config['focus_model']
        elif (self.model in model_order and self.model_turns<self.block_size(self.model)
              and self.model_failures[n,self.model] < 3):
            model = self.model
        else:
            pool = [m for m in model_order if m!=self.model] or model_order
            blocked = {m for m in pool if self.model_failures[n,m] >= 3}
            if blocked and len(blocked) < len(pool):
                pool = [m for m in pool if m not in blocked]
                s.report(f'B{n} · circuit breaker · paused '+', '.join(sorted(blocked))+
                         ' after three incomplete-helper failures')
            def yield_rate(m):
                if s.config.get('warmup'):
                    forecast=self.calibration.forecast(m)
                    seconds=(forecast['seconds'] or 1)+(forecast['switch'] or 0)/self.block_size(m)
                    return forecast['probability']/seconds
                return (self.earned[m]+.02)/(self.spent[m]+60)
            model = max(pool,key=yield_rate)
        if s.config.get('hopper') and not replay and not s.config.get('focus_model'):
            model = self.hopper.choose(model_order,
                                       self.calibration.forecast if s.config.get('warmup') else None,
                                       current=self.model)
        if replay:
            model = source['model']
        usage = Counter(prompt_eval_count=0,eval_count=0,calls=0)
        calls = []
        session = skills.Session(s.config.get('evidence_budget',1200))
        model_info={}
        def call(role,prompt,form,limit,temperature=.25):
            if (s.folder/'STOP').exists():
                raise KeyboardInterrupt
            planning = role in {'planner','test','harness','mutation inventor','runtime specialist'}
            candidates = list(s.models)
            thinking_model = s.config.get('thinking_model')
            if thinking_model in candidates and planning:
                candidates = [thinking_model]
            call_model = model
            if s.config.get('hopper') or (planning and thinking_model):
                call_model = self.hopper.choose(candidates,
                    self.calibration.forecast if s.config.get('warmup') else None,
                    current=model)
            think = True if planning and (s.config.get('hopper') or thinking_model) else None
            if not model_info and not replay:
                cal=self.calibration
                if s.config.get('warmup'):
                    offset=len(cal.samples.get(call_model,[]))
                    cal.run(call_model,sim.generate,meta.save,s.report,lambda:(s.folder/'STOP').exists())
                    fresh=cal.samples[call_model][offset:]
                    if fresh:
                        model_info['warmup_cost']={k:sum(x[k] for x in fresh) for k in ('input','output','load','seconds')}
                        for probe in fresh:
                            add_usage(usage,dict(prompt_eval_count=probe['input'],eval_count=probe['output'],
                                                load_duration=round(probe['load']*1e9),total_duration=round(probe['seconds']*1e9)))
                model_info['forecast']=cal.forecast(call_model)
            s.report(f'#{i} · B{n} · {call_model} · {role}')
            meter = (f'Evidence units {session.left}/{session.allowance}. '
                     f'Current estimate {skills.units(prompt)} input units. Prior input tokens {usage["prompt_eval_count"]}. Be concise.\n')
            prompt = meter+prompt
            prompt, prompt_meta = apply_role_prompt(
                role, prompt, self.prompt_path)
            started=monotonic()
            role_policy = policy_for(role, limit=limit, temperature=temperature,
                                     thinking=think, structured=form is not None)
            self.tool_context.plugin('plugins:role_plugin', {
                'model': call_model, 'role': role, 'limit': role_policy.limit,
                'temperature': role_policy.temperature, 'think': role_policy.thinking,
                'validate': role_policy.structured,
                'contract_retries': (self.runtime_config.get('recovery', {}).get('contract_retries', 1)
                                     if role_policy.structured else 0),
                'contract_backoff': self.runtime_config.get('recovery', {}).get('contract_backoff', .25),
                'remaining_budget': session.left,
                'allowed_tools': role_policy.tools}, name='active_agent_role')
            self.orchestration.event('agent_call', role=role, model=call_model,
                             structured=role_policy.structured,
                             allowed_tools=list(role_policy.tools), limit=role_policy.limit,
                             prompt_version=prompt_meta['prompt_version'],
                             prompt_hash=prompt_meta['prompt_hash'],
                             prompt_override_active=prompt_meta['prompt_override_active'],
                             prompt_config_error=prompt_meta.get('prompt_config_error'),
                             source_attempt=i)
            role_tool = self.tool_context.get('active_agent_role')
            answer,u = role_tool.generate(prompt, seed=150000+i*32+len(calls), schema=form)
            # parser_trial.request currently sends num_ctx=4096 for every Ollama call.
            context_window = 4096
            input_tokens = u.get('prompt_eval_count')
            context_saturated = (isinstance(input_tokens, (int, float)) and context_window > 0
                                 and input_tokens >= context_window * .95)
            self.orchestration.event('agent_result', role=role, model=call_model,
                             tokens=u.get('eval_count', 0), input_tokens=u.get('prompt_eval_count', 0),
                             contract_failures=u.get('contract_failures', 0), source_attempt=i)
            add_usage(usage,u)
            calls.append(dict(role=role,model=call_model,thinking=think,allowed_tools=list(role_policy.tools),
                              preview=prompt[:480],preview_clipped=len(prompt)>480,
                              prompt_version=prompt_meta['prompt_version'],
                              prompt_hash=prompt_meta['prompt_hash'],
                              schema_version=2,stop=u.get('done_reason'),limit=limit,tokens=u.get('eval_count',0),input_tokens=u.get('prompt_eval_count',0),
                              estimated_input=skills.units(prompt),remaining=session.left,
                              context_window=context_window,context_saturated=context_saturated))
            if s.config.get('hopper'):
                self.hopper.observe(call_model, bool(answer.strip()) and (form is None or bool(unpack(answer))),
                                    monotonic()-started, switched=call_model!=model)
            return answer
        def ask(role,prompt,form,limit):
            obj = unpack(call(role,prompt,form,limit))
            return {k:v for k,v in obj.items() if isinstance(v,str) or
                    (role=='test' and k in ('pages','rows') and isinstance(v,list))}
        def context():
            hint = self.circuit.hint(n) if n in self.circuit_blocked else ''
            return (f'Book {n}. Current {summary(prior)}. Issue {symptom}. '
                    + (('\nCIRCUIT BREAKER: '+hint) if hint else '') +
                    boundary+'\nChecks '+str(baseline)[:245]+' '
                    'Coverage means expected page/headword pairs are absent. '
                    'Fishbone counts show retained gains / evaluated tries.\n'
                    +self.dom_tool.brief(self.dom)+'\n'+self.fishbone_tool.mermaid(chart,True)+'\nStructural evidence '+json.dumps(self.structure)[:780]
                    +'\nPrior conclusions '+str(self.reports[n][-2:])[-650:]
                    +'\nHarness evidence '+str([v['report'] for v in harness['nodes'].values()
                        if v.get('book')==n and v.get('closed')][-2:])[:500])
        responses = session.history
        def tool(name,arg):
            if name=='soup_tests':
                return self.feedback.query(model,arg.strip())
            if name=='dom':
                if lab and arg.startswith('gaps'):
                    offset=arg.split()[-1]
                    idx=int(offset) if offset.isdecimal() and len(offset)<4 else 0
                    return lab['pairs'][idx:idx+1]
                return self.dom_tool.detail(self.dom,arg)
            if name=='css':
                if any(t in arg for t in ('.c','nth-','body','other')):
                    return self.dom_tool.selector(s.current_pages,s.task[1],arg)
                return self.structural_tool.probe(s.current_pages,s.task[1],arg)
            if name=='tree':
                return self.structure
            if name=='code':
                if arg.strip('#').isdecimal() and len(arg)<12:
                    return read(s.folder/f"{int(arg.strip('#'))}.code.txt")[:2200]
                return old[:2200]
            if name=='boundaries':
                witness = self.witness[n].get(arg)
                if witness:
                    return boundary+f" Witness #{witness['id']}\n"+read(s.folder/f"{witness['id']}.code.txt")
                return boundary
            if name=='sim_search':
                return self.evidence_tool.search(arg,n,symptom,leaf,model,i)
            if name=='test_query':
                return self.evidence_tool.tests(arg,n,symptom,leaf)
            if name=='previous':
                return read(s.folder/f"{self.last.get(n,0)}.code.txt")[:2000]
            if name=='reports':
                return self.reports[n][-4:]
            if name=='tests':
                return [v for k,v in self.tests.items() if k.startswith(f'B{n}/')][-2:]
            if name=='fishbone':
                if arg=='full' or arg.startswith('full '):
                    page = arg[5:].strip()
                    offset = (max(1,int(page))-1)*1500 if page.isdecimal() else 0
                    return self.fishbone_tool.mermaid(chart)[offset:offset+1500]
                return self.fishbone_tool.mermaid(charts.get(arg,chart))
            if name=='sample':
                return self.fishbone_tool.sample(chart,arg,rng)
            if name in ('add_bone','add_leaf'):
                if not growth_allowed or pipeline['growth']=='added':
                    pipeline['deferred'] = arg
                    return {'error':'Test existing leaves first'}
                parent,_,label = arg.partition(' ')
                if name=='add_leaf' and parent not in chart['nodes']:
                    return {'error':'Unknown parent'}
                key = self.fishbone_tool.add(chart,label,parent) if name=='add_leaf' else self.fishbone_tool.add(chart,arg)
                if key:
                    pipeline['growth']='added'
                return {'leaf':key} if key else {'error':'Invalid label'}
            if name=='peer':
                if arg.isdecimal() and len(arg)<=4 and int(arg) in self.best:
                    peer = self.best[int(arg)]
                    return summary(peer)+' '+read(s.folder/f"{peer['id']}.code.txt")[:1300]
                return [v[-1] for k,v in self.reports.items() if k!=n and v][-3:]
            return self.fishbone_tool.mermaid(harness,True)

        code = ''
        pair = self.dom_tool.pair_candidate(self.dom)
        if not replay and not local and (not self.visits[n] or (pair and n not in self.dom_seen)):
            import function_edits
            pages,expected = function_edits.sample(s.task)
            sample_task = pages,expected,sim.words(expected)
            options = []
            candidates = [pair] if pair else []
            if not self.visits[n]:
                candidates.extend(self.structural_tool.alternatives(self.structure))
            for candidate in candidates:
                if (n,sim.fingerprint(candidate)) in self.seen:
                    continue
                if self.preflight_tool.preflight(candidate,[]):
                    continue
                score,_ = meta.evaluate(candidate,sample_task)
                if score.get('correct_page_and_word'):
                    options.append((rank(score),candidate))
                if score['passed']:
                    break
            if options:
                code = max(options,key=lambda pair:pair[0])[1]
        # A stalled parent must supply a new experiment before another coding block.
        invention=None
        if (local and not replay and not mutation and self.stale[n]>=3 and not lab.get('remaining') and
                (self.stale[n]%3==0 or 'inventions' not in lab)):
            fields=design.ops.fields(local,lab)
            pairs=design.ops.fresh_pairs(fields,lab)
            if pairs:
                pipeline['guides'].append('harness_solving')
                rule=ask('mutation inventor',self.skill_tool.get('harness_solving')+'\n'+design.ops.prompt(local,lab),schema(fields),128)
                before=len(lab['trials'])
                invention=dict(status='invalid',tested=0)
                if design.ops.valid(rule) and set(rule)==set(fields):
                    pair=(rule['first'],rule['second'])
                    if pair not in pairs and pair[::-1] not in pairs:
                        first,second=rng.choice(pairs)
                        invention['repeated']=rule
                        rule=dict(rule,first=first,second=second)
                        s.report(f'#{i} · repeated inventor pair · trying {first} + {second}')
                    lab,mutation=design.experiment(local,s.current_pages,tried,s.report,planner,n,
                                                   prior['id'],lab,recipe=rule,chart=chart,rng=rng)
                    count=len(lab['trials'])-before
                    invention.update(rule=rule,tested=count,status='selected' if mutation else
                                     'no gain' if count else 'duplicate or incompatible')
                lab['inventions']=lab.get('inventions',0)+1
        if invention:
            trace.update(continuation=lab,invention=invention)
            if mutation:
                leaf=original_leaf=lab['selected_leaf']
                rollback=copy.deepcopy(charts)
                local.target=lab['helper']
                trace['helper']=local.target
            else:
                trace.update(action='probe',probe_result='Mutation invention '+invention['status'],
                             next_probe='Inspect alternative markers or a different normalization scope')
            s.report(f"#{i} · inventor · {invention['status']} · {invention['tested']} screens")
        plan = {}
        variants = []
        test_text = ''
        if replay:
            role = 'replay'
            code = recovered
            plan = dict(edit='Recovered candidate',source=source['id'])
        elif mutation:
            role=lab['family']+' mutation'
            code=mutation
            plan=dict(edit=lab['selected'],prediction='Improve '+lab['defect']+' without losing controls')
            variants,_=contracts.prepare(dict(layout='rows'),[],f'B{n}/{symptom}/{leaf}',old)
            trace['prediction']=plan['prediction']
        elif invention:
            role='probe'
            plan=dict(edit='mutation invention',result=invention)
            code=old
        elif code:
            role = 'structure template'
            leaf = self.fishbone_tool.add(chart,'Alternating paragraph classes identify word and definition' if code==pair
                            else 'Repeated label and definition structure matches reference keys')
            plan = dict(claim=chart['nodes'][leaf]['label'],prediction='More exact pairs',edit=role)
        else:
            extra = 'test_query' if self.tests.get(f'B{n}/{symptom}/{leaf}') else (
                'sim_search' if self.stale[n]%2 else 'fishbone')
            pipeline['guides'] = ['planning',extra,'beautifulsoup']
            if (self.stale[n]>=3 or self.focus.stale) and session.left>=50:
                paths = [v['css'] for v in self.dom['patterns'] if v['period']>1 and 'other' not in v['css'] and len(v['css'])<90]+[v['css'] for v in self.structure['aligned']]+['div > p','p > span','p > b','dt','p > a','h2','li','p']
                selector = next((path for path in paths if path not in self.probes[n]),None)
                if selector:
                    session.request('css',selector,tool)
                    pipeline['probe'] = selector
            guides = '\n'.join(self.skill_tool.get(k) for k in pipeline['guides'][:2])
            if self.stale[n]>=3:
                guides+='\nFor a stalled investigation request skill harness_solving.'
            guides+=f'\nActive issue {symptom}, leaf {leaf}. Use sim_search with an empty argument for this issue.'
            if lab:
                guides+=' Use dom gaps 0 for a failure and its control. Preserve all working endpoints.'
                if local.target:
                    guides+=' Plan only a change to '+local.target+'.'
            guides += '\nUse soup_tests with an empty argument for your API fishbone or a leaf ID for a test.'
            fields = dict(tool=PLAN_TOOLS,argument=None,leaf=None,drop=None,complaint=None,prediction=None,
                          layout=['rows',*contracts.LAYOUTS],api=list(contracts.API))
            for step in range(s.config['plan_requests']+1):
                fields['tool'] = list(PLAN_TOOLS) if step<s.config['plan_requests'] and session.left>=20 else ['plan']
                if local and local.target:
                    fields['tool'].append('abstain')
                form = planner_contract(fields['tool'], ['rows',*contracts.LAYOUTS], list(contracts.API))
                for key,limit in [('argument',120),('leaf',8),('drop',20)]:
                    form['properties'][key]['maxLength'] = limit
                plan = ask('planner',context()+'\n'+guides+'\nEvidence '+session.render(1700)+
                    f'\nSuggested leaf {leaf}. Pick one tool or plan. For plan put the edit and predicted check '
                    'in argument (one short sentence). Choose a test layout supported by observed paths '
                    '(rows for unknown, term dt/dd, inline p>b, sibling p>span then p, container div>p, heading h2 then p). '
                    'Pick the API example the coder should follow. Otherwise supply only the query. '
                    'Use a leaf ID. State a falsifiable prediction. Put missing evidence in complaint. '
                    'Drop evidence IDs in drop or leave empty. If abstain is offered, supply a CSS probe in argument. CSS example: div > p.',
                    form,180)
                session.edit(plan.get('drop',''))
                if plan.get('tool') not in fields['tool'] or plan['tool'] in ('plan','abstain'):
                    break
                arg = plan.get('argument','')[:90]
                reply = session.request(plan['tool'],arg,tool)
                if reply is None:
                    continue
                if plan['tool'] in ('sample','add_leaf','add_bone'):
                    picked = unpack(reply).get('leaf')
                    if picked in fish.chances(chart):
                        leaf = picked
            pipeline['plan'] = plan.get('tool')=='plan' and bool((plan.get('argument') or plan.get('edit','')).strip())
            abstain=plan.get('tool')=='abstain'
            if abstain:
                query=plan.get('argument','')[:90]
                trace['next_probe']=query
                trace['probe_result']=session.request('css',query,tool)
                trace['action']='probe'
                plan['edit']='abstain'
            elif pipeline['plan']:
                plan['edit'] = plan.get('argument') or plan.get('edit')
            else:
                edit=(f"Repair {lab['defect']} with a change to {local.target or 'extract'}. Preserve matching rows." if lab else
                      f'Check {target} against structural paths and fix the selected hypothesis.')
                plan=dict(edit=edit,fallback=True)
            if plan.get('leaf') in fish.chances(chart):
                leaf = plan['leaf']
            elif plan.get('leaf') in chart['nodes']:
                leaf = self.fishbone_tool.sample(chart,plan['leaf'],rng).get('leaf',leaf)
            elif plan.get('leaf')=='new' and growth_allowed:
                leaf = self.fishbone_tool.add(chart,plan.get('claim','')) or leaf
            if leaf not in fish.chances(chart):
                leaf = self.fishbone_tool.sample(chart,leaf,rng).get('leaf') or self.fishbone_tool.pick(chart,rng)
            chart['active'] = leaf
            title = f'B{n}/{symptom}/{leaf}'
            claim = chart['nodes'][leaf]['label']
            plan.update(leaf=leaf,hypothesis=claim,target=target)
            plan.pop('argument',None)
            layout=plan.get('layout','rows')
            hint=claim+' '+plan.get('edit','')+' Check endpoint '+target
            if layout in contracts.LAYOUTS and not abstain:
                hint+=' Use this HTML pattern with fresh words: '+contracts.LAYOUTS[layout][0]
                variants = test_pair(ask,title,hint,old,s.config['test_alpha'],rng,self.tests.get(title))
            variants,rejected = contracts.prepare(plan,variants,title,old)
            contracts.certify(variants,s.current_pages,s.task[1],bool(old))
            test_text='\n'.join('```python\n'+contracts.block(v)+'\n```' for v in variants)
            pipeline['contract']=dict(layout=variants[0]['layout'],api=variants[0]['api'],rejected=rejected,
                                      before=[v['before'] for v in variants],block=test_text)
            s.report(f"#{i} · mock passed · {layout} · {rejected} unverified tests discarded")
            deep = self.stale[n]>=2 or len(old)>2100
            role = 'deep coder' if deep else 'fast coder'
            handoff = ' '.join(self.reports[n][-1:])[-410:]
            prompt = (meta.trial.TASK.split('Return only a complete fenced')[0]+'\n'+context()[:2050]+
                      '\n'+self.skill_tool.get('beautifulsoup')+'\nPlan '+json.dumps(plan)[:800]+'\nActive '+claim+
                      '\nPrevious SIM '+handoff+'\nVerified contract. Implement extract only, never copy tests.\n'+
                      test_text+'\nIncumbent:\n'+old[:max(1100,3300-len(test_text))]+
                      '\nReturn bare Python functions only. No imports or fences. BeautifulSoup, Tag, re and bs4 already exist. Use BeautifulSoup CSS selectors. '
                      'Fix interacting functions together if needed. Never copy fixture values.')
            limit = 1100 if deep else 640
            # Keep the task, plan and incumbent ahead of optional evidence.
            room = max(0,min(2020,3*(4096-limit-180)-len(prompt.encode())))
            nudge = self.feedback.suggest(model,room//3)
            if nudge:
                addition = '\nPrior issue '+nudge['defect']+'\n'+nudge['text']
                if len(addition.encode())<=room:
                    prompt += addition
                    room -= len(addition.encode())
                else:
                    nudge = None
            evidence = session.render(room,for_code=True)
            if evidence:
                prompt = prompt.replace('\nPrevious SIM ', '\nEvidence '+evidence+'\nPrevious SIM ',1)
            if local and local.target:
                role='local coder'
                # Small models usually fit a helper in 560 tokens. Larger
                # models tend to explain before emitting code, so give them
                # enough room to finish the function rather than guaranteeing
                # a truncated, unparsable patch.
                limit=1100 if model in ('qwen3.8:27b','qwen3-coder:30b','gemma4:26b') else 560
                evidence=session.render(1350,for_code=True)
                trace['prediction']=plan.get('prediction') or plan.get('edit')
                if stalled:
                    trace['intervention']='alternate evidence and higher temperature'
                    handoff+=' Probe a different failure mechanism. Avoid the previous implementation.'
                trace['helper_source']=ast.get_source_segment(old,local.functions[local.target])[:2400]
                prompt=(local.prompt()+('\nMeasured mutations '+design.brief(lab) if lab else '')+'\nPlan '+json.dumps(plan)[:750]+'\nPrevious SIM '+handoff+
                        '\nRecent failed approaches '+str(self.focus.last)+'\nEvidence '+evidence+
                        '\nDriver checks (do not copy):\n'+test_text[:850]+
                        '\nReturn only def '+local.target+' with its original signature.')
            pipeline['evidence_ids']=[k for k in session.active if any(line.startswith(k+' ') for line in evidence.splitlines())]
            pipeline['prompt_sections']=dict(plan=json.dumps(plan)[:750],evidence=evidence[:1350],
                     evidence_clipped=len(evidence)>1350,contract=test_text[:850],contract_clipped=len(test_text)>850)
            pipeline['parent_clipped']=bool(old and not (local and local.target) and len(old)>max(1100,3300-len(test_text)))
            if abstain:
                raw=''
                role='probe'
            else:
                raw = call(role,prompt,None,limit,.25+.15*stalled)
            if local and local.target:
                code=fp.patch(old,local.target,raw) or ''
                diagnostic='abstained for probe' if abstain else None if code else 'invalid helper'
            else:
                code,diagnostic = recovery.normalize(raw)
            pipeline['truncated'] = calls[-1]['stop']=='length' or calls[-1]['tokens']>=limit
            if local and local.target:
                if pipeline['truncated'] and not abstain:
                    diagnostic='incomplete helper'
                if diagnostic and not abstain:
                    pipeline.update(repair=True,diagnostic=diagnostic)
                    repair_limit = 1100 if model in ('qwen3.8:27b','qwen3-coder:30b','gemma4:26b') else 850
                    fix = call('implementation recovery',
                        'Repair the incomplete helper below. Return only a complete bare Python function '
                        'with the original signature, no imports, Markdown or explanation. Keep the change '
                        'concise and preserve the working behavior.\n'+local.prompt()+
                        '\nIncomplete candidate:\n'+(code or raw)[:3600],None,repair_limit,.35)
                    repaired = fp.patch(old,local.target,recovery.normalize(fix)[0]) or ''
                    repair_call = calls[-1]
                    if repaired and repair_call['stop']!='length' and repair_call['tokens']<repair_limit:
                        code,diagnostic = repaired,None
                        pipeline['truncated_repaired'] = True
                    else:
                        diagnostic = 'incomplete repair'
            elif diagnostic or pipeline['truncated']:
                pipeline.update(repair=True,diagnostic=diagnostic or 'output limit')
                fix = call('implementation repair',
                    'Repair this parser. '+pipeline['diagnostic']+'. Return a complete concise replacement '
                    'under 700 tokens. Only def extract(pages) and helper functions, no imports or fences. '
                    'BeautifulSoup, Tag, bs4 and re provided. Output ordered (page,word,definition) tuples.\n'
                    +code[:4800],None,950)
                fixed,problem = recovery.normalize(fix)
                if not problem and calls[-1]['stop']!='length' and calls[-1]['tokens']<950:
                    code,diagnostic = fixed,None
                else:
                    diagnostic = problem or 'incomplete repair'
            pipeline['rejection'] = diagnostic
        title = f'B{n}/{symptom}/{leaf}'
        chart['active'] = leaf
        stem = s.folder/str(i)
        runtime = []
        def retry_coder(broken,issue):
            if not test_text or pipeline.get('coder_retry'):
                return None
            pipeline['coder_retry']=issue
            s.report(f'#{i} · returning to coder · {issue[:70]}')
            retry_prompt=(meta.trial.TASK.split('Return only a complete fenced')[0]+
                '\nPrevious attempt rejected: '+issue+'\nUse a different extraction algorithm. '
                'The previous AST may repeat because the effective prompt context is saturated and Ollama may be seeing the same retained suffix despite added prompt text. Change the core grouping or traversal logic, not names, comments, or formatting. '
                'Change how you group labels and definitions. Preserve the verified contract. '
                'Return complete bare Python functions. No imports, Markdown or tests.\n'+
                test_text+'\nPlan '+str(plan)[:450]+'\nStructural evidence '+json.dumps(self.structure)[:850]+
                '\nRejected attempt:\n'+broken[:2800])
            raw=call('coder retry',retry_prompt,None,950,.75 if issue=='duplicate AST' else .4)
            candidate,error=recovery.normalize(raw)
            if (error or calls[-1]['stop']=='length' or calls[-1]['tokens']>=950 or
                    sim.fingerprint(candidate)==sim.fingerprint(broken) or (n,sim.fingerprint(candidate)) in self.seen):
                return None
            return candidate

        def specialist(broken,fault):
            try:
                options,tests = library.screen(broken,fault['defect'],variants,
                    lambda candidate: (n,sim.fingerprint(candidate)) in self.seen and not ast_trial)
            except (RecursionError,ValueError,SyntaxError,OverflowError):
                options,tests = {},[]
            fault['alternatives'] = tests
            def select(prompt,names):
                out = ask('runtime specialist',prompt,schema(dict(choice=names)),64)
                return out.get('choice')
            if ast_trial:
                choice = self.nine[source['id']]['choice']
                fault['method']='saved choice'
            elif options:
                choice = library.choose(options,tests,select,
                    fault['defect']+' '+boundary[:500]+' '+claim_for_repair)
            else:
                fault['method']='no eligible transform'
                return None
            fault['choice'] = choice
            return options.get(choice)
        claim_for_repair = chart['nodes'][leaf]['label']
        original = code
        key = sim.fingerprint(code)
        duplicate = (n,key) in self.seen and not ast_trial
        circuit = self.circuit.observe(n, key, duplicate=duplicate)
        pipeline['circuit_breaker'] = circuit
        if circuit['blocked']:
            self.circuit_blocked.add(n)
            pipeline['duplicate_route'] = 'circuit breaker'
            s.report(f"#{i} · circuit breaker · {circuit['count']} repeated actions; pivot required")
        if local and local.target and role=='local coder' and code and not pipeline.get('rejection'):
            duplicate=duplicate or continuation.equivalent(code)==continuation.equivalent(old)
            if duplicate:
                def seen_patch(candidate):
                    return ((n,sim.fingerprint(candidate)) in self.seen or
                            fp.reject_key(n,s.config['sources'][str(n)],prior['id'],candidate,variants) in self.focus.rejects)
                recovered=continuation.recover(local,code,prompt,call,seen_patch,pipeline)
                if recovered:
                    stem.with_suffix('.duplicate.txt').write_text(code)
                    code=recovered
                    key=sim.fingerprint(code)
                    duplicate=False
                s.report(f"#{i} · duplicate helper · {pipeline['duplicate_route']}")
        if duplicate and test_text and not (local and local.target) and not circuit['blocked']:
            pipeline['duplicate_route']='exhausted'
            try:
                diverse=contracts.alternatives(code,self.structure,lambda c:(n,sim.fingerprint(c)) in self.seen)
            except (ValueError,RecursionError,SyntaxError,OverflowError):
                diverse=[]
            pipeline['dpp_pool']=len(diverse)
            baseline_output=contracts.behavior(code) if diverse else None
            for item in diverse:
                if item['name']=='structure':
                    # A changed probe output alone is insufficient evidence for a new template.
                    import function_edits
                    subset,reference=function_edits.sample(s.task)
                    evaluated=meta.trial.score(meta.trial.execute(item['code'],subset),reference,len(subset))
                    if not evaluated.get('correct_page_and_word'):
                        continue
                observed=contracts.behavior(item['code'])
                if observed and observed!=baseline_output and self.preflight_tool.preflight(item['code'],variants) is None:
                    code=item['code']
                    pipeline['duplicate_route']='DPP '+item['name']
                    break
            else:
                candidate=retry_coder(code,'duplicate AST')
                if candidate:
                    code=candidate
                    pipeline['duplicate_route']='coder retry'
            key=sim.fingerprint(code)
            duplicate=(n,key) in self.seen
            if not duplicate:
                pipeline['rejection']=None
                stem.with_suffix('.duplicate.txt').write_text(original)
            s.report(f"#{i} · duplicate AST · {pipeline['duplicate_route']}")
        problem = 'duplicate AST' if duplicate else 'invalid parser' if pipeline.get('rejection') or not valid(code) else None
        if trace.get('action')=='probe':
            problem='probe only'
            role='probe'
        if local:
            cache=fp.reject_key(n,s.config['sources'][str(n)],prior['id'],code,variants)
            if not problem and cache in self.focus.rejects:
                problem='cached deterministic failure'
            if not problem:
                probe=contracts.behavior(code)
                if probe is not None:
                    trace['behavior']=fp.digest(probe)
                    trace['repeated_behavior']=trace['behavior'] in self.focus.behaviors
        pipeline['valid'] = problem!='invalid parser'
        if problem:
            result = sim.evaluate(problem,s.task[1],len(s.task[0]),s.task[2],code,duplicate)
            checks = dict(error=problem)
        elif local:
            rows,runtime=fp.evaluate_patch(local,code,variants,trace)
            if isinstance(rows,str) and rows in ('matched control regression','invalid tuple format','NameError',
                                                   'AttributeError','TypeError','UnboundLocalError','IndexError','KeyError'):
                trace['cache_reject']=cache
            result=sim.evaluate(rows,s.task[1],len(s.task[0]),s.task[2],code,False)
            checks=meta.tests(rows,s.task[1],result)
        else:
            fixture = self.regression.get(source['id'],{}).get('fixture') if replay else None
            allow_model = not replay or bool(fixture)
            began = monotonic()
            code,rows,runtime = impl.check(code,s.task[0],
                lambda c:(n,sim.fingerprint(c)) in self.seen and not ast_trial,
                specialist if allow_model else None,fixture,variants,select_first=ast_trial)
            if (isinstance(rows,str) and runtime and runtime[-1]['stage']=='fixture'
                    and rows not in ('duplicate AST','worker failure','timeout','invalid output')):
                fault=runtime[-1]
                feedback_text=f"{fault['defect']} in {fault['function']} at line {fault['line']}"
                if fault['defect']=='fixture mismatch':
                    feedback_text+=' · '+contracts.mismatch(code,variants)
                candidate=retry_coder(code,feedback_text)
                if candidate:
                    fault['method']='coder retry'
                    code,rows,again=impl.check(candidate,s.task[0],
                        lambda c:(n,sim.fingerprint(c)) in self.seen,None,fixture,variants)
                    runtime.extend(again)
                    pipeline['retry_scored']=not isinstance(rows,str)
            pipeline['check_seconds'] = round(monotonic()-began,3)
            pipeline['repair_tokens'] = sum((c['tokens'] or 0)+(c['input_tokens'] or 0) for c in calls if c['role']=='runtime specialist')
            key = sim.fingerprint(code)
            pipeline['preflight'] = 'failed' if isinstance(rows,str) and runtime and runtime[-1]['stage']=='fixture' else 'passed'
            duplicate = isinstance(rows,str) and rows=='duplicate AST'
            result = sim.evaluate(rows,s.task[1],len(s.task[0]),s.task[2],code,duplicate)
            checks = meta.tests(rows,s.task[1],result)
            if runtime:
                stem.with_suffix('.before-repair.txt').write_text(original)
                s.report(f"#{i} · {runtime[0]['defect']} · {runtime[0]['method']} · "+result.get('error','scored'))
        stem.with_suffix('.code.txt').write_text(code)
        for case in variants:
            case.setdefault('after','unavailable')
        if nudge:
            nudge.update(repeated=any(f['defect']==nudge['defect'] for f in runtime),
                         scored='error' not in result)
        accepted = 'error' not in result and rank(result)>rank(prior)
        if local and not trace.get('gate',{}).get('safe'):
            accepted=False
        if local and 'error' not in result:
            full=design.compare(local.rows,rows,s.task[1])
            trace['validation']=full
            if mutation:
                accepted=bool(trace['gate']['safe'] and full['useful'])
            elif surplus_regression(prior,result):
                accepted=False
                trace['gate'].update(safe=False,reason='surplus regression')
            elif accepted and not full['useful'] and local.score['exact_entries']:
                accepted=learning.quality(result)>learning.quality(prior)
        if trace:
            trace['decision']=('promote' if accepted else pipeline.get('rejection') or result.get('error') or trace.get('gate',{}).get('reason')
                               or ('protected regression' if not trace.get('gate',{}).get('safe',True) else 'no rank gain'))
            trace.setdefault('action',role)
            if local:
                trace['residual']=len(local.errors)-max(0,result.get('exact_entries',0)-prior['exact_entries']) if accepted else len(local.errors)
                if trace.get('repeated_behavior'):
                    trace['next_probe']='Compare a different subtree or delimiter on a failed position before repeating the patch.'
                if trace.get('probe_result'):
                    trace['decision']='probe '+str(trace['probe_result'])[:220]
        gain = (result.get('exact_entries',0)-(prior or {}).get('exact_entries',0)) if accepted else 0
        outcome = summary(result)
        if trace:
            outcome+=' · '+trace['decision']
        review = {}
        pipeline.update(evaluated='error' not in result,rollback='error' in result)
        if result.get('error')=='probe only':
            review=dict(conclusion='Diagnostic probe only',fix=trace['next_probe'])
            pipeline.update(rollback=False,growth='probe',rejection=None)
        elif result.get('error'):
            charts = rollback
            chart = charts[symptom]
            leaf = original_leaf
            title = f'B{n}/{symptom}/{leaf}'
            fault = pipeline.get('rejection') or result['error']
            if not runtime:
                runtime.append(dict(defect=fault,stage='validation',method='unresolved',line=0))
            fault = runtime[-1]['defect']
            review = dict(conclusion='Implementation rejected',fix=fault)
            pipeline['growth']='rollback'
        elif result['passed']:
            review=continuation.review(result,checks,{})
        elif mutation:
            review=continuation.review(result,checks,dict(action='keep'))
        elif not replay:
            review = ask('reviewer',context()[:1550]+'\nActive '+chart['nodes'][leaf]['label']+
                         '\nPlan '+str(plan)[:500]+'\nCandidate '+code[:1150]+'\nMeasured '+outcome+
                         ' '+str(checks)[:350]+'\nTests '+str([(c['before'],c['after']) for c in variants])+
                         '\nThe ordered reference FAILED. Propose a concrete next fix. Never declare success. '
                         '\nSeparate failed implementation from refuted hypothesis. Give a next fix, '
                         'a specific alternative or subissue and any missing evidence. Empty if none.',
                         get_contract('review'),230)
            review=continuation.review(result,checks,review)
            action = review.get('action')
            alternative = fish.clean(review.get('alternative',''))
            if action in ('split','add','issue') and (not growth_allowed or pipeline['growth']=='added'):
                pipeline['deferred'] = alternative
                action = 'keep'
            if action in ('split','add'):
                if self.fishbone_tool.add(chart,alternative,leaf if action=='split' else None):
                    pipeline['growth'] = action
            elif action=='issue' and len(alternative)>4:
                if alternative not in fish.SEEDS and alternative!=symptom:
                    pipeline['growth']='issue'
                    sub = charts.setdefault(alternative,fish.tree(alternative))
                    sub['parent'] = title
                    self.fishbone_tool.add(sub,review.get('fix','') or alternative)
        # Turn review decisions into explicit, validated artifacts.  These
        # contracts keep fishbone growth and harness requests machine-readable
        # even when the originating review is free-form JSON.
        fishbone_updates = []
        review_action = review.get('action', 'keep')
        if review_action in ('split', 'add', 'issue'):
            fishbone_updates.append(validate_contract('fishbone_update', {
                'action': review_action, 'path': str(leaf),
                'evidence': (review.get('alternative') or review.get('fix') or '')[:2000]}))
        sim_requests = []
        report = f"#{i} {title} {outcome} | {review.get('conclusion','')} | {review.get('fix','')}"[:450]
        if runtime:
            report += ' | Implementation '+runtime[0]['defect']+' '+runtime[0]['method']+' '+('scored' if pipeline['evaluated'] else 'unresolved')
        if pipeline['evaluated'] and not replay:
            self.fishbone_tool.track(chart,leaf,i,accepted,report)
        chart['resolved'] = result['passed'] or (accepted and issue(result)!=primary)
        if accepted and primary in charts:
            charts[primary]['resolved'] = issue(result)!=primary
        if result['passed']:
            for c in charts.values():
                c['resolved'] = True
        complaints = [v for v in (plan.get('complaint'),review.get('complaint')) if v and v.lower() not in ('none','n/a','no')]
        for complaint in complaints:
            sim_requests.append(validate_contract('sim_request', {
                'kind': 'harness_gap', 'request': str(complaint)[:2000], 'priority': 'normal'}))
            self.feedback_inbox.submit(complaint, source_attempt=i, book=n,
                                      model=model, role='coder', priority='normal')
            handle = self.fishbone_tool.add(harness,f'B{n} '+complaint)
            if handle:
                harness['nodes'][handle].update(book=n,closed=False)
        open_items = [k for k,v in harness['nodes'].items() if not v['closed'] and not v.get('implementation') and v.get('book')==n]
        if open_items and session.left>=20 and not replay and not mutation and not result['passed'] and pipeline['evaluated']:
            k = min(open_items,key=lambda k:harness['nodes'][k]['tries'])
            node = harness['nodes'][k]
            reply = ask('harness',self.skill_tool.get('harness_solving')+'\n'+self.fishbone_tool.mermaid(harness,True)+'\nSupply the missing information for '
                        +node['label']+'. CSS supports anonymous .cN aliases, siblings and positions. Try dom patterns. '
                        'Use reports for diagnostics, boundaries for endpoints. No raw class names, logs or tracebacks. '
                        'Choose unresolved if unavailable.',schema(dict(tool=TOOLS[1:]+['unresolved'],argument=None)),90)
            name = reply.get('tool')
            data = session.request(name,reply.get('argument','')[:90],tool,retain=False) if name in TOOLS[1:] else None
            ok = bool(data) and name not in ('harness','sample','skill') and data not in ('[]','{}','...') and not data.endswith('...') and 'error' not in unpack(data)
            receipt = f"{name} {str(data)[:400]}" if ok else 'unresolved'
            self.fishbone_tool.track(harness,k,i,ok,receipt)
            node['closed'] = ok
            report += ' | Harness '+receipt
        elapsed = monotonic()-start
        actual = usage['prompt_eval_count']
        budget = dict(allowance=session.allowance,spent=session.allowance-session.left,
                      retained=list(session.active),input_tokens=actual,output_tokens=usage['eval_count'],
                      efficiency=round(1000*gain/actual,5) if actual else None)
        card = dict(**model_info,title=title,dom_version=1,runtime=runtime,nudge=nudge,ast_trial=ast_trial,pipeline=pipeline,replay_of=source['id'] if replay else None,plan=plan,requests=[q for q in responses if q['role']=='planner'],
                    harness_requests=[q for q in responses if q['role']=='harness'],charts=charts,harness=harness,
                    fishbone_updates=fishbone_updates,sim_requests=sim_requests,
                    budget=budget,target=target,endpoints={k:checks.get(k,'unscored') for k in ('first','last')},
                    report=report,tests=variants,accepted=accepted,exact_gain=gain,calls=calls,
                    code_file=f'{i}.code.txt',parent=(prior or {}).get('id'))
        if lab:
            report+=f" | Design {lab['defect']} tags {lab['tags']}, {len(lab['trials'])} screened, selected {lab.get('selected','none')}"
            card['report']=report
        if trace:
            card['investigation']=trace
        if pipeline.get('contract'):
            pipeline['contract']['gates']=[v.get('gate') for v in variants]
        result['duplicate'] = duplicate
        r = dict(**result,**usage,book=n,id=i,attempt=i,model=model,policy=role,strategy='solve',
                 learning=True,solve=card,checks=checks,sha256=key,quality=learning.quality(result),
                 improvement=max(0,learning.quality(result)-learning.quality(prior)) if accepted and prior else 0,
                 credit=gain/len(s.task[1]),layout=s.layout,review=review,helper=None,
                 requested_checks=[],request=None,replay_pass=False,pair_end=True,end_block=True,
                 block=s.block+1,seconds=round(elapsed,3),executions=meta.trial.executions-executions,
                 prompt_strategy=role,done_reason='stop',switched=bool(s.last and model!=s.last['model']),
                 load_seconds=usage['load_duration']/1e9,harness=dict(problem=outcome,action=review.get('fix','')))
        stem.with_suffix('.notes.txt').write_text(context()+'\n'+report)
        sim.apply_runtime(r,s.recent)
        card['shadow']=self.value.observe(r)
        (s.folder/'issues').mkdir(exist_ok=True)
        meta.save(s.folder/'issues'/f'B{n}.dom.json',self.dom)
        print(json.dumps(r),file=log,flush=True)
        s.commit(r)
        if result['passed']:
            s.report(f'B{n} solved · refresh sensitivity after checkpoint with ./experiment mutate --refresh')
        self.restore(r)
        if replay:
            self.queue.pop(0)
        self.publish(r,events,code)
        self.orchestration.checkpoint(attempt=i, book=n, passed=bool(result['passed']),
                                     exact_entries=result.get('exact_entries', 0))
        s.report(f'#{i} · {title} · {outcome} · retained +{gain} exact · {actual} input tokens · evidence {budget["spent"]}/{session.allowance} · {elapsed:.1f}s')
        return True

    def publish(self,r,events,code):
        s = self.s
        folder = s.folder/'issues'
        folder.mkdir(exist_ok=True)
        card = r['solve']
        print(json.dumps(dict(id=r['id'],stage='investigation',code=code,**card)),file=events,flush=True)
        charts = {**{f'B{n}':v for n,v in self.charts.items()},'Harness':{'harness':self.harness,'Implementation':self.defects,'Synthetic regressions':self.synthetic}}
        if self.feedback.charts:
            charts['BeautifulSoup']=self.feedback.charts
        (folder/'BS-proper-usage-fishbone.md').write_text(self.feedback.markdown())
        comparison=[dict(source=k,prior=x['prior'],choice=x['choice'],valid=x['valid'],rows=x['rows'],
                         tokens=x['tokens'],oldTokens=x.get('oldTokens',0),live=self.pairs.get(k)) for k,x in self.nine.items()]
        views={f'B{k}':dict(pages=v['pages'],nodes=v['nodes'],distinct_paths=v['distinct_paths'],
                       patterns=v['patterns'][:6],trees=v['trees'][:3],paths=v['paths'][:10])
               for k,v in self.dom_reports.items()}
        models=sorted(set(s.models)|set(self.calibration.history)|set(self.calibration.samples))
        index = dict(calibration=[self.calibration.forecast(m) for m in models],active=card['title'],charts=charts,dom=views,shadow=self.value.summary(),comparison=comparison,nudges=self.feedback.report(),regressions=self.regressions,budget=card['budget'],
                     target=card['target'],endpoints=card['endpoints'])
        if card.get('investigation'):
            status=self.focus.status()
            status['book']=r['book']
            index['focus']=dict(**status,trace=card.get('investigation'),best=self.best.get(r['book'],{}).get('id'))
            meta.save(folder/'focus.json',index['focus'])
            if index['focus']['trace'] and index['focus']['trace'].get('continuation'):
                meta.save(folder/f"B{r['book']}.continuation.json",dict(attempt=r['id'],parent=card['parent'],
                          **index['focus']['trace']['continuation']))
        meta.save(folder/'index.json',index)
        s.investigations = index
        for name,group in charts.items():
            text = '\n\n'.join('~~~mermaid\n'+self.fishbone_tool.mermaid(c)+'\n~~~' for c in group.values())
            (folder/f'{name}.md').write_text(text+'\n')
        meta.save(s.folder/'progress.json',s.summary())

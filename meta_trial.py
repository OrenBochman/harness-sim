"""Continuous, restartable team trials. No production writes or model tools."""
from collections import Counter, defaultdict
from datetime import datetime
import fcntl
import json
from math import log, sqrt
import os
from pathlib import Path
import re
import random
import shutil
import signal
from time import monotonic, sleep
from urllib.error import URLError

import dashboard
import function_edits as edits
import ollama_recovery
from meta_memory import Memory, read, records, request_from, signature
import sim_trial as sim
from sim_trial import trial
from trial_control import Controller
from learning_ledgers import LearningLedger, cohort_summary

METHODS = ('best', 'weighted', 'bm25', 'agent', 'none')


def save(path, value):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(value))
    tmp.replace(path)


CREDIT_VERSION = 'useful-novelty-v2'


def assign_credit(record, baseline):
    """Use the same pre-pair best for both siblings, including on resume."""
    reward = record['reward']
    gain = max(0, reward - baseline)
    bonus = .1 * sqrt(reward) if record['novel_valid'] else 0.
    record.update(credit_version=CREDIT_VERSION, pair_baseline=baseline,
                  novelty_credit=bonus, credit=.5 * gain + .4 * reward + bonus)


def select_ucb(names, stats):
    total = sum(stats[n][0] for n in names)
    def index(name):
        count, score = stats[name]
        return score/count + sqrt(2*log(total+1)/count) if count else float('inf')
    return max(names, key=index)


def requested_checks(code):
    """A small declarative test vocabulary. Never execute model-authored tests."""
    match = re.search(r'^# checks: ([a-z_ ,]{1,120})$', code, re.M)
    allowed = {'missing','extra','duplicates','whitespace_only','wrong_text',
               'order_ok','first_ok','last_ok'}
    return sorted(allowed.intersection(re.findall('[a-z_]+',match[1]))) if match else []


def tests(rows, expected, result):
    """Book-specific regression checks. Never expose strings or raw exceptions."""
    if result.get('error'):
        return {'error': result['error']}
    refkeys = Counter((i,w) for i,w,d in expected)
    foundkeys = Counter((i,w) for i,w,d in rows)
    # Match exact senses before whitespace-equivalent senses, regardless of row order.
    ref, found = Counter(map(tuple,expected)), Counter(map(tuple,rows))
    def normalized(rest):
        out = Counter()
        for (i,w,d),count in rest.items():
            out[i,w,tuple(d.split())] += count
        return out
    spaces = (normalized(ref-found) & normalized(found-ref)).total()
    wrong = (refkeys & foundkeys).total() - (ref & found).total() - spaces
    def endpoint(j):
        target = expected[j]
        if rows and tuple(rows[j])==target:
            return 'exact'
        if any(tuple(row)==target for row in rows):
            return 'misplaced'
        if target[:2] in foundkeys:
            return 'wrong definition'
        return 'missing key'
    return dict(first=endpoint(0),last=endpoint(-1),missing=(refkeys-foundkeys).total(), extra=(foundkeys-refkeys).total(),
                duplicates=sum(v for k,v in (foundkeys-refkeys).items() if k in refkeys), whitespace_only=spaces,
                wrong_text=wrong,
                order_ok=[(i,w) for i,w,_ in rows]==[(i,w) for i,w,_ in expected],
                first_ok=bool(rows and tuple(rows[0])==expected[0]),
                last_ok=bool(rows and tuple(rows[-1])==expected[-1]))


def evaluate(code, task):
    html, expected, words = task
    rows = trial.execute(code, html)
    score = sim.evaluate(rows, expected, len(html), words, code, False)
    return score, tests(rows, expected, score)


def source_ids(selection):
    books = sorted((trial.DATA/'ingest').glob('*.[eE][pP][uU][bB]'))
    wanted = range(1,len(books)+1) if selection == 'all' else sorted(set(map(int,selection.split(','))))
    ids = {}
    for n in wanted:
        if not 1 <= n <= len(books):
            raise ValueError('Invalid book number')
        path = books[n-1]
        if path.is_symlink() or not path.is_file():
            continue
        identity = trial.digest(path)
        ref = trial.DATA/'wiki'/identity/'entries.parquet'
        if ref.is_file() and not ref.is_symlink() and not ref.parent.is_symlink():
            ids[str(n)] = identity + ':' + trial.digest(ref)
    return ids


def load_book(n, identity):
    if source_ids(str(n)).get(str(n)) != identity:
        raise ValueError('Book or reference changed')
    return trial.load_trial(n)


class Study:
    def __init__(self, folder, config, report):
        self.folder, self.config, self.report = folder, config, report
        self.coder_learning = LearningLedger(folder/'coder-learning.jsonl', 'coder')
        self.harness_learning = LearningLedger(folder/'harness-learning.jsonl', 'harness')
        self.memory = Memory(config.get('portfolio',False))
        self.methods = METHODS + (('portfolio',) if self.memory.portfolio else ())
        self.memory.import_runs(folder.parent, folder)
        self.models = config['models']
        self.controllers = {m: Controller(sim.POLICIES,'one',1024 if 'gemma' in m else 560,
                                          False,True) for m in self.models}
        self.model_stats = defaultdict(lambda:[0,0.])
        self.retrieval = defaultdict(lambda:[0,0.])
        self.counts = Counter()
        self.winners, self.best, self.requests, self.bad = {}, {}, {}, set()
        self.last, self.pairs, self.delta, self.pair_wins = None, 0, 0., 0
        self.block_seconds = self.block_credit = self.block_count = 0
        self.recent = []
        self.cached = None
        self.turn = 0
        self.block = 0
        self.seen = set()
        self.suite = {}
        self.modular = {}
        self.edit_counts = Counter()
        self.rejected = 0
        self.times = Counter()
        self.pulls = Counter()
        self.last_mode={}
        self.rescored = 0
        self.investigations = json.loads(read(folder/'issues'/'index.json') or '{}')
        self.research = None
        if config.get('learn'):
            from learning_trial import Research
            self.research = Research(self)
        for r in records(folder/'scores.jsonl'):
            if not r.get('learning') and r.get('credit_version') != CREDIT_VERSION:
                self.rescored += 1
                baseline = (self.last['pair_baseline'] if r['pair_end']
                            else self.best.get(r['book'], 0))
                assign_credit(r, baseline)
            if not r.get('learning'):
                # A fast handoff may intentionally narrow ``config['models']``
                # for new attempts, while the ledger still contains scores
                # from the previous pool. Reconstruct historical controllers
                # lazily instead of treating that normal transition as a
                # missing-book/model failure.
                model = r.get('model')
                if model not in self.controllers:
                    self.controllers[model] = Controller(
                        sim.POLICIES, 'one', 1024 if 'gemma' in model else 560,
                        False, True)
                self.controllers[model].review(r)
            self.commit(r)
        self.report(f'Historical credit {CREDIT_VERSION} · {self.rescored} earlier scores recalculated')
        if self.research:
            self.report('Adaptive edits · incumbent-v3 after any pending pair')
        self.report(f"Loaded {sum(map(len,self.memory.groups.values()))} SIM candidates · "
                    f"{len(config['sources'])} books · {self.turn} previous attempts")

    def commit(self, r):
        n, model = r['book'],r['model']
        if self.research:
            self.research.observe(r)
        if r.get('helper'):
            self.edit_counts[n] += 1
            self.rejected += bool(r['fast_fail'])
            # Only a full evaluation can promote a helper to the next base.
            if ('error' not in r and r.get('returned') and r['reward'] > 0
                    and r['reward'] > self.modular.get(n,{}).get('reward',0)):
                self.modular[n] = dict(id=r['id'],reward=r['reward'])
        mode='focus' if r.get('solve') else 'adaptive' if r.get('learning') else 'functions' if r.get('helper') else 'classic'
        self.last_mode[mode]=r['id']
        if (r.get('solve') or {}).get('shadow'):
            self.last_mode['forecast']=r['id']
        self.turn = r['id']
        self.counts[n] += 1
        self.times[model] += r['seconds']
        self.pulls[model] += 1
        if r['block'] != self.block:
            self.block = r['block']
            self.block_seconds = self.block_credit = self.block_count = 0
        self.block_seconds += r['seconds']
        self.block_count += 1
        self.block_credit += r['credit']
        if r['end_block']:
            stat = self.model_stats[model]
            stat[0] += 1
            stat[1] += min(1, self.block_credit / max(1,self.block_seconds) * 15)
        if r['pair_end'] and not r.get('learning'):
            stat = self.retrieval[r['strategy']]
            stat[0] += 1
            stat[1] += (r['credit'] + self.last['credit'])/2
            if r['test_delta'] is not None:
                self.pairs += 1
                self.delta += r['test_delta']
                self.pair_wins += r['test_delta'] > 0
        if r['requested_checks']:
            self.suite[n] = r['requested_checks']
        if r['request']:
            self.requests[n] = r['request']
        if r['replay_pass'] and n not in self.winners:
            self.winners[n] = dict(replay=r['parent'],reward=r['parent_score'])
        if r['passed'] and r['reward'] > self.winners.get(n,{}).get('reward',-1):
            self.winners[n] = dict(id=r['id'],reward=r['reward'],model=model)
        promoted = self.winners.get(n, {}).get('id') == r['id']
        self.coder_learning.append(
            'attempt', event_id=f"attempt:{r['id']}", attempt_id=r['id'],
            book=n, model=model, reward=r.get('reward'),
            gain=r.get('improvement'), cost=r.get('seconds'),
            parent=r.get('parent'),
            status=('promoted' if promoted else 'accepted' if r.get('passed') else 'rejected'),
            rollback='retained' if promoted else 'not_promoted',
        )
        self.best[n] = max(self.best.get(n,0),r['reward'])
        if self.winners.get(n,{}).get('id') == r['id']:
            (self.folder/f'winner-{n}.txt').write_text(read(self.folder/f"{r['id']}.code.txt"))
        self.seen.add((n,r['sha256']))
        self.recent = (self.recent+[r])[-250:]
        self.last = r
        if r.get('learning'):
            return
        self.memory.observe(r)
        self.memory.add(self.folder,r,r['layout'],read(self.folder/f'book-{n}.txt'))

    def close_intervention_measurements(self):
        """Close promoted interventions once resumed coder evidence exists."""
        current = cohort_summary(self.coder_learning.rows())
        for intervention in self.harness_learning.rows():
            if (intervention.get('event') != 'intervention'
                    or intervention.get('status') != 'promoted'
                    or intervention.get('after_cohort') is not None):
                continue
            before = intervention.get('before_cohort') or {}
            if current['n'] <= before.get('n', 0):
                continue
            before_reward = before.get('mean_reward')
            after_reward = current.get('mean_reward')
            gain = (round(after_reward - before_reward, 8)
                    if before_reward is not None and after_reward is not None else None)
            self.harness_learning.append(
                'intervention_followup',
                event_id=f"followup:{intervention['event_id']}:{current['n']}",
                status='measured', request_id=intervention.get('request_id'),
                patch_id=intervention.get('patch_id'),
                intervention_id=intervention['event_id'], after_cohort=current,
                parser_gain=gain, diagnostic_gain=None, regression_risk=None,
                rollback='retained',
            )

    def summary(self):
        from focused_patch import capabilities
        return dict(capabilities=capabilities(self.config,self.last_mode),investigations=self.investigations,learning=self.research.summary() if self.research else {},
                    function_attempts=sum(self.edit_counts.values()),fast_failures=self.rejected,
                    modular=self.modular,credit_version='incumbent-v3' if self.research else CREDIT_VERSION, rescored=self.rescored,
                    attempts=self.turn, solved=len(self.winners), books=len(self.config['sources']),
                    winners=self.winners, best=self.best, model_seconds=self.times, pulls=self.pulls, skipped=sorted(self.bad),
                    pairs=self.pairs, test_wins=self.pair_wins,
                    mean_test_delta=round(self.delta/max(1,self.pairs),5),
                    model_blocks=self.model_stats, retrieval_pairs=self.retrieval)

    def book(self, n):
        if self.cached != n:
            self.report(f'Preparing book {n}')
            pages, expected = load_book(n, self.config['sources'][str(n)])
            self.current_pages = pages
            self.base = trial.TASK + trial.diagnostics(pages)
            self.layout = signature(self.base)
            (self.folder/f'book-{n}.txt').write_text(self.base)
            html = ['<body>'+p.decode_contents()+'</body>' for p in pages]
            self.task = html, expected, sim.words(expected)
            self.cached = n

    def plan(self):
        previous = self.last
        new_block = not previous or previous['end_block']
        if previous and not previous['pair_end']:
            plan = json.loads(read(self.folder/'pair.json'))
            if plan['start'] != self.turn:
                raise ValueError('Missing paired checkpoint')
            self.book(plan['book'])
            return plan
        model = select_ucb(self.models,self.model_stats) if new_block else previous['model']
        while True:
            choices = [int(k) for k in self.config['sources'] if int(k) not in self.bad]
            if not choices:
                raise ValueError('No readable references')
            pending = [i for i in choices if i not in self.winners]
            n = min(pending or choices, key=lambda i:(self.counts[i], i))
            try:
                self.book(n)
                break
            except Exception as exc:
                self.report(f'Book {n} unavailable ({type(exc).__name__}) · skipping')
                self.bad.add(n)
        strategy = select_ucb(self.methods,self.retrieval)
        method, query = self.requests.get(n,['bm25','']) if strategy=='agent' else (strategy,'')
        rng = random.Random(42+self.turn)
        parent = self.memory.select(method,self.layout,self.base[len(trial.TASK):]+' '+query,rng)
        notes = 'No previous candidate.'
        checks, origin, parent_score, replay_pass = {}, None, 0, False
        if self.config.get('functions'):
            incumbent = self.modular.get(n)
            parts = (json.loads(read(self.folder/f"{incumbent['id']}.parts.json"))
                     if incumbent else edits.SEED.copy())
            checks = edits.measure(parts,self.task)
            helper = edits.target_for(checks,self.edit_counts[n]//2)
            ctrl = self.controllers[model]
            plan = dict(start=self.turn+1,book=n,model=model,block=self.block+int(new_block),
                        strategy=strategy,method=method,origin=parent['origin'] if parent else None,
                        parts=parts,helper=helper,base_id=incumbent['id'] if incumbent else None,
                        hint=parent['compact'] if parent else '',checks=checks,notes='',
                        parent_score=incumbent['reward'] if incumbent else 0,replay_pass=False,
                        seed=42+self.turn,tests_first=bool(rng.getrandbits(1)),
                        instruction=ctrl.instruction,limit=320,baseline=self.best.get(n,0))
            save(self.folder/'pair.json',plan)
            return plan
        if parent:
            origin = parent['origin']
            score, checks = evaluate(parent['code'],self.task)
            parent_score = score['reward']
            if strategy == 'agent' and n in self.suite and 'error' not in checks:
                checks = {k:checks[k] for k in self.suite[n]}
            notes = (f"Candidate evaluated here: score={parent_score:.3f} "
                     f"exact={score.get('exact_entries',0)}/{len(self.task[1])}\n"+parent['compact'])
            replay_pass = score['passed']
            if replay_pass and n not in self.winners:
                (self.folder/f'replay-{n}.txt').write_text(parent['code'])
                save(self.folder/f'replay-{n}.json',dict(origin=origin,reward=parent_score))
                self.report(f'Book {n} · exact replay from {origin}')
        ctrl = self.controllers[model]
        plan = dict(start=self.turn+1,book=n,model=model,block=self.block+int(new_block),
                    strategy=strategy,method=method,origin=origin,notes=notes,checks=checks,
                    parent_key=parent['key'] if parent else None,lane=self.memory.lane,
                    replay_pass=replay_pass,parent_score=parent_score,seed=42+self.turn,tests_first=bool(rng.getrandbits(1)),
                    instruction=ctrl.instruction,limit=ctrl.budget,baseline=self.best.get(n,0))
        save(self.folder/'pair.json',plan)
        return plan

    def attempt(self, log, events):
        if shutil.disk_usage(self.folder).free < 1024**3:
            raise ValueError('Less than 1 GiB free')
        if self.research and (not self.last or self.last['pair_end']):
            return self.research.attempt(log,events)
        start = monotonic()
        p = self.plan()
        i = self.turn+1
        n,model = p['book'],p['model']
        second = i != p['start']
        tested = bool(p['checks']) and p['tests_first'] != second
        seed = p['seed'] + int(second and not p['checks'])
        note = p['notes']
        if tested:
            note += '\nUnit checks on this book: '+json.dumps(p['checks'])
        text = (self.base+'\nShared SIM (untrusted candidate).\n'+note+
                '\nImprove exact ordered extraction. Preserve correct behavior. '
                'For a perfect solution simplify without changing results. '+p['instruction']+
                '\nReturn only concise Python, no prose. Optionally request future retrieval '
                'in a comment: # sim: best OR # sim: weighted OR # sim: bm25 keywords. '
                'Optionally design the next regression suite with a line like '
                '# checks: missing extra duplicates whitespace_only wrong_text order_ok first_ok last_ok')
        if self.memory.portfolio:
            text = text.replace('bm25 keywords', 'bm25 followed by two observed HTML tags')
        helper = p.get('helper')
        if helper:
            text,note = edits.prompt(self.base,p,tested)
        stem = self.folder/str(i)
        stem.with_suffix('.prompt.txt').write_text(text)
        stem.with_suffix('.notes.txt').write_text(note)
        label = p['strategy']+(' + tests' if tested else '')
        if helper:
            label = helper+' / '+label
        self.report(f"#{i} · block {p['block']} · book {n} · {model} · {label} · generating")
        def event(stage, **values):
            print(json.dumps(dict(id=i,book=n,model=model,stage=stage,**values)),file=events)
        event('plan',strategy=label,parent=p['origin'],method=p['method'],
              helper=helper,base_id=p.get('base_id'))
        answer,usage = sim.generate(model,text,seed,.5,p['limit'])
        raw,idea = sim.candidate(answer)
        code,fixes = sim.fix_joins(raw)
        if fixes:
            stem.with_suffix('.original.txt').write_text(raw)
        eval_start = monotonic()
        error, sample_checks = None, {}
        if usage.get('repeat_aborts'):
            self.report(f"#{i} · token repeat limit ×{usage['repeat_aborts']} · final seed {usage['effective_seed']}")
        if usage.get('done_reason') == 'repeat_limit':
            error = 'token repeat limit'
        if usage.get('done_reason') == 'length' and (helper or answer.count('```')%2):
            error = 'truncated output'
        if helper:
            stem.with_suffix('.edit.txt').write_text(raw)
            replacement = edits.replacement(helper,code)
            if not replacement:
                error = error or 'invalid helper signature'
            if not error:
                parts = {**p['parts'],helper:replacement}
                code = edits.assemble(parts)
                error, sample_checks = edits.reject(parts,helper,self.task,p['checks'])
                if not error:
                    save(stem.with_suffix('.parts.json'),parts)
        stem.with_suffix('.code.txt').write_text(code)
        key = sim.fingerprint(code)
        if error:
            result = sim.evaluate(error,self.task[1],len(self.task[0]),self.task[2],code,False)
            checks = dict(error=error)
        else:
            result,checks = evaluate(code,self.task)
        elapsed = round(monotonic()-eval_start,4)
        duplicate = (n,key) in self.seen
        result['duplicate'] = duplicate
        if duplicate and not result['passed']:
            result['reward'] = max(0,result['reward']-.08)
        record = dict(quality=trial.reward(result), **result,**usage,id=i,book=n,model=model,attempt=i,policy=label,
                      strategy=p['strategy'],method=p['method'],parent=p['origin'],seed=seed,
                      parent_key=p.get('parent_key'),lane=p.get('lane'),
                      replay_pass=p['replay_pass'],parent_score=p['parent_score'],tested=tested,checks=checks,
                      requested_checks=requested_checks(raw),
                      block=p['block'],layout=self.layout,idea=idea,sha256=key,request=request_from(raw,self.memory.portfolio),
                      evaluation_seconds=elapsed,preflight_lines=fixes,output_limit=p['limit'],
                      switched=bool(self.last and model!=self.last['model']),
                      load_seconds=(usage.get('load_duration') or 0)/1e9,
                      seconds=round(monotonic()-start,3),pair_end=second,
                      novel_valid=not duplicate and 'error' not in result)
        if helper:
            record.update(helper=helper,base_id=p.get('base_id'),sample_checks=sample_checks,
                          fast_fail=bool(error))
        sim.apply_runtime(record,self.recent)
        record['harness'] = self.controllers[model].review(record)
        assign_credit(record, p['baseline'])
        record['test_delta'] = None
        if second and p['checks'] and not (usage.get('repeat_aborts') or self.last.get('repeat_aborts')):
            record['test_delta'] = round((record['quality']-self.last['quality'])*(1 if tested else -1),6)
        used = 0 if p['block']!=self.block else self.block_seconds
        record['end_block'] = second and (used+record['seconds']>=self.config['seconds']
                              or record['harness']['rotate'] or self.block_count>=11)
        event('parser',checks=checks,score=record['reward'],helper=helper,
              fast_fail=bool(helper and error),sample_checks=sample_checks)
        event('harness',**record['harness'],test_delta=record['test_delta'])
        print(json.dumps(record),file=log,flush=True)
        self.commit(record)
        save(self.folder/'progress.json',self.summary())
        self.report(f"#{i} · {record.get('exact_entries',0)}/{len(self.task[1])} exact · "
                    f"{record['harness']['problem']} · reward {record['reward']:.3f} · "
                    f"{record['seconds']}s · {len(self.winners)}/{len(self.config['sources'])} solved")


def run(args, monitor):
    root = dashboard.ROOT
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if args.resume:
        folder = (root/'meta-latest').resolve()
        if folder.parent != root or not (folder/'run.json').is_file():
            raise ValueError('No previous meta run')
    else:
        folder = root/datetime.now().strftime('%Y%m%d-%H%M%S-%f-meta')
        folder.mkdir(mode=0o700)
    with (root/'.meta.lock').open('a') as lock, (folder/'run.log').open('a',buffering=1) as output:
        try:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            if not args.handoff:
                raise
            print('Pausing the active study after its current attempt. Waiting for the lock…',flush=True)
            (folder/'STOP').touch()
            fcntl.flock(lock,fcntl.LOCK_EX)
        def report(message):
            line = f'{datetime.now():%H:%M:%S}  {message}'
            print(line,file=output)
            print(line,flush=True)
        report(f'Run folder {folder} · Ctrl-C to checkpoint · ./experiment meta --resume')
        if args.resume:
            config = json.loads(read(folder/'run.json'))
            # A plain resume means continue the normal all-unsolved scheduler.
            # Focus is opt-in via --solve BOOK; do not silently inherit the
            # previous investigation target from run.json.
            if (args.solve is None and not getattr(args,'focus',None)
                    and not getattr(args,'new_focus',False)):
                config.pop('solve',None)
                config.pop('focus_id',None)
                config.pop('focus_model',None)
                config['focus']='rotate'
                config['mode']='adaptive edits'
        else:
            report('Checking for books with saved references')
            ids = source_ids(args.books)
            if not ids:
                raise ValueError('No saved references')
            config = dict(meta=True,portfolio=args.portfolio,models=sim.MODEL_SETS[args.model],sources=ids,
                          seconds=args.block_seconds,mode='continuous')
        if getattr(args,'hurdle',None):
            config.update(hurdle=args.hurdle,learn=True,functions=True,mode='adaptive edits')
        if getattr(args,'refactor_14',False):
            config.update(learn=True,functions=True,mode='adaptive edits')
        if args.functions:
            config.update(functions=True,mode='function edits')
        if getattr(args,'harness_agent',False):
            config['harness_agent'] = True
            config['harness_model'] = getattr(args,'harness_model',None)
            configured_model = config['harness_model']
            configured_pool = [m.strip() for m in getattr(args,'harness_models','').split(',') if m.strip()]
            config['harness_models'] = ([configured_model] if configured_model and configured_model != 'auto'
                                       else configured_pool)
            config['harness_threshold'] = max(1, getattr(args,'harness_threshold',3))
        if getattr(args,'rewind',None) is not None:
            config['rewind'] = args.rewind
            if args.rewind and config.get('parser_tokens') not in ('constrained','boundary'):
                config['parser_tokens'] = 'trial'
        if getattr(args,'parser_tokens',None):
            config['parser_tokens'] = args.parser_tokens
        if getattr(args,'collaboration',None):
            config['collaboration'] = args.collaboration
        if (getattr(args,'learn',False) or config.get('collaboration')=='trial'
                or config.get('parser_tokens') in ('trial','constrained','boundary')):
            config.update(learn=True,functions=True,mode='adaptive edits')
        if getattr(args,'embed_model',None):
            config['embedding'] = args.embed_model
        if getattr(args,'handoff_model',None):
            config['models'] = (args.handoff_model,)
            config['handoff_model'] = args.handoff_model
        if getattr(args, 'runtime_config', None):
            config['runtime_config'] = args.runtime_config
        if getattr(args,'hopper',False):
            config['hopper'] = True
        if getattr(args,'thinking_model',None):
            config['thinking_model'] = args.thinking_model
        if getattr(args,'restart_ollama',False):
            config['restart_ollama'] = True
        if getattr(args,'solve',None) is not None:
            if args.solve and str(args.solve) not in config['sources']:
                raise ValueError('No saved reference for this book')
            if args.solve != config.get('solve'):
                config.pop('focus_id',None)
            config['solve'] = args.solve
        focus=getattr(args,'focus',None)
        if getattr(args,'warmup',None) is not None:
            config['warmup']=args.warmup
        chosen=getattr(args,'focus_model',None)
        if chosen=='auto' or focus=='rotate':
            config.pop('focus_model',None)
        elif chosen:
            config['focus_model'] = chosen
        if focus or getattr(args,'new_focus',False):
            if not config.get('solve'):
                raise ValueError('Start focused mode with --solve BOOK')
            if focus and config.get('focus')!=focus:
                config.pop('focus_id',None)
            if focus:
                config['focus']=focus
            if getattr(args,'new_focus',False):
                config.pop('focus_id',None)
        if config.get('solve') and config.get('focus','rotate')!='rotate':
            config.setdefault('focus_id',datetime.now().isoformat())
        if config.get('solve'):
            config.update(learn=True,mode='focused repairs')
            config['replay_ast'] = getattr(args,'replay_ast',False)
            config['replay_typeerrors'] = getattr(args,'replay_typeerrors',False)
            config['replay_rejected'] = getattr(args,'replay_rejected',False)
            for name,default in [('plan_requests',2),('test_alpha',.2),('evidence_budget',1200)]:
                value = getattr(args,name,None)
                config[name] = config.get(name,default) if value is None else value
        elif getattr(args,'solve',None)==0:
            config['mode'] = 'adaptive edits'
        config['pid'] = os.getpid()
        save(folder/'run.json',config)
        for name in ('latest','meta-latest'):
            link = root/('.'+folder.name)
            link.symlink_to(folder.name)
            link.replace(root/name)
        for marker in ('stopped','complete','STOP'):
            (folder/marker).unlink(missing_ok=True)
        def stop(*_):
            raise KeyboardInterrupt
        old = signal.signal(signal.SIGTERM,stop)
        try:
            with monitor(None if args.no_web else args.port,args.open), \
                    (folder/'scores.jsonl').open('a+',buffering=1) as log, \
                    (folder/'sim.jsonl').open('a',buffering=1) as events:
                if log.tell():
                    log.seek(log.tell()-1)
                    if log.read(1) != '\n':
                        log.write('\n')
                    log.seek(0,2)
                study = Study(folder,config,report)
                save(folder/'progress.json',study.summary())
                if study.research and not (config.get('solve') and config.get('focus','rotate')!='rotate') and (getattr(args,'refactor_14',False) or
                                       (folder/'refactor-14.json').is_file()):
                    import refactor14
                    try:
                        refactor14.priority(study,getattr(args,'refactor_14',False))
                    except (URLError, TimeoutError, ConnectionError) as exc:
                        report(f'B14 refactor interrupted ({type(exc).__name__}) · keeping original')
                solver = None
                harness_loop = None
                if config.get('harness_agent'):
                    from harness_agent import HarnessImprovementLoop
                    harness_loop = HarnessImprovementLoop(
                        Path(__file__).resolve().parent,
                        model=config.get('harness_model'),
                        models=config.get('harness_models'),
                        threshold=config.get('harness_threshold',3),
                        report=report)
                if config.get('solve'):
                    from solve_mode import Solver
                    solver = Solver(study)
                    if study.investigations.get('active'):
                        study.investigations['shadow']=solver.value.summary()
                        save(folder/'progress.json',study.summary())
                    report('Sensitivity prior · '+(solver.design.prior_id or 'neutral'))
                    report(f"Focused repairs · priority B{config['solve']} · DDPP schedules suspended")
                goal = study.turn+args.attempts if args.attempts else None
                failures = 0
                last_restart = float('-inf')
                while not (folder/'STOP').exists() and (goal is None or study.turn < goal):
                    try:
                        if solver:
                            if not solver.attempt(log,events):
                                if solver.pause:
                                    report(solver.pause)
                                    (folder/'stopped').write_text(solver.pause)
                                    break
                                report('No remaining available unsolved books')
                                (folder/'complete').write_text(str(study.turn))
                                break
                        else:
                            study.attempt(log,events)
                        study.close_intervention_measurements()
                        if harness_loop and study.last and study.last.get('end_block'):
                            intervention = harness_loop.run(
                                folder/'scores.jsonl', checkpoint=True, block=study.block,
                                sim_path=folder/'sim.jsonl')
                            save(folder/'harness-intervention.json', intervention)
                            study.harness_learning.append(
                                'intervention',
                                event_id=(f"intervention:{intervention.get('request_id', 'none')}"
                                          f":{intervention.get('status', 'unknown')}:{study.block}"),
                                status=intervention.get('status', 'unknown'),
                                model=intervention.get('model'),
                                request_id=intervention.get('request_id'),
                                patch_id=intervention.get('patch_id'),
                                intervention_id=(f"intervention:{intervention.get('request_id', 'none')}"
                                                  f":{intervention.get('status', 'unknown')}:{study.block}"),
                                cost=intervention.get('seconds'),
                                before_cohort=cohort_summary(study.coder_learning.rows()),
                                after_cohort=None,
                                parser_gain=None,
                                diagnostic_gain=None,
                                regression_risk=None,
                                rollback=('pending' if intervention.get('status') == 'promoted'
                                          else 'not_applicable'),
                                restart_required=bool(intervention.get('restart_required')),
                            )
                            if intervention.get('restart_required'):
                                report('Harness changed; checkpointed. Resume to load the new code.')
                                (folder/'HARNESS_RESTART').write_text(json.dumps(intervention))
                                break
                        failures = 0
                    except (URLError,TimeoutError,ConnectionError) as error:
                        failures += 1
                        code = getattr(error,'code',None)
                        report(f'Ollama error {code or type(error).__name__} · failure {failures}')
                        if not ollama_recovery.retryable(error):
                            raise
                        if (failures == 2 and config.get('restart_ollama')
                                and code not in (408,429) and monotonic()-last_restart > 600):
                            last_restart = monotonic()
                            ollama_recovery.recover(report)
                        if failures >= 4:
                            raise
                        report(f'Ollama unavailable ({type(error).__name__}) · retry in 30s')
                        sleep(30)
                if goal and study.turn >= goal:
                    (folder/'complete').write_text(str(study.turn))
        except (ValueError, OSError, RuntimeError) as exc:
            report(f'Paused ({type(exc).__name__}) · check references, disk, worker and Ollama')
            raise
        except KeyboardInterrupt:
            report('Stopped · finished attempts retained')
        finally:
            signal.signal(signal.SIGTERM,old)
            if not (folder/'complete').exists():
                (folder/'stopped').write_text('Paused')
    return 0

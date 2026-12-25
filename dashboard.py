"""Read-only loopback monitor. Never serve files from the runs directory."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import fcntl
import sim_links
import code_value
from experiment_journal import iter_records, signature as journal_signature
from functools import lru_cache
import json
import os
import threading
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(os.environ.get('HARNESS_RUNS_ROOT',
                          str(Path(__file__).resolve().parent/'experiments'/'runs')))
HTML = Path(__file__).with_name('dashboard.html')
_SNAPSHOT_CACHE = {}
_SNAPSHOT_CACHE_LIMIT = 8
_MUTATION_CACHE = {}
_MUTATION_CACHE_LIMIT = 4
_LIVE_HISTORY_LIMIT = 60
_ARCHIVE_CACHE = {}
_ARCHIVE_LOCK = threading.Lock()


def read(path):
    if path.is_symlink() or not path.is_file():
        return ''
    return path.read_text(errors='replace')


def tail(path, limit):
    if path.is_symlink() or not path.is_file():
        return []
    with path.open('rb') as stream:
        stream.seek(0,2)
        pos = stream.tell()
        chunk = b''
        while pos and chunk.count(b'\n') <= limit:
            start = max(0,pos-65536)
            stream.seek(start)
            chunk = stream.read(pos-start) + chunk
            pos = start
    return chunk.decode(errors='replace').splitlines()[-limit:]


def file_signature(path):
    """Cheap change detection used by the live monitor."""
    if path.name.endswith('.jsonl'):
        return journal_signature(path)
    try:
        stat = path.stat()
    except OSError:
        return None
    return stat.st_mtime_ns, stat.st_size


def records(path):
    yield from iter_records(path)


def limited_records(path, limit):
    """Decode only the recent ledger tail for a live monitor response."""
    rows = list(iter_records(path, limit=limit, newest_first=True))
    yield from reversed(rows)


def runtime_events(folder, limit=200):
    """Return a bounded, dashboard-safe view of typed runtime events.

    Events are an append-only operational ledger. Keep polling cheap while
    retaining provenance for the attempt that produced each event.
    """
    rows = []
    for event in limited_records(folder/'runtime-events.jsonl', limit):
        if not isinstance(event, dict) or not event.get('kind'):
            continue
        payload = event.get('payload') if isinstance(event.get('payload'), dict) else {}
        rows.append({
            'timestamp': event.get('timestamp', ''),
            'kind': event.get('kind'),
            'producer': payload.get('role') or payload.get('model') or event.get('kind'),
            'numerator': payload.get('numerator', payload.get('tokens', payload.get('success'))),
            'denominator': payload.get('denominator', payload.get('input_tokens')),
            'source': payload.get('source') or payload.get('source_attempt') or payload.get('attempt_id'),
            'payload': payload,
        })
    return rows


def intervention_records(folder, limit=100):
    """Expose bounded, measurable harness interventions to the dashboard."""
    records, followups = {}, {}
    for row in limited_records(folder/'harness-learning.jsonl', limit):
        if row.get('role') != 'harness':
            continue
        if row.get('event') == 'intervention':
            records[row.get('event_id')] = row
        elif row.get('event') == 'intervention_followup':
            followups[row.get('intervention_id')] = row
    rows = []
    for event_id, row in records.items():
        merged = dict(row)
        followup = followups.get(event_id, {})
        for key in ('after_cohort', 'parser_gain', 'diagnostic_gain',
                    'regression_risk', 'rollback', 'prompt_sample_n', 'prompt_passed',
                    'prompt_missed', 'prompt_pass_rate', 'prompt_mean_reward',
                    'prompt_cases', 'issue_status', 'disposition'):
            if key in followup:
                merged[key] = followup[key]
        rows.append({key: merged.get(key) for key in (
            'timestamp', 'event_id', 'status', 'request_id', 'patch_id', 'model', 'reason',
            'cost', 'before_cohort', 'after_cohort', 'parser_gain',
            'diagnostic_gain', 'regression_risk', 'rollback', 'restart_required',
            'prompt_role', 'prompt_version', 'fixer_prompt_version',
            'prompt_sample_n', 'prompt_passed', 'prompt_missed',
            'prompt_pass_rate', 'prompt_mean_reward', 'issue_status', 'disposition')})
    return rows


def dashboard_row(row):
    """Keep the monitor payload small without changing the on-disk ledger.

    Solver receipts contain full fishbone histories and generated artifacts.
    Those are useful to the worker, but sending them for every recent row made
    the dashboard response tens of megabytes.  The UI only needs the compact
    receipt fields and the current issue/pipeline summary.
    """
    result = dict(row)
    solve = row.get('solve')
    if not isinstance(solve, dict):
        return result
    compact = dict(solve)
    harness = compact.get('harness')
    if isinstance(harness, dict):
        compact['harness'] = {k:harness.get(k) for k in ('active','issue','resolved')}
    investigation = compact.get('investigation')
    if isinstance(investigation, dict):
        compact['investigation'] = {k:investigation.get(k) for k in
                                    ('id','action','decision','helper','next_probe','reason','residual')}
    compact.pop('charts', None)
    result['solve'] = compact
    return result


def _research_fields():
    return ('id book model mutation helper seconds prompt_eval_count eval_count '
            'learning token_trial arm offer_id distinct_credit base_id probe hypothesis returned checks '
            'improvement passed reject_stage ast_key card_id review cause quality hurdle hurdle_arm cost candidate_delta '
            'precision recall definition_f1 exact_f1 exact_entries expected').split()


def _append_research(cache, row):
    row_id = row.get('id', row.get('attempt'))
    if isinstance(row_id, int):
        cache['last_id'] = max(cache.get('last_id', 0), row_id)
    if not row.get('helper'):
        return
    item = {k:row[k] for k in _research_fields() if k in row}
    cache['metrics'][row['id']] = item
    if row.get('learning'):
        item['value'] = cache['replay'].observe(row)
        item['error'] = bool(row.get('error'))
        item['ast_key'] = bool(item.get('ast_key'))
        if row.get('mutation') == 'diverse':
            item['pool'] = pool_size(cache['folder'],row['id'])
        cache['history'].append(item)


def _scan_archive(folder):
    """Build or incrementally extend the compact SIM archive cache."""
    key = folder.name
    path = folder/'scores.jsonl'
    current_signature = journal_signature(path)
    with _ARCHIVE_LOCK:
        cache = _ARCHIVE_CACHE.get(key)
        if cache and cache.get('scanning'):
            return cache
        if cache and cache.get('ready'):
            if cache.get('signature') == current_signature:
                return cache
            cache['scanning'] = True
        else:
            cache = dict(folder=folder, history=[], metrics={}, replay=code_value.Replay(),
                         last_id=0, signature=None, ready=False, scanning=True)
            _ARCHIVE_CACHE[key] = cache
    try:
        for row in iter_records(path, after_id=cache.get('last_id', 0)):
            _append_research(cache, row)
        cache['traces'] = sim_links.lineage(cache['history'],cache['metrics'])
        cache['signature'] = current_signature
        cache['ready'] = True
    finally:
        with _ARCHIVE_LOCK:
            cache['scanning'] = False
    return cache


def _start_archive_scan(folder):
    key = folder.name
    with _ARCHIVE_LOCK:
        cache = _ARCHIVE_CACHE.get(key)
        if cache and (cache.get('ready') or cache.get('scanning')):
            return cache
        cache = dict(folder=folder, history=[], metrics={}, replay=code_value.Replay(),
                     last_id=0, signature=None, ready=False, scanning=False)
        _ARCHIVE_CACHE[key] = cache
    def worker():
        try:
            _scan_archive(folder)
        except (OSError, ValueError, TypeError):
            with _ARCHIVE_LOCK:
                cache['scanning'] = False
    threading.Thread(target=worker,name='dashboard-archive-scan',daemon=True).start()
    return cache


@lru_cache(maxsize=4096)
def pool_size(folder, number):
    try:
        draws = json.loads(read(folder/f'{number}.draws.json'))
        return sum('rejected' not in d for d in draws)
    except (ValueError, TypeError):
        return None


@lru_cache(maxsize=4)
def research(folder, version, limit=0):
    """Compact history for the adaptive panels.

    The live monitor deliberately uses a bounded tail. Full replay remains
    available when an archived run is selected, while a running study becomes
    responsive even when its score ledger contains thousands of attempts.
    """
    fields = ('id book model mutation helper seconds prompt_eval_count eval_count '
              'learning token_trial arm offer_id distinct_credit base_id probe hypothesis returned checks '
              'improvement passed reject_stage ast_key card_id review cause quality hurdle hurdle_arm cost candidate_delta '
              'precision recall definition_f1 exact_f1 exact_entries expected').split()
    history, metrics = [], {}
    replay = code_value.Replay()
    source = records(folder/'scores.jsonl') if not limit else limited_records(folder/'scores.jsonl', limit)
    for r in source:
        if not r.get('helper'):
            continue
        item = {k:r[k] for k in fields if k in r}
        metrics[r['id']] = item
        if r.get('learning'):
            item['value'] = replay.observe(r)
            item['error'] = bool(r.get('error'))
            item['ast_key'] = bool(item.get('ast_key'))
            if r['mutation'] == 'diverse':
                item['pool'] = pool_size(folder,r['id'])
            history.append(item)
    return history, metrics, sim_links.lineage(history,metrics), replay


def analytics(folder, progress, number=None):
    version = journal_signature(folder/'scores.jsonl')
    live = active_study(folder)
    # Replaying a large historical ledger in the request thread can outlast
    # the browser's poll timeout. Build it in the background for both live
    # and archived runs, then incrementally catch up once the cache is ready.
    archive = _start_archive_scan(folder)
    if archive.get('ready'):
        archive = _scan_archive(folder)
    if archive.get('ready'):
        history, metrics, traces, replay = (archive['history'], archive['metrics'],
                                           archive.get('traces',{}), archive['replay'])
        archive_status = 'ready'
    else:
        history, metrics, traces, replay = research(folder, version, _LIVE_HISTORY_LIMIT)
        archive_status = 'warming'
    baselines = {r['book']:r for r in records(folder/'baselines.jsonl')}
    best = {}
    for n, ref in progress['learning']['incumbents'].items():
        source = metrics.get(ref['id']) if ref['id'] else baselines.get(int(n))
        if source:
            best[n] = {k:source.get(k) for k in ('precision','recall','definition_f1',
                                                'exact_f1','exact_entries','expected')}
    transfers = [{k:r[k] for k in ('source','book','passed')}
                 for r in records(folder/'transfers.jsonl')]
    chart = read(folder/'hypotheses.md').partition('```mermaid')[2].partition('```')[0].strip()
    detail = replay.detail(folder,metrics,baselines,number)
    return dict(codeValue=detail,traces=traces, history=history, best=best, transfers=transfers, chart=chart,
                archive_complete=archive_status=='ready',
                history_limit=_LIVE_HISTORY_LIMIT if archive_status!='ready' else None,
                archive_status=archive_status, archive_attempts=len(history))


def snapshot_signature(folder):
    """Files which can affect the JSON returned to a browser poll."""
    paths = [folder/'run.json', folder/'scores.jsonl', folder/'progress.json',
             folder/'issues'/'index.json', folder/'run.log', folder/'runtime-events.jsonl',
             folder/'harness-learning.jsonl', folder/'startup-heartbeat.json', ROOT/'.meta.lock']
    mutation = ROOT/'mutations'/'latest'
    if mutation.is_symlink() or mutation.is_dir():
        paths.extend((mutation/'snapshot.json', mutation/'testgen.jsonl'))
    return tuple(file_signature(path) for path in paths) + (('active', active_study(folder)),)


def active_study(folder):
    # The operator and a standalone viewer may run in separate PID namespaces.
    lock = ROOT/'.meta.lock'
    if lock.is_symlink() or not lock.is_file() or (ROOT/'meta-latest').resolve() != folder.resolve():
        return False
    with lock.open('rb') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
    return False


def mutation_snapshot(folder):
    root = ROOT/'mutations'
    current = (root/'latest').resolve()
    if root.is_symlink() or current.parent!=root.resolve():
        return None
    signature = (file_signature(current/'snapshot.json'), file_signature(current/'testgen.jsonl'),
                 file_signature(root/'.lock'), active_study(folder))
    cached = _MUTATION_CACHE.get(folder.name)
    if cached and cached[0] == signature:
        return cached[1]
    state = json.loads(read(current/'snapshot.json') or '{}')
    if state.get('study')!=folder.name:
        return None
    if state.get('status')=='Running' and (root/'.lock').is_file():
        with (root/'.lock').open('rb') as lock:
            try:
                fcntl.flock(lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
                state['status'] = 'Interrupted'
            except BlockingIOError:
                pass
    # The test-generation ledger can be much larger than the browser needs.
    # Keep the live view bounded; archived runs still expose their full state
    # through the experiment artifacts rather than blocking every poll.
    diagnostic_rows = list(limited_records(current/'testgen.jsonl', 500))
    state['diagnostics'] = [{k:r.get(k) for k in ('model','book','helper','status',
                             'diagnostic_gain','kg_per_second','cost')}
                            for r in diagnostic_rows]
    state['diagnostics_complete'] = len(diagnostic_rows) < 500
    state.pop('pid',None)
    _MUTATION_CACHE[folder.name] = (signature, state)
    while len(_MUTATION_CACHE) > _MUTATION_CACHE_LIMIT:
        _MUTATION_CACHE.pop(next(iter(_MUTATION_CACHE)))
    return state


def snapshot(name='', number='', value=''):
    folders = sorted((d for d in ROOT.glob('*') if not d.is_symlink() and d.is_dir()
                      and ((d/'run.json').is_file() or (d/'initial.txt').is_file() and (d/'scores.jsonl').is_file())),
                     key=lambda d:d.stat().st_mtime, reverse=True)
    if not folders:
        return {'runs':[]}
    def activity(folder):
        stamps = [folder.stat().st_mtime_ns]
        for filename in ('scores.jsonl','run.log','runtime-events.jsonl','progress.json'):
            signature = file_signature(folder/filename)
            if isinstance(signature, tuple) and signature and isinstance(signature[0], tuple):
                stamps.extend(item[0] for item in signature
                              if isinstance(item, tuple) and item and isinstance(item[0], int))
            elif isinstance(signature, tuple) and signature and isinstance(signature[0], int):
                stamps.append(signature[0])
            elif isinstance(signature, int):
                stamps.append(signature)
        return max(stamp for stamp in stamps if isinstance(stamp, int))
    # A full browser reload clears the selected run. Follow the freshest
    # ledger so a live meta study remains selected even when `latest` points
    # at an older single-book run.
    folder = next((d for d in folders if d.name == name), max(folders,key=activity))
    cache_key = (folder.name, number, value)
    signature = snapshot_signature(folder)
    cached = _SNAPSHOT_CACHE.get(cache_key)
    if cached and cached[0] == signature:
        return cached[1]
    meta = json.loads(read(folder/'run.json') or '{}')
    live = bool(meta.get('meta') and active_study(folder))
    rows = []
    row_limit = _LIVE_HISTORY_LIMIT if live else 500
    source = (iter_records(folder/'scores.jsonl', limit=row_limit, newest_first=True)
              if meta.get('meta') else iter_records(folder/'scores.jsonl'))
    rows_source = list(source)
    if meta.get('meta'):
        rows_source.reverse()
    for row in rows_source:
        row.setdefault('id', len(rows)+1)
        row.setdefault('model', 'qwen2.5-coder:7b')
        row.setdefault('metric_version','legacy-distinct-v1' if row.get('expected') else 'unscored')
        rows.append(dashboard_row(row))
    total = meta.get('total', len(rows))
    progress = {}
    if meta.get('meta'):
        meta = {k:v for k,v in meta.items() if k!='sources'}
        progress = json.loads(read(folder/'progress.json') or '{}')
        issue_index = json.loads(read(folder/'issues'/'index.json') or '{}')
        if issue_index:
            progress.setdefault('investigations', {}).update(issue_index)
        total = rows[-1]['id'] if rows else 0
    status = 'Complete'
    if meta and not read(folder/'complete'):
        status = 'Stopped' if read(folder/'stopped') else 'Running'
        if status == 'Running':
            try:
                os.kill(meta['pid'], 0)
            except ProcessLookupError:
                if not (meta.get('meta') and active_study(folder)):
                    status = 'Interrupted'
            except PermissionError:
                pass  # The process exists but belongs to another user.
    current = min(total, len(rows)+int(status=='Running'))
    if meta.get('meta') and status=='Running':
        current = total+1
    if number.isdecimal() and len(number)<9 and 0 < int(number) <= current:
        current = int(number)
    prompt = read(folder/f'{current}.prompt.txt')
    notes = prompt.partition('long programs cost points.\n')[2]
    for prefix in ('Invent a new strategy.', 'Improve the best candidate', 'Diagnose the latest',
                   'Find a simpler, more accurate', 'This candidate already passes'):
        notes = notes.split('\n'+prefix)[0]
    if meta.get('meta'):
        notes = read(folder/f'{current}.notes.txt')
    selection = int(value) if value.isdecimal() and len(value)<10 else None
    extra = analytics(folder,progress,selection) if progress.get('learning',{}).get('attempts') else {}
    if meta.get('meta'):
        extra['mutations'] = mutation_snapshot(folder)
    events = runtime_events(folder)
    interventions = intervention_records(folder)
    heartbeat = {}
    try:
        heartbeat = json.loads(read(folder/'startup-heartbeat.json') or '{}')
    except (TypeError, ValueError):
        pass
    result = dict(analytics=extra, runtimeEvents=events, interventions=interventions,
                  startupHeartbeat=heartbeat,
                  progress=progress,
                  runs=[d.name for d in folders], name=folder.name, status=status, total=total,
                  meta=meta, rows=rows, current=current, notes=notes,
                  log=tail(folder/'run.log',8))
    _SNAPSHOT_CACHE[cache_key] = (signature, result)
    if len(_SNAPSHOT_CACHE) > _SNAPSHOT_CACHE_LIMIT:
        _SNAPSHOT_CACHE.pop(next(iter(_SNAPSHOT_CACHE)))
    return result


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def handle(self):
        # The browser can cancel a poll while we serialize a large snapshot.
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            return

    def do_GET(self):
        if self.headers.get('Host') not in {f'{host}:{self.server.server_port}'
                                            for host in ('127.0.0.1', 'localhost')}:
            return self.send_error(403)
        url = urlsplit(self.path)
        if url.path == '/':
            data, mime = HTML.read_bytes(), 'text/html'
        elif url.path == '/state':
            query = parse_qs(url.query)
            data = json.dumps(snapshot(query.get('run',[''])[0], query.get('at',[''])[0],
                                       query.get('value',[''])[0])).encode()
            mime = 'application/json'
        else:
            return self.send_error(404)
        self.send_response(200)
        self.send_header('Content-Type', mime+'; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def listen(port):
    return ThreadingHTTPServer(('127.0.0.1', port), Handler)

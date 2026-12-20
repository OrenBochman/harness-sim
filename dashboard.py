"""Read-only loopback monitor. Never serve files from the runs directory."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import fcntl
import sim_links
import code_value
from functools import lru_cache
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

ROOT = Path(__file__).resolve().parent/'experiments'/'runs'
HTML = Path(__file__).with_name('dashboard.html')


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


def records(path):
    if path.is_symlink() or not path.is_file():
        return
    with path.open() as stream:
        for line in stream:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue  # An append may still be in progress.


@lru_cache(maxsize=4096)
def pool_size(folder, number):
    try:
        draws = json.loads(read(folder/f'{number}.draws.json'))
        return sum('rejected' not in d for d in draws)
    except (ValueError, TypeError):
        return None


@lru_cache(maxsize=2)
def research(folder, version):
    """Compact history for the adaptive panels. Refresh after a committed score."""
    fields = ('id book model mutation helper seconds prompt_eval_count eval_count '
              'learning token_trial arm offer_id distinct_credit base_id probe hypothesis returned checks '
              'improvement passed reject_stage ast_key card_id review cause quality hurdle hurdle_arm cost candidate_delta '
              'precision recall definition_f1 exact_f1 exact_entries expected').split()
    history, metrics = [], {}
    replay = code_value.Replay()
    for r in records(folder/'scores.jsonl'):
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
    version = (folder/'scores.jsonl').stat().st_mtime_ns
    history, metrics, traces, replay = research(folder, version)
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
    return dict(codeValue=detail,traces=traces, history=history, best=best, transfers=transfers, chart=chart)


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
    state['diagnostics'] = [{k:r.get(k) for k in ('model','book','helper','status',
                             'diagnostic_gain','kg_per_second','cost')}
                            for r in records(current/'testgen.jsonl')]
    state.pop('pid',None)
    return state


def snapshot(name='', number='', value=''):
    folders = sorted((d for d in ROOT.glob('*') if not d.is_symlink() and d.is_dir()
                      and ((d/'run.json').is_file() or (d/'initial.txt').is_file() and (d/'scores.jsonl').is_file())),
                     key=lambda d:d.stat().st_mtime, reverse=True)
    if not folders:
        return {'runs':[]}
    latest = (ROOT/'latest').resolve()
    folder = next((d for d in folders if d.name == name), latest if latest in folders else folders[0])
    meta = json.loads(read(folder/'run.json') or '{}')
    rows = []
    for line in tail(folder/'scores.jsonl',500) if meta.get('meta') else read(folder/'scores.jsonl').splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        row.setdefault('id', len(rows)+1)
        row.setdefault('model', 'qwen2.5-coder:7b')
        row.setdefault('metric_version','legacy-distinct-v1' if row.get('expected') else 'unscored')
        rows.append(row)
    total = meta.get('total', len(rows))
    progress = {}
    if meta.get('meta'):
        meta = {k:v for k,v in meta.items() if k!='sources'}
        progress = json.loads(read(folder/'progress.json') or '{}')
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
    return dict(analytics=extra,progress=progress,runs=[d.name for d in folders], name=folder.name, status=status, total=total,
                meta=meta, rows=rows, current=current, notes=notes,
                log=tail(folder/'run.log',8))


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

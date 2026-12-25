"""Run locally from the project root or browse previous experiments."""
import argparse
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import traceback
import fcntl
from threading import Thread
import webbrowser

import dashboard
import sim_trial as sim
from experiment_journal import has_journal, iter_records, migrate_run, scored_count


@contextmanager
def monitor(port, browser):
    if port is None:
        yield
        return
    try:
        server = dashboard.listen(port)
    except OSError:
        # A standalone ``experiment watch`` may already own the port. Do not
        # create a second random-port dashboard during handoff/resume: the
        # study shares run artifacts with the existing viewer, so it can
        # continue without starting another server.
        print(f'Dashboard port {port} is already in use; using the existing monitor.',
              flush=True)
        yield
        return
    url = f'http://127.0.0.1:{server.server_port}/'
    print(f'Dashboard  {url}')
    with server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            if browser:
                webbrowser.open(url)
            yield
        finally:
            server.shutdown()
            worker.join()


def start(args):
    name = datetime.now().strftime('%Y%m%d-%H%M%S-%f') + f'-book{args.book}'
    root = dashboard.ROOT
    folder = root/name
    folder.mkdir(mode=0o700, parents=True)
    models = sim.MODEL_SETS[args.model]
    meta = dict(models=models, book=args.book, total=len(models)*args.attempts,
                schedule=args.schedule, adaptive=not args.fixed_harness,
                mode=args.memory, attempts=args.attempts, limit=args.limit, pid=os.getpid())
    (folder/'run.json').write_text(json.dumps(meta))
    with (folder/'run.log').open('x', buffering=1) as log:
        def report(message):
            line = f'{datetime.now():%H:%M:%S}  {message}'
            print(line, file=log)
            print(line, flush=True)

        link = root/('.'+name)
        link.symlink_to(name)
        link.replace(root/'latest')
        print(f'Run folder  {folder}\nFollow  tail -F {folder}/run.log')
        report(f"Book {args.book} · {meta['total']} attempts · loading reference")
        try:
            with monitor(None if args.no_web else args.port, args.open):
                sim.run(*sim.trial.load_trial(args.book), folder, args.attempts,
                        models=models, mode=args.memory, limit=args.limit, report=report,
                        schedule=args.schedule, adaptive=not args.fixed_harness)
                report('Complete. Browse results with ./experiment watch')
        except (Exception, KeyboardInterrupt) as exc:
            reason = type(exc).__name__
            if isinstance(exc, ValueError) and str(exc) in (
                    'Invalid source number', 'Empty reference', 'Invalid reference',
                    'Isolated runner self-test failed'):
                reason = str(exc)
            report(f'Stopped ({reason}). Check book number, saved reference, Bubblewrap and Ollama.')
            (folder/'stopped').write_text(reason)
            return 1
    return 0


def journal_command(args):
    if args.journal_action == 'runs':
        result = []
        for folder in sorted(dashboard.ROOT.iterdir(), key=lambda item: item.name):
            if folder.is_symlink() or not folder.is_dir():
                continue
            scores = folder / 'scores.jsonl'
            if not has_journal(scores):
                continue
            count = scored_count(scores)
            if count or args.include_unscored:
                result.append({'run': folder.name, 'scored_rows': count})
        print(json.dumps(result, sort_keys=True))
        return 0
    run_path = Path(args.run)
    if not run_path.is_absolute():
        run_path = dashboard.ROOT / run_path
    run_path = run_path.resolve()
    if not run_path.is_relative_to(dashboard.ROOT.resolve()):
        raise ValueError('journal commands must stay under the experiment runs root')
    if args.journal_action == 'migrate':
        lock_path = dashboard.ROOT / '.meta.lock'
        with lock_path.open('a') as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError('stop the active meta experiment before migrating its journals') from exc
            result = migrate_run(run_path)
        print(json.dumps(result, sort_keys=True))
        return 0

    path = run_path / args.stream
    rows = list(iter_records(path, limit=args.limit, newest_first=args.limit is not None,
                             scored_only=args.scored_only))
    if args.limit is not None:
        rows.reverse()
    if args.summary:
        groups = defaultdict(list)
        for row in rows:
            groups[str(row.get('book', 'unassigned'))].append(row)
        summary = {}
        for book, items in sorted(groups.items()):
            quality = [float(r['quality']) for r in items
                       if isinstance(r.get('quality'), (int, float))]
            rewards = [float(r['reward']) for r in items
                       if isinstance(r.get('reward'), (int, float))]
            summary[book] = {
                'rows': len(items),
                'scored': sum(isinstance(r.get('passed'), bool)
                              or any(isinstance(r.get(k), (int, float))
                                     for k in ('quality', 'reward', 'score', 'exact_f1'))
                              for r in items),
                'passed': sum(r.get('passed') is True for r in items),
                'mean_quality': sum(quality) / len(quality) if quality else None,
                'mean_reward': sum(rewards) / len(rewards) if rewards else None,
            }
        print(json.dumps(summary, sort_keys=True))
    else:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False, sort_keys=True))
    return 0


def main():
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest='action', required=True)
    run = sub.add_parser('run', help='Launch a trial and live dashboard')
    mutation = sub.add_parser('mutate', help='Probe saved winning parsers without model calls')
    book_selection = mutation.add_mutually_exclusive_group()
    book_selection.add_argument('--refresh',action='store_true',help='Measure all saved winners, reusing compatible complete books')
    book_selection.add_argument('--books',default='10,14',help='Comma-separated solved book IDs')
    mutation.add_argument('--limit',type=int,default=0,help='Maximum mutations per book, 0 for all')
    mutation.add_argument('--resume',action='store_true',help='Continue the pinned mutation plan')
    sub.add_parser('hurdle',help='Replay adaptive scores in order without running parsers or models')
    tests = sub.add_parser('testgen',help='Generate synthetic tests for surviving mutations')
    tests.add_argument('--replay',action='store_true',help='Verify saved discoveries without model calls')
    tests.add_argument('--attempts',type=int,default=12,help='New model calls in addition to duplicate seed')
    tests.add_argument('--model',choices=[k for k,v in sim.MODEL_SETS.items() if len(v)==1],
                       default='qwen3.5:4b')
    lab = sub.add_parser('ddpp', help='Run an isolated token-level synthetic filter benchmark')
    lab.add_argument('--budget',type=int,default=12,help='Candidate masks per synthetic book')
    lab.add_argument('--seeds',type=int,default=10)
    lab.add_argument('--model',help='Optional Ollama model for cached next-token probabilities')
    watch = sub.add_parser('watch', help='Browse local results until Ctrl-C')
    journal = sub.add_parser('journal', help='Migrate and query segmented experiment journals')
    journal_sub = journal.add_subparsers(dest='journal_action', required=True)
    migrate = journal_sub.add_parser('migrate', help='Migrate stopped run JSONL journals to Parquet')
    migrate.add_argument('--run', default='meta-latest')
    query = journal_sub.add_parser('query', help='Read journal rows with optional scored-only filtering')
    query.add_argument('--run', default='meta-latest')
    query.add_argument('--stream', choices=('scores.jsonl', 'sim.jsonl',
                       'runtime-events.jsonl', 'coder-learning.jsonl',
                       'harness-learning.jsonl'), default='scores.jsonl')
    query.add_argument('--limit', type=int)
    query.add_argument('--scored-only', action='store_true')
    query.add_argument('--summary', action='store_true', help='Summarize by book without printing task text')
    runs = journal_sub.add_parser('runs', help='List scored runs, filtering out empty/unscored runs')
    runs.add_argument('--include-unscored', action='store_true')
    meta = sub.add_parser('meta', help='Continuous multi-book harness experiment')
    meta.add_argument('--books', default='all', help='all or comma-separated book numbers')
    meta.add_argument('--model', choices=sim.MODEL_SETS, default=None,
                      help='Solver model roster; defaults to all for new studies and can replace the roster on resume')
    meta.add_argument('--block-seconds', type=int, default=90)
    meta.add_argument('--attempts', type=int, default=0, help='Total new attempts, 0 until stopped')
    meta.add_argument('--portfolio', action='store_true',
                      help='New study only: add a diverse SIM retrieval arm')
    meta.add_argument('--rewind',type=int,choices=range(4),
                      help='Extra helper generations for duplicate or near ASTs (0 disables)')
    meta.add_argument('--parser-tokens', choices=('trial','constrained','boundary','off'),
                      help='DDPP trial (4 arms), constrained (7) or boundary and multi-objective (13)')
    meta.add_argument('--collaboration', choices=('trial','off'),
                      help='Compare targeted cross-model SIM requests with independent edits')
    meta.add_argument('--learn',action='store_true',help='Enable incumbent-based adaptive function search')
    meta.add_argument('--restart-ollama',action='store_true',help='Try systemd recovery after repeated outages')
    meta.add_argument('--harness-agent',action='store_true',help='Enable checkpoint-gated harness patch proposals')
    meta.add_argument('--harness-model',help='Local model used to propose harness diffs, or auto for adaptive selection')
    meta.add_argument('--harness-backend',choices=('ollama','codex-ollama'),default='ollama',
                      help='Proposal agent backend; codex-ollama runs Codex with a local Ollama model')
    meta.add_argument('--harness-models',default='qwen3.5:9b,robit/ornith:9b,qwen2.5-coder:7b,gemma4:e4b,qwen3.5:4b,qwen2.5-coder:1.5b,codegemma:2b',
                      help='Comma-separated adaptive harness model pool')
    meta.add_argument('--harness-threshold',type=int,default=None,
                      help='Repeated SIM requests before proposing a harness patch (default 2)')
    meta.add_argument('--thompson-half-life',type=float,default=None,
                      help='Discounted Thompson half-life in policy uses (default 30)')
    meta.add_argument('--embed-model',help='Optional local Ollama model for batched SIM embeddings')
    meta.add_argument('--functions', action='store_true',help='Generate one helper per attempt')
    meta.add_argument('--solve',type=int,help='Prioritize this book, then work through unsolved books. 0 returns to trials')
    meta.add_argument('--focus',choices=['pin','nearest','rotate'],help='Pin until solved or stopped, bounded nearest investigation, or rotation')
    meta.add_argument('--warmup',action=argparse.BooleanOptionalAction,default=None,
                      help='Calibrate each focused model once on first use, cached across restarts')
    #meta.add_argument('--focus-model',choices=['qwen2.5-coder:14b','qwen3-coder:30b','gemma4:26b','auto'],
    meta.add_argument('--focus-model',choices=['qwen2.5-coder:14b','qwen3-coder:30b','gemma4:26b','qwen3.8:27b','auto'],
                      help='Use one installed Ollama model throughout a pinned/nearest investigation')
    meta.add_argument('--hopper',action='store_true',help='Use graceful per-substep model hopping weighted by win chance / time')
    meta.add_argument('--thinking-model',choices=['qwen3.8:27b','qwen3-coder:30b','gemma4:26b'],
                      help='Model reserved for planning substeps; planning calls enable thinking')
    meta.add_argument('--new-focus',action='store_true',help='Reset the focus counters, preserving the saved parser and mutation history')
    meta.add_argument('--plan-requests',type=int,choices=range(6),help='Evidence requests per solver plan (default 2)')
    meta.add_argument('--replay-ast',action='store_true',help='Score the nine saved specialist choices on their original books')
    meta.add_argument('--replay-typeerrors',action='store_true',help='Repair and rescore the 27 historical TypeErrors before generation')
    meta.add_argument('--replay-rejected',action='store_true',help='Score recovered focused candidates before generation')
    meta.add_argument('--evidence-budget',type=int,help='Optional evidence units per repair (default 1200)')
    meta.add_argument('--test-alpha',type=float,help='Chance of generating an independent second test (default 0.2)')
    meta.add_argument('--hurdle',choices=('shadow','route'),help='Forecast only or route half of eligible helper choices')
    meta.add_argument('--refactor-14', action='store_true',
                      help='Prioritize a bounded functional conversion of solved Book 14')
    meta.add_argument('--handoff', action='store_true',help='Ask the active study to pause, then resume')
    meta.add_argument('--handoff-model',
                      choices=('qwen2.5-coder:1.5b','qwen2.5-coder:7b','qwen3.5:4b','codegemma:2b'),
                      help='Fast local model pool for this handoff; overrides resumed study models')
    meta.add_argument('--runtime-config', help='YAML/JSON runtime policy configuration for this study')
    meta.add_argument('--resume', action='store_true')
    meta.add_argument('--no-web', action='store_true')
    for cmd in (run, watch, meta):
        cmd.add_argument('--port', type=int, default=8765)
        cmd.add_argument('--open', action='store_true', help='Open in your default browser')
    run.add_argument('--book', required=True, type=int)
    run.add_argument('--model', choices=sim.MODEL_SETS, default='both')
    run.add_argument('--schedule', choices=('adaptive','blocked','sequential'), default='adaptive')
    run.add_argument('--fixed-harness', action='store_true', help='Disable failure-triggered repairs')
    run.add_argument('--memory', choices=('one','full','none'), default='one')
    run.add_argument('--limit', type=int, help='Override maximum output tokens (1–1536)')
    run.add_argument('--attempts', type=int, default=8, help='Attempts per model (default 8)')
    run.add_argument('--no-web', action='store_true')
    args = cli.parse_args()
    if args.action=='hurdle':
        import hurdle
        from meta_memory import records
        hurdle.report(records(dashboard.ROOT/'meta-latest'/'scores.jsonl'))
        return 0
    if args.action == 'journal':
        try:
            return journal_command(args)
        except (OSError, RuntimeError, ValueError) as exc:
            cli.error(f'Journal operation stopped · {exc}')
    if args.action=='testgen':
        import mutation_tests
        if args.attempts<0:
            cli.error('Use a nonnegative attempt count')
        try:
            return mutation_tests.run(args)
        except BlockingIOError:
            cli.error('Test generation already running')
        except (OSError,ValueError,KeyError) as exc:
            cli.error(f'Test generation stopped · {exc}')
    if args.action=='mutate':
        import mutation_trial
        if args.refresh and (args.resume or args.limit):
            cli.error('--refresh starts a complete plan. Use --resume alone after interruption.')
        if args.limit<0 or not all(n.isdecimal() for n in args.books.split(',')):
            cli.error('Use numeric book IDs and a nonnegative limit')
        try:
            return mutation_trial.run(args)
        except BlockingIOError:
            cli.error('A mutation experiment is already running')
        except Exception as exc:
            detail = str(exc) if isinstance(exc,ValueError) and str(exc).startswith(
                ('Book ', 'No saved ', 'Isolated runner')) else type(exc).__name__
            cli.error(f'Mutation experiment stopped · {detail}')
    if args.action=='ddpp':
        import ddpp
        try:
            return ddpp.benchmark(args,dashboard.ROOT/'ddpp'/datetime.now().strftime('%Y%m%d-%H%M%S-%f'))
        except (ValueError,OSError) as exc:
            cli.error(str(exc))
    if not 0 <= args.port <= 65535:
        cli.error('Invalid port')
    if args.action == 'meta':
        import meta_trial
        if args.focus_model and (not args.resume or args.focus not in ('pin','nearest')):
            cli.error('--focus-model requires --resume and --focus pin or nearest')
        if (args.focus or args.new_focus) and (not args.resume or args.solve==0):
            cli.error('--focus requires a resumed solver')
        if args.solve is not None and (args.solve<0 or not args.resume):
            cli.error('--solve requires --resume and a nonnegative book number')
        if args.evidence_budget is not None and args.evidence_budget<0:
            cli.error('--evidence-budget must be nonnegative')
        if args.test_alpha is not None and not 0<=args.test_alpha<=1:
            cli.error('--test-alpha must be between zero and one')
        if args.rewind and args.parser_tokens=='off':
            cli.error('Positive --rewind requires the parser token trial')
        if args.refactor_14 and not args.resume:
            cli.error('--refactor-14 requires --resume')
        if args.handoff and not args.resume:
            cli.error('--handoff requires --resume')
        if args.resume and args.portfolio:
            cli.error('Resume preserves the original arms. Use --portfolio for a new study.')
        if args.attempts < 0 or args.block_seconds <= 0:
            cli.error('Invalid meta budget')
        try:
            return meta_trial.run(args, monitor)
        except BlockingIOError:
            cli.error('A meta run is already active')
        except Exception as exc:
            detail = traceback.format_exc()
            traceback.print_exc(file=sys.stderr)
            try:
                (dashboard.ROOT/'meta-latest'/'error.traceback').write_text(detail)
            except OSError:
                pass
            print(f'Meta stopped ({type(exc).__name__}). Check book numbers, references, Ollama and free disk.',file=sys.stderr)
            return 1
    if args.action == 'run':
        if args.attempts < 1 or (args.limit is not None and not 1 <= args.limit <= 1536):
            cli.error('Invalid budget')
        return start(args)
    try:
        with monitor(args.port, args.open):
            from threading import Event
            Event().wait()
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main())

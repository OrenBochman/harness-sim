"""Offline replay of historical harness requests.

Extraction reads only an experiment scores ledger. Replay uses a synthetic or
current source checkout in a temporary copy and never promotes a patch. This
lets us measure whether a harness model can produce valid, test-passing diffs
before enabling it in the long-running experiment.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
from time import monotonic
from typing import Callable

from harness_agent import (HarnessImprovementLoop, HarnessPatchAgent, HarnessRequest,
                           PatchProposal, collect_coder_reviews, collect_requests)


def extract(scores: str | Path, output: str | Path, *, minimum: int = 1,
            limit: int = 0) -> int:
    requests = [r for r in collect_requests(scores) if r.count >= minimum]
    requests.sort(key=lambda r: (-r.count, str(r.source_attempt)))
    if limit:
        requests = requests[:limit]
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for request in requests:
            stream.write(json.dumps(asdict(request), sort_keys=True) + "\n")
    return len(requests)


def extract_coder_reviews(scores: str | Path, output: str | Path, *, minimum: int = 1,
                          limit: int = 0) -> int:
    reviews = [r for r in collect_coder_reviews(scores) if r.count >= minimum]
    reviews.sort(key=lambda r: (-r.count, str(r.source_attempt)))
    if limit:
        reviews = reviews[:limit]
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        for review in reviews:
            stream.write(json.dumps(asdict(review), sort_keys=True) + "\n")
    return len(reviews)


def _read_requests(path: str | Path) -> list[HarnessRequest]:
    result = []
    for line in Path(path).read_text(errors="replace").splitlines():
        if line.strip():
            result.append(HarnessRequest(**json.loads(line)))
    return result


def replay(requests_path: str | Path, repo: str | Path, output: str | Path,
           *, model: str = "qwen2.5-coder:7b", limit: int = 0,
           generator: Callable[[HarnessRequest], str] | None = None,
           test_command: tuple[str, ...] | None = None,
           progress_every: int = 1, show_exchange: bool = False) -> int:
    """Replay requests without modifying ``repo``."""
    requests = _read_requests(requests_path)
    if limit:
        requests = requests[:limit]
    progress_every = max(1, progress_every)
    print(f"Replay starting · {len(requests)} requests · model={model}", flush=True)
    loop = HarnessImprovementLoop(repo, model=model)
    if test_command:
        loop.agent.test_command = test_command
    path = Path(output)
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8") as stream:
        for number, request in enumerate(requests, 1):
            started = monotonic()
            if number == 1 or number % progress_every == 0:
                print(f"[{number}/{len(requests)}] starting {request.request_id} · count={request.count}", flush=True)
            record = dict(request_id=request.request_id, request=request.text,
                          source_attempt=request.source_attempt, count=request.count,
                          model=model)
            if show_exchange:
                print(f"\nREQUEST [{number}/{len(requests)}] {request.request_id}: {request.text}", flush=True)
            try:
                patch = generator(request) if generator else loop._generate(request, model)
                if not patch:
                    record.update(status="no_patch")
                else:
                    proposal = PatchProposal(request.request_id, patch)
                    ok, detail = loop.agent.check(proposal)
                    record.update(status="patch_passed" if ok else "patch_failed",
                                  detail=detail[-2000:], patch_id=proposal.patch_id)
            except ValueError as exc:
                record.update(status="contract_failure", detail=f"{type(exc).__name__}: {exc}")
            except Exception as exc:  # replay records failures instead of aborting the suite
                record.update(status="model_error", detail=f"{type(exc).__name__}: {exc}")
            if show_exchange and not generator:
                prompt = getattr(loop, "last_prompt", "")
                answer = getattr(loop, "last_answer", "")
                print("PROMPT:\n" + prompt[:6000], flush=True)
                print("RESPONSE:\n" + answer[:6000], flush=True)
            record["seconds"] = round(monotonic() - started, 3)
            stream.write(json.dumps(record, sort_keys=True) + "\n")
            # Make long replays observable and resumable even if a model call
            # is interrupted or Ollama goes away.
            stream.flush()
            if number == 1 or number % progress_every == 0:
                print(f"[{number}/{len(requests)}] {record['status']} · {record['seconds']}s", flush=True)
            count += 1
    print(f"Replay complete · {count} results · output={path}", flush=True)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    ex = sub.add_parser("extract", help="Extract historical requests from scores.jsonl")
    ex.add_argument("--scores", default="experiments/runs/meta-latest/scores.jsonl")
    ex.add_argument("--output", default=".harness/historical_requests.jsonl")
    ex.add_argument("--minimum", type=int, default=1)
    ex.add_argument("--limit", type=int, default=0)
    cr = sub.add_parser("extract-coder", help="Extract parser recommendations for triage, not harness replay")
    cr.add_argument("--scores", default="experiments/runs/meta-latest/scores.jsonl")
    cr.add_argument("--output", default=".harness/historical_coder_triage.jsonl")
    cr.add_argument("--minimum", type=int, default=1)
    cr.add_argument("--limit", type=int, default=0)
    rp = sub.add_parser("replay", help="Generate and test patches without promotion")
    rp.add_argument("--requests", default=".harness/historical_requests.jsonl")
    rp.add_argument("--repo", default=".")
    rp.add_argument("--output", default=".harness/harness_replay.jsonl")
    rp.add_argument("--model", default="qwen2.5-coder:7b")
    rp.add_argument("--limit", type=int, default=0)
    rp.add_argument("--progress-every", type=int, default=1,
                    help="Print start/completion progress every N requests")
    rp.add_argument("--show-exchange", action="store_true",
                    help="Print each request, bounded prompt, raw response, and status")
    args = parser.parse_args()
    if args.command == "extract":
        print(f"extracted {extract(args.scores, args.output, minimum=args.minimum, limit=args.limit)} requests")
    elif args.command == "extract-coder":
        print(f"extracted {extract_coder_reviews(args.scores, args.output, minimum=args.minimum, limit=args.limit)} coder reviews")
    else:
        print(f"replayed {replay(args.requests, args.repo, args.output, model=args.model,
                                 limit=args.limit, progress_every=args.progress_every,
                                 show_exchange=args.show_exchange)} requests")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

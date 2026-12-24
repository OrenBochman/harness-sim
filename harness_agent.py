"""Reversible harness-improvement agent.

This module deliberately separates *request collection* from *code promotion*.
An LLM or a human may supply a unified diff, but the agent will only accept
patches that stay inside the harness source tree, pass a dry-run, and pass the
configured synthetic/unit test command. Every promoted patch is reversible by
its saved patch id.

It never reads ``data/``. Use it with an experiment ``scores.jsonl`` or a
synthetic JSONL fixture only.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from time import monotonic
from typing import Any, Callable, Iterable
from urllib.error import HTTPError, URLError
import difflib

import hopper
from baml_contracts import EditProposal, parse_edit_response, parse_json_response
from harness import Context, run_agent
from harness.contracts import get_contract
from harness.prompts import apply_role_prompt, revision_id


# Models from local_models_use_cases.csv that are practical on an 8 GB GPU.
HARNESS_MODELS = (
    "qwen3.5:9b", "robit/ornith:9b", "qwen2.5-coder:7b",
    "gemma4:e4b", "qwen3.5:4b", "qwen2.5-coder:1.5b", "codegemma:2b",
)


def _safe_path(path: Path) -> None:
    blocked = {"data", "ingest", "injest", "injesr", "wiki"}
    if (any(part in blocked for part in path.parts)
            or any(part in blocked for part in path.resolve().parts)):
        raise ValueError("private data paths are not allowed")


def _safe_target(target: Path, *, allow_root_harness: bool = False) -> None:
    blocked = {"data", "ingest", "injest", "injesr", "wiki", "books", "references",
               "experiments", "runs", ".git", ".harness", "node_modules", "mermaid_files"}
    if any(part in blocked for part in target.parts):
        raise ValueError("target is outside the harness source tree")
    if any(part in {"test", "tests", "testing"} for part in target.parts) or (
            target.name.startswith("test_") or target.name.endswith("_test.py")):
        raise ValueError("harness repairs cannot modify test files")
    allowed_root_files = {
        "meta_trial.py", "solve_mode.py", "hopper.py", "dashboard.py",
        "plugins.py", "harness_agent.py", "baml_contracts.py", "plan_contract.py",
        "harness.runtime.yaml", "harness.runtime.yml", "harness.prompts.json",
    }
    if (len(target.parts) == 1 and target.name not in allowed_root_files
            and not (allow_root_harness and target.name == "harness.py")):
        raise ValueError("target is outside the approved harness repair scope")
    if target.parts and target.parts[0] == "harness":
        if target == Path("harness/contracts.py"):
            return
        if len(target.parts) != 2 or target.suffix != ".py":
            raise ValueError("harness package targets must be Python modules directly under harness/")
    elif len(target.parts) != 1:
        raise ValueError("target is outside the approved harness repair scope")


def _reject_symlink_path(root: Path, relative: Path) -> None:
    """Reject symlinks in a repository-relative target path."""
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValueError("symlinked harness targets are not allowed")


def edit_to_diff(repo: str | Path, edit: EditProposal) -> str:
    """Build a unified diff deterministically from one validated edit."""
    root = Path(repo).resolve()
    target = Path(edit.file)
    if target.is_absolute() or ".." in target.parts:
        raise ValueError("edit path escapes repository")
    _safe_target(target, allow_root_harness=True)
    if target.suffix not in {".py", ".md", ".toml", ".json", ".yaml", ".yml"}:
        raise ValueError("unsupported harness edit file type")
    path = root / target
    _reject_symlink_path(root, target)
    if not path.is_file():
        raise ValueError("edit target does not exist")
    source = path.read_text()
    occurrences = source.count(edit.old)
    if occurrences != 1:
        raise ValueError(f"old edit text occurs {occurrences} times; expected exactly once")
    after = source.replace(edit.old, edit.new, 1)
    before = source
    if before and not before.endswith("\n"):
        before += "\n"
    if after and not after.endswith("\n"):
        after += "\n"
    result = "".join(difflib.unified_diff(
        before.splitlines(True), after.splitlines(True),
        fromfile=f"a/{edit.file}", tofile=f"b/{edit.file}", n=3))
    if not result:
        raise ValueError("deterministic diff is empty")
    return result


def update_to_diff(repo: str | Path, update: dict[str, Any]) -> str:
    """Validate a typed harness action, then use the deterministic edit path."""
    action = update.get('action')
    target_text = str(update.get('target', ''))
    if action == 'update_prompt':
        from harness.roles import ROLE_POLICIES
        from harness.prompts import apply_role_prompt, revision_id
        role = target_text.strip()
        if role not in ROLE_POLICIES:
            raise ValueError('update_prompt target must be a registered agent role')
        old_text = str(update.get('old', ''))
        new_text = str(update.get('new', ''))
        if not new_text.strip() or len(new_text) > 4000:
            raise ValueError('prompt revision must contain 1 to 4000 characters')
        root = Path(repo).resolve()
        target = Path('harness.prompts.json')
        _safe_target(target)
        _reject_symlink_path(root, target)
        path = root / target
        source = path.read_text(encoding='utf-8') if path.is_file() else '{\n  "schema_version": 1,\n  "roles": {}\n}\n'
        try:
            config = json.loads(source)
        except json.JSONDecodeError as exc:
            raise ValueError('prompt config is not valid JSON') from exc
        if (not isinstance(config, dict) or config.get('schema_version') != 1
                or not isinstance(config.get('roles'), dict)):
            raise ValueError('prompt config has an unsupported shape')
        current = config['roles'].get(role, {})
        current_text = current.get('text', '') if isinstance(current, dict) else ''
        if current_text != old_text:
            raise ValueError('old prompt text does not match the current role revision')
        config['roles'][role] = {
            'text': new_text,
            'version': revision_id(role, new_text),
        }
        after = json.dumps(config, ensure_ascii=False, indent=2) + '\n'
        return ''.join(difflib.unified_diff(
            source.splitlines(True), after.splitlines(True),
            fromfile='a/harness.prompts.json', tofile='b/harness.prompts.json', n=3))
    target = Path(target_text)
    if action not in {'update_plugin', 'add_plugin', 'update_config', 'update_baml', 'edit_file'}:
        raise ValueError('unknown harness update action')
    if target.is_absolute() or '..' in target.parts:
        raise ValueError('update target escapes repository')
    if action == 'add_plugin' and target != Path('plugins.py'):
        # The model may describe a path, but it never chooses the destination.
        # Use only the final component as the module name and place it directly
        # under harness/.
        requested = Path(target.name)
        stem = requested.stem if requested.suffix else requested.name
        stem = re.sub(r'\W+', '_', stem).strip('_')
        if not stem:
            raise ValueError('add_plugin requires a usable module name')
        target = Path('harness') / f'{stem}.py'
    if action == 'update_plugin' and len(target.parts) > 2 and target.parts[0] == 'harness':
        # Resolve a model-supplied nested path to the direct module location
        # only when that exact basename already exists there.
        direct_target = Path('harness') / target.name
        if (Path(repo).resolve() / direct_target).is_file():
            target = direct_target
    _safe_target(target)
    if action == 'update_plugin':
        if target.name != 'plugins.py' and not (target.parts and target.parts[0] == 'harness'):
            raise ValueError('plugin actions must target plugins.py or harness modules')
    elif action == 'update_config':
        if target.name not in {'harness.runtime.yaml', 'harness.runtime.yml'}:
            raise ValueError('update_config must target harness.runtime.yaml')
    elif action == 'update_baml':
        if target.as_posix() not in {'harness/contracts.py', 'baml_contracts.py', 'plan_contract.py'}:
            raise ValueError('update_baml must target a contract module')
    repo_root = Path(repo).resolve()
    new_path = repo_root / target
    _reject_symlink_path(repo_root, target)
    if action == 'add_plugin' and not new_path.is_file():
        if target.suffix != '.py':
            raise ValueError('new plugins must be Python modules')
        content = str(update.get('new', ''))
        if not content.strip():
            raise ValueError('new plugin content is empty')
        if not content.endswith('\n'):
            content += '\n'
        try:
            tree = ast.parse(content)
        except SyntaxError as exc:
            raise ValueError(f'new plugin content must be valid Python (line {exc.lineno})') from exc
        defines_implementation = any(
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            for node in tree.body)
        registers_plugin = any(
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and any(isinstance(name, ast.Name)
                    and name.id in {'PLUGIN', 'PLUGIN_REGISTRY', 'PLUGIN_FACTORIES'}
                    for target_node in (node.targets if isinstance(node, ast.Assign)
                                        else [node.target])
                    for name in ast.walk(target_node))
            for node in tree.body)
        if not (defines_implementation or registers_plugin):
            raise ValueError("new plugin must define a function/class or plugin registration")
        return ''.join(difflib.unified_diff(
            [], content.splitlines(True), fromfile='/dev/null', tofile=f'b/{target}', n=3))
    if action == 'add_plugin' and target != Path('plugins.py'):
        raise ValueError('add_plugin module already exists; use update_plugin or edit_file')
    edit = EditProposal(file=str(target), old=str(update.get('old', '')),
                        new=str(update.get('new', '')), reason=str(update.get('reason', '')))
    return edit_to_diff(repo, edit)


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        return " ".join(_text(v) for v in value if _text(v))
    if isinstance(value, dict):
        for key in ("text", "content", "request", "complaint", "argument", "fix"):
            if value.get(key):
                return _text(value[key])
    return ""


@dataclass(frozen=True)
class HarnessRequest:
    text: str
    source_attempt: int | str
    book: int | str | None = None
    model: str | None = None
    count: int = 1
    request_id: str = ""
    kind: str = "harness_request"
    parent_request_id: str | None = None


def _key(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower()).strip()


def _is_harness_request(text: str) -> bool:
    """Reject compact outcome reports and retain actionable harness advice."""
    lowered = text.lower().strip()
    if not lowered or lowered.startswith(("unknown", "test harness")):
        return False
    if re.match(r"^book\s+\d+\.\s+hypothesis\b", lowered):
        return False
    if lowered.startswith("{"):
        return False
    if re.search(r"\b(?:first|second|last)\s+\w+(?:\s+\w+)?\s*:\s*\d+", lowered):
        return False
    generic = {"blocks", "accept_page", "accept_entry", "normalize", "missing",
               "definition", "split", "fuzz", "structural_probe", "structural probe",
               "anonymous", "anonymous structural probe", "duplicate ast", "typeerror"}
    if lowered in generic:
        return False
    words = re.findall(r"[a-z_]+", lowered)
    if len(words) <= 3 and not any(w in words for w in ("test", "tests", "regression", "retry", "harness")):
        return False
    if "no harness metadata" in lowered:
        return False
    # Historical review.harness mixes recommendations with reports. Reports
    # contain evaluator metrics and are not requests for an environment edit.
    report_markers = (r"\bexact\s+\d+/\d+", r"\brecall\b", r"\bprecision\b",
                      r"\bf1\b", r"\bmissing\s+\d+", r"\bwrong definitions\b",
                      r"\bordered\s+(true|false)\b")
    if any(re.search(marker, lowered) for marker in report_markers):
        return False
    if lowered.startswith("the harness is") or lowered.startswith("the harness is a"):
        return False
    return True


def collect_requests(path: str | Path) -> list[HarnessRequest]:
    """Collect and aggregate harness complaints from an experiment ledger."""
    path = Path(path)
    _safe_path(path)
    if path.is_symlink():
        raise ValueError("request ledger must not be a symlink")
    found: dict[str, HarnessRequest] = {}
    counts: Counter[str] = Counter()
    for line in path.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        candidates: list[Any] = []
        candidates.extend(row.get("harness_requests") or [])
        review = row.get("review") or {}
        review_harness = _text(review.get("harness"))
        if _is_harness_request(review_harness):
            candidates.append(review_harness)
        harness = row.get("harness") or {}
        # `problem` and `action` are often diagnostic summaries generated by
        # the evaluator, not requests to change the harness. Ingest only
        # explicit request/issue fields from the runtime harness record.
        for name in ("request", "issue"):
            if harness.get(name):
                candidates.append(harness[name])
        row_keys = set()
        for candidate in candidates:
            text = _text(candidate)
            if not text or text.lower() in {"none", "n/a", "no", "unresolved"}:
                continue
            key = _key(text)
            if key in row_keys or (review.get("harness") and text == _text(review.get("harness"))
                                  and not _is_harness_request(text)):
                continue
            row_keys.add(key)
            counts[key] += 1
            if key not in found:
                found[key] = HarnessRequest(text=text, source_attempt=row.get("id", "?"),
                                            book=row.get("book"), model=row.get("model"),
                                            request_id=hashlib.sha256(key.encode()).hexdigest()[:12],
                                            kind="harness_request")
    return [HarnessRequest(**{**asdict(req), "count": counts[key]})
            for key, req in found.items()]


def collect_coder_reviews(path: str | Path) -> list[HarnessRequest]:
    """Collect parser-fix recommendations separately from harness requests."""
    path = Path(path)
    _safe_path(path)
    found: dict[str, HarnessRequest] = {}
    counts: Counter[str] = Counter()
    for line in path.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        review = row.get("review") or {}
        text = _text(review.get("complaint") or review.get("fix"))
        if not text:
            continue
        key = _key(text)
        counts[key] += 1
        if key not in found:
            found[key] = HarnessRequest(text=text, source_attempt=row.get("id", "?"),
                                        book=row.get("book"), model=row.get("model"),
                                        request_id="coder-" + hashlib.sha256(key.encode()).hexdigest()[:12],
                                        kind="coder_review")
    return [HarnessRequest(**{**asdict(req), "count": counts[key]})
            for key, req in found.items()]


@dataclass
class PatchProposal:
    request_id: str
    patch: str
    tests: tuple[str, ...] = ()
    status: str = "proposed"
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    patch_id: str = ""

    def __post_init__(self) -> None:
        if not self.patch_id:
            self.patch_id = hashlib.sha256(self.patch.encode()).hexdigest()[:16]


class HarnessPatchAgent:
    """Stage, validate, promote, and roll back harness patches."""

    def __init__(self, repo: str | Path, store: str | Path | None = None,
                 test_command: tuple[str, ...] = ("python", "-m", "unittest", "discover",
                                                  "-s", "tests", "-t", ".", "-p", "test_*.py")):
        self.repo = Path(repo).resolve()
        _safe_path(self.repo)
        self.store = Path(store or self.repo / ".harness" / "patches")
        _safe_path(self.store)
        self.store.mkdir(parents=True, exist_ok=True)
        self.test_command = test_command
        self._checked: dict[str, str] = {}
        self._baseline_test_result: tuple[int, set[str]] | None = None
        self.last_validation: dict[str, str] = {}

    def _source_signature(self, proposal: PatchProposal) -> str:
        digest = hashlib.sha256(proposal.patch.encode())
        for name in sorted(self._files(proposal.patch)):
            path = self.repo / name
            _reject_symlink_path(self.repo, Path(name))
            digest.update(name.encode())
            if path.is_file():
                digest.update(path.read_bytes())
            else:
                digest.update(b"<missing>")
        return digest.hexdigest()

    @staticmethod
    def _files(patch: str) -> list[str]:
        files = []
        for line in patch.splitlines():
            if line.startswith("+++ b/"):
                files.append(line[6:].strip())
        return files

    @staticmethod
    def _test_failures(output: str) -> set[str]:
        return set(re.findall(r"^(?:FAIL|ERROR): ([^\r\n]+)", output, re.M))

    def validate_scope(self, patch: str) -> None:
        files = self._files(patch)
        if not files:
            raise ValueError("patch has no target files")
        for name in files:
            path = Path(name)
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"patch escapes repository: {name}")
            try:
                _safe_target(path, allow_root_harness=not (self.repo / "harness").is_dir())
            except ValueError as exc:
                raise ValueError(f"unsafe harness patch target: {name}") from exc
            if path.suffix not in {".py", ".md", ".toml", ".json", ".yaml", ".yml"}:
                raise ValueError(f"non-harness file in patch: {name}")
            _reject_symlink_path(self.repo, path)

    def _copy_for_check(self) -> Path:
        temp = Path(tempfile.mkdtemp(prefix="harness-patch-"))
        shutil.copytree(self.repo, temp / "repo", symlinks=True,
                        ignore=shutil.ignore_patterns(
                            ".git", "data", "__pycache__", ".harness", "runs"))
        return temp / "repo"

    def _baseline_test_failures(self) -> tuple[int, set[str]] | None:
        """Run the unpatched suite once per process for regression comparison."""
        if self._baseline_test_result is not None:
            return self._baseline_test_result
        baseline = self._copy_for_check()
        try:
            try:
                result = subprocess.run(list(self.test_command), cwd=baseline,
                                        capture_output=True, text=True, timeout=180)
            except subprocess.TimeoutExpired:
                return None
            self._baseline_test_result = (
                result.returncode, self._test_failures(result.stdout + result.stderr))
            return self._baseline_test_result
        finally:
            shutil.rmtree(baseline.parent, ignore_errors=True)

    def check(self, proposal: PatchProposal) -> tuple[bool, str]:
        self.validate_scope(proposal.patch)
        work = self._copy_for_check()
        try:
            patch_file = work.parent / "candidate.patch"
            patch_file.write_text(proposal.patch)
            checked = subprocess.run(["git", "apply", "--check", str(patch_file)], cwd=work,
                                     capture_output=True, text=True)
            if checked.returncode:
                return False, checked.stderr.strip() or "git apply --check failed"
            applied = subprocess.run(["git", "apply", str(patch_file)], cwd=work,
                                     capture_output=True, text=True)
            if applied.returncode:
                return False, applied.stderr.strip() or "patch application failed"
            for name in self._files(proposal.patch):
                if Path(name).suffix != '.py':
                    continue
                try:
                    ast.parse((work / name).read_text())
                except SyntaxError as exc:
                    return False, (f"Python syntax error in {name} line {exc.lineno}: "
                                   f"{exc.msg}")
            try:
                result = subprocess.run(list(self.test_command), cwd=work,
                                        capture_output=True, text=True, timeout=180)
            except subprocess.TimeoutExpired:
                return False, "synthetic harness test suite exceeded 180 seconds"
            output = result.stdout + result.stderr
            if result.returncode:
                failed = self._test_failures(output)
                baseline_result = self._baseline_test_failures()
                baseline_failures = baseline_result[1] if baseline_result else set()
                introduced = failed - baseline_failures
                if (baseline_result is not None and baseline_result[0] != 0
                        and failed and not introduced and baseline_failures):
                    summary = re.findall(
                        r"^(FAILED \([^\r\n]+\)|OK(?: \([^\r\n]+\))?)$", output, re.M)
                    detail = ("patch adds no test failures; baseline already fails "
                              f"{len(baseline_failures)} tests")
                    if summary:
                        detail += f"; candidate suite: {summary[-1]}"
                    self._checked[proposal.patch_id] = self._source_signature(proposal)
                    return True, detail
                summary = re.findall(r"^(FAILED \([^\r\n]+\)|OK(?: \([^\r\n]+\))?)$", output, re.M)
                detail = "test suite failed"
                if summary:
                    detail += ": " + summary[-1]
                if introduced:
                    detail += "; new cases: " + "; ".join(sorted(introduced)[:8])
                    if len(introduced) > 8:
                        detail += f"; plus {len(introduced)-8} more"
                elif failed:
                    detail += "; baseline comparison was inconclusive"
                return False, detail
            self._checked[proposal.patch_id] = self._source_signature(proposal)
            return True, output[-2000:]
        finally:
            shutil.rmtree(work.parent, ignore_errors=True)

    def save(self, proposal: PatchProposal) -> Path:
        self.validate_scope(proposal.patch)
        target = self.store / f"{proposal.patch_id}.patch"
        target.write_text(proposal.patch)
        (self.store / f"{proposal.patch_id}.json").write_text(json.dumps(asdict(proposal), indent=2))
        return target

    def save_rejection(self, proposal: PatchProposal, detail: str) -> None:
        """Keep a bounded local record so failed proposals can be diagnosed."""
        self.validate_scope(proposal.patch)
        proposal.status = "rejected"
        patch_path = self.store / f"{proposal.patch_id}.rejected.patch"
        meta_path = self.store / f"{proposal.patch_id}.rejected.json"
        patch_path.write_text(proposal.patch)
        metadata = asdict(proposal)
        metadata["rejection"] = detail[-4000:]
        meta_path.write_text(json.dumps(metadata, indent=2))
        old = sorted(self.store.glob("*.rejected.patch"), key=lambda p:p.stat().st_mtime_ns)
        for path in old[:-20]:
            path.unlink(missing_ok=True)
            path.with_suffix(".json").unlink(missing_ok=True)

    def promote(self, proposal: PatchProposal) -> Path:
        ok, detail = self.check(proposal)
        self.last_validation = {
            "status": "passed" if ok else "failed",
            "detail": detail[-2000:],
        }
        if not ok:
            self.save_rejection(proposal, detail)
            raise RuntimeError(f"patch rejected: {detail}")
        return self.apply_checked(proposal)

    def apply_checked(self, proposal: PatchProposal) -> Path:
        """Apply a proposal already checked by this agent without testing twice."""
        self.validate_scope(proposal.patch)
        signature = self._checked.pop(proposal.patch_id, None)
        if signature is None or signature != self._source_signature(proposal):
            raise RuntimeError("proposal has no current successful isolated validation")
        patch_file = self.save(proposal)
        applied = subprocess.run(["git", "apply", str(patch_file)], cwd=self.repo,
                                 capture_output=True, text=True)
        if applied.returncode:
            raise RuntimeError(applied.stderr.strip() or "promotion failed")
        proposal.status = "promoted"
        (self.store / f"{proposal.patch_id}.json").write_text(json.dumps(asdict(proposal), indent=2))
        return patch_file

    def rollback(self, patch_id: str) -> None:
        patch_file = self.store / f"{patch_id}.patch"
        if not patch_file.is_file():
            raise FileNotFoundError(patch_file)
        reverted = subprocess.run(["git", "apply", "-R", str(patch_file)], cwd=self.repo,
                                  capture_output=True, text=True)
        if reverted.returncode:
            raise RuntimeError(reverted.stderr.strip() or "rollback failed")
        meta = self.store / f"{patch_id}.json"
        if meta.is_file():
            record = json.loads(meta.read_text())
            record["status"] = "rolled_back"
            meta.write_text(json.dumps(record, indent=2))


class HarnessImprovementLoop:
    """Checkpoint-gated request-to-patch loop for the main experiment.

    The default generator is intentionally absent. Production runs must opt in
    with a model name. A successful promotion returns ``restart_required``;
    callers should checkpoint and resume so newly imported harness modules are
    actually used.
    """

    def __init__(self, repo: str | Path, *, model: str | None = None,
                 models: Iterable[str] | None = None, threshold: int = 3,
                 backend: str = "ollama",
                 report: Callable[[str], None] | None = None,
                 thompson_half_life: float = 30):
        self.repo = Path(repo).resolve()
        if backend not in {"ollama", "codex-ollama"}:
            raise ValueError("harness backend must be ollama or codex-ollama")
        self.backend = backend
        self.model = model
        chosen = tuple(dict.fromkeys(m for m in (models or ()) if m))
        self.models = chosen or ((model,) if model and model != "auto" else HARNESS_MODELS)
        self.threshold = max(1, threshold)
        self.report = report or (lambda message: None)
        self.agent = HarnessPatchAgent(self.repo)
        self.repair_context = Context()
        self.repair_context.plugin('plugins:repair_safety_plugin', {'agent': self.agent})
        self.repair_safety = self.repair_context.get('repair_safety_plugin')
        self.hopper = hopper.StickyHopper(self.models, seed=29,
                                          half_life=thompson_half_life)
        self.current_model: str | None = None
        self.last_prompt = ""
        self.last_prompt_metadata: dict[str, Any] = {}
        self.last_answer = ""
        self.last_update: dict[str, Any] = {}
        self.handled: set[str] = set()
        self.retry_after: dict[str, int] = {}
        self.retry_count: Counter[str] = Counter()
        self.last_failure: dict[str, str] = {}
        self.promoted_request_counts: dict[str, int] = {}
        self.intervention_history: str = ""
        self.pending_followups: dict[str, HarnessRequest] = {}
        self.max_retries = 5
        self._hopper_state_path: Path | None = None
        self._hopper_observations = 0

    def _load_hopper_state(self, scores_path: str | Path) -> None:
        path = Path(scores_path).resolve().parent / "hopper-state.json"
        if path.is_symlink():
            self.report("Hopper state is a symlink; starting with fresh policy state")
            return
        if self._hopper_state_path == path:
            return
        self._hopper_state_path = path
        if path.is_file():
            try:
                self.hopper.load_state(json.loads(path.read_text()))
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                self.report("Hopper state unreadable; starting with fresh policy state")

    def _checkpoint_hopper(self) -> None:
        if not self._hopper_state_path or self._hopper_observations % 20:
            return
        path = self._hopper_state_path
        temp = path.with_suffix(path.suffix + ".tmp")
        temp.write_text(json.dumps(self.hopper.state(), sort_keys=True))
        temp.replace(path)

    def _observe_hopper(self, model, win, seconds, switched):
        self.hopper.observe(model, win, seconds, switched=switched)
        self._hopper_observations += 1
        self._checkpoint_hopper()

    def _context(self, request_text: str = "") -> str:
        """Give the model a small real plugin example and relevant interfaces."""
        parts: list[str] = []

        def read(name: str) -> str:
            path = self.repo / name
            _reject_symlink_path(self.repo, Path(name))
            return path.read_text(errors="replace") if path.is_file() else ""

        plugins = read("plugins.py")
        factories = re.findall(r"^def ([a-z_]+_plugin)\(", plugins, re.M)
        parts.append("\nAVAILABLE PLUGIN FACTORIES: " + ", ".join(factories))
        logger_start = plugins.find("class LoggerPlugin:")
        logger_end = plugins.find("class BamlPlugin:", logger_start)
        logger_factory = plugins.find("def logger_plugin(", logger_end)
        if logger_start >= 0 and logger_end > logger_start:
            sample = plugins[logger_start:logger_end]
            if logger_factory >= 0:
                sample += plugins[logger_factory:plugins.find("\n\ndef ", logger_factory + 1)]
            parts.append("\n# REAL EXISTING PLUGIN EXAMPLE\n" + sample[:1500])

        prompt_source = read("harness.prompts.json")
        try:
            prompt_config = json.loads(prompt_source or '{"schema_version":1,"roles":{}}')
            prompt_roles = prompt_config.get("roles", {})
            parts.append("\n# CURRENT ROLE PROMPT REVISIONS\n" +
                         json.dumps(prompt_roles, ensure_ascii=False, sort_keys=True)[:1800])
        except (ValueError, AttributeError):
            parts.append("\n# CURRENT ROLE PROMPT REVISIONS\nInvalid prompt config; repair it before proposing an update.")

        context_source = read("harness/context.py")
        method_start = context_source.find("    def hot_swap(")
        method_end = context_source.find("\n    def close(", method_start)
        if method_start >= 0 and method_end > method_start:
            parts.append("\n# PLUGIN REGISTRATION AND HOT-SWAP API\n" +
                         context_source[method_start:method_end][:2000])

        solver_source = read("solve_mode.py")
        setup_start = solver_source.find("        self.tool_context = Context()")
        setup_end = solver_source.find("        self.value = focused_value.Shadow", setup_start)
        if setup_start >= 0 and setup_end > setup_start:
            parts.append("\n# ACTIVE SOLVER PLUGIN COMPOSITION\n" +
                         solver_source[setup_start:setup_end][:1900])
        call_start = solver_source.find("            role_tool = self.tool_context.get('active_agent_role')")
        call_end = solver_source.find("            return answer", call_start)
        if call_start >= 0 and call_end > call_start:
            parts.append("\n# ACTIVE AGENT CALL SITE\n" +
                         solver_source[call_start:call_end + len("            return answer")][:1300])

        lowered = request_text.lower()
        if any(word in lowered for word in ("contract", "baml", "json", "schema")):
            contracts = read("harness/contracts.py")
            start = contracts.find('    "harness_update":')
            if start >= 0:
                parts.append("\n# UPDATE CONTRACT\n" + contracts[start:start + 1300])
        return "".join(parts)[:5200]

    def _load_intervention_history(self, sim_path: str | Path | None,
                                   request_id: str) -> str:
        """Summarize this issue's prior attempts for the next fixer prompt."""
        if sim_path is None:
            return ""
        path = Path(sim_path).resolve().parent / "harness-learning.jsonl"
        try:
            _safe_path(path)
            if path.is_symlink() or not path.is_file():
                return ""
            rows = []
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if (isinstance(row, dict) and row.get("role") == "harness"
                        and row.get("request_id") == request_id
                        and row.get("event") in {"intervention", "intervention_followup"}):
                    rows.append(row)
        except (OSError, ValueError):
            return ""
        summaries = []
        for row in rows[-8:]:
            summary = {
                key: row.get(key) for key in (
                    "event", "status", "patch_id", "reason", "rationale",
                    "use_case", "activation_point", "expected_effect", "replay_check",
                    "changed_files", "validation_status", "validation_detail", "replay_status",
                    "replay_fixed", "replay_missed", "issue_metric_before",
                    "issue_metric_after", "regression_status", "rollback")
                if row.get(key) is not None
            }
            for key in ("before_cohort", "after_cohort"):
                if row.get(key) is not None:
                    summary[key] = row[key]
            summaries.append(summary)
        return json.dumps(summaries, sort_keys=True) if summaries else ""

    def _unwired_added_plugin(self, patch: str) -> tuple[str, str] | None:
        """Return (module, factory) for a newly added plugin with no caller."""
        added = re.search(r"--- /dev/null\n\+\+\+ b/(harness/([A-Za-z_][A-Za-z0-9_]*)\.py)", patch)
        if not added:
            return None
        relative, stem = added.group(1), added.group(2)
        target = self.repo / relative
        try:
            _reject_symlink_path(self.repo, Path(relative))
            source = target.read_text(encoding="utf-8")
            tree = ast.parse(source)
        except (OSError, SyntaxError, ValueError):
            return None
        factories = [node.name for node in tree.body
                     if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                     and (node.name.endswith("_plugin") or node.name.endswith("_validator"))]
        if len(factories) != 1:
            return None
        factory = factories[0]
        # A new source module needs a caller in the live solver composition.
        for caller in ("solve_mode.py", "plugins.py"):
            path = self.repo / caller
            try:
                _reject_symlink_path(self.repo, Path(caller))
                body = path.read_text(encoding="utf-8")
            except (OSError, ValueError):
                continue
            if factory in body or f"harness.{stem}" in body:
                return None
        return f"harness.{stem}", factory

    def _queue_plugin_integration(self, sim_path: str | Path | None,
                                  parent: HarnessRequest,
                                  plugin: tuple[str, str], model: str) -> HarnessRequest | None:
        if sim_path is None:
            return None
        module, factory = plugin
        suffix = hashlib.sha256(f"{parent.request_id}:{module}:{factory}".encode()).hexdigest()[:8]
        request_id = f"{parent.request_id}-integration-{suffix}"
        text = (f"Integrate plugin {module}:{factory} for the original use case: "
                f"{parent.text}. Add the active solver call site, define the input and observable "
                "behavior, and make the replay exercise that call. Keep the current run alive.")
        followup = HarnessRequest(text=text, source_attempt=parent.source_attempt,
                                  book=parent.book, model=model,
                                  count=max(self.threshold, 1), request_id=request_id,
                                  kind="integration_followup",
                                  parent_request_id=parent.request_id)
        path = Path(sim_path)
        try:
            _safe_path(path)
            if path.is_symlink():
                raise ValueError("simulation log must not be a symlink")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "kind": "harness_to_harness_followup",
                    "request_id": request_id,
                    "parent_request_id": parent.request_id,
                    "request": text,
                    "source_attempt": parent.source_attempt,
                    "book": parent.book,
                    "model": model,
                    "plugin": f"{module}:{factory}",
                    "intent": parent.text,
                }, sort_keys=True) + "\n")
        except (OSError, ValueError) as exc:
            self.report(f"Could not queue plugin integration follow-up: {exc}")
            return None
        self.pending_followups[request_id] = followup
        return followup

    @staticmethod
    def _correction_guidance(error: str) -> str:
        """Translate a validator error into a concrete next-response instruction."""
        lowered = error.lower()
        if "expected one json object" in lowered:
            return ("Return exactly one valid JSON object, with no prose or Markdown fences. "
                    "Escape newlines inside JSON string values.")
        if "valid python" in lowered or "plugin content" in lowered or "must define a function" in lowered:
            return ("Use action add_plugin only with a complete Python module in new. Do not put "
                    "YAML, a filename, Markdown, or explanations in new. Define a top-level "
                    "function/class or a named plugin registration; imports alone are not a plugin.")
        if "harness package targets" in lowered or "module name" in lowered:
            return ("For update_plugin, target an existing .py module directly under harness/. "
                    "For add_plugin, give a module name; the harness chooses the folder.")
        if "old prompt text" in lowered or "registered agent role" in lowered:
            return ("Use a registered role name exactly. Copy the current role modifier into old; "
                    "use an empty old value only when that role has no active modifier. Keep new concise.")
        if "module already exists" in lowered:
            return ("The proposed add_plugin target already exists. Change the action to "
                    "update_plugin and target that existing module directly under harness/. "
                    "Use an exact unique old snippet from SOURCE CONTEXT and a different new snippet.")
        if "outside the approved harness repair scope" in lowered:
            return ("Choose only an approved harness or solver file shown in SOURCE CONTEXT. "
                    "Do not choose a subdirectory outside harness/.")
        if "old edit text occurs" in lowered:
            return ("For an existing file, copy a shorter exact source snippet from SOURCE CONTEXT "
                    "that occurs once. If adding a module, use add_plugin and leave old empty.")
        if "identical" in lowered or "diff is empty" in lowered:
            return "Make a real change: old and new must differ and produce a non-empty edit."
        return "Correct the response to satisfy the reported local validation error exactly."

    def _generate(self, request: HarnessRequest, model: str | None = None,
                  retry_reason: str = "") -> str:
        model = model or self.model
        if not model:
            return ""
        prompt = ("You are the harness-maintenance agent. A repeated SIM request is below. "
                  "Choose exactly one action and return ONLY one JSON object with fields "
                  "action, target, old, new, reason, use_case, activation_point, "
                  "expected_effect, replay_check. Allowed actions are update_prompt "
                  "(add a role-specific prompt modifier), update_plugin "
                  "(modify an existing plugin), add_plugin (add a plugin implementation or "
                  "registration), update_config (modify harness.runtime.yaml), update_baml "
                  "(modify a contract module), and edit_file (a small supporting harness edit). "
                  "For update_prompt, target is a registered agent role, old is its exact current "
                  "prompt modifier (empty if none), and new is concise role-specific guidance. "
                  "Prompt modifiers are versioned by content hash and activate on the next call. "
                  "Keep prompt modifiers general: never include book text, reference content, "
                  "private data, credentials, or task-specific examples. Use this softer action "
                  "when wording can address the issue without code. "
                  "For other actions target is a repository-relative path except add_plugin, "
                  "where target is a module name. "
                  "For edits, old and new must be exact current text "
                  "snippets and must differ; the harness creates the unified diff itself. "
                  "Return one JSON object only, with double quoted keys and string values. "
                  "Do not return Markdown, code fences, commentary, or a diff. For add_plugin, "
                  "new must be complete Python source code only, never YAML or a description; "
                  "include a top-level implementation function/class or plugin registration. "
                  "Never touch data/, books, references, "
                  "credentials, or experiment output. Preserve existing behavior unless the request "
                  "requires a change. For update_plugin, target plugins.py or an existing Python "
                  "module directly inside harness/; do not use subdirectories. For update_baml, "
                  "use harness/contracts.py, baml_contracts.py, or plan_contract.py. For "
                  "add_plugin, give a module name; the harness uses the final name component and "
                  "places the new Python module directly under harness/. Never create a root-level "
                  "harness.py, because it shadows the harness/ package. Never put YAML or other "
                  "configuration text in a .py module; use update_config with "
                  "harness.runtime.yaml for configuration. Never target data, books, references, "
                  "experiments, run output, or vendored assets. If editing an "
                  "existing file, old must match exactly once. A plugin file alone is not a "
                  "complete fix: reason must name its active call site and expected behavior. "
                  "If a one-file action cannot also wire the plugin, make the first change "
                  "integration-ready and identify the precise follow-up intervention. "
                  "For runtime integration, call Context.hot_swap(module:function, options, name=...) "
                  "from the active solver path; importing a factory or adding a file alone does not "
                  "change runtime behavior. The integration follow-up should edit the live solver "
                  "call site shown in SOURCE CONTEXT and invoke the plugin on the intended input. "
                  "Use prior "
                  "intervention history to avoid failed edits, extend partial fixes, and recommend "
                  "rollback when measured evidence shows regression.\n\n"
                  "PROMPT-ONLY EXAMPLE (adapt the role and wording to the request):\n" +
                  r'''{"action":"update_prompt","target":"coder","old":"","new":"State the smallest evidence-backed change and preserve verified behavior.","reason":"Repeated edits ignore passing controls.","use_case":"The coder repeats broad edits after a regression.","activation_point":"the next coder call","expected_effect":"the edit targets the observed failure and keeps controls passing","replay_check":"replay the original failing case and its passing controls"}''' +
                  "\nUse update_prompt when focused guidance can address the issue. Use code changes only when the behavior requires them.\n\nREQUEST: " + request.text +
                  "\nCOUNT: " + str(request.count) + "\nSOURCE BOOK: " + str(request.book) +
                  ("\nFOLLOW-UP OF REQUEST: " + request.parent_request_id
                   if request.parent_request_id else "") +
                  ("\nPRIOR INTERVENTION HISTORY: " + self.intervention_history
                   if self.intervention_history else "") +
                  ("\nPREVIOUS HARNESS FAILURE: " + retry_reason +
                   "\nUse a different repair strategy; do not repeat the failed response." if retry_reason else "") +
                  "\n\nSOURCE CONTEXT:" + self._context(request.text))
        prompt, self.last_prompt_metadata = apply_role_prompt(
            "harness", prompt, self.repo / "harness.prompts.json")
        self.last_prompt = prompt
        schema = get_contract("harness_update")
        runtime = Context( state={"repo": str(self.repo)})
        plugin_spec = ("plugins:codex_ollama_plugin" if self.backend == "codex-ollama"
                       else "plugins:ollama_plugin")
        plugin_options = ({"model": model, "repo": self.repo}
                          if self.backend == "codex-ollama" else
                          {"model": model, "limit": 900})
        runtime.plugin(plugin_spec, plugin_options, name="ollama_plugin")
        runtime.plugin("plugins:baml_plugin", {"contracts": {"harness_update": schema}})
        try:
            last_error: ValueError | None = None
            for attempt in range(3):
                attempt_prompt = prompt
                if attempt and last_error:
                    guidance = self._correction_guidance(str(last_error))
                    attempt_prompt += (
                        f"\nCORRECTION REQUIRED (attempt {attempt + 1}/3): the previous response "
                        "failed local validation with this exact issue: "
                        + str(last_error)[:300]
                        + "\nDo this: " + guidance
                    )
                try:
                    try:
                        answer = run_agent(runtime, attempt_prompt,
                                           seed=9017 + request.count + attempt,
                                           temperature=.2, limit=900, schema=schema,
                                           contract="harness_update")
                    except HTTPError as exc:
                        if exc.code != 400:
                            raise
                        # Some Ollama model/template combinations reject schema mode.
                        answer = run_agent(runtime, attempt_prompt +
                                           "\nReturn exactly one JSON object matching the contract. "
                                           "No code fences or explanation; new plugin content is Python.",
                                           seed=9018 + request.count + attempt,
                                           temperature=.2, limit=900,
                                           contract="harness_update")
                    self.last_answer = answer
                    update = parse_json_response(answer, schema)
                    patch = update_to_diff(self.repo, update)
                    self.last_update = update
                    return patch
                except ValueError as exc:
                    last_error = exc
                    if attempt < 2:
                        self.report(
                            f"Harness model {model} response {attempt + 1}/3 rejected: "
                            f"{exc}; requesting a specific correction")
                    else:
                        raise ValueError(
                            f"model update invalid after 3 attempts: {exc}") from exc
            raise last_error or ValueError("harness model returned no valid update")
        finally:
            runtime.close()

    def _retry_message(self, sim_path: str | Path | None, request: HarnessRequest,
                       reason: str, block: int) -> None:
        if sim_path is None:
            return
        message = {
            "kind": "harness_to_harness_retry",
            "source": "harness_repair",
            "target": "harness_repair",
            "request_id": request.request_id,
            "request": request.text,
            "intent": request.text,
            "use_case": request.text,
            "reason": reason[:500],
            "next_block": block + 1,
            "retry": self.retry_count[request.request_id],
            "book": request.book,
            "model": request.model,
        }
        path = Path(sim_path)
        try:
            _safe_path(path)
            if path.is_symlink():
                raise ValueError("simulation log must not be a symlink")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(message, sort_keys=True) + "\n")
        except (OSError, ValueError) as exc:
            self.report(f"Could not persist harness retry state: {exc}")

    def _restore_retry_state(self, sim_path: str | Path | None) -> None:
        """Restore retry counts after restart from the bounded runtime log tail."""
        if sim_path is None:
            return
        path = Path(sim_path)
        if path.is_symlink() or not path.is_file():
            return
        try:
            with path.open("rb") as stream:
                stream.seek(0, 2)
                size = stream.tell()
                stream.seek(max(0, size - 1_048_576))
                lines = stream.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return
        for line in lines:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            request_id = str(row.get("request_id", ""))
            if not request_id:
                continue
            if row.get("kind") == "harness_to_harness_retry":
                try:
                    self.retry_count[request_id] = max(
                        self.retry_count[request_id], int(row.get("retry", 0)))
                    self.retry_after[request_id] = max(
                        self.retry_after.get(request_id, 0), int(row.get("next_block", 0)))
                except (TypeError, ValueError):
                    continue
                self.last_failure[request_id] = str(row.get("reason", ""))[:500]
            elif row.get("kind") == "harness_to_harness_promoted":
                self.handled.add(request_id)
                try:
                    self.promoted_request_counts[request_id] = int(
                        row.get("request_count", 0))
                except (TypeError, ValueError):
                    self.promoted_request_counts[request_id] = 0
            elif row.get("kind") == "harness_to_harness_followup":
                try:
                    followup = HarnessRequest(
                        text=str(row["request"]),
                        source_attempt=row.get("source_attempt", "followup"),
                        book=row.get("book"), model=row.get("model"),
                        count=max(self.threshold, 1), request_id=request_id,
                        kind="integration_followup",
                        parent_request_id=row.get("parent_request_id"))
                except (KeyError, TypeError, ValueError):
                    continue
                self.pending_followups[request_id] = followup
            elif row.get("kind") == "harness_to_harness_followup_completed":
                self.pending_followups.pop(request_id, None)
            elif row.get("kind") == "harness_to_harness_rolled_back":
                self.handled.discard(request_id)
                self.last_failure[request_id] = str(row.get("reason", "rollback required"))[:500]
                try:
                    self.retry_after[request_id] = max(
                        self.retry_after.get(request_id, 0), int(row.get("next_block", 0)))
                except (TypeError, ValueError):
                    pass

    @staticmethod
    def _recent_failure(sim_path: str | Path | None, request_id: str) -> str:
        if sim_path is None:
            return ""
        path = Path(sim_path)
        if path.is_symlink() or not path.is_file():
            return ""
        try:
            with path.open("rb") as stream:
                stream.seek(0, 2)
                size = stream.tell()
                stream.seek(max(0, size - 262144))
                lines = stream.read().decode("utf-8", "replace").splitlines()
        except OSError:
            return ""
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(row, dict):
                continue
            if (row.get("kind") == "harness_to_harness_retry"
                    and row.get("request_id") == request_id):
                return str(row.get("reason", ""))[:500]
        return ""

    def run(self, scores_path: str | Path, *, checkpoint: bool = False,
            block: int = 0, sim_path: str | Path | None = None) -> dict[str, Any]:
        if not checkpoint:
            return {"status": "waiting", "restart_required": False, "seconds": 0.0}
        self._restore_retry_state(sim_path)
        self._load_hopper_state(scores_path)
        requests = sorted(collect_requests(scores_path), key=lambda r: (-r.count, str(r.source_attempt)))
        current_counts = {r.request_id: r.count for r in requests}
        for request_id, baseline in list(self.promoted_request_counts.items()):
            observed = current_counts.get(request_id, baseline)
            if observed > baseline:
                self.handled.discard(request_id)
                self.retry_after[request_id] = min(
                    self.retry_after.get(request_id, block), block)
                self.last_failure[request_id] = (
                    f"prior intervention did not resolve the recurring request: "
                    f"count increased from {baseline} to {observed}")
                self.promoted_request_counts[request_id] = observed
        pending = next((r for r in self.pending_followups.values()
                        if r.request_id not in self.handled
                        and self.retry_count.get(r.request_id, 0) < self.max_retries
                        and block >= self.retry_after.get(r.request_id, 0)), None)
        request = pending or next((r for r in requests
                        if r.count >= self.threshold
                        and r.request_id not in self.handled
                        and self.retry_count.get(r.request_id, 0) < self.max_retries
                        and block >= self.retry_after.get(r.request_id, 0)), None)
        if request is None:
            return {"status": "no_action", "restart_required": False, "seconds": 0.0}
        if not self.model:
            return {"status": "pending_model", "request_id": request.request_id,
                    "restart_required": False, "seconds": 0.0}
        self.intervention_history = self._load_intervention_history(
            sim_path, request.parent_request_id or request.request_id)
        started = monotonic()
        previous_model = self.current_model
        model = self.hopper.choose(self.models, current=self.current_model)
        switched = previous_model is not None and model != previous_model
        self.current_model = model
        previous = (self.last_failure.get(request.request_id)
                    or self._recent_failure(sim_path, request.request_id))
        if self.retry_count[request.request_id] and not previous:
            previous = "previous patch attempt returned no valid diff or failed validation"
        try:
            patch = self._generate(request, model, previous)
        except (HTTPError, URLError, TimeoutError, ConnectionError, ValueError,
                RuntimeError, OSError, subprocess.SubprocessError) as exc:
            self._observe_hopper(model, False, monotonic() - started, switched)
            self.retry_count[request.request_id] += 1
            if isinstance(exc, HTTPError):
                reason = f"harness model/contract error HTTPError {exc.code}: {exc.reason}"
            else:
                detail = str(exc).strip().replace("\n", " ")[:180]
                reason = f"harness model/contract error {type(exc).__name__}"
                if detail:
                    reason += ": " + detail
            self.last_failure[request.request_id] = reason
            self.retry_after[request.request_id] = block + 1
            self._retry_message(sim_path, request, reason, block)
            self.report(f"Harness model {model} failed ({reason}); retrying next block")
            status = "retry_scheduled" if self.retry_count[request.request_id] < self.max_retries else "exhausted"
            return {"status": status, "request_id": request.request_id,
                    "reason": reason, "retry_block": block + 1, "restart_required": False,
                    "seconds": round(monotonic() - started, 4)}
        if not patch:
            self._observe_hopper(model, False, monotonic() - started, switched)
            self.retry_count[request.request_id] += 1
            reason = "model returned no unified diff"
            self.last_failure[request.request_id] = reason
            self.retry_after[request.request_id] = block + 1
            self._retry_message(sim_path, request, reason, block)
            self.report(f"Harness repair deferred for {request.request_id} via {model}; retrying next block")
            status = "retry_scheduled" if self.retry_count[request.request_id] < self.max_retries else "exhausted"
            return {"status": status, "request_id": request.request_id,
                    "reason": reason, "retry_block": block + 1, "restart_required": False,
                    "seconds": round(monotonic() - started, 4)}
        proposal = PatchProposal(request.request_id, patch)
        try:
            path = self.repair_safety.promote(request.request_id, proposal)
        except (ValueError, RuntimeError) as exc:
            self._observe_hopper(model, False, monotonic() - started, switched)
            self.report(f"Harness patch rejected for {request.request_id} via {model}: {exc}")
            self.retry_count[request.request_id] += 1
            reason = str(exc)
            self.last_failure[request.request_id] = reason
            proposal_id = proposal.patch_id
            self.retry_after[request.request_id] = block + 1
            self._retry_message(sim_path, request, reason, block)
            self.report(f"Harness repair deferred for {request.request_id} via {model}; retrying next block")
            status = "retry_scheduled" if self.retry_count[request.request_id] < self.max_retries else "exhausted"
            return {"status": status, "request_id": request.request_id,
                    "reason": reason, "patch_id": proposal_id,
                    "retry_block": block + 1, "restart_required": False,
                    "seconds": round(monotonic() - started, 4)}
        self._observe_hopper(model, True, monotonic() - started, switched)
        self.handled.add(request.request_id)
        self.promoted_request_counts[request.request_id] = request.count
        self.last_failure.pop(request.request_id, None)
        if sim_path is not None:
            path = Path(sim_path)
            try:
                _safe_path(path)
                if path.is_symlink():
                    raise ValueError("simulation log must not be a symlink")
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps({
                        "kind": "harness_to_harness_promoted",
                        "request_id": request.request_id,
                        "source_attempt": request.source_attempt,
                        "patch_id": proposal.patch_id,
                        "model": model,
                        "backend": self.backend,
                        "fixer_prompt_version": self.last_prompt_metadata.get("prompt_version"),
                        "fixer_prompt_hash": self.last_prompt_metadata.get("prompt_hash"),
                        "intent": request.text,
                        "use_case": self.last_update.get("use_case", request.text),
                        "activation_point": self.last_update.get("activation_point"),
                        "expected_effect": self.last_update.get("expected_effect"),
                        "replay_check": self.last_update.get("replay_check"),
                        "rationale": self.last_update.get("reason"),
                        "validation_status": self.agent.last_validation.get("status"),
                        "validation_detail": self.agent.last_validation.get("detail"),
                        "action": self.last_update.get("action"),
                        "target": self.last_update.get("target"),
                        "prompt_role": (self.last_update.get("target")
                                        if self.last_update.get("action") == "update_prompt" else None),
                        "prompt_version": (revision_id(str(self.last_update.get("target", "")),
                                                        str(self.last_update.get("new", "")))
                                           if self.last_update.get("action") == "update_prompt" else None),
                        "files": re.findall(r"^\+\+\+ b/(.+)$", patch, re.M),
                        "request_count": request.count,
                    }, sort_keys=True) + "\n")
            except (OSError, ValueError) as exc:
                self.report(f"Could not persist harness promotion state: {exc}")
        if self.last_update.get("action") == "update_prompt":
            prompt_role = str(self.last_update.get("target", ""))
            prompt_version = revision_id(prompt_role, str(self.last_update.get("new", "")))
            self.report(f"Harness prompt revision {prompt_role}:{prompt_version} activated next call; continuing without restart")
            return {"status": "promoted", "request_id": request.request_id,
                    "patch_id": proposal.patch_id, "patch": str(path), "model": model,
                    "backend": self.backend,
                    "intent": request.text,
                    "use_case": self.last_update.get("use_case", request.text),
                    "activation_point": "next agent-call boundary",
                    "expected_effect": self.last_update.get("expected_effect"),
                    "replay_check": self.last_update.get("replay_check"),
                    "rationale": self.last_update.get("reason"),
                    "action": "update_prompt", "target": prompt_role,
                    "prompt_role": prompt_role, "prompt_version": prompt_version,
                    "files": re.findall(r"^\+\+\+ b/(.+)$", patch, re.M),
                    "request_count_before": request.count,
                    "source_attempt": request.source_attempt,
                    "request_kind": request.kind,
                    "parent_request_id": request.parent_request_id,
                    "fixer_prompt_version": self.last_prompt_metadata.get("prompt_version"),
                    "fixer_prompt_hash": self.last_prompt_metadata.get("prompt_hash"),
                    "validation_status": self.agent.last_validation.get("status"),
                    "validation_detail": self.agent.last_validation.get("detail"),
                    "hot_load_status": "next_call", "restart_required": False,
                    "seconds": round(monotonic() - started, 4)}
        orphan = (self._unwired_added_plugin(patch)
                  if request.kind != "integration_followup" else None)
        followup = (self._queue_plugin_integration(sim_path, request, orphan, model)
                    if orphan else None)
        if followup is not None:
            self.report(
                f"Harness plugin {orphan[0]} promoted; integration queued as "
                f"{followup.request_id}; continuing without restart")
            return {"status": "integration_pending", "request_id": request.request_id,
                    "patch_id": proposal.patch_id, "patch": str(path), "model": model,
                    "backend": self.backend,
                    "intent": request.text,
                    "use_case": self.last_update.get("use_case", request.text),
                    "activation_point": self.last_update.get("activation_point"),
                    "expected_effect": self.last_update.get("expected_effect"),
                    "replay_check": self.last_update.get("replay_check"),
                    "rationale": self.last_update.get("reason"),
                    "action": self.last_update.get("action"),
                    "target": self.last_update.get("target"),
                    "files": re.findall(r"^\+\+\+ b/(.+)$", patch, re.M),
                    "integration_request_id": followup.request_id,
                    "request_kind": request.kind,
                    "parent_request_id": request.parent_request_id,
                    "fixer_prompt_version": self.last_prompt_metadata.get("prompt_version"),
                    "fixer_prompt_hash": self.last_prompt_metadata.get("prompt_hash"),
                    "validation_status": self.agent.last_validation.get("status"),
                    "validation_detail": self.agent.last_validation.get("detail"),
                    "request_count_before": request.count,
                    "restart_required": False,
                    "seconds": round(monotonic() - started, 4)}
        self.report(f"Harness patch {proposal.patch_id} promoted via {model} for request {request.request_id}; checking live reload or process handoff")
        return {"status": "promoted", "request_id": request.request_id,
                "patch_id": proposal.patch_id, "patch": str(path), "model": model,
                "backend": self.backend,
                "intent": request.text,
                "use_case": self.last_update.get("use_case", request.text),
                "activation_point": self.last_update.get("activation_point"),
                "expected_effect": self.last_update.get("expected_effect"),
                "replay_check": self.last_update.get("replay_check"),
                "rationale": self.last_update.get("reason"),
                "action": self.last_update.get("action"),
                "target": self.last_update.get("target"),
                "files": re.findall(r"^\+\+\+ b/(.+)$", patch, re.M),
                "request_count_before": request.count,
                "request_kind": request.kind,
                "parent_request_id": request.parent_request_id,
                "validation_status": self.agent.last_validation.get("status"),
                "validation_detail": self.agent.last_validation.get("detail"),
                "restart_required": True, "seconds": round(monotonic() - started, 4)}

    def complete_followup(self, sim_path: str | Path | None, request_id: str) -> None:
        """Mark an integration follow-up complete after the live change loads."""
        self.pending_followups.pop(request_id, None)
        if sim_path is None:
            return
        path = Path(sim_path)
        try:
            _safe_path(path)
            if path.is_symlink():
                raise ValueError("simulation log must not be a symlink")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "kind": "harness_to_harness_followup_completed",
                    "request_id": request_id,
                }, sort_keys=True) + "\n")
        except (OSError, ValueError) as exc:
            self.report(f"Could not persist plugin integration completion: {exc}")

    def record_rollback(self, sim_path: str | Path | None, request_id: str,
                        patch_id: str | None, reason: str, next_block: int) -> None:
        """Persist a failed live activation and reopen the issue next block."""
        self.handled.discard(request_id)
        self.last_failure[request_id] = reason[:500]
        self.retry_after[request_id] = next_block
        if sim_path is None:
            return
        path = Path(sim_path)
        try:
            _safe_path(path)
            if path.is_symlink():
                raise ValueError("simulation log must not be a symlink")
            with path.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({
                    "kind": "harness_to_harness_rolled_back",
                    "request_id": request_id,
                    "patch_id": patch_id,
                    "reason": reason[:500],
                    "next_block": next_block,
                }, sort_keys=True) + "\n")
        except (OSError, ValueError) as exc:
            self.report(f"Could not persist harness rollback state: {exc}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", help="safe experiment scores.jsonl to summarize")
    parser.add_argument("--top", type=int, default=10)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--patch", help="unified diff to validate and promote")
    parser.add_argument("--request-id", default="manual")
    parser.add_argument("--promote", action="store_true")
    parser.add_argument("--rollback")
    args = parser.parse_args()
    agent = HarnessPatchAgent(args.repo)
    if args.log:
        for request in sorted(collect_requests(args.log), key=lambda r: (-r.count, str(r.source_attempt)))[:args.top]:
            print(json.dumps(asdict(request), sort_keys=True))
    if args.patch:
        proposal = PatchProposal(args.request_id, Path(args.patch).read_text())
        if args.promote:
            print(agent.promote(proposal))
        else:
            print(agent.check(proposal))
    if args.rollback:
        agent.rollback(args.rollback)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

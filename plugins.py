"""Built-in plugins for the lightweight harness API."""
from __future__ import annotations
import logging
import os
from pathlib import Path
import subprocess
import tempfile
import time
import json
from typing import Any
from baml_contracts import parse_json_response


class OllamaPlugin:
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.model = options.get("model", "qwen2.5-coder:7b")
        self.limit = int(options.get("limit", 560))
        self.temperature = float(options.get("temperature", 0.2))

    def generate(self, prompt: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        from sim_trial import generate
        return generate(self.model, prompt, kwargs.pop("seed", 0),
                        kwargs.pop("temperature", self.temperature),
                        limit=kwargs.pop("limit", self.limit), **kwargs)

    def dispose(self) -> None:
        self.context = None


class CodexOllamaPlugin:
    """Run Codex CLI as a read-only coding agent backed by local Ollama."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.model = str(options.get("model", "qwen2.5-coder:7b"))
        self.repo = Path(options.get("repo", Path(__file__).resolve().parent)).resolve()
        self.timeout = max(1.0, float(options.get("timeout", 600)))
        self.wrapper = Path(options.get(
            "private_agent", self.repo / "scripts" / "private-agent")).resolve()

    def generate(self, prompt: str, **kwargs: Any) -> tuple[str, dict[str, Any]]:
        if not self.wrapper.is_file():
            raise RuntimeError("Codex Ollama requires scripts/private-agent and bubblewrap")
        if not self.model or any(ch.isspace() for ch in self.model):
            raise ValueError("Codex Ollama model must be one model name")
        with tempfile.TemporaryDirectory(prefix="codex-ollama-") as output_dir:
            reply = Path(output_dir) / "reply.txt"
            # Ollama's launcher supplies a Codex-compatible model catalog and
            # profile. Direct `codex exec --oss --local-provider ollama` can
            # fail while decoding Ollama's OpenAI-shaped /v1/models response.
            command = [str(self.wrapper), "ollama", "launch", "codex",
                       "--model", self.model, "--", "exec", "--json",
                       "--ephemeral", "--sandbox", "read-only",
                       "--skip-git-repo-check", "-o", str(reply), "-"]
            run = subprocess.run(
                command, cwd=self.repo, input=prompt, text=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                timeout=kwargs.pop("timeout", self.timeout), check=True,
                env={**os.environ, "CODEX_OSS_BASE_URL": "http://127.0.0.1:11434/v1"})
            if not reply.is_file():
                raise RuntimeError("Codex Ollama completed without writing a response")
            answer = reply.read_text(encoding="utf-8").strip()
            usage: dict[str, Any] = {}
            for line in run.stdout.splitlines():
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "turn.completed":
                    stats = event.get("usage") or {}
                    for key in ("input_tokens", "cached_input_tokens", "output_tokens"):
                        if stats.get(key) is not None:
                            usage[key] = usage.get(key, 0) + stats[key]
            return answer, usage

    def dispose(self) -> None:
        self.context = None


class AgentRolePlugin:
    """Shared generation boundary for planner/coder/test/reviewer roles."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.model = options["model"]
        self.role = options.get("role", "agent")
        self.limit = int(options.get("limit", 560))
        self.temperature = float(options.get("temperature", .25))
        self.think = options.get("think")
        self.validate = bool(options.get("validate", False))
        self.allowed_tools = tuple(options.get("allowed_tools", ()))
        self.contract_retries = max(0, int(options.get("contract_retries", 1)))
        self.backoff = max(0.0, float(options.get("contract_backoff", .25)))
        self.remaining_budget = options.get("remaining_budget")
        self.default_response = options.get("default_response")

    def generate(self, prompt: str, *, seed: int, schema=None):
        from sim_trial import generate
        current_prompt = prompt
        total_usage = {}
        total_input = total_output = 0
        started = time.monotonic()
        for attempt in range(self.contract_retries + 1):
            answer, usage = generate(self.model, current_prompt, seed + attempt,
                                     self.temperature, self.limit, schema=schema,
                                     think_override=self.think)
            total_usage.update(usage)
            total_input += int(usage.get('prompt_eval_count', 0) or 0)
            total_output += int(usage.get('eval_count', 0) or 0)
            if not self.validate or schema is None:
                return answer, total_usage
            try:
                parse_json_response(answer, schema)
                if attempt:
                    total_usage['contract_retries'] = attempt
                    total_usage['contract_failures'] = attempt
                    total_usage['contract_input_tokens'] = total_input
                    total_usage['contract_output_tokens'] = total_output
                    total_usage['contract_retry_seconds'] = round(time.monotonic() - started, 3)
                return answer, total_usage
            except ValueError as exc:
                if attempt >= self.contract_retries:
                    if self.default_response is not None:
                        return json.dumps(self.default_response), {
                            **total_usage, 'contract_default': True,
                            'contract_error': str(exc)[:240],
                            'contract_failures': attempt + 1,
                            'contract_input_tokens': total_input,
                            'contract_output_tokens': total_output,
                            'contract_retry_seconds': round(time.monotonic() - started, 3)}
                    raise
                remaining = ('unknown' if self.remaining_budget is None
                             else str(self.remaining_budget))
                current_prompt = (prompt + '\nCONTRACT FAILURE: ' + str(exc)[:240] +
                                  '\nReturn ONLY the requested JSON object. Do not explain. '
                                  'Remaining context/evidence budget: ' + remaining +
                                  '. This is retry ' + str(attempt + 1) + '.')
                if self.backoff:
                    time.sleep(self.backoff * (2 ** attempt))

    def dispose(self) -> None:
        self.context = None


class RolePlugin(AgentRolePlugin):
    """Role-aware generation boundary backed by the shared role registry."""
    def __init__(self, context: Any, options: dict[str, Any]):
        from harness.roles import policy_for
        role = options.get('role', 'agent')
        policy = policy_for(role)
        configured = dict(options)
        configured.setdefault('limit', policy.limit)
        configured.setdefault('temperature', policy.temperature)
        configured.setdefault('think', policy.thinking)
        configured.setdefault('validate', policy.structured)
        configured.setdefault('allowed_tools', policy.tools)
        super().__init__(context, configured)


class BashToolPlugin:
    def __init__(self, context: Any, options: dict[str, Any]):
        self.timeout = float(options.get("timeout", 30))

    def run(self, command: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if not isinstance(command, str) or not command.strip():
            raise ValueError("command must be non-empty")
        return subprocess.run(command, shell=True, capture_output=True, text=True,
                              timeout=kwargs.get("timeout", self.timeout), check=False)

    def dispose(self) -> None:
        pass


class LoggerPlugin:
    def __init__(self, context: Any, options: dict[str, Any]):
        self.logger = logging.getLogger(options.get("name", "harness"))
        self.logger.setLevel(getattr(logging, str(options.get("level", "INFO")).upper()))

    def log(self, message: str, level: int = logging.INFO) -> None:
        self.logger.log(level, message)

    def dispose(self) -> None:
        pass


class BamlPlugin:
    """Provider-independent response contract validator."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.contracts = dict(options.get("contracts", {}))

    def validate(self, response: str, contract: str | dict[str, Any]) -> dict[str, Any]:
        schema = self.contracts.get(contract, contract) if isinstance(contract, str) else contract
        if not isinstance(schema, dict):
            raise ValueError(f"unknown BAML contract: {contract}")
        return parse_json_response(response, schema)

    def dispose(self) -> None:
        self.contracts.clear()


class PreflightPlugin:
    """Allowlisted adapter around deterministic parser checks and repair gates."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context

    def run(self, code: str, pages: list[str], contract: str | None = None):
        from implementation import run
        return run(code, pages, contract)

    def preflight(self, code: str, cases: list[dict[str, Any]], fixture: str | None = None):
        from implementation import preflight
        return preflight(code, cases, fixture)

    def check(self, code: str, pages: list[str], seen, repair=None, **kwargs: Any):
        from implementation import check
        return check(code, pages, seen, repair, **kwargs)

    def dispose(self) -> None:
        self.context = None


class StructuralPlugin:
    """Anonymous DOM/structure probes with no model or filesystem access."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context

    def structure(self, pages, expected):
        from structural import structure
        return structure(pages, expected)

    def landmarks(self, pages, expected):
        from structural import landmarks
        return landmarks(pages, expected)

    def probe(self, pages, expected, selector):
        from structural import probe
        return probe(pages, expected, selector)

    def alternatives(self, report):
        from structural import alternatives
        return alternatives(report)

    def dispose(self) -> None:
        self.context = None


class EvidencePlugin:
    """Metered access to the session's SIM archive and prior tests."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.archive = options.get("archive")
        if self.archive is None:
            raise ValueError("evidence plugin requires an archive")

    def search(self, argument: str, book: int, issue: str, leaf: str, model: str, turn: int):
        return self.archive.advice(argument, book, issue, leaf, model, turn)

    def tests(self, argument: str, book: int, issue: str, leaf: str):
        return self.archive.tests(argument, book, issue, leaf)

    def dispose(self) -> None:
        self.archive = None
        self.context = None


class FishbonePlugin:
    """Bounded fishbone operations; callers provide the selected chart."""
    def mermaid(self, chart, compact: bool = False):
        import diagnosis
        return diagnosis.mermaid(chart, compact)

    def sample(self, chart, root, rng):
        from skill_session import sample
        return sample(chart, root, rng)

    def add(self, chart, label, parent=None):
        import diagnosis
        return diagnosis.add(chart, label, parent)

    def pick(self, chart, rng):
        import diagnosis
        return diagnosis.pick(chart, rng)

    def track(self, chart, key, attempt, improved, report):
        import diagnosis
        return diagnosis.track(chart, key, attempt, improved, report)


class SkillPlugin:
    """Read-only access to checked-in Markdown skills."""
    def __init__(self, context: Any, options: dict[str, Any]):
        root = Path(__file__).with_name("skills")
        names = ('planning', 'sim-search', 'fishbone', 'test-query',
                 'beautifulsoup', 'harness-solving')
        self.guides = {}
        for directory in names:
            path = root / directory / 'SKILL.md'
            if path.is_file():
                name = directory.replace('-', '_')
                body = path.read_text(encoding='utf-8').split('---', 2)
                self.guides[name] = body[2].strip() if len(body) > 2 else path.read_text()

    def get(self, name: str) -> str:
        return self.guides.get(name, "Unknown skill")

    def dispose(self) -> None:
        self.guides.clear()


class CompactDomPlugin:
    """Lazy adapter for counted, text-free DOM evidence."""
    def scan(self, pages, expected):
        from compact_dom import scan
        return scan(pages, expected)

    def brief(self, report):
        from compact_dom import brief
        return brief(report)

    def detail(self, report, argument):
        from compact_dom import detail
        return detail(report, argument)

    def selector(self, pages, expected, css):
        from compact_dom import selector
        return selector(pages, expected, css)

    def pair_candidate(self, report):
        from compact_dom import pair_candidate
        return pair_candidate(report)


class RepairSafetyPlugin:
    """Own repair episode state; patch execution remains delegated safely."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.episodes = {}
        self.agent = options.get('agent')

    def begin(self, request_id: str):
        from harness.repair import RepairEpisode
        episode = RepairEpisode(request_id)
        self.episodes[request_id] = episode
        return episode

    def get(self, request_id: str):
        return self.episodes.get(request_id)

    def promote(self, request_id: str, proposal):
        if self.agent is None:
            raise RuntimeError('repair safety plugin has no patch agent')
        episode = self.episodes.get(request_id) or self.begin(request_id)
        if episode.state in ('rollback', 'failed'):
            episode.transition('diagnose', retry=True)
        episode.transition('test')
        episode.transition('patch', patch_id=getattr(proposal, 'patch_id', None))
        ok, detail = self.agent.check(proposal)
        episode.transition('validate', passed=ok, detail=detail[-500:])
        if not ok:
            record = getattr(self.agent, 'save_rejection', None)
            if callable(record):
                record(proposal, detail)
            episode.transition('rollback', reason=detail[-500:])
            raise RuntimeError(f'patch rejected: {detail}')
        # The patch agent applies only after its isolated copy passes the test.
        episode.transition('canary', detail='isolated validation passed')
        try:
            apply_checked = getattr(self.agent, 'apply_checked', None)
            path = (apply_checked(proposal) if callable(apply_checked)
                    else self.agent.promote(proposal))
        except Exception as exc:
            episode.transition('rollback', reason=str(exc)[:500])
            raise
        episode.patch_id = getattr(proposal, 'patch_id', None)
        episode.transition('promote', path=str(path))
        return path

    def rollback(self, request_id: str):
        episode = self.episodes.get(request_id)
        if episode is None or not episode.patch_id:
            raise ValueError('repair episode has no promoted patch')
        self.agent.rollback(episode.patch_id)
        episode.transition('rollback', reason='operator rollback')

    def dispose(self) -> None:
        self.episodes.clear()
        self.agent = None


class PolicyPlugin:
    """Swappable model policy with bounded, checkpointed state."""
    def __init__(self, context: Any, options: dict[str, Any]):
        import hopper
        self.context = context
        self.policy_name = options.get('policy', 'graceful_hopper')
        if self.policy_name not in {'graceful_hopper', 'sticky_hopper'}:
            raise ValueError(f'unknown policy: {self.policy_name}')
        cls = (hopper.StickyHopper if self.policy_name == 'sticky_hopper'
               else hopper.GracefulHopper)
        self.policy = cls(options.get('models', ()),
                          seed=int(options.get('seed', 0)),
                          **({'half_life': options.get('half_life', 30)}
                             if self.policy_name == 'sticky_hopper' else {}))
        self.state_path = (Path(options['folder']) / 'hopper-state.json'
                           if options.get('folder') else None)
        self.observations = 0
        if self.state_path and self.state_path.is_file() and hasattr(self.policy, 'load_state'):
            try:
                self.policy.load_state(json.loads(self.state_path.read_text()))
            except (OSError, ValueError, TypeError, json.JSONDecodeError):
                pass
        self.last_decision = None

    def choose(self, candidates, forecast=None, current=None):
        from harness.policy import PolicyState
        state = PolicyState(tuple(candidates), current=current,
                            forecast=forecast is not None).record()
        chosen = self.policy.choose(candidates, forecast, current)
        self.last_decision = {
            'policy': self.policy_name,
            'policy_version': '1',
            'state': state,
            'candidates': list(candidates),
            'current': current,
            'chosen': chosen,
            'forecasted': forecast is not None,
            'probability': None,
        }
        return chosen

    def act(self, state):
        """Common policy boundary: state in, typed action record out."""
        from harness.policy import PolicyState, PolicyAction
        if isinstance(state, PolicyState):
            state = state.record()
        if not isinstance(state, dict):
            raise ValueError('policy state must be a mapping')
        candidates = tuple(state.get('available', ()))
        chosen = self.choose(candidates, None, state.get('current'))
        action = PolicyAction(chosen, self.policy_name, state=state)
        self.last_decision.update(action=action.action, state=state,
                                  action_record=action.record())
        return action.record()

    def observe(self, model, win, seconds, switched=False):
        from harness.policy import PolicyOutcome
        outcome = PolicyOutcome(model, bool(win), float(seconds or 0), bool(switched))
        result = self.policy.observe(model, win, seconds, switched)
        self.observations += 1
        if self.state_path and self.observations % 20 == 0 and hasattr(self.policy, 'state'):
            temp = self.state_path.with_suffix('.json.tmp')
            temp.write_text(json.dumps(self.policy.state(), sort_keys=True))
            temp.replace(self.state_path)
        if self.last_decision is not None:
            self.last_decision['outcome'] = outcome.record()
        return result

    def decision(self):
        return dict(self.last_decision) if self.last_decision else None

    def dispose(self) -> None:
        self.policy = None
        self.context = None


class EventPlugin:
    """In-memory typed event sink with optional callback delivery."""
    def __init__(self, context: Any, options: dict[str, Any]):
        self.context = context
        self.events = []
        self.sink = options.get('sink')
        self.path = options.get('path')

    def emit(self, kind: str, **payload: Any):
        from harness.events import RuntimeEvent
        event = RuntimeEvent(kind, payload).record()
        self.events.append(event)
        if self.path:
            from experiment_journal import append_record
            append_record(self.path, event)
        if callable(self.sink):
            self.sink(event)
        return event

    def recent(self, limit: int = 50):
        return list(self.events[-max(0, limit):])

    def dispose(self) -> None:
        self.events.clear()
        self.sink = None
        self.context = None


class OrchestrationPlugin:
    """Episode coordination without owning solver policy or model calls."""
    def __init__(self, context: Any, options: dict[str, Any]):
        from harness.orchestration import EpisodeCoordinator
        self.context = context
        self.coordinator = EpisodeCoordinator(options['folder'], options.get('events'))

    def event(self, kind: str, **payload: Any):
        return self.coordinator.event(kind, **payload)

    def checkpoint(self, **state: Any):
        return self.coordinator.checkpoint(**state)

    def dispose(self) -> None:
        self.coordinator = None
        self.context = None


def ollama_plugin(context: Any, options: dict[str, Any]) -> OllamaPlugin:
    return OllamaPlugin(context, options)


def codex_ollama_plugin(context: Any, options: dict[str, Any]) -> CodexOllamaPlugin:
    return CodexOllamaPlugin(context, options)


def agent_role_plugin(context: Any, options: dict[str, Any]) -> AgentRolePlugin:
    return AgentRolePlugin(context, options)


def role_plugin(context: Any, options: dict[str, Any]) -> RolePlugin:
    return RolePlugin(context, options)


def bash_tool_plugin(context: Any, options: dict[str, Any]) -> BashToolPlugin:
    return BashToolPlugin(context, options)


def logger_plugin(context: Any, options: dict[str, Any]) -> LoggerPlugin:
    return LoggerPlugin(context, options)


def baml_plugin(context: Any, options: dict[str, Any]) -> BamlPlugin:
    return BamlPlugin(context, options)


def preflight_plugin(context: Any, options: dict[str, Any]) -> PreflightPlugin:
    return PreflightPlugin(context, options)


def structural_plugin(context: Any, options: dict[str, Any]) -> StructuralPlugin:
    return StructuralPlugin(context, options)


def evidence_plugin(context: Any, options: dict[str, Any]) -> EvidencePlugin:
    return EvidencePlugin(context, options)


def fishbone_plugin(context: Any, options: dict[str, Any]) -> FishbonePlugin:
    return FishbonePlugin()


def skill_plugin(context: Any, options: dict[str, Any]) -> SkillPlugin:
    return SkillPlugin(context, options)


def compact_dom_plugin(context: Any, options: dict[str, Any]) -> CompactDomPlugin:
    return CompactDomPlugin()


def repair_safety_plugin(context: Any, options: dict[str, Any]) -> RepairSafetyPlugin:
    return RepairSafetyPlugin(context, options)


def orchestration_plugin(context: Any, options: dict[str, Any]) -> OrchestrationPlugin:
    return OrchestrationPlugin(context, options)


def policy_plugin(context: Any, options: dict[str, Any]) -> PolicyPlugin:
    return PolicyPlugin(context, options)


def event_plugin(context: Any, options: dict[str, Any]) -> EventPlugin:
    return EventPlugin(context, options)

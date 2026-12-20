"""Cheap, hypothesis-labelled parser variants between LLM calls.

The generator is independent of the evaluator. It creates deterministic
candidates and advances counters; the caller records engineering and
diagnostic outcomes after probing each candidate.
"""


def generate(local, info, proposal_fn, seen=lambda code: False, limit=None):
    state = info.setdefault('offline_generator', dict(steps=0, emitted={}, skipped=0))
    emitted = state.setdefault('emitted', {})
    count = 0
    for family, helper, name, code, evidence in proposal_fn(local, info):
        if not code or code == local.old or seen(code):
            state['skipped'] = state.get('skipped', 0) + 1
            continue
        key = name+'|'+family+'|'+helper
        emitted[key] = emitted.get(key, 0) + 1
        state['steps'] = state.get('steps', 0) + 1
        count += 1
        yield family, helper, name, code, evidence
        if limit is not None and count >= limit:
            return


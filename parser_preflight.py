"""Local parser checks. Never import or execute generated submissions here."""
import ast
from statistics import median


def fix_joins(code):
    """Repair literal_separator.join(tag.get_text().split() for tag in ...).

    Preserve line layout and unrelated text, including non-ASCII comments.
    """
    try:
        tree = ast.parse(code)
    except (ValueError, SyntaxError, RecursionError):
        return code, []
    lines = code.encode().split(b'\n')
    changes = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == 'join' and isinstance(node.func.value, ast.Constant)
                and isinstance(node.func.value.value, str) and len(node.args) == 1
                and isinstance(node.args[0], (ast.GeneratorExp, ast.ListComp))):
            continue
        item = node.args[0].elt
        if not (isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
                and item.func.attr == 'split' and not item.args and not item.keywords
                and item.lineno == item.end_lineno):
            continue
        source = item.func.value
        if (isinstance(source, ast.Call) and isinstance(source.func, ast.Attribute)
                and source.func.attr == 'get_text'):
            changes.append((item.lineno, item.col_offset, item.end_col_offset))
    if not changes:
        return code, []
    for line, start, end in sorted(changes, reverse=True):
        raw = lines[line-1]
        lines[line-1] = raw[:start] + b"' '.join(" + raw[start:end] + b")" + raw[end:]
    fixed = b'\n'.join(lines).decode()
    try:
        ast.parse(fixed)
    except (ValueError, SyntaxError, RecursionError):
        return code, []
    return fixed, sorted(line for line, _, _ in changes)


def apply_runtime(record, history):
    """Compare non-load wall time with prior attempts of the same model."""
    samples = [r['work_seconds'] for r in history if r['model'] == record['model']]
    elapsed = max(.001, record['seconds'] - (record['load_seconds'] or 0))
    baseline = median(samples) if samples else elapsed
    # A perfect result starts above .96, a partial result is at most .95.
    penalty = .01 * elapsed / (elapsed + baseline)
    raw = record['reward']
    adjusted = round(max(0, raw - penalty), 6)
    record.update(work_seconds=round(elapsed, 4), baseline_seconds=round(baseline, 4),
                  raw_reward=raw, runtime_penalty=round(raw-adjusted, 6), reward=adjusted)

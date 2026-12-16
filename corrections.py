"""Private source-specific overrides applied after automatic cleanup."""
import json
import re


class InvalidCorrections(ValueError):
    pass


def unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise InvalidCorrections('Duplicate keys')
    return result


def load_rules(directory):
    path = directory / 'corrections.json'
    if path.is_symlink():
        raise InvalidCorrections('Symlinked rules')
    if not path.exists():
        return {}
    try:
        rules = json.loads(path.read_text(encoding='utf8'), object_pairs_hook=unique)
    except ValueError as exc:
        raise InvalidCorrections('Invalid JSON') from exc
    if not isinstance(rules, dict) or set(rules) - {'headword', 'definition'}:
        raise InvalidCorrections('Expected headword or definition')
    for mapping in rules.values():
        if not isinstance(mapping, dict) or any(
                not old.strip() or not isinstance(new, str) or not new.strip()
                for old, new in mapping.items()):
            raise InvalidCorrections('Use nonempty literal replacements')
    return {k: v for k, v in rules.items() if v}


def apply_rules(rows, rules, normalize):
    """One pass, literal case-sensitive matches. Preserve original columns."""
    changed = 0
    for field, mapping in rules.items():
        keys = sorted(mapping, key=lambda word: (-len(word), word))
        pattern = re.compile(r'(?<!\w)(?:' + '|'.join(map(re.escape, keys)) + r')(?!\w)')
        # Arrow infers columns from the first row. Use a consistent schema.
        for row in rows:
            old = row[field]
            row.setdefault(field + '_original', old)
            new, hits = pattern.subn(lambda m: mapping[m[0]], old)
            if hits:
                row[field] = new
                changed += hits
                if field == 'headword':
                    row['lookup_key'] = normalize(new)
    return changed

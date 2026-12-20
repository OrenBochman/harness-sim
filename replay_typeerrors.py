"""Replay frozen failures on invented pages only. Run from the project root."""
import json
from pathlib import Path
from collections import Counter
import tempfile

from meta_memory import read
import implementation as impl

CASES = {i:impl.NONE for i in (7711,7713,7714,7716,7717,7720,7731,7735,7736,7741,7742,7747,7826,7988,8030,8040)}
CASES.update({i:impl.TAG for i in (7872,7897,7948,8052)})
CASES.update({7773:impl.SIBLING,7799:impl.CHILD,7905:impl.CHILD,7920:impl.METHOD,
              7954:impl.JOIN,8029:impl.SELECT,8065:impl.SELECT})


NONEMPTY = {7711,7747,7773,7872,7897,7905,7920,7948,7954,8040,8052}
VALID = NONEMPTY | {7717,7735,7799,7826,7988,8029,8065}


def replay(folder):
    output = []
    for i,expected in sorted(CASES.items()):
        code = read(folder/f'{i}.code.txt')
        fixture = 'inline' if i==7920 else 'links' if i in (7773,7872,7905,7954) else 'basic'
        _,fault = impl.probe(code,fixture)
        if not fault or fault['error']!='TypeError' or fault['defect']!=expected:
            raise AssertionError(f'Unexpected baseline #{i}: {fault}')
        fixed = impl.patch(code,expected)
        rows,after = impl.probe(fixed,fixture) if fixed else (None,fault)
        if fixed and after:
            second = impl.patch(fixed,after['defect'])
            if second:
                rows,after = impl.probe(second,fixture)
        if i in VALID and after:
            raise AssertionError(f'Regression #{i} no longer passes its fixture: {after}')
        if i in NONEMPTY and not rows:
            raise AssertionError(f'Regression #{i} lost all fixture rows')
        output.append(dict(source=i,fixture=fixture,**fault,patched=bool(fixed),valid=after is None,
                           count=len(rows) if rows is not None else None,remaining=after))
    return output


if __name__=='__main__':
    folder = Path('experiments/runs/meta-latest').resolve()
    result = replay(folder)
    with tempfile.TemporaryDirectory(dir=folder/'issues') as tmp:
        path = folder/'issues'/'typeerror-regressions.json'
        report = Path(tmp)/path.name
        report.write_text(json.dumps(result,indent=2))
        report.replace(path)
        print(Counter((x['defect'],x['patched'],x['valid'],bool(x['count'])) for x in result))

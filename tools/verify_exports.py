"""Verify immutable Watch JSONL snapshots and their sibling .sha256 files."""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path


def verify(path, required=(), benchmark=False):
    path = Path(path)
    issues = []
    try:
        data = path.read_bytes()
        expected = path.with_suffix('.sha256').read_text(encoding='utf8').split()
        if not expected or hashlib.sha256(data).hexdigest() != expected[0]:
            issues.append('SHA-256 mismatch')
        if len(expected) > 1 and expected[1].lstrip('*') != path.name:
            issues.append('digest file names a different export')
    except (OSError, UnicodeError) as e:
        return {'file': path.name, 'ok': False, 'issues': [str(e)]}
    states, complete, ordered = {}, set(), []
    run = None
    for n, line in enumerate(data.splitlines(), 1):
        try:
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError('expected a JSON object')
            item, status, who = (obj[k] for k in ['item_id','status','run_id'])
            if not all(isinstance(v, str) and v for v in [item, status, who]):
                raise ValueError('missing identifier or status')
            if run is None:
                run = who
            if who != run or not (path.stem == who or path.stem.startswith(who + '_')):
                issues.append(f'line {n}: run ID mismatch')
            if type(obj.get('seq')) is not int or obj['seq'] != n:
                issues.append(f'line {n}: missing, repeated or reordered event')
            if status == 'started':
                if item in states:
                    issues.append(f'line {n}: duplicate start {item}')
                states[item] = n
            elif status in ('completed', 'failed', 'interrupted_unexplained', 'cancelled'):
                if item not in states:
                    issues.append(f'line {n}: unmatched terminal event {item}')
                states.pop(item, None)
                if status != 'completed':
                    issues.append(f'line {n}: {item} {status}')
                else:
                    complete.add(item)
                if item.startswith('Q') and item[1:].isdigit():
                    ordered.append(obj)
            # Intermediate events may be repeated or arrive between started and
            # the terminal record. They remain in the same item lifecycle.
            elif item in ('P6', 'P7') and status in ('received', 'queued', 'metrics', 'verified', 'retry'):
                # Metrics may arrive after completion, depending on URLSession scheduling.
                if item not in states and status != 'metrics':
                    issues.append(f'line {n}: {status} outside active transfer {item}')
            elif status not in ('sample', 'event', 'observing', 'checkpoint', 'progress', 'paused'):
                issues.append(f'line {n}: unknown status {status}')
        except (ValueError, KeyError, TypeError) as e:
            issues.append(f'line {n}: {e}')
    if run is None:
        issues.append('empty run')
    for item in states:
        issues.append(f'unfinished {item}')
    for item in sorted(set(required)-complete):
        issues.append(f'missing successful {item}')
    report = dict(file=path.name, run_id=run, completed=sorted(complete), issues=issues)
    if benchmark:
        if [x['item_id'] for x in ordered] != [f'Q{i:02d}' for i in range(1,41)]:
            issues.append('expected exactly Q01 through Q40 in order')
        seconds = []
        for i, row in enumerate(ordered, 1):
            details = row.get('details', {})
            if not isinstance(details, dict) or type(details.get('short')) is not bool:
                issues.append(f"{row['item_id']}: missing timing group")
                continue
            if i <= 10 and not details['short']:
                issues.append(f"{row['item_id']}: expected cold short question")
            if details.get('short') is True:
                duration = details.get('seconds')
                seconds.append(duration if row['status']=='completed' and details.get('complete') is True
                               and type(duration) in (int, float) and 0 < duration < math.inf else math.inf)
        p90 = sorted(seconds)[26] if len(seconds) == 30 else math.inf
        report['short_p90_seconds'] = p90 if math.isfinite(p90) else None
        if p90 > 20:
            issues.append('short P90 failed or incomplete timing data')
    report['ok'] = not issues
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('path', type=Path)
    ap.add_argument('--require', default='', help='comma separated completed items')
    ap.add_argument('--benchmark', action='store_true')
    a = ap.parse_args()
    files = sorted(a.path.rglob('*.jsonl')) if a.path.is_dir() else [a.path]
    reports = [verify(p, filter(None,a.require.split(',')), a.benchmark) for p in files]
    if a.path.is_dir():
        for side in a.path.rglob('*.sha256'):
            if not side.with_suffix('.jsonl').is_file():
                reports.append(dict(file=side.name, ok=False, issues=['missing JSONL']))
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0 if reports and all(r['ok'] for r in reports) else 1


if __name__ == '__main__':
    sys.exit(main())

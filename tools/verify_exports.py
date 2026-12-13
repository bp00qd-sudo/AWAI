"""Verify immutable Watch JSONL snapshots and their sibling .sha256 files."""
import argparse
import hashlib
import json
import math
import sys
from pathlib import Path


def verify(path, required=(), benchmark=False, switches=False, recovery=False):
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
    states, complete, ordered, sw_rows, rc_rows = {}, set(), [], [], []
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
                elif item.startswith('SW') and item[2:].isdigit():
                    sw_rows.append(obj)
                elif item.startswith('RC') and item[2:].isdigit():
                    rc_rows.append(obj)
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
    if switches:
        modes = ('math', 'physics', 'chemistry', 'biology', 'general')
        expected_pairs = {(a, b): 0 for a in modes for b in modes if a != b}
        if [x['item_id'] for x in sw_rows] != [f'SW{i:03d}' for i in range(1, 101)]:
            issues.append('expected exactly SW001 through SW100 in order')
        max_s = 0.0
        for row in sw_rows:
            details = row.get('details', {})
            pair = (details.get('from'), details.get('to')) if isinstance(details, dict) else (None, None)
            dur = details.get('seconds') if isinstance(details, dict) else None
            if pair not in expected_pairs or type(dur) not in (int, float) or not (0 <= dur < math.inf):
                issues.append(f"{row['item_id']}: invalid mode switch details")
                continue
            expected_pairs[pair] += 1
            max_s = max(max_s, float(dur))
            if dur > 5.0:
                issues.append(f"{row['item_id']}: switch exceeded 5.0s ({dur})")
        if any(c != 5 for c in expected_pairs.values()):
            issues.append('expected each of the 20 directed mode transitions exactly 5 times')
        report['max_switch_seconds'] = max_s
    if recovery:
        if [x['item_id'] for x in rc_rows] != [f'RC{i:02d}' for i in range(1, 21)]:
            issues.append('expected exactly RC01 through RC20 in order')
        light_ok = bin_match = bin_skip = bin_diverge = 0
        for row in rc_rows:
            details = row.get('details', {})
            if not isinstance(details, dict) or type(details.get('light_preserved')) is not bool:
                issues.append(f"{row['item_id']}: missing recovery details")
                continue
            if details['light_preserved']:
                light_ok += 1
            status_bin = details.get('binary_status')
            if status_bin == 'matched':
                bin_match += 1
            elif status_bin == 'skipped':
                bin_skip += 1
            elif status_bin == 'diverged':
                bin_diverge += 1
            else:
                issues.append(f"{row['item_id']}: invalid binary_status {status_bin!r}")
        report['recovery'] = dict(light_preserved=light_ok, binary_matched=bin_match,
                                  binary_skipped=bin_skip, binary_diverged=bin_diverge)
        if light_ok < 20:
            issues.append(f'light recovery preserved {light_ok}/20')
        if bin_diverge > 0:
            issues.append(f'binary recovery diverged on {bin_diverge} points')
    report['ok'] = not issues
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('path', type=Path)
    ap.add_argument('--require', default='', help='comma separated completed items')
    ap.add_argument('--benchmark', action='store_true')
    ap.add_argument('--switches', action='store_true')
    ap.add_argument('--recovery', action='store_true')
    a = ap.parse_args()
    files = sorted(a.path.rglob('*.jsonl')) if a.path.is_dir() else [a.path]
    reports = [verify(p, filter(None,a.require.split(',')), a.benchmark, a.switches, a.recovery) for p in files]
    if a.path.is_dir():
        for side in a.path.rglob('*.sha256'):
            if not side.with_suffix('.jsonl').is_file():
                reports.append(dict(file=side.name, ok=False, issues=['missing JSONL']))
    print(json.dumps(reports, ensure_ascii=False, indent=2))
    return 0 if reports and all(r['ok'] for r in reports) else 1


if __name__ == '__main__':
    sys.exit(main())

"""Compare paired human-graded answers from the same, frozen development set."""
from collections import defaultdict
import argparse
import json
from pathlib import Path

SUBJECTS = ("math", "physics", "chemistry", "biology")


def compare(rows):
    groups = defaultdict(list)
    ids = set()
    for row in rows:
        key, subject = row["id"], row["subject"]
        if not key or key in ids or subject not in (*SUBJECTS, "general", "tool"):
            raise ValueError("缺少题号、题号重复或科目无效")
        ids.add(key)
        for key in ("before", "after"):
            if type(row[key]) not in (float, int) or not 0 <= row[key] <= 1:
                raise ValueError("各题成绩需为 0 到 1 的数值")
        groups[subject].append(row["after"] - row["before"])
    if any(not groups[s] for s in SUBJECTS):
        raise ValueError("缺少四科学科成绩")
    delta = {subject: 100 * sum(scores) / len(scores) for subject, scores in groups.items()}
    gain = sum(delta[s] for s in SUBJECTS) / 4
    return dict(count={s: len(v) for s, v in groups.items()}, delta_pp=delta,
                four_subject_gain_pp=round(gain, 8), meets_gain=round(gain, 8) >= 5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scores", type=Path)
    args = parser.parse_args()
    with args.scores.open(encoding="utf-8-sig") as stream:
        result = compare(json.loads(line) for line in stream)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["meets_gain"] else 1)

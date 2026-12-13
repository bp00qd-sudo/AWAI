"""Local study-data checks and optional, explicitly enabled Chat Completions requests."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes as c
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sys
import threading
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

SUBJECTS = {
    "math": "高考数学。检查定义域与解，列关键算式。",
    "physics": "高考物理。说明适用条件、方向与单位。",
    "chemistry": "高考化学。核对元素、电荷守恒与反应条件。",
    "biology": "高考生物。用教材术语，区分结论与依据。",
    "general": "日常对话与通用问答。无法离线核实的信息要说明。",
    "tool": "根据已提供的本地工具计算结果，说明适用条件和单位，不编造缺失的结果。",
}
SEED = 720
SAMPLE_RATE = .10


def system(subject):
    return "请用中文简答，先给结论。条件不足请说明。" + SUBJECTS[subject]


def digest(text):
    return sha256(text.encode()).hexdigest()


def dumps(row):
    return json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False)


def write_rows(path, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as stream:
        for row in rows:
            print(dumps(row), file=stream)


def load(path, answers=False):
    rows = []
    with Path(path).open(encoding="utf-8-sig") as f:
        for i, line in enumerate(f, 1):
            row = json.loads(line)
            if not isinstance(row, dict) or row.get("subject") not in SUBJECTS:
                raise ValueError(f"{path}:{i} 科目错误")
            keys = ["id", "question"] + (["answer"] if answers else [])
            for field in keys:
                value = row.get(field)
                if not isinstance(value, str) or not value.strip() or any(
                        marker in value.lower() for marker in ("<|", "<think>", "</think>")):
                    raise ValueError(f"{path}:{i} 无效字段 {field}")
            rows.append(row)
    if not rows:
        raise ValueError(f"空数据文件 {path}")
    return rows


def canonical(text):
    return re.sub(r"[\s。？！?,，;；]+", "", unicodedata.normalize("NFKC", text)).strip()


def check_splits(groups):
    """Avoid logging held-out questions or solutions. Compare near matches via an inverted index."""
    ids, exact, lookup, sizes = set(), set(), defaultdict(list), []
    for split, rows in groups.items():
        for i, row in enumerate(rows, 1):
            q = canonical(row["question"])
            if not q or row["id"] in ids or q in exact:
                raise ValueError(f"{split}:{i} 发现重复编号、重复题目或空题")
            grams = {q[j:j + 3] for j in range(max(1, len(q) - 2))}
            overlaps = Counter(k for gram in grams for k in lookup[gram])
            if any(hits / (len(grams) + sizes[k] - hits) >= .82 for k, hits in overlaps.items()):
                raise ValueError(f"{split}:{i} 疑似近重复，请人工排查")
            ids.add(row["id"])
            exact.add(q)
            for gram in grams:
                lookup[gram].append(len(sizes))
            sizes.append(len(grams))


def audit(rows):
    selected = []
    for subject in SUBJECTS:
        pool = [r for r in rows if r["subject"] == subject]
        pool.sort(key=lambda r: digest(f"{SEED}/{r['id']}"))
        for row in pool[:math.ceil(len(pool) * SAMPLE_RATE)]:
            selected.append({**row, "fingerprint": digest(dumps(row)), "approved": None})
    return selected


def verify_audit(rows, reviews):
    expected = audit(rows)
    if len(expected) != len(reviews):
        raise ValueError("抽查数量不一致")
    by_id = {r["id"]: r for r in reviews}
    for row in expected:
        review = by_id.get(row["id"])
        if not review or review.get("approved") is not True or review != {**row, "approved": True}:
            raise ValueError(f"尚未通过审核或数据已改变 {row['id']}")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def ask(row, model, base, key, max_tokens=256):
    url = urlsplit(base)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError("OPENAI_BASE_URL 必须为 HTTPS 接口根路径")
    prompts = [
        {"role": "system", "content": system(row["subject"]) + "仅给可核验的简短解答，控制在150字内。"},
        {"role": "user", "content": row["question"]},
    ]
    body = dict(model=model, messages=prompts, max_tokens=int(max_tokens), temperature=.2)
    req = Request(
        base.rstrip("/") + "/chat/completions",
        data=dumps(body).encode(),
        headers={
            "Authorization": "Bearer " + key,
            "Content-Type": "application/json",
            "User-Agent": "AWAI/7.2",
        },
    )
    with build_opener(NoRedirect()).open(req, timeout=150) as response:
        reply = json.loads(response.read(2_000_000))
    choice = reply["choices"][0]
    ans = choice["message"]["content"]
    if choice.get("finish_reason") != "stop" or not isinstance(ans, str) or not ans.strip():
        raise ValueError(f"答复为空或截断 (finish_reason={choice.get('finish_reason')})，停止后续调用")
    if any(s in ans.lower() for s in ("<think>", "</think>", "<|")):
        raise ValueError("答复包含模板或思考标记，停止后续调用")
    usage = reply.get("usage") or {}
    out = dict(
        id=row["id"],
        subject=row["subject"],
        question=row["question"],
        answer=ans.strip(),
        teacher=model,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
    )
    for extra in ("tool_input", "tool_subject", "expected_snippet"):
        if extra in row:
            out[extra] = row[extra]
    return out


def _is_transient(exc):
    if isinstance(exc, HTTPError):
        return exc.code in (429, 500, 502, 503, 504)
    return isinstance(exc, (URLError, TimeoutError, OSError))


def distill(
    rows,
    path,
    limit,
    reserve,
    budget,
    execute=False,
    resume=False,
    rpm=0,
    max_tokens=256,
    workers=1,
    skip_errors=False,
    retries=0,
):
    if (
        limit < 1
        or not (0 <= reserve <= budget and math.isfinite(budget))
        or rpm < 0
        or workers < 1
        or max_tokens < 32
        or retries < 0
    ):
        raise ValueError("调用预算、并发或生成长度参数无效")
    target = Path(path)
    done_ids = set()
    if resume and target.exists():
        for line in target.read_text(encoding="utf8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if "id" in item:
                done_ids.add(item["id"])
    candidates = rows[:limit]
    batch = [row for row in candidates if row["id"] not in done_ids]
    if min(len(batch), limit) * reserve > budget:
        raise ValueError("调用预算超限，请降低条数或重新核对价格")
    print(f"拟请求 {len(batch)} 次（已完成 {len(done_ids)} 条），按手填单次预留估计共 {len(batch) * reserve:.2f} 元")
    if not execute:
        print("预览模式，未发送数据")
        return
    if not batch:
        print("所有目标条目已完成，无需继续请求")
        return
    key, model, base = (os.environ[k] for k in ("OPENAI_API_KEY", "OPENAI_MODEL", "OPENAI_BASE_URL"))
    if not all(x.strip() for x in (key, model, base)):
        raise ValueError("缺少服务配置")
    # Preserve completed rows incrementally; when resume=False require a new file.
    target.parent.mkdir(parents=True, exist_ok=True)
    mode = "a" if resume else "x"
    delay = (60.0 / rpm) if rpm > 0 else 0.0
    err_path = target.with_name(target.name + ".errors.jsonl")

    def call_one(row):
        for attempt in range(retries + 1):
            try:
                return ask(row, model, base, key) if max_tokens == 256 else ask(row, model, base, key, max_tokens=max_tokens)
            except Exception as exc:
                if attempt >= retries or not _is_transient(exc):
                    raise
                time.sleep(min(16.0, float(2 ** attempt)))

    if workers == 1:
        with target.open(mode, encoding="utf8", newline="\n") as stream:
            for idx, row in enumerate(batch):
                if idx > 0 and delay > 0:
                    time.sleep(delay)
                try:
                    print(dumps(call_one(row)), file=stream, flush=True)
                except Exception as exc:
                    if not skip_errors:
                        raise
                    with err_path.open("a", encoding="utf8", newline="\n") as ef:
                        print(dumps({"id": row["id"], "error": str(exc)}), file=ef, flush=True)
        return

    write_lock = threading.Lock()
    rate_lock = threading.Lock()
    next_slot = [0.0]
    done_count = [0]
    err_count = [0]

    def worker(row):
        if delay > 0:
            with rate_lock:
                now = time.monotonic()
                wait = max(0.0, next_slot[0] - now)
                next_slot[0] = max(now, next_slot[0]) + delay
            if wait > 0:
                time.sleep(wait)
        return call_one(row)

    with target.open(mode, encoding="utf8", newline="\n") as stream, ThreadPoolExecutor(max_workers=workers) as pool:
        futs = {pool.submit(worker, row): row for row in batch}
        for fut in as_completed(futs):
            row = futs[fut]
            try:
                res = fut.result()
                with write_lock:
                    print(dumps(res), file=stream, flush=True)
                    done_count[0] += 1
                    if done_count[0] % 50 == 0 or done_count[0] == len(batch):
                        print(
                            f"[distill] {done_count[0]}/{len(batch)} ok (errors={err_count[0]})",
                            file=sys.stderr,
                            flush=True,
                        )
            except Exception as exc:
                if not skip_errors:
                    raise
                with write_lock:
                    err_count[0] += 1
                    with err_path.open("a", encoding="utf8", newline="\n") as ef:
                        print(dumps({"id": row["id"], "error": str(exc)}), file=ef, flush=True)
    print(
        f"[distill] finished: {done_count[0]}/{len(batch)} ok (errors={err_count[0]})",
        file=sys.stderr,
        flush=True,
    )


def verify_with_core(rows, core_path):
    """Cross-check deterministic tool rows against SharedCore (v7.2 §6.2)."""
    lib = c.CDLL(str(Path(core_path).resolve()))
    solve = lib.awai_solve
    solve.argtypes, solve.restype = [c.c_char_p, c.c_char_p], c.c_void_p
    free = lib.awai_free
    free.argtypes, free.restype = [c.c_void_p], None
    checked = 0
    for row in rows:
        expr = row.get("tool_input")
        if not expr:
            continue
        mode = row.get("tool_subject") or ("math" if row["subject"] == "tool" else row["subject"])
        raw = solve(mode.encode(), str(expr).encode())
        if not raw:
            raise RuntimeError("SharedCore allocation failure")
        try:
            res = json.loads(c.string_at(raw))
        finally:
            free(raw)
        if not res.get("ok"):
            raise ValueError(f"{row['id']} 确定性计算校验失败: {expr}")
        snippet = row.get("expected_snippet")
        if snippet:
            norm_snip = snippet.replace("\u2212", "-")
            if norm_snip not in res["answer"].replace("\u2212", "-"):
                raise ValueError(f"{row['id']} 求解结果不含预期片段 {snippet!r}")
            if row.get("answer") and norm_snip not in row["answer"].replace("\u2212", "-"):
                raise ValueError(f"{row['id']} 教师答案与程序计算不一致，缺少 {snippet!r}")
        checked += 1
    return checked


def package(rows, dev, reviews, output):
    verify_audit(rows, reviews)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    metadata = {"seed": SEED, "audit_count": len(reviews), "sha256": {}}
    for name, source in [("train", rows), ("dev", dev)]:
        target = output / (name + ".jsonl")
        write_rows(
            target,
            ({k: r[k] for k in ("id", "subject", "question", "answer", "tool_subject") if k in r} for r in source),
        )
        metadata["sha256"][name] = sha256(target.read_bytes()).hexdigest()
    (output / "checks.json").write_text(dumps(metadata) + "\n", encoding="utf8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["check", "distill", "sample", "prepare"])
    p.add_argument("--train", required=True)
    p.add_argument("--dev", required=True)
    p.add_argument("--blind", required=True)
    p.add_argument("--out")
    p.add_argument("--reviews")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--budget-cny", type=float)
    p.add_argument("--reserve-cny", type=float)
    p.add_argument("--resume", action="store_true", help="skip IDs already written in --out and append")
    p.add_argument("--rpm", type=float, default=0, help="optional requests-per-minute throttle")
    p.add_argument("--max-tokens", type=int, default=256, help="completion max_tokens (raise for reasoning teachers)")
    p.add_argument("--workers", type=int, default=1, help="parallel API workers (default 1)")
    p.add_argument("--retries", type=int, default=0, help="bounded retries with backoff on transient network/5xx errors")
    p.add_argument("--skip-errors", action="store_true", help="log failed IDs to .errors.jsonl instead of aborting")
    p.add_argument("--core", type=Path, help="optional SharedCore DLL/SO for programmatic calculation check")
    p.add_argument("--execute", action="store_true", help="send training questions to the configured provider")
    a = p.parse_args()
    rows = load(a.train, answers=a.action in ("sample", "prepare"))
    dev = load(a.dev, answers=a.action == "prepare")
    check_splits(dict(blind=load(a.blind), dev=dev, train=rows))
    if a.core:
        n_checked = verify_with_core(rows + dev, a.core)
        print("程序计算核验通过", n_checked, "条")
    print("通过题面检查，训练分布", dict(Counter(r["subject"] for r in rows)))
    if a.action == "check":
        return
    if not a.out:
        p.error("缺少 --out")
    if a.action == "distill":
        if a.budget_cny is None or a.reserve_cny is None:
            p.error("显式指定 --budget-cny 和 --reserve-cny")
        distill(
            rows,
            a.out,
            a.limit,
            a.reserve_cny,
            a.budget_cny,
            a.execute,
            resume=a.resume,
            rpm=a.rpm,
            max_tokens=a.max_tokens,
            workers=a.workers,
            skip_errors=a.skip_errors,
            retries=a.retries,
        )
    if a.action == "sample":
        write_rows(a.out, audit(rows))
    if a.action == "prepare":
        if not a.reviews:
            p.error("缺少 --reviews")
        package(rows, dev, load(a.reviews, answers=True), a.out)


if __name__ == "__main__":
    main()

"""Local evaluation. validate and run never send data to a network service."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import sys
import time
import unicodedata

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "training"))
from data_pipeline import check_splits, dumps, load, system  # noqa: E402
from host import Core, Engine  # noqa: E402

SUBJECTS = ("math", "physics", "chemistry", "biology")
COUNTS = dict.fromkeys(SUBJECTS, 250) | {"general": 200}
VISIBLE = ("objects", "labels", "connections", "values", "conditions")
NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def rows(path):
    with Path(path).open(encoding="utf-8-sig") as f:
        for n, line in enumerate(f, 1):
            item = json.loads(line)
            require(isinstance(item, dict), f"第 {n} 行不是记录")
            yield item


def text(x):
    return isinstance(x, str) and bool(x.strip()) and not any(
        k in x.lower() for k in ("\0", "<|", "<think>", "</think>"))


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def diagram(item):
    d = item.get("diagram")
    if d is None:
        return ""
    require(isinstance(d, dict) and "objects" in d and set(d) <= set(VISIBLE),
            "图题仅可转录对象、标签、连接、可见数值和题干条件")
    require(item.get("visible_only_reviewed") is True and text(item.get("reviewer")),
            "须人工核对图面并记录复核人")
    sections = []
    for k, title in zip(VISIBLE, ("对象", "标签", "连接", "标值", "题干条件")):
        values = d.get(k, [])
        require(isinstance(values, list) and (k != "objects" or values), "图面字段应为数组且对象不能为空")
        for v in values:
            require(text(v) and not re.search(r"所以|因此|可知|答案|解析|推得|可得|推出|显然|故选|由此", v),
                    "图面字段含疑似推理或解答")
        if values:
            sections.append(title + "：" + "、".join(values))
    return "\n图面转录\n" + "\n".join(sections)


def validate(items, smoke, train=None, dev=None):
    require(items, "空题集")
    stat = {s: Counter() for s in COUNTS}
    for i, r in enumerate(items, 1):
        s, kind, origin = r.get("subject"), r.get("kind"), r.get("origin")
        require(s in COUNTS and text(r.get("id")) and text(r.get("question")), f"第 {i} 行题干或编号不合法")
        require(origin in ("existing", "new", "variant") and text(r.get("source")), f"第 {i} 行无来源")
        if origin == "variant":
            require(text(r.get("parent")) and r["parent"] != r["id"] and r.get("independent") is True,
                    f"第 {i} 行请标明独立改编来源和审核")
        if kind == "choice":
            require(isinstance(r.get("answer"), str) and re.fullmatch("[A-H]+", r["answer"])
                    and len(set(r["answer"])) == len(r["answer"]), f"第 {i} 行选项错误")
        elif kind == "numeric":
            require(finite(r.get("answer")) and finite(r.get("atol")) and r["atol"] >= 0
                    and isinstance(r.get("unit", ""), str), f"第 {i} 行缺少有限数值或绝对容差")
        else:
            require(kind == "manual" and text(r.get("rubric")), f"第 {i} 行缺少人工评分标准")
        stat[s].update(["total", kind, origin])
        if diagram(r):
            stat[s]["diagram"] += 1

    groups = {}
    if not smoke:
        require(train and dev, "正式集须提供独立训练集与开发集")
    for key, path in (("train", train), ("dev", dev)):
        if path:
            groups[key] = load(path)
    check_splits({**groups, "evaluation": items})
    if not smoke:
        for s, n in COUNTS.items():
            require(stat[s]["total"] == n, f"{s} 须恰好 {n} 道")
            if s in SUBJECTS:
                require(stat[s]["diagram"] >= 50, f"{s} 图题少于 20%")
                require(stat[s]["new"] + stat[s]["variant"] >= 75, f"{s} 新题与独立变式少于 30%")
    return {"smoke": smoke, "subjects": stat}


NUMERIC_TOOLS = frozenset({
    "arithmetic", "linear", "product", "quotient", "energy", "velocity", "displacement",
    "kinematics", "molar_mass", "moles", "concentration", "dilution", "stp_gas", "ph",
    "gravity", "incline", "coulomb", "induction", "cutting_emf", "permutation",
    "combination", "conditional_probability", "point_line_distance", "mark_recapture",
    "photosynthesis", "energy_transfer",
})


def grade(r, result):
    if result["status"] != "complete":
        return 0
    if r["kind"] == "manual":
        return None
    value = unicodedata.normalize("NFKC", result["answer"]).strip().rstrip("。")
    value = re.sub(r"^答案\s*[:：]\s*", "", value).strip()
    if r["kind"] == "choice":
        # Accept a copied label and its exact option text, but never arbitrary
        # explanations, contradictory answers or a second option.
        match = re.fullmatch(r"([A-H])[.、:]\s*(.+)", value)
        if match:
            question = unicodedata.normalize("NFKC", r.get("question", ""))
            options = re.findall(r"(?:^|[\s。?])([A-H])[.、:]\s*(.+?)(?=\s+[A-H][.、:]|$)", question, re.S)
            if (match[1], match[2]) in options:
                value = match[1]
        value = re.sub(r"[,、\s]", "", value.upper())
        return int(sorted(value) == sorted(r["answer"]))
    if result.get("tool") in NUMERIC_TOOLS:
        value = value.rsplit("=", 1)[-1].removeprefix("计算结果为").strip()
    unit = unicodedata.normalize("NFKC", r.get("unit", ""))
    match = re.fullmatch(f"({NUMBER})\\s*{re.escape(unit)}", value)
    if not match:
        return 0
    try:
        number = Decimal(match.group(1))
        if not number.is_finite() or abs(number.adjusted()) > 500:
            return 0
        return int(abs(number - Decimal(str(r["answer"]))) <= Decimal(str(r["atol"])))
    except InvalidOperation:
        return 0


def ask(r, args, core, engine):
    q, s = r["question"] + diagram(r), r["subject"]
    if args.tools:
        result = core.call(core.solve, s, q)
        if result.get("ok"):
            return dict(status="complete", answer=result["answer"], tool=result["tool"])
    if not engine:
        return dict(status="unsupported", answer="", tool="none")
    if args.knowledge and s != "general":
        card = core.call(core.search, s, q)
        hits = card.get("hits") or []
        top_score = hits[0].get("bm25", 0) if hits else 0
        if card.get("ok") and top_score <= -4.5:
            q = f"题目：{q}\n参考知识（仅作提示，无关请忽略，只解原题）：{card['answer'][:120]}"
    extra = {"choice": "只输出所选的大写选项字母。", "numeric": "只输出数值及题目要求的单位。", "manual": ""}
    return engine.generate(system(s) + extra[r["kind"]], q)


def run(args, items, config):
    require(args.engine and args.model or args.tools, "至少启用本地引擎或工具")
    require(bool(args.engine) == bool(args.model), "引擎和模型必须一起提供")
    require(not args.lora or (args.engine and math.isfinite(args.lora_scale) and args.lora_scale != 0),
            "启用 LoRA 需要引擎与非零缩放系数")
    require(not args.deep or args.engine, "深度模式需要引擎")
    require(0 < args.tokens < args.ctx and math.isfinite(args.seconds) and args.seconds > 0, "无效预算")
    hashes = {k: sha(v) for k, v in vars(args).items() if isinstance(v, Path) and k != "out"}
    family = None
    if args.model:
        stock = json.loads((ROOT / "models/manifest.json").read_text(encoding="utf8"))
        family = next((m["family"] for m in stock if m["sha256"] == hashes["model"]), None)
        require(not family or not args.family or family == args.family, "模型系列不匹配")
        family = family or args.family
        require(family and (family != "qwen3" or args.ctx <= 1024), "请指定模型系列或缩短上下文")
        require(not args.deep or (args.tokens > 136 and family in ("qwen3", "qwen35")), "当前配置不支持深思")
    config.update(options={k:v for k,v in vars(args).items() if not isinstance(v,Path)},
                  host=platform.platform(), family=family, sha256=hashes, runner=sha(__file__),
                  bindings=sha(Path(__file__).with_name("host.py")),
                  instructions={s:system(s) for s in COUNTS}, started=datetime.now(timezone.utc).isoformat())
    args.out.mkdir(parents=True, exist_ok=False)
    core = Core(args.core) if args.core else None
    require(core or not (args.tools or args.knowledge), "启用工具或知识库需要 --core")
    if args.index:
        require(core and args.knowledge, "--index 需与 --knowledge 和 --core 一起使用")
        config["knowledge_metadata"] = core.open_index(args.index)
    start = time.monotonic()
    engine = Engine(args, family) if args.engine else None
    config["load_ms"] = (time.monotonic()-start)*1000
    try:
        (args.out/"config.json").write_text(dumps(config)+"\n", encoding="utf8")
        with (args.out/"results.jsonl").open("x", encoding="utf8") as out:
            for r in items:
                now = datetime.now(timezone.utc).isoformat()
                t = time.monotonic()
                try:
                    result = ask(r, args, core, engine)
                except RuntimeError as err:
                    result = dict(status="error", answer="", error=str(err))
                ms = (time.monotonic()-t)*1000
                if ms > args.seconds * 1000:
                    result["status"] = "timeout"
                result.update(id=r["id"], subject=r["subject"], started=now, elapsed_ms=ms,
                              score=grade(r,result))
                print(dumps(result), file=out, flush=True)
        (args.out/"complete.json").write_text(dumps({
            f:sha(args.out/f) for f in ("config.json","results.jsonl")
        })+"\n", encoding="utf8")
    finally:
        if engine:
            engine.close(engine.ctx)


def summarize(questions, folder, reviews=None):
    cfg = json.loads((folder/"config.json").read_text(encoding="utf8"))
    done = json.loads((folder/"complete.json").read_text(encoding="utf8"))
    require(all(sha(folder/f)==done[f] for f in ("config.json","results.jsonl")), "配置或输出已变")
    require(sha(questions)==cfg["sha256"]["questions"], "题目集摘要变化")
    results = list(rows(folder/"results.jsonl"))
    items = list(rows(questions))
    require(len(results)==len(items), "结果不完整")
    manual, scores, pending = {}, defaultdict(list), []
    if reviews:
        for m in rows(reviews):
            require(text(m.get("reviewer")) and finite(m.get("score")) and 0 <= m["score"] <= 1
                    and m["id"] not in manual, "人工记录缺失评分人、分值错误或编号重复")
            manual[m["id"]] = m["score"]
    for item, result in zip(items,results):
        require(item["id"]==result["id"] and item["subject"]==result["subject"], "结果错位")
        score = result["score"]
        if score is None:
            score = manual.pop(item["id"],None)
        if score is None:
            pending.append(item["id"])
        else:
            scores[item["subject"]].append(score)
    require(not manual, "包含无对应主观题的人工评分")
    summary = dict(smoke=cfg["smoke"], pending=pending, statuses=Counter(r["status"] for r in results))
    if not pending and not cfg["smoke"]:
        pct = {s:100*sum(scores[s])/COUNTS[s] for s in COUNTS}
        summary.update(subjects=pct, four_subject_mean=sum(pct[s] for s in SUBJECTS)/4,
                       general=pct["general"])
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action",required=True)
    for action in ("validate","run"):
        p = sub.add_parser(action)
        p.add_argument("questions",type=Path)
        p.add_argument("--smoke",action="store_true")
        for field in ("train","dev"):
            p.add_argument("--"+field,type=Path)
    p.add_argument("--out",type=Path,required=True)
    for field in ("core","engine","model","index","lora"):
        p.add_argument("--"+field,type=Path)
    p.add_argument("--lora-scale",type=float,default=1.0)
    for field in ("tools","knowledge","deep"):
        p.add_argument("--"+field,action="store_true")
    p.add_argument("--family",choices=["qwen25","mnn","qwen3","qwen35"])
    p.add_argument("--ctx",type=int,choices=[512,1024,2048],default=1024)
    p.add_argument("--kv",type=int,choices=[0,1,2],default=0)
    p.add_argument("--threads",type=int,choices=[1,2],default=2)
    p.add_argument("--tokens",type=int,default=256)
    p.add_argument("--seconds",type=float,default=120)
    p = sub.add_parser("report")
    p.add_argument("questions", type=Path)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--reviews",type=Path)
    args = parser.parse_args()
    if args.action=="report":
        print(dumps(summarize(args.questions,args.out,args.reviews)))
        return
    items = list(rows(args.questions))
    config = validate(items,args.smoke,args.train,args.dev)
    print(dumps(config))
    if args.action=="run":
        run(args,items,config)


if __name__=="__main__":
    try:
        main()
    except (ValueError, OSError, RuntimeError, KeyError) as exc:
        sys.exit(str(exc))

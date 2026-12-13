"""Windows/Linux PC-side end-to-end AWAI certification and interactive chat harness."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
BENCHMARKS_DIR = ROOT / "benchmarks"
TRAINING_DIR = ROOT / "training"
ENGINE_DIR = ROOT / "Engine"

for _p in (str(BENCHMARKS_DIR), str(TRAINING_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from data_pipeline import system as subject_system  # noqa: E402
from host import Core, Engine  # noqa: E402


def discover_host_binaries(host_dir):
    """Locate awaicore and awaihost shared libraries inside flat or CMake build layouts."""
    root = Path(host_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Host binary directory not found: {root}")
    core_names = ("awaicore.dll", "libawaicore.so", "libawaicore.dylib")
    engine_names = ("awaihost.dll", "libawaihost.so", "libawaihost.dylib")

    def find_one(candidates):
        matches = []
        for name in candidates:
            for p in root.rglob(name):
                if p.is_file():
                    matches.append(p)
        if not matches:
            return None
        matches.sort(key=lambda p: (len(p.parts), "Release" not in p.parts, str(p)))
        return matches[0]

    core = find_one(core_names)
    engine = find_one(engine_names)
    if not core:
        raise FileNotFoundError(f"Could not find awaicore library under {root}")
    if not engine:
        raise FileNotFoundError(f"Could not find awaihost library under {root}")
    return core, engine


def infer_family(model_path, explicit=None):
    """Infer AWAI engine model family from filename unless explicitly overridden."""
    if explicit:
        return explicit
    name = Path(model_path).name.lower()
    if any(tok in name for tok in ("qwen3.5", "qwen3_5", "qwen35")):
        return "qwen35"
    if "qwen3" in name:
        return "qwen3"
    if any(tok in name for tok in ("qwen2.5", "qwen2_5", "qwen25")):
        return "qwen25"
    if "mnn" in name:
        return "mnn"
    raise ValueError(f"Cannot infer model family from {Path(model_path).name}; pass --family")


def build_watch_prompt_input(core, subject, question, use_tools=True, use_knowledge=True, bm25_cutoff=-4.5):
    """Apply Watch's exact solver-first and BM25-gated RAG prompt formatting."""
    solved = None
    if use_tools and subject != "general":
        res = core.call(core.solve, subject, question)
        if res.get("ok"):
            solved = res
            return {
                "solved": solved,
                "rag": None,
                "user_turn": question,
                "rag_injected": False,
                "rag_reason": "skipped_on_deterministic_solve",
            }
    if use_knowledge and subject != "general":
        hit = core.call(core.search, subject, question)
        hits = hit.get("hits") or []
        if hit.get("ok") and hits and float(hits[0].get("bm25", 0.0)) <= bm25_cutoff:
            card_snippet = (hit.get("answer") or "")[:160]
            prompt_turn = f"题目：{question}\n参考知识（仅作提示，无关请忽略，只解原题）：{card_snippet}"
            return {
                "solved": None,
                "rag": {"bm25": hits[0].get("bm25"), "card_count": len(hits)},
                "user_turn": prompt_turn,
                "rag_injected": True,
                "rag_reason": "bm25_passed",
            }
        return {
            "solved": None,
            "rag": {"ok": bool(hit.get("ok")), "bm25": hits[0].get("bm25") if hits else None},
            "user_turn": question,
            "rag_injected": False,
            "rag_reason": "below_threshold_or_miss",
        }
    return {
        "solved": None,
        "rag": None,
        "user_turn": question,
        "rag_injected": False,
        "rag_reason": "rag_disabled",
    }


def ensure_index(index_path, core_path):
    idx = Path(index_path)
    if idx.exists():
        return idx
    build_script = ROOT / "knowledge" / "build.py"
    cards = ROOT / "knowledge" / "cards.tsv"
    subprocess.run(
        [sys.executable, str(build_script), str(cards), str(idx), "--core", str(core_path)],
        check=True,
        cwd=ROOT,
    )
    return idx


def _gate1_core(core_path, index_path):
    core = Core(core_path)
    idx_info = core.open_index(Path(index_path))
    checks = []
    cards = int(idx_info.get("count", idx_info.get("cards", 0)))
    if cards != 160:
        raise RuntimeError(f"Expected 160 knowledge cards, got {cards}")
    checks.append({"name": "knowledge_cards", "ok": True, "cards": cards})

    solve_cases = [
        ("math", "2x+11=3", "-4"),
        ("math", "x^2-5x+6=0", "2"),
        ("physics", "m=2,a=3,F=?", "6"),
        ("chemistry", "摩尔质量:NaCl", "58.5"),
        ("biology", "Aa×Aa", "AA 25%"),
    ]
    for subj, expr, expected in solve_cases:
        res = core.call(core.solve, subj, expr)
        ok = bool(res.get("ok")) and expected in str(res.get("answer", ""))
        checks.append({"name": f"solve:{subj}:{expr}", "ok": ok, "answer": res.get("answer")})
        if not ok:
            raise RuntimeError(f"SharedCore solve failed on {subj} {expr!r}: {res!r}")

    eq_search = core.call(core.search, "math", "2x+11=3")
    if eq_search.get("ok"):
        raise RuntimeError(f"Noisy equation '2x+11=3' unexpectedly matched FTS5: {eq_search!r}")
    checks.append({"name": "search_rejects_2x_plus_11", "ok": True})

    ellipse_q = "已知椭圆 x^2/25+y^2/9=1，求离心率"
    el_hit = core.call(core.search, "math", ellipse_q)
    hits = el_hit.get("hits") or []
    bm25 = hits[0].get("bm25") if hits else None
    if not el_hit.get("ok") or bm25 is None or float(bm25) > -4.5:
        raise RuntimeError(f"Expected strong ellipse hit <= -4.5, got {el_hit!r}")
    checks.append({"name": "search_ellipse_bm25", "ok": True, "bm25": bm25})
    return {"ok": True, "cards": cards, "checks": checks}


def _gate2_mnn(engine_path, model_path):
    t0 = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(ENGINE_DIR / "test_pipeline.py"), "--engine", str(engine_path), "--model", str(model_path)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)
    if proc.returncode != 0:
        raise RuntimeError(
            f"Gate 2 MNN pipeline failed (code={proc.returncode}):\n{proc.stdout}\n{proc.stderr}"
        )
    return {
        "ok": True,
        "model": Path(model_path).name,
        "bytes": Path(model_path).stat().st_size,
        "elapsed_ms": elapsed_ms,
        "stdout": proc.stdout.strip().splitlines(),
    }


def _check_smoke_row(row, answer):
    kind = row.get("kind")
    if kind == "numeric":
        nums = re.findall(r"[-+]?\d+(?:\.\d+)?", answer.replace(",", ""))
        target = float(row["answer"])
        atol = float(row.get("atol", 1e-3))
        for n in nums:
            if abs(float(n) - target) <= max(atol, 1e-6):
                return True
        return False
    if kind == "choice":
        target = str(row["answer"]).upper()
        m = re.findall(r"\b([A-D])\b", answer.upper())
        return bool(m) and m[0] == target
    if row["id"] == "sm-b":
        norm = answer.replace("：", ":")
        return "1:2:1" in norm or ("AA 25%" in norm and "Aa 50%" in norm and "aa 25%" in norm)
    return bool(answer.strip())


def _gate3_model(
    engine_path,
    core_path,
    index_path,
    model_path,
    family,
    ctx,
    threads,
    seconds=300,
    lora=None,
    lora_scale=1.0,
):
    core = Core(core_path)
    core.open_index(Path(index_path))

    class Opts:
        pass

    args = Opts()
    args.engine = Path(engine_path)
    args.model = Path(model_path)
    args.ctx = int(ctx)
    args.kv = 0
    args.threads = int(threads)
    args.seconds = int(seconds)
    args.tokens = 256
    args.deep = False
    args.lora = Path(lora) if lora else None
    args.lora_scale = float(lora_scale)

    t_load = time.monotonic()
    eng = Engine(args, family)
    load_ms = round((time.monotonic() - t_load) * 1000.0, 1)
    math_sys = subject_system("math")
    results = {"model": Path(model_path).name, "family": family, "bytes": Path(model_path).stat().st_size, "load_ms": load_ms}

    try:
        # 1. 2x+11=3 RAG non-interference + raw quick/deep probe + Watch deterministic solver path
        rag_off_res = eng.generate(math_sys, "2x+11=3")
        rag_on_info = build_watch_prompt_input(core, "math", "2x+11=3", use_tools=False, use_knowledge=True)
        rag_on_res = eng.generate(math_sys, rag_on_info["user_turn"])
        rag_equal = (not rag_on_info["rag_injected"]) and (rag_on_res["answer"] == rag_off_res["answer"])
        on_topic = ("2x" in rag_off_res["answer"]) or ("-4" in rag_off_res["answer"])
        if not rag_equal or not on_topic:
            raise RuntimeError(
                f"{Path(model_path).name} RAG gating interference on '2x+11=3': "
                f"injected={rag_on_info['rag_injected']} off={rag_off_res!r} on={rag_on_res!r}"
            )
        raw_quick_correct = ("-4" in rag_off_res["answer"])
        raw_quick_status = rag_off_res["status"]
        raw_deep_correct = None
        raw_deep_status = None
        raw_deep_answer = None
        raw_deep_eval_ms = None
        if not raw_quick_correct or raw_quick_status != "complete":
            args.deep = True
            args.tokens = 384
            try:
                deep_res = eng.generate(math_sys, "2x+11=3")
            finally:
                args.deep = False
                args.tokens = 256
            raw_deep_correct = ("-4" in deep_res["answer"])
            raw_deep_status = deep_res["status"]
            raw_deep_answer = deep_res["answer"]
            raw_deep_eval_ms = round(float(deep_res["metrics"]["eval_ms"]), 1)

        watch_checks = []
        for eq in ("2x+11=3", "解方程 2x+11=3"):
            watch_eq = build_watch_prompt_input(core, "math", eq, use_tools=True, use_knowledge=True)
            w_ok = (
                watch_eq["solved"] is not None
                and not watch_eq["rag_injected"]
                and "-4" in str(watch_eq["solved"].get("answer", ""))
            )
            watch_checks.append({
                "question": eq,
                "ok": w_ok,
                "rag_injected": watch_eq["rag_injected"],
                "answer": watch_eq["solved"]["answer"] if watch_eq["solved"] else None,
            })
            if not w_ok:
                raise RuntimeError(f"Watch solver gating failed on {eq!r}: {watch_eq!r}")

        results["equation_checks"] = {
            "rag_equal": rag_equal,
            "watch_ok": all(c["ok"] for c in watch_checks),
            "raw_quick_correct": raw_quick_correct,
            "raw_quick_status": raw_quick_status,
            "raw_quick_answer": rag_off_res["answer"],
            "raw_quick_eval_ms": round(float(rag_off_res["metrics"]["eval_ms"]), 1),
            "raw_quick_generated": int(rag_off_res["metrics"]["generated"]),
            "raw_deep_correct": raw_deep_correct,
            "raw_deep_status": raw_deep_status,
            "raw_deep_answer": raw_deep_answer,
            "raw_deep_eval_ms": raw_deep_eval_ms,
            "watch_solver_checks": watch_checks,
        }

        # 2. Ellipse strong RAG check
        args.tokens = 384
        el_q = "已知椭圆 x^2/25+y^2/9=1，求离心率"
        el_info = build_watch_prompt_input(core, "math", el_q, use_tools=False, use_knowledge=True)
        if not el_info["rag_injected"]:
            raise RuntimeError(f"Expected ellipse card to pass BM25 gate, got {el_info!r}")
        el_res = eng.generate(math_sys, el_info["user_turn"])
        el_ok = any(tok in el_res["answer"] for tok in ("0.8", "4/5", r"\frac{4}{5}"))
        results["ellipse_check"] = {
            "ok": el_ok,
            "status": el_res["status"],
            "answer": el_res["answer"],
            "eval_ms": el_res["metrics"]["eval_ms"],
            "generated": el_res["metrics"]["generated"],
        }
        if not el_ok:
            raise RuntimeError(f"{Path(model_path).name} failed ellipse check: {el_res!r}")

        # 3. Quick 1+1 check (+ single deep fallback probe if untuned low-bit quick misses)
        args.tokens = 96
        q_res = eng.generate("请用中文简答，先给结论。条件不足请说明。", "1+1等于几？只回答数字。")
        q_ok = (q_res["status"] == "complete" and "2" in q_res["answer"])
        q_entry = {
            "ok": q_ok,
            "status": q_res["status"],
            "answer": q_res["answer"],
            "eval_ms": round(float(q_res["metrics"]["eval_ms"]), 1),
        }
        if not q_ok:
            args.deep = True
            args.tokens = 256
            try:
                q_deep = eng.generate("请用中文简答，先给结论。条件不足请说明。", "1+1等于几？只回答数字。")
            finally:
                args.deep = False
                args.tokens = 96
            q_entry["deep_ok"] = ("2" in q_deep["answer"])
            q_entry["deep_answer"] = q_deep["answer"]
            q_entry["deep_eval_ms"] = round(float(q_deep["metrics"]["eval_ms"]), 1)
        results["quick_1plus1"] = q_entry

        # 4. 5-subject smoke suite (benchmarks/smoke.jsonl)
        args.tokens = 256
        smoke_path = BENCHMARKS_DIR / "smoke.jsonl"
        smoke_rows = [json.loads(line) for line in smoke_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        smoke_out = []
        for row in smoke_rows:
            t0 = time.monotonic()
            prompt_info = build_watch_prompt_input(core, row["subject"], row["question"], use_tools=True, use_knowledge=True)
            if prompt_info["solved"] is not None:
                ans = str(prompt_info["solved"]["answer"])
                source = "shared_core"
                gen_tokens = 0
                eval_ms = round((time.monotonic() - t0) * 1000.0, 2)
                tok_s = None
            else:
                gen = eng.generate(subject_system(row["subject"]), prompt_info["user_turn"])
                ans = gen["answer"]
                source = "engine"
                gen_tokens = int(gen["metrics"]["generated"])
                eval_ms = float(gen["metrics"]["eval_ms"])
                tok_s = round((gen_tokens * 1000.0 / eval_ms), 2) if eval_ms > 0 else None
            ok = _check_smoke_row(row, ans)
            case = {
                "id": row["id"],
                "subject": row["subject"],
                "ok": ok,
                "source": source,
                "answer": ans,
                "generated": gen_tokens,
                "eval_ms": round(eval_ms, 1),
                "tok_per_s": tok_s,
            }
            if row["id"] == "sm-g" and not ok:
                args.deep = True
                args.tokens = 384
                try:
                    deep_gen = eng.generate(subject_system(row["subject"]), prompt_info["user_turn"])
                finally:
                    args.deep = False
                    args.tokens = 256
                case["deep_ok"] = _check_smoke_row(row, deep_gen["answer"])
                case["deep_answer"] = deep_gen["answer"]
                case["deep_eval_ms"] = round(float(deep_gen["metrics"]["eval_ms"]), 1)
            smoke_out.append(case)
        passed = sum(1 for s in smoke_out if s["ok"])
        stem_passed = sum(1 for s in smoke_out if s["id"] != "sm-g" and s["ok"])
        sm_g_nonempty = any(s["id"] == "sm-g" and bool(s["answer"].strip()) for s in smoke_out)
        results["smoke_5subject"] = {
            "passed": passed,
            "stem_passed": stem_passed,
            "total": len(smoke_out),
            "cases": smoke_out,
        }
        results["ok"] = (stem_passed == 4 and sm_g_nonempty and q_ok)
    finally:
        eng.close(eng.ctx)
    return results


def _collect_models(args):
    candidates = []
    seen = set()

    def add_model(path, fam=None):
        p = Path(path).resolve()
        if not p.exists():
            raise FileNotFoundError(f"Model file not found: {p}")
        if p in seen:
            return
        seen.add(p)
        candidates.append((p, infer_family(p, fam)))

    for mpath in (args.model or ()):
        add_model(mpath, args.family)
    if args.models_dir:
        mdir = Path(args.models_dir).resolve()
        if not mdir.exists():
            raise FileNotFoundError(f"Models directory not found: {mdir}")
        for p in sorted(mdir.glob("*.gguf")):
            low = p.name.lower()
            if "imatrix" in low or "lora" in low:
                continue
            add_model(p, None)
    if not candidates:
        raise ValueError("Specify --model or --models-dir containing at least one GGUF")
    # Run MNN pipeline gate first, then non-MNN reasoning models sequentially
    candidates.sort(key=lambda item: (0 if item[1] == "mnn" else 1, item[0].name))
    return candidates


def _write_summary_md(report, out_path):
    lines = ["# AWAI PC Certification Report", ""]
    lines.append(f"- Core: `{report['core']}`")
    lines.append(f"- Engine: `{report['engine']}`")
    lines.append(f"- Knowledge Index: `{report['index']}` ({report['gate1_core']['cards']} cards)")
    lines.append(f"- Overall OK: `{report['overall_ok']}`")
    lines.append("")
    if report.get("gate2_mnn"):
        g2 = report["gate2_mnn"]
        lines.append(f"## Gate 2 (MNN Pipeline): `{g2['model']}` — OK ({g2['bytes']:,} B, {g2['elapsed_ms']} ms)")
        lines.append("")
    if report.get("gate3_models"):
        lines.append("## Gate 3 (Reasoning + RAG Gating + 5-Subject Smoke)")
        lines.append("")
        lines.append("| Model | Family | Bytes | 2x+11=3 (RAG-Eq / Watch / Quick / Deep) | Ellipse | 1+1 | Smoke (quick) | sm-g deep |")
        lines.append("|---|---|---:|:---:|:---:|:---:|:---:|:---:|")
        for m in report["gate3_models"]:
            eq = m["equation_checks"]
            eq_col = f"{eq['rag_equal']} / {eq['watch_ok']} / {eq['raw_quick_correct']} / {eq['raw_deep_correct']}"
            sm_g = next((c for c in m["smoke_5subject"]["cases"] if c["id"] == "sm-g"), {})
            deep_col = "quick-ok" if sm_g.get("ok") else str(sm_g.get("deep_ok", "-"))
            lines.append(
                f"| `{m['model']}` | `{m['family']}` | {m['bytes']:,} | {eq_col} | {m['ellipse_check']['ok']} | {m['quick_1plus1']['ok']} | {m['smoke_5subject']['passed']}/{m['smoke_5subject']['total']} | {deep_col} |"
            )
    Path(out_path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def _flush_report(report, out_dir):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    _write_summary_md(report, out_dir / "summary.md")


def cmd_certify(args):
    core_path, engine_path = discover_host_binaries(args.host_dir)
    index_path = ensure_index(args.index, core_path)
    models = _collect_models(args)
    out_dir = Path(args.out).resolve()

    report = {
        "host_os": sys.platform,
        "core": str(core_path),
        "engine": str(engine_path),
        "index": str(Path(index_path).resolve()),
        "gate1_core": _gate1_core(core_path, index_path),
        "gate2_mnn": None,
        "gate3_models": [],
        "overall_ok": False,
    }
    _flush_report(report, out_dir)

    for model_path, family in models:
        print(f"[certify] Running {model_path.name} (family={family})...", file=sys.stderr, flush=True)
        if family == "mnn":
            report["gate2_mnn"] = _gate2_mnn(engine_path, model_path)
        else:
            res = _gate3_model(
                engine_path,
                core_path,
                index_path,
                model_path,
                family,
                args.ctx,
                args.threads,
                seconds=args.seconds,
                lora=args.lora,
                lora_scale=args.lora_scale,
            )
            report["gate3_models"].append(res)
        _flush_report(report, out_dir)

    report["overall_ok"] = bool(report["gate1_core"]["ok"]) and all(
        m["ok"] for m in report["gate3_models"]
    ) and (report["gate2_mnn"] is None or bool(report["gate2_mnn"]["ok"]))

    _flush_report(report, out_dir)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["overall_ok"]:
        raise SystemExit(1)


def cmd_chat(args):
    core_path, engine_path = discover_host_binaries(args.host_dir)
    index_path = ensure_index(args.index, core_path)
    family = infer_family(args.model, args.family)
    core = Core(core_path)
    core.open_index(Path(index_path))

    class Opts:
        pass

    opts = Opts()
    opts.engine = engine_path
    opts.model = Path(args.model)
    opts.ctx = int(args.ctx)
    opts.kv = 0
    opts.threads = int(args.threads)
    opts.seconds = int(args.seconds)
    opts.tokens = 512 if args.deep else 256
    opts.deep = bool(args.deep)
    opts.lora = Path(args.lora) if args.lora else None
    opts.lora_scale = float(args.lora_scale)

    eng = Engine(opts, family)
    subject = args.subject
    use_tools = bool(args.tools)
    use_rag = bool(args.knowledge)

    def answer_one(q):
        info = build_watch_prompt_input(core, subject, q, use_tools=use_tools, use_knowledge=use_rag)
        if info["solved"] is not None:
            print(f"[Core:{subject}] {info['solved']['answer']}")
            return
        res = eng.generate(subject_system(subject), info["user_turn"])
        print(f"[{family}:{subject}|rag={info['rag_injected']}|{res['status']}] {res['answer']}")

    try:
        if args.question:
            answer_one(args.question)
            return
        print(f"AWAI PC Chat ready ({Path(args.model).name}, family={family}, subject={subject}).")
        print("Commands: /mode <math|physics|chemistry|biology|general>, /rag on|off, /tools on|off, /deep on|off, /quit")
        while True:
            try:
                line = input("> ").strip()
            except EOFError:
                break
            if not line:
                continue
            if line in ("/quit", "/exit"):
                break
            if line.startswith("/mode "):
                subject = line.split(None, 1)[1].strip()
                print(f"Switched subject -> {subject}")
                continue
            if line.startswith("/rag "):
                use_rag = line.split(None, 1)[1].strip().lower() == "on"
                print(f"RAG -> {use_rag}")
                continue
            if line.startswith("/tools "):
                use_tools = line.split(None, 1)[1].strip().lower() == "on"
                print(f"Tools -> {use_tools}")
                continue
            if line.startswith("/deep "):
                opts.deep = line.split(None, 1)[1].strip().lower() == "on"
                opts.tokens = 512 if opts.deep else 256
                print(f"Deep -> {opts.deep}")
                continue
            answer_one(line)
    finally:
        eng.close(eng.ctx)


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    c = sub.add_parser("certify", help="Run full PC-side Core/RAG/MNN/LLM certification")
    c.add_argument("--host-dir", type=Path, required=True)
    c.add_argument("--index", type=Path, default=ROOT / "knowledge" / "awai.sqlite")
    c.add_argument("--models-dir", type=Path)
    c.add_argument("--model", type=Path, action="append")
    c.add_argument("--family", choices=["mnn", "qwen25", "qwen3", "qwen35"])
    c.add_argument("--lora", type=Path)
    c.add_argument("--lora-scale", type=float, default=1.0)
    c.add_argument("--ctx", type=int, default=1024)
    c.add_argument("--threads", type=int, default=2)
    c.add_argument("--seconds", type=int, default=300)
    c.add_argument("--out", type=Path, required=True)

    ch = sub.add_parser("chat", help="Interactive or single-shot local PC chat using Watch engine")
    ch.add_argument("--host-dir", type=Path, required=True)
    ch.add_argument("--index", type=Path, default=ROOT / "knowledge" / "awai.sqlite")
    ch.add_argument("--model", type=Path, required=True)
    ch.add_argument("--family", choices=["mnn", "qwen25", "qwen3", "qwen35"])
    ch.add_argument("--lora", type=Path)
    ch.add_argument("--lora-scale", type=float, default=1.0)
    ch.add_argument("--subject", choices=["math", "physics", "chemistry", "biology", "general"], default="math")
    ch.add_argument("--knowledge", action=argparse.BooleanOptionalAction, default=True)
    ch.add_argument("--tools", action=argparse.BooleanOptionalAction, default=True)
    ch.add_argument("--deep", action="store_true")
    ch.add_argument("--ctx", type=int, default=1024)
    ch.add_argument("--threads", type=int, default=2)
    ch.add_argument("--seconds", type=int, default=300)
    ch.add_argument("--question")
    return p.parse_args(argv)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    args = parse(argv)
    if args.command == "certify":
        cmd_certify(args)
    else:
        cmd_chat(args)


if __name__ == "__main__":
    main()

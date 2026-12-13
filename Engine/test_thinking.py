"""Check real Qwen3 quick answers, bounded thinking and early exit on the host."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from host import Core, Engine  # noqa: E402


def quick_math(e, user_turn, limit=96):
    prompt = ("<|im_start|>system\n请用中文简答，先给结论。条件不足请说明。高考数学。检查定义域与解，列关键算式。<|im_end|>\n"
              f"<|im_start|>user\n{user_turn}<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n")
    if not e.start(e.ctx, prompt.encode(), limit, 0, False, None, 0):
        raise RuntimeError(e.error().decode())
    for _ in range(512):
        code = e.step(e.ctx, 2, False)
        if code < 0:
            raise RuntimeError(e.error().decode())
        if code:
            break
    answer = e.answer(e.ctx).decode().strip()
    stats = e.stats(e.ctx)
    if code != 1 or stats.thinking or not answer:
        raise RuntimeError(f"Qwen3 quick math failed: code={code} answer={answer!r}")
    return answer


def check_rag_gating(e, core_path, index_path):
    core = Core(core_path)
    core.open_index(index_path)
    if core.call(core.search, 'math', '2x+11=3')['ok']:
        raise RuntimeError("Noisy equation 2x+11=3 unexpectedly matched FTS5")
    for text in ('2x+11=3', '解方程 2x+11=3'):
        solved = core.call(core.solve, 'math', text)
        if not solved.get('ok') or '-4' not in str(solved.get('answer', '')):
            raise RuntimeError(f"Expected SharedCore to solve {text!r}, got {solved!r}")
        if text == '2x+11=3':
            raw_ans = quick_math(e, text)
            print("rag_gated_raw", repr(text), "->", repr(raw_ans))
            if '2x' not in raw_ans and '11' not in raw_ans and '-4' not in raw_ans:
                raise RuntimeError(f"Qwen3 RAG hijacked {text!r}: {raw_ans!r}")
        user_turn = f"题目：{text}\n本地求解器结果：{solved['answer']}"
        ans = quick_math(e, user_turn)
        print("rag_gated", repr(text), "->", repr(ans))
        if '-4' not in ans:
            raise RuntimeError(f"Qwen3 missed solver answer for {text!r}: {ans!r}")
    ellipse_q = '已知椭圆 x^2/25+y^2/9=1，求离心率'
    hit = core.call(core.search, 'math', ellipse_q)
    hits = hit.get('hits') or []
    if not hit.get('ok') or not hits or hits[0].get('bm25', 0) > -4.5:
        raise RuntimeError(f"Expected strong ellipse hit, got {hit!r}")
    user_turn = f"题目：{ellipse_q}\n参考知识（仅作提示，无关请忽略，只解原题）：{hit['answer'][:120]}"
    ans = quick_math(e, user_turn, limit=384)
    print("rag_ellipse", repr(ans))
    if '0.8' not in ans and '4/5' not in ans and r'\frac{4}{5}' not in ans:
        raise RuntimeError(f"Qwen3 missed ellipse answer: {ans!r}")


def trial(e, mode):
    prompt = ("<|im_start|>system\n请用中文简答，先给结论。条件不足请说明。<|im_end|>\n"
              "<|im_start|>user\n1+1等于几？只回答数字。<|im_end|>\n<|im_start|>assistant\n")
    quick = mode == 'quick'
    if quick:
        prompt += "<think>\n\n</think>\n\n"
    limit = 96 if quick else 320
    if not e.start(e.ctx, prompt.encode(), limit, 0 if quick else 1, False, None, 0):
        raise RuntimeError(e.error().decode())
    for i in range(512):
        before = e.stats(e.ctx)
        if before.thinking and e.answer(e.ctx):
            raise RuntimeError("Intermediate tokens leaked into visible answer")
        code = e.step(e.ctx, 2, mode == 'skip' and before.generated >= 2)
        if code < 0:
            raise RuntimeError(e.error().decode())
        if code:
            break
    stats = e.stats(e.ctx)
    answer = e.answer(e.ctx).decode().strip()
    print(mode, "generated", stats.generated, "forced_end", stats.forced_end,
          "loop_detected", stats.loop_detected, "status", code, "answer", repr(answer))
    if (code != 1 or stats.thinking or stats.loop_detected or not answer or '<think>' in answer or '</think>' in answer
            or stats.generated > limit or (mode == 'skip' and not stats.forced_end)):
        raise RuntimeError("Qwen3 answer did not end cleanly in " + mode)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--engine', type=Path, required=True)
    parser.add_argument('--model', type=Path, required=True)
    parser.add_argument('--core', type=Path)
    parser.add_argument('--index', type=Path)
    args = parser.parse_args()
    args.ctx, args.threads, args.kv = 1024, 2, 0
    engine = Engine(args, 'qwen3')
    try:
        for mode in ('quick', 'deep', 'skip'):
            trial(engine, mode)
        if args.core and args.index:
            check_rag_gating(engine, args.core, args.index)
    finally:
        engine.close(engine.ctx)

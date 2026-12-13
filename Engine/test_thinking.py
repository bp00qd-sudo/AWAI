"""Check real Qwen3 quick answers, bounded thinking and early exit on the host."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'benchmarks'))
from host import Engine  # noqa: E402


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
    args = parser.parse_args()
    args.ctx, args.threads, args.kv = 1024, 2, 0
    engine = Engine(args, 'qwen3')
    try:
        for mode in ('quick', 'deep', 'skip'):
            trial(engine, mode)
    finally:
        engine.close(engine.ctx)

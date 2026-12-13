"""Offline integration checks against the host build and the pinned MNN GGUF."""
import argparse
import ctypes as c
from pathlib import Path
import re
import struct
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "benchmarks"))
from host import B, I, P, S, Engine, bind  # noqa: E402


def check(ok, problem):
    if not ok:
        raise RuntimeError(problem)


def rank_one_fixture():
    """Synthetic MNN Q projection delta to test binding. No training data."""
    def string(value):
        return struct.pack("<Q", len(value)) + value.encode()
    data = b"GGUF" + struct.pack("<IQQ", 3, 2, 4)
    for key, val in (("general.architecture", "qwen3"), ("general.type", "adapter"), ("adapter.type", "lora")):
        data += string(key) + struct.pack("<I", 8) + string(val)
    data += string("adapter.lora.alpha") + struct.pack("<If", 6, 1.0)
    for side, x, y, off in (("a", 896, 1, 0), ("b", 1, 896, 896 * 4)):
        data += string("blk.0.attn_q.weight.lora_" + side) + struct.pack("<IQQIQ", 2, x, y, 0, off)
    return data + bytes(-len(data) % 32) + struct.pack("<f", 0.001) * (896 * 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    args = parser.parse_args()
    args.ctx, args.kv, args.threads = 512, 0, 2
    engine = Engine(args, "mnn")
    ctx = engine.ctx
    output = bind(engine.lib, "awai_output", c.POINTER(I), P)
    save = bind(engine.lib, "awai_save", B, P, S)
    restore = bind(engine.lib, "awai_restore", B, P, S)
    grammar = bind(engine.lib, "awai_tool_grammar", B, P, S)
    attach = bind(engine.lib, "awai_set_lora", B, P, I, c.c_float)
    active = bind(engine.lib, "awai_has_lora", B, P)

    def begin(text, warm=False, resume=()):
        prompt = ("<|im_start|>system\n请按要求简短回答。<|im_end|>\n"
                  "<|im_start|>user\n" + text + "<|im_end|>\n<|im_start|>assistant\n")
        tokens = (I * len(resume))(*resume)
        check(engine.start(ctx, prompt.encode(), 64, 0, warm, tokens, len(tokens)), engine.error())

    def ids():
        count = engine.stats(ctx).generated
        return list(output(ctx)[:count]) if count else []

    def run(target=64):
        for _ in range(100):
            state = engine.step(ctx, 2, False)
            check(state >= 0, engine.error())
            if state or engine.stats(ctx).generated >= target:
                return state
        raise RuntimeError("Stalled decoder")

    try:
        question = "请按从小到大的顺序列出从 1 到 20 的全部整数，每个数字用逗号分隔。"
        begin(question)
        check(run(2) == 0, "Cannot interrupt before end of output")
        before = ids()
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "snapshot.bin").encode()
            check(save(ctx, path), "Sequence snapshot not written")
            run(12)
            baseline = ids()
            check(len(baseline) > len(before), "No continuation for the reference")
            begin(question, resume=before)
            check(restore(ctx, path), "Sequence snapshot not restored")
            check(engine.stats(ctx).processed == engine.stats(ctx).input_count + len(before) - 1,
                  "Unexpected position of the pending token")
            run(12)
            check(ids() == baseline, "Greedy continuation after binary reload diverged")
            begin(question, resume=before)
            run(12)
            check(ids()[:len(before)] == before, "Token journal changed prior output")
            print("Greedy snapshot and token journal checks passed. Replay equality:", ids() == baseline)
        begin("请给出一个成语。", warm=True)
        check(engine.stats(ctx).cached > 0, "Expected a reusable prefix on MNN")
        check(not grammar(ctx, b"general"), "Grammar leaked into general mode")
        print("Shared prefix tokens:", engine.stats(ctx).cached)
        calls = {
            "math": ("calc:x^2-5x+6=0", r"calc:[0-9x.+*/=()^-]+"),
            "physics": ("force:m=2,a=3,F=?", r"(force|current|energy):[a-zA-Z0-9.,=?-]+"),
            "chemistry": ("mass:CaCO3", r"(mass|balance):[A-Za-z0-9+=()]+"),
            "biology": ("cross:Aa*Aa", r"cross:[A-Za-z]{2}\*[A-Za-z]{2}"),
        }
        for subject, (example, pattern) in calls.items():
            begin("准确复制这一行，不要解释或添加标点。\n" + example)
            check(grammar(ctx, subject.encode()), engine.error())
            state = run()
            response = engine.answer(ctx).decode()
            check(state == 1, f"{subject} did not finish its grammar-constrained reply")
            check(response == "none" or re.fullmatch(pattern, response), f"{subject} invalid reply {response!r}")
            print("Grammar", subject, response)
        begin("一小时有多少分钟？")
        run()
        check(bool(engine.answer(ctx)), "No free-form reply after using a grammar")
        print("Free-form generation restored")
        check(not active(ctx), "Unexpected adapter on the baseline")
        with tempfile.TemporaryDirectory() as folder:
            fixture = Path(folder) / "rank1.gguf"
            fixture.write_bytes(rank_one_fixture())
            with fixture.open("rb") as f:
                f.seek(0, 2)  # same descriptor position as a completed SHA-256 pass
                check(attach(ctx, f.fileno(), 0.75), engine.error())
            check(active(ctx), "LoRA not attached")
            begin(question, warm=True)
            check(engine.stats(ctx).cached == 0, "Previous cache used after adapter load")
            run(3)
            check(bool(ids()), "LoRA generation failed")
            check(attach(ctx, -1, 0) and not active(ctx), "LoRA not detached")
            begin(question, warm=True)
            check(engine.stats(ctx).cached == 0, "Adapted cache used by the base model")
            run(12)
            check(ids() == baseline, "Base model changed after detach")
            with fixture.open("rb") as f:
                check(not attach(ctx, f.fileno(), 0), "Zero LoRA scale accepted")
            check(not active(ctx), "Failed activation left an adapter attached")
            print("Synthetic LoRA loaded, generated, detached and restored baseline tokens")
    finally:
        engine.close(ctx)


if __name__ == "__main__":
    main()

"""Host bindings for the same two C interfaces used in the watch application."""
import ctypes as c
import json
from pathlib import Path
import time

I, S, P, B = c.c_int32, c.c_char_p, c.c_void_p, c.c_bool


class Metrics(c.Structure):
    _fields_ = [(k, I) for k in ("input_count", "generated", "cached", "processed", "threads")]
    _fields_ += [("available_min", c.c_uint64), ("prefill_ms", c.c_double), ("eval_ms", c.c_double),
                 ("thinking", B), ("forced_end", B), ("loop_detected", B)]


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


class Core:
    def __init__(self, path):
        self.lib = c.CDLL(str(Path(path).resolve()))
        self.free = bind(self.lib, "awai_free", None, P)
        self.solve = bind(self.lib, "awai_solve", P, S, S)
        self.search = bind(self.lib, "awai_search", P, S, S)

    def open_index(self, path):
        value = bind(self.lib, "awai_open_knowledge", P, S)(str(path.resolve()).encode())
        if not value:
            raise RuntimeError("Could not open knowledge index")
        try:
            info = json.loads(c.string_at(value))
            if not info.get("ok"):
                raise ValueError("Invalid knowledge index")
            return info
        finally:
            self.free(value)

    def call(self, fn, subject, question):
        value = fn(subject.encode(), question.encode())
        if not value:
            raise RuntimeError("SharedCore allocation failure")
        try:
            return json.loads(c.string_at(value))
        finally:
            self.free(value)


class Engine:
    def __init__(self, args, family):
        self.opts, self.family = args, family
        self.lib = lib = c.CDLL(str(Path(args.engine).resolve()))
        self.error = bind(lib, "awai_error", S)
        self.close = bind(lib, "awai_close", None, P)
        self.start = bind(lib, "awai_start", B, P, S, I, I, B, P, I)
        self.step = bind(lib, "awai_step", I, P, I, B)
        self.stats = bind(lib, "awai_stats", Metrics, P)
        self.answer = bind(lib, "awai_answer", S, P)
        self.set_lora = bind(lib, "awai_set_lora", B, P, I, c.c_float)
        self.has_lora = bind(lib, "awai_has_lora", B, P)
        self.ctx = bind(lib, "awai_open", P, S, I, I, I)(
            str(args.model.resolve()).encode(), args.ctx, args.kv, args.threads)
        if not self.ctx:
            raise RuntimeError(self.error().decode(errors="replace"))
        lora = getattr(args, "lora", None)
        if lora:
            scale = float(getattr(args, "lora_scale", 1.0))
            with Path(lora).open("rb") as f:
                if not self.set_lora(self.ctx, f.fileno(), scale) or not self.has_lora(self.ctx):
                    msg = self.error().decode(errors="replace")
                    self.close(self.ctx)
                    raise RuntimeError(msg or "LoRA attach failed")

    def generate(self, instruction, text):
        args = self.opts
        prompt = (f"<|im_start|>system\n{instruction}<|im_end|>\n"
                  f"<|im_start|>user\n{text}<|im_end|>\n<|im_start|>assistant\n")
        sampling = {"qwen3": 1, "qwen35": 2}.get(self.family, 0)
        if sampling and not args.deep:
            prompt += "<think>\n\n</think>\n\n"
            sampling = 0
        elif sampling == 2:
            prompt += "<think>\n"
        deadline = time.monotonic() + args.seconds
        if not self.start(self.ctx, prompt.encode(), args.tokens, sampling, False, None, 0):
            raise RuntimeError(self.error().decode(errors="replace"))
        while True:
            state = self.step(self.ctx, args.threads, False)
            if state < 0:
                raise RuntimeError(self.error().decode(errors="replace"))
            timed_out = time.monotonic() >= deadline
            if state or timed_out:
                break
        stats = self.stats(self.ctx)
        metrics = {k: getattr(stats, k) for k, _ in stats._fields_ if k != "available_min"}
        answer = self.answer(self.ctx).decode(errors="replace").strip()
        complete = state == 1 and not stats.thinking and answer
        status = "timeout" if timed_out else ("loop_stopped" if state == 3 else ("complete" if complete else "incomplete"))
        return dict(status=status, answer=answer, metrics=metrics, tool="engine")

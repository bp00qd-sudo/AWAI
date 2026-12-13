"""Colab preflight and an explicit 50-update LoRA experiment on Qwen2.5."""
import argparse
from hashlib import sha256
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
import random
import re
import subprocess
import sys

from data_pipeline import SEED, check_splits, dumps, load, system

BASE = "Qwen/Qwen2.5-0.5B-Instruct"
STEPS = 50


def checked_bundle(root):
    manifest = json.loads((root / "checks.json").read_text(encoding="utf8"))
    parts = {}
    for name in ("train", "dev"):
        path = root / f"{name}.jsonl"
        if sha256(path.read_bytes()).hexdigest() != manifest["sha256"][name]:
            raise ValueError(f"{name} 的文件摘要已改变")
        parts[name] = load(path, answers=True)
    check_splits(parts)
    return parts, manifest


def inspect_env():
    info = {"python": sys.version}
    for name in ("torch", "transformers", "peft", "accelerate", "safetensors", "huggingface-hub"):
        try:
            info[name] = version(name)
        except PackageNotFoundError:
            info[name] = None
    print(dumps(info))
    if not all(info.values()):
        raise SystemExit("请只补装缺少的依赖，再重新运行 --check")
    from packaging.version import Version
    if Version(info["transformers"]) < Version("5.24"):
        raise SystemExit("本实验选用 transformers >= 5.24，请先检查已有 torch，再补装兼容版本")
    import torch
    from transformers import AutoTokenizer, AutoModelForCausalLM
    from peft import LoraConfig, get_peft_model
    if not torch.cuda.is_available():
        raise SystemExit("未检测到 CUDA，未下载权重或开始训练")
    info.update(gpu=torch.cuda.get_device_name(), cuda=torch.version.cuda,
                bf16=torch.cuda.is_bf16_supported())
    print(dumps(info))
    return info


def encoded(row, tokenizer, limit):
    message = [{"role": "system", "content": system(row["subject"])},
               {"role": "user", "content": row["question"]}]
    prompt = tokenizer.apply_chat_template(message, tokenize=False, add_generation_prompt=True)
    prefix = tokenizer.encode(prompt, add_special_tokens=False)
    answer = tokenizer.encode(row["answer"], add_special_tokens=False) + [tokenizer.eos_token_id]
    if len(prefix) + len(answer) > limit:
        raise ValueError(f"{row['id']} 超长，请先修订和复核，避免截断答案")
    return prefix + answer, [-100] * len(prefix) + answer


def run(root, target, revision, limit):
    parts, manifest = checked_bundle(root)
    if not re.fullmatch(r"[0-9a-f]{40}", revision) or not 128 <= limit <= 2048:
        raise ValueError("需要完整的基座提交 SHA 和 128 至 2048 的序列上限")
    env = inspect_env()
    target.mkdir(parents=True, exist_ok=False)
    # Record package versions, avoiding private direct-install URLs in the freeze.
    frozen = subprocess.check_output([sys.executable, "-m", "pip", "list", "--format=freeze"],
                                     text=True)
    (target / "environment.txt").write_text(frozen, encoding="utf8")
    config = dict(base=BASE, revision=revision, seed=SEED, steps=STEPS, rank=8, alpha=16,
                  lr=1e-4, length=limit, data=manifest, runtime=env)
    (target / "run.json").write_text(dumps(config), encoding="utf8")
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, set_seed
    from peft import LoraConfig, get_peft_model
    set_seed(SEED)
    tokenizer = AutoTokenizer.from_pretrained(BASE, revision=revision, trust_remote_code=False)
    batches = {name: [encoded(row, tokenizer, limit) for row in rows] for name, rows in parts.items()}
    rng = random.Random(SEED)
    rng.shuffle(batches["train"])
    rng.shuffle(batches["dev"])
    validation = batches["dev"][:32]
    dtype = torch.bfloat16 if env["bf16"] else torch.float16
    base = AutoModelForCausalLM.from_pretrained(BASE, revision=revision, trust_remote_code=False,
                                               use_safetensors=True, dtype=dtype).to("cuda")
    base.config.use_cache = False
    model = get_peft_model(base, LoraConfig(r=8, lora_alpha=16, lora_dropout=.05, bias="none",
                           target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
    trainable = [p for p in model.parameters() if p.requires_grad]
    if not trainable or any(p.dtype != torch.float32 for p in trainable):
        raise RuntimeError("未找到预期的 FP32 LoRA 可训练参数")
    optimizer = torch.optim.AdamW(trainable, lr=config["lr"])
    scaler = torch.amp.GradScaler("cuda", enabled=not env["bf16"])

    def loss(pair):
        ids, labels = [torch.tensor([v], device="cuda") for v in pair]
        with torch.autocast("cuda", dtype=dtype):
            value = model(input_ids=ids, labels=labels).loss
        if not torch.isfinite(value).item():
            raise RuntimeError("loss 非有限，立即停止")
        return value

    @torch.no_grad()
    def evaluate():
        model.eval()
        return sum(loss(pair).item() for pair in validation) / len(validation)

    before = evaluate()
    model.train()
    with (target / "loss.jsonl").open("x", encoding="utf8") as f:
        for index in range(STEPS):
            optimizer.zero_grad(set_to_none=True)
            value = loss(batches["train"][index % len(batches["train"])])
            scaler.scale(value).backward()
            scaler.unscale_(optimizer)
            norm = torch.nn.utils.clip_grad_norm_(trainable, 1., error_if_nonfinite=True)
            scaler.step(optimizer)
            scaler.update()
            print(dumps(dict(step=index + 1, loss=value.item(), gradient_norm=norm.item())),
                  file=f, flush=True)
    after = evaluate()
    model.save_pretrained(target / "adapter", safe_serialization=True)
    result = dict(before_loss=before, after_loss=after, dev_examples=len(validation),
                  peak_cuda_bytes=torch.cuda.max_memory_allocated(), steps=STEPS)
    (target / "result.json").write_text(dumps(result), encoding="utf8")
    print(dumps(result))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--train", action="store_true")
    p.add_argument("--bundle", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--revision")
    p.add_argument("--length", type=int, default=2048)
    a = p.parse_args()
    if a.check:
        inspect_env()
    elif a.bundle and a.out and a.revision:
        run(a.bundle, a.out, a.revision, a.length)
    else:
        p.error("--train 需指定 --bundle、--out 和 --revision")


if __name__ == "__main__":
    main()

"""Colab preflight (v7.2 Transformers 5.24+) and explicit 50-update LoRA experiment."""
import argparse
from hashlib import sha256
from importlib.metadata import version, PackageNotFoundError
import json
from pathlib import Path
import random
import re
import subprocess
import sys

try:
    from data_pipeline import SEED, check_splits, dumps, load, system
except ImportError:
    from training.data_pipeline import SEED, check_splits, dumps, load, system

BASE = "Qwen/Qwen2.5-0.5B-Instruct"
MODELS = {
    "qwen25": "Qwen/Qwen2.5-0.5B-Instruct",
    "qwen25-1.5b": "Qwen/Qwen2.5-1.5B-Instruct",
    "qwen3": "Qwen/Qwen3-0.6B",
    "qwen3-1.7b": "Qwen/Qwen3-1.7B",
    "qwen35": "Qwen/Qwen3.5-0.8B",
    "mnn": "taobao-mnn/MNN-Pocket-0.3B",
}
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


def pip_check():
    proc = subprocess.run([sys.executable, "-m", "pip", "check"],
                          capture_output=True, text=True)
    return {"returncode": proc.returncode, "output": (proc.stdout + proc.stderr).strip()}


def git_revision():
    proc = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else "unknown"


def inspect_env(verify_repo=None, revision=None):
    info = {"python": sys.version, "repo_commit": git_revision()}
    required = ("torch", "transformers", "tokenizers", "peft", "accelerate",
                "protobuf", "safetensors", "huggingface-hub")
    for name in required:
        try:
            info[name] = version(name)
        except PackageNotFoundError:
            info[name] = None
    info["pip_check"] = pip_check()
    print(dumps(info))
    if not all(info[k] for k in required):
        raise SystemExit("请仅在隔离环境或按需补装缺少的依赖（不强制降级预装 Transformers），再重新运行 --check")
    from packaging.version import Version
    if Version(info["transformers"]) < Version("5.24"):
        raise SystemExit("本实验选用 Colab 预装或兼容的 transformers >= 5.24，请先检查已有 torch，再补装兼容版本")
    import torch
    from transformers import AutoConfig, AutoTokenizer, AutoModelForCausalLM
    from peft import LoraConfig, PeftModel, get_peft_model  # noqa: F401
    if not torch.cuda.is_available():
        raise SystemExit("未检测到 CUDA，未下载权重或开始训练")
    info.update(gpu=torch.cuda.get_device_name(), cuda=torch.version.cuda,
                bf16=torch.cuda.is_bf16_supported())
    if verify_repo:
        kw = dict(trust_remote_code=False)
        if revision:
            kw["revision"] = revision
        cfg = AutoConfig.from_pretrained(verify_repo, **kw)
        tok = AutoTokenizer.from_pretrained(verify_repo, **kw)
        sample = tok.apply_chat_template(
            [{"role": "system", "content": system("math")},
             {"role": "user", "content": "1+1=?"}],
            tokenize=False, add_generation_prompt=True)
        if not isinstance(sample, str) or not sample.strip():
            raise RuntimeError("聊天模板校验失败")
        info["verified_model"] = dict(repo=verify_repo, model_type=getattr(cfg, "model_type", None),
                                      vocab_size=getattr(cfg, "vocab_size", None),
                                      template_chars=len(sample))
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


def load_text_model(source, **kwargs):
    """Load CausalLM or extract text backbone if checkpoint uses Qwen3_5ForConditionalGeneration."""
    from transformers import AutoConfig, AutoModelForCausalLM

    cfg = AutoConfig.from_pretrained(source, trust_remote_code=False,
                                     **({k: kwargs[k] for k in ("revision", "local_files_only") if k in kwargs}))
    arches = getattr(cfg, "architectures", None) or []
    try:
        return AutoModelForCausalLM.from_pretrained(source, trust_remote_code=False, **kwargs)
    except (ValueError, KeyError, OSError):
        if "Qwen3_5ForConditionalGeneration" in arches or getattr(cfg, "model_type", "") == "qwen3_5":
            from transformers import Qwen3_5ForConditionalGeneration

            model = Qwen3_5ForConditionalGeneration.from_pretrained(
                source, trust_remote_code=False, **kwargs
            )
            return getattr(model, "language_model", model)
        raise


def run(root, target, revision, limit, model_key="qwen25", base_dir=None):
    repo = MODELS[model_key]
    parts, manifest = checked_bundle(root)
    if not base_dir and not re.fullmatch(r"[0-9a-f]{40}", revision or ""):
        raise ValueError("需要完整的基座提交 SHA 或本地 --base-dir")
    if not 128 <= limit <= 2048:
        raise ValueError("序列上限必须在 128 至 2048 之间")
    source = str(Path(base_dir).resolve()) if base_dir else repo
    env = inspect_env(verify_repo=source, revision=revision if not base_dir else None)
    target.mkdir(parents=True, exist_ok=False)
    # Record package versions, avoiding private direct-install URLs in the freeze.
    frozen = subprocess.check_output([sys.executable, "-m", "pip", "list", "--format=freeze"],
                                     text=True)
    (target / "environment.txt").write_text(frozen, encoding="utf8")
    config = dict(base=repo, base_dir=str(base_dir) if base_dir else None, family=model_key,
                  revision=revision or "local", seed=SEED, steps=STEPS,
                  rank=8, alpha=16, lr=1e-4, length=limit, data=manifest, runtime=env)
    (target / "run.json").write_text(dumps(config), encoding="utf8")
    import torch
    from transformers import AutoTokenizer, set_seed
    from peft import LoraConfig, PeftModel, get_peft_model
    set_seed(SEED)
    load_kw = dict(local_files_only=True) if base_dir else dict(revision=revision)
    tokenizer = AutoTokenizer.from_pretrained(source, trust_remote_code=False, **load_kw)
    batches = {name: [encoded(row, tokenizer, limit) for row in rows] for name, rows in parts.items()}
    rng = random.Random(SEED)
    rng.shuffle(batches["train"])
    rng.shuffle(batches["dev"])
    validation = batches["dev"][:32]
    dtype = torch.bfloat16 if env["bf16"] else torch.float16
    base = load_text_model(source, use_safetensors=True, dtype=dtype, **load_kw).to("cuda")
    base.config.use_cache = False
    model = get_peft_model(base, LoraConfig(r=8, lora_alpha=16, lora_dropout=.05, bias="none",
                           target_modules=["q_proj", "v_proj"], task_type="CAUSAL_LM"))
    trainable = [p for p in model.parameters() if p.requires_grad]
    if not trainable or any(p.dtype != torch.float32 for p in trainable):
        raise RuntimeError("未找到预期的 FP32 LoRA 可训练参数")
    optimizer = torch.optim.AdamW(trainable, lr=config["lr"])
    scaler = torch.amp.GradScaler("cuda", enabled=not env["bf16"])

    def loss(pair, net=None):
        active = net or model
        ids, labels = [torch.tensor([v], device="cuda") for v in pair]
        with torch.autocast("cuda", dtype=dtype):
            value = active(input_ids=ids, labels=labels).loss
        if not torch.isfinite(value).item():
            raise RuntimeError("loss 非有限，立即停止")
        return value

    @torch.no_grad()
    def evaluate(net=None):
        active = net or model
        active.eval()
        return sum(loss(pair, active).item() for pair in validation) / len(validation)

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
    adapter_dir = target / "adapter"
    model.save_pretrained(adapter_dir, safe_serialization=True)
    # Smoke-test reloading the saved LoRA adapter (v7.2 section 6.1 step 4).
    del model
    reloaded_base = load_text_model(source, use_safetensors=True, dtype=dtype, **load_kw).to("cuda")
    reloaded = PeftModel.from_pretrained(reloaded_base, str(adapter_dir), local_files_only=True)
    reload_loss = evaluate(reloaded)
    if abs(reload_loss - after) > 1e-2:
        raise RuntimeError(f"LoRA 重新加载验证损失不一致: {reload_loss} vs {after}")
    result = dict(before_loss=before, after_loss=after, reload_loss=reload_loss,
                  reload_verified=True, dev_examples=len(validation),
                  peak_cuda_bytes=torch.cuda.max_memory_allocated(), steps=STEPS,
                  pip_check_after=pip_check())
    (target / "result.json").write_text(dumps(result), encoding="utf8")
    print(dumps(result))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--train", action="store_true")
    p.add_argument("--model", choices=list(MODELS), default="qwen25")
    p.add_argument("--base-dir", type=Path, help="optional local pruned HF directory")
    p.add_argument("--verify-model", action="store_true",
                   help="with --check, verify config, tokenizer and chat template for --model")
    p.add_argument("--bundle", type=Path)
    p.add_argument("--out", type=Path)
    p.add_argument("--revision")
    p.add_argument("--length", type=int, default=2048)
    a = p.parse_args()
    if a.check:
        target_repo = str(a.base_dir) if a.base_dir else (MODELS[a.model] if a.verify_model else None)
        inspect_env(verify_repo=target_repo, revision=a.revision)
    elif a.bundle and a.out and (a.revision or a.base_dir):
        run(a.bundle, a.out, a.revision, a.length, model_key=a.model, base_dir=a.base_dir)
    else:
        p.error("--train 需指定 --bundle、--out 以及 --revision 或 --base-dir")


if __name__ == "__main__":
    main()

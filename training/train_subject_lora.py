"""Subject-specialized LoRA/QLoRA training for AWAI with safe GGUF target layers."""
import argparse
import json
from pathlib import Path
import random
import re

try:
    from data_pipeline import SEED, dumps
    from smoke import MODELS, checked_bundle, encoded, git_revision, load_text_model, pip_check
except ImportError:
    from training.data_pipeline import SEED, dumps
    from training.smoke import MODELS, checked_bundle, encoded, git_revision, load_text_model, pip_check

TRAIN_SUBJECTS = ("math", "physics", "chemistry", "biology")
SUBJECT_CHOICES = (*TRAIN_SUBJECTS, "general", "all")

_SAFE_ATTN = ("q_proj", "v_proj")
_SAFE_ALL = ("q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj")
_FORBIDDEN_QWEN35 = ("in_proj_qkv", "in_proj_z", "in_proj_a", "in_proj_b", "in_proj_", "conv1d")


def safe_target_modules(family, attn_only=False):
    """Return LoRA target modules compatible with llama.cpp dynamic GGUF LoRA export."""
    if family not in MODELS:
        raise ValueError(f"不支持的模型系列: {family}")
    # Qwen3.5 linear-attention fused projections (in_proj_*) are merged by llama.cpp
    # during HF->GGUF conversion; target only unmerged full-attention + MLP projections.
    return list(_SAFE_ATTN if attn_only else _SAFE_ALL)


def validate_lora_parameter_names(names, family):
    """Reject Qwen3.5 fused linear-attention LoRA layers before training starts."""
    if family != "qwen35":
        return
    for name in names:
        if "lora_" in name and any(bad in name for bad in _FORBIDDEN_QWEN35):
            raise ValueError(f"检测到不兼容 llama.cpp 动态 LoRA 的融合层参数: {name}")


def filter_subject_rows(rows, subject, include_tool=False):
    """Filter rows by subject, optionally including tool rows assigned to that subject."""
    selected = []
    for row in rows:
        sub = row.get("subject")
        if sub == subject:
            selected.append(row)
        elif include_tool and sub == "tool":
            tool_sub = row.get("tool_subject") or "math"
            if tool_sub == subject:
                selected.append(row)
    return selected


def resolve_subjects(subject):
    return list(TRAIN_SUBJECTS) if subject == "all" else [subject]


def plan(args):
    subjects = resolve_subjects(args.subject)
    family = args.model
    return {
        "mode": "train" if args.train else "preview",
        "family": family,
        "base": str(args.base_dir) if args.base_dir else MODELS[family],
        "base_dir": str(args.base_dir) if args.base_dir else None,
        "revision": args.revision or ("local" if args.base_dir else None),
        "bundle": str(args.bundle),
        "subjects": subjects,
        "out": str(args.out),
        "epochs": args.epochs,
        "steps": args.steps,
        "length": args.length,
        "rank": args.rank,
        "alpha": args.alpha,
        "lr": args.lr,
        "qlora": bool(args.qlora),
        "attn_only": bool(args.attn_only),
        "include_tool": bool(args.include_tool),
        "target_modules": safe_target_modules(family, attn_only=args.attn_only),
    }


def _train_one(subject, parts, manifest, args, cfg):
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model
    from transformers import AutoTokenizer, set_seed

    set_seed(SEED)
    family = args.model
    source = str(Path(args.base_dir).resolve()) if args.base_dir else MODELS[family]
    load_kw = dict(local_files_only=True) if args.base_dir else dict(revision=args.revision)
    if not args.base_dir and not re.fullmatch(r"[0-9a-f]{40}", args.revision or ""):
        raise ValueError("需要完整的基座提交 SHA 或本地 --base-dir")
    if not 128 <= args.length <= 2048:
        raise ValueError("序列上限必须在 128 至 2048 之间")
    if not torch.cuda.is_available():
        raise SystemExit("未检测到 CUDA，停止训练")

    train_rows = filter_subject_rows(parts["train"], subject, include_tool=args.include_tool)
    dev_rows = filter_subject_rows(parts["dev"], subject, include_tool=args.include_tool)
    if not train_rows or not dev_rows:
        raise ValueError(f"科目 {subject} 缺少训练或开发集样本 (train={len(train_rows)}, dev={len(dev_rows)})")

    target_dir = (Path(args.out) / subject) if args.subject == "all" else Path(args.out)
    target_dir.mkdir(parents=True, exist_ok=False)

    tokenizer = AutoTokenizer.from_pretrained(source, trust_remote_code=False, **load_kw)
    train_batches = [encoded(r, tokenizer, args.length) for r in train_rows]
    dev_batches = [encoded(r, tokenizer, args.length) for r in dev_rows]
    rng = random.Random(SEED)
    rng.shuffle(train_batches)
    validation = dev_batches[:64]

    bf16 = torch.cuda.is_bf16_supported()
    dtype = torch.bfloat16 if bf16 else torch.float16
    extra_kw = {}
    if args.qlora:
        from transformers import BitsAndBytesConfig

        extra_kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=dtype,
            bnb_4bit_use_double_quant=True,
        )
        extra_kw["device_map"] = "auto"

    base = load_text_model(source, use_safetensors=True, dtype=dtype, **load_kw, **extra_kw)
    if not args.qlora:
        base = base.to("cuda")
    base.config.use_cache = False

    targets = safe_target_modules(family, attn_only=args.attn_only)
    if args.qlora:
        from peft import prepare_model_for_kbit_training

        base = prepare_model_for_kbit_training(base)

    model = get_peft_model(
        base,
        LoraConfig(
            r=args.rank,
            lora_alpha=args.alpha,
            lora_dropout=0.05,
            bias="none",
            target_modules=targets,
            task_type="CAUSAL_LM",
        ),
    )
    validate_lora_parameter_names((n for n, _ in model.named_parameters()), family)

    trainable = [p for p in model.parameters() if p.requires_grad]
    if not trainable:
        raise RuntimeError("未找到可训练的 LoRA 参数")

    run_meta = {
        **cfg,
        "subject": subject,
        "repo_commit": git_revision(),
        "train_examples": len(train_batches),
        "dev_examples": len(validation),
        "target_modules": targets,
        "data": manifest,
    }
    (target_dir / "run.json").write_text(dumps(run_meta), encoding="utf8")

    optimizer = torch.optim.AdamW(trainable, lr=args.lr)
    scaler = torch.amp.GradScaler("cuda", enabled=not bf16)

    def calc_loss(pair, net=None):
        active = net or model
        ids, labels = [torch.tensor([v], device="cuda") for v in pair]
        with torch.autocast("cuda", dtype=dtype):
            value = active(input_ids=ids, labels=labels).loss
        if not torch.isfinite(value).item():
            raise RuntimeError("loss 非有限，立即停止")
        return value

    @torch.no_grad()
    def eval_loss(net=None):
        active = net or model
        active.eval()
        return sum(calc_loss(pair, active).item() for pair in validation) / len(validation)

    before = eval_loss()
    total_steps = args.steps if args.steps else len(train_batches) * args.epochs
    model.train()
    with (target_dir / "loss.jsonl").open("x", encoding="utf8") as f:
        for step in range(total_steps):
            optimizer.zero_grad(set_to_none=True)
            value = calc_loss(train_batches[step % len(train_batches)])
            scaler.scale(value).backward()
            scaler.unscale_(optimizer)
            norm = torch.nn.utils.clip_grad_norm_(trainable, 1.0, error_if_nonfinite=True)
            scaler.step(optimizer)
            scaler.update()
            print(dumps(dict(step=step + 1, loss=value.item(), gradient_norm=float(norm))),
                  file=f, flush=True)

    after = eval_loss()
    adapter_dir = target_dir / "adapter"
    model.save_pretrained(adapter_dir, safe_serialization=True)

    reload_loss = None
    if not args.qlora:
        del model
        reloaded_base = load_text_model(source, use_safetensors=True, dtype=dtype, **load_kw).to("cuda")
        reloaded = PeftModel.from_pretrained(reloaded_base, str(adapter_dir), local_files_only=True)
        reload_loss = eval_loss(reloaded)
        if abs(reload_loss - after) > 1e-2:
            raise RuntimeError(f"LoRA 重新加载损失不一致: {reload_loss} vs {after}")

    result = {
        "subject": subject,
        "before_loss": before,
        "after_loss": after,
        "reload_loss": reload_loss,
        "reload_verified": reload_loss is not None,
        "steps": total_steps,
        "peak_cuda_bytes": torch.cuda.max_memory_allocated(),
        "pip_check_after": pip_check(),
    }
    (target_dir / "result.json").write_text(dumps(result), encoding="utf8")
    return result


def execute(args):
    parts, manifest = checked_bundle(args.bundle)
    cfg = plan(args)
    results = []
    for subj in resolve_subjects(args.subject):
        results.append(_train_one(subj, parts, manifest, args, cfg))
    return results


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", choices=list(MODELS), default="qwen35")
    p.add_argument("--base-dir", type=Path, help="local HF or pruned HF directory")
    p.add_argument("--revision", help="HF commit SHA when --base-dir is omitted")
    p.add_argument("--bundle", type=Path, required=True, help="prepared train/dev JSONL bundle")
    p.add_argument("--subject", choices=SUBJECT_CHOICES, default="all")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--epochs", type=int, default=1)
    p.add_argument("--steps", type=int, default=0, help="optional max optimizer steps per subject (0=full epoch)")
    p.add_argument("--length", type=int, default=2048)
    p.add_argument("--rank", type=int, default=8)
    p.add_argument("--alpha", type=int, default=16)
    p.add_argument("--lr", type=float, default=1e-4)
    p.add_argument("--qlora", action="store_true")
    p.add_argument("--attn-only", action="store_true")
    p.add_argument("--include-tool", action="store_true")
    p.add_argument("--train", action="store_true", help="execute training instead of printing preview JSON")
    return p.parse_args(argv)


def main(argv=None):
    args = parse(argv)
    output = execute(args) if args.train else plan(args)
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

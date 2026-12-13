"""Preview or run a local AWAI GGUF export. No model or source downloads."""
import argparse
from hashlib import file_digest
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys

try:
    from smoke import BASE, SEED, checked_bundle
    from prune_vocab import canonical_sha
except ImportError:
    from training.smoke import BASE, SEED, checked_bundle
    from training.prune_vocab import canonical_sha

PIN = "bbad387cf9a58ed19722e3a14ea7bdf35331f067"
Q35_REV = "6ab461498e2023f6e3c1baea90a8f0fe38ab64d0"
Q35_SHA = "cedf89af31c9041b601fa58303285bc46d99c51baee1b13f5e919626ca526ee5"
Q35_BYTES = 1_516_744_736
QUANTS = ("Q4_K_M", "Q3_K_M", "Q3_K_S", "IQ3_M", "IQ3_XS", "Q2_K")
ARCH_MAP = {
    "mnn": "qwen3",
    "qwen25": "qwen2",
    "qwen25-1.5b": "qwen2",
    "qwen3": "qwen3",
    "qwen3-1.7b": "qwen3",
    "qwen35": "qwen35",
}


def sha(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def validate_run(run):
    config = read(run / "run.json")
    result = read(run / "result.json")
    adapter = run / "adapter"
    params = read(adapter / "adapter_config.json")
    if (config["base"] != BASE or not re.fullmatch("[0-9a-f]{40}", config["revision"])
            or params["base_model_name_or_path"] != BASE or params["peft_type"] != "LORA"
            or params.get("revision") not in (None, config["revision"])
            or params["r"] != config["rank"] or params["lora_alpha"] != config["alpha"]
            or set(params["target_modules"]) != {"q_proj", "v_proj"}
            or result["steps"] != config["steps"] or result["steps"] < 1):
        raise ValueError("LoRA 与基座或已完成训练记录不一致")
    weights = adapter / "adapter_model.safetensors"
    if weights.stat().st_size <= 8:
        raise ValueError("缺少适配器权重")
    return {"base": BASE, "revision": config["revision"], "adapter_sha256": sha(weights)}


def validate_q35(path):
    if path.stat().st_size != Q35_BYTES or sha(path) != Q35_SHA:
        raise ValueError("需要锁定版本的 Qwen3.5-0.8B-BF16.gguf，请核对大小及 SHA-256")
    return {"base": "unsloth/Qwen3.5-0.8B-GGUF", "revision": Q35_REV}


def validate_pruned_hf(pruned_dir):
    d = Path(pruned_dir).resolve()
    manifest_path = d / "prune_manifest.json"
    tok_path = d / "tokenizer.json"
    cfg_path = d / "config.json"
    if not manifest_path.exists() or not tok_path.exists() or not cfg_path.exists():
        raise ValueError(f"裁剪目录缺少必需文件: {d}")
    manifest = read(manifest_path)
    if manifest.get("tokenizer_sha256") != sha(tok_path):
        raise ValueError("tokenizer.json 摘要与 prune_manifest.json 不符")
    if manifest.get("config_sha256") != sha(cfg_path):
        raise ValueError("config.json 摘要与 prune_manifest.json 不符")
    tok_json = read(tok_path)
    if canonical_sha(tok_json.get("pre_tokenizer")) != manifest.get("pre_tokenizer_sha256"):
        raise ValueError("pre_tokenizer 已被篡改，拒绝转换 GGUF")
    cfg = read(cfg_path)
    vocab_ids = set(int(v) for v in tok_json["model"]["vocab"].values())
    vocab_ids.update(int(e["id"]) for e in tok_json.get("added_tokens", ()))
    expected_vocab = int(manifest["pruned_vocab_size"])
    cfg_vocab = int(cfg.get("text_config", {}).get("vocab_size", cfg.get("vocab_size", -1)))
    if len(vocab_ids) != expected_vocab or cfg_vocab != expected_vocab:
        raise ValueError(f"裁剪词表大小不一致: vocab={len(vocab_ids)}, cfg={cfg_vocab}, manifest={expected_vocab}")
    return manifest


def convert_pruned_to_bf16_gguf(pruned_dir, llama_dir, out_gguf, manifest):
    resolved = Path(llama_dir).resolve()
    for p in (str(resolved / "gguf-py"), str(resolved)):
        if p not in sys.path:
            sys.path.insert(0, p)
    import convert_hf_to_gguf as chg
    from conversion.base import TextModel

    orig = TextModel.get_vocab_base_pre
    orig_argv = list(sys.argv)
    pre_name = manifest["tokenizer_pre"]
    TextModel.get_vocab_base_pre = lambda self, tokenizer: pre_name
    argv = [
        "convert_hf_to_gguf.py",
        "--outfile",
        str(out_gguf),
        "--outtype",
        "bf16",
    ]
    if manifest.get("family") == "qwen35":
        argv.append("--no-mtp")
    argv.append(str(Path(pruned_dir).resolve()))
    sys.argv = argv
    try:
        chg.main()
    finally:
        sys.argv = orig_argv
        TextModel.get_vocab_base_pre = orig


def merge(run, revision, dest):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    opts = dict(revision=revision, local_files_only=True, trust_remote_code=False)
    base = AutoModelForCausalLM.from_pretrained(BASE, dtype=torch.bfloat16, use_safetensors=True, **opts)
    tokenizer = AutoTokenizer.from_pretrained(BASE, **opts)
    model = PeftModel.from_pretrained(base, str(run / "adapter"), local_files_only=True)
    merged = model.merge_and_unload(safe_merge=True).to(dtype=torch.bfloat16)
    if any("lora_" in n for n, _ in merged.named_parameters()):
        raise ValueError("LoRA 参数未完全合并")
    merged.save_pretrained(dest, safe_serialization=True)
    tokenizer.save_pretrained(dest)


def calibration(bundle, dest, include_cards=False, root=Path(".")):
    splits, manifest = checked_bundle(bundle)
    rows = list(splits["train"])
    random.Random(SEED).shuffle(rows)
    # Never use validation or blind answers to calculate importance weights.
    parts = [f"{r['question']}\n{r['answer']}" for r in rows[:512]]
    if include_cards:
        cards = Path(root) / "knowledge" / "cards.tsv"
        if cards.exists():
            for line in cards.read_text(encoding="utf8").splitlines()[1:]:
                cols = line.split("\t")
                if len(cols) >= 4:
                    parts.append(f"{cols[0]} {cols[1]}\n{cols[3]}")
    text = "\n\n".join(parts)
    dest.write_text(text + "\n", encoding="utf8")
    return {
        "train_sha256": manifest["sha256"]["train"],
        "calibration_sha256": sha(dest),
        "include_cards": bool(include_cards),
    }


def verify_gguf(path, arch, quant, expected_vocab=None, expected_pre=None):
    from gguf import GGUFReader, LlamaFileType

    with path.open("rb") as f:
        if f.read(8) != b"GGUF\x03\0\0\0":
            raise ValueError("需要 GGUF v3")
    gguf = GGUFReader(path)
    layout = {t.name: tuple(map(int, t.shape)) for t in gguf.tensors}
    size = path.stat().st_size
    if not layout or len(layout) != len(gguf.tensors) or any(
            t.n_bytes <= 0 or t.data_offset + t.n_bytes > size for t in gguf.tensors):
        raise ValueError("空张量、重名或数据被截断")
    if arch == "imatrix":
        if gguf.fields["general.type"].contents() != arch or gguf.fields["imatrix.chunk_count"].contents() < 1:
            raise ValueError("校准矩阵无有效内容")
    elif (gguf.fields["general.architecture"].contents() != arch
          or gguf.fields["general.file_type"].contents() != LlamaFileType["MOSTLY_" + quant]
          or "token_embd.weight" not in layout):
        raise ValueError("模型架构、量化类型或词嵌入不匹配")
    if expected_vocab is not None:
        toks = gguf.fields["tokenizer.ggml.tokens"].contents()
        if len(toks) != int(expected_vocab):
            raise ValueError(f"GGUF 词表长度 {len(toks)} != 预期 {expected_vocab}")
    if expected_pre is not None:
        pre = gguf.fields["tokenizer.ggml.pre"].contents()
        if pre != expected_pre:
            raise ValueError(f"GGUF tokenizer.ggml.pre {pre!r} != 预期 {expected_pre!r}")
    return layout


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path, help="completed Qwen2.5 smoke.py run directory")
    mode.add_argument("--bf16", type=Path, help="pinned Qwen3.5 BF16 GGUF, no LoRA")
    mode.add_argument("--pruned-hf", type=Path, help="pruned HF directory from prune_vocab.py")
    p.add_argument("--family", choices=list(ARCH_MAP), help="optional model family override for preview")
    p.add_argument("--llama", type=Path, default=Path("build/llama-tools"))
    p.add_argument("--out", type=Path, required=True, help="new output directory")
    p.add_argument("--quant", choices=QUANTS, default="Q4_K_M")
    p.add_argument("--calibration", type=Path, help="audited training bundle for imatrix")
    p.add_argument("--include-cards", action=argparse.BooleanOptionalAction, default=None,
                   help="include knowledge/cards.tsv in calibration (default True for --pruned-hf)")
    p.add_argument("--execute", action="store_true")
    args = p.parse_args(argv)
    if args.quant.startswith("IQ") and not args.calibration:
        p.error("本实验的 IQ 量化需要 --calibration")
    return args


def _resolve_family(a):
    if a.run:
        return "qwen25"
    if a.bf16:
        return "qwen35"
    if a.family:
        return a.family
    mpath = Path(a.pruned_hf) / "prune_manifest.json"
    if mpath.exists():
        return read(mpath).get("family", "qwen35")
    return "qwen35"


def plan(a):
    family = _resolve_family(a)
    src = a.llama.resolve()
    out = a.out.resolve()
    build = out.parent / ("tools-" + PIN[:12])
    suffix = ".exe" if os.name == "nt" else ""
    tools = build / "bin"
    targets = ["llama-quantize"] + (["llama-imatrix"] if a.calibration else [])
    if a.run:
        source = out / "merged-bf16.gguf"
        result = out / f"AWAI-{family}-{a.quant}.gguf"
        mode = "merge_bf16"
    elif a.pruned_hf:
        source = out / "pruned-bf16.gguf"
        result = out / f"AWAI-{family}-pruned-{a.quant}.gguf"
        mode = "pruned_hf_bf16"
    else:
        source = a.bf16.resolve()
        result = out / f"AWAI-{family}-{a.quant}.gguf"
        mode = "preserve_layout"
    include_cards = (a.include_cards if a.include_cards is not None else bool(a.pruned_hf))
    commands = {
        "configure": ["cmake", "-G", "Ninja", "-S", src, "-B", build, "-DCMAKE_BUILD_TYPE=Release",
                      "-DLLAMA_BUILD_SERVER=OFF", "-DLLAMA_BUILD_APP=OFF", "-DLLAMA_BUILD_TESTS=OFF",
                      "-DLLAMA_BUILD_EXAMPLES=OFF", "-DLLAMA_OPENSSL=OFF", "-DGGML_CUDA=OFF",
                      "-DLLAMA_BUILD_TOOLS=ON", "-DLLAMA_BUILD_COMMON=ON"],
        "build": ["cmake", "--build", build, "--parallel", "2", "--target", *targets],
    }
    if a.run:
        commands["convert"] = [sys.executable, src / "convert_hf_to_gguf.py", out / "merged",
                               "--outfile", source, "--outtype", "bf16"]
    elif a.pruned_hf:
        commands["convert"] = [sys.executable, src / "convert_hf_to_gguf.py", a.pruned_hf.resolve(),
                               "--outfile", source, "--outtype", "bf16",
                               *(["--no-mtp"] if family == "qwen35" else [])]
    matrix = out / "imatrix.gguf"
    if a.calibration:
        commands["imatrix"] = [tools / ("llama-imatrix" + suffix), "-m", source,
                               "-f", out / "calibration.txt", "-o", matrix, "--output-format", "gguf",
                               "-c", "512", "-b", "512", "--chunks", "32", "--no-ppl", "-ngl", "0"]
    commands["quantize"] = [tools / ("llama-quantize" + suffix),
                            *(["--imatrix", matrix] if a.calibration else []),
                            source, out / "candidate.gguf", a.quant]
    return dict(llama_commit=PIN, family=family, arch=ARCH_MAP[family],
                input=str(a.run or a.pruned_hf or a.bf16), source=str(source),
                mode=mode, output=str(result), include_cards=include_cards,
                calibration=str(a.calibration) if a.calibration else None,
                commands={k: list(map(str, cmd)) for k, cmd in commands.items()})


def execute(a, workflow):
    src, out = a.llama.resolve(), a.out.resolve()
    revision = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
    if revision != PIN or subprocess.check_output(["git", "-C", src, "status", "--porcelain"]):
        raise ValueError("llama.cpp 需要使用锁定提交的干净工作树")
    source = Path(workflow["source"])
    expected_vocab = None
    expected_pre = None
    if a.run:
        provenance = validate_run(a.run)
    elif a.pruned_hf:
        manifest = validate_pruned_hf(a.pruned_hf)
        expected_vocab = manifest["pruned_vocab_size"]
        expected_pre = manifest["tokenizer_pre"]
        provenance = {"pruned_hf": str(a.pruned_hf.resolve()), "prune_manifest": manifest}
    else:
        provenance = validate_q35(source)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    os.environ.pop("NO_LOCAL_GGUF", None)
    sys.path.insert(0, str(src / "gguf-py"))
    import gguf
    if not Path(gguf.__file__).resolve().is_relative_to(src / "gguf-py"):
        raise ValueError("GGUF 读取库未使用锁定源码")
    out.mkdir(parents=True, exist_ok=False)
    if a.calibration:
        provenance.update(calibration(a.calibration, out / "calibration.txt",
                                      include_cards=workflow["include_cards"]))
    cmd = workflow["commands"]
    for key in ("configure", "build"):
        subprocess.run(cmd[key], check=True)
    if a.run:
        merge(a.run, provenance["revision"], out / "merged")
        subprocess.run(cmd["convert"], check=True)
    elif a.pruned_hf:
        convert_pruned_to_bf16_gguf(a.pruned_hf, src, source, provenance["prune_manifest"])
    arch = workflow["arch"]
    original = verify_gguf(source, arch, "BF16", expected_vocab=expected_vocab, expected_pre=expected_pre)
    provenance["source_sha256"] = sha(source)
    if a.calibration:
        subprocess.run(cmd["imatrix"], check=True)
        matrix = out / "imatrix.gguf"
        verify_gguf(matrix, "imatrix", None)
        provenance["imatrix_sha256"] = sha(matrix)
    subprocess.run(cmd["quantize"], check=True)
    temp = out / "candidate.gguf"
    if original != verify_gguf(temp, arch, a.quant, expected_vocab=expected_vocab, expected_pre=expected_pre):
        raise ValueError("张量名称或形状改变，拒绝发布")
    size = temp.stat().st_size
    if size >= source.stat().st_size:
        raise ValueError("量化后文件未缩小")
    report = {**workflow, **provenance, "sha256": sha(temp), "size": size,
              "tensor_count": len(original), "quant": a.quant}
    temp.rename(workflow["output"])
    (out / "export.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf8")
    print(workflow["output"], size, report["sha256"])


def main():
    args = parse()
    workflow = plan(args)
    print(json.dumps(workflow, indent=2))
    if args.execute:
        execute(args, workflow)


if __name__ == "__main__":
    main()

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

from smoke import BASE, SEED, checked_bundle

PIN = "bbad387cf9a58ed19722e3a14ea7bdf35331f067"
Q35_REV = "6ab461498e2023f6e3c1baea90a8f0fe38ab64d0"
Q35_SHA = "cedf89af31c9041b601fa58303285bc46d99c51baee1b13f5e919626ca526ee5"
Q35_BYTES = 1_516_744_736
QUANTS = ("Q4_K_M", "Q3_K_M", "Q3_K_S", "IQ3_M", "IQ3_XS", "Q2_K")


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


def calibration(bundle, dest):
    splits, manifest = checked_bundle(bundle)
    rows = splits["train"]
    random.Random(SEED).shuffle(rows)
    # Never use validation or blind answers to calculate importance weights.
    text = "\n\n".join(f"{r['question']}\n{r['answer']}" for r in rows[:512])
    dest.write_text(text + "\n", encoding="utf8")
    return {"train_sha256": manifest["sha256"]["train"], "calibration_sha256": sha(dest)}


def verify_gguf(path, arch, quant):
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
    return layout


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", type=Path, help="completed Qwen2.5 smoke.py run directory")
    mode.add_argument("--bf16", type=Path, help="pinned Qwen3.5 BF16 GGUF, no LoRA")
    p.add_argument("--llama", type=Path, default=Path("build/llama-tools"))
    p.add_argument("--out", type=Path, required=True, help="new output directory")
    p.add_argument("--quant", choices=QUANTS, default="Q4_K_M")
    p.add_argument("--calibration", type=Path, help="audited training bundle for imatrix")
    p.add_argument("--execute", action="store_true")
    args = p.parse_args(argv)
    if args.quant.startswith("IQ") and not args.calibration:
        p.error("本实验的 IQ 量化需要 --calibration")
    return args


def plan(a):
    family = "qwen25" if a.run else "qwen35"
    src = a.llama.resolve()
    out = a.out.resolve()
    build = out.parent / ("tools-" + PIN[:12])
    suffix = ".exe" if os.name == "nt" else ""
    tools = build / "bin"
    targets = ["llama-quantize"] + (["llama-imatrix"] if a.calibration else [])
    source = out / "merged-bf16.gguf" if a.run else a.bf16.resolve()
    result = out / f"AWAI-{family}-{a.quant}.gguf"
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
    matrix = out / "imatrix.gguf"
    if a.calibration:
        commands["imatrix"] = [tools / ("llama-imatrix" + suffix), "-m", source,
                               "-f", out / "calibration.txt", "-o", matrix, "--output-format", "gguf",
                               "-c", "512", "-b", "512", "--chunks", "32", "--no-ppl", "-ngl", "0"]
    commands["quantize"] = [tools / ("llama-quantize" + suffix),
                            *(["--imatrix", matrix] if a.calibration else []),
                            source, out / "candidate.gguf", a.quant]
    return dict(llama_commit=PIN, family=family, input=str(a.run or a.bf16), source=str(source),
                mode="merge_bf16" if a.run else "preserve_layout", output=str(result),
                calibration=str(a.calibration) if a.calibration else None,
                commands={k: list(map(str, cmd)) for k, cmd in commands.items()})


def execute(a, workflow):
    src, out = a.llama.resolve(), a.out.resolve()
    revision = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
    if revision != PIN or subprocess.check_output(["git", "-C", src, "status", "--porcelain"]):
        raise ValueError("llama.cpp 需要使用锁定提交的干净工作树")
    source = Path(workflow["source"])
    provenance = validate_run(a.run) if a.run else validate_q35(source)
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    os.environ.pop("NO_LOCAL_GGUF", None)
    sys.path.insert(0, str(src / "gguf-py"))
    import gguf
    if not Path(gguf.__file__).resolve().is_relative_to(src / "gguf-py"):
        raise ValueError("GGUF 读取库未使用锁定源码")
    out.mkdir(parents=True, exist_ok=False)
    if a.calibration:
        provenance.update(calibration(a.calibration, out / "calibration.txt"))
    cmd = workflow["commands"]
    for key in ("configure", "build"):
        subprocess.run(cmd[key], check=True)
    if a.run:
        merge(a.run, provenance["revision"], out / "merged")
        subprocess.run(cmd["convert"], check=True)
    arch = "qwen2" if a.run else "qwen35"
    original = verify_gguf(source, arch, "BF16")
    provenance["source_sha256"] = sha(source)
    if a.calibration:
        subprocess.run(cmd["imatrix"], check=True)
        matrix = out / "imatrix.gguf"
        verify_gguf(matrix, "imatrix", None)
        provenance["imatrix_sha256"] = sha(matrix)
    subprocess.run(cmd["quantize"], check=True)
    temp = out / "candidate.gguf"
    if original != verify_gguf(temp, arch, a.quant):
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

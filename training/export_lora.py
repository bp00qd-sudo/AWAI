"""Export and verify subject LoRA adapters in GGUF format for AWAI."""
import argparse
from hashlib import file_digest
import json
from pathlib import Path
import subprocess
import sys

try:
    from export_gguf import ARCH_MAP, PIN
    from train_subject_lora import TRAIN_SUBJECTS
except ImportError:
    from training.export_gguf import ARCH_MAP, PIN
    from training.train_subject_lora import TRAIN_SUBJECTS

MAX_ADAPTER_BYTES = 128 * 1024 * 1024
MAX_CATALOG_BYTES = 64 * 1024
SUBJECTS = (*TRAIN_SUBJECTS, "general")


def sha(path):
    with Path(path).open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def parse_adapter_specs(specs=None, run_root=None):
    """Collect ordered {subject: adapter_dir} mapping from --adapters or --run-root."""
    mapping = {}
    if run_root:
        root = Path(run_root)
        for subj in SUBJECTS:
            cand = root / subj / "adapter"
            if cand.exists():
                mapping[subj] = cand
            elif (root / subj / "adapter_config.json").exists():
                mapping[subj] = root / subj
    for item in specs or ():
        if "=" not in item:
            raise ValueError(f"--adapters 项必须为 subject=dir 格式: {item!r}")
        subj, raw_dir = item.split("=", 1)
        if subj not in SUBJECTS:
            raise ValueError(f"不支持的 LoRA 科目: {subj}")
        mapping[subj] = Path(raw_dir)
    if not mapping:
        raise ValueError("请通过 --adapters 或 --run-root 提供至少一个 LoRA 目录")
    return mapping


def _gguf_reader(path):
    from gguf import GGUFReader

    with Path(path).open("rb") as f:
        if f.read(8) != b"GGUF\x03\0\0\0":
            raise ValueError(f"需要 GGUF v3: {path}")
    return GGUFReader(path)


def verify_lora_tensors(lora_path, expected_arch, base_layout=None):
    """Validate GGUF LoRA metadata, size cap, A/B pairing, and base tensor compatibility."""
    p = Path(lora_path)
    size = p.stat().st_size
    if size > MAX_ADAPTER_BYTES:
        raise ValueError(f"LoRA 文件超过 128 MiB 上限: {size} bytes")
    reader = _gguf_reader(p)
    fields = reader.fields
    if fields["general.type"].contents() != "adapter":
        raise ValueError("general.type 必须为 adapter")
    if fields["adapter.type"].contents() != "lora":
        raise ValueError("adapter.type 必须为 lora")
    arch = fields["general.architecture"].contents()
    if arch != expected_arch:
        raise ValueError(f"LoRA 架构 {arch!r} 与基座 {expected_arch!r} 不匹配")

    tensors = {t.name: tuple(map(int, t.shape)) for t in reader.tensors}
    if not tensors or len(tensors) != len(reader.tensors):
        raise ValueError("LoRA GGUF 缺少张量或存在重名张量")
    for t in reader.tensors:
        if t.n_bytes <= 0 or t.data_offset + t.n_bytes > size:
            raise ValueError(f"LoRA 张量越界或为空: {t.name}")

    a_side = {n[:-7]: s for n, s in tensors.items() if n.endswith(".lora_a")}
    b_side = {n[:-7]: s for n, s in tensors.items() if n.endswith(".lora_b")}
    if not a_side or set(a_side) != set(b_side):
        raise ValueError("LoRA A/B 张量未成对出现")

    ranks = set()
    for base_name, a_shape in a_side.items():
        b_shape = b_side[base_name]
        if len(a_shape) != 2 or len(b_shape) != 2:
            raise ValueError(f"LoRA 张量维度非二维: {base_name} {a_shape} / {b_shape}")
        if a_shape[1] != b_shape[0] or a_shape[1] < 1:
            raise ValueError(f"LoRA rank 不匹配: {base_name} {a_shape} vs {b_shape}")
        ranks.add(a_shape[1])
        if base_layout is not None:
            if base_name not in base_layout:
                raise ValueError(f"基座 GGUF 中缺少对应张量: {base_name}")
            b_ref = base_layout[base_name]
            if (a_shape[0], b_shape[1]) != tuple(b_ref[:2]):
                raise ValueError(
                    f"LoRA 与基座张量形状不兼容 ({base_name}): ({a_shape[0]}, {b_shape[1]}) != {tuple(b_ref[:2])}"
                )

    return {
        "architecture": arch,
        "tensor_count": len(tensors),
        "pair_count": len(a_side),
        "ranks": sorted(ranks),
        "size": size,
    }


def build_adapters_catalog(entries, out_path):
    seen = set()
    for row in entries:
        key = (row.get("base_sha256"), row.get("subject"))
        if key in seen:
            raise ValueError(f"(base_sha256, subject) 重复: {key}")
        seen.add(key)
    payload = json.dumps({"adapters": entries}, ensure_ascii=False, indent=2) + "\n"
    raw = payload.encode("utf-8")
    if len(raw) > MAX_CATALOG_BYTES:
        raise ValueError(f"adapters.json 超过 64 KiB 上限 ({len(raw)} bytes)")
    Path(out_path).write_bytes(raw)
    return {"count": len(entries), "catalog_bytes": len(raw)}


def _infer_family(base_hf, explicit=None):
    if explicit:
        return explicit
    mpath = Path(base_hf) / "prune_manifest.json"
    if mpath.exists():
        return json.loads(mpath.read_text(encoding="utf8")).get("family", "qwen35")
    return "qwen35"


def plan(args):
    mapping = parse_adapter_specs(args.adapters, args.run_root)
    family = _infer_family(args.base_hf, args.family)
    src = Path(args.llama).resolve()
    out = Path(args.out).resolve()
    base_hf = Path(args.base_hf).resolve()
    commands = {}
    outputs = {}
    for subj, adir in mapping.items():
        gguf_out = out / f"{subj}-lora-f16.gguf"
        commands[subj] = [
            sys.executable,
            str(src / "convert_lora_to_gguf.py"),
            "--base",
            str(base_hf),
            "--outtype",
            "f16",
            "--outfile",
            str(gguf_out),
            str(Path(adir).resolve()),
        ]
        outputs[subj] = str(gguf_out)
    return {
        "llama_commit": PIN,
        "family": family,
        "arch": ARCH_MAP[family],
        "base_hf": str(base_hf),
        "base_gguf": str(Path(args.base_gguf).resolve()) if args.base_gguf else None,
        "engine": str(Path(args.engine).resolve()) if args.engine else None,
        "out": str(out),
        "subjects": list(mapping),
        "outputs": outputs,
        "commands": commands,
        "execute": bool(args.execute),
    }


def _check_engine_attach(engine_path, base_gguf, lora_paths, family="qwen35"):
    from types import SimpleNamespace

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "benchmarks"))
    from host import Engine

    args = SimpleNamespace(
        engine=Path(engine_path),
        model=Path(base_gguf),
        ctx=512,
        kv=0,
        threads=2,
    )
    eng = Engine(args, family)
    try:
        for lp in lora_paths:
            with Path(lp).open("rb") as f:
                ok = eng.set_lora(eng.ctx, f.fileno(), 1.0)
            if not ok or not eng.has_lora(eng.ctx):
                raise RuntimeError(f"Engine 未能加载 LoRA: {lp}")
            if not eng.set_lora(eng.ctx, -1, 0.0) or eng.has_lora(eng.ctx):
                raise RuntimeError(f"Engine 未能卸载 LoRA: {lp}")
    finally:
        eng.close(eng.ctx)


def execute(args, workflow):
    src = Path(args.llama).resolve()
    rev = subprocess.check_output(["git", "-C", src, "rev-parse", "HEAD"], text=True).strip()
    if rev != PIN or subprocess.check_output(["git", "-C", src, "status", "--porcelain"]):
        raise ValueError("llama.cpp 需要使用锁定提交的干净工作树")
    sys.path.insert(0, str(src / "gguf-py"))

    base_layout = None
    base_sha = None
    if args.base_gguf:
        bg = Path(args.base_gguf).resolve()
        reader = _gguf_reader(bg)
        base_layout = {t.name: tuple(map(int, t.shape)) for t in reader.tensors}
        base_sha = sha(bg)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    expected_arch = workflow["arch"]
    entries = []
    exported_files = []

    for subj, cmd in workflow["commands"].items():
        subprocess.run(cmd, check=True)
        out_file = Path(workflow["outputs"][subj])
        info = verify_lora_tensors(out_file, expected_arch, base_layout=base_layout)
        exported_files.append(out_file)
        entries.append({
            "id": f"{workflow['family']}-{subj}",
            "subject": subj,
            "family": workflow["family"],
            "architecture": info["architecture"],
            "filename": out_file.name,
            "size": info["size"],
            "sha256": sha(out_file),
            "base_sha256": base_sha or "unverified",
            "tensor_count": info["tensor_count"],
            "ranks": info["ranks"],
        })

    cat_info = build_adapters_catalog(entries, out / "adapters.json")
    engine_checked = False
    if args.engine and args.base_gguf:
        _check_engine_attach(args.engine, args.base_gguf, exported_files, family=workflow["family"])
        engine_checked = True

    return {
        "family": workflow["family"],
        "arch": expected_arch,
        "adapters": entries,
        "catalog": cat_info,
        "engine_attach_verified": engine_checked,
    }


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--base-hf", type=Path, required=True, help="HF or pruned HF base directory")
    p.add_argument("--base-gguf", type=Path, help="optional quantized base GGUF for tensor check")
    p.add_argument("--family", choices=list(ARCH_MAP))
    p.add_argument("--adapters", nargs="+", help="subject=adapter_dir pairs")
    p.add_argument("--run-root", type=Path, help="directory containing <subject>/adapter subdirs")
    p.add_argument("--llama", type=Path, default=Path("build/llama-tools"))
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--engine", type=Path, help="optional SharedCore/Engine library for attach/detach check")
    p.add_argument("--execute", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse(argv)
    wf = plan(args)
    res = execute(args, wf) if args.execute else wf
    print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

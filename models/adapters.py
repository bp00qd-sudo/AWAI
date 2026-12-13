"""Generate a local adapters.json for the watch from GGUF LoRA files."""
import argparse
import json
import math
from pathlib import Path
import struct

try:
    from .fetch import check_name, hash_file, MANIFEST
except ImportError:
    from fetch import check_name, hash_file, MANIFEST

SUBJECTS = ("math", "physics", "chemistry", "biology")
ARCH = {"mnn":"qwen3", "qwen25":"qwen2", "qwen3":"qwen3", "qwen35":"qwen35"}


def metadata(path):
    with path.open("rb") as source:
        def read(fmt):
            return struct.unpack("<" + fmt, source.read(struct.calcsize("<" + fmt)))
        def string():
            n, = read("Q")
            if n > 65536:
                raise ValueError("Unexpected GGUF metadata length")
            return source.read(n).decode()
        magic, version, tensors, count = read("4sIQQ")
        if magic != b"GGUF" or version != 3 or tensors < 2 or count > 4096:
            raise ValueError("Expected a GGUF v3 adapter")
        def value(kind):
            if kind == 8:
                return string()
            if kind == 9:
                subtype, length = read("IQ")
                if subtype == 9 or length > 65536:
                    raise ValueError("Unsupported metadata array")
                for _ in range(length):
                    value(subtype)
                return None
            if kind > 12:
                raise ValueError("Unsupported GGUF field type")
            return read("BbHhIif?XXQqd"[kind])[0]
        fields = {}
        for _ in range(count):
            key = string()
            fields[key] = value(*read("I"))
        return fields


def catalog(models, entries):
    rows = []
    filenames = {row["filename"].casefold() for row in models}
    for base, subject, file, scale in entries:
        path = Path(file)
        check_name(path.name)
        if path.name.casefold() in filenames or not 24 <= path.stat().st_size <= 128 * 1024**2:
            raise ValueError("Adapter needs a unique filename and must fit in 128 MiB")
        filenames.add(path.name.casefold())
        model = next((m for m in models if m["id"] == base), None)
        if model is None or subject not in SUBJECTS:
            raise ValueError("Unknown model ID or subject")
        if any(r["base_sha256"] == model["sha256"] and r["subject"] == subject for r in rows):
            raise ValueError("Choose one adapter per model/subject pair")
        scale = struct.unpack("<f", struct.pack("<f",float(scale)))[0]
        if not math.isfinite(scale) or scale == 0:
            raise ValueError("Adapter scale must be finite and nonzero")
        meta = metadata(path)
        if (meta.get("general.type") != "adapter" or meta.get("adapter.type") != "lora"
                or meta.get("general.architecture") != ARCH[model["family"]]):
            raise ValueError("Expected LoRA for " + ARCH[model["family"]])
        rows.append(dict(base_sha256=model["sha256"], subject=subject, filename=path.name,
                         sha256=hash_file(path), scale=scale))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adapter", action="append", nargs=4, required=True,
                        metavar=("BASE_ID","SUBJECT","FILE","SCALE"))
    parser.add_argument("--output", type=Path, default=Path("build/models/adapters.json"))
    args = parser.parse_args()
    try:
        if args.output.name != "adapters.json":
            raise ValueError("The watch looks for a file named adapters.json")
        rows = catalog(json.loads(MANIFEST.read_text(encoding="utf8")),args.adapter)
        payload = json.dumps(rows,ensure_ascii=False,indent=2) + "\n"
        if len(payload.encode("utf8")) > 65536:
            raise ValueError("Adapter catalog exceeds 64 KiB")
        args.output.parent.mkdir(parents=True,exist_ok=True)
        with args.output.open("x",encoding="utf8",newline="\n") as f:
            f.write(payload)
        print(args.output)
    except (OSError,ValueError,OverflowError,struct.error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

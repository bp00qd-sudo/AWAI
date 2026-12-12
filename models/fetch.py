"""Download a pinned GGUF or register your own compatible local GGUF."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import Request, urlopen

MANIFEST = Path(__file__).with_name("manifest.json")
FAMILIES = ("qwen25", "mnn", "qwen3", "qwen35")
BLOCK = 1024 * 1024


def check_name(filename):
    if (not filename.lower().endswith(".gguf") or filename.startswith(".")
            or len(filename.encode("utf8")) > 200 or re.search(r"[/\\:\x00-\x1f]", filename)):
        raise ValueError("Use a simple .gguf filename shorter than 200 bytes.")


def hash_file(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(BLOCK):
            h.update(block)
    return h.hexdigest()


def verify(path, model):
    if path.stat().st_size != model["size"] or hash_file(path) != model["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch for {path.name}. Original file retained.")


def download(model, directory):
    check_name(model["filename"])
    directory.mkdir(parents=True, exist_ok=True)
    dest = directory / model["filename"]
    if dest.exists():
        verify(dest, model)
        return dest
    if model["repo"] == "local":
        raise ValueError(f"Copy your registered local model to {dest} first.")
    url = f"https://huggingface.co/{model['repo']}/resolve/{model['revision']}/{model['filename']}"
    part = dest.with_name(dest.name + ".part")
    offset = part.stat().st_size if part.exists() else 0
    if offset < model["size"]:
        headers = {"User-Agent": "AWAI-GGUF/1"}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        with urlopen(Request(url, headers=headers), timeout=90) as stream:
            if stream.status == 200:
                offset = 0
            elif (stream.status != 206 or stream.headers.get("Content-Range", "")
                  != f"bytes {offset}-{model['size']-1}/{model['size']}"):
                raise ValueError("Unexpected response range. Partial download retained.")
            with part.open("ab" if offset else "wb") as out:
                while block := stream.read(BLOCK):
                    if out.tell() + len(block) > model["size"]:
                        raise ValueError("Server sent more data than the manifest allows.")
                    out.write(block)
    try:
        verify(part, model)
    except ValueError:
        if part.stat().st_size >= model["size"]:
            raise ValueError(f"Corrupt download, move {part} aside and retry.") from None
        raise ValueError("Download incomplete. Run the command again to resume.") from None
    part.replace(dest)
    return dest


def register(path, family, name, catalog):
    check_name(path.name)
    if not family or family not in FAMILIES:
        raise ValueError("--register requires --family")
    if any(row["filename"].casefold() == path.name.casefold() for row in catalog):
        raise ValueError("Filename already registered. Give the model a unique filename.")
    with path.open("rb") as f:
        if f.read(8) != b"GGUF\x03\x00\x00\x00" or not 24 <= path.stat().st_size <= 4096 * BLOCK:
            raise ValueError("Expected a GGUF v3 file of up to 4096 MiB.")
    digest = hash_file(path)
    if any(row["sha256"] == digest for row in catalog):
        raise ValueError("This model is already registered.")
    entry = dict(id="local-" + digest[:16], name=name or path.stem, family=family, repo="local",
                 revision=digest, filename=path.name, size=path.stat().st_size, sha256=digest)
    data = json.dumps(catalog + [entry], ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile("w", dir=MANIFEST.parent, delete=False, encoding="utf8") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    Path(f.name).replace(MANIFEST)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", nargs="?", help="model id, omit to list the catalog")
    parser.add_argument("--output", type=Path, default=Path("build/models"))
    parser.add_argument("--register", type=Path, metavar="PATH")
    parser.add_argument("--family", choices=FAMILIES)
    parser.add_argument("--name", help="display name for registered model")
    args = parser.parse_args()
    models = json.loads(MANIFEST.read_text(encoding="utf8"))
    try:
        if args.register:
            if args.model:
                parser.error("Do not combine a model ID with --register")
            row = register(args.register, args.family, args.name, models)
            print(f"Registered {row['id']}. Rebuild the engine IPA with models/manifest.json.")
        elif args.family or args.name:
            parser.error("--family and --name require --register")
        elif args.model:
            row = next((x for x in models if x["id"] == args.model), None)
            if not row:
                parser.error("Unknown model ID. Run without arguments to list models.")
            print(download(row, args.output))
            print("SHA-256", row["sha256"])
        else:
            for row in models:
                print(f"{row['id']:24} {row['size']:10}  {row['filename']}")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

"""Unit tests for the offline model catalog, registration and resumable transfer."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

try:
    from . import fetch, adapters
except ImportError:
    import fetch
    import adapters


class Reply(BytesIO):
    def __init__(self, data, start, size):
        super().__init__(data)
        self.status = 206 if start else 200
        self.headers = {"Content-Range": f"bytes {start}-{size - 1}/{size}"}


class CatalogTests(unittest.TestCase):
    def test_integrity(self):
        catalog = json.loads(fetch.MANIFEST.read_text(encoding="utf8"))
        self.assertEqual(len(catalog), len({m["id"] for m in catalog}))
        self.assertEqual(len(catalog), len({m["sha256"] for m in catalog}))
        for m in catalog:
            self.assertRegex(m["sha256"], r"^[0-9a-f]{64}$")
            if m["repo"] != "local":
                self.assertRegex(m["revision"], r"^[0-9a-f]{40}$")
            self.assertIn(m["family"], fetch.FAMILIES)
            self.assertGreater(m["size"], 0)
            fetch.check_name(m["filename"])

    def test_benchmark(self):
        rows = json.loads(fetch.MANIFEST.with_name("benchmark.json").read_text(encoding="utf8"))
        self.assertEqual(len(rows), 40)
        self.assertEqual(len({q["text"] for q in rows}), 40)
        for i, q in enumerate(rows, 1):
            self.assertEqual(q["id"], f"Q{i:02d}")
            self.assertIs(q["short"], (i <= 10 or (i - 10) % 3 != 0))
            self.assertTrue(q["reference"])
        for name in ("math", "physics", "chemistry", "biology", "general"):
            self.assertEqual(sum(q["subject"] == name for q in rows), 8)

    def test_resumable_stream(self):
        blob = bytes(range(80))
        model = dict(filename="trial.gguf", repo="a/b", revision="abc", size=len(blob),
                     sha256=hashlib.sha256(blob).hexdigest())
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            (base / "trial.gguf.part").write_bytes(blob[:33])
            with patch.object(fetch, "urlopen", return_value=Reply(blob[33:], 33, 80)) as mock:
                dest = fetch.download(model, base)
                self.assertEqual(mock.call_args.args[0].headers["Range"], "bytes=33-")
            self.assertEqual(dest.read_bytes(), blob)
            dest.write_bytes(b"wrong model")
            with self.assertRaises(ValueError):
                fetch.download(model, base)
            self.assertEqual(dest.read_bytes(), b"wrong model")

    def test_registration(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            source = base / "test.gguf"
            source.write_bytes(b"INVALID")
            with patch.object(fetch, "MANIFEST", base / "example.json"):
                with self.assertRaises(ValueError):
                    fetch.register(source, "qwen25", None, [])
                source.write_bytes(b"GGUF\x03\0\0\0" + bytes(64))
                entry = fetch.register(source, "qwen25", None, [])
                self.assertEqual(json.loads(fetch.MANIFEST.read_text(encoding="utf8")), [entry])
                with self.assertRaises(ValueError):
                    fetch.register(source, "qwen25", None, [entry])
                fetch.verify(source, entry)

    def test_reject_paths(self):
        for name in ["../test.gguf", "C:x.gguf", "temp.txt", ".hidden.gguf", "a\\b.gguf"]:
            with self.assertRaises(ValueError):
                fetch.check_name(name)

    def test_adapters(self):
        import struct
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "biology.gguf"
            def string(value):
                return struct.pack("<Q",len(value)) + value.encode()
            header = b"GGUF" + struct.pack("<IQQ",3,2,3)
            for k,v in (("general.type","adapter"),("adapter.type","lora"),("general.architecture","qwen3")):
                header += string(k) + struct.pack("<I",8) + string(v)
            path.write_bytes(header)
            models = json.loads(fetch.MANIFEST.read_text(encoding="utf8"))
            row = ["mnn","biology",str(path),"0.75"]
            result = adapters.catalog(models,[row])[0]
            self.assertEqual(result["filename"], path.name)
            self.assertEqual(result["sha256"],hashlib.sha256(header).hexdigest())
            self.assertEqual(result["scale"],0.75)
            self.assertEqual(result["base_sha256"], next(m["sha256"] for m in models if m["id"]=="mnn"))
            for invalid in (["qwen25",*row[1:]], ["mnn","general",*row[2:]],
                            [*row[:3],"nan"], [*row[:3],"0"]):
                with self.assertRaises(ValueError):
                    adapters.catalog(models,[invalid])
            with self.assertRaises(ValueError):
                adapters.catalog(models,[row,row])


if __name__ == "__main__":
    unittest.main()

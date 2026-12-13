"""Standard-library tests. Never compile, download, train, or use an API."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import export_gguf as ex


class ExportTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "new"
        self.args = ["--out", str(self.out)]

    def test_offline_preview(self):
        output = StringIO()
        with patch.object(ex, "execute") as execute, redirect_stdout(output), patch.object(
                sys, "argv", ["export_gguf.py", *self.args, "--run", "missing-run"]):
            ex.main()
        execute.assert_not_called()
        workflow = json.loads(output.getvalue())
        self.assertEqual(workflow["family"], "qwen25")
        self.assertEqual(workflow["commands"]["convert"][-2:], ["--outtype", "bf16"])
        self.assertNotIn("imatrix", workflow["commands"])
        self.assertFalse(self.out.exists())

    def test_bf16_options(self):
        for quant in ex.QUANTS:
            with self.subTest(quant=quant):
                a = ex.parse([*self.args, "--bf16", "base.gguf", "--calibration", "bundle", "--quant", quant])
                commands = ex.plan(a)["commands"]
                self.assertNotIn("convert", commands)
                self.assertEqual(commands["quantize"][1], "--imatrix")
                self.assertEqual(commands["quantize"][2], commands["imatrix"][commands["imatrix"].index("-o") + 1])
                self.assertEqual(commands["quantize"][-1], quant)
                self.assertEqual(commands["quantize"][-3], str(Path("base.gguf").resolve()))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ex.parse([*self.args, "--bf16", "base.gguf", "--quant", "IQ3_XS"])
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            ex.parse([*self.args, "--run", "r", "--bf16", "b"])

    def test_source_pins(self):
        source = self.root / "source.gguf"
        source.write_bytes(b"bogus")
        with self.assertRaises(ValueError):
            ex.validate_q35(source)
        with patch.object(ex, "Q35_BYTES", 5), self.assertRaises(ValueError):
            ex.validate_q35(source)
        args = ex.parse([*self.args, "--bf16", str(source)])
        with patch.object(ex.subprocess, "check_output", return_value="wrong"), self.assertRaises(ValueError):
            ex.execute(args, ex.plan(args))
        self.assertFalse(self.out.exists())

    def test_training_revision(self):
        revision = "f" * 40
        adapter = self.root / "adapter"
        adapter.mkdir()
        run = dict(base=ex.BASE, steps=50, revision=revision, rank=8, alpha=16)
        params = dict(peft_type="LORA", base_model_name_or_path=ex.BASE, r=8,
                      lora_alpha=16, target_modules=["v_proj", "q_proj"])
        (self.root / "run.json").write_text(json.dumps(run))
        (self.root / "result.json").write_text(json.dumps({"steps": 50}))
        (adapter / "adapter_config.json").write_text(json.dumps(params))
        (adapter / "adapter_model.safetensors").write_bytes(b"placeholder")
        self.assertEqual(ex.validate_run(self.root)["revision"], revision)
        (adapter / "adapter_config.json").write_text(json.dumps(dict(params, revision="a" * 40)))
        with self.assertRaises(ValueError):
            ex.validate_run(self.root)

    def test_matrix_calibration_excludes_dev(self):
        bundle = {"train": [{"question": "q", "answer": "a"}], "dev": [{"question": "secret"}]}
        target = self.root / "calibration.txt"
        with patch.object(ex, "checked_bundle", return_value=(bundle, {"sha256": {"train": "abc"}})):
            result = ex.calibration(self.root, target)
        self.assertEqual(target.read_text(), "q\na\n")
        self.assertEqual(result["calibration_sha256"], ex.sha(target))

    def test_layout_and_bounds(self):
        path = self.root / "source.gguf"
        path.write_bytes(b"GGUF\x03\0\0\0" + bytes(24))
        tensor = SimpleNamespace(name="token_embd.weight", shape=(8, 1), n_bytes=8, data_offset=24)
        fields = {"general.architecture": SimpleNamespace(contents=lambda: "qwen35"),
                  "general.file_type": SimpleNamespace(contents=lambda: 32)}
        fake = SimpleNamespace(GGUFReader=lambda p: SimpleNamespace(tensors=[tensor], fields=fields),
                               LlamaFileType={"MOSTLY_BF16": 32})
        with patch.dict(sys.modules, {"gguf": fake}):
            layout = ex.verify_gguf(path, "qwen35", "BF16")
            self.assertEqual(layout, {"token_embd.weight": (8, 1)})
            with self.assertRaises(ValueError):
                ex.verify_gguf(path, "qwen2", "BF16")
            tensor.n_bytes += 1
            with self.assertRaises(ValueError):
                ex.verify_gguf(path, "qwen35", "BF16")


if __name__ == "__main__":
    unittest.main()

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

    def test_pruned_hf_preview_and_validation(self):
        a = ex.parse([*self.args, "--pruned-hf", "missing-pruned"])
        workflow = ex.plan(a)
        self.assertEqual(workflow["family"], "qwen35")
        self.assertEqual(workflow["arch"], "qwen35")
        self.assertEqual(workflow["mode"], "pruned_hf_bf16")
        self.assertTrue(workflow["include_cards"])
        self.assertIn("convert", workflow["commands"])
        self.assertIn("--no-mtp", workflow["commands"]["convert"])
        self.assertFalse(self.out.exists())

        seen_argv = []
        orig_fn = lambda self, tok: "orig"

        class FakeTextModel:
            get_vocab_base_pre = orig_fn

        def fake_main():
            seen_argv.append(list(sys.argv))
            seen_argv.append(FakeTextModel.get_vocab_base_pre(None, None))

        fake_chg = SimpleNamespace(main=fake_main)
        fake_conv = SimpleNamespace(base=SimpleNamespace(TextModel=FakeTextModel))
        saved_argv = list(sys.argv)
        with patch.dict(
            sys.modules,
            {
                "convert_hf_to_gguf": fake_chg,
                "conversion": fake_conv,
                "conversion.base": fake_conv.base,
            },
        ):
            ex.convert_pruned_to_bf16_gguf(
                self.root / "p",
                self.root / "llama",
                self.root / "out.gguf",
                {"family": "qwen35", "tokenizer_pre": "qwen35"},
            )
        self.assertEqual(sys.argv, saved_argv)
        self.assertIs(FakeTextModel.get_vocab_base_pre, orig_fn)
        self.assertIn("--no-mtp", seen_argv[0])
        self.assertEqual(seen_argv[1], "qwen35")

        a2 = ex.parse([*self.args, "--pruned-hf", "missing-pruned", "--family", "qwen3", "--no-include-cards"])
        w2 = ex.plan(a2)
        self.assertEqual(w2["family"], "qwen3")
        self.assertEqual(w2["arch"], "qwen3")
        self.assertFalse(w2["include_cards"])

        pdir = self.root / "pruned"
        pdir.mkdir()
        tok = {
            "model": {"vocab": {"a": 0, "b": 1}, "merges": []},
            "added_tokens": [{"id": 2, "content": "<eos>"}],
            "pre_tokenizer": {"type": "ByteLevel"},
        }
        cfg = {"vocab_size": 3, "text_config": {"vocab_size": 3}}
        (pdir / "tokenizer.json").write_text(json.dumps(tok), encoding="utf8")
        (pdir / "config.json").write_text(json.dumps(cfg), encoding="utf8")
        manifest = {
            "family": "qwen35",
            "pruned_vocab_size": 3,
            "tokenizer_pre": "qwen2",
            "pre_tokenizer_sha256": ex.canonical_sha(tok["pre_tokenizer"]),
            "tokenizer_sha256": ex.sha(pdir / "tokenizer.json"),
            "config_sha256": ex.sha(pdir / "config.json"),
        }
        (pdir / "prune_manifest.json").write_text(json.dumps(manifest), encoding="utf8")
        self.assertEqual(ex.validate_pruned_hf(pdir)["pruned_vocab_size"], 3)

        # Tamper with pre_tokenizer while keeping manifest.pre_tokenizer_sha256 stale
        tok["pre_tokenizer"] = {"type": "Whitespace"}
        (pdir / "tokenizer.json").write_text(json.dumps(tok), encoding="utf8")
        manifest["tokenizer_sha256"] = ex.sha(pdir / "tokenizer.json")
        (pdir / "prune_manifest.json").write_text(json.dumps(manifest), encoding="utf8")
        with self.assertRaises(ValueError):
            ex.validate_pruned_hf(pdir)

    def test_include_cards_calibration_and_gguf_vocab_check(self):
        bundle = {"train": [{"question": "train_q", "answer": "train_a"}], "dev": [{"question": "dev_secret"}]}
        (self.root / "knowledge").mkdir()
        (self.root / "knowledge" / "cards.tsv").write_text(
            "subject\tchapter\tkeywords\tbody\n数学\t集合\t集合,子集\tCARD_BODY_MARKER\n",
            encoding="utf8",
        )
        target = self.root / "cal.txt"
        with patch.object(ex, "checked_bundle", return_value=(bundle, {"sha256": {"train": "abc"}})):
            res = ex.calibration(self.root, target, include_cards=True, root=self.root)
        txt = target.read_text(encoding="utf8")
        self.assertTrue(res["include_cards"])
        self.assertIn("train_q", txt)
        self.assertIn("CARD_BODY_MARKER", txt)
        self.assertNotIn("dev_secret", txt)

        path = self.root / "pruned.gguf"
        path.write_bytes(b"GGUF\x03\0\0\0" + bytes(24))
        tensor = SimpleNamespace(name="token_embd.weight", shape=(8, 49152), n_bytes=8, data_offset=24)
        fields = {
            "general.architecture": SimpleNamespace(contents=lambda: "qwen35"),
            "general.file_type": SimpleNamespace(contents=lambda: 32),
            "tokenizer.ggml.tokens": SimpleNamespace(contents=lambda: ["x"] * 49152),
            "tokenizer.ggml.pre": SimpleNamespace(contents=lambda: "qwen2"),
        }
        fake = SimpleNamespace(
            GGUFReader=lambda p: SimpleNamespace(tensors=[tensor], fields=fields),
            LlamaFileType={"MOSTLY_BF16": 32},
        )
        with patch.dict(sys.modules, {"gguf": fake}):
            ex.verify_gguf(path, "qwen35", "BF16", expected_vocab=49152, expected_pre="qwen2")
            with self.assertRaises(ValueError):
                ex.verify_gguf(path, "qwen35", "BF16", expected_vocab=49000, expected_pre="qwen2")
            with self.assertRaises(ValueError):
                ex.verify_gguf(path, "qwen35", "BF16", expected_vocab=49152, expected_pre="gpt2")


if __name__ == "__main__":
    unittest.main()

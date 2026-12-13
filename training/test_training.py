"""Offline tests. No model dependencies or credentials required."""
from pathlib import Path
import json
import os
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import data_pipeline as dp
import export_lora as el
import train_subject_lora as tsl
from compare import compare
from smoke import MODELS, checked_bundle, encoded


def row(subject="math", q="求函数的最大值", key="a"):
    return dict(id=key, subject=subject, question=q, answer="请补充函数及定义域。")


class DataChecks(unittest.TestCase):
    def test_duplicates(self):
        base = row(q="计算 １＋２ 的值。")
        for other in [row(q="计算1+2的值", key="b"), row(q="不同题同号")]:
            with self.assertRaises(ValueError):
                dp.check_splits(dict(train=[base], blind=[other]))
        text = "对于一个从静止开始匀加速直线运动的小车忽略空气阻力以水平向右为正方向在第五秒末测得速度为"
        with self.assertRaises(ValueError):
            dp.check_splits(dict(train=[row(q=text + "3")], dev=[row(q=text + "5", key="b")]))

    def test_audit_strata(self):
        rows = [row(key=str(i)) for i in range(11)] + [row(subject="biology", key="b")]
        sample = dp.audit(rows)
        self.assertEqual(len(sample), 3)
        self.assertEqual(sample, dp.audit(rows[::-1]))
        with self.assertRaises(ValueError):
            dp.verify_audit(rows, sample)
        for r in sample:
            r["approved"] = True
        dp.verify_audit(rows, sample)
        sample[0]["answer"] = "已改答案"
        with self.assertRaises(ValueError):
            dp.verify_audit(rows, sample)

    def test_bundle_tamper(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "bundle"
            rows = [row()]
            review = [{**dp.audit(rows)[0], "approved": True}]
            dp.package(rows, [row(q="细胞核有什么作用", subject="biology", key="dev")], review, out)
            parts, _ = checked_bundle(out)
            self.assertEqual(parts["train"], rows)
            self.assertFalse((out / "blind.jsonl").exists())
            (out / "train.jsonl").write_bytes(b"")
            with self.assertRaises(ValueError):
                checked_bundle(out)

    @patch("data_pipeline.ask")
    def test_default_no_network(self, ask):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "answers.jsonl"
            dp.distill([row()], path, 10, .1, 1)
            ask.assert_not_called()
            self.assertFalse(path.exists())
            for count, reserve, budget in [(1, 2, 1), (0, 1, 1), (1, 1, float("inf")), (1, -1, 1)]:
                with self.assertRaises(ValueError):
                    dp.distill([row()], path, count, reserve, budget, True)
            ask.assert_not_called()

    def test_invalid_answer_and_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "answers.jsonl"
            dp.write_rows(path, [dict(row(), answer="<think>无效")])
            with self.assertRaises(ValueError):
                dp.load(path, answers=True)
        with self.assertRaises(ValueError):
            dp.ask(row(), "test", "http://example.invalid", "unused")

    def test_labels_and_length(self):
        class Stub:
            eos_token_id = 42

            def apply_chat_template(self, messages, **kwargs):
                return "ab"

            def encode(self, text, **kwargs):
                return list(range(1, len(text) + 1))

        ids, labels = encoded(dict(row(), answer="xyz"), Stub(), 6)
        self.assertEqual(ids, [1, 2, 1, 2, 3, 42])
        self.assertEqual(labels, [-100, -100, 1, 2, 3, 42])
        with self.assertRaises(ValueError):
            encoded(row(), Stub(), 4)

    def test_equal_weight_and_gate(self):
        cases = [dict(id=s, subject=s, before=.2, after=.25) for s in dp.SUBJECTS]
        cases[-1]["after"] = 0
        self.assertTrue(compare(cases)["meets_gain"])
        cases[0]["after"] = .24
        self.assertFalse(compare(cases)["meets_gain"])
        with self.assertRaises(ValueError):
            compare(cases[1:])
        with self.assertRaises(ValueError):
            compare(cases + cases)

    def test_model_catalog(self):
        self.assertEqual(set(MODELS), {"qwen25", "qwen25-1.5b", "qwen3", "qwen3-1.7b", "qwen35", "mnn"})
        self.assertIn("Qwen3.5", MODELS["qwen35"])

    def test_distill_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "answers.jsonl"
            dp.write_rows(path, [row(key="a")])
            env = {
                "OPENAI_API_KEY": "test-key",
                "OPENAI_MODEL": "test-model",
                "OPENAI_BASE_URL": "https://api.openai.com/v1",
            }
            with patch.dict(os.environ, env), patch("data_pipeline.ask", return_value=row(key="b")) as mock_ask:
                dp.distill([row(key="a"), row(key="b")], path, 10, 0.1, 1.0, execute=True, resume=True, rpm=0)
                mock_ask.assert_called_once()
                self.assertEqual(mock_ask.call_args[0][0]["id"], "b")
            loaded = dp.load(path, answers=True)
            self.assertEqual([r["id"] for r in loaded], ["a", "b"])

            p2 = Path(folder) / "parallel.jsonl"
            def fake_ask(r, model, base, key, max_tokens=256):
                if r["id"] == "bad":
                    raise RuntimeError("transient")
                return {**r, "answer": f"ok-{max_tokens}"}

            with patch.dict(os.environ, env), patch("data_pipeline.ask", side_effect=fake_ask):
                dp.distill(
                    [row(key="x1"), row(key="bad"), row(key="x2")],
                    p2,
                    10,
                    0.0,
                    1.0,
                    execute=True,
                    resume=True,
                    max_tokens=1024,
                    workers=2,
                    skip_errors=True,
                )
            got = {r["id"]: r["answer"] for r in dp.load(p2, answers=True)}
            self.assertEqual(got, {"x1": "ok-1024", "x2": "ok-1024"})
            err_lines = (Path(folder) / "parallel.jsonl.errors.jsonl").read_text(encoding="utf8").splitlines()
            self.assertEqual(len(err_lines), 1)
            self.assertEqual(json.loads(err_lines[0])["id"], "bad")

            # Transient transport errors retry cleanly with --retries > 0
            p3 = Path(folder) / "retry.jsonl"
            attempts = {"r1": 0}
            def flaky_ask(r, model, base, key, max_tokens=256):
                attempts[r["id"]] += 1
                if attempts[r["id"]] == 1:
                    raise TimeoutError("transient read timeout")
                return {**r, "answer": "recovered"}

            with patch.dict(os.environ, env), patch("data_pipeline.ask", side_effect=flaky_ask), patch("data_pipeline.time.sleep"):
                dp.distill([row(key="r1")], p3, 10, 0.0, 1.0, execute=True, retries=2)
            self.assertEqual(dp.load(p3, answers=True)[0]["answer"], "recovered")
            self.assertEqual(attempts["r1"], 2)

    def test_subject_lora_preview_filtering_and_qwen35_safety(self):
        rows = [
            row(subject="math", key="m1"),
            row(subject="physics", key="p1"),
            {"id": "t1", "subject": "tool", "tool_subject": "math", "question": "q", "answer": "a"},
            {"id": "t2", "subject": "tool", "tool_subject": "physics", "question": "q2", "answer": "a2"},
        ]
        self.assertEqual([r["id"] for r in tsl.filter_subject_rows(rows, "math", include_tool=False)], ["m1"])
        self.assertEqual([r["id"] for r in tsl.filter_subject_rows(rows, "math", include_tool=True)], ["m1", "t1"])

        mods = tsl.safe_target_modules("qwen35", attn_only=False)
        self.assertNotIn("in_proj_qkv", mods)
        self.assertIn("q_proj", mods)
        self.assertIn("down_proj", mods)
        tsl.validate_lora_parameter_names(["model.layers.0.self_attn.q_proj.lora_A.weight"], "qwen35")
        with self.assertRaises(ValueError):
            tsl.validate_lora_parameter_names(["model.layers.0.linear_attn.in_proj_qkv.lora_A.weight"], "qwen35")

        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "lora_out"
            args = tsl.parse(["--bundle", "bundle", "--out", str(out)])
            wf = tsl.plan(args)
            self.assertEqual(wf["mode"], "preview")
            self.assertEqual(wf["family"], "qwen35")
            self.assertEqual(wf["subjects"], ["math", "physics", "chemistry", "biology"])
            self.assertFalse(out.exists())

    def test_export_lora_preview_and_tensor_mismatch(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "math" / "adapter").mkdir(parents=True)
            args = el.parse(["--base-hf", str(root), "--run-root", str(root), "--out", str(root / "exp")])
            wf = el.plan(args)
            self.assertEqual(wf["arch"], "qwen35")
            self.assertEqual(wf["subjects"], ["math"])
            self.assertFalse((root / "exp").exists())

            lora = root / "math-lora-f16.gguf"
            lora.write_bytes(b"GGUF\x03\0\0\0" + bytes(64))
            ta = SimpleNamespace(name="blk.0.attn_q.weight.lora_a", shape=(1024, 8), n_bytes=8, data_offset=16)
            tb = SimpleNamespace(name="blk.0.attn_q.weight.lora_b", shape=(8, 1024), n_bytes=8, data_offset=24)
            fields = {
                "general.type": SimpleNamespace(contents=lambda: "adapter"),
                "adapter.type": SimpleNamespace(contents=lambda: "lora"),
                "general.architecture": SimpleNamespace(contents=lambda: "qwen35"),
            }
            fake = SimpleNamespace(GGUFReader=lambda p: SimpleNamespace(tensors=[ta, tb], fields=fields))
            with patch.dict(sys.modules, {"gguf": fake}):
                info = el.verify_lora_tensors(lora, "qwen35", base_layout={"blk.0.attn_q.weight": (1024, 1024)})
                self.assertEqual(info["ranks"], [8])
                with self.assertRaises(ValueError):
                    el.verify_lora_tensors(lora, "qwen2")
                with self.assertRaises(ValueError):
                    el.verify_lora_tensors(lora, "qwen35", base_layout={"blk.0.attn_q.weight": (2048, 1024)})
                tb_bad = SimpleNamespace(name="blk.0.attn_q.weight.lora_b", shape=(4, 1024), n_bytes=8, data_offset=24)
                fake_bad = SimpleNamespace(GGUFReader=lambda p: SimpleNamespace(tensors=[ta, tb_bad], fields=fields))
                with patch.dict(sys.modules, {"gguf": fake_bad}), self.assertRaises(ValueError):
                    el.verify_lora_tensors(lora, "qwen35")

            calls = []

            class FakeEngine:
                def __init__(self, args, family):
                    self.ctx = "CTX"
                    self.attached = False
                    calls.append(("init", family, args.model))

                def set_lora(self, ctx, fd, scale):
                    calls.append(("set_lora", ctx, fd >= 0, scale))
                    self.attached = fd >= 0
                    return True

                def has_lora(self, ctx):
                    return self.attached

                def close(self, ctx):
                    calls.append(("close", ctx))

            with patch.dict(sys.modules, {"host": SimpleNamespace(Engine=FakeEngine)}):
                el._check_engine_attach(root / "eng.dll", root / "base.gguf", [lora], family="qwen35")
            self.assertEqual(calls[0][0:2], ("init", "qwen35"))
            self.assertIn(("set_lora", "CTX", True, 1.0), calls)
            self.assertIn(("set_lora", "CTX", False, 0.0), calls)
            self.assertEqual(calls[-1], ("close", "CTX"))


if __name__ == "__main__":
    unittest.main()

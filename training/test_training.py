"""Offline tests. No model dependencies or credentials required."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import data_pipeline as dp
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
        self.assertEqual(set(MODELS), {"qwen25", "qwen3", "qwen35", "mnn"})
        self.assertIn("Qwen3.5", MODELS["qwen35"])


if __name__ == "__main__":
    unittest.main()

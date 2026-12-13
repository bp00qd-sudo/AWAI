"""Offline unit tests for tools/pc_certify.py."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pc_certify as pc


class PCCertifyTests(unittest.TestCase):
    def test_discover_flat_and_cmake_layouts(self):
        with tempfile.TemporaryDirectory() as d:
            flat = Path(d) / "flat"
            flat.mkdir()
            (flat / "awaicore.dll").write_bytes(b"core")
            (flat / "awaihost.dll").write_bytes(b"eng")
            c, e = pc.discover_host_binaries(flat)
            self.assertEqual(c.name, "awaicore.dll")
            self.assertEqual(e.name, "awaihost.dll")

            cmake_dir = Path(d) / "cmake"
            (cmake_dir / "core").mkdir(parents=True)
            (cmake_dir / "core" / "libawaicore.so").write_bytes(b"so")
            (cmake_dir / "libawaihost.so").write_bytes(b"so")
            c2, e2 = pc.discover_host_binaries(cmake_dir)
            self.assertEqual(c2.name, "libawaicore.so")
            self.assertEqual(e2.name, "libawaihost.so")

            with self.assertRaises(FileNotFoundError):
                pc.discover_host_binaries(Path(d) / "missing")

    def test_infer_family(self):
        self.assertEqual(pc.infer_family("AWAI-qwen35-pruned-Q4_K_M.gguf"), "qwen35")
        self.assertEqual(pc.infer_family("Qwen3.5-0.8B-Q3_K_M.gguf"), "qwen35")
        self.assertEqual(pc.infer_family("Qwen3-0.6B-Q4_K_M.gguf"), "qwen3")
        self.assertEqual(pc.infer_family("Qwen2.5-0.5B-Instruct-Q4_K_M.gguf"), "qwen25")
        self.assertEqual(pc.infer_family("MNN-Pocket-0.3B-Instruct-Q4_1.gguf"), "mnn")
        self.assertEqual(pc.infer_family("custom.gguf", explicit="qwen35"), "qwen35")
        with self.assertRaises(ValueError):
            pc.infer_family("unknown.gguf")

    def test_watch_rag_gating_helper(self):
        class FakeCore:
            solve = "solve"
            search = "search"

            def call(self, fn, subj, q):
                if fn == "solve":
                    return {"ok": True, "answer": "x = -4"} if "2x+11=3" in q else {"ok": False}
                if "椭圆" in q:
                    return {"ok": True, "answer": "离心率 e = c/a", "hits": [{"bm25": -7.2}]}
                return {"ok": True, "answer": "weak noise", "hits": [{"bm25": -1.5}]}

        c = FakeCore()
        r_solve = pc.build_watch_prompt_input(c, "math", "2x+11=3", use_tools=True, use_knowledge=True)
        self.assertFalse(r_solve["rag_injected"])
        self.assertEqual(r_solve["solved"]["answer"], "x = -4")

        r_weak = pc.build_watch_prompt_input(c, "math", "其他方程", use_tools=True, use_knowledge=True)
        self.assertFalse(r_weak["rag_injected"])
        self.assertEqual(r_weak["user_turn"], "其他方程")

        r_strong = pc.build_watch_prompt_input(c, "math", "求椭圆离心率", use_tools=True, use_knowledge=True)
        self.assertTrue(r_strong["rag_injected"])
        self.assertTrue(r_strong["user_turn"].startswith("题目：求椭圆离心率\n参考知识"))

    def test_cli_parse(self):
        a = pc.parse(["certify", "--host-dir", "h", "--models-dir", "m", "--out", "o"])
        self.assertEqual(a.command, "certify")
        self.assertEqual(a.ctx, 1024)
        self.assertEqual(a.seconds, 300)
        a2 = pc.parse(["certify", "--host-dir", "h", "--model", "a.gguf", "--model", "b.gguf", "--seconds", "450", "--out", "o"])
        self.assertEqual([str(p) for p in a2.model], ["a.gguf", "b.gguf"])
        self.assertEqual(a2.seconds, 450)
        b = pc.parse(["chat", "--host-dir", "h", "--model", "m.gguf", "--no-knowledge", "--question", "2x+11=3"])
        self.assertEqual(b.command, "chat")
        self.assertFalse(b.knowledge)
        self.assertTrue(b.tools)


if __name__ == "__main__":
    unittest.main()

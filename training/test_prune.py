"""Offline stdlib unit tests for training/prune_vocab.py."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "training"))
import prune_vocab as pv


def _synthetic_tokenizer(pair_format=False):
    b2u = pv.gpt2_bytes_to_unicode()
    vocab = {}
    idx = 0
    for b in range(256):
        vocab[b2u[b]] = idx
        idx += 1

    # Add CJK/ASCII merges
    cjk = "数".encode("utf-8")
    p1 = b2u[cjk[0]] + b2u[cjk[1]]
    p2 = p1 + b2u[cjk[2]]
    vocab[p1] = idx
    idx += 1
    vocab[p2] = idx
    idx += 1

    # Add ASCII merges
    vocab["ma"] = idx
    idx += 1
    vocab["math"] = idx
    idx += 1

    # Add unwanted non-CJK/non-ASCII scripts
    for s in ("привет", "مرحبا", "한국", "あいう"):
        raw = s.encode("utf-8")
        tok = "".join(b2u[x] for x in raw)
        vocab[tok] = idx
        idx += 1

    # Fill extra ASCII tokens so total vocab >= 390
    extra = 0
    while idx < 395:
        vocab[f"t{extra}"] = idx
        idx += 1
        extra += 1

    vocab["<|endoftext|>"] = idx
    vocab["<|im_start|>"] = idx + 1
    vocab["<|im_end|>"] = idx + 2

    raw_merges = [
        (b2u[cjk[0]], b2u[cjk[1]]),
        (p1, b2u[cjk[2]]),
        ("m", "a"),
        ("ma", "th"),
    ]
    if pair_format:
        merges = [[l, r] for l, r in raw_merges]
    else:
        merges = [f"{l} {r}" for l, r in raw_merges]

    return {
        "model": {"vocab": vocab, "merges": merges},
        "pre_tokenizer": {"type": "Sequence", "pretokenizers": [{"type": "ByteLevel", "add_prefix_space": False}]},
        "post_processor": {
            "type": "TemplateProcessing",
            "special_tokens": {
                "<|im_start|>": {"id": "<|im_start|>", "ids": [idx + 1], "tokens": ["<|im_start|>"]}
            },
        },
        "added_tokens": [
            {"id": idx, "content": "<|endoftext|>", "special": True},
            {"id": idx + 1, "content": "<|im_start|>", "special": True},
            {"id": idx + 2, "content": "<|im_end|>", "special": True},
        ],
    }


class PruneVocabTests(unittest.TestCase):
    def test_byte_retention_and_utf8_roundtrip(self):
        b2u = pv.gpt2_bytes_to_unicode()
        u2b = pv.unicode_to_bytes()
        self.assertEqual(len(b2u), 256)
        self.assertEqual(len(set(b2u.values())), 256)

        tok_json = _synthetic_tokenizer(pair_format=False)
        kept_ids, old_to_new = pv.select_pruned_vocab(tok_json, target_vocab=384, domain_texts=["数 math"])
        new_tok, pre_sha = pv.rewrite_tokenizer_json(tok_json, kept_ids, old_to_new)
        self.assertEqual(pre_sha, pv.canonical_sha(tok_json["pre_tokenizer"]))

        new_vocab = new_tok["model"]["vocab"]
        for b in range(256):
            self.assertIn(b2u[b], new_vocab)

        sample = "2x+11=3 数 π Ω 🚀"
        merges = pv.parse_merges(new_tok["model"]["merges"])
        ranks = {m: i for i, m in enumerate(merges)}
        pieces = [b2u[b] for b in sample.encode("utf-8")]
        encoded = pv._bpe_encode_piece(pieces, ranks)
        self.assertTrue(all(t in new_vocab for t in encoded))
        decoded = bytes(u2b[ch] for tok in encoded for ch in tok).decode("utf-8")
        self.assertEqual(decoded, sample)

    def test_bpe_closure_both_merge_formats_and_script_pruning(self):
        b2u = pv.gpt2_bytes_to_unicode()
        for pair_fmt in (False, True):
            tok_json = _synthetic_tokenizer(pair_format=pair_fmt)
            kept_ids, old_to_new = pv.select_pruned_vocab(tok_json, target_vocab=384, domain_texts=["数 math"])
            new_tok, _ = pv.rewrite_tokenizer_json(tok_json, kept_ids, old_to_new)
            new_vocab = new_tok["model"]["vocab"]

            cjk = "数".encode("utf-8")
            p1 = b2u[cjk[0]] + b2u[cjk[1]]
            p2 = p1 + b2u[cjk[2]]
            self.assertIn(p2, new_vocab)
            self.assertIn(p1, new_vocab)
            self.assertIn("math", new_vocab)
            self.assertIn("ma", new_vocab)

            for s in ("привет", "مرحبا", "한국", "あいう"):
                bad_tok = "".join(b2u[b] for b in s.encode("utf-8"))
                self.assertNotIn(bad_tok, new_vocab)

    def test_config_and_post_processor_remapping(self):
        tok_json = _synthetic_tokenizer(pair_format=True)
        eos_id = tok_json["added_tokens"][0]["id"]
        im_start = tok_json["added_tokens"][1]["id"]
        im_end = tok_json["added_tokens"][2]["id"]

        kept_ids, old_to_new = pv.select_pruned_vocab(
            tok_json, target_vocab=384, extra_special_ids=[eos_id, im_start, im_end]
        )
        new_tok, _ = pv.rewrite_tokenizer_json(tok_json, kept_ids, old_to_new)
        self.assertEqual(
            new_tok["post_processor"]["special_tokens"]["<|im_start|>"]["ids"],
            [old_to_new[im_start]],
        )

        cfg = {
            "architectures": ["Qwen3_5ForConditionalGeneration"],
            "vocab_size": 500,
            "eos_token_id": [eos_id, im_end],
            "image_token_id": 999999,
            "vision_config": {"depth": 12},
            "text_config": {
                "model_type": "qwen3_5_text",
                "vocab_size": 500,
                "bos_token_id": im_start,
                "eos_token_id": [eos_id, im_end],
                "mtp_num_hidden_layers": 1,
            },
        }
        remapped = pv.remap_config_ids(cfg, old_to_new, strip_vision=True)
        self.assertNotIn("vision_config", remapped)
        self.assertNotIn("text_config", remapped)
        self.assertNotIn("image_token_id", remapped)
        self.assertNotIn("mtp_num_hidden_layers", remapped)
        self.assertEqual(remapped["architectures"], ["Qwen3_5ForCausalLM"])
        self.assertEqual(remapped["model_type"], "qwen3_5_text")
        self.assertEqual(remapped["vocab_size"], len(old_to_new))
        self.assertEqual(remapped["eos_token_id"], [old_to_new[eos_id], old_to_new[im_end]])
        self.assertEqual(remapped["bos_token_id"], old_to_new[im_start])

        tok_cfg = {
            "tokenizer_class": "Qwen2Tokenizer",
            "added_tokens_decoder": {
                str(eos_id): {"content": "<|endoftext|>"},
                "999999": {"content": "<|image_pad|>"},
            },
            "additional_special_tokens": ["<|im_start|>", "<|im_end|>", "<|image_pad|>", "<|audio_pad|>"],
            "extra_special_tokens": {
                "vision_bos_token": "<|im_start|>",
                "audio_token": "<|audio_pad|>",
            },
        }
        kept_contents = set(new_tok["model"]["vocab"]) | {e["content"] for e in new_tok["added_tokens"]}
        remapped_tc = pv.rewrite_tokenizer_config(tok_cfg, old_to_new, kept_contents=kept_contents)
        self.assertEqual(
            remapped_tc["added_tokens_decoder"],
            {str(old_to_new[eos_id]): {"content": "<|endoftext|>"}},
        )
        self.assertEqual(remapped_tc["additional_special_tokens"], ["<|im_start|>", "<|im_end|>"])
        self.assertEqual(remapped_tc["extra_special_tokens"], {"vision_bos_token": "<|im_start|>"})

    def test_weight_shape_validation(self):
        old_to_new = {0: 0, 1: 1, 2: 2, 3: 3}
        pv.validate_pruned_weights({"model.embed_tokens.weight": (4, 16)}, old_to_new, tied=True)
        pv.validate_pruned_weights(
            {"model.embed_tokens.weight": (4, 16), "lm_head.weight": (4, 16)}, old_to_new, tied=False
        )
        with self.assertRaises(ValueError):
            pv.validate_pruned_weights(
                {"model.embed_tokens.weight": (4, 16), "model.visual.patch_embed.weight": (8, 8)},
                old_to_new,
                tied=True,
            )
        with self.assertRaises(ValueError):
            pv.validate_pruned_weights(
                {"model.embed_tokens.weight": (4, 16), "mtp.fc.weight": (16, 16)},
                old_to_new,
                tied=True,
            )
        with self.assertRaises(ValueError):
            pv.validate_pruned_weights({"model.embed_tokens.weight": (4, 16)}, old_to_new, tied=False)
        with self.assertRaises(ValueError):
            pv.validate_pruned_weights({"model.embed_tokens.weight": (8, 16)}, old_to_new, tied=True)

    def test_cli_preview_defaults_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "pruned"
            r = subprocess.run(
                [sys.executable, str(ROOT / "training" / "prune_vocab.py"), "--out", str(out)],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=True,
            )
            info = json.loads(r.stdout)
            self.assertEqual(info["model"], "qwen35")
            self.assertEqual(info["target_vocab"], 49152)
            self.assertTrue(info["strip_vision"])
            self.assertFalse(info["execute"])
            self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()

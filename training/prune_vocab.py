"""Offline domain vocabulary pruning for AWAI edge models."""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path

try:
    from training.smoke import MODELS
except ImportError:
    from smoke import MODELS

DEFAULT_MODEL = "qwen35"
DEFAULT_TARGET_VOCAB = 49152
PIN = "bbad387cf9a58ed19722e3a14ea7bdf35331f067"

GBNF_SEED_TOKENS = (
    '{', '}', '[', ']', ':', ',', '"', '\\', '-', '.', '+', '*', '/', '=', '^', '(', ')',
    'tool', 'args', 'subject', 'math', 'physics', 'chemistry', 'biology', 'expr', 'equation',
    'linear_eq', 'quadratic_eq', 'solve', 'kinematics', 'ohms_law', 'series_parallel',
    'balance_equation', 'molar_mass', 'genetics', 'monohybrid', 'answer', 'unit', 'true', 'false',
    '\\frac', '\\sqrt', '\\pi', '\\theta', '\\Delta', '\\alpha', '\\beta', '\\gamma',
    'sin', 'cos', 'tan', 'log', 'ln', 'exp',
)

_ALLOWED_RANGES = (
    (0x0000, 0x007F),  # Basic ASCII
    (0x00A0, 0x00FF),  # Latin-1 Supplement symbols/units (deg, +- , x, /, mu)
    (0x0370, 0x03FF),  # Greek & Coptic (alpha..omega, Delta, Sigma, Omega)
    (0x2000, 0x206F),  # General punctuation (', ", ..., -)
    (0x2070, 0x209F),  # Superscripts & subscripts (chem/math)
    (0x2100, 0x218F),  # Letterlike & number forms (degC, inf, Roman)
    (0x2190, 0x21FF),  # Arrows (->, <=>)
    (0x2200, 0x22FF),  # Mathematical operators
    (0x2460, 0x24FF),  # Enclosed alphanumerics (question choices (1), (A) etc.)
    (0x25A0, 0x25FF),  # Geometric shapes (triangle, square, circle)
    (0x2700, 0x27BF),  # Dingbats (checkmarks etc.)
    (0x3000, 0x303F),  # CJK symbols and punctuation
    (0x3100, 0x312F),  # Bopomofo
    (0x3400, 0x4DBF),  # CJK Unified Ideographs Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
    (0xFE30, 0xFE4F),  # CJK Compatibility Forms
    (0xFF00, 0xFFEF),  # Halfwidth & Fullwidth Forms
)

_CHUNK_RE = re.compile(r"\s+|\w+|[^\s\w]+", re.UNICODE)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def canonical_sha(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def gpt2_bytes_to_unicode():
    """Return standard GPT-2 / Qwen byte-to-unicode reversible mapping."""
    bs = list(range(ord("!"), ord("~") + 1))
    bs += list(range(ord("¡"), ord("¬") + 1))
    bs += list(range(ord("®"), ord("ÿ") + 1))
    cs = list(bs)
    n = 0
    for b in range(256):
        if b not in bs:
            bs.append(b)
            cs.append(256 + n)
            n += 1
    return {b: chr(c) for b, c in zip(bs, cs)}


def unicode_to_bytes():
    return {v: k for k, v in gpt2_bytes_to_unicode().items()}


def decode_bpe_token(token, u2b=None):
    u2b = u2b or unicode_to_bytes()
    try:
        raw = bytes(u2b[ch] for ch in token)
    except KeyError:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _char_allowed(ch):
    code = ord(ch)
    if ch in ("\n", "\r", "\t"):
        return True
    if any(lo <= code <= hi for lo, hi in _ALLOWED_RANGES):
        return True
    return unicodedata.category(ch) == "Cf" and code in (0x200B, 0x200D)


def is_allowed_token(token, u2b=None, special_tokens=()):
    """Keep CJK/ASCII/Math/Greek/Chemistry tokens; drop unrelated scripts."""
    if token in special_tokens:
        return True
    u2b = u2b or unicode_to_bytes()
    if len(token) == 1 and token in u2b:
        return True
    text = decode_bpe_token(token, u2b)
    if text is None or not text:
        return False
    return all(_char_allowed(ch) for ch in text)


def parse_merges(raw_merges):
    """Parse tokenizer.json model.merges accepting either 'a b' or ['a', 'b']."""
    pairs = []
    for item in raw_merges or ():
        if isinstance(item, str):
            parts = item.split(" ")
            if len(parts) != 2:
                raise ValueError(f"非法 BPE merge 字符串: {item!r}")
            pairs.append((parts[0], parts[1]))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            pairs.append((str(item[0]), str(item[1])))
        else:
            raise ValueError(f"不支持的 BPE merge 格式: {item!r}")
    return pairs


def bpe_merge_closure(kept_tokens, vocab, raw_merges):
    """Expand kept_tokens so every merge parent of any kept token is also kept."""
    pairs = parse_merges(raw_merges)
    by_result = {}
    for left, right in pairs:
        if left in vocab and right in vocab:
            by_result.setdefault(left + right, []).append((left, right))
    closed = {t for t in kept_tokens if t in vocab}
    queue = list(closed)
    while queue:
        cur = queue.pop()
        for left, right in by_result.get(cur, ()):
            for part in (left, right):
                if part not in closed:
                    closed.add(part)
                    queue.append(part)
    return closed


def _bpe_encode_piece(piece_tokens, bpe_ranks):
    word = list(piece_tokens)
    while len(word) > 1:
        best_pair = None
        best_rank = None
        for i in range(len(word) - 1):
            pair = (word[i], word[i + 1])
            rank = bpe_ranks.get(pair)
            if rank is not None and (best_rank is None or rank < best_rank):
                best_rank = rank
                best_pair = pair
        if best_pair is None:
            break
        merged = []
        i = 0
        while i < len(word):
            if i < len(word) - 1 and (word[i], word[i + 1]) == best_pair:
                merged.append(best_pair[0] + best_pair[1])
                i += 2
            else:
                merged.append(word[i])
                i += 1
        word = merged
    return word


def collect_corpus_tokens(texts, vocab, merges, b2u):
    """Tokenize domain texts in pure stdlib Python using tokenizer.json BPE merges."""
    bpe_ranks = {pair: idx for idx, pair in enumerate(merges)}
    hits = set()
    for text in texts:
        if not text:
            continue
        for chunk in _CHUNK_RE.findall(text):
            bpe_chars = [b2u[b] for b in chunk.encode("utf-8") if b in b2u]
            if not bpe_chars:
                continue
            for tok in _bpe_encode_piece(bpe_chars, bpe_ranks):
                if tok in vocab:
                    hits.add(tok)
    return hits


def default_domain_texts(root=Path("."), extra_corpus=None):
    texts = list(GBNF_SEED_TOKENS)
    cards = root / "knowledge" / "cards.tsv"
    if cards.exists():
        for line in cards.read_text(encoding="utf-8").splitlines()[1:]:
            cols = line.split("\t")
            if len(cols) >= 4:
                texts.append(" ".join(cols[:4]))
    bench = root / "models" / "benchmark.json"
    if bench.exists():
        items = json.loads(bench.read_text(encoding="utf-8"))
        for row in items:
            texts.append(row.get("prompt", ""))
    if extra_corpus:
        p = Path(extra_corpus)
        if not p.exists():
            raise ValueError(f"语料文件不存在: {p}")
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("{"):
                try:
                    row = json.loads(line)
                    texts.append(f"{row.get('question', '')}\n{row.get('answer', '')}")
                    continue
                except json.JSONDecodeError:
                    pass
            texts.append(line)
    return texts


def _merged_vocab(tok_json):
    vocab = dict(tok_json["model"]["vocab"])
    added = {}
    for entry in tok_json.get("added_tokens", ()):
        tok = entry["content"]
        tid = int(entry["id"])
        vocab.setdefault(tok, tid)
        added[tok] = tid
    return vocab, added


def select_pruned_vocab(
    tok_json,
    target_vocab=DEFAULT_TARGET_VOCAB,
    domain_texts=(),
    extra_special_ids=(),
):
    """Select <=target_vocab BPE-closed domain tokens preserving all 256 bytes and added_tokens."""
    if target_vocab <= 0 or target_vocab % 128 != 0:
        raise ValueError(f"target_vocab 必须是 128 的正整数倍: {target_vocab}")
    vocab, added = _merged_vocab(tok_json)
    id_to_tok = {int(tid): tok for tok, tid in vocab.items()}
    b2u = gpt2_bytes_to_unicode()
    u2b = {v: k for k, v in b2u.items()}
    merges = parse_merges(tok_json["model"].get("merges"))

    # Build merge reverse index once for O(1) amortized delta closure across all steps.
    by_result = {}
    for left, right in merges:
        if left in vocab and right in vocab:
            by_result.setdefault(left + right, []).append((left, right))

    def _expand_delta(seeds, kept_set):
        delta = []
        seen_d = set()
        stack = [s for s in seeds if s in vocab and s not in kept_set]
        while stack:
            cur = stack.pop()
            if cur in kept_set or cur in seen_d:
                continue
            seen_d.add(cur)
            delta.append(cur)
            for left, right in by_result.get(cur, ()):
                stack.append(left)
                stack.append(right)
        return delta

    # 1. Forced tokens: all 256 byte tokens + all added_tokens + config special IDs
    forced = set(added.keys())
    for b_tok in b2u.values():
        if b_tok in vocab:
            forced.add(b_tok)
    for sid in extra_special_ids:
        if sid is not None and int(sid) in id_to_tok:
            forced.add(id_to_tok[int(sid)])

    kept = set(_expand_delta(forced, set()))
    if len(kept) > target_vocab:
        raise ValueError(f"强制保留词表大小 ({len(kept)}) 超过目标上限 {target_vocab}")

    # 2. Domain tokens (knowledge cards, GBNF, benchmark prompts, optional corpus)
    domain_hits = collect_corpus_tokens(domain_texts, vocab, merges, b2u)
    ordered_domain = sorted(domain_hits, key=lambda t: vocab[t])
    for tok in ordered_domain:
        if tok in kept:
            continue
        delta = _expand_delta((tok,), kept)
        if len(kept) + len(delta) <= target_vocab:
            kept.update(delta)

    # 3. Greedy fill from remaining allowed tokens (ascending original ID ~= higher BPE freq)
    if len(kept) < target_vocab:
        special_set = set(added.keys())
        by_id = sorted(vocab.items(), key=lambda kv: kv[1])
        for tok, _ in by_id:
            if len(kept) >= target_vocab:
                break
            if tok in kept or not is_allowed_token(tok, u2b, special_set):
                continue
            delta = _expand_delta((tok,), kept)
            if len(kept) + len(delta) <= target_vocab:
                kept.update(delta)

    kept_ids = sorted(vocab[t] for t in kept)
    old_to_new = {old_id: new_id for new_id, old_id in enumerate(kept_ids)}
    return kept_ids, old_to_new


def _remap_post_processor(node, old_to_new):
    if isinstance(node, dict):
        if "ids" in node and isinstance(node["ids"], list) and all(isinstance(x, int) for x in node["ids"]):
            node = dict(node)
            node["ids"] = [old_to_new[x] for x in node["ids"] if x in old_to_new]
        return {k: _remap_post_processor(v, old_to_new) for k, v in node.items()}
    if isinstance(node, list):
        return [_remap_post_processor(v, old_to_new) for v in node]
    return node


def rewrite_tokenizer_json(tok_json, kept_ids, old_to_new):
    """Return a clean rewritten tokenizer.json dict and original pre_tokenizer sha256."""
    new_tok = json.loads(json.dumps(tok_json))
    kept_set = set(kept_ids)
    orig_vocab = tok_json["model"]["vocab"]
    new_vocab = {
        tok: old_to_new[int(tid)]
        for tok, tid in sorted(orig_vocab.items(), key=lambda kv: int(kv[1]))
        if int(tid) in kept_set
    }
    new_tok["model"]["vocab"] = new_vocab

    raw_merges = tok_json["model"].get("merges", [])
    kept_merges = []
    for item in raw_merges:
        if isinstance(item, str):
            left, right = item.split(" ")
        else:
            left, right = str(item[0]), str(item[1])
        if left in new_vocab and right in new_vocab and (left + right) in new_vocab:
            kept_merges.append(item)
    new_tok["model"]["merges"] = kept_merges

    new_added = []
    for entry in tok_json.get("added_tokens", ()):
        oid = int(entry["id"])
        if oid in old_to_new:
            item = dict(entry)
            item["id"] = old_to_new[oid]
            new_added.append(item)
    new_tok["added_tokens"] = sorted(new_added, key=lambda e: e["id"])

    if "post_processor" in new_tok and new_tok["post_processor"] is not None:
        new_tok["post_processor"] = _remap_post_processor(new_tok["post_processor"], old_to_new)

    pre_sha = canonical_sha(tok_json.get("pre_tokenizer"))
    return new_tok, pre_sha


def rewrite_tokenizer_config(tok_cfg, old_to_new, kept_contents=None):
    """Remap added_tokens_decoder keys and drop pruned special tokens."""
    out = json.loads(json.dumps(tok_cfg))
    decoder = out.get("added_tokens_decoder")
    if isinstance(decoder, dict):
        remapped = {}
        for k, v in decoder.items():
            try:
                oid = int(k)
            except (TypeError, ValueError):
                continue
            if oid in old_to_new:
                remapped[str(old_to_new[oid])] = v
        out["added_tokens_decoder"] = dict(sorted(remapped.items(), key=lambda kv: int(kv[0])))
    if kept_contents is not None:
        if isinstance(out.get("additional_special_tokens"), list):
            out["additional_special_tokens"] = [
                t for t in out["additional_special_tokens"] if t in kept_contents
            ]
        extra = out.get("extra_special_tokens")
        if isinstance(extra, dict):
            out["extra_special_tokens"] = {
                k: v for k, v in extra.items() if v in kept_contents
            }
        elif isinstance(extra, list):
            out["extra_special_tokens"] = [t for t in extra if t in kept_contents]
    return out


def _remap_id_field(val, old_to_new, field_name):
    if val is None:
        return None
    if isinstance(val, int):
        if val not in old_to_new:
            raise ValueError(f"{field_name} ({val}) 未保留在裁剪词表中")
        return old_to_new[val]
    if isinstance(val, list):
        mapped = []
        for x in val:
            if int(x) not in old_to_new:
                raise ValueError(f"{field_name} 中的 ID ({x}) 未保留在裁剪词表中")
            mapped.append(old_to_new[int(x)])
        return mapped
    return val


def remap_config_ids(cfg, old_to_new, strip_vision=False):
    """Remap vocab_size and special token IDs in HF config.json / generation_config.json."""
    out = json.loads(json.dumps(cfg))
    if strip_vision and isinstance(out.get("text_config"), dict):
        tc = json.loads(json.dumps(out["text_config"]))
        for inherit_key in ("transformers_version", "tie_word_embeddings"):
            if inherit_key in out and inherit_key not in tc:
                tc[inherit_key] = out[inherit_key]
        out = tc
        out["architectures"] = ["Qwen3_5ForCausalLM"]
    out["vocab_size"] = len(old_to_new)
    for key in ("bos_token_id", "eos_token_id", "pad_token_id", "unk_token_id", "decoder_start_token_id"):
        if key in out:
            out[key] = _remap_id_field(out[key], old_to_new, key)
    if isinstance(out.get("text_config"), dict):
        tc = out["text_config"]
        tc["vocab_size"] = len(old_to_new)
        for key in ("bos_token_id", "eos_token_id", "pad_token_id", "unk_token_id", "decoder_start_token_id"):
            if key in tc:
                tc[key] = _remap_id_field(tc[key], old_to_new, f"text_config.{key}")
    if strip_vision:
        for drop in (
            "vision_config",
            "image_token_id",
            "video_token_id",
            "vision_start_token_id",
            "vision_end_token_id",
            "mtp_num_hidden_layers",
            "mtp_use_dedicated_embeddings",
        ):
            out.pop(drop, None)
    return out


def _collect_config_special_ids(cfg):
    ids = []
    sources = [cfg]
    if isinstance(cfg.get("text_config"), dict):
        sources.append(cfg["text_config"])
    for src in sources:
        for key in ("bos_token_id", "eos_token_id", "pad_token_id", "unk_token_id", "decoder_start_token_id"):
            val = src.get(key)
            if isinstance(val, int):
                ids.append(val)
            elif isinstance(val, list):
                ids.extend(int(x) for x in val)
    return ids


def validate_pruned_weights(shapes, old_to_new, tied=True):
    """Verify pruned weight shapes have zero visual/MTP tensors and matched vocab rows."""
    target = len(old_to_new)
    for name in shapes:
        if "visual." in name:
            raise ValueError(f"裁剪权重中仍包含视觉权重: {name}")
        if name.startswith("mtp.") or name.startswith("model.mtp."):
            raise ValueError(f"裁剪权重中仍包含 MTP 权重: {name}")
    embed_keys = [k for k in shapes if k.endswith("embed_tokens.weight")]
    if not embed_keys:
        raise ValueError("缺少 embed_tokens.weight")
    for k in embed_keys:
        if int(shapes[k][0]) != target:
            raise ValueError(f"{k} 行数 {shapes[k][0]} != 目标词表大小 {target}")
    lm_keys = [k for k in shapes if k == "lm_head.weight" or k.endswith(".lm_head.weight")]
    for k in lm_keys:
        if int(shapes[k][0]) != target:
            raise ValueError(f"{k} 行数 {shapes[k][0]} != 目标词表大小 {target}")
    if not tied and not lm_keys:
        raise ValueError("非绑定词嵌入模型缺少 lm_head.weight")


def _detect_tokenizer_pre(llama_dir, src_dir, model_key="qwen35"):
    if llama_dir and Path(llama_dir, "convert_hf_to_gguf.py").exists():
        import sys
        from types import SimpleNamespace

        resolved = Path(llama_dir).resolve()
        for p in (str(resolved / "gguf-py"), str(resolved)):
            if p not in sys.path:
                sys.path.insert(0, p)
        from transformers import AutoTokenizer
        from conversion.base import TextModel

        tok = AutoTokenizer.from_pretrained(str(src_dir), trust_remote_code=True)
        return TextModel.get_vocab_base_pre(SimpleNamespace(dir_model=Path(src_dir)), tok)
    return "qwen35" if model_key == "qwen35" else "qwen2"


def _resolve_source_dir(args):
    if args.base_dir:
        src = Path(args.base_dir).resolve()
        if not src.exists():
            raise ValueError(f"本地模型目录不存在: {src}")
        return src, args.revision or "local"
    from huggingface_hub import snapshot_download
    repo = MODELS[args.model]
    rev = args.revision
    src = Path(snapshot_download(repo, revision=rev))
    return src, rev or "main"


def _slice_hf_weights(src_dir, out_dir, kept_ids, old_to_new, strip_vision=False, tied=True):
    import torch
    from safetensors.torch import load_file, save_file

    idx_tensor = torch.tensor(kept_ids, dtype=torch.long)
    index_path = src_dir / "model.safetensors.index.json"
    single_path = src_dir / "model.safetensors"
    shard_files = []
    if index_path.exists():
        index = json.loads(index_path.read_text(encoding="utf-8"))
        shard_files = sorted(set(index["weight_map"].values()))
    elif single_path.exists():
        shard_files = ["model.safetensors"]
    else:
        raise ValueError(f"{src_dir} 中缺少 model.safetensors（请使用 safetensors 权重）")

    new_weight_map = {}
    shapes = {}
    stripped = []
    out_shards = []
    for shard in shard_files:
        tensors = load_file(str(src_dir / shard), device="cpu")
        kept_tensors = {}
        for k, v in tensors.items():
            if strip_vision and ("visual." in k or k.startswith("mtp.") or k.startswith("model.mtp.")):
                stripped.append(k)
                continue
            if strip_vision and k.startswith("model.language_model."):
                k = "model." + k[len("model.language_model."):]
            if k.endswith("embed_tokens.weight") or k == "lm_head.weight" or k.endswith(".lm_head.weight"):
                v = v[idx_tensor].contiguous()
            kept_tensors[k] = v
            shapes[k] = tuple(v.shape)
            new_weight_map[k] = shard
        if kept_tensors:
            save_file(kept_tensors, str(out_dir / shard), metadata={"format": "pt"})
            out_shards.append(shard)

    if index_path.exists():
        new_index = {
            "metadata": {"total_size": sum((out_dir / s).stat().st_size for s in out_shards)},
            "weight_map": new_weight_map,
        }
        (out_dir / "model.safetensors.index.json").write_text(
            json.dumps(new_index, indent=2), encoding="utf-8"
        )
    validate_pruned_weights(shapes, old_to_new, tied=tied)
    return shapes, stripped


def plan(args):
    return {
        "model": args.model,
        "repo": MODELS[args.model],
        "base_dir": str(args.base_dir) if args.base_dir else None,
        "revision": args.revision or ("local" if args.base_dir else "main"),
        "target_vocab": args.target_vocab,
        "corpus": str(args.corpus) if args.corpus else None,
        "llama_dir": str(args.llama) if args.llama else None,
        "out": str(args.out),
        "strip_vision": args.model == "qwen35",
        "execute": bool(args.execute),
    }


def execute(args, root=Path(".")):
    src_dir, resolved_rev = _resolve_source_dir(args)
    tok_path = src_dir / "tokenizer.json"
    cfg_path = src_dir / "config.json"
    if not tok_path.exists() or not cfg_path.exists():
        raise ValueError(f"{src_dir} 缺少 tokenizer.json 或 config.json")

    tok_json = json.loads(tok_path.read_text(encoding="utf-8"))
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    gen_path = src_dir / "generation_config.json"
    gen_cfg = json.loads(gen_path.read_text(encoding="utf-8")) if gen_path.exists() else None

    extra_ids = _collect_config_special_ids(cfg)
    if gen_cfg:
        extra_ids.extend(_collect_config_special_ids(gen_cfg))

    domain_texts = default_domain_texts(root=root, extra_corpus=args.corpus)
    kept_ids, old_to_new = select_pruned_vocab(
        tok_json, target_vocab=args.target_vocab, domain_texts=domain_texts, extra_special_ids=extra_ids
    )
    new_tok, pre_sha = rewrite_tokenizer_json(tok_json, kept_ids, old_to_new)

    strip_vision = args.model == "qwen35"
    new_cfg = remap_config_ids(cfg, old_to_new, strip_vision=strip_vision)
    tied = bool(new_cfg.get("tie_word_embeddings", new_cfg.get("text_config", {}).get("tie_word_embeddings", False)))

    tokenizer_pre = _detect_tokenizer_pre(args.llama, src_dir, model_key=args.model)

    out_dir = Path(args.out).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    kept_contents = set(new_tok["model"]["vocab"]) | {e["content"] for e in new_tok.get("added_tokens", ())}
    tok_cfg_path = src_dir / "tokenizer_config.json"
    if tok_cfg_path.exists():
        tok_cfg = json.loads(tok_cfg_path.read_text(encoding="utf-8"))
        new_tok_cfg = rewrite_tokenizer_config(tok_cfg, old_to_new, kept_contents=kept_contents)
        (out_dir / "tokenizer_config.json").write_text(
            json.dumps(new_tok_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    for meta in ("special_tokens_map.json", "chat_template.jinja"):
        if (src_dir / meta).exists():
            shutil.copy2(src_dir / meta, out_dir / meta)

    (out_dir / "tokenizer.json").write_text(
        json.dumps(new_tok, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out_dir / "config.json").write_text(
        json.dumps(new_cfg, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if gen_cfg:
        new_gen = remap_config_ids(gen_cfg, old_to_new, strip_vision=False)
        (out_dir / "generation_config.json").write_text(
            json.dumps(new_gen, ensure_ascii=False, indent=2), encoding="utf-8"
        )

    from transformers import AutoTokenizer

    check_tok = AutoTokenizer.from_pretrained(str(out_dir), trust_remote_code=False)
    max_tok_id = max(check_tok.vocab.values())
    if max_tok_id >= len(kept_ids):
        raise ValueError(
            f"裁剪后 tokenizer ID 越界: max_id={max_tok_id}, len(vocab)={len(check_tok.vocab)}, kept={len(kept_ids)}"
        )

    shapes, stripped = _slice_hf_weights(
        src_dir, out_dir, kept_ids, old_to_new, strip_vision=strip_vision, tied=tied
    )
    orig_vocab_size = len(_merged_vocab(tok_json)[0])
    manifest = {
        "family": args.model,
        "repo": MODELS[args.model],
        "source_revision": resolved_rev,
        "original_vocab_size": orig_vocab_size,
        "pruned_vocab_size": len(kept_ids),
        "tokenizer_pre": tokenizer_pre,
        "pre_tokenizer_sha256": pre_sha,
        "stripped_visual_keys": len(stripped),
        "tied_embeddings": tied,
        "tokenizer_sha256": sha(out_dir / "tokenizer.json"),
        "config_sha256": sha(out_dir / "config.json"),
    }
    (out_dir / "prune_manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def parse(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--model", choices=list(MODELS), default=DEFAULT_MODEL)
    p.add_argument("--base-dir", type=Path, help="local HF model directory")
    p.add_argument("--revision", help="HF commit revision")
    p.add_argument("--target-vocab", type=int, default=DEFAULT_TARGET_VOCAB)
    p.add_argument("--corpus", type=Path, help="optional extra JSONL/text corpus")
    p.add_argument("--llama", type=Path, help="optional llama.cpp dir to detect tokenizer.ggml.pre")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--execute", action="store_true")
    return p.parse_args(argv)


def main(argv=None):
    args = parse(argv)
    result = execute(args) if args.execute else plan(args)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

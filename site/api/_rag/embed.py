"""Sentence embeddings for ScholarSpace hybrid search: bge-small-en-v1.5 (384 numbers per text) on the CPU.

The model is the int8-quantized ONNX export of BAAI/bge-small-en-v1.5 (Xenova/bge-small-en-v1.5, 34 MB). It runs
with onnxruntime, so the same file works in the nightly build, in the Vercel function and in the Java API.

  tokenize(text, vocab, limit)  BERT-uncased WordPiece, identical to the model's tokenizer.json (pure Python)
  Encoder(model_dir)            .passages(texts) and .query(text) -> L2-normalised float32 vectors
  download_model(model_dir)     fetch the two model files from Hugging Face (public, no key)

Questions get bge's instruction prefix (QUERY_PREFIX); passages do not. A text's vector is the model's [CLS]
output, normalised, as bge recommends. Passages are cut to 256 tokens, questions to 64.
"""
import json
import os
import struct
import unicodedata

UNK = "[UNK]"
MAX_WORD = 100          # longer "words" become [UNK], like the original tokenizer
PASSAGE_TOKENS = 256
QUERY_TOKENS = 64
DIM = 384
MODEL_REPO = "Xenova/bge-small-en-v1.5"
MODEL_FILES = {"model.onnx": "onnx/model_quantized.onnx", "tokenizer.json": "tokenizer.json"}
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


# ---------- tokenizer ----------

def _is_punct(ch):
    cp = ord(ch)
    if 33 <= cp <= 47 or 58 <= cp <= 64 or 91 <= cp <= 96 or 123 <= cp <= 126:
        return True
    return unicodedata.category(ch).startswith("P")


def _is_cjk(cp):
    return (0x4E00 <= cp <= 0x9FFF or 0x3400 <= cp <= 0x4DBF or 0x20000 <= cp <= 0x2A6DF or 0x2A700 <= cp <= 0x2B73F
            or 0x2B740 <= cp <= 0x2B81F or 0x2B820 <= cp <= 0x2CEAF or 0xF900 <= cp <= 0xFAFF or 0x2F800 <= cp <= 0x2FA1F)


def normalize(text):
    """BertNormalizer(clean_text, handle_chinese_chars, lowercase, strip accents)."""
    out = []
    for ch in text:
        cp = ord(ch)
        if cp == 0 or cp == 0xFFFD:
            continue
        cat = unicodedata.category(ch)
        if ch in "\t\n\r" or cat == "Zs":
            out.append(" ")
        elif cat in ("Cc", "Cf", "Cn", "Co"):  # control, format, unassigned, private use (PDF bullet glyphs)
            continue
        elif _is_cjk(cp):
            out.append(" " + ch + " ")
        else:
            out.append(ch)
    text = unicodedata.normalize("NFD", "".join(out).lower())
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


def words(text):
    """BertPreTokenizer: split on whitespace, and every punctuation mark is its own word."""
    out = []
    for chunk in normalize(text).split():
        cur = ""
        for ch in chunk:
            if _is_punct(ch):
                if cur:
                    out.append(cur)
                    cur = ""
                out.append(ch)
            else:
                cur += ch
        if cur:
            out.append(cur)
    return out


def wordpiece(word, vocab):
    if len(word) > MAX_WORD:
        return [UNK]
    pieces, start = [], 0
    while start < len(word):
        end, piece = len(word), None
        while start < end:
            sub = word[start:end] if start == 0 else "##" + word[start:end]
            if sub in vocab:
                piece = sub
                break
            end -= 1
        if piece is None:
            return [UNK]
        pieces.append(piece)
        start = end
    return pieces


def tokenize(text, vocab, limit=PASSAGE_TOKENS):
    """Token strings of text, at most `limit`."""
    out = []
    for w in words(text):
        out += wordpiece(w, vocab)
        if len(out) >= limit:
            return out[:limit]
    return out


def input_ids(text, vocab, limit):
    """[CLS] tokens [SEP] as vocabulary ids, at most `limit` ids in all."""
    return [vocab["[CLS]"]] + [vocab[t] for t in tokenize(text, vocab, limit - 2)] + [vocab["[SEP]"]]


# ---------- model ----------

class Encoder:
    """bge-small-en-v1.5 on onnxruntime. Needs numpy and onnxruntime."""

    def __init__(self, model_dir, threads=None):
        import numpy as np
        import onnxruntime as ort
        self.np = np
        self.vocab = json.load(open(os.path.join(model_dir, "tokenizer.json"), encoding="utf8"))["model"]["vocab"]
        opts = ort.SessionOptions()
        if threads:
            opts.intra_op_num_threads = threads
        self.session = ort.InferenceSession(os.path.join(model_dir, "model.onnx"), opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def _run(self, id_lists):
        np = self.np
        width = max(len(ids) for ids in id_lists)
        ids = np.zeros((len(id_lists), width), dtype=np.int64)
        mask = np.zeros_like(ids)
        for i, row in enumerate(id_lists):
            ids[i, :len(row)] = row
            mask[i, :len(row)] = 1
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in self.inputs:
            feed["token_type_ids"] = np.zeros_like(ids)
        cls = self.session.run(None, feed)[0][:, 0]
        return (cls / np.linalg.norm(cls, axis=1, keepdims=True)).astype(np.float32)

    def passages(self, texts, batch=64):
        """float32 [len(texts) x DIM]; texts of similar length are run together for speed."""
        np = self.np
        out = np.zeros((len(texts), DIM), dtype=np.float32)
        ids = [input_ids(t, self.vocab, PASSAGE_TOKENS) for t in texts]
        order = sorted(range(len(texts)), key=lambda i: len(ids[i]))
        for start in range(0, len(order), batch):
            part = order[start:start + batch]
            out[part] = self._run([ids[i] for i in part])
        return out

    def query(self, text):
        return self._run([input_ids(QUERY_PREFIX + text, self.vocab, QUERY_TOKENS)])[0]


def has_model(model_dir):
    return all(os.path.exists(os.path.join(model_dir, name)) for name in MODEL_FILES)


def download_model(model_dir, timeout=120):
    """Fetch the model files from Hugging Face (public, no key) unless they are already there."""
    import urllib.request
    os.makedirs(model_dir, exist_ok=True)
    for name, remote in MODEL_FILES.items():
        path = os.path.join(model_dir, name)
        if not os.path.exists(path):
            url = f"https://huggingface.co/{MODEL_REPO}/resolve/main/{remote}"
            with urllib.request.urlopen(url, timeout=timeout) as r, open(path + ".part", "wb") as f:
                while True:
                    block = r.read(1 << 20)
                    if not block:
                        break
                    f.write(block)
            os.replace(path + ".part", path)
    return model_dir


# ---------- compact storage: int8 values + one float32 scale per vector ----------

def quantize_matrix(mat):
    """(int8 matrix, float32 scales) for a float matrix of unit vectors."""
    np = __import__("numpy")
    scales = np.abs(mat).max(axis=1) / 127.0
    scales[scales == 0] = 1.0
    return np.round(mat / scales[:, None]).astype(np.int8), scales.astype(np.float32)


def quantize(vec):
    """float vector -> bytes: one float32 scale + int8 values."""
    m = max((abs(x) for x in vec), default=0.0) or 1.0
    scale = m / 127.0
    return struct.pack("<f", scale) + bytes((round(x / scale) & 0xFF) for x in vec)


def dequantize(blob):
    scale = struct.unpack_from("<f", blob)[0]
    return [(b - 256 if b > 127 else b) * scale for b in blob[4:]]

"""Offline MiniLM for one verified MCM topic. Only model weights are cached."""
from functools import lru_cache
from hashlib import sha256
from itertools import islice
import logging
from pathlib import Path


MODEL = 'sentence-transformers/all-MiniLM-L6-v2'
REVISION = '1110a243fdf4706b3f48f1d95db1a4f5529b4d41'
DIRECTORY = Path(__file__).resolve().parents[1] / '.cache' / 'qms-minilm' / REVISION
FILES = {
    'tokenizer.json': 'be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037',
    'model.onnx': '6fd5d72fe4589f189f8ebc006442dbb529bb7ce38f8082112682524616046452',
}
# Retrieval cutoff only. Never used as an assessment or KSB score.
MIN_SIMILARITY = 0.45


def verify(name, data):
    if sha256(data).hexdigest() != FILES[name]:
        raise ValueError('Unexpected MiniLM file checksum')
    return data


@lru_cache(maxsize=1)
def encoder():
    if not DIRECTORY.exists():
        logging.getLogger(__name__).warning(
            'MiniLM not installed. MCM retrieval uses lexical, KSB concept and graph channels only.')
        return None
    # A partial installation or checksum failure must not silently downgrade a run.
    import numpy as np
    import onnxruntime as ort
    from tokenizers import Tokenizer

    def read(name):
        return verify(name, (DIRECTORY / name).read_bytes())

    tokenizer = Tokenizer.from_str(read('tokenizer.json').decode('utf-8'))
    tokenizer.no_padding()
    tokenizer.enable_truncation(max_length=256, stride=24)
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    session = ort.InferenceSession(read('model.onnx'), options, providers=['CPUExecutionProvider'])

    def windows(texts):
        for i, text in enumerate(texts):
            encoded = tokenizer.encode(text)
            yield i, encoded.ids
            for part in encoded.overflowing:
                yield i, part.ids

    def encode(texts):
        parts = windows(texts)
        while batch := list(islice(parts, 8)):
            ids = np.zeros((len(batch), max(len(seq) for _, seq in batch)), dtype=np.int64)
            mask = np.zeros_like(ids)
            for row, (_, seq) in enumerate(batch):
                ids[row, :len(seq)] = seq
                mask[row, :len(seq)] = 1
            hidden, = session.run(['last_hidden_state'], {
                'input_ids': ids, 'attention_mask': mask, 'token_type_ids': np.zeros_like(ids)})
            # Attention-masked mean pooling, then L2 normalisation for cosine similarity.
            pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            lengths = np.linalg.norm(pooled, axis=1, keepdims=True)
            if not np.isfinite(lengths).all() or (lengths == 0).any():
                raise ValueError('Invalid MiniLM embedding')
            yield [i for i, _ in batch], pooled / lengths

    return encode


def similarities(query, documents):
    """Score the strongest matching windows. No remote provider or vector store."""
    if not query or not documents:
        return None
    encode = encoder()
    if encode is None:
        return None
    import numpy as np

    focus = np.concatenate([vectors for _, vectors in encode(query)])
    scores = [0.] * len(documents)
    for indices, vectors in encode(documents):
        best = (vectors @ focus.T).max(axis=1)
        for index, value in zip(indices, best):
            if value >= MIN_SIMILARITY:
                scores[index] = max(scores[index], round(float(value), 6))
    return scores

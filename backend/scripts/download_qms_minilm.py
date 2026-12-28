"""One-time install from backend: python scripts/download_qms_minilm.py.

Requires numpy and onnxruntime from requirements.txt plus requirements-qms.txt.
No Django setup, database access, student input or automatic runtime downloads.
"""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from qms_api.hub_embeddings import DIRECTORY, FILES, MODEL, REVISION, encoder, similarities, verify


def install():
    DIRECTORY.parent.mkdir(parents=True, exist_ok=True)
    if not DIRECTORY.exists():
        with TemporaryDirectory(dir=DIRECTORY.parent) as tmp:
            for name in FILES:
                remote = 'onnx/model.onnx' if name == 'model.onnx' else name
                url = f'https://huggingface.co/{MODEL}/resolve/{REVISION}/{remote}'
                with urlopen(url, timeout=120) as response:
                    Path(tmp, name).write_bytes(verify(name, response.read(91_000_000)))
            Path(tmp).rename(DIRECTORY)
    encode = encoder()
    _, vectors = next(encode(['Synthetic curriculum check']))
    if vectors.shape != (1, 384):
        raise ValueError('Unexpected MiniLM vector dimensions')
    relevant, unrelated = similarities(['Reduce staff turnover'],
                                        ['Employee retention strategies', 'Food storage'])
    if not relevant or unrelated:
        raise ValueError('MiniLM offline semantic check failed')
    print(f'Verified {MODEL} at {REVISION} on CPU.')


if __name__ == '__main__':
    install()

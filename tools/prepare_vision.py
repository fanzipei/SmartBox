"""Prepare the offline TinyCLIP assets used by the Windows build."""
import hashlib
import shutil
import urllib.request
from pathlib import Path

import numpy as np
from onnx.utils import extract_model
from tokenizers import Tokenizer

from smartbox.visual_model import PROMPTS, cpu_session


SOURCE = ('https://huggingface.co/onnx-community/TinyCLIP-ViT-40M-32-Text-19M-LAION400M-ONNX'
          '/resolve/737108a175dc6c043d9e64cf738baa91a272f7cb')
LICENSE = 'https://raw.githubusercontent.com/wkcn/TinyCLIP/main/LICENSE'
ROOT = Path(__file__).resolve().parents[1] / 'build'


def fetch(url, path, sha256):
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
        return
    with urllib.request.urlopen(url, timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != sha256:
        raise ValueError(f'Unexpected SHA256 for {path.name}')
    path.write_bytes(content)


def main():
    cache = ROOT / 'tiny40'
    output = ROOT / 'vision' / 'runtime'
    cache.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    model = cache / 'model_quantized.onnx'
    tokenizer_path = cache / 'tokenizer.json'
    fetch(SOURCE + '/onnx/model_quantized.onnx', model,
          '5e9390262b0eb80caec3eb878acc8b77e116570a2d3b8ea4a59d13029d6f3329')
    fetch(SOURCE + '/tokenizer.json', tokenizer_path,
          '6d9109cc838977f3ca94a379eec36aecc7c807e1785cd729660ca2fc0171fb35')
    extract_model(str(model), str(output / 'image.onnx'), ['pixel_values'], ['image_embeds'])
    text_model = cache / 'text.onnx'
    extract_model(str(model), str(text_model), ['input_ids', 'attention_mask'], ['text_embeds'])
    tokenizer = Tokenizer.from_file(str(tokenizer_path))
    tokenizer.enable_padding(pad_id=49407, pad_token='<|endoftext|>')
    session = cpu_session(text_model)
    prompts = [text for group in PROMPTS.values() for text in group]
    tokens = tokenizer.encode_batch(prompts)
    inputs = {'input_ids': np.asarray([token.ids for token in tokens], dtype=np.int64),
              'attention_mask': np.asarray([token.attention_mask for token in tokens], dtype=np.int64)}
    vectors = session.run(['text_embeds'], inputs)[0]
    vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
    groups = {}
    offset = 0
    for category, texts in PROMPTS.items():
        groups[category] = vectors[offset:offset+len(texts)]
        offset += len(texts)
    np.savez_compressed(output / 'descriptions.npz', **groups)
    with urllib.request.urlopen(LICENSE, timeout=20) as license_file:
        with (output / 'TinyCLIP-LICENSE.txt').open('wb') as destination:
            shutil.copyfileobj(license_file, destination)
    print('Prepared local TinyCLIP image encoder and description vectors.')


if __name__ == '__main__':
    main()

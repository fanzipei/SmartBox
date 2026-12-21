"""Offline TinyCLIP image scoring against descriptions of common figures."""
import logging
import sys
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageOps


VISUAL_VERSION = 1
PROMPTS = {
    'workflow': (
        'a flowchart with boxes and arrows connecting steps in a process',
        'a flow diagram showing separate stages and branches connected by arrows',
        'an architecture diagram of a research method with interconnected blocks and arrows',
        'a process diagram of shapes joined by directional lines on a white background',
    ),
    'map': (
        'a geographic map showing an irregular coastline with land and water',
        'a cartographic map with geographic boundaries, regions or roads',
        'a political map with the outlines of countries and regions',
        'a street map showing a network of roads and blocks from above',
        'a satellite map of land, coastline and sea from above',
        'a cartographic illustration with blue water, islands and a winding coastline',
    ),
    'maritime_map': (
        'a nautical geographic map of ship tracks and shipping routes across the ocean',
        'a maritime traffic map showing vessel trajectories along a coastline',
        'a map of ports and shipping routes with paths over the sea',
    ),
    'other': (
        'a bar chart with axes, bars, legends and labels',
        'a histogram plot with blue vertical columns along a horizontal axis',
        'an empirical comparison of curves on a line plot with shaded confidence bands',
        'an experimental results figure with two line plots stacked vertically',
        'a scatter plot or line graph with axes, showing experimental results',
        'a heatmap in a rectangular grid of colored cells with a color scale',
        'a table of rows and columns in a scientific paper',
        'a photo of a person posing for a portrait',
        'a photograph of an object, indoor scene, or scenery',
        'a page of text from a document',
        'a journal cover or a title page with decorative illustration and text',
        'a simple logo or badge, an icon printed on a white background',
        'a collage of different sample images or screenshots',
        'a diagram of a neural network showing an array of feature maps and layers',
    ),
}
VISUAL_LABELS = {
    'workflow': '本地视觉模型识别出流程或方法框架',
    'map': '本地视觉模型识别出地图',
    'maritime_map': '本地视觉模型识别出航运地图',
}
# (minimum cosine, minimum margin over competing descriptions)
THRESHOLDS = {'workflow': (.235, .018), 'map': (.245, .030), 'maritime_map': (.29, .018)}


def confident_visual(scores, category):
    if category not in scores:
        return False
    similarity, margin = scores[category]
    minimum, separation = THRESHOLDS[category]
    return (similarity >= minimum and margin >= separation
            and (category != 'maritime_map' or confident_visual(scores, 'map')))


def ambiguous_visual(scores, category):
    """Rank only near matches for remote review. Clear negatives stay local."""
    if category not in scores:
        return 0
    similarity, margin = scores[category]
    minimum, _ = THRESHOLDS[category]
    if similarity < minimum - .035 or margin < -.04:
        return 0
    return 40 + 100 * margin + 20 * similarity


def cpu_session(model):
    import onnxruntime as ort
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    return ort.InferenceSession(str(model), sess_options=options, providers=['CPUExecutionProvider'])


class VisualModel:
    def __init__(self, directory):
        import numpy as np
        self.np = np
        self.session = cpu_session(directory / 'image.onnx')
        self.mean = np.asarray([.48145466, .4578275, .40821073], dtype=np.float32)
        self.std = np.asarray([.26862954, .26130258, .27577711], dtype=np.float32)
        with np.load(directory / 'descriptions.npz', allow_pickle=False) as vectors:
            self.vectors = {category: vectors[category] for category in PROMPTS}

    def score(self, path):
        with Image.open(path) as source:
            return self.score_image(source)

    def score_image(self, source):
        np = self.np
        image = ImageOps.exif_transpose(source).convert('RGBA')
        # Keep all nodes of a wide flowchart and the edges of a map in view.
        image.thumbnail((224, 224), Image.Resampling.BICUBIC)
        canvas = Image.new('RGB', (224, 224), 'white')
        canvas.paste(image, ((224-image.width)//2, (224-image.height)//2), image)
        pixels = ((np.asarray(canvas, dtype=np.float32)/255 - self.mean)/self.std).transpose(2, 0, 1)
        try:
            vector = self.session.run(['image_embeds'], {'pixel_values': pixels[None, ...]})[0][0]
        except Exception as error:
            raise ValueError('本地视觉模型无法处理该图像') from error
        vector = vector / max(float(np.linalg.norm(vector)), 1e-8)
        peaks = {category: float((matrix @ vector).max()) for category, matrix in self.vectors.items()}
        return {
            'workflow': (round(peaks['workflow'], 4),
                         round(peaks['workflow'] - max(peaks['map'], peaks['maritime_map'], peaks['other']), 4)),
            'map': (round(max(peaks['map'], peaks['maritime_map']), 4),
                    round(max(peaks['map'], peaks['maritime_map']) - max(peaks['workflow'], peaks['other']), 4)),
            'maritime_map': (round(peaks['maritime_map'], 4),
                             round(peaks['maritime_map'] - max(peaks['workflow'], peaks['map'], peaks['other']), 4)),
        }


@lru_cache(maxsize=1)
def open_visual_model():
    directory = (Path(sys.executable).parent / 'vision' if getattr(sys, 'frozen', False)
                 else Path(__file__).resolve().parents[1] / 'build' / 'vision' / 'runtime')
    if not (directory / 'image.onnx').is_file():
        return None
    try:
        return VisualModel(directory)
    except Exception:
        logging.getLogger(__name__).exception('本地视觉模型载入失败')
        return None

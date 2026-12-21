"""Locate PDF drawings that are painted as vector paths."""
import math
import re
from io import BytesIO

from PIL import Image
from collections import defaultdict

from .pdf_figures import overlap, union
from .search_evidence import WORKFLOW, workflow_caption
from .visual_model import confident_visual, open_visual_model


VECTOR_WORKFLOW = '矢量结构：流程框与连接线'
VECTOR_MODEL = '矢量结构：本地视觉模型识别出流程或方法框架'
VECTOR_CAPTION = '矢量结构：由图注确认的流程或方法框架'
VECTOR_STAGES = '矢量结构：多层流程阶段和处理模块'
VECTOR_MARKERS = {VECTOR_WORKFLOW, VECTOR_MODEL, VECTOR_CAPTION, VECTOR_STAGES}


def vector_evidence(context):
    lines = context.split('\n', 2)
    index = int(lines[0].startswith('图注：'))
    if index < len(lines) and lines[index] in VECTOR_MARKERS:
        return lines[index].partition('：')[2]
    return ''


def box_of(obj):
    return tuple(obj[key] for key in ('x0', 'top', 'x1', 'bottom'))


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def intersection(a, b):
    return max(0, overlap(a[0], a[2], b[0], b[2])) * max(0, overlap(a[1], a[3], b[1], b[3]))


def drawing_groups(page):
    """Connect nearby paths using page coordinates rather than rendered pixels."""
    left, top, right, bottom = page.cropbox
    paths = [obj for obj in [*page.rects, *page.curves, *page.lines]
             if (obj.get('stroke') or obj.get('fill'))
             and left-16 <= obj['x0'] <= obj['x1'] <= right+16
             and top-16 <= obj['top'] <= obj['bottom'] <= bottom+16
             and max(obj['width'], obj['height']) >= 2.5
             and not (obj['width'] > .86 * page.width and obj['height'] < 3)
             and area(box_of(obj)) < .72 * page.width * page.height]
    if len(paths) > 6000:
        return []
    parents = list(range(len(paths)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    cells = defaultdict(list)
    boxes = [box_of(path) for path in paths]
    for i, (left, top, right, bottom) in enumerate(boxes):
        x_range = range(math.floor((left-4)/24), math.floor((right+4)/24)+1)
        y_range = range(math.floor((top-4)/24), math.floor((bottom+4)/24)+1)
        keys = [(x, y) for x in x_range for y in y_range]
        for j in {j for key in keys for j in cells[key]}:
            a, b, c, d = boxes[j]
            if overlap(left, right, a, c) >= -6 and overlap(top, bottom, b, d) >= -6:
                parents[root(j)] = root(i)
        for key in keys:
            cells[key].append(i)
    groups = defaultdict(list)
    for i, path in enumerate(paths):
        groups[root(i)].append(path)
    return list(groups.values())


def linked_nodes(group, region):
    nodes = []
    connectors = []
    for path in group:
        operators = path.get('path') or []
        if not operators:
            continue
        box = box_of(path)
        width, height = path['width'], path['height']
        closed = path['object_type'] == 'rect' or operators[-1][0] == 'h'
        if (closed or path.get('fill')) and width >= 12 and height >= 8 and area(box) < .40 * area(region):
            if not any(intersection(box, node) >= .85*max(area(box), area(node)) for node in nodes):
                nodes.append(box)
        elif not closed and path.get('stroke') and max(width, height) >= 7:
            points = [operator[-1] for operator in operators if len(operator)>1]
            if len(points) >= 2 and sum(op[0]=='m' for op in operators)==1:
                connectors.append((points[0], points[-1]))
    if not 3 <= len(nodes) <= 65:
        return False

    def touches(point, node):
        x, y = point
        x0, y0, x1, y1 = node
        return x0-6 <= x <= x1+6 and y0-6 <= y <= y1+6 and min(
            abs(x-x0), abs(x-x1), abs(y-y0), abs(y-y1)) <= 6

    edges = set()
    for start, end in connectors:
        starts = [i for i, box in enumerate(nodes) if touches(start, box)]
        ends = [i for i, box in enumerate(nodes) if touches(end, box)]
        for i in starts:
            a = nodes[i]
            for j in ends:
                b = nodes[j]
                if overlap(a[0], a[2], b[0], b[2]) < -3 or overlap(a[1], a[3], b[1], b[3]) < -3:
                    edges.add(tuple(sorted((i,j))))
    return any(sum(i in edge for edge in edges) >= 2 for i in range(len(nodes)))


def layered_stages(group, region):
    """Recognize workflows laid out as horizontal stages with multiple modules."""
    width, height = region[2]-region[0], region[3]-region[1]
    boxes = {tuple(round(v,1) for v in box_of(path)) for path in group
             if path['object_type']=='rect' or (path.get('path') or [('m',)])[-1][0]=='h'}
    bands = []
    for band in sorted(boxes, key=lambda b: b[1]):
        left,top,right,bottom = band
        if right-left < .85*width or not .13*height <= bottom-top <= .43*height:
            continue
        if any(overlap(top,bottom,a,b)>2 for a,b in bands):
            continue
        modules = [(x0,x1) for x0,y0,x1,y1 in boxes
                   if left+3 <= x0 < x1 <= right-3 and top+3 <= y0 < y1 <= bottom-3
                   and .10*width <= x1-x0 <= .32*width and 12 <= y1-y0 <= .8*(bottom-top)]
        distinct = 0
        end = left
        for start, stop in sorted(modules, key=lambda p: p[1]):
            if start >= end:
                distinct += 1
                end = stop
        if distinct >= 3:
            bands.append((top,bottom))
    return len(bands) >= 3


CAPTION = re.compile(r'^\s*(?:fig\.?|figure|图|図)\s*(\d+)(?:\s*[.:：]\s*|\s+)(.+)', re.I)
MODEL_OVERVIEW = re.compile(r'\boverview of (?:the |our )[^.!?]{0,70}\b(?:model|method|network|approach)\b', re.I)


def combine_panels(regions, text_lines):
    combined = []
    for box, group in sorted(regions, key=lambda item: item[0][1]):
        for i, (other, previous) in enumerate(combined):
            a, b, c, d = other
            x0, y0, x1, y1 = box
            x = overlap(a,c,x0,x1)
            y = overlap(b,d,y0,y1)
            stacked = -18 <= y <= 0 and x >= .80*max(c-a,x1-x0) and not any(
                d <= line['top'] <= y0 and overlap(a,c,line['x0'],line['x1']) > (c-a)*.40
                for line in text_lines)
            side_by_side = -18 <= x <= 0 and y >= .55*min(d-b,y1-y0)
            if stacked or side_by_side or intersection(box, other) >= .28*min(area(box),area(other)):
                combined[i] = (union((box,other)),previous+group)
                break
        else:
            combined.append((box,group))
    return combined


def vector_regions(page):
    groups = drawing_groups(page)
    if not groups:
        return
    images = [box_of(obj) for obj in page.images]
    left, top, right, bottom = page.cropbox
    text_lines = [line for line in page.extract_text_lines(return_chars=False)
                  if top <= line['top'] and line['bottom'] <= bottom]
    regions = []
    for group in groups:
        if len(group) < 5:
            continue
        box = union([box_of(obj) for obj in group])
        x0,y0,x1,y1 = box
        if x1-x0 < 65 or y1-y0 < 30 or not (left-.5 <= x0 < x1 <= right+.5 and top-.5 <= y0 < y1 <= bottom+.5):
            continue
        regions.append((box,group))
    for box, group in combine_panels(regions, text_lines):
        if any(intersection(box, image) > .28*area(box) for image in images):
            continue
        x0,y0,x1,y1 = box
        structure = VECTOR_WORKFLOW if linked_nodes(group, box) else VECTOR_STAGES if layered_stages(group, box) else ''
        captions = [line for line in text_lines if 0 <= line['top']-y1 <= 32
                    and overlap(x0,x1,line['x0'],line['x1']) >= 30 and CAPTION.match(line['text'])]
        caption = min(captions, key=lambda line: line['top'], default=None)
        if caption:
            caption_box = (max(left,min(caption['x0'],x0)-.1),caption['top']-.1,
                           min(right,caption['x1']+.1,max(x1+20,caption['x0']+80)),caption['bottom']+.1)
            line = page.crop(caption_box).extract_text(x_tolerance=.75) or ''
            match = CAPTION.match(line) or CAPTION.match(caption['text'])
            evidence = match[2].split('  ', 1)[0]
            number = match[1]
        else:
            evidence = ''
            number = None
        yield box, number, evidence, structure


def vector_figures(page, render_page):
    regions = list(vector_regions(page))
    if not regions:
        return
    width, height = render_page.get_size()
    scale = min(3, 2400/max(width,height))
    bitmap = render_page.render(scale=scale)
    try:
        pixels = bitmap.to_pil().convert('RGB')
    finally:
        bitmap.close()
    left,top,_,_ = page.cropbox
    for box, number, caption, structure in regions[:12]:
        x0,y0,x1,y1 = box

        def crop(padding):
            return pixels.crop((max(0, round((x0-left-padding)*scale)), max(0, round((y0-top-padding)*scale)),
                                min(pixels.width, round((x1-left+padding)*scale)),
                                min(pixels.height, round((y1-top+padding)*scale))))

        image = crop(3)
        description = workflow_caption(caption)
        marker = structure or (VECTOR_CAPTION if (
            WORKFLOW.search(description) or MODEL_OVERVIEW.search(description)) else '')
        if not marker:
            vision = open_visual_model()
            if vision is not None:
                scores = vision.score_image(image)
                if confident_visual(scores, 'workflow'):
                    marker = VECTOR_MODEL
                elif scores['workflow'][1] > 0:
                    # Borders and extreme aspect ratios can change borderline predictions.
                    tight = crop(0)
                    similarity, margin = vision.score_image(tight)['workflow']
                    if ((similarity >= .235 and margin >= .012)
                            or confident_visual(vision.score_image(crop(6)), 'workflow')
                            or confident_visual(vision.score_image(tight.resize((224,180), Image.Resampling.BICUBIC)), 'workflow')):
                        marker = VECTOR_MODEL
        if marker:
            buffer = BytesIO()
            image.save(buffer, format='PNG')
            yield buffer.getvalue(), number, caption, marker

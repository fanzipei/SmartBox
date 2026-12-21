"""Extract displayed PDF figures rather than every image resource on the page."""
import io
import re


def union(boxes):
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def overlap(a0, a1, b0, b1):
    return min(a1, b1) - max(a0, b0)


def attached(a, b):
    x = overlap(a[0], a[2], b[0], b[2])
    y = overlap(a[1], a[3], b[1], b[3])
    return (x >= -2 and y > 2) or (y >= -2 and x > 2)


def figures(page, pdf_page, render_page):
    placements = []
    for image in page.images:
        box = tuple(float(image[k]) for k in ('x0', 'top', 'x1', 'bottom'))
        if box[2]-box[0] > .25 and box[3]-box[1] > .25:
            placements.append((box, getattr(image['stream'], 'objid', None)))

    groups = []
    for placed in placements:
        neighbors = [g for g in groups if any(attached(placed[0], other[0]) for other in g)]
        groups = [g for g in groups if g not in neighbors]
        groups.append([placed, *(item for group in neighbors for item in group)])
    groups = [g for g in groups if max(b[2]-b[0] for b, _ in g) >= 20 and max(b[3]-b[1] for b, _ in g) >= 18]
    if not groups:
        return

    captions = page.search(r'(?i)(?<![\w.])(?:Fig\.|Figure|図|图)\s*(\d+)\s*[.:：]', return_chars=False)
    captions.sort(key=lambda cap: (cap['top'], cap['x0']))

    def caption_for(box):
        options = []
        for caption in captions:
            distance = caption['top'] - box[3]
            if not 0 <= distance <= 35 or caption['x0'] > box[0]+20:
                continue
            if any(abs(next_cap['top'] - caption['top']) <= 7 and
                   caption['x0'] < next_cap['x0'] <= box[0]+10 for next_cap in captions):
                continue
            options.append(caption)
        return min(options, key=lambda cap: (cap['top'], -cap['x0']), default=None)

    regions = []
    for group in sorted(groups, key=lambda g: union([p[0] for p in g])[0]):
        box = union([item[0] for item in group])
        caption = caption_for(box)
        for region in regions:
            other, other_caption, tiles = region
            height = min(box[3]-box[1], other[3]-other[1])
            if (caption and caption is other_caption and abs(box[1]-other[1]) <= 12 and
                overlap(box[1], box[3], other[1], other[3]) >= .7*height and
                -36 <= overlap(box[0], box[2], other[0], other[2])):
                region[0] = union([box, other]); tiles.extend(group)
                break
        else:
            regions.append([box, caption, group])

    # Keep original bytes for an independently placed bitmap (also keeps its saved choices).
    originals = None
    pixel_page = None
    left, top, right, bottom = page.cropbox
    lines = page.extract_text_lines(return_chars=False)
    for box, caption, group in sorted(regions, key=lambda r: (r[0][1], r[0][0])):
        x0, y0, x1, y1 = box
        # A compound figure may label individual panels well above its numbered caption.
        nearby = next((line for line in lines if 0 <= line['top']-y1 <= 32
                       and abs(line['x0']-x0) <= 20
                       and re.match(r'^\s*\([a-z]\)', line['text'], re.I)), None)
        heading = nearby or next((line for line in lines if caption and
                                  abs(line['top']-caption['top']) <= 3 and abs(line['x0']-caption['x0']) <= 10), None)
        evidence = ''
        if heading:
            region = (left, heading['top']-.1, min(right,max(x1+8,heading['x0']+200)), heading['bottom']+.1)
            if region[1] >= top and region[3] <= bottom:
                evidence = page.crop(region).extract_text(x_tolerance=1) or ''
        if pdf_page is not None and len(group) == 1 and not caption and left <= x0 < x1 <= right and top <= y0 < y1 <= bottom:
            if originals is None:
                try:
                    originals = {getattr(image.indirect_reference, 'idnum', None): image for image in pdf_page.images}
                except Exception:
                    originals = {}
            image = originals.get(group[0][1]) if group[0][1] is not None else None
            if image and min(image.image.size) >= 64:
                natural = image.image.width / image.image.height
                if .93 <= (x1-x0)/(y1-y0)/natural <= 1.07:
                    yield (image.data, image.name.rsplit('.', 1)[-1], None, evidence)
                    continue

        if pixel_page is None:
            page_width, page_height = render_page.get_size()
            scale = min(3, 2600/max(page_width, page_height))
            bitmap = render_page.render(scale=scale)
            try:
                pixel_page = bitmap.to_pil().convert('RGB')
            finally:
                bitmap.close()
        sx, sy = pixel_page.width/(right-left), pixel_page.height/(bottom-top)
        y_stop = min(y1+24, caption['top']-1) if caption else y1+4
        crop = (max(0, int((x0-left-5)*sx)), max(0, int((y0-top-4)*sy)),
                min(pixel_page.width, round((x1-left+5)*sx)), min(pixel_page.height, round((y_stop-top)*sy)))
        if crop[2]-crop[0] < 32 or crop[3]-crop[1] < 32:
            continue
        data = io.BytesIO()
        pixel_page.crop(crop).save(data, format='PNG')
        number = re.search(r'\d+', caption['text']).group() if caption else None
        yield (data.getvalue(), 'png', number, evidence)

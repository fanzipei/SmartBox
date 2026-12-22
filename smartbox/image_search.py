"""Bounded local image features and optional Windows OCR."""
import base64
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageOps


IMAGE_INDEX_VERSION = 2


WINDOWS_OCR = r'''
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Media.Ocr,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrResult,Windows.Media.Ocr,ContentType=WindowsRuntime]
$null=[Windows.Globalization.Language,Windows.Globalization,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($operation,$type){
    $task=$asTask.MakeGenericMethod($type).Invoke($null,@($operation))
    $task.GetAwaiter().GetResult()
}
$request=ConvertFrom-Json -InputObject ([Console]::In.ReadToEnd())
$engines=@([Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() | Where-Object {$_})
$tags=@('en-US','zh-Hans')
if($request.document){$tags+='ja'}
foreach($tag in $tags){
    $language=[Windows.Globalization.Language]::new($tag)
    if([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($language)){
        $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
        if($engine -and $engine.RecognizerLanguage.LanguageTag -notin $engines.RecognizerLanguage.LanguageTag){$engines+=@($engine)}
    }
}
$results=@(foreach($path in $request.paths){
    $stream=$null;$bitmap=$null
    try {
        $file=Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
        $stream=Await ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType])
        $decoder=Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap=Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $readings=@(foreach($engine in $engines){
            $result=Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $text=if($request.document){($result.Lines | ForEach-Object {$_.Text}) -join "`n"}else{$result.Text}
            @{language=$engine.RecognizerLanguage.LanguageTag;text=$text}
        })
        @{path=$path;readings=$readings}
    } catch { @{path=$path;text=''} }
    finally {if($bitmap){$bitmap.Dispose()};if($stream){$stream.Dispose()}}
})
ConvertTo-Json -InputObject $results -Depth 5 -Compress
'''


def page_reading(readings):
    texts = [(item['language'].lower(), item['text']) for item in readings if item.get('text')]
    if not texts:
        return ''
    english = next((text for tag, text in texts if tag.startswith('en')), '')
    cjk = r'[\u3040-\u30ff\u3400-\u9fff]'
    selected = ''
    for tag, text in texts:
        compact = re.sub(rf'(?<={cjk}) +(?={cjk})', '', text)
        kana = re.findall(r'[\u3041-\u3096]', compact)
        # A Japanese recognizer can invent isolated kana on a Chinese document.
        if (tag.startswith('ja') and len(kana)>=6
                and len(kana) >= len(re.findall(cjk,compact))*.10
                and len(re.findall(r'[\u3041-\u3096]{2,}', compact))>=2):
            selected = text
            break
    if not selected:
        selected = next((text for tag, text in texts if tag.startswith('zh')
                         and len(re.findall(cjk, text)) >= max(5, len(text)*.12)), '')
    if not selected:
        return english or texts[0][1]
    asian_lines, english_lines = selected.splitlines(), english.splitlines()
    if len(asian_lines) == len(english_lines):
        asian_lines = [line if re.search(cjk, line) else replacement or line
                       for line, replacement in zip(asian_lines, english_lines)]
    return '\n'.join(re.sub(rf'(?<={cjk}) +(?={cjk})', '', line) for line in asian_lines)


def ocr_images(paths, *, document=False):
    if paths and sys.platform == 'linux':
        # System Tesseract must not load the frozen Python worker's libraries.
        env = dict(os.environ, OMP_THREAD_LIMIT='2')
        env.pop('LD_LIBRARY_PATH', None)
        results = {}
        for path in paths:
            try:
                run = subprocess.run(['/usr/bin/tesseract', str(path), 'stdout', '-l', 'chi_sim+eng'],
                                     env=env, capture_output=True, check=True, timeout=25)
                results[str(path)] = run.stdout.decode('utf8', 'replace').strip()[:8000 if document else 3000]
            except (OSError, subprocess.SubprocessError):
                continue
        return results
    if paths and sys.platform == 'darwin':
        helper=Path(sys.executable).with_name('smartbox-ocr') if getattr(sys,'frozen',False) else Path(__file__).resolve().parents[1]/'build/rust-package/worker/smartbox-ocr'
        try:
            run=subprocess.run([str(helper),*map(str,paths)],timeout=60,capture_output=True,check=True)
            return {str(p):t[:8000 if document else 3000] for p,t in zip(paths,json.loads(run.stdout),strict=True)}
        except (OSError,ValueError,subprocess.SubprocessError):
            return {}
    if not paths or os.name != 'nt':
        return {}
    encoded = base64.b64encode(WINDOWS_OCR.encode('utf-16le')).decode('ascii')
    try:
        powershell = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
        run = subprocess.run([str(powershell), '-NoProfile', '-NonInteractive', '-EncodedCommand', encoded],
                             input=json.dumps({'paths': [str(path) for path in paths], 'document': document}).encode(), capture_output=True,
                             timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        if run.returncode == 0:
            return {item['path']: (page_reading(item.get('readings', []))[:8000] if document else
                    '\n'.join(dict.fromkeys(r['text'] for r in item.get('readings', []) if r.get('text')))[:3000])
                    for item in json.loads(run.stdout.decode('utf-8-sig'))}
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        pass
    return {}


def _runs(values, minimum):
    start = None
    for i, marked in enumerate([*values, False]):
        if marked and start is None:
            start = i
        elif not marked and start is not None:
            if i-start >= minimum:
                yield start, i-1
            start = None


def local_signals(path, text=''):
    with Image.open(path) as source:
        preview = ImageOps.exif_transpose(source).convert('RGBA')
        preview.thumbnail((240, 240))
        image = Image.new('RGB', preview.size, 'white')
        image.paste(preview, mask=preview.getchannel('A'))
    width,height = image.size
    gray = image.convert('L').load()
    ink = [[gray[x,y] < 125 for x in range(width)] for y in range(height)]
    light = [[gray[x,y] >= 175 for x in range(width)] for y in range(height)]
    lines = [[(a,b) for a,b in _runs(row,13) if b-a < width*.86] for row in ink]
    boxes = []
    for y, runs in enumerate(lines):
        for left,right in runs:
            for bottom in range(y+9,min(height,y+max(14,height//2))):
                if not any(abs(a-left)<=2 and abs(b-right)<=2 for a,b in lines[bottom]):
                    continue
                sides = [sum(any(ink[k][x] for x in range(max(0,column-1),min(width,column+2)))
                             for k in range(y,bottom+1))/(bottom-y+1) for column in (left,right)]
                if min(sides) < .76:
                    continue
                interior = [light[k][x] for k in range(y+2,bottom-1,2) for x in range(left+2,right-1,2)]
                if sum(interior) >= .72*len(interior):
                    if not any(max(abs(a-b) for a,b in zip(box,(left,y,right,bottom)))<=4 for box in boxes):
                        boxes.append((left,y,right,bottom))
                    break
    boxes=boxes[:48]
    links = set()
    for i,(left,top,right,bottom) in enumerate(boxes):
        for j,(l2,t2,r2,b2) in enumerate(boxes[i+1:],i+1):
            lo,hi=max(top,t2),min(bottom,b2)
            gap=sorted([(left,right),(l2,r2)])
            a,b=gap[0][1],gap[1][0]
            horizontal = hi-lo >= 8 and 7 <= b-a <= width*.36 and any(
                sum(ink[y][a+2:b-1]) >= .76*(b-a-3)
                and max(sum(ink[y-3][a+2:b-1]), sum(ink[y+3][a+2:b-1])) <= .38*(b-a-3)
                for y in range(lo+4,hi-3))
            lo,hi=max(left,l2),min(right,r2)
            gap=sorted([(top,bottom),(t2,b2)])
            a,b=gap[0][1],gap[1][0]
            vertical = hi-lo >= 8 and 7 <= b-a <= height*.36 and any(
                sum(ink[y][x] for y in range(a+2,b-1)) >= .76*(b-a-3)
                and max(sum(ink[y][x-3] for y in range(a+2,b-1)),
                        sum(ink[y][x+3] for y in range(a+2,b-1))) <= .38*(b-a-3)
                for x in range(lo+4,hi-3))
            if horizontal or vertical:
                links.add((i,j))
    ink_fraction = sum(map(sum,ink))/(width*height)
    colors=image.quantize(colors=16).getcolors()
    color_detail=sum(n >= width*height*.025 for n,_ in colors)
    labels={}
    if re.search(r'流程图|\b(?:flow\s*chart|workflow|processing pipeline)\b',text,re.I):
        labels['workflow']='图片文字中出现流程或处理步骤'
    elif any(sum(i in link for link in links) >= 2 for i in range(len(boxes))):
        labels['workflow']='检测到多个流程框及连接线'
    lat=bool(re.search(r'纬度|\blatitude\b|\d\s*°\s*[NS]\b',text,re.I))
    lon=bool(re.search(r'经度|\blongitude\b|\d\s*°\s*[EW]\b',text,re.I))
    coordinates = re.findall(r'(?<!\d)(\d{1,3}(?:\.\d+)?)\s*°\s*([NSEW东西南北])', text, re.I)
    compass_axes = {axis.upper() for _, axis in coordinates}
    has_grid = bool(compass_axes.intersection('NS南北') and compass_axes.intersection('EW东西'))
    if (lat and lon) or has_grid or re.search(r'\bOpenStreetMap\b|\bMapbox\b|行政区划图|地图图例', text, re.I):
        labels['map']='图片中识别到地图标识或经纬度'
    # Irregular boundaries help shortlist untitled monochrome maps for visual review.
    corners = sum(a != d and b == c for upper, lower in zip(ink, ink[1:])
                  for a,b,c,d in zip(upper, upper[1:], lower, lower[1:]))
    map_hint = (color_detail if color_detail >= 3 else 0) + 3*(lat+lon)
    if .012 < ink_fraction < .48:
        map_hint += min(5, round(90*corners/(width*height)))
    return {'text': text, 'labels': labels, 'workflow_hint': min(24, len(boxes)+5*len(links)),
            'map_hint': map_hint}

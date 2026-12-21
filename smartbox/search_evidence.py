"""Ground topical searches in document or figure text."""
import re


MARITIME = re.compile(r'海运|航运|海事|船舶|海港|港航|海上交通|海上运输|航线|\b(?:maritime|shipping|vessels?|ais|seaport|ship routes?)\b', re.I)
MAP = re.compile(r'地图|地理分布|空间分布图|航线图|\b(?:maps?|cartographic|geographical? (?:distribution|visuali[sz]ation))\b', re.I)
NON_GEOGRAPHIC_MAP = re.compile(r'(?:特征|注意力|激活|深度|显著性)地图|\b(?:feature|activation|attention|depth|saliency|concept|token)\s+maps?\b', re.I)
WORKFLOW_QUERY = re.compile(r'流程(?:图|示意图)|方法框架|框架图|架构图|技术路线图|\b(?:flow\s*charts?|flow diagrams?|workflows?|pipeline diagrams?|(?:framework|architecture) diagrams?)\b', re.I)
WORKFLOW = re.compile(r'流程(?:图|示意|概览)|方法框架|框架图|架构图|\b(?:flow\s*charts?|workflows?|pipelines?|(?:overall |proposed |methodological )?(?:framework|architecture)\s+(?:of|for)|(?:overall|proposed|methodological) (?:framework|architecture))\b', re.I)
PAPER_QUERY = re.compile(r'论文|学术文章|\b(?:research paper|papers?|scholarly article)\b', re.I)
PAPER_SOURCE = re.compile(r'\b(?:arxiv|ieee|transactions on|proceedings of|journal of|doi:)\b', re.I)
WORKFLOW_STEPS = re.compile(r'流程图|技术路线图|\b(?:flow\s*charts?|workflows?|pipelines?|(?:stage|step|flow)\s*\d+)\b|\([1-9]\)', re.I)


def workflow_caption(caption):
    """Legacy figure snippets can trail into prose. Classify from the opening sentence."""
    sentences = re.split(r'(?<=[.!?。！？])\s+', ' '.join(caption.split()), maxsplit=2)
    head = sentences[0]
    if re.match(r'(?i)^(?:motivation|qualitative|quantitative|ablation|comparison|distribution)\b|^结果|^对比', head):
        return ''
    if len(sentences)>1 and re.match(r'(?i)^(?:(?:flow|stage|step)\s*\d+|\([1-9]\)|\([a-z]\)\s+indicates)', sentences[1]):
        head += ' '+sentences[1]
    return head[:240]


def search_facets(query):
    return [pattern for pattern in (MARITIME, MAP) if pattern.search(query)]


def map_evidence(text):
    return NON_GEOGRAPHIC_MAP.sub('', text)


def figure_evidence(locator, context):
    if context.startswith('图注：'):
        return context.split('\n', 1)[0][3:]
    number = re.search(r'/ 图\s*(\d+)\s*$', locator)
    if number:
        labels = list(re.finditer(r'(?im)^\s*(?:fig\.?|figure|图|図)\s*(\d+)\s*[.:：]', context))
        for index, label in enumerate(labels):
            if label[1] == number[1]:
                end = labels[index+1].start() if index+1 < len(labels) else len(context)
                # Older indexes do not preserve individual caption boundaries.
                return context[label.end():min(end, label.end()+300)].split('\n\n', 1)[0]
    return ''

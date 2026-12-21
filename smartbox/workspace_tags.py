"""Local document-type evidence for workspace tagging."""
import re
import unicodedata
from collections import Counter
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

from .document_purpose import presentation_course, presentation_purpose


# Prefer the document's official title or genre over incidental references inside it.
OUTCOME_RULES = (
    ('专利', r'专利(?:证书|说明书|申请)|(?:发明|实用新型)专利|\bZL\s*\d{8}',
     r'专利证书|专利权人|patent and trademark office|united states patent\b'),
    ('标准规范', r'(?:团体|行业|国家|地方)标准|标准立项|标准制[修订]+',
     r'^(?:关于开展.{0,350})?(?:团体|行业|国家|地方)标准.{0,30}(?:立项|征求意见|发布)'),
    ('科研项目', r'任务书|研究项目.{0,16}(?:结项|请求书)|研发项目.{0,20}(?:协议|合同)|科技厅.{0,6}(?:合同|协议)|项目合作协议|项目鉴定',
     r'项目任务书|科学技术成果鉴定证书|科学研究費助成事業|研究成果報告書|技术(?:开发|服务|合作)合同|项目合作协议'),
    ('获奖证书', r'获奖|竞赛证书|荣誉证书|(?:一|二|三|特|优秀|优胜)等奖|学生賞',
     r'荣获.{0,40}(?:奖|大赛)|获奖证书|荣誉证书|特颁此证|mention award|学際研究学生賞'),
    ('学历资质', r'学位证|学历(?:证|证明|学位)|毕业证|留服(?:认[证定])',
     r'学历学位认证书|学历认证书|毕业证书|(?:硕士|博士|学士)学位证书|degree certificate'),
    ('人才项目', r'人才(?:中期|评定|分类|政策|补贴|项目)|(?:安家|引进人才).{0,20}(?:补贴|发放)|卓越研究员',
     r'引进人才.{0,24}(?:补贴|佐证材料)|人才项目.{0,20}特此证明|卓越研究員としての研究テーマ|认定人才类别'),
    ('合同与人事', r'合同|职称证明|社保参保|养老保险|人力材料',
     r'聘用合同|聘任合同|社[会保]保险.{0,20}参保证明|职称证明|letter of appointment'),
    ('个人资料', r'身份证|在留卡|居留证|永住|护照|^照片|^sign\.|签名|个人照片',
     r'中华人民共和国居民身份证|居民身份证.{0,30}签发机关'),
    ('行政财务', r'(?:横向|经费).{0,5}(?:到[帐账款]|到账)|经费收支|报销单',
     r'累计到款金额|横向经费查询|经费收支明细'),
)

PAPER_ABSTRACT = re.compile(r"\babstract\b|a\s+b\s+s\s+t\s+r\s+a\s+c\s+t|摘要", re.I)
PAPER_STRUCTURE = re.compile(r'\b(?:introduction|references|keywords|index terms|related work)\b|引言|参考文献|关键词', re.I)
PAPER_RECORD = re.compile(r'\bresearch[- ]article\b', re.I)
PAPER_DOI = re.compile(r'\bdoi\b\s*[:/]?\s*10\.\d{4,9}/', re.I)
TOPIC_RULES = (
    ('推荐系统',r'(?:poi|friend|point.of.interest|personalized).{0,30}recommendation|推荐系统|推荐算法'),
    ('交通与出行',r'\b(?:traffic flow|human mobility|travel prediction|mobility prediction|road condition|ship trajectory)\b|交通流|时空出行|船舶轨迹'),
)
WORKSPACE_LABELS = {
    'ppt': ('教学','科研'),
    '成果库': ('科研','RoboCup','标准规范','成果汇编',*(label for label,_,_ in OUTCOME_RULES),
              *(label for label,_ in TOPIC_RULES)),
}
RESEARCH_DISCUSSION = re.compile(r'\b(?:discussion|research meeting|seminar)\b|研讨|学术交流', re.I)
RESEARCH_COVER = re.compile(r'教育研究经历|研究经历|研究概况|research (?:experience|overview)', re.I)
RESEARCH_PROGRAM = re.compile(r'未来扩展的方向|研究展望|下游任务|技术路线|研究方向|研究问题|研究计划|future work', re.I)
RESEARCH_EVIDENCE = re.compile(r'\bet\s+al\b|\bcite\b|\bhow to train\b|\barchitecture\b|消融实验|模型训练', re.I)


def workspace_for_tagging(path):
    return path.partition('/')[0].casefold() if '/' in path else ''


def outcome_tags(path, text):
    filename = unicodedata.normalize('NFKC', Path(path).name)
    first = unicodedata.normalize('NFKC', text[:1800])
    compact = re.sub(r'\s+', '', first)
    # Competition certificates have both a durable event label and a document type.
    if re.search(r'robocup|机器人足球', filename+' '+first, re.I):
        if re.search(r'获奖|证书|荣获', filename+' '+first):
            return ['RoboCup','获奖证书']
    # Filename evidence is useful for scans; title-page evidence handles generic filenames.
    for label, name_pattern, body_pattern in OUTCOME_RULES:
        if re.search(name_pattern, filename, re.I) or re.search(body_pattern, first, re.I) or re.search(body_pattern, compact, re.I):
            return [label]
    if re.search(r'学术搜索|google scholar', filename, re.I) or (
            re.search(r'h\s*指数|h-index',first,re.I) and re.search(r'引用|citations?',first,re.I)):
        return ['科研']
    if (PAPER_ABSTRACT.search(first) and PAPER_STRUCTURE.search(text[:16000])
            or PAPER_RECORD.search(first) and PAPER_DOI.search(first)):
        topic = next((label for label,pattern in TOPIC_RULES if re.search(pattern,first[:650],re.I)), '')
        return ['科研',topic] if topic else ['科研']
    return []


def workspace_tag_hint(path, text):
    workspace = workspace_for_tagging(path)
    if workspace == '成果库':
        return outcome_tags(path,text)
    if workspace != 'ppt':
        return []
    purpose = presentation_purpose(path,text)
    if purpose:
        return [purpose]
    if Path(path).suffix.lower() not in ('.pptx','.pdf'):
        return []
    cover, body = text[:450], text[:20000]
    if ((RESEARCH_DISCUSSION.search(cover) or RESEARCH_DISCUSSION.search(Path(path).stem))
            and len({value.casefold() for value in RESEARCH_EVIDENCE.findall(body)}) >= 2):
        return ['科研']
    if RESEARCH_COVER.search(cover) and RESEARCH_PROGRAM.search(body) and RESEARCH_EVIDENCE.search(body):
        return ['科研']
    return []


def archive_members(archive):
    """Read names only. Never unpack, execute or index files inside an archive."""
    try:
        with ZipFile(archive) as package:
            return [PurePosixPath(member.filename.replace('\\','/')).name
                    for member in package.infolist()[:500] if not member.is_dir()
                    and not member.filename.startswith('__MACOSX/') and not PurePosixPath(member.filename).name.startswith('.')]
    except (OSError, BadZipFile):
        return []


def archive_tags(path, members, indexed_labels):
    if not members:
        return []
    workspace = workspace_for_tagging(path)
    if workspace == 'ppt':
        lessons = sum(presentation_purpose(str(Path(path).parent/member),'') == '教学' for member in members)
        if lessons / len(members) >= .75:
            return ['教学']
        return []
    if workspace != '成果库':
        return []
    title = outcome_tags(path,'')
    if title:
        return title
    labels = Counter()
    for member in members:
        hint = outcome_tags('成果库/'+member,'')
        indexed = indexed_labels.get(member.casefold(),set())
        if not hint and len(indexed) == 1:
            hint = [next(iter(indexed))]
        if hint:
            labels[hint[0]] += 1
    if labels:
        best, count = labels.most_common(1)[0]
        if count / len(members) >= .75:
            return [best]
        if len(labels) >= 2 and sum(labels.values()) / len(members) >= .5:
            return ['成果汇编']
    return []

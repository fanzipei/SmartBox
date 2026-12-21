"""Classify the purpose of presentations using evidence in their titles and text."""
import re
import unicodedata
from pathlib import Path


LESSON_TITLE = re.compile(
    r'课件|讲义|实践课|实验课|复习课|期中考试|期末考试|教学大纲|'
    r'^第[零一二三四五六七八九十\d]+\s*[节周课讲](?!度)|\b(?:syllabus|lecture notes|lesson plan)\b', re.I)
RESEARCH_TITLE = re.compile(r'课题组.*(?:研究|成果)|研究方向介绍|学术报告|科研汇报|课题进展汇报|'
                            r'\b(?:research progress|research presentation|lab research)\b', re.I)
TEACHING_SUMMARY = re.compile(r'教学课件|课程课件|授课课件|课程教学|课程(?:期中|期末|总复习)|实践课(?:件|PPT)', re.I)
RESEARCH_SUMMARY = re.compile(r'学术报告|课题组研究(?:成果|方向|进展)|研究(?:讨论|成果汇报)|'
                              r'讨论幻灯片.{0,200}(?:论文|实验|模型|训练|研究)', re.I)
INSTRUCTION = re.compile(r'授课(?:人|教师|教授)\s*[:：]|本章小结|课堂练习|课后作业|期中考试|期末考试|'
                         r'运行第一个程序|例题|教学目标|\blearning objectives\b', re.I)
RESEARCH_CONTENT = re.compile(r'我们提出|本文提出|研究成果及展望|对比实验|消融实验|'
                              r'\b(?:we propose|ablation study|experimental results|research agenda)\b', re.I)

COURSE_FIELD = re.compile(r'(?im)^\s*(?:课程(?:名称|名)|科目|(?:course|subject) (?:title|name))\s*[:：]\s*([^\r\n]+)')
COURSE_QUOTED = re.compile(r'(?:课程|科目)\s*[：:]?\s*《([^》\n]+)》|《([^》\n]+)》\s*(?:课程|课件|教学|讲义)')
COURSE_END = re.compile(r'\s*(?:的)?(?:课程(?:资料|课件|讲义|教学大纲)?|教学课件|课件|讲义|教学大纲|syllabus|lecture notes)\s*$', re.I)
COURSE_EDITION = re.compile(r'[\s_.（(\-]*(?:20\d{2}\s*(?:[-–—/]\s*20\d{2})?\s*(?:学年|年|级)?(?:[春秋上下](?:季|学期)?|[一二]学期)?|[春秋上下](?:季)?学期)[）)\s]*$', re.I)
LESSON_PART = re.compile(r'第\s*[零一二三四五六七八九十百\d]+\s*[章节周课讲]|\b(?:chapter|week|lecture|lesson|unit)\s*\d+', re.I)
C_COURSE = re.compile(r'(?<![A-Za-z0-9+#])C\s*(?:语言(?:程序设计(?:基础)?|编程(?:基础)?)?|(?:程序设计|编程)(?:基础)?|programming(?: language)?)(?![A-Za-z+#])', re.I)


def course_name(value):
    """Remove edition and lesson markers from a stated course title."""
    value = unicodedata.normalize('NFKC', value).strip(' \t_:-—《》')
    part = LESSON_PART.search(value)
    if part:
        value = value[:part.start()]
    value = COURSE_END.sub('', value)
    value = COURSE_EDITION.sub('', value).strip(' _.-—:()《》')
    value = COURSE_END.sub('', value).strip()
    if (not 2 <= len(value) <= 32 or re.search(r'[\\/，,。；;:：#\n\r\t]', value)
            or LESSON_TITLE.search(value) or RESEARCH_TITLE.search(value)
            or re.search(r'^(?:教学|课程|课堂|学期|实验|练习|培训|考试|章节|复习|绪论|导论|概述|资料|PPT|course|slides?)$', value, re.I)):
        return ''
    if C_COURSE.fullmatch(value) or re.fullmatch(r'(?:程序设计(?:基础)?|编程)\s*\(\s*C\s*(?:语言)?\s*\)', value, re.I):
        return 'C语言'
    return value


def presentation_course(path, text, known=(), proposed=''):
    """Find a stable course name from local slide text and file context."""
    path = Path(path.replace('\\', '/'))
    folders = list(reversed(path.parts[:-1]))
    locations = [path.stem, *folders]
    body = unicodedata.normalize('NFKC', text[:40000])
    existing = {course_name(name).replace('_', ' ').casefold(): name for name in known}

    def reuse(value):
        return existing.get(value.replace('_', ' ').casefold(), value)

    explicit = {reuse(value) for match in COURSE_FIELD.finditer(body[:2200])
                if (value := course_name(match.group(1)))}
    if len(explicit) == 1:
        return next(iter(explicit))
    if explicit:
        return ''
    for location in locations:
        value = course_name(location)
        if value and (reuse(value) in known or value == 'C语言' or COURSE_END.search(location) and location == path.stem):
            return reuse(value)
    # References to other courses are common later in a lecture.
    quoted = {reuse(value) for a, b in COURSE_QUOTED.findall(body[:1200]) if (value := course_name(a or b))}
    if len(quoted) == 1:
        return next(iter(quoted))
    first_lines = body.splitlines()[:30]
    headings = {course_name(line) for line in first_lines}
    named = {reuse(value) for value in headings if value and reuse(value) in known}
    if len(named) == 1:
        return next(iter(named))
    if named:
        return ''
    framed = {reuse(value) for line in first_lines
              if COURSE_END.search(line) and (value := course_name(line))}
    if len(framed) == 1:
        return next(iter(framed))
    if C_COURSE.search(body[:2200]):
        return reuse('C语言')
    proposal = course_name(proposed) if isinstance(proposed, str) else ''
    if proposal and (proposal in headings and proposal in {course_name(folder) for folder in folders}
                     or LESSON_PART.search(path.stem) and course_name(path.stem) == proposal):
        return reuse(proposal)
    # C library calls also appear in C++ examples. Prefer explicit language evidence.
    if (re.search(r'#\s*include\s*[<"]stdio\.h', body, re.I)
            and re.search(r'\bprintf\s*\(', body) and re.search(r'\bscanf\s*\(', body)
            and not re.search(r'\bstd::|\bcin\s*>>|\bcout\s*<<|C\+\+\s*(?:语言|程序设计|课程)', body, re.I)):
        return reuse('C语言')
    return ''


def presentation_format(path):
    path = Path(path.replace('\\', '/'))
    return path.suffix.lower() == '.pptx' or (
        path.suffix.lower() == '.pdf' and path.parts[0].casefold() == 'ppt' and len(path.parts) > 1)


def presentation_purpose(path, text, summary=''):
    if not presentation_format(path):
        return ''
    title = Path(path).stem
    lesson = bool(LESSON_TITLE.search(title) or LESSON_PART.search(title))
    research = bool(RESEARCH_TITLE.search(title))
    if lesson != research:
        return '教学' if lesson else '科研'
    if lesson:
        return ''
    body = text[:24000]
    lesson = (bool(TEACHING_SUMMARY.search(summary)) or bool(COURSE_FIELD.search(body[:1500]))
              or len(set(INSTRUCTION.findall(body))) >= 2)
    research = bool(RESEARCH_SUMMARY.search(summary)) or bool(RESEARCH_CONTENT.search(body[:1500]))
    if lesson == research:
        return ''
    return '教学' if lesson else '科研'


def slide_text_signature(text):
    # Ignore extraction differences in spacing, punctuation and character width.
    compact = re.sub(r'[\W_]+', '', unicodedata.normalize('NFKC', text[:120000]).casefold())
    return {compact[i:i+5] for i in range(len(compact)-4)}


def slide_export_source(pdf, slides, signatures):
    """Prefer a compatible same-name sibling; otherwise require a clear content match."""
    path = Path(pdf['path'])
    candidates = [row for row in slides if Path(row['path']).parent == path.parent]
    left = signatures[pdf['id']]
    similar = []
    for row in candidates:
        other = Path(row['path'])
        right = signatures[row['id']]
        smaller = min(len(left), len(right))
        score = len(left & right) / smaller if smaller >= 80 else None
        if other.stem.casefold() == path.stem.casefold():
            if score is None or score >= 0.30:
                return row
            continue
        if score is not None and len(left & right) >= 200:
            similar.append((score, row))
    similar.sort(key=lambda pair: pair[0], reverse=True)
    if similar and similar[0][0] >= 0.82 and (len(similar) == 1 or similar[0][0]-similar[1][0] >= 0.10):
        return similar[0][1]
    return None

"""Local evidence for files that may belong to a manually chosen tag."""
import re
from collections import Counter


ALTERNATIVES = {
    '教学': ('课程', '课件', '讲义', '授课', '教学大纲', 'lecture', 'syllabus', 'teaching'),
    '获奖证书': ('获奖', '一等奖', '二等奖', '三等奖', '竞赛证书'),
}
COMMON = {'材料','学习','模型','项目','研究','阶段','方案','使用','通过','结果','我们','可以',
          'that','this','with','from','using','were','have','for','and','the'}


def terms(text):
    words = set(re.findall(r'[a-z][a-z0-9-]{2,}', text.casefold()))
    for phrase in re.findall(r'[\u3400-\u9fff]+',text):
        words.update(phrase[i:i+3] for i in range(len(phrase)-2))
    return words-COMMON


def recommend(rows, tag, aliases=()):
    exact = tag.casefold()
    aliases = tuple(dict.fromkeys(word for word in (*ALTERNATIVES.get(exact, ()),*aliases) if word and word!=exact))
    prepared = [(row, terms(row['name']+' '+row['summary'][:500]+' '+row['text'][:5500])) for row in rows]
    occurrence = Counter(word for _, words in prepared for word in words)
    seeds = Counter(word for row,words in prepared
                    if any(label.casefold()==exact for label in row['hashtags']) for word in words)
    profile = sorted((word for word in seeds if occurrence[word]>seeds[word]
                      and occurrence[word]<=max(4,len(rows)*.42)),
                     key=lambda word:(-seeds[word]/occurrence[word],-seeds[word],word))[:45]
    matches = []
    for row, words in prepared:
        if any(label.casefold()==exact for label in row['hashtags']):
            continue
        title = (row['name']+' '+row['summary']).casefold()
        body = row['text'][:32000].casefold()
        shown = [term for term in aliases if term in title]
        found = [term for term in aliases if term in body]
        shared = [word for word in profile if word in words]
        score = 18*(exact in title)+10*(exact in body)+7*len(shown)+3*len(found)
        if score:
            evidence = '匹配词 · '+ '、'.join(dict.fromkeys(
                ([tag] if exact in title or exact in body else [])+shown+found))[:150]
        else:
            meaningful = [word for word in shared if word.isascii() or not any(
                word[:2]==s[-2:] or s[:2]==word[-2:] for s in shared if s!=word)]
            if len(shared)<4 or len(meaningful)<2:
                continue
            evidence = '与已标注文件共有术语 · '+ '、'.join(meaningful[:5])
        matches.append((score+min(len(shared),12), {'id':row['id'],'name':row['name'],'path':row['path'],'evidence':evidence}))
    return [row for _,row in sorted(matches,key=lambda item:(-item[0],item[1]['path']))[:12]]

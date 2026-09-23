"""最高法公报 HTML → 语料库 schema JSON（法发〔2016〕22号 电子数据规定）。

结构：条文号直接在段首（第X条　…），"一、一般规定"式节头分 5 节，
无编号序言一段；条文边界按中文序号顺序校验（与 parse_gazette 同纪律）。
"""
import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE / 'data/laws/extra'))
from parse_gazette import cn2int  # 同一中文数字实现，单一事实源

SRC = BASE / 'data/debug/fetch/edata.html'
OUT = BASE / 'data/laws/extra/e-evidence-reg.json'


def strip_tags(s: str) -> str:
    s = re.sub(r'<[^>]+>', '', s)
    return re.sub(r'[\s\u3000]+', '', s).replace('&nbsp;', '')


def main() -> None:
    html = SRC.read_text(encoding='utf-8', errors='ignore')
    blocks = re.findall(r'(<p[^>]*>[\s\S]*?</p>)', html)
    paras = [strip_tags(b) for b in blocks]
    paras = [p for p in paras if p]

    # 正文起点 = 规定标题段（第二次出现的标题——第一次在通知头）
    title = '关于办理刑事案件收集提取和审查判断电子数据若干问题的规定'
    tidx = [i for i, p in enumerate(paras) if p == title]
    start = tidx[-1] + 1
    end = next(i for i in range(start, len(paras)) if '施行' in paras[i])
    body = paras[start:end + 1]

    articles: list[dict] = []
    path: list[str] = []
    expect = 1
    cur: dict | None = None
    preamble = ''
    for p in body:
        h = re.match(r'^([一二三四五六七八九十]{1,3})、(.+)$', p)  # 节头
        if h and len(h.group(2)) <= 12:
            path = [p]
            continue
        m = re.match(r'^(第[一二三四五六七八九十百零]{1,12}条)(.*)$', p)
        if m:
            label, rest = m.group(1), m.group(2)
            num = cn2int(re.search(r'[一二三四五六七八九十百零]+', label).group(0))
            if num == expect:
                cur = {'articleNumber': num, 'displayNumber': label,
                       'path': list(path), 'text': rest}
                articles.append(cur)
                expect += 1
                continue
            if cur is not None:
                cur['text'] += p
            continue
        if cur is None:
            preamble += p              # 序言（无编号）
        else:
            cur['text'] += p

    nums = [a['articleNumber'] for a in articles]
    assert nums == list(range(1, len(nums) + 1)), f'缺口@{nums[:5]}…'
    for a in articles:
        assert len(a['text']) >= 4, (a['articleNumber'], a['text'])

    out_articles = []
    if preamble:
        out_articles.append({'articleNumber': 0, 'displayNumber': '序言',
                             'path': [], 'text': preamble, 'order': 1})
    out_articles += [{**a, 'order': i} for i, a in enumerate(articles,
                      len(out_articles) + 1)]

    out = {
        'id': 'e-evidence-reg',
        'officialId': '法发〔2016〕22号',
        'title': '关于办理刑事案件收集提取和审查判断电子数据若干问题的规定',
        'category': '规范性文件',
        'issuingAuthority': '最高人民法院、最高人民检察院、公安部',
        'promulgationDate': '2016-09-09',
        'effectiveDate': '2016-10-01',
        'status': 'effective',
        'source': 'http://gongbao.court.gov.cn/Details/bd16c955fa77106fa0c1f47fa89137.html',
        'paragraphCount': 0,
        'sectionCount': 0,
        'articleCount': len(articles),
        'sections': [],
        'articles': out_articles,
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'OK: {len(articles)} 条 + 序言{len(preamble)}字，5节头')
    print('第1条:', articles[0]['text'][:50])
    print('第22条:', next(a['text'] for a in articles if a['articleNumber'] == 22)[:50])
    print('末条:', articles[-1]['text'][:50])


if __name__ == '__main__':
    main()

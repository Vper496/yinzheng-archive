"""国务院公报 HTML → 语料库 schema JSON（公安部令159号《公安机关办理刑事案件程序规定》）。

解析纪律：公报正文每个条文/章头各占一个块级元素，条号/章号在加粗 <span> 内——
以 <p> 块边界切分，天然免疫条文内交叉引用；条号必须 1..N 连续才放行。
"""
import json
import re
from pathlib import Path

BASE = Path(__file__).resolve().parents[3]
SRC = BASE / 'data/debug/fetch/proc159.html'
OUT = BASE / 'data/laws/extra/police-procedure-reg.json'

CN = {'零': 0, '一': 1, '二': 2, '三': 3, '四': 4, '五': 5,
      '六': 6, '七': 7, '八': 8, '九': 9}


def cn2int(s: str) -> int:
    total, unit = 0, 0
    for c in s:
        if c in CN:
            unit = CN[c]
        elif c == '十':
            total += (unit or 1) * 10
            unit = 0
        elif c == '百':
            total += (unit or 1) * 100
            unit = 0
    return total + unit


def strip_tags(s: str) -> str:
    s = re.sub(r'<[^>]+>', '', s)
    return re.sub(r'[\s\u3000]+', '', s)


def main() -> None:
    html = SRC.read_text(encoding='utf-8', errors='ignore')
    blocks = re.findall(r'(<(?:p|h[1-6])[^>]*>[\s\S]*?</(?:p|h[1-6])>)', html)
    paras = [strip_tags(b) for b in blocks]
    paras = [p for p in paras if p]

    # 合并文本起点 = 第一个以"第一条"开头的段（决定部分的段落以"一、""六十二、"等打头）
    start = next(i for i, p in enumerate(paras) if p.startswith('第一条'))
    # 正文首章标题是 start 前一段（目录不含条目），左扩一段带上
    if re.match(r'^第[一二三四五六七八九十百零]{1,12}(编|章)', paras[start - 1]):
        start -= 1
    # 终点 = "…（公安部令第95号）同时废止。"段（第388条，合并文本最后一条）
    end = next(i for i in range(start, len(paras))
               if '同时废止' in paras[i])
    body = paras[start:end + 1]

    articles: list[dict] = []
    path: list[tuple[str, str]] = []   # (编|章|节, 展示文本)
    expect = 1
    cur: dict | None = None
    for p in body:
        m = re.match(r'^(第[一二三四五六七八九十百零]{1,12}条)(.*)$', p)
        if m:
            label, rest = m.group(1), m.group(2)
            num = cn2int(re.search(r'[一二三四五六七八九十百零]+', label).group(0))
            if num == expect:          # 新条起点
                cur = {'articleNumber': num, 'displayNumber': label,
                       'path': [t for _, t in path], 'text': rest}
                articles.append(cur)
                expect += 1
                continue
            if cur is not None:        # 条内交叉引用句，并回当前条
                cur['text'] += p
            continue
        h = re.match(r'^(第[一二三四五六七八九十百零]{1,12}(编|章|节))(.*)$', p)
        if h and len(h.group(3)) <= 30:  # 章节头：短段；长句=交叉引用
            kind, entry = h.group(2), h.group(1) + h.group(3)
            rank = {'编': 1, '章': 2, '节': 3}[kind]
            path = [x for x in path if {'编': 1, '章': 2, '节': 3}[x[0]] < rank]
            path.append((kind, entry))
            cur = None
            continue
        if cur is not None:
            cur['text'] += p

    nums = [a['articleNumber'] for a in articles]
    assert nums == list(range(1, len(articles) + 1)), \
        f'缺口: {[n for n in range(1, nums[-1] + 1) if n not in set(nums)][:10]}'
    for a in articles:
        assert len(a['text']) >= 4, (a['articleNumber'], a['text'])

    out = {
        'id': 'police-procedure-reg',
        'officialId': '公安部令第159号',
        'title': '公安机关办理刑事案件程序规定',
        'category': '部门规章',
        'issuingAuthority': '公安部',
        'promulgationDate': '2020-07-20',
        'effectiveDate': '2020-09-01',
        'status': 'effective',
        'source': 'https://www.gov.cn/gongbao/content/2020/content_5549884.htm',
        'paragraphCount': 0,
        'sectionCount': 0,
        'articleCount': len(articles),
        'sections': [],
        'articles': [{**a, 'order': i} for i, a in enumerate(articles, 1)],
    }
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f'OK: {len(articles)} 条（第1条…第{articles[-1]["articleNumber"]}条）')
    print('首条:', articles[0]['text'][:40])
    print('202条:', next(a['text'] for a in articles if a['articleNumber'] == 202))
    print('末条:', articles[-1]['text'][:60])
    chs = sorted({tuple(a['path']) for a in articles})
    print(f'章节组合 {len(chs)} 个，前2: {chs[:2]}')


if __name__ == '__main__':
    main()

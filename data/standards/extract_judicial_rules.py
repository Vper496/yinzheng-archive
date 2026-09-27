"""从 2117 条裁判规则库（MIT）精选三案由口径卡片 → element_rules.yaml。

数据源：laubeing-droid/unified-legal-ai-cn（MIT）
本地快照：学习资料/github调研/Greater-China-Legal/.../rules_v2026.06.json
精选纪律：每案由 ≤6 条，只保留 案由/争议焦点/裁判规则/判断标准/法条依据 五字段，
压缩成口径卡片（builder 提示词直接消费，控 prompt 体积）。
"""

import json
from pathlib import Path

SRC = (
    Path(__file__).resolve().parents[4]
    / "学习资料/github调研/Greater-China-Legal/plugins/legal-atomic/cn-judicial-rules/data/rules_v2026.06.json"
)
OUT = Path(__file__).resolve().parents[1] / "judicial_rules.json"

CASE_MATCH = {
    "crime224": ["合同诈骗"],
    "crime266": ["电信网络诈骗", "电信诈骗", "网络诈骗"],
    "crime176": ["非法吸收公众存款", "非法集资"],
}


def main() -> int:
    db = json.loads(SRC.read_text(encoding="utf-8"))
    rules = db["rules"]
    out = {
        "_source": "laubeing-droid/unified-legal-ai-cn（MIT License）权威裁判规则数据库",
        "_license": "MIT — 分发时须保留上游版权声明（见 data/standards/LICENSE-judicial-rules.txt）",
        "_extracted": "2026-09-24，精选口径卡片（每案由≤6条）",
    }
    for crime_id, keywords in CASE_MATCH.items():
        hits = []
        for r in rules:
            hay = str(r.get("案由", "")) + str(r.get("关键词", "")) + str(r.get("争议焦点", ""))
            if any(k in hay for k in keywords):
                hits.append(r)
        # 排序：诈骗类冲突优先（我们演示案由），截 6 条
        cards = []
        for r in hits[:6]:
            cards.append(
                {
                    "案由": r.get("案由", ""),
                    "争议焦点": str(r.get("争议焦点", ""))[:80],
                    "裁判规则": str(r.get("裁判规则", ""))[:150],
                    "判断标准": str(r.get("判断标准", ""))[:200],
                    "法条依据": str(r.get("法条依据", ""))[:120],
                }
            )
        out[crime_id] = {"total_in_db": len(hits), "rules": cards}
        print(f"{crime_id}: 库内命中 {len(hits)}，精选 {len(cards)} 条")

    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"→ {OUT}")
    return 0


if __name__ == "__main__":
    sys_exit = main()
    raise SystemExit(sys_exit)

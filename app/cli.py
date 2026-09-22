"""印证 · 命令行入口：一条命令跑完整案审流水线（Mock 或真实模式）。

用法：python -m app.cli data/cases/caseA_demo.json [--fixture data/cases/caseA_fixture.json]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import export_disclosure, llm_ready
from .orchestrator import load_materials, load_rules, review


def main():
    ap = argparse.ArgumentParser(prog="印证案审")
    ap.add_argument("case", help="卷宗 JSON 路径")
    ap.add_argument("--rules", default="data/standards/element_rules.yaml")
    ap.add_argument("--fixture", default=None, help="Mock 联调样例 JSON 路径（测试用）")
    args = ap.parse_args()

    materials = load_materials(args.case)
    case_id = materials[0]["case_id"]
    rules = load_rules(args.rules)

    fixture = None
    if args.fixture:
        raw = json.loads(Path(args.fixture).read_text(encoding="utf-8"))
        builder_val = raw.get("builder", {})
        # 直接构造 fixture dict（json 文件不便写 python 引用）
        fixture = {"builder": builder_val}

    findings, coverage, events, record, logs = review(materials, rules, "crime224" if "hetong" not in args.case else "crime224", case_id, fixture=fixture)

    print("=" * 56)
    print(f"印证 · 案审报告 ｜ 案例 {case_id}（crime224 合同诈骗）")
    print("=" * 56)
    for e in events:
        print(f"[{e.stage:>11}] {e.action}" + (f" ｜ {e.detail}" if e.detail else ""))
    print("-" * 56)
    from .schemas import SEVERITY_ZH, TYPE_ZH
    for i, c in enumerate(findings, 1):
        print(f"{i}. 【{TYPE_ZH[c.type]}·{SEVERITY_ZH[c.severity]}】{c.statement}")
        for cit in c.citations:
            loc = cit.locator or {}
            print(f"     ↳ 依据[{cit.material_id} §段{loc.get('seq','?')}] {cit.quoted_text[:40]}…（{loc.get('path', cit.state)} {loc.get('score','')}）")
        if c.remediation:
            print(f"     ↳ 补证方向：{c.remediation}")
    print("-" * 56)
    print("审计记录：" + json.dumps(record.model_dump(mode="json"), ensure_ascii=False))
    print("模型就绪状态：" + json.dumps(llm_ready(), ensure_ascii=False),
          "（false=Mock 模式）")
    print("AI 申报数据：" + json.dumps(export_disclosure(), ensure_ascii=False)[:160], "…")


if __name__ == "__main__":
    main()

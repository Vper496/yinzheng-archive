"""语料结构校验器（蒋宇翔 · data/laws）。

对 laws/*.json 逐部做结构校验（零转换原则：只校验不改写，快照原样即下游输入）。
严格项（违例即失败）：id/title/status 非空、articles 非空且逐条 {id, articleNumber,
displayNumber, text} 合法、条内 id 唯一、articleCount 对账。
宽松项（缺字段仅告警）：officialId/category/issuingAuthority/日期/source/sections——
上游 412 部存在少量历史文书缺这些元数据，不影响 build_laws.py 消费。
只用标准库；指导案例/公报案例的抽验走人工记录（docs/materials/语料抽验记录.md），不在本器范围。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SNAPSHOT = Path(__file__).resolve().parent / "raw" / "chinese-law-corpus-ce5e48b"
ARTICLE_ID_RE = re.compile(r"^[a-z0-9-]+-\d{4,}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED_META = ("id", "title", "status")
WARN_META = ("officialId", "category", "issuingAuthority", "promulgationDate", "effectiveDate", "source")

# 上游已知数据缺陷（raw 只进不改，缺陷如实放行并留痕；待上游仓库修复后移除对应条目）。
# 详见 docs/materials/语料抽验记录.md 上游缺陷 #1。
KNOWN_UPSTREAM_DEFECTS = {
    "sfjs-a2df6ac48b": "修正决定文本被上游误并入条文块，产生重复的第一条 id（raw 原样保留）",
}


def validate_law(data: dict) -> tuple[list[str], list[str]]:
    """校验单部法律 JSON，返回 (errors, warnings)。"""
    errors: list[str] = []
    warnings: list[str] = []
    law_id = data.get("id", "<缺id>")

    for key in REQUIRED_META:
        if not str(data.get(key, "")).strip():
            errors.append(f"{law_id}: 必填元数据 {key} 缺失或为空")
    for key in WARN_META:
        if key not in data:
            warnings.append(f"{law_id}: 元数据 {key} 缺失（宽松项）")
    for key in ("promulgationDate", "effectiveDate"):
        v = data.get(key)
        if isinstance(v, str) and v.strip() and not DATE_RE.match(v.strip()):
            warnings.append(f"{law_id}: {key} 非 YYYY-MM-DD 格式：{v}")

    articles = data.get("articles")
    if not isinstance(articles, list) or not articles:
        errors.append(f"{law_id}: articles 缺失或为空")
        return errors, warnings

    seen: set[str] = set()
    for i, art in enumerate(articles):
        where = f"{law_id} 第{i + 1}条"
        if not isinstance(art, dict):
            errors.append(f"{where}: 非对象")
            continue
        aid = str(art.get("id", ""))
        if not ARTICLE_ID_RE.match(aid):
            errors.append(f"{where}: 条文 id 非法：{aid!r}")
        if aid in seen:
            errors.append(f"{where}: 条文 id 重复：{aid}")
        seen.add(aid)
        num = art.get("articleNumber")
        if not isinstance(num, int) or num < 1:
            errors.append(f"{where}: articleNumber 非正整数：{num!r}")
        if not str(art.get("displayNumber", "")).strip():
            errors.append(f"{where}: displayNumber 为空")
        if not str(art.get("text", "")).strip():
            errors.append(f"{where}: text 为空")

    declared = data.get("articleCount")
    if isinstance(declared, int) and declared != len(articles):
        errors.append(f"{law_id}: articleCount={declared} 与实际 {len(articles)} 不符")
    return errors, warnings


def validate_snapshot(snapshot: Path = SNAPSHOT) -> tuple[int, int, list[str]]:
    """遍历快照全部法律文件，返回 (部数, 警告数, errors)。"""
    errors: list[str] = []
    warn_count = 0
    count = 0
    for path in sorted(snapshot.glob("laws/*.json")):
        if path.name == "index.json":
            continue
        count += 1
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            errors.append(f"{path.name}: JSON 解析失败 {e}")
            continue
        file_errors, warnings = validate_law(data)
        if file_errors and path.stem in KNOWN_UPSTREAM_DEFECTS:
            warnings.append(
                f"{path.stem}: 已知上游缺陷豁免（{KNOWN_UPSTREAM_DEFECTS[path.stem]}）——"
                f"{len(file_errors)} 条错误降级留痕，不计入拦截"
            )
            file_errors = []
        warn_count += len(warnings)
        errors.extend(file_errors)
    return count, warn_count, errors


def main() -> int:
    if not SNAPSHOT.exists():
        print(f"[validate] 快照目录不存在：{SNAPSHOT}", file=sys.stderr)
        return 1
    count, warn_count, errors = validate_snapshot()
    for e in errors[:50]:
        print(f"[validate] 违例：{e}", file=sys.stderr)
    if len(errors) > 50:
        print(f"[validate] …共 {len(errors)} 条违例（仅显示前 50）", file=sys.stderr)
    print(f"[validate] 校验 {count} 部：errors={len(errors)} warnings={warn_count}（宽松项告警不拦截）")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())

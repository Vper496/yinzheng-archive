"""印证 · 数据契约实现 — 对齐 docs/contracts/data-contracts.md v0.1（定稿人：刘政）。

三类结论措辞口径冻结（不得自创同义词）：
  gap = 要件证据缺口 / conflict = 材料间事实冲突 / procedure = 取证程序瑕疵
核心不变量：
  Citation 两态（claim/verified）——模型无权写 verified（仓库红线5）
  Finding.gap 类无原文引用，grounding = rule_ref + search_log_ids（D8）
  SearchLog 由检索基础设施落盘，模型只能引用 log_id（Q4 复审修正）
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

DocType = Literal[
    "讯问笔录",
    "询问笔录",
    "司法审计报告",
    "合同",
    "发票",
    "银行流水",
    "提取笔录",
    "价格认定书",
    "其他",
]

CaseId = Literal["A", "B", "C", "BLIND"]
"""案例编号。A/B/C = 正式案例；BLIND = 盲测/动态卷宗槽。

BLIND 依 D24（2026-09-24，裁定人刘政）——盲测卷宗与正式案例数据空间隔离
（data/cases/BLIND/），报告文件名携带盲测批次。契约 §1.1 规则 1 的冻结集
据此由三值扩为四值（正式案例三值不变，新增的是盲测专用槽）。
"""


class Material(BaseModel):
    """卷宗解析最小单元（段落级，生成端与解析端共用一头定死）。

    P0-1 加固（对齐契约 §1）：校验只拒收、绝不自动修补——格式非法直接 ValidationError，
    text 原文尤其如此（不清洗不改写是溯源红线）。位数上限未定（仲裁项），不硬编码。
    """

    material_id: str  # 正式案例三段；BLIND 会话四段，含唯一 session_id
    case_id: CaseId
    doc_type: DocType
    title: str
    source_file: str  # 必须位于 data/cases/{case_id}/ 下
    page: int = Field(default=0, ge=0)  # docx 记 0
    seq: int = Field(ge=1)  # 段落序号（从 1）
    text: str = Field(min_length=1)  # 段落原文，不清洗不改写（溯源对象）
    meta: dict | None = None  # speaker/date/amount 等检索加权槽位

    @model_validator(mode="after")
    def _check_contract_invariants(self) -> Material:
        parts = self.material_id.split("-")
        if self.case_id == "BLIND":
            valid = (
                len(parts) == 4
                and parts[0] == "BLIND"
                and parts[1].isascii()
                and parts[1].isalnum()
                and 6 <= len(parts[1]) <= 32
                and parts[2].isdigit()
                and parts[3].isdigit()
            )
            if not valid:
                raise ValueError(
                    "BLIND material_id 必须形如 BLIND-{session_id}-{doc_seq}-{para_seq}，"
                    f"实际：{self.material_id}"
                )
        elif len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
            raise ValueError(
                f"material_id 必须形如 {{case_id}}-{{doc_seq}}-{{para_seq}}（如 A-03-012），"
                f"实际：{self.material_id}"
            )
        if parts[0] != self.case_id:
            raise ValueError(
                f"material_id 前缀 {parts[0]} 与 case_id {self.case_id} 不一致（契约 §1）"
            )
        prefix = f"data/cases/{self.case_id}/"
        if not self.source_file.startswith(prefix):
            raise ValueError(f"source_file 必须位于 {prefix} 下（契约 §1）")
        if self.case_id == "BLIND":
            source_parts = self.source_file.split("/")
            if (
                len(source_parts) != 6
                or source_parts[3] != "sessions"
                or source_parts[4] != parts[1]
            ):
                raise ValueError("BLIND material_id 会话号必须与 source_file 会话目录一致")
        if not self.text.strip():
            raise ValueError("text 不得为空白（原文不清洗——空白段直接拒收）")
        return self


class SearchLog(BaseModel):
    """检索日志——由检索基础设施落盘生成，模型只能引用 log_id（Q4 修正核心）。"""

    log_id: str  # L-{run_id}-{n}
    run_id: str
    query: str
    hits: list[dict]  # [{material_id, score}] top-k 原样记录
    ts: datetime = Field(default_factory=datetime.now)


class Citation(BaseModel):
    """引用：claim/verified 两态。Builder 只产 claim；verified 由 Locator 独立产生。"""

    state: Literal["claim", "verified"] = "claim"
    material_id: str
    quoted_text: str  # Builder 主张的被引片段
    locator: dict | None = None  # verified 态：{path, page, span, score}

    @property
    def is_verified(self) -> bool:
        return self.state == "verified" and self.locator is not None


FINDING_DIMENSION = {"procedure": "legality", "conflict": "authenticity", "gap": "relevance"}
"""三类发现 → 证据三性归属（D27）：程序瑕疵=合法性；材料矛盾=客观性（真实性）；
要件缺口=关联性（待证事实的证明链断裂）。学理四层框架第一层的机器化落地。"""


def dimension_of(finding_type: str) -> str:
    return FINDING_DIMENSION.get(finding_type, "legality")


class Finding(BaseModel):
    """系统最终输出（三类措辞口径冻结，见 docs/contracts/data-contracts.md §2）。"""

    finding_id: str = ""  # F-{case_id}-{n}（Adjudicator 编号）
    type: Literal["gap", "conflict", "procedure"]
    # 证据三性归属（D27，2026-09-25）：把结论挂到学理四层框架的第一层。
    # legality=合法性（取证程序合规）／authenticity=客观性（真实性、材料间矛盾）
    # ／relevance=关联性（要件证据缺口、与待证事实关联缺失）
    dimension: Literal["legality", "authenticity", "relevance"] = "legality"
    severity: Literal["high", "medium", "low"] = "medium"
    statement: str  # gap 类必须以"在已检索范围内未发现"开头
    rule_ref: str  # 如 R-crime224-elm3（指向 data/rules/ YAML）
    evidence_refs: list[str] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)  # gap 类为空
    search_log_ids: list[str] = Field(default_factory=list)  # gap 类必填 ≥1
    remediation: str = ""
    audit_hash: str = ""  # 结论集 SHA-256 链一环

    @property
    def grounded(self) -> bool:
        """gap：rule_ref + search_log_ids；其余：全部 citations verified。"""
        if self.type == "gap":
            return bool(self.rule_ref) and len(self.search_log_ids) >= 1
        return bool(self.citations) and all(c.is_verified for c in self.citations)


SEVERITY_ZH = {"high": "高", "medium": "中", "low": "低"}
TYPE_ZH = {"gap": "要件证据缺口", "conflict": "材料间事实冲突", "procedure": "取证程序瑕疵"}


class CoverageJudgment(BaseModel):
    """兼容旧 Builder 的内部覆盖草稿结构；不代表最终覆盖状态。"""

    element_id: str  # 如 elm3（规则文件内唯一）
    crime_id: str  # 如 crime224
    # 五态（D23，2026-09-25 采纳）：覆盖判定之外，支持"本案无需考察"与"学理存在争议"
    verdict: Literal["covered", "partial", "missing", "not_applicable", "disputed"]
    search_log_ids: list[str] = Field(default_factory=list)
    confidence: float = 0.0  # 旧草稿字段；当前流程不据此触发严重度升级
    linked_material_ids: list[str] = Field(default_factory=list)
    note: str = ""


EVENT_TYPES = (
    "stage_started",
    "finding_intercepted",
    "finding_released",
    "stage_completed",
    "run_completed",
    "builder_progress",
    "review_progress",
    "jev_review",
    "jev_degraded",
)


class PipelineEvent(BaseModel):
    """流水线事件：前端多智能体协作可视化的数据源（结构 D21 裁定，2026-09-23）。

    - event_type 枚举（D21「不够再加」预授权，D22 增补 builder_progress——仅真实模式
      流式构建过程出现，Mock 复放路径不发射）：stage_started / finding_intercepted /
      finding_released / stage_completed / run_completed / builder_progress；
    - stage 枚举同为「不够再加」：D26 后增 corroboration（待核材料关联与链路计算摘要，
      stage_started/stage_completed 两事件，payload 带候选关联/closure，不认定证明力）；
    - message 承载人类可读文本（原 action/detail 合并）——CLI 打印与前端兜底显示用，
      **任何消费方禁止解析 message 内容**（语义只看 event_type + payload）；
    - seq 从 1 起全局递增，SSE Last-Event-ID 断线续传依赖。
    """

    seq: int = Field(strict=True, ge=1)
    stage: Literal[
        "builder", "reconciler", "auditor", "adjudicator", "corroboration", "jev", "done"
    ]
    event_type: Literal[
        "stage_started",
        "finding_intercepted",
        "finding_released",
        "stage_completed",
        "run_completed",
        "builder_progress",
        "review_progress",
        "jev_review",
        "jev_degraded",
    ]
    payload: dict = Field(default_factory=dict)
    message: str
    ts: datetime = Field(default_factory=datetime.now)


class AuditRecord(BaseModel):
    """案审记录：运行身份、模型观察、阶段状态与待人工审批的结果快照。"""

    case_id: str
    run_id: str = ""
    crime_id: str = ""
    reviewed_at: datetime = Field(default_factory=datetime.now)
    models: dict[str, str]
    prompt_versions: dict[str, str]
    conclusions_sha256: str
    finding_count: int
    intercepted: int
    escalation_count: int = 0
    search_logs: list[SearchLog] = Field(default_factory=list)
    coverage: list[dict[str, Any]] = Field(default_factory=list)
    pending_review: list[dict[str, Any]] = Field(default_factory=list)
    corroboration: list[dict[str, Any]] = Field(default_factory=list)
    closure: dict[str, Any] = Field(default_factory=dict)
    completion_status: Literal["complete", "unverified", "incomplete"] = "incomplete"
    stage_statuses: dict[str, str] = Field(default_factory=dict)
    fact_registry: dict[str, Any] | None = None
    retrieval_hints: list[dict[str, Any]] = Field(default_factory=list)
    model_observations: list[dict[str, Any]] = Field(default_factory=list)
    result_snapshot: dict[str, Any] = Field(default_factory=dict)
    human_approval_required: bool = True
    approval_status: Literal["pending"] = "pending"

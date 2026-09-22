# P0-1 Material 契约定稿 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans（或 subagent-driven-development）
> 按任务逐个执行。步骤用 checkbox（`- [ ]`）跟踪。开工前读 `docs/progress/bixin.md` 续上下文。

**Goal:** 把 Material 契约从草案变定稿——在刘政骨架 `app/schemas.py` 的 Material 上加固校验
（Field 约束 + 跨字段校验 + 九值口径测试），契约 §1 定稿稿交刘政仲裁。

**Architecture:** 契约即代码，且**单一事实源只有一处**：`app/schemas.py`（刘政 f0aba85 已代码化全部契约类）。
本计划**不新建 `app/contracts/` 模块、不复制字段**——另立 Material 定义 = 口径分裂（bixin.md findings）。
只给现有 Material 类加约束，Literal 已保证 doc_type 九值，补 material_id/case_id/source_file/page/seq/text 校验。

**Tech Stack:** Python 3.12 · pydantic v2（已装）· pytest（已装）· ruff（Task 1 补）

**Spec:** `docs/contracts/data-contracts.md` §1（Material）；基线 main ≥ a18ca3d（骨架合入后）

## Global Constraints

- 字段名与 data-contracts.md §1 表格逐字一致，不得自创同义词（AGENTS.md 代码风格 4）
- `material_id` 格式 `{case_id}-{doc_seq}-{para_seq}`（如 `A-03-012`）；`case_id` ∈ {A, B, C}；
  **位数上限契约未定，暂不硬编码**（留给仲裁），只校验"数字段+前缀一致"
- `doc_type` 九值：讯问笔录/询问笔录/司法审计报告/合同/发票/银行流水/提取笔录/价格认定书/其他
  （schemas.py 已用 Literal 冻结，**不改 StrEnum**——最小扰动已合入的骨架）
- `text` 为段落原文，**不清洗不改写**——模型层不做任何 normalize
- `page` docx 记 0；`seq` 从 1 起；`source_file` 必须位于 `data/cases/{case_id}/` 下
- 越界提醒：刘政侧 P1 必改 5 条（span 坐标/假检索/审计标注/链式哈希/json 围栏）**不在本计划内**，勿越界代改
- 红线：禁真实卷宗/涉密数据，本模型只收合成数据（AGENTS.md 红线 2）

---

### Task 1: 工程化收尾（ruff 补位 + 基线绿）

**Files:**
- Modify: `requirements.txt`（追加 ruff）
- Create: `ruff.toml`
- Modify: `.gitignore`（追加 Python 运行时产物）
- Test: 全量 `pytest`（刘政 4 项基线测试必须保持绿）

**Interfaces:**
- Produces: `ruff` 可用的 lint/format 环境（后续所有 P0 任务的 CI 门槛）

- [ ] **Step 1: `requirements.txt` 文件尾追加一行**

```
ruff>=0.6
```

- [ ] **Step 2: 写 `ruff.toml`**

```toml
line-length = 100
target-version = "py312"

[lint]
select = ["E", "F", "I", "UP"]
```

- [ ] **Step 3: `.gitignore` 文件尾追加**

```gitignore

# Python 运行时产物
__pycache__/
*.egg-info/
.pytest_cache/
.ruff_cache/
.venv/
```

- [ ] **Step 4: 安装并验证基线绿**

Run: `pip install -r requirements.txt && pytest -v && ruff check app tests`
Expected: 既有测试 4/4 PASS；ruff 若报骨架存量违规——只记录不修（归刘政小清理），本计划新增代码必须 0 违规

- [ ] **Step 5: Commit**

```bash
git add requirements.txt ruff.toml .gitignore
git commit -m "chore(app): 补 ruff 门槛与 Python gitignore——P0 起全量 lint（P0-1 收尾）"
```

### Task 2: Material 加固（测试先行）

**Files:**
- Modify: `app/schemas.py`（仅 Material 类：Field 约束 + model_validator）
- Test: `tests/test_material_contract.py`（新建；与刘政 tests/test_pipeline_mock.py 同级平铺）

**Interfaces:**
- Consumes: `app.schemas.Material`（现有，f0aba85）
- Produces: 加固后的 `Material`——P0-3 ingest、P0-4 生成器、P0-2 语料切分共同 import；**接口签名不变**（纯约束收紧）

- [ ] **Step 1: 写失败测试 `tests/test_material_contract.py`**

```python
"""Material 契约加固用例：合法往返 + 契约约束逐条拒绝。字段口径见 data-contracts.md §1。"""
import pytest
from pydantic import ValidationError

from app.schemas import Material


def _make(**over: object) -> dict:
    base: dict = {
        "material_id": "A-03-012",
        "case_id": "A",
        "doc_type": "司法审计报告",
        "title": "司法审计报告(节选)",
        "source_file": "data/cases/A/03_审计报告.docx",
        "page": 0,
        "seq": 12,
        "text": "经审计，张某于2024年3月5日至7日分三笔将79.5万元转入其个人账户……",
        "meta": {"amount": 795000, "date_range": ["2024-03-05", "2024-03-07"]},
    }
    base.update(over)
    return base


def test_contract_example_roundtrip() -> None:
    m = Material(**_make())
    assert m.doc_type == "司法审计报告"
    assert m.text.startswith("经审计")  # 原文保真：模型层不做任何清洗改写


def test_docx_page_zero_and_seq_from_one() -> None:
    assert Material(**_make(page=0, seq=1)).page == 0


def test_meta_optional() -> None:
    assert Material(**_make(meta=None)).meta is None


@pytest.mark.parametrize(
    "bad",
    [
        {"doc_type": "审计报告"},  # 不在九值枚举内，不得自创同义词
        {"material_id": "B-03-012"},  # 前缀与 case_id 不一致
        {"material_id": "A-文档3-段12"},  # 非数字段拒绝；位数上限待仲裁暂不限制
        {"case_id": "D"},  # case_id 只能 A/B/C
        {"source_file": "data/cases/B/03_审计报告.docx"},  # 路径必须在本案例目录下
        {"page": -1},
        {"seq": 0},
        {"text": ""},
        {"title": ""},
    ],
)
def test_contract_violations_rejected(bad: dict) -> None:
    with pytest.raises(ValidationError):
        Material(**_make(**bad))


def test_pipeline_mock_still_green() -> None:
    """加固必须不破坏刘政骨架既有用法：契约示例结构可正常构造。"""
    m = Material(**_make(meta=None))
    assert m.material_id == "A-03-012"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_material_contract.py -v`
Expected: 9 项拒绝用例 FAIL（当前 Material 无约束），3 项合法用例 PASS

- [ ] **Step 3: 加固 `app/schemas.py` 的 Material 类（只动这一个类）**

```python
class Material(BaseModel):
    """卷宗解析最小单元（段落级，生成端与解析端共用一头定死）。

    约束（P0-1 加固）：material_id 数字段+case_id 前缀一致；source_file 必须在本案例目录下；
    page≥0（docx 记 0）、seq≥1；text 非空且不清洗不改写。位数上限待仲裁暂不硬编码。
    """
    model_config = {"str_strip_whitespace": False}  # 原文保真：连首尾空白都不动

    material_id: str = Field(pattern=r"^[A-C]-\d+-\d+$")   # {case_id}-{doc_seq}-{para_seq}
    case_id: str = Field(pattern=r"^[A-C]$")
    doc_type: DocType
    title: str = Field(min_length=1)
    source_file: str = Field(min_length=1)                 # 相对路径 data/cases/{case_id}/...
    page: int = Field(default=0, ge=0)                     # docx 记 0
    seq: int = Field(ge=1)                                 # 段落序号（从 1）
    text: str = Field(min_length=1)                        # 段落原文，不清洗不改写（溯源对象）
    meta: Optional[dict] = None                            # speaker/date/amount 等检索加权槽位

    @model_validator(mode="after")
    def _cross_field_consistent(self) -> "Material":
        if not self.material_id.startswith(f"{self.case_id}-"):
            raise ValueError(f"material_id 必须以 case_id 前缀开头：{self.material_id} vs {self.case_id}")
        if not self.source_file.startswith(f"data/cases/{self.case_id}/"):
            raise ValueError(f"source_file 必须位于 data/cases/{self.case_id}/ 下：{self.source_file}")
        return self
```

（文件头部 import 相应补 `model_validator`；DocType Literal 原样不动。）

- [ ] **Step 4: 全量测试 + ruff**

Run: `pytest -v && ruff check app tests`
Expected: 新 12 项 + 刘政基线 4 项全 PASS（骨架 mock 数据均为合法 id，不应破）；新增改动 ruff 0 违规

- [ ] **Step 5: Commit**

```bash
git add app/schemas.py tests/test_material_contract.py
git commit -m "feat(contracts): Material 加固——id/路径/序号跨字段校验+契约用例12项（P0-1）"
```

### Task 3: 契约文档定稿稿 + 仲裁 PR

**Files:**
- Modify: `docs/contracts/data-contracts.md`（§1 小节头加 Python 落位说明）
- Modify: `docs/contracts/README.md`（data-contracts 状态：草案 → 定稿候选）

**Interfaces:**
- Consumes: Task 2 加固后的 `app/schemas.py`（文档引用其路径）
- Produces: 刘政仲裁清单（PR 描述内）

- [ ] **Step 1: 编辑 `docs/contracts/data-contracts.md`**

在 `## 1. Material（材料分段）— 毕鑫出初稿` 标题行之后插入：

```markdown
> **Python 落位（P0-1 定稿稿）：`app/schemas.py` 的 `Material` 单一事实源（pydantic）——
> ingest 与案例生成器共用该类，字段以代码为准。material_id 各段位数上限契约暂不限定，待仲裁。
```

- [ ] **Step 2: 编辑 `docs/contracts/README.md`**

责任表中 `data-contracts.md` 行状态列：`草案` → `定稿候选（Material 部分，2026-09-22 毕鑫）`

- [ ] **Step 3: 开分支提 PR 交刘政仲裁**

```bash
git checkout -b feat/contracts-material-finalize
git add docs/contracts/data-contracts.md docs/contracts/README.md
git commit -m "docs(contracts): Material 定稿稿——Python 落位 schemas.py 单一模型，交刘政仲裁"
git push -u origin feat/contracts-material-finalize
```

PR 描述必须含（纪律 2/8）：
1. `pytest -v` + `ruff check` 实跑输出（16 项测试全过的证据）；
2. 仲裁清单三条：① material_id 位数上限是否收紧为固定位（如 doc_seq 2 位 / para_seq 3 位）；
   ② `meta` 槽位口径——检索加权字段的允许键要不要枚举冻结；③ `其他` 枚举值是否保留（防止分类偷懒）；
3. 声明 AI 使用：`docs/ai-usage.md` 毕鑫节登记一行（模型 GLM-5.3-Flash，占比估算，自研=口径拍板与用例设计）。

- [ ] **Step 4: 合入后按契约区流程第 3 步登记适配任务**（ingest/agents 两侧 owner 各自 progress 一行）

---

## Self-Review 记录

- Spec 覆盖：§1 全部 8 字段 + 枚举 9 值 + material_id 格式 + text 不改写 → Task 2 逐条有测试对应 ✓
- 与骨架的关系：只动 `Material` 一个类，接口签名不变；`test_pipeline_mock_still_green` 防回归 ✓
- 占位符扫描：无 TBD/TODO；"位数上限待仲裁"是显式留给刘政的开放决策并写进 PR 清单，非占位 ✓
- 类型一致性：`Material`/`DocType` 命名与 schemas.py 现状一致（DocType 保持 Literal）✓

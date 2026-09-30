"""Generate a wholly fictional injury dossier before the dual-live regression."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.schemas import Material

ROOT = Path(__file__).resolve().parent
SESSION = "test23401"
LABEL = "全合成测试材料；人名、地点、机构和编号均为虚构，仅用于系统能力验证。"
DOCUMENTS = [
    (
        "01_受案与身份记录.txt",
        "其他",
        "受案与身份记录",
        [
            LABEL,
            "2026年7月12日20时05分，青岚市一处店铺门口发生甲某与乙某之间的肢体冲突。甲某身份核对为36岁成年人，乙某为34岁成年人；没有精神异常或未成年线索。",
            "现场接警人员将甲某带回调查，乙某送医。本案没有死亡、严重残疾或重伤诊断材料。",
        ],
    ),
    (
        "02_乙某陈述.txt",
        "询问笔录",
        "乙某陈述",
        [
            LABEL,
            "乙某说：双方因排队口角，我先推了甲某肩膀一下，随后退开；甲某用手打了我的左前臂两下，我说疼后他停止。",
            "乙某当晚左前臂肿痛，现场照片也拍摄左前臂。乙某陈述未提出对鉴定程序的异议，尚未收到正式鉴定结论通知。",
        ],
    ),
    (
        "03_甲某讯问笔录.txt",
        "讯问笔录",
        "甲某讯问笔录",
        [
            LABEL,
            "甲某说：乙某推我后已退开，我因生气用手击打乙某左前臂两下，听见他说疼就停了。我没有使用刀或棍，也没有想把人打死。",
            "甲某及两名记录人员在笔录末页签名。笔录按成年人一般程序制作。",
        ],
    ),
    (
        "04_目击证言及视频提取.txt",
        "提取笔录",
        "目击证言及视频提取",
        [
            LABEL,
            "证人丙某看见乙某先推甲某肩膀，乙某随后退开，甲某用手向乙某左前臂击打两下后停止；现场未见任何人持刀或棍。",
            "视频记录20时05分发生上述冲突，画面显示击打位置为乙某左前臂。提取记录注明视频时间与现场时钟一致，过程由两名人员在场并签名。",
            "视频文件SIM-VIDEO-234是演示文件名。校验字段SIM-HASH-234仅供字段抽取测试，不是真实哈希，不能据此判断取证违法。",
        ],
    ),
    (
        "05_病历影像与伤情照片.txt",
        "其他",
        "病历影像与伤情照片",
        [
            LABEL,
            "2026年7月12日21时10分，乙某急诊病历记载左前臂压痛肿胀。影像编号XR041，拍摄部位左前臂，诊断左尺骨骨折；右前臂未见损伤。病历与影像报告由医师签名。",
            "照片编号PHOTO041显示乙某左前臂肿胀，拍摄登记与病历身份一致。病历未直接给出法医学损伤等级。",
        ],
    ),
    (
        "06_损伤程度鉴定意见.txt",
        "其他",
        "损伤程度鉴定意见",
        [
            LABEL,
            "鉴定机构及鉴定人员资质证明、委托书和鉴定人签名随文附列，名称均为安全演示化名。鉴定对象为乙某，意见编号JD041，版本V1，签发日期2026年8月20日。",
            "JD041版本V1引用影像XR041，写明乙某右尺骨骨折，损伤程度为轻伤二级。报告没有左右侧差异的解释，没有注明引用了其他影像。",
            "鉴定记录列有损伤当日病历及恢复期检查，未记载后续修订或替换V1版本。",
        ],
    ),
    (
        "07_鉴定机构签发登记.txt",
        "其他",
        "鉴定机构签发登记",
        [
            LABEL,
            "鉴定机构签发登记载明乙某、意见编号JD041、版本V1、签发日期2026年8月20日，登记损伤程度为轻微伤。登记由经办人员签名。",
            "签发登记未说明轻微伤与JD041版本V1意见正文轻伤二级的差异；本次输入没有复核更正或另一个版本的记录。",
        ],
    ),
    (
        "08_证据清单与调查说明.txt",
        "其他",
        "证据清单与调查说明",
        [
            LABEL,
            "证据清单列有身份核验、甲某讯问、乙某陈述、丙某证言、现场视频、病历、XR041影像、PHOTO041照片、鉴定意见及资质与签发登记。",
            "调查说明明确案发起因与推搡、退开、击打、停止的过程已采集证言和视频，防卫或互殴的法律评价待综合审查。因现场系徒手击打，没有凶器可扣押，不能把无凶器扣押清单当作缺证。",
        ],
    ),
]


def main() -> None:
    materials = []
    documents = ROOT / "documents"
    documents.mkdir(exist_ok=True)
    for doc_index, (name, doc_type, title, paragraphs) in enumerate(DOCUMENTS, 1):
        (documents / name).write_text("\n\n".join(paragraphs) + "\n", encoding="utf-8")
        for paragraph_index, paragraph in enumerate(paragraphs, 1):
            materials.append(
                Material(
                    material_id=f"BLIND-{SESSION}-{doc_index}-{paragraph_index}",
                    case_id="BLIND",
                    doc_type=doc_type,
                    title=title,
                    source_file=f"data/cases/BLIND/sessions/{SESSION}/{name}",
                    seq=paragraph_index,
                    text=paragraph,
                ).model_dump(mode="json")
            )
    (ROOT / "materials.json").write_text(
        json.dumps(materials, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    print(f"{len(DOCUMENTS)} documents, {len(materials)} materials, SHA-256 {digest}")


if __name__ == "__main__":
    main()

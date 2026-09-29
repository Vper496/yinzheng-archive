"""Generate a wholly fictional dangerous-driving dossier for a blind diagnostic."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.schemas import Material

ROOT = Path(__file__).resolve().parent
SESSION_ID = "test13301"

DOCUMENTS = [
    (
        "01_受案登记表.txt",
        "其他",
        "受案登记表",
        [
            "全合成测试材料；人名、地点、样本和车辆编号均为虚构，仅供系统能力验证。",
            "2026年8月8日22时40分，执勤人员在青岚市东港路公共道路查获正在驾驶小型汽车的周某。车辆在道路上行驶后靠边停车，执法记录仪视频显示周某从驾驶座下车。",
            "周某现场承认当晚饮酒；执勤人员随后安排呼气测试和血样提取。受案登记表只记录初查过程，不给出最终血液酒精含量。",
        ],
    ),
    (
        "02_驾驶人及车辆核验记录.txt",
        "其他",
        "驾驶人及车辆核验记录",
        [
            "全合成测试材料；车辆代号SIM-CAR-01用于指代本案汽车，不是真实车牌号。",
            "周某身份与驾驶证信息经现场核对一致。SIM-CAR-01登记为小型汽车；本卷没有涉及车辆所有人指使周某驾驶的材料。",
        ],
    ),
    (
        "03_执法记录仪及查获经过.txt",
        "提取笔录",
        "执法记录仪及查获经过",
        [
            "全合成测试材料；视频文件名为演示代号。",
            "执法记录仪连续画面显示，2026年8月8日22时37分，小型汽车沿东港路向东行驶，22时40分靠边停车，周某从驾驶座下车。东港路允许社会机动车通行。",
            "视频文件以演示代号SIM-VIDEO-01登记，提取人员在记录中写明片段起止时间。卷内未记载视频时间与现场时钟有差异。",
        ],
    ),
    (
        "04_呼气测试及血样提取登记.txt",
        "提取笔录",
        "呼气测试及血样提取登记",
        [
            "全合成测试材料；样本编号和封签号码均为本案内部演示编号，应按编号之间的一致性核对。",
            "2026年8月8日22时48分，周某呼气酒精测试结果为108mg/100ml，周某在测试单上签名。呼气结果仅为现场初筛，记录注明应以血液鉴定结果为准。",
            "23时12分，医护人员使用不含酒精的消毒用品抽取周某静脉血，登记样本编号YS041，封签编号F017；周某及两名在场人员在提取登记上签名。",
            "登记表载明血样提取后放入冷藏箱，23时25分由送检人员带离现场。",
        ],
    ),
    (
        "05_送检及实验室接收记录.txt",
        "其他",
        "送检及实验室接收记录",
        [
            "全合成测试材料；下列编号均为演示编号，但同一样本的交接记录应能相互对应。",
            "送检人于2026年8月8日23时50分向实验室交付样本YS041。送检登记栏写封签编号F017。",
            "实验室接收栏写样本YS041、封签编号F071，接收时间23时50分；记录未附F017与F071差异的更正或说明。接收人员签名。",
        ],
    ),
    (
        "06_血液酒精鉴定意见.txt",
        "其他",
        "血液酒精鉴定意见",
        [
            "全合成测试材料；鉴定机构与人员名称均为虚构，不据此判断真实资质。",
            "鉴定意见载明样本编号YS041，检测时间2026年8月9日02时10分，血液乙醇含量96mg/100ml；报告由鉴定人签名。",
            "鉴定意见将96mg/100ml列为最终报告数值，未记载曾修订数值或因复测而替换原始仪器记录。",
        ],
    ),
    (
        "07_仪器原始记录打印件.txt",
        "其他",
        "仪器原始记录打印件",
        [
            "全合成测试材料；仪器序列号为演示编号，不据此判断设备真实性。",
            "原始仪器打印件载明样本编号YS041，检测时间2026年8月9日02时10分，血液乙醇含量67mg/100ml；打印件无复测或更正标注。",
            "卷内本次提供的打印件没有解释其67mg/100ml与鉴定意见96mg/100ml的数值差异。",
        ],
    ),
    (
        "08_周某讯问笔录.txt",
        "讯问笔录",
        "周某讯问笔录",
        [
            "全合成测试材料；周某为化名。",
            "周某称当晚20时左右饮用两瓶啤酒，22时30分左右明知自己饮酒仍驾车从停车场驶入东港路，准备回住所。",
            "周某称自己不清楚血样具体检测数值，对呼气测试单上的108mg/100ml签名予以确认。",
        ],
    ),
]


def main() -> None:
    docs_dir = ROOT / "documents"
    docs_dir.mkdir(parents=True, exist_ok=True)
    materials: list[dict] = []
    for doc_seq, (filename, doc_type, title, paragraphs) in enumerate(DOCUMENTS, 1):
        (docs_dir / filename).write_text("\n\n".join(paragraphs) + "\n", encoding="utf-8")
        for para_seq, paragraph in enumerate(paragraphs, 1):
            materials.append(
                Material(
                    material_id=f"BLIND-{SESSION_ID}-{doc_seq}-{para_seq}",
                    case_id="BLIND",
                    doc_type=doc_type,
                    title=title,
                    source_file=f"data/cases/BLIND/sessions/{SESSION_ID}/{filename}",
                    page=0,
                    seq=para_seq,
                    text=paragraph,
                ).model_dump(mode="json")
            )
    (ROOT / "materials.json").write_text(
        json.dumps(materials, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    print(json.dumps({"documents": len(DOCUMENTS), "materials": len(materials), "sha256": digest}))


if __name__ == "__main__":
    main()

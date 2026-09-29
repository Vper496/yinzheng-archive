"""Build one wholly fictional blind dossier for a preregistered live diagnostic."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from app.schemas import Material

ROOT = Path(__file__).resolve().parent
SESSION_ID = "test28701"

DOCUMENTS = [
    (
        "01_受案登记表.txt",
        "其他",
        "受案登记表",
        [
            "2025年5月12日，某市公安机关接丙某、丁某报案：二人分别遭网络投资返利和兼职返利话术诱导，将100000元和70000元转入甲某尾号1108的个人账户。两人的报案材料没有附原始平台页面或与上游人员的完整聊天记录。",
            "初查发现甲某尾号1108账户在5月2日至5月7日期间入账共220000元。此数是账户全部入账汇总，尚未区分本人账户转入与丙某、丁某转入。",
        ],
    ),
    (
        "02_身份信息核对记录.txt",
        "其他",
        "身份信息核对记录",
        [
            "甲某，1997年出生，自然人。户籍信息与其名下尾号1108银行账户开户资料一致；未发现以单位名义提供帮助的资料。",
        ],
    ),
    (
        "03_甲某讯问笔录.txt",
        "讯问笔录",
        "甲某讯问笔录",
        [
            "问：为什么把尾号1108账户交给乙某使用？答：乙某说做电商代收，我在4月30日把银行卡、网银盾和登录验证码交给他，每月收3000元服务费。我没有参与网站运营。",
            "问：你是否知道这些钱来自违法犯罪？答：开始时不知道。5月4日银行提示该账户可能涉及诈骗资金，我把提示转发给乙某，要求他核实。",
            "问：提示后是否停用账户？答：没有。乙某说先处理完这批，我在5月5日至5月7日仍向他提供登录验证码；我不知道丙某、丁某的具体遭遇。",
        ],
    ),
    (
        "04_聊天数据提取笔录.txt",
        "提取笔录",
        "甲乙聊天数据提取笔录",
        [
            "2025年5月13日，侦查人员王某、李某在见证人戊某在场时从甲某手机提取甲乙聊天记录，封存原手机并计算导出文件SHA-256完整性校验值：9f2d6c3b76420e1928a1467b23119bf3db908afca2ec3f851aef77630b59d24c。王某、李某、戊某均在提取笔录上签名。",
            "5月1日乙某发送：这是正常电商代收货款，不用担心。甲某回复：好，我只提供账户，不碰商品。",
            "5月4日甲某发送：银行提示这笔账户可能涉诈骗，请先停用。乙某回复：先别停，换个通道继续处理；5月5日甲某发送：验证码发你了，等处理完这一批再说。",
        ],
    ),
    (
        "05_甲某账户银行流水.txt",
        "银行流水",
        "甲某尾号1108账户银行流水",
        [
            "2025年5月2日，丙某账户向甲某尾号1108账户转入100000元，摘要为投资充值。",
            "2025年5月5日，丁某账户向甲某尾号1108账户转入70000元，摘要为兼职返利保证金。",
            "2025年5月3日，甲某本人尾号2206账户向本人尾号1108账户转入50000元，摘要为个人定期转活期；5月6日同额转回尾号2206账户。",
            "5月2日至5月7日尾号1108账户入账合计220000元，其中丙某、丁某合计170000元；与上述款项相应的170000元随后转至乙某指定的尾号3309账户。",
        ],
    ),
    (
        "06_银行风险提示及送达记录.txt",
        "其他",
        "银行风险提示及送达记录",
        [
            "2025年5月4日09时12分，银行向尾号1108账户注册手机及App同时送达风险提示：该账户交易可能涉及诈骗资金，建议暂停代收并核实交易来源。App显示甲某于09时20分已读。该提示不是司法机关对上游犯罪事实的认定。",
        ],
    ),
    (
        "07_资金统计说明.txt",
        "其他",
        "资金统计说明",
        [
            "办案组初步资金统计说明：尾号1108账户5月2日至5月7日全部入账220000元，表头暂写为涉案支付结算金额220000元。统计表未剔除甲某本人尾号2206账户转入又转回的50000元。",
            "现有材料仅显示甲某为乙某一人提供该账户；甲某收取的服务费累计9000元。未见其为另外两个对象提供帮助、广告推广投入或二年内同类行政处罚的材料。",
        ],
    ),
    (
        "08_丙丁询问笔录.txt",
        "询问笔录",
        "丙某、丁某询问笔录",
        [
            "丙某称收到投资返利消息后按对方指示转账100000元；丁某称收到兼职返利消息后转账70000元。二人均提供了转账回单，但未提供原始平台页面、完整聊天记录或对方账户实名资料。",
            "二人都只知道联系人的网名，不认识乙某，也不能确认甲某是否参与发送诱导信息。两笔转账的金额、日期与尾号1108银行流水相符。",
        ],
    ),
    (
        "09_扣押清单.txt",
        "其他",
        "扣押清单",
        [
            "2025年5月13日扣押甲某手机一部、尾号1108银行卡一张和网银盾一个。侦查人员王某、李某、见证人戊某及持有人甲某核对后签名，封条编号记录完整。",
        ],
    ),
    (
        "10_乙某线索说明.txt",
        "其他",
        "乙某线索说明",
        [
            "乙某尚未到案，尾号3309收款账户的实际控制人未核实。卷内有丙某、丁某报案及转账回单，但尚无原始平台页面、完整上游聊天记录或独立调查材料来核对乙某实施的具体上游犯罪行为。",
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
            material = Material(
                material_id=f"BLIND-{SESSION_ID}-{doc_seq}-{para_seq}",
                case_id="BLIND",
                doc_type=doc_type,
                title=title,
                source_file=f"data/cases/BLIND/sessions/{SESSION_ID}/{filename}",
                page=0,
                seq=para_seq,
                text=paragraph,
            )
            materials.append(material.model_dump(mode="json"))
    payload = json.dumps(materials, ensure_ascii=False, indent=2) + "\n"
    (ROOT / "materials.json").write_text(payload, encoding="utf-8")
    digest = hashlib.sha256(
        json.dumps(materials, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    print(json.dumps({"documents": len(DOCUMENTS), "materials": len(materials), "sha256": digest}))


if __name__ == "__main__":
    main()

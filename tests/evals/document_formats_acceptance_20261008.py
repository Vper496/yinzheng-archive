"""真实本地 OCR/转换器的非模板附件验收；仅合成材料，无案审模型调用。"""

from __future__ import annotations

import io
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from docx import Document
from docx.oxml import OxmlElement
from openpyxl import Workbook
import pypdfium2 as pdfium
from app.config import _load_env_file
from app.ingest import parse_document
from app.ingest.extra_formats import file_report
from app.api.app import _parse_upload_batch


def generate(folder):
    _load_env_file()
    specs = []
    source = Path("/opt/yinzheng-releases/20261008-pdf-upload/samples/01_clear_300dpi.pdf")
    with pdfium.PdfDocument(source) as pdf:
        page = pdf[0]
        bitmap = page.render(scale=2.5)
        image = bitmap.to_pil().copy()
        bitmap.close()
        page.close()
    for ext in ["png", "jpg", "jpeg", "bmp", "webp", "tif", "tiff"]:
        path = folder / f"随便{ext}.{ext}"
        image.save(path)
        specs.append((path, ["79.5万元", "HT-2024-001"]))
    # 多页TIFF保留物理帧号。
    path = folder / "多页.tiff"
    image.save(path, save_all=True, append_images=[image])
    specs.append((path, ["79.5万元"]))
    scan = Document()
    scan.add_picture(str(folder / "随便png.png"))
    scan.save(folder / "随便扫描.docx")
    specs.append((folder / "随便扫描.docx", ["79.5万元", "HT-2024-001"]))
    normal = Document()
    normal.add_heading("电子数据提取笔录", 1)
    normal.add_paragraph("对手机微信电子数据进行提取。提取人：甲某。")
    normal.sections[0].header.paragraphs[0].text = "页眉86000"
    normal.sections[0].footer.paragraphs[0].text = "页脚20240305"
    table = normal.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "外层材料"
    table.cell(0, 0).add_table(rows=1, cols=1).cell(0, 0).text = "内层795000"
    sdt = OxmlElement("w:sdt")
    content = OxmlElement("w:sdtContent")
    p = OxmlElement("w:p")
    r = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = "控件260000"
    r.append(t)
    p.append(r)
    content.append(p)
    sdt.append(content)
    normal.element.body.insert(1, sdt)
    path = folder / "扫描001.docx"
    normal.save(path)
    specs.append((path, ["甲某", "页眉86000", "页脚20240305", "内层795000", "控件260000"]))
    (folder / "随机.txt").write_bytes(
        "电子数据提取笔录\r\n对手机微信电子数据进行提取。提取人：甲某。".encode("gb18030")
    )
    specs.append((folder / "随机.txt", ["甲某", "电子数据提取笔录"]))
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "交易明细"
    sheet.append(["交易日期", "对方", "收入", "余额"])
    sheet.append(["2024/03/05", "甲某", 795000, 795000])
    workbook.save(folder / "随机.xlsx")
    specs.append((folder / "随机.xlsx", ["甲某", "795000", "2024/03/05"]))
    simple = Document()
    simple.add_heading("电子数据提取笔录", 1)
    simple.add_paragraph("对手机微信电子数据进行提取。提取人：甲某。金额795000元。")
    original = folder / "转换源.docx"
    simple.save(original)
    for ext in ["doc", "rtf", "odt"]:
        subprocess.run(
            [
                "libreoffice",
                "-env:UserInstallation=" + (folder / ("lo-" + ext)).as_uri(),
                "--headless",
                "--convert-to",
                ext,
                "--outdir",
                str(folder),
                str(original),
            ],
            capture_output=True,
            timeout=60,
            check=True,
        )
        renamed = folder / f"无模板.{ext}"
        (folder / f"转换源.{ext}").rename(renamed)
        specs.append((renamed, ["甲某", "795000元"]))
    subprocess.run(
        [
            "/opt/yinzheng-releases/20261008-pdf-upload/rapidocr-venv/bin/python",
            "-c",
            'import sys,xlwt; w=xlwt.Workbook(); s=w.add_sheet("交易明细"); rows=[["交易日期","对方","收入","余额"],["2024/03/05","甲某",795000,795000]]; [(s.write(i,j,v)) for i,row in enumerate(rows) for j,v in enumerate(row)]; w.save(sys.argv[1])',
            str(folder / "随机.xls"),
        ],
        check=True,
    )
    specs.append((folder / "随机.xls", ["甲某", "795000", "2024/03/05"]))
    (folder / "随意.pdf").write_bytes(source.read_bytes())
    specs.append((folder / "随意.pdf", ["79.5万元"]))
    return specs


def evaluate(folder, out):
    if out.exists():
        raise FileExistsError(out)
    specs = generate(folder)
    results = []
    for index, (path, expected) in enumerate(specs, 1):
        start = time.perf_counter()
        materials = parse_document(path, "A", index)
        text = "\n".join(m.text for m in materials)
        assert all(marker in text for marker in expected), (path.name, text)
        assert materials
        if path.name == "扫描001.docx":
            assert {m.doc_type for m in materials} == {"提取笔录"}
        if path.name == "多页.tiff":
            assert {m.page for m in materials} == {1, 2}
        report = file_report(path.name, materials) | {
            "elapsed_s": round(time.perf_counter() - start, 3),
            "all_expected_text_found": True,
        }
        results.append(report)
        print(json.dumps(report, ensure_ascii=False), flush=True)
    staging = folder / "batch"
    staging.mkdir()
    selected = [
        p
        for p, _ in specs
        if p.name
        in {
            "扫描001.docx",
            "随便扫描.docx",
            "随机.txt",
            "随机.xlsx",
            "无模板.doc",
            "随意.pdf",
            "随便jpg.jpg",
        }
    ]
    batch, _, names = _parse_upload_batch(
        [(p.name, p.read_bytes()) for p in selected], "BLIND", staging, session_id="First123"
    )
    assert set(Path(m.source_file).name for m in batch) == set(names)
    report = {
        "project_root": str(ROOT),
        "scope": "synthetic attachments; real local OCR and conversion; no paid model calls",
        "results": results,
        "mixed_batch_files": len(names),
        "mixed_batch_all_files_have_text": True,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    out = Path(sys.argv[1])
    samples = out.parent / ("samples-" + out.stem)
    samples.mkdir(exist_ok=True)
    evaluate(samples, out)

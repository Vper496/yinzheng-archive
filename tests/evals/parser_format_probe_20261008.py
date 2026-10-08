"""合成 Word 结构探针；不调用模型，不上传真实材料。"""
from __future__ import annotations

import io
import json
import sys
import tempfile
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from PIL import Image, ImageDraw

ROOT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from app.ingest.parser import parse_document
from app.api.app import _parse_upload_batch, _validate_material_snapshot
from app.agents.reconciler import check_evidence_integrity


def main(out: Path) -> None:
    if out.exists():
        raise FileExistsError(out)
    cases = []
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        normal = Document()
        normal.add_heading("材料说明", level=1)
        normal.add_paragraph("甲某于2024年3月5日收到79.5万元。此段不使用问答模板。")
        table = normal.add_table(rows=2, cols=2)
        table.cell(0,0).text = "日期"
        table.cell(0,1).text = "金额"
        table.cell(1,0).text = "2024/03/05"
        table.cell(1,1).text = "795,000.00元"
        normal.save(folder/'随便命名.docx')
        cases.append(('随便命名.docx', ['材料说明','甲某','2024/03/05','795,000.00元']))

        header = Document()
        header.add_paragraph('普通正文')
        header.sections[0].header.paragraphs[0].text='HEADER_ONLY_86000'
        header.sections[0].footer.paragraphs[0].text='FOOTER_ONLY_20240305'
        header.save(folder/'页眉页脚.docx')
        cases.append(('页眉页脚.docx',['普通正文','HEADER_ONLY_86000','FOOTER_ONLY_20240305']))

        nested = Document()
        outer=nested.add_table(rows=1, cols=1)
        outer.cell(0,0).text='外层表格'
        inner=outer.cell(0,0).add_table(rows=1,cols=1)
        inner.cell(0,0).text='NESTED_ONLY_79000'
        nested.save(folder/'嵌套表格.docx')
        cases.append(('嵌套表格.docx',['外层表格','NESTED_ONLY_79000']))

        controls=Document()
        controls.add_paragraph('普通正文')
        sdt=OxmlElement('w:sdt')
        content=OxmlElement('w:sdtContent')
        para=OxmlElement('w:p')
        run=OxmlElement('w:r')
        text=OxmlElement('w:t')
        text.text='CONTROL_ONLY_260000'
        run.append(text); para.append(run); content.append(para); sdt.append(content)
        controls.element.body.insert(1,sdt)
        controls.save(folder/'内容控件.docx')
        cases.append(('内容控件.docx',['普通正文','CONTROL_ONLY_260000']))

        image=Image.new('RGB',(600,100),'white')
        ImageDraw.Draw(image).text((20,20),'IMAGE_ONLY_795000',fill='black')
        buffer=io.BytesIO(); image.save(buffer,format='PNG'); buffer.seek(0)
        picture=Document(); picture.add_picture(buffer); picture.save(folder/'图片扫描.docx')
        cases.append(('图片扫描.docx',['IMAGE_ONLY_795000']))

        results=[]
        for name,expected in cases:
            mats=parse_document(folder/name,'A',1)
            extracted='\n'.join(m.text for m in mats)
            results.append({'file':name,'materials':len(mats),'doc_type':mats[0].doc_type if mats else None,
                            'found':[v for v in expected if v in extracted],
                            'missing':[v for v in expected if v not in extracted],
                            'actual_text':extracted})
        stage=folder/'staging'; stage.mkdir()
        mixed,_,_=_parse_upload_batch(
            [(n,(folder/n).read_bytes()) for n in ['随便命名.docx','图片扫描.docx']],
            'BLIND',stage,session_id='Probe123')
        _validate_material_snapshot([m.model_dump(mode='json') for m in mixed])
        mixed_accepted=bool(mixed)
        try:
            parse_document(folder/'材料.txt','A',1)
        except ValueError as exc:
            unsupported=str(exc)
        extraction=Document()
        extraction.add_heading('电子数据提取笔录',level=1)
        extraction.add_paragraph('对手机微信电子数据进行提取。提取人：张某。')
        named_results=[]
        for name in ['提取笔录.docx','扫描001.docx']:
            extraction.save(folder/name)
            mats=parse_document(folder/name,'A',1)
            checks=check_evidence_integrity([m.model_dump(mode='json') for m in mats])
            named_results.append({'file':name,'doc_type':mats[0].doc_type,
                                  'integrity_check_count':len(checks),
                                  'all_text_read':any('手机微信' in m.text for m in mats)})
        report={'scope':'synthetic structures; extraction and one deterministic check, no review model calls',
                'project_root':str(ROOT),
                'cases':results,'mixed_batch_with_unread_image_file_passes_total_text_validation':mixed_accepted,
                'unsupported_txt_error':unsupported,'same_content_different_filename':named_results}
        out.parent.mkdir(parents=True,exist_ok=True)
        out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main(Path(sys.argv[1]))

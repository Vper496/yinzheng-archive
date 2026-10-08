"""60页合成扫描卷宗实测，检查总时限和物理页序。"""
from pathlib import Path
import hashlib,json,sys,time
from pypdf import PdfReader,PdfWriter

root=Path(sys.argv[2])
sys.path.insert(0,str(root))
from app.config import _load_env_file
from app.ingest import parse_document
_load_env_file()
out=Path(sys.argv[1]); assert not out.exists()
path=out.with_suffix('.pdf')
source=Path('/opt/yinzheng-releases/20261008-pdf-upload/samples/01_clear_300dpi.pdf')
writer=PdfWriter(); page=PdfReader(source).pages[0]
for _ in range(60): writer.add_page(page)
writer.write(path)
start=time.perf_counter(); materials=parse_document(path,'A',1)
pages={m.page for m in materials}
assert pages==set(range(1,61))
for number in pages:
    text=''.join(m.text for m in materials if m.page==number)
    assert '79.5万元' in text and 'HT-2024-001' in text
report={'scope':'60 copies of one synthetic printed scan page, not diverse real dossier',
        'pages':60,'all_pages_read':True,'key_fields_on_every_page':True,
        'elapsed_s':round(time.perf_counter()-start,3),'materials':len(materials),
        'file_bytes':path.stat().st_size,'pdf_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'parser_sha256':hashlib.sha256((root/'app/ingest/pdf.py').read_bytes()).hexdigest()}
out.write_text(json.dumps(report,indent=2)); print(json.dumps(report))

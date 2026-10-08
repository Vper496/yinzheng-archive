"""独立环境对照 RapidOCR 默认模型；与生产 Tesseract 使用同一 PDF 渲染与指标。"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import resource
import time
from pathlib import Path

import pypdfium2 as pdfium
from pdf_ocr_capability_20261008 import distance, normalize
from rapidocr import RapidOCR


def image_for(path: Path):
    document = pdfium.PdfDocument(path)
    page = document[0]
    bitmap = page.render(scale=2.5)
    try:
        return bitmap.to_pil().copy()
    finally:
        bitmap.close()
        page.close()
        document.close()


def evaluate(folder: Path, out: Path, models: Path) -> None:
    if out.exists():
        raise FileExistsError(out)
    definitions = json.loads((folder / "samples.json").read_text(encoding="utf-8"))
    params = {
        "Global.model_root_dir": str(models),
        "EngineConfig.onnxruntime.intra_op_num_threads": 1,
        "EngineConfig.onnxruntime.inter_op_num_threads": 1,
    }
    start = time.perf_counter()
    engine = RapidOCR(params=params)
    with image_for(folder / f"{definitions['samples'][0]['name']}.pdf") as image:
        engine(image)
    warmup = time.perf_counter() - start
    results = []
    for sample in definitions["samples"]:
        path = folder / f"{sample['name']}.pdf"
        assert hashlib.sha256(path.read_bytes()).hexdigest() == sample["pdf_sha256"]
        start = time.perf_counter()
        with image_for(path) as image:
            result = engine(image)
        actual = "\n".join(result.txts or [])
        actual_norm, expected_norm = normalize(actual), normalize(sample["expected"])
        edits = distance(expected_norm, actual_norm)
        exact = [field for field in sample["fields"] if normalize(field) in actual_norm]
        row = {
            "name": sample["name"],
            "elapsed_s": round(time.perf_counter() - start, 3),
            "character_error_rate": round(edits / len(expected_norm), 4),
            "fields_exact": len(exact),
            "fields_total": len(sample["fields"]),
            "missing_or_changed_fields": [
                field for field in sample["fields"] if field not in exact
            ],
            "actual_text": actual,
            "expected_text": sample["expected"],
            "boxes": result.boxes.tolist() if result.boxes is not None else [],
            "scores": list(result.scores) if result.scores is not None else [],
            "pdf_sha256": sample["pdf_sha256"],
        }
        results.append(row)
        print(
            json.dumps(
                {
                    k: row[k]
                    for k in [
                        "name",
                        "elapsed_s",
                        "character_error_rate",
                        "fields_exact",
                        "fields_total",
                    ]
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
    versions = {
        m: importlib.metadata.version(m) for m in ["rapidocr", "onnxruntime", "pypdfium2", "Pillow"]
    }
    report = {
        "versions": versions,
        "parameters": params,
        "warmup_with_model_download_s": round(warmup, 3),
        "peak_rss_mib": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
        "model_hashes": {
            str(p.relative_to(models)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in models.rglob("*")
            if p.is_file()
        },
        "limitations": "same 8 synthetic printed pages; no handwriting; one font; default reading order; 1 CPU thread",
        "results": results,
    }
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--samples", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    args = parser.parse_args()
    evaluate(args.samples, args.out, args.models)

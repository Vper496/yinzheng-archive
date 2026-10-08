"""一次扫描页一个隔离进程；模型只从已校验的本地目录读取。"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path
from typing import Any

from .ocr_layout import OcrBox, inverse_polygon, order_boxes
from .ocr_models import ModelSetupError, model_directory, verify_models


def recognize_image(image_bytes: bytes) -> dict[str, Any]:
    import cv2
    import numpy as np
    from PIL import Image
    from rapid_orientation import RapidOrientation
    from rapidocr import RapidOCR

    directory = model_directory()
    verify_models(directory)
    orientation = RapidOrientation(
        model_path=directory / "rapid_orientation.onnx",
        cfg_path=Path(__file__).with_name("orientation.yaml"),
    )
    angle, _ = orientation(image_bytes)
    rotation = int(angle)
    if rotation not in {0, 90, 180, 270}:
        raise ValueError("invalid orientation")
    with Image.open(io.BytesIO(image_bytes)) as original:
        original_size = original.size
        corrected = original.convert("RGB").rotate(rotation, expand=True)
    try:
        engine = RapidOCR(
            params={
                "Global.log_level": "warning",
                "Global.text_score": 0.0,
                "Global.model_root_dir": str(directory),
                "EngineConfig.onnxruntime.intra_op_num_threads": 1,
                "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                "Det.model_path": str(directory / "PP-OCRv6_det_small.onnx"),
                "Cls.model_path": str(directory / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"),
                "Rec.model_path": str(directory / "PP-OCRv6_rec_small.onnx"),
            }
        )
        result = engine(corrected)
        boxes = [
            OcrBox(text, float(score), polygon.tolist())
            for text, score, polygon in zip(
                result.txts or [],
                result.scores or [],
                result.boxes if result.boxes is not None else [],
                strict=True,
            )
            if text.strip()
        ]
        gray = cv2.cvtColor(np.asarray(corrected), cv2.COLOR_RGB2GRAY)
        ink = cv2.threshold(gray, 180, 255, cv2.THRESH_BINARY_INV)[1]
        horizontal = cv2.morphologyEx(
            ink,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (max(30, corrected.width // 8), 1)),
        )
        vertical = cv2.morphologyEx(
            ink,
            cv2.MORPH_OPEN,
            cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(30, corrected.height // 10))),
        )
        table_grid = (
            cv2.countNonZero(horizontal) > corrected.width * 3
            and cv2.countNonZero(vertical) > corrected.height * 0.4
        )
        ordered, method = order_boxes(boxes, corrected.width, table_grid=table_grid)
    finally:
        corrected.close()
    lines = [
        {
            "text": "\t".join(b.text for b in row),
            "confidence": min(b.score for b in row),
            "boxes": [inverse_polygon(b.polygon, rotation, original_size) for b in row],
        }
        for row in ordered
    ]
    return {
        "lines": lines,
        "engine": "rapidocr",
        "rotation": rotation,
        "layout": method,
        "image_size": list(original_size),
    }


def main() -> None:
    try:
        # 第三方库的输出不能混入识别结果 JSON，也不向上传者透出原始错误。
        with contextlib.redirect_stdout(sys.stderr):
            result = recognize_image(sys.stdin.buffer.read())
    except ImportError:
        result = {"error": "dependency_missing"}
    except ModelSetupError:
        result = {"error": "models_missing"}
    except Exception:
        result = {"error": "recognition_failed"}
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    if "error" in result:
        sys.exit(2)


if __name__ == "__main__":
    main()

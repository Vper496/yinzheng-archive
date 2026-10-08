"""固定 OCR 模型版本和校验值；仅显式安装命令允许下载。"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

MODEL_HASHES = {
    "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
    "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "e47acedf663230f8863ff1ab0e64dd2d82b838fceb5957146dab185a89d6215c",
    "rapid_orientation.onnx": "2f62c9bfb830a0b417241269fde7ef2d0ad5446c0ed2b8af33b1f6543545e8e2",
}
MODEL_PATHS = {
    "PP-OCRv6_det_small.onnx": "PP-OCRv6/det/PP-OCRv6_det_small.onnx",
    "PP-OCRv6_rec_small.onnx": "PP-OCRv6/rec/PP-OCRv6_rec_small.onnx",
    "ch_ppocr_mobile_v2.0_cls_mobile.onnx": "PP-OCRv4/cls/ch_ppocr_mobile_v2.0_cls_mobile.onnx",
}


class ModelSetupError(ValueError):
    pass


def model_directory() -> Path:
    return Path(
        os.getenv(
            "YINZHENG_RAPIDOCR_MODELS",
            str(Path(__file__).resolve().parents[2] / "models" / "rapidocr-3.9.2"),
        )
    )


def verify_models(directory: Path) -> None:
    for name, expected in MODEL_HASHES.items():
        path = directory / name
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ModelSetupError("RapidOCR 模型未安装或校验失败，请联系管理员重新安装模型")


def install_models(directory: Path) -> None:
    import rapid_orientation
    import requests

    directory.mkdir(parents=True, exist_ok=True)
    for name, expected in MODEL_HASHES.items():
        target = directory / name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
            continue
        temporary = directory / f".{name}.download"
        try:
            if name == "rapid_orientation.onnx":
                source = Path(rapid_orientation.__file__).parent / "models" / name
                shutil.copyfile(source, temporary)
            else:
                url = (
                    "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.9.2/onnx/"
                    + MODEL_PATHS[name]
                )
                with requests.get(url, stream=True, timeout=(15, 60)) as response:
                    response.raise_for_status()
                    size = 0
                    with temporary.open("wb") as stream:
                        for chunk in response.iter_content(1024 * 1024):
                            size += len(chunk)
                            if size > 40 * 1024 * 1024:
                                raise ModelSetupError("OCR 模型下载超出大小限制")
                            stream.write(chunk)
            if hashlib.sha256(temporary.read_bytes()).hexdigest() != expected:
                raise ModelSetupError("OCR 模型下载校验失败")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)
    verify_models(directory)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args()
    if args.download:
        install_models(model_directory())
    else:
        verify_models(model_directory())
    print("RapidOCR 模型校验通过")

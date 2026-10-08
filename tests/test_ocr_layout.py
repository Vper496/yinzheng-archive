"""扫描文字排列和原页坐标；不依赖真实模型或外部服务。"""

from __future__ import annotations

import pytest

from app.ingest.ocr_layout import OcrBox, inverse_polygon, order_boxes
from app.ingest.ocr_models import ModelSetupError, verify_models


def box(text: str, x: int, y: int, width: int = 100) -> OcrBox:
    return OcrBox(text, 0.9, [[x, y], [x + width, y], [x + width, y + 20], [x, y + 20]])


def test_two_columns_do_not_interleave_and_keep_heading_footer():
    boxes = [box("标题", 0, 0, 850), box("落款", 0, 250, 850)]
    for i in range(3):
        boxes += [box(f"左{i}", 30, 50 + i * 50), box(f"右{i}", 550, 50 + i * 50)]
    ordered, method = order_boxes(list(reversed(boxes)), 1000)
    assert method == "two_columns"
    assert [b.text for row in ordered for b in row] == [
        "标题",
        "左0",
        "左1",
        "左2",
        "右0",
        "右1",
        "右2",
        "落款",
    ]


def test_grid_table_keeps_row_associations():
    boxes = [box(str(i), 10, i * 50) for i in range(3)]
    boxes += [box(f"金额{i}", 500, i * 50) for i in range(3)]
    ordered, method = order_boxes(boxes, 1000, table_grid=True)
    assert method == "rows"
    assert [[b.text for b in row] for row in ordered] == [[str(i), f"金额{i}"] for i in range(3)]


def test_multiple_gutters_are_not_reinterpreted_as_two_column_document():
    boxes = [
        box(f"{row}-{col}", 20 + col * 350, row * 50, 50) for row in range(3) for col in range(3)
    ]
    ordered, method = order_boxes(boxes, 1000)
    assert method == "rows"
    assert len(ordered) == 3
    assert all(len(row) == 3 for row in ordered)


@pytest.mark.parametrize(
    "rotation,point", [(0, [10, 20]), (90, [180, 10]), (180, [190, 280]), (270, [20, 290])]
)
def test_corrected_coordinates_map_back_to_original_page(rotation, point):
    assert inverse_polygon([[10, 20]], rotation, (200, 300)) == [point]


def test_missing_models_are_rejected_without_download(tmp_path):
    with pytest.raises(ModelSetupError, match="模型未安装"):
        verify_models(tmp_path)

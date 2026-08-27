"""本地 RapidOCR 服务（免费无限量，替代限量视觉 API）

基于 rapidocr_onnxruntime（PaddleOCR 的 onnxruntime 轻量版），
对扫描件 / 图片做本地 OCR 文字识别。中文识别效果好，且不消耗 API 配额。

设计：
- 懒加载（首次使用时初始化引擎）
- 失败降级：引擎初始化失败返回 None，由上层回退 VLM / 占位
"""

import io
from typing import Optional, Tuple

from loguru import logger


class RapidOCRService:
    """本地 RapidOCR 封装"""

    def __init__(self) -> None:
        self._engine = None
        self._available = None  # None=未探测, True/False=是否可用

    def _get_engine(self):
        """懒加载 RapidOCR 引擎（首次调用时初始化）"""
        if self._available is True:
            return self._engine
        if self._available is False:
            return None
        # 首次探测
        try:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
            self._available = True
            logger.info("本地 RapidOCR 引擎初始化成功")
            return self._engine
        except Exception as e:
            logger.warning(f"本地 RapidOCR 不可用（{e}），将回退到视觉 API / 占位")
            self._available = False
            return None

    def ocr_bytes(self, image_bytes: bytes) -> Optional[str]:
        """对图片字节做 OCR，返回识别文本（失败返回 None）。

        Args:
            image_bytes: 图片二进制

        Returns:
            str | None: 识别出的文本（多行拼接），失败/无文本返回 None
        """
        engine = self._get_engine()
        if engine is None:
            return None

        try:
            # RapidOCR 接受 numpy 数组 / 文件路径。用 numpy 解码字节。
            import numpy as np
            from PIL import Image

            img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            arr = np.array(img)
            result, _ = engine(arr)
            if not result:
                return None
            # result: [[box, text, score], ...] 按识别顺序拼接
            lines = [str(item[1]) for item in result if len(item) > 1 and item[1]]
            text = "\n".join(lines).strip()
            return text if text else None
        except Exception as e:
            logger.warning(f"本地 OCR 识别失败: {e}")
            return None


rapid_ocr_service = RapidOCRService()

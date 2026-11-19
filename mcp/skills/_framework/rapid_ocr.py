"""Normalize RapidOCR and RapidOCRLite results for the shared OCR interface."""

import threading

_lock = threading.Lock()
_engine = None
_metal_engine = None


def ocr(img, *, metal=False):
    import numpy as np
    if metal:
        from rapidocr import RapidOCR, _native
    else:
        from rapidocr import RapidOCR

    global _engine, _metal_engine
    width, height = img.size
    pixels = np.asarray(img.convert('RGB'))[:, :, ::-1].copy()
    with _lock:
        if metal:
            if _metal_engine is None:
                _metal_engine = RapidOCR(params={
                    'Global.use_cls': False,
                    'EngineConfig.ppocr_cpp.use_metal': True,
                })
            result = _metal_engine(pixels)
            if _metal_engine._engine.active_backend() != _native.RPOCR_BACKEND_METAL:
                raise RuntimeError('RapidOCRLite could not activate Metal')
        else:
            if _engine is None:
                _engine = RapidOCR(params={
                    'Global.use_cls': False,
                    'EngineConfig.onnxruntime.intra_op_num_threads': 2,
                    'EngineConfig.onnxruntime.inter_op_num_threads': 1,
                })
            result = _engine(pixels)
    if result.boxes is None:
        return []
    items = []
    for box, word, score in zip(result.boxes, result.txts, result.scores, strict=True):
        left, top = np.clip(box.min(axis=0), (0, 0), (width, height))
        right, bottom = np.clip(box.max(axis=0), (0, 0), (width, height))
        items.append(dict(text=word.replace(' ', ''), score=float(score),
                          x=float(left / width), y=float(top / height),
                          w=float((right - left) / width), h=float((bottom - top) / height)))
    return items

# RapidOCR 回放

运行 CPU 对照实验时，创建单独的 Conda 环境。CPU 版和 Metal 版都提供 `rapidocr` 模块，因此各用独立环境。
已在 macOS arm64、Python 3.12 上验证。RapidOCR 3.7.0 的 wheel 自带中文
PP-OCRv4 模型。适配器使用 ONNX Runtime CPU，每个进程只加载一套模型，
并串行调用同一个识别实例。

启动脚本时设置 `RUSTDESK_OCR_BACKEND=rapidocr` 即可选用这个后端。
设为 `vision` 可使用 Apple Vision。副本脚本默认使用 Metal，公共 OCR 模块默认使用 Apple Vision。两种后端通过框架的
`ocr()` / `region_ocr()` 返回同样的文字、置信度和归一化矩形字段。
置信度和文字分段由各模型独立产生。

可用以下命令对同一批窗口截图回放并保存逐次结果。路径参数接受多张图片。

```sh
conda create -n rustdesk-ocr-cpu python=3.12 -y
conda run -n rustdesk-ocr-cpu python -m pip install -r mcp/experiments/rapidocr/requirements.txt
RUSTDESK_OCR_BACKEND=rapidocr PYTHONPATH=mcp/skills \
  conda run --no-capture-output -n rustdesk-ocr-cpu python mcp/experiments/rapidocr/replay.py --calls 5000 window1.png window2.png > ocr.jsonl
```

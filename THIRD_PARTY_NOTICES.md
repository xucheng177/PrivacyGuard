# 第三方组件与许可提示

本项目的代码和文档采用 MIT License（见 `LICENSE`）。以下第三方内容不属于本项目，也没有被本仓库打包：

## 姿态检测模型

- `yolo11n-pose.onnx` 来自 Ultralytics 的官方资产仓库（v8.3.0 发布页：https://github.com/ultralytics/assets/releases/tag/v8.3.0）。
- 仓库不包含该模型文件；`tools/fetch_model.py` 只负责从官方地址下载并校验 SHA-256。
- 模型及其相关知识产权适用 Ultralytics 自己的许可条款（见 https://github.com/ultralytics/ultralytics/blob/main/LICENSE ，可能是 AGPL-3.0 或商业许可）。使用、修改或再分发模型前请自行核对并遵守上游许可；不要误以为它受本仓库的 MIT 许可覆盖。

## Python 依赖

这些包由用户通过 `pip install -r requirements.txt` 从包索引独立安装，仓库不包含它们的源码或二进制：

- opencv-python-headless、onnxruntime、Pillow、NumPy、pygrabber、comtypes。
- 它们各自适用自己的许可，请查看对应发行包中的 LICENSE。

## 可选测试素材

公开人物或手部测试图片默认不随仓库分发，相关测试在文件缺失时会跳过。`tests/fixtures/SOURCES.md` 记录了开发时用到的公开素材及其署名/许可信息；如你自行下载这些素材用于验证，请遵守各自的许可。

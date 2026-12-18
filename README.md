# PrivacyGuard 隐私护屏

一个 Windows 本地小工具：摄像头画面里**不是恰好 1 个人**时，立刻用你指定的图片铺满全部显示器；只有你一个人时才恢复显示。

摄像头画面只在本机内存中处理，不保存、不上传；程序不做遥测、不需要账号，也没有任何在线服务。

> 这是独立桌面程序，不是 DSH 插件。Windows 10/11 x64。

## 工作规则

| 本地识别到的人数 | 行为 |
|---|---|
| 恰好 1 人 | 正常显示 |
| 0 人（包括暂时离开） | 立即遮屏 |
| 2 人及以上 | 立即遮屏 |

- 触发不等待、不去抖：任意一帧不是单人，立即遮屏。
- 恢复需要连续 0.6 秒都是单人，避免在单人/误检之间闪屏；可配置。
- 启动后、第一帧结果返回前先遮屏；摄像头或模型出错时保持遮屏（fail-closed）。
- 覆盖所有已连接显示器，支持完整显示（contain）或裁切铺满（cover）。
- 遮屏时默认拦截 Win、Alt+Tab、Ctrl+Esc、Alt+F4 等普通快捷键；**随时可按 `Ctrl+Alt+Q` 紧急退出**并恢复屏幕。

## 安装

需要 Windows 10/11 x64、可用的摄像头、64 位 Python 3.12。运行过程中不需要联网；首次安装依赖和下载模型需要网络。

先下载或克隆本仓库，然后任选一种方式：

### 一键脚本

双击 `setup.bat`。它会创建 `.venv`、安装依赖、从 Ultralytics 官方资产下载姿态模型，并在没有 `config.json` 时复制一份默认配置。

### 手动安装（PowerShell / CMD）

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\tools\fetch_model.py
Copy-Item .\config.example.json .\config.json
```

如果 `py` 不可用，请先安装 Python 3.12 并勾选 Python Launcher，或改用你自己的 Python 3.12 路径。

### 关于模型

为了不把第三方模型混进本项目的开源许可，仓库**不包含** `models/yolo11n-pose.onnx`。`tools\fetch_model.py` 只从 Ultralytics 官方资产发布页下载它，并校验 SHA-256。模型有它自己的许可，详见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

### 设置遮屏图片

`config.example.json` 默认使用 `assets/cover-default.png`。把它换成你喜欢的图片，或在 `config.json` 里把 `cover_image` 改成其他本地图片（PNG/JPEG/BMP/WebP）。相对路径相对于 `config.json` 所在目录。图片每次遮屏时都会重新读取；失败会退化为纯黑全屏。

## 使用

| 脚本 | 作用 |
|---|---|
| `start_guard.bat` | 后台启动守护（pythonw，无控制台窗口） |
| `status_guard.bat` | 查看是否运行、当前状态和人数 |
| `stop_guard.bat` | 正常停止守护并恢复屏幕 |
| `check_camera.bat` | 只检测并打印人数，不遮屏、不保存画面，用来调摄像头和阈值 |
| `start_guard_debug.bat` | 带控制台运行，便于排查 |

- 守护运行时不会替换桌面或任务栏；只有触发时才显示遮屏窗口。
- 遮屏时键盘会被拦截，所以遮屏期间不要尝试双击 `stop_guard.bat`，用 `Ctrl+Alt+Q`。
- 可选的登录自启：双击 `install_autostart.bat` 创建当前用户的启动快捷方式，`uninstall_autostart.bat` 删除。
- 摄像头打不开时先检查 Windows 设置 → 隐私和安全性 → 相机，以及笔记本厂商的摄像头隐私开关、快捷键或物理遮挡。

## 配置

下面的字段都在 `config.json`：

| 字段 | 默认 | 说明 |
|---|---|---|
| `cover_image` | `assets/cover-default.png` | 遮屏图片路径；找不到或损坏时用黑色全屏 |
| `camera_index` | `0` | 摄像头序号，失败会自动尝试其他序号/后端 |
| `camera_width` / `camera_height` | `1280` / `720` | 请求的采集分辨率 |
| `model_path` | `models/yolo11n-pose.onnx` | 本地 ONNX 模型路径 |
| `confidence_threshold` | `0.30` | 人形候选置信度阈值 |
| `nms_iou` | `0.45` | 同一个人重复框的 NMS 阈值 |
| `keypoint_confidence` | `0.50` | 身体关键点可见的置信度阈值 |
| `min_keypoints` | `4` | 每人至少需要的可见关键点数；用来过滤挥手误检，调高可能漏检遮挡的人 |
| `inference_size` | `640` | 推理输入边长 |
| `threads` | `0` | ONNX Runtime 线程数，`0` 为自动 |
| `target_fps` | `15` | 检测帧率上限 |
| `restore_stable_seconds` | `0.6` | 恢复前需要连续单人的秒数；不影响触发速度 |
| `cover_on_unknown` | `true` | 启动/未知状态先遮屏 |
| `image_fit` | `contain` | `contain` 完整显示；`cover` 裁切铺满 |
| `block_keyboard_while_covered` | `true` | 遮屏时拦截普通键盘输入 |
| `camera_retry_seconds` | `1.5` | 摄像头/模型失败后的重试间隔 |

改完配置需要重启守护：`Ctrl+Alt+Q` 后重新运行 `start_guard.bat`。只换遮屏图片不需要重启。

## 隐私设计

数据流：摄像头采集（内存）→ 本地 YOLO11n-pose ONNX 推理 + 身体关键点校验（内存）→ 人数 → 遮屏决策。

- **不保存摄像头画面、截图、缩略图或视频。** 没有把采集帧写入文件的代码。
- 运行时只写 `logs/` 下的状态切换、人数、耗时、错误和候选统计（置信度/关键点计数，不含画面、坐标或人脸特征）；以及 PID/停止请求文件。
- 守护进程不调用网络接口。只有首次安装依赖和 `tools/fetch_model.py` 下载模型需要联网。
- 没有遥测、账号、广告或付费功能。详见 [PRIVACY.md](PRIVACY.md)。

## 已知限制与安全边界

- **这不是对抗管理员或恶意软件的安全边界。** `Ctrl+Alt+Del` 仍由 Windows 安全桌面处理，任务管理器也可以结束进程。需要真正离岗保护请用 Windows 锁屏 + 系统账号密码。
- 这是摄像头视觉判断：摄像头被遮挡、驱动故障、光线、姿态或遮挡都可能造成漏检或误检；遮屏不防拍照，也不防有人直接操作电脑。
- 键盘拦截是最佳努力，不能保证拦住所有系统级快捷键。
- 目前只支持 Windows。
- 不同摄像头、CPU、环境和阈值会有人数和性能差异。

## 测试与复现

```powershell
.\.venv\Scripts\python.exe .\tests\test_core.py
```

策略单元测试不需要模型即可运行。若已执行 `tools\fetch_model.py`，检测器测试会额外运行；公开示例图片不会随仓库分发，缺失时相关测试会跳过。可选素材来源见 [tests/fixtures/SOURCES.md](tests/fixtures/SOURCES.md)。

## 安全报告与许可

- 发现漏洞请通过 GitHub 仓库 Security 页的 **Report a vulnerability** 私下报告，不要公开贴出摄像头画面或个人信息。
- 代码与文档采用 [MIT License](LICENSE)。第三方模型、依赖和可选测试素材不适用 MIT，见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

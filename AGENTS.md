---
description: Deskling (DesktopPet) 开源项目架构总览与开发验证命令
---

# Deskling (DesktopPet) — Architecture & Conventions

> 本项目已完成 v4.2.0 全部核心功能开发并正式归档。公开仓库仅包含 100% 原创与 CC0/MIT 开源资产，任何个人或第三方 IP 角色须置于 `.gitignore` 屏蔽的 `private_characters/` 目录中。

## 1. 技术栈与核心模块
- **运行栈**：Python 3.10+ / PyQt6 / PyQt6-WebEngine + Three.js / `@pixiv/three-vrm` / `@pixiv/three-vrm-animation`（由 `esbuild` 打包为 `petapp/web3d/dist/pet3d.bundle.js`）。
- **入口与数据**：`main.py`、`petapp/paths.py`、`petapp/config.py`、`petapp/profile.py`、`petapp/reminders.py`、`petapp/net.py`、`petapp/share_pack.py`。
- **渲染与交互**：`petapp/window.py`、`petapp/overlays.py`、`petapp/window_effects.py`、`petapp/physics.py`、`petapp/renderer.py`、`petapp/web3d_view.py`、`petapp/live2d.py`、`petapp/web3d/src/`（`pet3d.js`、`live2d_stage.js`、`accessories3d.js`、`outfit_engine.js`、`stage_props.js`、`pose_engine.js`、`vrma_controller.js`、`anime25d.js` 等）。
- **语音、AI 与感知**：`petapp/tts.py`、`petapp/voice_dsp.py`、`petapp/audio.py`、`petapp/ai_chat.py`、`petapp/voice_input.py`、`petapp/music_meter.py`、`petapp/typing_meter.py`、`petapp/social.py`。
- **3D 重建与资源库**：`petapp/subject_classifier.py`、`petapp/animal_catalog.py`、`petapp/auto_rigger.py`、`petapp/vrm_reconstructor.py`、`petapp/pet3d_reconstructor.py`、`petapp/blender_engine.py`。
- **内置原创角色 (`characters/`)**：`xingmo`（星沫 · 原创 Q 版 3D VRM）、`yume_3d`（梦璃 · 原创 3D VRM）、`moli`（墨狸 · 原创 3D GLB 狸花猫）。

## 2. 开发与验证命令（Windows PowerShell 5.1）
- 前端打包：`Set-Location "petapp\web3d"; npm.cmd run build`
- 代码规范：`ruff check petapp main.py tests tools`
- 类型检查：`mypy petapp main.py`
- 单元测试：`pytest -q`
- 打包 Windows 绿色版：`python tools/build_exe.py --zip`

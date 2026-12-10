---
description: Deskling (DesktopPet) 项目总览、架构分工、已完成成果与后续优化建议
---

# Deskling (DesktopPet) — Project Context & Handoff

> 本文件供每次新对话自动继承项目架构、已完成成果与下一阶段优化计划。请保持内容精炼，并在完成里程碑后同步更新「当前进展」与「下一步待办」。

## 1. 项目定位与技术栈
- **项目**：Deskling（桌面宠物），Windows 透明置顶 3D / 2.5D / 2D 二次元桌宠。
- **技术栈**：Python 3.10+ / PyQt6 / PyQt6-WebEngine (`QWebEngineView`) + Three.js / `@pixiv/three-vrm` / `@pixiv/three-vrm-animation`（由 `esbuild` 打包为 `petapp/web3d/dist/pet3d.bundle.js`）。
- **用户偏好**：默认直接给出并实施**上限最高的最优解**，避免不必要的反复确认；不要删除 `characters/` 下任何已有或用户角色；修改完前端 JS 后务必重新构建 bundle 并跑完测试与静态检查。
- **省额度执行约定**：按需精确读取文件片段（优先 grep/行号范围，避免整文件重复读取）、并行发独立工具调用、先跑目标单测再跑全量回归、回复精炼直给结论与链接。

## 2. 当前目录与模块架构
- **入口与配置**：`main.py`、`petapp/paths.py`（区分只读 `BUNDLED_ANIMATIONS_DIR`、可写 `USER_ANIMATIONS_DIR`、`CC0_THUMBS_CACHE_DIR` 与 `TTS_CACHE_DIR`）、`petapp/config.py`（DPAPI 密钥加密、`mischief_enabled` 默认 `False`、`tts_enabled` 默认 `False`、`social_enabled` 默认 `True`、今日番茄钟统计、`MAX_PETS_LIMIT = 6`、含部位/番茄钟/多宠社交台词）、`petapp/net.py`（HTTPS/SSRF 校验 + Clash 代理/Fake-IP 兼容 + DPAPI）。
- **语音与社交**：`petapp/tts.py`（微软 Edge 神经真人语音优先 + 按角色自动声线配音 + 断网自动降级 SAPI5 + 磁盘 LRU 缓存 + 30Hz PCM WAV RMS/共振峰频段口型分析器）、`petapp/audio.py`（WAV 音效/语音与实时口型能量查询）、`petapp/social.py`（多只桌宠同屏相遇检测与双段打招呼编排）、`petapp/music_meter.py`（纯 ctypes Windows WASAPI 系统播放电平/节拍检测，零侵入随音乐律动起舞）、`petapp/ai_chat.py`（OpenAI 兼容 / 本机 Ollama 免费对话 + 离线兜底陪聊）、`petapp/profile.py`（跨版本统一 `%APPDATA%\Deskling\profile.json` 亲密度养成档案，支持前向兼容未知字段保留、备份恢复与无损合并迁移）；`assets/sounds/*.wav` 与内置角色 `voice/*.wav` 均已升级为 44.1kHz 声学拟音与 24kHz 真人神经配音。
- **桌宠窗口与渲染**：
  - `petapp/window.py`：主透明窗口、部位差异化交互（`head_top`/`cheek`/`belly`/`body`）、状态机、3D 透明留白布局、气泡与粒子调度；已抽离 `petapp/overlays.py`（缓存气泡排版/粒子/2D 渲染）、`petapp/physics.py`（多屏/混合 DPI 停靠映射）、`petapp/renderer.py`（2D/3D 渲染协议与 `compute_3d_viewport_padding`）。
  - `petapp/web3d_view.py`：随机 Token 白名单本地 HTTP 服务（仅挂载 `web3d`/`assets`/`characters`/`user-animations`，带 ETag/304 缓存与严格安全头）、3D 离轴视口留白透传、2.5D OpenCV 面部关键点提取与缓存。
  - `petapp/vision.py`：rembg / OpenCV 抠图与 `detect_face_landmarks`（Haar 级联 + 二次元肤色/对称眼部检测与肤色/睫毛取色）。
  - `petapp/web3d/src/`：
    - `pet3d.js`：3D 舞台主控（昼夜自适应三点布光、离轴无裁切投影、四元数增量鼠标转头、待机微动作与 `idle_loop.vrma` 平滑融合、动态五指、SpringBone 外力风场、说话口型 Lip-Sync、双连眨眼、加载柔和淡入、自适应降帧）。
    - `stage_helpers.js`：纯数学离轴视口留白校准 (`applyViewportPadding`) 与 24 小时昼夜光照曲线 (`computeCircadianLighting`)。
    - `pose_engine.js`：零 GC 关键帧轨道、二阶弹簧平滑器、速度积分防滑步走路、学习看书/翻页姿态、窗顶垂腿托腮停靠坐姿、部位交互叠加层与 5 种随机微动作池。
    - `arm_ik.js`：兼容 VRM 0.x / 1.0 的 2-Bone 投喂 IK。
    - `mixamo_retarget.js`：未缩放 hips 高度校准的 Mixamo FBX 重定向。
    - `vrma_controller.js`：VRMA/FBX 加载去重、失败缓存、热重载与骨骼 rest pose 复位。
    - `anime25d.js`：2.5D 可动网格（Alpha 连通域手臂分割防裙摆畸变、1.52 视觉身高与 VRM 1:1 归一化、共几何随形眨眼与腮红情绪叠加层、学习模式/停靠坐姿/昼夜色调联动）。
    - `food_prop.js`：投喂食物咬痕贴图控制。
    - `book_prop.js`：学习模式 3D 精装翻页书本道具（支持 VRM / GLB / 2.5D）。
- **管理、托盘与对话框**：
  - `petapp/manager.py`（窗口生命周期、恶作剧模式开关、全员隐藏暂停监听）、`petapp/repository.py`（角色落盘 CRUD/重建模）、`petapp/tray.py`（托盘菜单及子菜单回收）。
  - `petapp/dialogs/`（`task_runner.py` 统一可取消 `QThread`、`settings.py`、`chat_dialog.py` 悬浮 AI 对话气泡弹窗、`face_rig_dialog.py` 2.5D 面部关键点交互校准器、`cc0_store.py` 含 `DiskThumbCache` 安全文件名 + LRU 容量上限落盘缓存、`motion_library.py`、`import_dialog.py`、`about.py`）；`petapp/ui.py` 为兼容转发层。
  - 已彻底移除遗留 Godot 4 桥接（保留 `skeleton.py` 中 `skeleton.json` 的 `"godot"` 字段以兼容测试）。

## 3. 本机开发与验证命令（Windows PowerShell 5.1）
- PowerShell 5.1 不支持 `&&` / `||`（用 `;`）；执行 npm 必须用 **`npm.cmd`**（避免 `npm.ps1` 策略拦截）：
  - 前端打包：`Set-Location "d:\dppro1\DesktopPet\petapp\web3d"; npm.cmd run build`
  - 代码规范：`ruff check petapp main.py tests tools`（须 0 错误）
  - 类型检查：`mypy petapp main.py`（须 0 错误）
  - 单元测试：`pytest -q`（当前基线 **179 passed**）

## 4. 当前进展（v3.0 + v3.1 全部完成并验证）
- [x] **1. 3D 无裁切大动作视口**：通过 `compute_3d_viewport_padding` + Three.js `setViewOffset` 离轴投影扩展透明留白（左右 +50%、顶 +42%、底 +14%），保持视觉尺寸与点击热区像素级不变，跳跃/伸懒腰/挥手/跳舞/窗顶垂腿彻底不裁切。
- [x] **2. 动捕与鼠标转头融合 + 待机微动作混入**：鼠标头部追踪改为四元数 `premultiply` 增量叠加（不覆盖 VRMA 鞠躬/环顾）；`idle_loop.vrma` 间隙自动压低权重平滑混入 5 种随机微动作、摸头/说话反应与动态五指。
- [x] **3. 防滑步走路 + 3D/2.5D 学习模式 + 窗顶停靠坐姿**：走路步态由真实 `vx` 位移积分驱动且侧身角提升至 ~49°；新增 3D 翻页书本道具 `book_prop.js` 与同步翻页阅读动作；停靠窗口顶部触发专属「垂腿轻晃 + 托腮」坐姿。
- [x] **4. 2.5D 面部生命力**：`vision.detect_face_landmarks` 自动定位人像/二次元眼部、脸颊与肤色/睫毛色，`anime25d.js` 共享形变网格叠加柔滑眨眼、开心眯眼与害羞/摸头腮红渐变。
- [x] **5. 昼夜自适应氛围光 + 部位差异化交互 + 加载柔和淡入**：24 小时平滑色温与 2.5D 着色联动；区分摸头顶/戳脸颊/戳肚子/轻拍身体不同反应与表情；模型加载等待 2 帧稳定后 0.36s 缓出淡入无闪现。
- [x] **6. CC0 模型库缩略图磁盘持久化缓存**：`DiskThumbCache` 落盘至 `data/cache/cc0_thumbs/`，安全哈希文件名 + 原子替换写入 + 文件数/体积双上限 LRU 淘汰，二次打开秒开。
- [x] **7. 跨机解压 3D 渲染与打包修复**：修复 Conda PyInstaller `qt.conf` 错位并由 `main.py` 自动注入 `QTWEBENGINEPROCESS_PATH`/`RESOURCES`/`LOCALES`；补充 `--enable-unsafe-swiftshader` 与 `AA_ShareOpenGLContexts`；`paths.ensure_characters_dir()` 自动为旧版 `%APPDATA%` 角色补齐内置 3D/2.5D 模型；`web3d_view.py` 补全诊断日志与运行时回退；`start.bat` 自动对齐 `PyQt6` 与 `PyQt6-WebEngine` 版本；`tools/build_exe.py` 收集 OpenCV 数据并校验 3D 资产完整性。
- [x] **8. 全动作解剖修复与图片导入默认 2.5D/3D 幻化**：修复 `idle_loop.vrma` 缺 `head` 轨道导致的头部四元数逐帧累加旋转 bug；为 `neck`/`head` 加入严格解剖限位并校准 VRM 0.x `spineRollZ`；消除 `wave`/`dance`/`drag`/`rage`/`study`/`perch` 手肘 Z 轴违背解剖侧弯；`CharacterImportDialog` 默认改为「本地 AI 二次元幻化 + 2.5D 立体」并新增「原图直转 2.5D」与免费混元 3D 失败一键降级。
- [x] **9. v3.3 番茄钟专注陪伴与撒花庆祝**：右键与托盘新增 15/25/45 分钟番茄钟（支持全员番茄钟），新增防遮挡倒计时进度条 HUD、中段温柔加油、完成自动欢呼跳跃 + 彩色旋转丝带撒花 (`confetti`) 物理粒子 + 今日番茄统计。
- [x] **10. v3.3 多宠同屏社交相遇系统**：`SocialCoordinator` 监测同屏走近的桌宠，自动面向彼此、发起方挥手点名打招呼、1.35 秒后对方接梗回复并冒爱心，带单对/全局防刷屏冷却及设置开关。
- [x] **11. v3.3 离线本机 TTS 与真实声波口型同步**：新增 `petapp/tts.py` 基于 Windows SAPI5 零额外依赖离线合成 WAV 并做 30Hz FFT 共振峰分析（`aa`/`ih`/`ou`/`ee`），实时同步驱动 3D VRM 与 2.5D 口型（角色自有 `voice/*.wav` 亦自动享受真实音频口型同步），偏好设置支持语速微调与一键试听。
- [x] **12. v3.3 2.5D 嘴部微动与交互式面部校准面板**：`vision.detect_face_landmarks` 升级至 v2 自动检测嘴部与唇色，`anime25d.js` 随形绘制柔滑二次元张合口型；新增 `FaceRigCalibrationDialog` 支持可视化实时微调眼/颊/嘴并持久化写入 `anime25d.json`；`tools/build_exe.py` 补充 SAPI 隐藏导入与 Haar 级联完整性校验。
- [x] **13. v3.4 真人神经语音与音效重制**：`petapp/tts.py` 升级为微软 Edge 神经真人语音（`edge-tts` + `miniaudio`，按角色自动匹配晓伊/晓晓/云希声线，偏好设置支持自由切换音色与试听，断网无缝降级 SAPI5）；用 44.1kHz 物理声学合成彻底重制全部 7 个 UI 音效，并用真人神经声线重录 5 位内置角色共 30 条 `voice/*.wav`，彻底消除机器人滴嘟声。
- [x] **14. v3.4 动作核心修复（根位移归心 + 抬臂运动学 + 槽位矫正）**：`VRMAController._sanitizeClipRootMotion` 自动归零 `idle_loop.vrma` 等动捕的 `-16cm` X 偏心与 `2.72m` 横向漂移；修正 `pet3d.js` 抬臂过水平线时欧拉角反转往脑后掰的 bug（改用 `sin/cos(armDown)` 精确投影）并强制纯 1-DOF 肘铰链；移除 `dance→clapping`/`stretch→sleepy`/`bow→relax`/`rage→angry` 错配槽位并优化 `shy`/`study`/`drag` 胸前防穿模与动捕平滑淡出/稳态接地。
- [x] **15. v3.4 3D VRM 与 2.5D 画质跃升**：3D 视口启用 2x 超级采样抗锯齿（小尺寸发丝/眼神/描边清晰锐利）、全纹理槽最高 8x 各向异性过滤、MToon 赛璐璐阴影通透化（`giEqualizationFactor >= 0.36`）+ 柔和天空边缘光 + 细腻描边限幅、程序化柔光 PMREM 工作室穹顶环境反射；2.5D 升级 8x 各向异性过滤与柔和立体顶点光影，消除纸片感。
- [x] **16. v3.1 跨版本同步养成系统 + 健康提醒**：`petapp/profile.py` 统一将亲密度/打卡/陪伴时长/里程碑落盘至 `%APPDATA%\Deskling\profile.json`（源码版/新版 exe 共享、不按版本隔离），内置前向兼容未知字段保留、`profile.backup.json` 自动灾备恢复、旧目录 `data/profile.json` 自动无损合并迁移与设置页一键导出/合并同步；Lv.1~Lv.5 升级触发彩带撒花；新增可调间隔的喝水/久坐伸懒腰提醒。
- [x] **17. v3.1 系统音频律动 + 轻量 AI 对话弹窗 + 鼠标晃晕与 2.5D 漫画表情 + 原生桌面软件一键配置向导**：`petapp/music_meter.py` 通过零依赖 ctypes Windows WASAPI 只读监测播放电平与节拍，放歌自动触发 3D/2.5D 踩点摇摆并飘音符；新增 `petapp/ai_chat.py` + `PetChatDialog` 支持 OpenAI 兼容 / 本机 Ollama / 免费预设与测试连接、自然语言直接控桌宠（番茄钟/定时提醒/动作/召唤/投喂）与长短分流；新增鼠标头顶晃晕互动、2.5D 怒眉/星星高光/蚊香眼表情层、`petapp/desktop_app.py`（桌面与开始菜单图标 + 开机自启）与 `FirstRunSetupDialog` 首次一键配置向导。

## 5. 下一步可选优化方向
1. **GitHub Actions 自动打包发布 Windows 绿色版 `.zip`**：配置 CI 在推新 tag 时自动执行测试、`npm run build` 与 `tools/build_exe.py` 并上传绿色压缩包至 Release。
2. **原生开源 `.vrma` 舞蹈与坐姿动捕包扩充**：补充多套 MIT/CC0 舞蹈动作并支持动作随机轮播。
3. **更多 3D 陪伴小道具**：深夜热咖啡、听歌头戴耳机与桌面迷你便签提醒。

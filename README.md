# 桌面宠物 Deskling

一个基于 **PyQt6 + Three.js (`@pixiv/three-vrm`)** 的 Windows 透明桌面宠物应用：无边框、透明置顶、支持 3D VRM / GLB 与 2.5D 立体立绘角色，具备真人神经语音与实时口型同步、番茄钟专注陪伴与撒花、多宠同屏社交相遇、无裁切动捕与程序化动画、昼夜自适应光影及角色自定义导入。

![桌面预览](screenshots/preview_v2.png)

---

## 主要特性（v3.1.0）

- **像原生桌面软件一样开箱即用**
  - **首次启动一键配置向导**：首次打开 `start.bat`（或独立 exe）自动补齐运行依赖并弹出欢迎向导，3 秒选定首发桌宠与陪伴开关、自动在 **桌面与开始菜单** 创建「桌面宠物 Deskling」软件图标（无黑框双击启动），支持一键开关 **开机自动启动**。
  - **跨版本统一同步养成系统**：亲密度等级（`Lv.1 初遇室友` → `Lv.5 灵魂搭子`）、连续打卡天数、累计陪伴时长与里程碑统一存储在 `%APPDATA%\Deskling\profile.json`，无论升级新版还是更换目录均自动无损迁移与同步，内置滚动灾备恢复与一键导出/合并备份。
- **🎵 系统音频律动 + 💬 AI 自由聊天与自然语言控宠**
  - **听歌自动跟着摇摆**：零侵入纯 `ctypes` Windows WASAPI 只读监测播放电平与节拍，放音乐时 3D VRM 与 2.5D 桌宠自动踩点点头摇摆并飘出音符。
  - **轻量悬浮 AI 聊天与自然语言指令**：右键「💬 和它聊天…」唤出滚动气泡对话窗，直接说「开 25 分钟番茄钟」「10 分钟后提醒我喝水」「跳支舞」「把小满叫出来」无需 API Key 也能立刻执行；支持一键预设 **硅基流动 / 智谱免费模型 / DeepSeek / 本机 Ollama** 与「🔌 测试对话连接」；采用**长短分流**（聊天窗显示完整回复，头顶气泡与真人语音只播报精炼 1～2 句，绝不刷屏）。
  - **趣味互动与健康提醒**：头顶快速晃动鼠标触发「😵 晕乎乎」互动；2.5D 升级怒眉 / 星星高光 / 蚊香眼漫画表情层；支持可调间隔的「💧 喝水 / 久坐提醒」。

- **3D VRM 与 2.5D 画质跃升**
  - 内置 `Three.js + @pixiv/three-vrm + @pixiv/three-vrm-animation` 渲染引擎，支持 VRM 0.x / VRM 1.0、`.glb` 与 2.5D 可动网格。
  - **2× 超级采样抗锯齿 + 8× 各向异性纹理过滤**，小尺寸桌面显示发丝、眼神与描边依然清晰锐利。
  - **MToon 赛璐璐阴影通透化 + 柔和天空边缘光 + 24 小时昼夜自适应氛围光**，配合轻量程序化 PMREM 工作室穹顶反射；2.5D 立绘自带立体顶点光影与共几何随形眨眼/腮红/张嘴微动。
  - **无裁切大动作视口**：通过 Three.js 离轴投影扩展透明留白，跳跃、伸懒腰、挥手、跳舞与窗顶垂腿彻底不裁切，同时保持点击热区与视觉尺寸不变。
- **自然流畅的骨骼与动捕系统**
  - 动捕根位移自动归心（消除偏心与横向漂移）、鼠标转头四元数增量融合、抬臂 `sin/cos` 精确投影与纯 1-DOF 肘铰链，彻底告别抬臂反掰与穿模。
  - 速度积分防滑步走路、窗顶停靠「垂腿轻晃 + 托腮」坐姿、学习模式 3D 翻页书本道具、5 种随机待机微动作平滑融合。
  - 内置**开源免费 CC0 3D 模型库**（带本地缩略图磁盘持久化缓存）与**动作库热重载**（支持 `.vrma` 与 Mixamo `.fbx`）。
- **真人神经语音、重制拟音与声波口型同步**
  - 集成免费微软 Edge 神经网络真人声线（`edge-tts` + `miniaudio`，按角色自动匹配晓伊 / 晓晓 / 云希声线，支持 6 种音色切换与一键试听，断网无缝降级 Windows 本机语音）。
  - 30 Hz FFT 共振峰实时音频分析（`aa` / `ih` / `ou` / `ee`），让 3D VRM 与 2.5D 嘴型随真实语音毫秒级精准同步。
  - 全部 7 个全局 UI 音效（44.1 kHz 声学拟音）与 5 位内置角色 30 条真人语音包全面重制。
- **番茄钟专注陪伴 & 多宠同屏社交**
  - 右键与托盘支持 **15 / 25 / 45 分钟番茄钟**（支持全员番茄钟），配备防遮挡倒计时进度条 HUD、中段温柔鼓励、完成自动跳跃欢呼 + 彩色旋转丝带撒花粒子与今日番茄统计。
  - **多宠同屏社交相遇**：同时召唤多位桌宠（最多 6 位）时，彼此走近会自动转身面向对方、挥手点名问好并接梗冒爱心。
  - **部位差异化交互**：区分摸头顶、戳脸颊、戳肚子、轻拍身体与滚轮摸头；支持投喂 2-Bone IK 食物咬痕与 2.5D 面部关键点可视化校准面板。
- **安全、离线与跨机打包**
  - 全部核心渲染、状态监听与 2D/2.5D/3D 导入均在本地离线运行；可选云端 API Key 使用 Windows DPAPI 加密存储，本地 3D 资源服务采用随机 Token 白名单与严格安全头。
  - 恶作剧模式默认关闭（可在设置/托盘按需开启，按 Esc 立即中断）。

---

## 快速开始

### 环境要求
- Windows 10 / 11
- Python 3.10+（推荐 3.11 ~ 3.14）

### 安装与运行

最简方式：直接双击根目录的 **`start.bat`**（首次启动会自动检测并一键安装 3D 渲染与真人语音依赖，随即弹出「一键配置向导」，勾选创建桌面与开始菜单图标后，以后像普通电脑软件一样直接双击桌面「桌面宠物 Deskling」图标即可无黑框秒开）。

或手动命令行运行：

```powershell
python -m pip install -r requirements.txt
python main.py
```

运行 `create_shortcut.bat` 可在桌面创建「桌面宠物」快捷方式。

### 可选：本地 AI 去底与二次元幻化依赖

```powershell
python -m pip install -r requirements-ai.txt
```

### 运行测试与检查

```powershell
python -m pytest -q
ruff check petapp main.py tests tools
mypy petapp main.py
```

---

## 目录结构

```text
DesktopPet/
├── main.py                       # 程序入口与 QtWebEngine 跨机环境配置
├── start.bat / debug.bat         # Windows 启动脚本
├── create_shortcut.bat           # 创建桌面快捷方式
├── requirements.txt              # 运行依赖（PyQt6 / WebEngine / edge-tts / miniaudio 等）
├── requirements-ai.txt           # 可选本地 AI 去底（rembg / onnxruntime）
├── petapp/                       # 核心源码
│   ├── web3d/                    # Three.js + VRM / 2.5D 渲染器源码与打包产物
│   ├── dialogs/                  # 设置面板、欢迎向导、AI 聊天窗、CC0 模型库、动作库、2.5D 面部校准
│   ├── desktop_app.py            # Windows 桌面/开始菜单快捷方式与开机自启集成
│   ├── profile.py                # 跨版本统一同步的亲密度养成档案与无损合并迁移
│   ├── music_meter.py            # 零依赖 ctypes Windows WASAPI 系统音频律动检测
│   ├── ai_chat.py                # AI 自由对话、自然语言控宠指令、长短分流与连接测试
│   ├── web3d_view.py             # PyQt6 透明 WebEngine 宿主与白名单本地资源服务
│   ├── window.py                 # 透明置顶宠物窗口、部位交互、番茄钟与状态机
│   ├── overlays.py               # 气泡排版缓存、番茄钟 HUD、彩带撒花粒子与 2D 绘制
│   ├── manager.py                # 多宠物管理、托盘、设置与角色生命周期
│   ├── social.py                 # 多宠同屏社交相遇检测与对话编排
│   ├── tts.py / audio.py         # 真人神经 TTS、断网降级与 30Hz 共振峰口型分析
│   ├── vision.py / packager.py   # 抠图、OpenCV 面部关键点检测与角色打包管线
│   └── cloud_ai.py / net.py      # 可选云端 3D / 生图接口与 HTTPS/DPAPI 安全层
├── assets/                       # 应用图标、44.1kHz 重制音效、食物/道具、.vrma 动画与预览图
├── characters/                   # 内置 3D VRM / 2.5D 角色与真人语音包
├── tools/                        # PyInstaller 打包脚本与辅助工具
└── tests/                        # 179 项单元、JS 与 GUI 回归测试
```

---

## 致谢与协议

- 3D 渲染基于 [Three.js](https://threejs.org/) 与 [@pixiv/three-vrm](https://github.com/pixiv/three-vrm)。
- `.vrma` 动捕动画来源于开源 MIT 协议项目（`pixiv/ChatVRM`、`tk256ailab/vrm-viewer`）。
- 本项目采用 MIT License，详见 [LICENSE](LICENSE)。

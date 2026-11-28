# 桌面宠物 Deskling

一个基于 **PyQt6 + Three.js (`@pixiv/three-vrm`)** 的 Windows 透明桌面宠物应用：无边框、透明置顶、支持 3D VRM 与 2.5D 立绘角色，具备动捕动画、视线追踪、贴地阴影、投喂互动、柔体拖拽与角色自定义导入。

![桌面预览](screenshots/preview_v2.png)

---

## 主要特性（v2.0.0）

- **3D VRM 角色与动捕动画**
  - 内置 `Three.js + @pixiv/three-vrm + @pixiv/three-vrm-animation` 本地离线渲染引擎，支持 VRM 0.x / VRM 1.0 及 `.glb` 模型。
  - 集成 11 套开源 `.vrma` 动捕动画（待机、招手、害羞、拍手庆祝、跳跃、伸懒腰、放松、生气、惊讶、思考、东张西望），支持平滑淡入淡出过渡与实时鼠标视线追踪。
  - 脚底动态贴地锁 + 双脚独立接触 AO 阴影，消除角色悬空感与待机微抖；平滑连续漫游，消除顿挫平移。
- **丰富的桌面互动**
  - **投喂食物**：右键投喂奶茶、鸡腿、拉面、辣椒，3D 模式下会在角色手边渲染食物并随咀嚼逐渐吃完。
  - **摸头 / 戳脸 / 拎起**：滚轮摸头降火气、连点触发暴走互动、拎起支持领口钟摆晃动与自由落体，松手可停靠在其他应用窗口顶部。
  - **2.5D 柔体立绘**：普通照片/立绘导入后支持 2.5D 网格渲染，带双段弹簧柔体弯曲与悬空摆动物理。
- **灵活的角色管理与导入**
  - 支持直接导入 `.vrm` / `.glb` 3D 模型或任意 PNG / JPG / WEBP 图片（本地 `rembg` AI 去背景）。
  - 支持对已有自定义角色右键「编辑角色信息」直接切换/重新建模。
  - 全部核心功能 **100% 离线免费可用**，无需填写任何 API Key；同时在「设置 → AI 3D 接口」可选配置 Tripo3D、HuggingFace Token 或硅基流动 / OpenAI 兼容生图接口，实现单图转 3D 或全身重绘。

---

## 快速开始

### 环境要求
- Windows 10 / 11
- Python 3.10+（推荐 3.11 ~ 3.14）

### 安装与运行

最简方式：直接双击根目录的 **`start.bat`**（会自动检测并安装缺失的 Python 依赖，已安装则直接跳过启动）。

或手动命令行运行：

```powershell
python -m pip install -r requirements.txt
python main.py
```

运行 `create_shortcut.bat` 可在桌面创建「桌面宠物」快捷方式。

### 可选：本地 AI 去底依赖

```powershell
python -m pip install -r requirements-ai.txt
```

### 运行测试

```powershell
python -m pytest -q
```

---

## 目录结构

```text
DesktopPet/
├── main.py                       # 程序入口
├── start.bat / debug.bat         # Windows 启动脚本
├── create_shortcut.bat           # 创建桌面快捷方式
├── requirements.txt              # 运行依赖（PyQt6 / WebEngine / Pillow 等）
├── requirements-ai.txt           # 可选本地 AI 去底（rembg / onnxruntime）
├── petapp/                       # 核心源码
│   ├── web3d/                    # Three.js + VRM 3D/2.5D 渲染器与打包产物
│   ├── web3d_view.py             # PyQt6 透明 WebEngine 宿主与本地资源服务
│   ├── window.py                 # 透明置顶宠物窗口、物理与互动状态机
│   ├── manager.py                # 多宠物管理、托盘、设置与角色重建模
│   ├── ui.py                     # 设置面板、导入与编辑弹窗
│   ├── packager.py               # 单图 / VRM / GLB 角色打包管线
│   └── cloud_ai.py               # 可选云端 3D / 生图接口（混元 3D / Tripo3D / OpenAI 兼容）
├── assets/                       # 应用图标、音效、食物贴图、.vrma 动捕动画
├── characters/                   # 内置 3D / 2.5D 角色
├── tools/                        # 快捷方式与素材工具
└── tests/                        # 单元与 GUI 自动化测试
```

---

## 致谢与协议

- 3D 渲染基于 [Three.js](https://threejs.org/) 与 [@pixiv/three-vrm](https://github.com/pixiv/three-vrm)。
- `.vrma` 动捕动画来源于开源 MIT 协议项目（`pixiv/ChatVRM`、`tk256ailab/vrm-viewer`）。
- 本项目采用 MIT License，详见 [LICENSE](LICENSE)。

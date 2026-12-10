# 3D 动捕动作库（支持 `.vrma` 与 Mixamo `.fbx`）

本目录存放 3D VRM 角色的动捕动画文件。软件已内置 **VRMA + Mixamo FBX 四元数重定向引擎**，只要把动捕文件按下面命名丢进本目录，重启软件即可自动生效，**无需修改任何代码**！

## 支持的文件名（优先级：`.fbx` > 同名 `.vrma` > 内置默认 `.vrma`）

| 文件名 | 对应状态 / 动作 |
| :--- | :--- |
| `idle.fbx` / `idle_loop.vrma` | 站立待机 |
| `walk.fbx` / `walk.vrma` | 走路漫游 |
| `sit.fbx` / `sit.vrma` | 坐下 |
| `sleep.fbx` / `sleep.vrma` | 睡觉 |
| `drag.fbx` / `drag.vrma` | 被拎起悬空 |
| `eat.fbx` / `eat.vrma` | 投喂吃东西 |
| `rage.fbx` / `angry.vrma` | 暴走生气 |
| `study.fbx` / `thinking.vrma` | 学习思考 |
| `wave.fbx` / `goodbye.vrma` | 挥手打招呼 |
| `dance.fbx` / `clapping.vrma` | 跳舞 |
| `stretch.fbx` / `sleepy.vrma` | 伸懒腰 |
| `jump.fbx` / `jump.vrma` | 跳跃 |
| `shy.fbx` / `blush.vrma` | 害羞 |
| `bow.fbx` / `relax.vrma` | 鞠躬 / 放松 |

## 如何从 Adobe Mixamo 免费获取真人级丝滑动作
1. 打开 [Mixamo](https://www.mixamo.com/)（免费注册 Adobe 账号即可使用）。
2. 在 **Animations** 里搜索任意动作（例如 `Walking`、`Sitting Idle`、`Silly Dancing`、`Angry`、`Waving`）。
3. 点击 **Download**，格式选择 **`FBX Binary (.fbx)`**，Skin 选择 **`Without Skin`**（体积最小，只有几十 KB）。
4. 把下载的 `.fbx` 重命名为上表对应的文件名（如 `walk.fbx`、`dance.fbx`）放进本目录，重启软件即可！

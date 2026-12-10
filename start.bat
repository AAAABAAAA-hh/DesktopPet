@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYTHON="
if exist "%~dp0.venv\Scripts\python.exe" (
    set "PYTHON=%~dp0.venv\Scripts\python.exe"
) else (
    where python >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON=python"
    ) else (
        where py >nul 2>nul
        if not errorlevel 1 (
            set "PYTHON=py -3"
        ) else (
            echo [桌面宠物] 未检测到 Python，请先安装 Python 3.10 或更高版本并勾选 Add to PATH。
            pause
            exit /b 1
        )
    )
)

if not exist "%~dp0petapp\web3d\dist\pet3d.bundle.js" (
    echo [桌面宠物] 警告：未找到 3D 渲染包 petapp\web3d\dist\pet3d.bundle.js，请确认已完整解压压缩包。
)

%PYTHON% -c "from PyQt6.QtWebEngineWidgets import QWebEngineView; import PyQt6, cv2, PIL, numpy, edge_tts, miniaudio" >nul 2>nul
if errorlevel 1 (
    echo [桌面宠物] 首次启动检测到缺少 3D 渲染或真人语音依赖，正在一键自动配置，请稍候...
    %PYTHON% -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo [桌面宠物] 镜像源安装失败，尝试使用默认源安装...
        %PYTHON% -m pip install -r requirements.txt
    )
    %PYTHON% -c "from PyQt6.QtWebEngineWidgets import QWebEngineView" >nul 2>nul
    if errorlevel 1 (
        echo [桌面宠物] 检测到 PyQt6 与 PyQt6-WebEngine 版本不匹配，正在自动对齐升级以启用 3D 模型...
        %PYTHON% -m pip install --upgrade --force-reinstall PyQt6 PyQt6-WebEngine -i https://pypi.tuna.tsinghua.edu.cn/simple
        if errorlevel 1 (
            %PYTHON% -m pip install --upgrade --force-reinstall PyQt6 PyQt6-WebEngine
        )
    )
    %PYTHON% -c "from PyQt6.QtWebEngineWidgets import QWebEngineView" >nul 2>nul
    if errorlevel 1 (
        echo.
        echo [桌面宠物] 警告：PyQt6-WebEngine 仍无法加载，3D 模型将自动回退为 2D。
        echo [桌面宠物] 可运行 debug.bat 查看详细报错信息。
    ) else (
        echo [桌面宠物] 3D 渲染依赖已就绪，正在启动...
    )
)

set "PYTHONW="
for /f "usebackq delims=" %%I in (`%PYTHON% -c "import os, sys; p = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'); print(p if os.path.isfile(p) else '')"`) do set "PYTHONW=%%I"

if defined PYTHONW (
    start "" "%PYTHONW%" "%~dp0main.py"
    exit /b 0
)

where pyw >nul 2>nul
if not errorlevel 1 (
    start "" pyw -3 "%~dp0main.py"
    exit /b 0
)

start "" %PYTHON% "%~dp0main.py"
exit /b 0

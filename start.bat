@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo [桌面宠物] 未检测到 Python，请先安装 Python 3.10 或更高版本并勾选 Add to PATH。
        pause
        exit /b 1
    )
    set "PYTHON=py -3"
) else (
    set "PYTHON=python"
)

%PYTHON% -c "import PyQt6, PyQt6.QtWebEngineWidgets, cv2, PIL, numpy, scipy" >nul 2>nul
if errorlevel 1 (
    echo [桌面宠物] 首次启动检测到缺少运行依赖，正在自动安装，请稍候...
    %PYTHON% -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo [桌面宠物] 镜像源安装失败，尝试使用默认源安装...
        %PYTHON% -m pip install -r requirements.txt
        if errorlevel 1 (
            echo.
            echo [桌面宠物] 依赖安装失败，请运行 debug.bat 查看详细错误。
            pause
            exit /b 1
        )
    )
    echo [桌面宠物] 依赖安装完成，正在启动...
)

where pythonw >nul 2>nul
if not errorlevel 1 (
    start "" pythonw "%~dp0main.py"
    exit /b 0
)

start "" %PYTHON% "%~dp0main.py"
exit /b 0

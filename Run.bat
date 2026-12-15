@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul

:: ============================================================
:: Python 解释器自动探测:
:: 想强制指定，取消下面这行注释并改成你自己的路径即可：
:: set "PY_CMD=D:\Python312\python.exe"
:: ============================================================
set "PY_CMD="

:: 第1优先：Python 3.12（支持 Python 3.9-3.12，推荐 3.12）
if not defined PY_CMD (py -3.12 --version >nul 2>&1 && set "PY_CMD=py -3.12")
if not defined PY_CMD (python3.12 --version >nul 2>&1 && set "PY_CMD=python3.12")
if not defined PY_CMD if exist "%LocalAppData%\Microsoft\WindowsApps\python3.12.exe" set "PY_CMD=%LocalAppData%\Microsoft\WindowsApps\python3.12.exe"
if not defined PY_CMD if exist "%LocalAppData%\Programs\Python\Python312\python.exe" set "PY_CMD=%LocalAppData%\Programs\Python\Python312\python.exe"
if not defined PY_CMD if exist "%ProgramFiles%\Python312\python.exe" set "PY_CMD=%ProgramFiles%\Python312\python.exe"
if not defined PY_CMD if exist "C:\Python312\python.exe" set "PY_CMD=C:\Python312\python.exe"

:: 第2优先：3.11（3.10/3.9 可通过顶部 PY_CMD 手动指定）
if not defined PY_CMD (py -3.11 --version >nul 2>&1 && set "PY_CMD=py -3.11")
if not defined PY_CMD (python3.11 --version >nul 2>&1 && set "PY_CMD=python3.11")
if not defined PY_CMD if exist "%LocalAppData%\Programs\Python\Python311\python.exe" set "PY_CMD=%LocalAppData%\Programs\Python\Python311\python.exe"
if not defined PY_CMD if exist "%ProgramFiles%\Python311\python.exe" set "PY_CMD=%ProgramFiles%\Python311\python.exe"

:: 兜底：PATH 里的 python（下面还会再校验版本，3.13 会被拦下并提示）
if not defined PY_CMD (py -3 --version >nul 2>&1 && set "PY_CMD=py -3")
if not defined PY_CMD (python --version >nul 2>&1 && set "PY_CMD=python")

:: ---------------------------
:: 检查微信版本
:: ---------------------------
:: 依次检测 Weixin 和 WeChat 注册表路径,优先 Weixin
:: ---------------------------
set "wxversion="
rem 优先依次检测 Weixin 和 WeChat 的 DisplayVersion
for %%K in (
    "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Weixin"
    "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\WeChat"
) do (
    for /f "tokens=2,*" %%i in ('reg query %%K /v DisplayVersion 2^>nul ^| find "DisplayVersion"') do (
        set "wxversion=%%j"
        set "RegPath=%%K"
        goto :found_wxversion
    )
)
if not defined wxversion (
    echo " 警告：未检测到微信安装或无法读取注册表！"
    echo "这可能是由于以下原因："
    echo "1. 微信未正确安装"
    echo "2. 注册表访问权限不足"
    echo "3. 微信版本过老或过新"
    echo "4. 您使用的是便携版微信"
    echo.
    echo "程序将跳过微信版本检查并继续运行。"
    echo "如果程序启动后无法控制微信,请安装微信4.1.2~4.1.7以内版本：https://www.123865.com/s/tB1wvd-LWaAA"
    echo.
    echo "3秒后自动继续..."
    timeout /t 3 /nobreak >nul
    goto :check_python
)
:found_wxversion

if not defined wxversion (
    echo "警告：无法获取微信版本号！"
    echo "程序将跳过微信版本检查并继续运行,但建议检查微信安装状态。"
    echo "如果程序启动后无法控制微信,请安装微信4.1.2~4.1.7以内版本：https://www.123865.com/s/tB1wvd-LWaAA"
    echo.
    echo "3秒后自动继续..."
    timeout /t 3 /nobreak >nul
    goto :check_python
)

:: 解析主版本号
for /f "tokens=1 delims=." %%a in ("!wxversion!") do (
    set "major=%%a"
)

:: 只判断主版本
if !major! lss 3 (
    echo "当前微信版本 !wxversion!,版本过低！"
    echo "请安装微信4.1.2~4.1.7以内版本"
    echo.
    echo "如果您确信已经安装了正确版本的微信,请按下键盘任意键继续运行程序,否则关闭窗口退出。"
    pause
    goto :check_python
)
rem 只校验主版本号：>= 3 一律放行（4.x 以后版本最高只支持4.1.7）

echo "微信版本检查通过：!wxversion!"

:check_python

:: ---------------------------
:: 检查 Python 是否安装
:: ---------------------------
echo 检查Python环境...
if defined PY_CMD echo    使用解释器：%PY_CMD%
%PY_CMD% --version >nul 2>&1
if %errorlevel% neq 0 (
    echo "未找到可用的 Python（需要 Python 3.9-3.12）！"
    echo "请安装 Python 3.12（安装时务必勾选 Add Python to PATH）"
    echo "或把脚本顶部的 PY_CMD 改成你的 python.exe 完整路径"
    pause
    exit /b 1
)

:: 获取 Python 版本
for /f "tokens=2,*" %%i in ('%PY_CMD% --version 2^>^&1') do set "pyversion=%%i"
echo "检测到Python版本：%pyversion%"

:: 解析版本号
for /f "tokens=1,2,3 delims=." %%a in ("%pyversion%") do (
    set "py_major=%%a"
    set "py_minor=%%b"
    set "py_patch=%%c"
)

:: 检查主版本号
if "%py_major%" neq "3" (
    echo " 不支持的Python主版本：%pyversion%"
    echo "支持版本：Python 3.9-3.12"
    echo "当前版本：Python %pyversion%"
    pause
    exit /b 1
)

:: 检查次版本号范围 (3.9-3.12)
if %py_minor% lss 9 (
    echo "Python版本过低：%pyversion%"
    echo "最低要求：Python 3.9"
    echo "当前版本：Python %pyversion%"
    echo "请升级Python版本"
    pause
    exit /b 1
)
if %py_minor% gtr 12 (
    echo "Python版本过高：%pyversion%"       
    echo "支持版本：Python 3.9-3.12"
    echo "当前版本：Python %pyversion%"
    echo "可能存在兼容性问题,建议降级"
    pause
    exit /b 1
)

echo "Python版本检查通过：%pyversion% (满足3.9-3.12要求)"

:: ---------------------------
:: 检查 pip 是否存在
:: ---------------------------
%PY_CMD% -m pip --version >nul 2>&1
if %errorlevel% neq 0 (
    echo "pip 未安装,请先安装 pip。"
    pause
    exit /b 1
)

:: ---------------------------
:: 升级 pip（静默）
:: ---------------------------
echo " 升级 pip..."
%PY_CMD% -m pip install --upgrade pip --index-url https://mirrors.aliyun.com/pypi/simple/ --trusted-host mirrors.aliyun.com >nul 2>&1

:INSTALL
echo "正在安装依赖..."
echo "使用多源策略：阿里源(主) + 清华源(备)"

:: 使用多源安装：减少网络拥堵
%PY_CMD% -m pip install -r requirements.txt -f ./libs ^
    --index-url https://mirrors.aliyun.com/pypi/simple/ ^
    --extra-index-url https://pypi.tuna.tsinghua.edu.cn/simple ^
    --trusted-host mirrors.aliyun.com ^
    --trusted-host pypi.tuna.tsinghua.edu.cn

if !errorlevel! neq 0 (
    echo "安装依赖失败,请检查网络或 requirements.txt 是否存在"
    pause
    exit /b 1
)

:: ---------------------------
:: 私有微信自动化库（不随发布包分发，由运行环境自行在线获取）
:: ---------------------------
echo.
echo "检查/安装私有微信自动化库 wxautox4（从 PyPI 在线下载，不随本发布包分发）..."
%PY_CMD% -m pip install --upgrade wxautox4 ^
    --index-url https://mirrors.aliyun.com/pypi/simple/ ^
    --extra-index-url https://pypi.tuna.tsinghua.edu.cn/simple ^
    --extra-index-url https://pypi.org/simple ^
    --trusted-host mirrors.aliyun.com ^
    --trusted-host pypi.tuna.tsinghua.edu.cn
if !errorlevel! neq 0 (
    echo.
    echo "在线安装 wxautox4 失败。"
    echo "  - 请检查网络后重新运行 Run.bat"
    echo "  - 或手动执行: %PY_CMD% -m pip install wxautox4"
    echo "  - 如已获得定制私有库 wxautox4_wechatbot 授权，可自行安装后重试"
    pause
    exit /b 1
)
echo "私有库 wxautox4 安装/更新完成（授权与激活请遵循其作者说明）。"

echo "所有依赖安装成功！"

:: 清屏
cls

echo " 程序更新完成！"

:: 清屏
cls

:: ---------------------------
:: 启动程序
:: ---------------------------
echo " 启动主程序..."
%PY_CMD% config_editor.py
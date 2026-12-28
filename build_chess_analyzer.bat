@echo off
setlocal
cd /d "%~dp0"

echo ================================================
echo  CHESS ANALYZER - FIXED PYINSTALLER BUILD
echo ================================================
echo.

if not exist "main.py" (
    echo ERROR: main.py is missing from this folder.
    pause
    exit /b 1
)

if not exist "pyi_rth_torch_dynamo_stub.py" (
    echo ERROR: pyi_rth_torch_dynamo_stub.py is missing.
    echo Keep this file beside this BAT file.
    pause
    exit /b 1
)

set "STOCKFISH_SOURCE="
if exist "stockfish.exe" set "STOCKFISH_SOURCE=stockfish.exe"
if not defined STOCKFISH_SOURCE if exist "stockfish\stockfish.exe" set "STOCKFISH_SOURCE=stockfish\stockfish.exe"
if not defined STOCKFISH_SOURCE (
    echo ERROR: Stockfish executable was not found.
    echo Put it here as stockfish.exe or stockfish\stockfish.exe.
    pause
    exit /b 1
)

echo Using Stockfish: %STOCKFISH_SOURCE%
echo.
echo Checking Python and required packages...
python --version
if errorlevel 1 goto failed
python -c "import cv2, mss, numpy, chess, ultralytics, huggingface_hub, pynput, torch, torchvision; print('torch', torch.__version__); print('torchvision', torchvision.__version__)"
if errorlevel 1 goto failed

echo.
echo Installing PyInstaller...
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto failed

echo.
echo Removing previous build output...
if exist "build" rmdir /s /q "build"
if exist "dist\ChessAnalyzer" rmdir /s /q "dist\ChessAnalyzer"
if exist "ChessAnalyzer.spec" del /q "ChessAnalyzer.spec"

echo.
echo Building the one-folder EXE with the TorchDynamo workaround...
echo This can take several minutes because PyTorch is large.
echo.
python -m PyInstaller --noconfirm --clean --onedir --console --name ChessAnalyzer --runtime-hook "pyi_rth_torch_dynamo_stub.py" --add-binary "%STOCKFISH_SOURCE%;." --collect-all torch --collect-all torchvision --collect-all ultralytics --collect-all cv2 --collect-all numpy --collect-all mss --collect-all chess --collect-all huggingface_hub --collect-all pynput main.py
if errorlevel 1 goto failed

echo.
echo ================================================
echo BUILD COMPLETED
echo ================================================
echo EXE: dist\ChessAnalyzer\ChessAnalyzer.exe
echo Keep the entire dist\ChessAnalyzer folder together.
echo The first launch needs internet to download the YOLO model from Hugging Face.
echo.
pause
exit /b 0

:failed
echo.
echo BUILD FAILED. Copy the full error text above and send it.
echo.
pause
exit /b 1

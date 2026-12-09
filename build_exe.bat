@echo off
chcp 65001 > nul
echo [1/2] 필요한 패키지 설치 중...
pip install -r requirements.txt pyinstaller
echo.
echo [2/2] EXE 만드는 중... (1~2분)
pyinstaller --onefile --name BoardGameServer ^
  --add-data "static;static" ^
  --hidden-import engineio.async_drivers.threading ^
  --collect-submodules simple_websocket ^
  server.py
echo.
echo 완성: dist\BoardGameServer.exe
echo 이 파일 하나만 서버 역할을 할 PC에 복사해서 실행하면 됩니다.
pause

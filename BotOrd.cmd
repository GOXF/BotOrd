@echo off
setlocal
if not defined BOTORD_SELFTEST if "%RUNNORM_SELFTEST%"=="1" set "BOTORD_SELFTEST=1"
pushd "%~dp0" || exit /b 1
if not exist "target\release\botord.exe" (
  cargo build --release --offline --locked --target-dir target -p botord
  if errorlevel 1 goto build_failed
)
if "%BOTORD_SELFTEST%"=="1" (
  "target\release\botord.exe" self-test
) else (
  "target\release\botord.exe" %*
)
set "status=%errorlevel%"
if not "%status%"=="0" if "%~1"=="" if not "%BOTORD_SELFTEST%"=="1" pause
popd
exit /b %status%
:build_failed
echo BotOrd could not build. No files were reset. 1>&2
echo Install Rust and run: cargo --config net.offline=false fetch --locked 1>&2
if "%~1"=="" if not "%BOTORD_SELFTEST%"=="1" pause
popd
exit /b 1

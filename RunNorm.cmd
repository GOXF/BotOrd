@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist "target\release\runnorm.exe" (
  cargo build --release --offline --locked --target-dir target -p runnorm
  if errorlevel 1 goto build_failed
)
if "%RUNNORM_SELFTEST%"=="1" (
  "target\release\runnorm.exe" self-test
) else (
  "target\release\runnorm.exe" %*
)
set "status=%errorlevel%"
if not "%status%"=="0" if "%~1"=="" if not "%RUNNORM_SELFTEST%"=="1" pause
popd
exit /b %status%
:build_failed
echo RunNorm could not build. No files were reset. 1>&2
echo Install Rust and run: cargo --config net.offline=false fetch --locked 1>&2
if "%~1"=="" if not "%RUNNORM_SELFTEST%"=="1" pause
popd
exit /b 1

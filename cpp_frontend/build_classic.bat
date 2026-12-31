@echo off
setlocal

set VCVARS="C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\VC\Auxiliary\Build\vcvarsall.bat"
set CMAKE="C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
set NINJA="C:\Program Files (x86)\Microsoft Visual Studio\18\BuildTools\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe"
set QTDIR=C:/Qt/6.8.3/msvc2022_64

call %VCVARS% x64
if errorlevel 1 goto :error

cd /d %~dp0
if not exist build_classic mkdir build_classic
cd build_classic

%CMAKE% -G Ninja ^
    -DCMAKE_MAKE_PROGRAM=%NINJA% ^
    -DCMAKE_BUILD_TYPE=Release ^
    -DCMAKE_PREFIX_PATH=%QTDIR% ^
    -DCHATAPP_CLASSIC_ONLY=ON ^
    ..
if errorlevel 1 goto :error

%CMAKE% --build .
if errorlevel 1 goto :error

echo.
echo CLASSIC BUILD SUCCEEDED
exit /b 0

:error
echo.
echo CLASSIC BUILD FAILED
exit /b 1

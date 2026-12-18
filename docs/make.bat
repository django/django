@ECHO OFF
setlocal

pushd %~dp0

REM Command file for Sphinx documentation

if "%PYTHON%" == "" (
	set PYTHON=python
)
if "%SPHINXBUILD%" == "" (
	set SPHINXBUILD=sphinx-build
)
set SOURCEDIR=.
if "%BUILDDIR%" == "" (
	set BUILDDIR=_build
)
set ALLSPHINXOPTS=-n %SPHINXOPTS% %O%

if "%1" == "" goto help
if "%1" == "help" goto help

if "%1" == "htmlview" (
	call :check_sphinx || goto fail
	%SPHINXBUILD% -M html %SOURCEDIR% %BUILDDIR% %ALLSPHINXOPTS%
	if errorlevel 1 goto fail
	%PYTHON% -m webbrowser "%BUILDDIR%/html/index.html"
	if errorlevel 1 goto fail
	goto end
)

if "%1" == "black" (
	call :run_black || goto fail
	goto end
)

if "%1" == "lint" (
	call :run_lint || goto fail
	goto end
)

if "%1" == "epubcheck" (
	call :check_sphinx || goto fail
	%SPHINXBUILD% -M epub %SOURCEDIR% %BUILDDIR% %ALLSPHINXOPTS%
	if errorlevel 1 goto fail
	%PYTHON% -m epubcheck %BUILDDIR%/epub/Django.epub
	if errorlevel 1 goto fail
	echo.
	echo.EPUBCheck complete.
	goto end
)

if "%1" == "check" (
	call :run_check || goto fail
	goto end
)

call :check_sphinx || goto fail
%SPHINXBUILD% -M %1 %SOURCEDIR% %BUILDDIR% %ALLSPHINXOPTS%
if errorlevel 1 goto fail
goto end

:help
call :check_sphinx || goto fail
%SPHINXBUILD% -M help %SOURCEDIR% %BUILDDIR% %ALLSPHINXOPTS%
if errorlevel 1 goto fail
echo.
echo.Additional Django targets:
echo.  htmlview   to open the index page built by the html target in your browser
echo.  spelling   to check for typos in documentation
echo.  black      to apply the black formatting to code blocks in documentation
echo.  lint       to check for linting errors in documentation
echo.  epubcheck  to validate the epub build with EPUBCheck
echo.  check      to run spelling, black, and lint checks
goto end

:check_sphinx
%SPHINXBUILD% >NUL 2>NUL
if errorlevel 9009 (
	echo.
	echo.The 'sphinx-build' command was not found. Make sure you have Sphinx
	echo.installed, then set the SPHINXBUILD environment variable to point
	echo.to the full path of the 'sphinx-build' executable. Alternatively you
	echo.may add the Sphinx directory to PATH.
	echo.
	echo.If you don't have Sphinx installed, grab it from
	echo.https://www.sphinx-doc.org/
	exit /b 1
)
exit /b 0

:run_black
%PYTHON% blacken-sources.py
if errorlevel 1 exit /b 1
echo.
echo.Code blocks reformatted
exit /b 0

:run_lint
%PYTHON% lint.py
if errorlevel 1 exit /b 1
echo.
echo.Documentation lint complete.
exit /b 0

:run_check
set CHECK_FAILED=
call :run_lint
if errorlevel 1 set CHECK_FAILED=1
call :run_black
if errorlevel 1 set CHECK_FAILED=1
call :check_sphinx
if errorlevel 1 (
	set CHECK_FAILED=1
) else (
	%SPHINXBUILD% -M spelling %SOURCEDIR% %BUILDDIR% -q -W %ALLSPHINXOPTS%
	if errorlevel 1 set CHECK_FAILED=1
)
echo.
if defined CHECK_FAILED (
	echo.Some checks failed.
	exit /b 1
)
echo.All style and spelling checks passed.
exit /b 0

:fail
popd
exit /b 1

:end
popd

@set INNO_COMPILER="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"

@echo Clearing dist...
rmdir /s /q build dist dist-win 2>nul

@echo Building executable...
call poetry run python setup.py py2exe -q
@IF %ERRORLEVEL% NEQ 0 (
    @echo "py2exe failed."
    @exit %ERRORLEVEL%
)

@echo Copying in C runtime DLL...
copy media\vcruntime140\*.dll dist\ >nul

@echo Copying in tzdata...
call poetry run python -c "import os, shutil, tzdata; shutil.copytree(tzdata.__path__[0], os.path.join('dist', 'lib', 'tzdata'))"

@rem Copy in AWS S3 remote database dependencies
@echo Copying in apsw...
call poetry run python -c "import os, shutil, apsw; shutil.copytree(os.path.dirname(apsw.__file__), os.path.join('dist', 'lib', 'apsw'))"

@rem Copy in AWS S3 data access dependencies (botocore, boto3, s3transfer, jmespath).
@rem See copy_aws_deps.py for details on why this is needed and the slimming strategy.
@echo Copying in AWS S3 dependencies...
call poetry run python copy_aws_deps.py

@rem Ensure no certificates were bundled, such as ones that a dependency vendors
@echo Checking for certificates...
call poetry run python check_no_certificates.py dist
@IF %ERRORLEVEL% NEQ 0 (
    @echo "ERROR: Certificates found in dist. Aborting."
    @exit %ERRORLEVEL%
)

@echo Built files:
dir dist

@echo Regenerating list of built files in installer script...
call poetry run python make_win_installer.py

@echo Building installer...
%INNO_COMPILER% /Q win-installer.iss
@IF %ERRORLEVEL% NEQ 0 (
    @echo "Inno Setup compiler failed."
    @exit %ERRORLEVEL%
)

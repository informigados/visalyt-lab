param(
    [string]$Python = "",
    [string]$InnoCompiler = "",
    [switch]$PackageOnly
)

$ErrorActionPreference = 'Stop'
$repository = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if (-not $Python) {
    $Python = Join-Path $repository '.venv\Scripts\python.exe'
}
$Python = (Resolve-Path -LiteralPath $Python).Path
Set-Location -LiteralPath $repository

$info = & $Python -c "import sys, platform, visalyt; print(visalyt.__version__ + '|' + platform.machine()); assert sys.platform == 'win32' and sys.maxsize > 2**32"
if ($LASTEXITCODE -ne 0 -or -not ($info -match '^[0-9]+\.[0-9]+\.[0-9]+\|AMD64$')) {
    throw 'Use the documented 64-bit Windows x64 Python environment.'
}
$version = ($info -split '\|')[0]
$release = Join-Path $repository "dist\$version"
$work = Join-Path $repository ('build\windows-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
New-Item -ItemType Directory -Path $release, $work -Force | Out-Null

if (-not $InnoCompiler) {
    $standard = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'
    if (Test-Path -LiteralPath $standard -PathType Leaf) {
        $InnoCompiler = $standard
    } else {
        $InnoCompiler = (Get-Command ISCC.exe -ErrorAction Stop).Source
    }
}
$InnoCompiler = (Resolve-Path -LiteralPath $InnoCompiler).Path

$bundle = Join-Path $release 'VisalytLab'
if ($PackageOnly) {
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $bundle 'build-manifest.json') | ConvertFrom-Json
    if ($manifest.version -ne $version -or -not (Test-Path -LiteralPath (Join-Path $bundle 'VisalytLab.exe'))) {
        throw 'The reusable bundle does not match this release.'
    }
} else {
    $assets = Join-Path $repository 'src\visalyt\assets'
    $translations = Join-Path $repository 'src\visalyt\i18n'
    $entry = Join-Path $PSScriptRoot 'launch.py'
    $icon = Join-Path $assets 'visalyt-icon.ico'
    $versionFile = Join-Path $work 'version-info.txt'
    $versionTuple = (($version -split '\.') -join ', ') + ', 0'
    @"
VSVersionInfo(
    ffi=FixedFileInfo(filevers=($versionTuple), prodvers=($versionTuple), mask=0x3f,
                      flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
    kids=[
        StringFileInfo([StringTable('040904B0', [
            StringStruct('CompanyName', 'INformigados'),
            StringStruct('FileDescription', 'Visalyt Lab'),
            StringStruct('FileVersion', '$version'),
            StringStruct('OriginalFilename', 'VisalytLab.exe'),
            StringStruct('ProductName', 'Visalyt Lab'),
            StringStruct('ProductVersion', '$version')
        ])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])
    ]
)
"@ | Set-Content -LiteralPath $versionFile -Encoding ascii
    $arguments = @(
        '-m', 'PyInstaller', '--name', 'VisalytLab', '--onedir', '--windowed', '--noupx', '--noconfirm',
        '--distpath', $release, '--workpath', $work, '--specpath', $work, '--icon', $icon,
        '--version-file', $versionFile,
        '--add-data', "$assets;visalyt/assets", '--add-data', "$translations;visalyt/i18n", '--collect-data', 'reportlab', '--collect-data', 'docx',
        '--hidden-import', 'keyring.backends.Windows'
    )
    $arguments += $entry
    & $Python @arguments
    if ($LASTEXITCODE -ne 0) {
        throw 'PyInstaller could not create the Windows application.'
    }
    & $Python (Join-Path $PSScriptRoot 'inventory.py') $bundle
    if ($LASTEXITCODE -ne 0) {
        throw 'The package inventory could not be generated.'
    }
}

& $InnoCompiler "/DAppVersion=$version" "/DBundleDir=$bundle" "/O$release" (Join-Path $PSScriptRoot 'visalyt.iss')
if ($LASTEXITCODE -ne 0) {
    throw 'Inno Setup could not create the installer.'
}
$installer = Join-Path $release "VisalytLab-Setup-$version-x64.exe"
$checksum = Get-FileHash -Algorithm SHA256 -LiteralPath $installer
"$($checksum.Hash.ToLowerInvariant())  $([System.IO.Path]::GetFileName($installer))" |
    Set-Content -Encoding ascii -LiteralPath "$installer.sha256"
Get-Item -LiteralPath $installer | Select-Object FullName,Length

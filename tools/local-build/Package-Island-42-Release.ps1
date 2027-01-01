[CmdletBinding()]
param(
    [ValidatePattern('^v4\.2-v[0-9]+\.[0-9]+\.[0-9]+$')][string]$Version = 'v4.2-v0.1.11',
    [string]$InstalledDirectory = 'D:\blender-island-4.2-v0.1',
    [string]$OutputDirectory,
    [string]$StagingDirectory,
    [string]$GitExecutable = 'C:/Users/81311/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/git/cmd/git.exe'
)

$ErrorActionPreference = 'Stop'
$root = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '../..'))
$stateRoot = Join-Path $root '.local-build'
if (!(Test-Path -LiteralPath $GitExecutable -PathType Leaf)) {
    $gitCmd = Get-Command git -ErrorAction SilentlyContinue
    if ($gitCmd) { $GitExecutable = $gitCmd.Source } else { throw "Git executable not found: $GitExecutable" }
}
if (!$OutputDirectory) { $OutputDirectory = Join-Path $stateRoot "packages/$Version" }
if (!$StagingDirectory) { $StagingDirectory = Join-Path $stateRoot "release-stage/$Version" }
$InstalledDirectory = [IO.Path]::GetFullPath($InstalledDirectory)
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
$StagingDirectory = [IO.Path]::GetFullPath($StagingDirectory)

$shortVer = $Version -replace '^v4\.2-', ''
$packageName = "blender-island-4.2-$shortVer-windows-x64"
$program = Join-Path $StagingDirectory $packageName
$package = Join-Path $OutputDirectory "$packageName.zip"
$releaseNotes = Join-Path $PSScriptRoot "RELEASE-4.2-$shortVer.md"

if (!(Test-Path -LiteralPath (Join-Path $InstalledDirectory 'blender-island.exe') -PathType Leaf)) {
    throw "Installed 4.2 build is missing: $InstalledDirectory\blender-island.exe"
}
if (!(Test-Path -LiteralPath $releaseNotes -PathType Leaf)) {
    throw "Release notes are missing: $releaseNotes"
}

$sourceCommit = (& $GitExecutable -C $root rev-parse --verify HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $sourceCommit -notmatch '^[0-9a-f]{40}$') {
    throw 'Cannot determine full source commit.'
}

foreach ($directory in @($StagingDirectory, $OutputDirectory)) {
    if (Test-Path -LiteralPath $directory) {
        throw "Release directory already exists. Choose a new destination: $directory"
    }
}
New-Item -ItemType Directory -Force -Path $OutputDirectory, $StagingDirectory, $program | Out-Null

$sourcePrefix = $InstalledDirectory.TrimEnd('\', '/') + '\'
Write-Host "Staging portable 4.2 release from $InstalledDirectory"
foreach ($file in Get-ChildItem -LiteralPath $InstalledDirectory -File -Recurse -Force) {
    if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) {
        throw "Unexpected symbolic link in installed runtime: $($file.FullName)"
    }
    $relative = $file.FullName.Substring($sourcePrefix.Length)
    # Exclude user configs, bytecode, debug symbols, import libs, and Steam-only launcher wrappers.
    if ($relative -match '^(portable|config)[\\/]' -or
        $relative -match '^[0-9]+\.[0-9]+[\\/]config[\\/]' -or
        $relative -match '(^|[\\/])__pycache__[\\/]' -or
        $file.Extension -ieq '.pyc' -or
        $file.Extension -ieq '.pdb' -or
        $file.Extension -ieq '.lib' -or
        $relative -ieq 'blender.exe' -or
        $relative -ieq 'blender-launcher.exe') { continue }

    $destination = Join-Path $program $relative
    [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($destination)) | Out-Null
    Copy-Item -LiteralPath $file.FullName -Destination $destination
    if ($file.DirectoryName -eq $InstalledDirectory -and $file.Extension -ieq '.cmd') {
        $text = [IO.File]::ReadAllText($destination).Replace('blender.exe', 'blender-island.exe')
        [IO.File]::WriteAllText($destination, $text, [Text.UTF8Encoding]::new($false))
    }
}

$runtimeDirectory = Join-Path $program '4.2'
$python = Join-Path $runtimeDirectory 'python/bin/python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Bundled Python is missing; cannot verify ZIP CRCs.'
}

# Verify installed built-in scripts match repository sources byte-for-byte.
$builtinFiles = @(
    'bl_operators/island_anim_layers.py', 'bl_operators/island_anim_layers_merge.py',
    'bl_ui/space_island_anim_layers.py', 'bl_operators/island_finger_picker_auto.py',
    'bl_operators/island_finger_picker.py', 'bl_operators/island_inbetween.py',
    'bl_operators/island_rotation.py', 'bl_operators/island_space_switch.py',
    'bl_operators/constraint.py', 'bl_operators/__init__.py',
    'bl_ui/space_view3d_island_picker.py', 'bl_ui/space_island_inbetween.py',
    'bl_ui/space_island_space_switch.py', 'bl_ui/properties_constraint.py',
    'bl_ui/space_dopesheet.py', 'bl_ui/space_graph.py', 'bl_ui/__init__.py'
)
foreach ($relative in $builtinFiles) {
    $sourceFile = Join-Path $root "scripts/startup/$relative"
    $installedFile = Join-Path $runtimeDirectory "scripts/startup/$relative"
    if (!(Test-Path -LiteralPath $installedFile) -or
        (Get-FileHash -LiteralPath $sourceFile -Algorithm SHA256).Hash -ne
        (Get-FileHash -LiteralPath $installedFile -Algorithm SHA256).Hash) {
        throw "Installed script differs from source: $relative"
    }
}

$portable = Join-Path $program 'portable'
$config = Join-Path $portable 'config'
$docs = Join-Path $program 'docs'
New-Item -ItemType Directory -Path $config, $docs | Out-Null
# Keep the portable root even when an extractor drops empty directories. Let Blender
# initialize its default asset library on the end user's machine.
'此目录保存本便携版的个人配置。移动程序时请一并保留。' |
    Set-Content -LiteralPath (Join-Path $portable 'README.txt') -Encoding UTF8
Copy-Item -LiteralPath (Join-Path $root 'COPYING') -Destination (Join-Path $program 'COPYING')
foreach ($name in @('BLENDER-ISLAND-42.md', 'ANIMATION-LAYERS.md', 'FINGER-PICKER.md', 'INBETWEEN.md', 'CURSOR-WORLD-SNAP.md',
                    'SMART-CONSTRAINT.md', 'CHILDOF-SPACE-SWITCH.md', 'SMART-ROTATION-CONVERSION.md',
                    'TRANSFORM-CHANNELS-AND-HANDLES.md')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination $docs
}
Copy-Item -LiteralPath $releaseNotes -Destination $docs

$metadataPath = Join-Path $StagingDirectory 'compiled-metadata.json'
$validationScript = Join-Path $StagingDirectory 'validate-release.py'
@'
import json
import os
from pathlib import Path
import sys
import bpy

metadata_path, config_path = sys.argv[sys.argv.index('--') + 1:]
assert bpy.context.scene is not None
assert hasattr(bpy.types, 'ANIM_OT_island_inbetween')
assert hasattr(bpy.types, 'CONSTRAINT_OT_island_childof_space_switch')
assert hasattr(bpy.types, 'VIEW3D_PT_island_space_switch')
assert hasattr(bpy.types, 'VIEW3D_PT_island_finger_picker')
assert hasattr(bpy.types, 'POSE_OT_island_finger_auto_bind')
assert hasattr(bpy.types, 'POSE_OT_island_finger_clear_bindings')
assert hasattr(bpy.types, 'ANIM_OT_island_layer_add')
assert hasattr(bpy.types, 'ANIM_OT_island_layer_merge_down')
assert hasattr(bpy.types, 'ANIM_OT_island_layer_bake_all')
assert hasattr(bpy.types, 'VIEW3D_PT_island_anim_layers')
assert hasattr(bpy.types, 'DOPESHEET_PT_island_anim_layers')
assert hasattr(bpy.types, 'GRAPH_PT_island_anim_layers')
assert bpy.context.scene.island_anim_layers.merge_mode == 'SMART'
assert bpy.context.preferences.edit.keyframe_new_handle_type == 'AUTO_CLAMPED'
assert bpy.context.scene.island_inbetween.frames == 1
assert bpy.context.scene.island_inbetween.scope == 'CONTEXT'
scope_values = {'CONTEXT': 0, 'SCENE': 1, 'EDITOR': 2}
for scope_property in (
    bpy.context.scene.island_inbetween.bl_rna.properties['scope'],
    bpy.ops.anim.island_inbetween.get_rna_type().properties['scope'],
):
    assert scope_property.default == 'CONTEXT'
    assert {item.identifier: item.value for item in scope_property.enum_items} == scope_values
assert bpy.context.scene.island_space_switch.mode == 'CURRENT'
assert bpy.context.scene.island_space_switch.auto_influence_compensate is True
assert bpy.context.window_manager.keyconfigs.active.name == 'Blender'
actual_config = os.path.normcase(os.path.realpath(bpy.utils.user_resource('CONFIG')))
assert actual_config == os.path.normcase(os.path.realpath(config_path)), actual_config
assert not (Path(config_path) / 'userpref.blend').exists()
if bpy.app.build_options.international:
    bpy.context.preferences.view.language = 'zh_HANS'
    bpy.context.preferences.view.use_translate_interface = True
    assert (
        bpy.app.translations.pgettext_iface('Selection to Cursor (World Location & Rotation)', 'Operator')
        == '选中项 -> 游标 (世界位置和旋转)'
    )
    assert (
        bpy.app.translations.pgettext_iface('Cursor to Selected (World Location & Rotation)', 'Operator')
        == '游标 -> 选中项 (世界位置和旋转)'
    )
graph_test_area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
graph_test_area.type = 'GRAPH_EDITOR'
assert graph_test_area.spaces.active.show_handles is True
assert graph_test_area.spaces.active.use_only_selected_keyframe_handles is True
graph_test_area.type = 'VIEW_3D'

def decode(value):
    return value.decode('utf-8', errors='replace') if isinstance(value, bytes) else str(value)

metadata = {
    'blender_version': bpy.app.version_string,
    'build_hash': decode(bpy.app.build_hash),
    'build_branch': decode(bpy.app.build_branch),
    'build_date': decode(bpy.app.build_date),
    'build_time': decode(bpy.app.build_time),
    'default_keymap': bpy.context.window_manager.keyconfigs.active.name,
}
Path(metadata_path).write_text(json.dumps(metadata, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print('ISLAND_42_RELEASE_SMOKE_OK', json.dumps(metadata))
'@ | Set-Content -LiteralPath $validationScript -Encoding UTF8

$environmentNames = @('BLENDER_USER_RESOURCES', 'BLENDER_USER_CONFIG', 'BLENDER_USER_SCRIPTS',
    'BLENDER_USER_DATAFILES', 'BLENDER_USER_EXTENSIONS', 'BLENDER_SYSTEM_RESOURCES',
    'BLENDER_SYSTEM_SCRIPTS', 'BLENDER_SYSTEM_DATAFILES', 'BLENDER_SYSTEM_PYTHON',
    'PYTHONPATH', 'PYTHONHOME', 'PYTHONDONTWRITEBYTECODE')
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    [Environment]::SetEnvironmentVariable($name, $null, 'Process')
}
try {
    [Environment]::SetEnvironmentVariable('PYTHONDONTWRITEBYTECODE', '1', 'Process')
    $executable = Join-Path $program 'blender-island.exe'
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    & $executable --background --factory-startup --python-exit-code 1 --python $validationScript -- $metadataPath $config 2>&1 |
        ForEach-Object { if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message } else { "$_" } } |
        Tee-Object -FilePath (Join-Path $StagingDirectory 'release-smoke.log')
    $smokeExit = $LASTEXITCODE
    $ErrorActionPreference = $prevEap
    if ($smokeExit -ne 0 -or !(Test-Path -LiteralPath $metadataPath)) {
        throw 'Packaged 4.2 Blender failed its background startup/default-preferences check.'
    }
    $compiled = Get-Content -LiteralPath $metadataPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($compiled.build_hash -ne $sourceCommit.Substring(0, 12) -or $compiled.build_branch -ne 'personal-4.2') {
        throw "Build does not match the release commit: $($compiled.build_hash) $($compiled.build_branch)"
    }
    $exeHash = (Get-FileHash -LiteralPath $executable -Algorithm SHA256).Hash.ToLowerInvariant()
    $versionInfo = [ordered]@{
        product = 'blender-island'
        release_version = $Version
        application_brand_version = 'v0.1'
        source_repository = 'https://github.com/w813117438/personal-blender-island'
        source_branch = 'personal-4.2'
        source_commit = $sourceCommit
        blender_version = $compiled.blender_version
        compiled_build_hash = $compiled.build_hash
        compiled_build_branch = $compiled.build_branch
        compiled_build_date = $compiled.build_date
        compiled_build_time = $compiled.build_time
        executable = 'blender-island.exe'
        executable_sha256 = $exeHash
        default_keymap = $compiled.default_keymap
        portable_config = 'portable/config'
        packaged_at_utc = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ')
    }
    $versionInfo | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath (Join-Path $program 'version.json') -Encoding UTF8
    @"
blender-island $Version (Blender $($compiled.blender_version))

完整解压后运行 blender-island.exe。
在 3D 视口、摄影表或曲线编辑器按 N，打开“动画工具 → 动画层”，详见 docs/ANIMATION-LAYERS.md。
在 3D 视口按 N，打开“手指选择”可自动识别或手动绑定手指骨骼。
在时间轴、摄影表或曲线编辑器顶栏可打开“中间帧”工具。
其他使用说明保存在 docs 目录下。
本包使用 Blender 默认操作方案，配置独立保存在 portable/config。
源码见 https://github.com/w813117438/personal-blender-island/tree/$Version
源码提交、程序构建标识及 SHA256 记录在 version.json。
许可证见 COPYING。
"@ | Set-Content -LiteralPath (Join-Path $program 'README.txt') -Encoding UTF8

    # Blender's embedded Python can write .pyc files despite PYTHONDONTWRITEBYTECODE.
    # Keep the startup check's local paths and caches out of the distribution.
    if (Test-Path -LiteralPath (Join-Path $config 'userpref.blend')) {
        throw 'Unexpected user preferences in portable release.'
    }
    Get-ChildItem -LiteralPath $runtimeDirectory -File -Recurse -Filter '*.pyc' |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::CreateFromDirectory($program, $package, [IO.Compression.CompressionLevel]::Optimal, $true)
    $archiveCheck = "import sys,zipfile; p=sys.argv[1]; z=zipfile.ZipFile(p); bad=z.testzip(); assert bad is None, bad; print('ZIP_CRC_OK', len(z.infolist()), 'entries'); z.close()"
    & $python -I -B -S -c $archiveCheck $package
    if ($LASTEXITCODE -ne 0) { throw 'Release ZIP integrity/CRC validation failed.' }
} finally {
    foreach ($name in $environmentNames) {
        [Environment]::SetEnvironmentVariable($name, $previousEnvironment[$name], 'Process')
    }
}

$packageHash = (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash.ToLowerInvariant()
"$packageHash  $([IO.Path]::GetFileName($package))" | Set-Content -LiteralPath "$package.sha256" -Encoding ascii
Write-Host "Release package: $package"
Write-Host "SHA256: $packageHash"
Write-Host "Source commit: $sourceCommit"
Write-Host "Staged program: $program"

param(
    [string]$CMake = 'D:/blender/.local-build/tools/cmake-3.31.8-windows-x86_64/bin/cmake.exe',
    [string]$InstallDirectory = 'D:/blender-island-4.2-v0.1',
    [string]$SteamKernelDirectory = 'E:/steam/steamapps/common/Blender/4.2/scripts/addons_core/cycles/lib'
)
$ErrorActionPreference = 'Stop'
$sourceRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$buildRoot = Join-Path $sourceRoot '.local-build/build-full'
$optixRoot = Join-Path $sourceRoot '.local-build/optix-dev'
if (!(Test-Path (Join-Path $optixRoot 'include/optix.h'))) {
    throw 'Install the official NVIDIA optix-dev v7.3.0 headers in .local-build/optix-dev first.'
}
& $CMake -S $sourceRoot -B $buildRoot -G 'Visual Studio 17 2022' -A x64 `
    -DWITH_GTESTS=OFF -DWITH_CYCLES_CUDA_BINARIES=OFF -DWITH_CYCLES_HIP_BINARIES=OFF `
    -DWITH_CYCLES_DEVICE_ONEAPI=ON -DWITH_CYCLES_DEVICE_OPTIX=ON -DWITH_CYCLES_DEVICE_HIPRT=OFF `
    "-DOPTIX_ROOT_DIR=$optixRoot"
if ($LASTEXITCODE) { throw 'CMake configuration failed.' }
& $CMake --build $buildRoot --config Release --parallel 4
if ($LASTEXITCODE) { throw 'Compilation failed.' }
& $CMake --install $buildRoot --config Release --prefix $InstallDirectory
if ($LASTEXITCODE) { throw 'Installation failed.' }
# Steam still uses its original launcher entry. The actual application process is branded.
Copy-Item -LiteralPath (Join-Path $InstallDirectory 'blender.exe') `
    -Destination (Join-Path $InstallDirectory 'blender-island.exe') -Force
Copy-Item -LiteralPath (Join-Path $InstallDirectory 'blender-launcher.exe') `
    -Destination (Join-Path $InstallDirectory 'blender.exe') -Force
if (Test-Path $SteamKernelDirectory) {
    $kernelDestination = Join-Path $InstallDirectory '4.2/scripts/addons_core/cycles/lib'
    New-Item -ItemType Directory -Path $kernelDestination -Force | Out-Null
    Get-ChildItem -LiteralPath $SteamKernelDirectory -File | Copy-Item -Destination $kernelDestination -Force
    $steamRoot = $SteamKernelDirectory
    for ($level = 0; $level -lt 5; $level++) { $steamRoot = Split-Path $steamRoot -Parent }
    $oneApiKernel = Join-Path $steamRoot 'cycles_kernel_oneapi_aot.dll'
    if (Test-Path $oneApiKernel) {
        Copy-Item -LiteralPath $oneApiKernel -Destination $InstallDirectory -Force
    }
}
Write-Output "Built $InstallDirectory/blender-island.exe. Run regression tests before deploying to Steam."

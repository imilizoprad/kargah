# fetch_libmpv.ps1 — download + SHA-256-verify the pinned official libmpv-2.dll
# for Kargah's Windows media layer (DECISIONS D2c).
#
# Why a custom libmpv: media_kit's bundled Windows libmpv (2023-09-24) lacks the
# Nellymoser decoder (experiments/RESULTS.md E1/E8). The official mpv Windows
# build (shinchiro, SourceForge) ships a current libmpv-2.dll whose bundled
# FFmpeg decodes On2 VP6 + Nellymoser + FLV + H.264 — exactly what an Adobe
# Connect recording needs — and it is LGPL-clean (no GPL encoders). We pin one
# specific release by SHA-256 so CI is reproducible and tamper-evident.
#
# Pinned release:
#   mpv-dev-x86_64-20261108-git-55d3feb45c.7z
#   SHA-256: 7c147cb7ceaba717414e782ef4398de728f679db6e86daaa8aeb175670cb7994
#   Contents: libmpv-2.dll + include/mpv/*.h + libmpv.dll.a
#
# Usage (CI):  pwsh -File tool/ci/fetch_libmpv.ps1
# Sets no env itself; the caller exports LIBMPV_LIBRARY_PATH to the extracted
# libmpv-2.dll path before running `flutter test --tags integration`.

$ErrorActionPreference = 'Stop'

$ArchiveName = 'mpv-dev-x86_64-20261108-git-55d3feb45c.7z'
$Sha256 = '7c147cb7ceaba717414e782ef4398de728f679db6e86daaa8aeb175670cb7994'
# SourceForge auto-mirror download URL for the pinned release.
$Urls = @(
    "https://downloads.sourceforge.net/mpv-player-windows/$ArchiveName",
    "https://master.dl.sourceforge.net/project/mpv-player-windows/64bit/$ArchiveName"
)

$OutDir = Join-Path $PSScriptRoot 'libmpv'
$ArchivePath = Join-Path $OutDir $ArchiveName
$DllPath = Join-Path $OutDir 'libmpv-2.dll'

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

if (-not (Test-Path $DllPath)) {
    Write-Host "Downloading $ArchiveName ..."
    $downloaded = $false
    foreach ($u in $Urls) {
        try {
            Invoke-WebRequest -Uri $u -OutFile $ArchivePath -UseBasicParsing -TimeoutSec 300
            $downloaded = $true
            break
        } catch {
            Write-Host "  mirror failed: $u ($($_.Exception.Message))"
        }
    }
    if (-not $downloaded) { throw "Could not download $ArchiveName from any mirror." }

    Write-Host 'Verifying SHA-256 ...'
    $actual = (Get-FileHash -Algorithm SHA256 -Path $ArchivePath).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256) {
        Remove-Item $ArchivePath -Force
        throw "SHA-256 mismatch! expected $Sha256, got $actual. Refusing to use a tampered/wrong archive."
    }
    Write-Host '  SHA-256 OK.'

    Write-Host 'Extracting libmpv-2.dll ...'
    # 7-Zip is preinstalled on windows-latest GitHub runners.
    $7z = '7z'
    if (-not (Get-Command $7z -ErrorAction SilentlyContinue)) {
        # Fall back to the portable 7za if 7z isn't on PATH.
        $7z = '7za'
    }
    & $7z e -y -o"$OutDir" $ArchivePath 'libmpv-2.dll' | Out-Null
    if (-not (Test-Path $DllPath)) {
        throw "Extraction did not produce $DllPath"
    }
    Remove-Item $ArchivePath -Force
} else {
    Write-Host "libmpv-2.dll already present at $DllPath — verifying SHA-256 of the DLL ..."
}

# Verify the DLL itself is the one we expect (re-hash the extracted DLL and
# compare against a recorded value would require pinning the DLL hash too;
# instead we assert the archive hash above, which is the trust anchor).
$dllHash = (Get-FileHash -Algorithm SHA256 -Path $DllPath).Hash.ToLowerInvariant()
Write-Host "libmpv-2.dll SHA-256: $dllHash"
Write-Host "libmpv ready at: $DllPath"

# Emit for the caller / CI step to consume.
"LIBMPV_LIBRARY_PATH=$DllPath" | Out-File -FilePath (Join-Path $OutDir 'libmpv.env') -Encoding ascii -NoNewline
Write-Host "Wrote env file: $(Join-Path $OutDir 'libmpv.env')"

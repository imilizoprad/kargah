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
# SourceForge's auto-mirror endpoint (downloads.sourceforge.net/...) load-
# balances across mirrors and has been observed serving a corrupt/partial file
# to some runners (CI saw a different SHA-256 than the canonical one). This
# script therefore tries MULTIPLE explicit mirrors, verifies the SHA-256 after
# EACH download, and only accepts a byte-exact match — retrying the next mirror
# on mismatch instead of failing. It also verifies the extracted DLL actually
# contains the VP6 + Nellymoser decoders as a final gate.
#
# Usage (CI):  pwsh -File tool/ci/fetch_libmpv.ps1
# Sets no env itself; the caller exports LIBMPV_LIBRARY_PATH to the extracted
# libmpv-2.dll path before running `flutter test --tags integration`.

$ErrorActionPreference = 'Stop'

$ArchiveName = 'mpv-dev-x86_64-20261108-git-55d3feb45c.7z'
$Sha256 = '7c147cb7ceaba717414e782ef4398de728f679db6e86daaa8aeb175670cb7994'
$ExpectedSize = 31733282
# Explicit, mirror-pinned SourceForge URLs (the file lives under /libmpv/).
# Tried in order; each is SHA-256 verified, so a corrupt serve from one mirror
# falls through to the next rather than failing the build.
$Urls = @(
    # Primary: GitHub Release asset on this repo (stable, GitHub-hosted, no
    # SourceForge anti-bot — runners were getting a 136KB HTML interstitial
    # from SourceForge's load-balanced mirrors). SHA-256 verified below regardless.
    "https://github.com/imilizoprad/kargah/releases/download/v0.1.0/$ArchiveName",
    # Fallbacks: SourceForge explicit mirrors.
    "https://unlimited.dl.sourceforge.net/project/mpv-player-windows/libmpv/$ArchiveName",
    "https://master.dl.sourceforge.net/project/mpv-player-windows/libmpv/$ArchiveName",
    "https://downloads.sourceforge.net/project/mpv-player-windows/libmpv/$ArchiveName",
    "https://downloads.sourceforge.net/mpv-player-windows/$ArchiveName"
)

$OutDir = Join-Path $PSScriptRoot 'libmpv'
$ArchivePath = Join-Path $OutDir $ArchiveName
$DllPath = Join-Path $OutDir 'libmpv-2.dll'

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

function Test-LibmpvDecoders([string]$path) {
    # Final gate: the DLL must actually contain the VP6 + Nellymoser decoders
    # (code-unique strings). Guards against a "valid hash but wrong build".
    if (-not (Test-Path $path)) { return $false }
    $bytes = [System.IO.File]::ReadAllBytes($path)
    $text = [System.Text.Encoding]::ASCII.GetString($bytes)
    return ($text.Contains('Nellymoser works only') -and
            $text.Contains('End of AC stream reached in vp6_parse_coeff'))
}

if (-not (Test-Path $DllPath)) {
    $downloaded = $false
    foreach ($u in $Urls) {
        Write-Host "Trying mirror: $u"
        try {
            # -UseBasicParsing + a generous timeout; SourceForge can be slow.
            Invoke-WebRequest -Uri $u -OutFile $ArchivePath -UseBasicParsing -TimeoutSec 600
        } catch {
            Write-Host "  download failed: $($_.Exception.Message)"
            continue
        }

        $size = (Get-Item $ArchivePath).Length
        if ($size -ne $ExpectedSize) {
            Write-Host "  size mismatch ($size != $ExpectedSize) — corrupt/partial serve, trying next mirror"
            Remove-Item $ArchivePath -Force -ErrorAction SilentlyContinue
            continue
        }

        Write-Host '  Verifying SHA-256 ...'
        $actual = (Get-FileHash -Algorithm SHA256 -Path $ArchivePath).Hash.ToLowerInvariant()
        if ($actual -ne $Sha256) {
            Write-Host "  SHA-256 mismatch (got $actual) — wrong/corrupt serve, trying next mirror"
            Remove-Item $ArchivePath -Force -ErrorAction SilentlyContinue
            continue
        }
        Write-Host '  SHA-256 OK.'
        $downloaded = $true
        break
    }
    if (-not $downloaded) {
        throw "Could not download a byte-exact $ArchiveName from any mirror. All attempts failed size/SHA-256 verification."
    }

    Write-Host 'Extracting libmpv-2.dll ...'
    # 7-Zip is preinstalled on windows-latest GitHub runners.
    $7z = '7z'
    if (-not (Get-Command $7z -ErrorAction SilentlyContinue)) {
        $7z = '7za'
    }
    & $7z e -y -o"$OutDir" $ArchivePath 'libmpv-2.dll' | Out-Null
    if (-not (Test-Path $DllPath)) {
        throw "Extraction did not produce $DllPath"
    }
    Remove-Item $ArchivePath -Force

    # Final gate: confirm the extracted DLL really has the codecs we need.
    if (-not (Test-LibmpvDecoders $DllPath)) {
        throw "Extracted libmpv-2.dll is missing the VP6/Nellymoser decoder markers — wrong build. Refusing to continue."
    }
    Write-Host '  Decoder markers (VP6 + Nellymoser) verified in libmpv-2.dll.'
} else {
    Write-Host "libmpv-2.dll already present at $DllPath — verifying decoder markers ..."
    if (-not (Test-LibmpvDecoders $DllPath)) {
        throw "Existing libmpv-2.dll is missing the VP6/Nellymoser decoder markers — wrong build. Delete tool/ci/libmpv/libmpv-2.dll and re-run."
    }
}

$dllHash = (Get-FileHash -Algorithm SHA256 -Path $DllPath).Hash.ToLowerInvariant()
Write-Host "libmpv-2.dll SHA-256: $dllHash"
Write-Host "libmpv ready at: $DllPath"

# Emit for the caller / CI step to consume.
"LIBMPV_LIBRARY_PATH=$DllPath" | Out-File -FilePath (Join-Path $OutDir 'libmpv.env') -Encoding ascii -NoNewline
Write-Host "Wrote env file: $(Join-Path $OutDir 'libmpv.env')"

# Copyright (C) 2026 Mohamed Yousef. Licensed under the GNU General Public License, version 2 or later. See the LICENSE file.
# Roadbird Audio Tools - sound recorder launcher (Windows PowerShell 5.1).
# 1. compiles Recorder.cs, which records the sound until the "stop" file appears,
# 2. converts the WAV files it wrote to MP3 with the encoder that is part of Windows,
# 3. writes a small result file that the NVDA add-on reads.
param([Parameter(Mandatory = $true)][string]$ConfigPath)

$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)

$cfg = @{}
foreach ($line in [System.IO.File]::ReadAllLines($ConfigPath, [System.Text.Encoding]::UTF8)) {
    $i = $line.IndexOf('=')
    if ($i -gt 0) {
        $key = $line.Substring(0, $i)
        if ($key -ne 'source' -and -not $key.StartsWith('out.')) { $cfg[$key] = $line.Substring($i + 1) }
    }
}
$resultPath = $cfg['resultFile']
$bitrate = [uint32]([int]$cfg['bitrate'] * 1000)
$results = New-Object System.Collections.ArrayList

function Add-Result([string]$text) { [void]$results.Add($text) }
function Save-Result { [System.IO.File]::WriteAllLines($resultPath, [string[]]$results.ToArray(), $utf8) }

# ---- 1. compile the recorder -------------------------------------------------------------
try {
    $source = [System.IO.File]::ReadAllText((Join-Path $PSScriptRoot 'Recorder.cs'), [System.Text.Encoding]::UTF8)
    Add-Type -TypeDefinition $source -Language CSharp
}
catch {
    Add-Result ('error=The recorder could not be prepared: ' + (($_ | Out-String).Trim() -replace '\s+', ' '))
    Save-Result
    exit 2
}

# ---- 2. record ---------------------------------------------------------------------------
try {
    $manifest = [RBRec.Recorder]::Run($ConfigPath)
}
catch {
    Add-Result ('error=' + (($_.Exception.Message) -replace '\s+', ' '))
    Save-Result
    exit 3
}
foreach ($w in [RBRec.Recorder]::Warnings) { Add-Result ('warn=' + $w) }
Add-Result ('seconds=' + [int][RBRec.Recorder]::Seconds)

# ---- 3. convert to MP3 -------------------------------------------------------------------
function Convert-WavToMp3([string]$wavPath, [string]$mp3Path, [string]$tempMp3) {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.StorageFolder, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.CreationCollisionOption, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Media.Transcoding.MediaTranscoder, Windows.Media.Transcoding, ContentType = WindowsRuntime]
    $null = [Windows.Media.Transcoding.PrepareTranscodeResult, Windows.Media.Transcoding, ContentType = WindowsRuntime]
    $null = [Windows.Media.MediaProperties.MediaEncodingProfile, Windows.Media.MediaProperties, ContentType = WindowsRuntime]
    $null = [Windows.Media.MediaProperties.AudioEncodingQuality, Windows.Media.MediaProperties, ContentType = WindowsRuntime]

    $methods = [System.WindowsRuntimeSystemExtensions].GetMethods()
    $asTaskOperation = ($methods | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
    $asTaskProgress = ($methods | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncActionWithProgress`1' })[0]

    function Wait-Operation($operation, [Type]$resultType) {
        $task = $asTaskOperation.MakeGenericMethod($resultType).Invoke($null, @($operation))
        $task.Wait(-1) | Out-Null
        return $task.Result
    }

    $directory = [System.IO.Path]::GetDirectoryName($tempMp3)
    $name = [System.IO.Path]::GetFileName($tempMp3)
    $sourceFile = Wait-Operation ([Windows.Storage.StorageFile]::GetFileFromPathAsync($wavPath)) ([Windows.Storage.StorageFile])
    $folder = Wait-Operation ([Windows.Storage.StorageFolder]::GetFolderFromPathAsync($directory)) ([Windows.Storage.StorageFolder])
    $destination = Wait-Operation ($folder.CreateFileAsync($name, [Windows.Storage.CreationCollisionOption]::ReplaceExisting)) ([Windows.Storage.StorageFile])

    $mp3Profile = [Windows.Media.MediaProperties.MediaEncodingProfile]::CreateMp3([Windows.Media.MediaProperties.AudioEncodingQuality]::High)
    $mp3Profile.Audio.Bitrate = $bitrate

    $transcoder = New-Object Windows.Media.Transcoding.MediaTranscoder
    $prepared = Wait-Operation ($transcoder.PrepareFileTranscodeAsync($sourceFile, $destination, $mp3Profile)) ([Windows.Media.Transcoding.PrepareTranscodeResult])
    if (-not $prepared.CanTranscode) { throw ('Windows cannot convert to MP3 (' + $prepared.FailureReason + ')') }
    $progress = $asTaskProgress.MakeGenericMethod([double]).Invoke($null, @($prepared.TranscodeAsync()))
    $progress.Wait(-1) | Out-Null
    if ($progress.IsFaulted) { throw $progress.Exception.GetBaseException().Message }
    if (-not (Test-Path -LiteralPath $tempMp3) -or (Get-Item -LiteralPath $tempMp3).Length -lt 1000) { throw 'The MP3 file is empty' }
}

try {
    $index = 0
    foreach ($item in $manifest) {
        $index++
        $parts = $item.Split('|')
        $wav = $parts[0]
        $mp3 = $parts[1]
        try {
            $targetDirectory = [System.IO.Path]::GetDirectoryName($mp3)
            if (-not (Test-Path -LiteralPath $targetDirectory)) { New-Item -ItemType Directory -Force -Path $targetDirectory | Out-Null }
            $tempMp3 = Join-Path $cfg['workDir'] ('converted' + $index + '.mp3')
            try {
                Convert-WavToMp3 $wav $mp3 $tempMp3
                Move-Item -LiteralPath $tempMp3 -Destination $mp3 -Force
                Remove-Item -LiteralPath $wav -Force -ErrorAction SilentlyContinue
                Add-Result ('file=' + $mp3)
            }
            catch {
                # Never lose a recording: keep it as a WAV file next to where the MP3 should have been.
                $wavFinal = [System.IO.Path]::ChangeExtension($mp3, '.wav')
                Move-Item -LiteralPath $wav -Destination $wavFinal -Force
                Add-Result ('warn=MP3 conversion failed (' + (($_.Exception.Message) -replace '\s+', ' ') + '), saved as WAV instead')
                Add-Result ('file=' + $wavFinal)
            }
        }
        catch {
            Add-Result ('error=Could not save ' + $mp3 + ': ' + (($_.Exception.Message) -replace '\s+', ' '))
        }
    }
}
catch {
    Add-Result ('error=' + ((($_ | Out-String).Trim()) -replace '\s+', ' '))
}
finally {
    Save-Result
}
exit 0

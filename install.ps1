# Installs Git Bash when it is missing, then downloads or updates the browser desk and starts it.
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    [Net.ServicePointManager]::SecurityProtocol = 'Tls12'

    function Find-Git {
        $found = Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($found) { return $found.Source }
        "$env:ProgramFiles\Git\cmd\git.exe", "$env:LOCALAPPDATA\Programs\Git\cmd\git.exe" |
            Where-Object { Test-Path $_ } | Select-Object -First 1
    }

    $git = Find-Git
    if (-not $git) {
        Write-Host 'Downloading Git Bash...'
        $release = Invoke-RestMethod -UseBasicParsing 'https://api.github.com/repos/git-for-windows/git/releases/latest'
        $asset = $release.assets | Where-Object { $_.name -match '^Git-[\d.]+-64-bit\.exe$' } | Select-Object -First 1
        if (-not $asset) { throw 'Could not find the Git Bash installer. Get it from https://git-scm.com/download/win and run this again.' }
        $setup = Join-Path $env:TEMP $asset.name
        Invoke-WebRequest -UseBasicParsing $asset.browser_download_url -OutFile $setup
        if ((Get-AuthenticodeSignature $setup).Status -ne 'Valid') { throw 'The Git Bash installer is not signed correctly, so it was not started.' }

        Write-Host 'Installing Git Bash. Press Yes if Windows asks.'
        $done = Start-Process $setup -ArgumentList '/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-' -Wait -PassThru
        Remove-Item $setup -ErrorAction SilentlyContinue
        $git = Find-Git
        if (-not $git) { throw "Git Bash was not installed (code $($done.ExitCode))." }
    }
    Write-Host "Git is ready: $git"

    $desk = Join-Path $env:USERPROFILE 'browser-desk'
    if (Test-Path "$desk\.git") {
        & $git -C $desk pull --ff-only
    } else {
        & $git clone https://github.com/Jhayramirez/browser-desk.git $desk
    }
    if ($LASTEXITCODE -ne 0) { throw "Could not download the browser desk to $desk." }

    Start-Process "$desk\run.bat"
    Write-Host 'The browser desk opened in its own window. Keep that window open.'
}

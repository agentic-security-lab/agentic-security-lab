$ErrorActionPreference = "Stop"

Write-Host "Starting Agentic Lab browser VM configuration..."

# Enable TLS 1.2

[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

# Install Chocolatey

Set-ExecutionPolicy Bypass -Scope Process -Force

if (-not (Get-Command choco.exe -ErrorAction SilentlyContinue)) {

    [System.Net.ServicePointManager]::SecurityProtocol =
        [System.Net.ServicePointManager]::SecurityProtocol -bor 3072

    Invoke-Expression ((New-Object System.Net.WebClient).DownloadString(
        'https://community.chocolatey.org/install.ps1'
    ))
}

# Refresh PATH

$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path", "User")

# Install browser and useful tools

Write-Host "Installing Google Chrome..."

$chromeInstaller = "$env:TEMP\ChromeSetup.exe"

Invoke-WebRequest `
    -Uri "https://dl.google.com/chrome/install/latest/chrome_installer.exe" `
    -OutFile $chromeInstaller

Start-Process `
    -FilePath $chromeInstaller `
    -ArgumentList "/silent", "/install" `
    -Wait

Remove-Item $chromeInstaller -Force

$chromePath = "C:\Program Files\Google\Chrome\Application\chrome.exe"

if (-not (Test-Path $chromePath)) {
    throw "Google Chrome installation failed. Chrome executable not found at $chromePath"
}

Write-Host "Google Chrome installed successfully."

# Install development and testing tools

Write-Host "Installing Git..."
choco install git -y --no-progress

Write-Host "Installing 7-Zip..."
choco install 7zip -y --no-progress

Write-Host "Installing Netcat..."
choco install netcat -y --no-progress

# Install Python

Write-Host "Installing Python..."
choco install python -y --no-progress

# Refresh PATH again because Python was just installed

$env:Path = [System.Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
            [System.Environment]::GetEnvironmentVariable("Path", "User")

# Verify Python installation

Write-Host "Checking Python installation..."

python --version

if ($LASTEXITCODE -ne 0) {
    throw "Python installation failed."
}

# Install FastMCP CLI

Write-Host "Installing FastMCP CLI..."

python -m pip install --upgrade pip
python -m pip install fastmcp

# Verify FastMCP installation

Write-Host "Checking FastMCP installation..."

fastmcp --version

if ($LASTEXITCODE -ne 0) {
    throw "FastMCP CLI installation failed."
}

Write-Host "FastMCP CLI installed successfully."

Write-Host "Browser VM configuration completed."
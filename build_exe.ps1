$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Python = "C:\Python314\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Python not found: $Python"
}

Set-Location -LiteralPath $Root

Get-Process -Name "ReceiptGenerator" -ErrorAction SilentlyContinue | Stop-Process -Force

& $Python -m pip install -r requirements.txt

$WeasyRuntime = "C:\Program Files\Tesseract-OCR"
if (Test-Path -LiteralPath $WeasyRuntime) {
    $env:PATH = "$WeasyRuntime;$env:PATH"
}

& $Python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --name ReceiptGenerator `
    --collect-all ttkbootstrap `
    --collect-all weasyprint `
    --add-data "sample_data;sample_data" `
    --add-data "sample_templates;sample_templates" `
    --add-data "examples;examples" `
    --add-data "README.md;." `
    --add-data "receipt_generator_instruction.html;." `
    --add-data "screenshots;screenshots" `
    receipt_generator_app.pyw

$DistDir = Join-Path $Root "dist\ReceiptGenerator"
Copy-Item -LiteralPath (Join-Path $Root "README.md") -Destination $DistDir -Force
Copy-Item -LiteralPath (Join-Path $Root "receipt_generator_instruction.html") -Destination $DistDir -Force
Copy-Item -LiteralPath (Join-Path $Root "sample_data") -Destination $DistDir -Recurse -Force
Copy-Item -LiteralPath (Join-Path $Root "sample_templates") -Destination $DistDir -Recurse -Force
Copy-Item -LiteralPath (Join-Path $Root "examples") -Destination $DistDir -Recurse -Force
Copy-Item -LiteralPath (Join-Path $Root "screenshots") -Destination $DistDir -Recurse -Force

Write-Host "Built: $Root\dist\ReceiptGenerator\ReceiptGenerator.exe"

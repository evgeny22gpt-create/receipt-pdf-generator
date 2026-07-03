# Publish To GitHub

This repository is ready to publish as a portfolio project.

## Repository

Create an empty public repository on GitHub:

```text
receipt-pdf-generator
```

Do not initialize it with README, .gitignore, or license because this local repository already has project files.

## Push

Replace `YOUR_USERNAME` with your GitHub username:

```powershell
cd D:\Codex0\receipt-pdf-generator-portfolio
git remote add origin https://github.com/YOUR_USERNAME/receipt-pdf-generator.git
git push -u origin main
```

## Release Asset

Upload this ZIP as the first GitHub Release asset:

```text
D:\Codex0\ReceiptGenerator-Windows.zip
```

Use tag:

```text
v1.0.0
```

The latest release link will be:

```text
https://github.com/YOUR_USERNAME/receipt-pdf-generator/releases/latest
```

The direct ZIP download link will be:

```text
https://github.com/YOUR_USERNAME/receipt-pdf-generator/releases/latest/download/ReceiptGenerator-Windows.zip
```

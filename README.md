# 🚀 LapSync - Ultimate Windows Laptop Cloner

LapSync is a powerful, dual-mode Python web application designed to automatically back up and restore your entire Windows digital environment utilizing native tools and high-speed incremental file copying. It serves as an essential tool for migrating user data, applications, settings, and developer toolchains between computers natively and efficiently.

---

## 🌟 Key Features

### 📦 Applications
- Uses `winget export` and a PowerShell `Get-ItemProperty` pipeline on the HKLM Registry Uninstall keys to catalog installed x86 and x64 software.
- Easily triggers `winget import` on the new machine to reinstall verified software packages instantly.

### 💾 AppData Synchronization
- Syncs exactly 100% of your `%APPDATA%` (Roaming) and `%LOCALAPPDATA%` (Local) directories.
- Highly optimized by `robocopy`, achieving lightning-fast incremental backups. Subsequent backups natively detect timestamps and sizes, skipping unmodified files to save massive amounts of time.

### ⚙️ Windows Settings & Registry
- Safely exports and imports your current user's Hive (`HKCU`) registry entries via `reg export`.
- Extracts locally saved Wi-Fi profiles (`netsh wlan export`) and automatically provisions them on the destination machine.

### 👨‍💻 Developer Tools 
A specialized pipeline configured for developer workflows, ensuring your CLI and environments migrate securely.
- **Python Pipelines:** Generates and restores global Python packages via `pip freeze` and `pip install -r`.
- **WSL Environments:** Identifies and cleanly packages active Windows Subsystem for Linux (WSL) distributions into `.tar` files.
- **Environment Variables:** Exports standard Path strings and System environment variables (`JAVA_HOME`, `Path`).
- **Hidden Dotfiles:** Backs up crucial user-root configurations like `.ssh`, `.aws`, `.m2`, and `.gitconfig`.

---

## 🛠️ Installation & Usage

1. **Prerequisites**
   - Windows 10/11 operating system.
   - Python 3.8+ installed.

2. **Installation**
   ```bash
   # Make sure dependencies are installed
   pip install -r requirements.txt

   # Start the local server
   python app.py
   ```

3. **Running Tasks**
   - Open your web browser and navigate point to `http://127.0.0.1:5000`.
   - **Export Mode (Current PC):** Select your target drive (e.g., `D:\LapSync_Backup`), choose your modules, and hit "Start". 
   - **Import Mode (New PC):** Point the tool to `D:\LapSync_Backup` on the second machine, choose the specific payloads you want to provision, and hit "Start". 

---

## 🧠 Technical Notes & Troubleshooting

### Incremental Backups & WSL Handling
Because generating huge Linux `.tar` images takes a very long time, LapSync dynamically checks if a `.tar` export already exists at the target drive. If it does, **it skips generating a new one** to save you time during regular backups. To force an update to your WSL image, simply delete the existing `.tar` from the `DeveloperTools` dump directory before starting.

### Credential Limitations
Windows Credentials (DPAPI), including Local Windows Hello PINs and deeply embedded passwords, are cryptographically tied to the hardware standard and SID (Security Identifier) of the current machine. These cannot be forcibly copied. Browser passwords should be migrated using Chrome/Edge cloud sync, and Windows credentials require manual extraction.

### Exclusions & Performance
To optimize copy performance, temporary files in `%LOCALAPPDATA%\Temp` and browser INetCaches are strictly excluded by `robocopy` parameters.

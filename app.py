import os
import subprocess
import threading
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)

# Global state to keep track of backup progress
backup_status = {
    "is_running": False,
    "logs": [],
    "progress": 0
}

def log(message):
    print(message)
    backup_status["logs"].append(message)

def run_command_stream(command, description):
    log(f"Starting: {description}")
    log(f"> {command}")
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, shell=True)
        for line in process.stdout:
            log(line.strip())
        process.wait()
        log(f"Finished: {description}")
    except Exception as e:
        log(f"Error during {description}: {str(e)}")

def perform_export_task(destination, options):
    backup_status["is_running"] = True
    backup_status["logs"] = []
    backup_status["progress"] = 0
    log(f"Starting Export to {destination}...")
    
    os.makedirs(destination, exist_ok=True)
    
    try:
        if options.get("apps"):
            log("=== Exporting Installed Applications ===")
            app_export_path = os.path.join(destination, "installed_apps.json")
            run_command_stream(f"winget export -o \"{app_export_path}\" --accept-source-agreements", "Winget Export")
            
            ps_cmd = 'Get-ItemProperty HKLM:\\Software\\Wow6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* | Select-Object DisplayName, DisplayVersion | Export-Csv -Path "' + os.path.join(destination, 'apps_32bit.csv') + '" -NoTypeInformation'
            run_command_stream(f'powershell -Command "{ps_cmd}"', "App List Export (32-bit)")
            
            ps_cmd2 = 'Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\* | Select-Object DisplayName, DisplayVersion | Export-Csv -Path "' + os.path.join(destination, 'apps_64bit.csv') + '" -NoTypeInformation'
            run_command_stream(f'powershell -Command "{ps_cmd2}"', "App List Export (64-bit)")
        backup_status["progress"] = 25
        
        if options.get("settings"):
            log("=== Exporting Windows Settings & Registry ===")
            settings_dir = os.path.join(destination, "Settings")
            os.makedirs(settings_dir, exist_ok=True)
            run_command_stream(f'reg export HKCU "{os.path.join(settings_dir, "Current_User_Registry.reg")}" /y', "Registry Export")
            
            wifi_dir = os.path.join(settings_dir, "WiFi")
            os.makedirs(wifi_dir, exist_ok=True)
            run_command_stream(f'netsh wlan export profile key=clear folder="{wifi_dir}"', "Wi-Fi Passwords Export")
        backup_status["progress"] = 50
        
        if options.get("appdata"):
            log("=== Backing up AppData ===")
            appdata_roaming = os.environ.get('APPDATA')
            appdata_local = os.environ.get('LOCALAPPDATA')
            
            dest_roaming = os.path.join(destination, "AppData", "Roaming")
            dest_local = os.path.join(destination, "AppData", "Local")
            
            exclude_dirs = f'"{appdata_local}\\Temp" "{appdata_local}\\Microsoft\\Windows\\INetCache"'
            
            log("Backing up Roaming AppData...")
            run_command_stream(f'robocopy "{appdata_roaming}" "{dest_roaming}" /E /COPY:DAT /R:0 /W:0 /XJ', "Robocopy Roaming Data")
            
            log("Backing up Local AppData...")
            run_command_stream(f'robocopy "{appdata_local}" "{dest_local}" /E /COPY:DAT /R:0 /W:0 /XJ /XD {exclude_dirs}', "Robocopy Local Data")
        backup_status["progress"] = 90
        
        if options.get("credentials"):
            log("=== Exporting Credentials ===")
            log("WARNING: Windows Credentials (DPAPI) are tied to hardware and the current user's security identifier (SID).")
            log("They cannot be simply copied as files. For browser passwords, we recommend using the browser's built-in sync module.")
            log("Alternatively, you can manually backup using the Credential Manager (control.exe /name Microsoft.CredentialManager).")

        if options.get("devtools"):
            log("=== Exporting Developer Tools ===")
            dev_dir = os.path.join(destination, "DeveloperTools")
            os.makedirs(dev_dir, exist_ok=True)
            
            log("Exporting global pip requirements...")
            run_command_stream(f'pip freeze > "{os.path.join(dev_dir, "pip_requirements.txt")}"', "Pip Export")
            
            log("Exporting WSL distributions (this may take a long time)...")
            try:
                proc = subprocess.run("wsl.exe -l -q", capture_output=True, text=True, encoding="utf-16le", shell=True)
                distros = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
                for distro in distros:
                    if distro and not distro.startswith("Windows Subsystem"):
                        log(f"Exporting WSL Distro: {distro}")
                        tar_path = os.path.join(dev_dir, f"WSL_{distro}.tar")
                        if os.path.exists(tar_path):
                            log(f"Skipped WSL Export ({distro}) - backup already exists. Delete it to force re-export.")
                        else:
                            run_command_stream(f'wsl.exe --export {distro} "{tar_path}"', f"WSL Export ({distro})")
            except Exception as e:
                log(f"Failed to export WSL: {e}")
            
            log("Exporting Path and Environment Variables...")
            run_command_stream(f'reg export "HKCU\\Environment" "{os.path.join(dev_dir, "User_Environment.reg")}" /y', "Environment Vars")
            
            log("Backing up developer dotfiles (e.g., .ssh, .aws)...")
            user_profile = os.environ.get('USERPROFILE')
            dotfiles_dir = os.path.join(dev_dir, "Dotfiles")
            os.makedirs(dotfiles_dir, exist_ok=True)
            try:
                for item in os.listdir(user_profile):
                    if item.startswith('.') and item != '.appdata':
                        src_item = os.path.join(user_profile, item)
                        if os.path.isdir(src_item):
                            run_command_stream(f'robocopy "{src_item}" "{os.path.join(dotfiles_dir, item)}" /E /COPY:DAT /R:0 /W:0 /XJ', f"Dotfile Backup ({item})")
                        else:
                            run_command_stream(f'robocopy "{user_profile}" "{dotfiles_dir}" "{item}" /COPY:DAT /R:0 /W:0 /XJ', f"Dotfile Backup ({item})")
            except Exception as e:
                log(f"Error copying dotfiles: {e}")
        
        backup_status["progress"] = 100
        log("=== EXPORT COMPLETE ===")
    
    except Exception as e:
        log(f"Export failed: {str(e)}")
        
    finally:
        backup_status["is_running"] = False

def perform_import_task(source_dir, options):
    backup_status["is_running"] = True
    backup_status["logs"] = []
    backup_status["progress"] = 0
    log(f"Starting Import from {source_dir}...")
    
    if not os.path.exists(source_dir):
        log(f"ERROR: The source directory '{source_dir}' does not exist.")
        backup_status["is_running"] = False
        return
        
    try:
        if options.get("apps"):
            log("=== Importing Applications ===")
            app_export_path = os.path.join(source_dir, "installed_apps.json")
            if os.path.exists(app_export_path):
                run_command_stream(f"winget import -i \"{app_export_path}\" --accept-package-agreements --accept-source-agreements", "Winget Import")
            else:
                log(f"Warning: {app_export_path} not found.")
        backup_status["progress"] = 25
        
        if options.get("settings"):
            log("=== Restoring Windows Settings & Registry ===")
            reg_file = os.path.join(source_dir, "Settings", "Current_User_Registry.reg")
            if os.path.exists(reg_file):
                log("Importing HKCU Registry...")
                run_command_stream(f'regedit.exe /s "{reg_file}"', "Registry Import")
                
            wifi_dir = os.path.join(source_dir, "Settings", "WiFi")
            if os.path.exists(wifi_dir):
                log("Importing Wi-Fi Profiles...")
                # Iterate through exported wifi xml profiles
                for file in os.listdir(wifi_dir):
                    if file.endswith(".xml"):
                        xml_path = os.path.join(wifi_dir, file)
                        run_command_stream(f'netsh wlan add profile filename="{xml_path}" user=current', f"Wi-Fi Import: {file}")
        backup_status["progress"] = 50
        
        if options.get("appdata"):
            log("=== Restoring AppData ===")
            appdata_roaming = os.environ.get('APPDATA')
            appdata_local = os.environ.get('LOCALAPPDATA')
            
            src_roaming = os.path.join(source_dir, "AppData", "Roaming")
            src_local = os.path.join(source_dir, "AppData", "Local")
            
            log("Restoring Roaming AppData...")
            if os.path.exists(src_roaming):
                run_command_stream(f'robocopy "{src_roaming}" "{appdata_roaming}" /E /COPY:DAT /R:0 /W:0 /XJ', "Robocopy Restore Roaming Data")
            
            log("Restoring Local AppData...")
            if os.path.exists(src_local):
                run_command_stream(f'robocopy "{src_local}" "{appdata_local}" /E /COPY:DAT /R:0 /W:0 /XJ /XD "{src_local}\\Temp" "{src_local}\\Microsoft\\Windows\\INetCache"', "Robocopy Restore Local Data")

        if options.get("devtools"):
            log("=== Importing Developer Tools ===")
            dev_dir = os.path.join(source_dir, "DeveloperTools")
            if os.path.exists(dev_dir):
                req_file = os.path.join(dev_dir, "pip_requirements.txt")
                if os.path.exists(req_file):
                    log("Restoring pip packages...")
                    run_command_stream(f'pip install -r "{req_file}"', "Pip Import")
                
                env_file = os.path.join(dev_dir, "User_Environment.reg")
                if os.path.exists(env_file):
                    log("Restoring User Environment Variables...")
                    run_command_stream(f'regedit.exe /s "{env_file}"', "Environment Vars Import")
                
                dotfiles_dir = os.path.join(dev_dir, "Dotfiles")
                if os.path.exists(dotfiles_dir):
                    log("Restoring developer dotfiles...")
                    user_profile = os.environ.get('USERPROFILE')
                    run_command_stream(f'robocopy "{dotfiles_dir}" "{user_profile}" /E /COPY:DAT /R:0 /W:0 /XJ', "Dotfiles Restore")
                
                log("Restoring WSL Distributions...")
                wsl_import_dir = os.path.join(os.environ.get('LOCALAPPDATA'), "LapSync_WSL")
                os.makedirs(wsl_import_dir, exist_ok=True)
                for file in os.listdir(dev_dir):
                    if file.startswith("WSL_") and file.endswith(".tar"):
                        distro_name = file[4:-4]
                        tar_path = os.path.join(dev_dir, file)
                        import_path = os.path.join(wsl_import_dir, distro_name)
                        os.makedirs(import_path, exist_ok=True)
                        log(f"Importing WSL Distro: {distro_name}")
                        run_command_stream(f'wsl.exe --import {distro_name} "{import_path}" "{tar_path}"', f"WSL Import ({distro_name})")
            else:
                log("Developer Tools backup not found, skipping.")

        backup_status["progress"] = 100
        
        log("=== IMPORT COMPLETE ===")
        log("IMPORTANT: You must RESTART YOUR COMPUTER for Registry and AppData hooks to take full effect!")
    
    except Exception as e:
        log(f"Import failed: {str(e)}")
        
    finally:
        backup_status["is_running"] = False

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/api/status', methods=['GET'])
def get_status():
    return jsonify(backup_status)

@app.route('/api/start', methods=['POST'])
def start_backup_route():
    data = request.json
    destination = data.get('destination', 'C:\\LapSync_Backup')
    options = data.get('options', {})
    
    if backup_status["is_running"]:
        return jsonify({"error": "A task is already running."}), 400
        
    thread = threading.Thread(target=perform_export_task, args=(destination, options))
    thread.daemon = True
    thread.start()
    
    return jsonify({"message": "Export started successfully."})

@app.route('/api/import', methods=['POST'])
def start_import_route():
    data = request.json
    source_dir = data.get('destination', 'C:\\LapSync_Backup')
    options = data.get('options', {})
    
    if backup_status["is_running"]:
        return jsonify({"error": "A task is already running."}), 400
        
    thread = threading.Thread(target=perform_import_task, args=(source_dir, options))
    thread.daemon = True
    thread.start()
    
    return jsonify({"message": "Import started successfully."})

if __name__ == '__main__':
    app.run(debug=True, port=5000)

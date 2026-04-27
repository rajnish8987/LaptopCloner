import os
import subprocess
import threading
import json
import re
import tarfile
import shutil
import psutil
import zipfile
import time
from flask import Flask, render_template, request, jsonify

app = Flask(__name__)

# Global state for process control
task_control = {
    "is_paused": False,
    "is_stopped": False,
    "current_proc": None 
}

# Global state to keep track of backup progress
backup_status = {
    "is_running": False,
    "logs": [],
    "progress": 0,
    "summary": {
        "new_files": 0,
        "modified_files": 0,
        "skipped_files": 0,
        "mapped_apps": 0,
        "failed_apps": 0,
        "original_size_mb": 0,
        "compressed_size_mb": 0
    }
}

# Default timeout for commands (seconds)
DEFAULT_CMD_TIMEOUT = 300       # 5 minutes for general commands
WINGET_INSTALL_TIMEOUT = 600    # 10 minutes per app install
WINGET_IMPORT_TIMEOUT = 1800    # 30 minutes for full winget import

def log(message):
    print(message)
    backup_status["logs"].append(message)

def check_stopped():
    """Helper to check if user requested a stop."""
    return task_control["is_stopped"]

def wait_if_paused():
    """Block while paused, return True if stopped during pause."""
    while task_control["is_paused"] and not task_control["is_stopped"]:
        time.sleep(0.5)
    return task_control["is_stopped"]

def run_command_stream(command, description, filter_keywords=None, capture_all=False, timeout=None):
    """Run a shell command, streaming output. Returns output lines or None.
    Has a configurable timeout to prevent infinite hangs."""
    if timeout is None:
        timeout = DEFAULT_CMD_TIMEOUT
    
    log(f"Starting: {description}")
    log(f"> {command}")
    output_lines = []
    try:
        if check_stopped(): return None
        
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, shell=True)
        task_control["current_proc"] = psutil.Process(process.pid)
        
        start_time = time.time()
        last_output_time = time.time()
        
        # Use a thread to read stdout so we can enforce timeouts
        import queue
        line_queue = queue.Queue()
        
        def reader_thread(proc, q):
            try:
                for line in proc.stdout:
                    q.put(line)
                q.put(None)  # Sentinel for EOF
            except:
                q.put(None)
        
        reader = threading.Thread(target=reader_thread, args=(process, line_queue), daemon=True)
        reader.start()
        
        while True:
            # Check for stop
            if check_stopped():
                try:
                    parent = psutil.Process(process.pid)
                    for child in parent.children(recursive=True):
                        child.terminate()
                    parent.terminate()
                except:
                    pass
                log("TERMINATED BY USER.")
                break
            
            # Check for pause
            if wait_if_paused():
                try:
                    parent = psutil.Process(process.pid)
                    for child in parent.children(recursive=True):
                        child.terminate()
                    parent.terminate()
                except:
                    pass
                log("TERMINATED BY USER (during pause).")
                break
            
            # Check timeout
            elapsed = time.time() - start_time
            idle_time = time.time() - last_output_time
            if elapsed > timeout:
                log(f"TIMEOUT: {description} exceeded {timeout}s. Killing process.")
                try:
                    parent = psutil.Process(process.pid)
                    for child in parent.children(recursive=True):
                        child.kill()
                    parent.kill()
                except:
                    pass
                break
            
            # Also timeout if no output for a long time (stall detection)
            stall_timeout = min(timeout, 120)  # 2 minutes of silence = stalled
            if idle_time > stall_timeout and elapsed > 30:
                log(f"STALL DETECTED: No output for {int(idle_time)}s during '{description}'. Killing process.")
                try:
                    parent = psutil.Process(process.pid)
                    for child in parent.children(recursive=True):
                        child.kill()
                    parent.kill()
                except:
                    pass
                break
            
            # Try to read a line (non-blocking)
            try:
                line = line_queue.get(timeout=0.5)
                if line is None:
                    # EOF - process finished
                    break
                
                last_output_time = time.time()
                raw_line = line.strip()
                if not raw_line:
                    continue
                
                output_lines.append(raw_line)
                
                # Filter output if filter_keywords are provided
                is_noise = False
                if filter_keywords:
                    for keyword in filter_keywords:
                        if keyword.lower() in raw_line.lower():
                            is_noise = True
                            break
                
                if not is_noise:
                    log(raw_line)
            except queue.Empty:
                # No output yet, loop back to check timeouts/stop
                continue
                
        process.wait(timeout=10)
        task_control["current_proc"] = None
        log(f"Finished: {description}")
        return output_lines if capture_all else None
    except Exception as e:
        log(f"Error during {description}: {str(e)}")
        task_control["current_proc"] = None
        return None

def fast_zip_folder(source_dir, output_file):
    log(f"Starting High-Speed ZIP Compression...")
    try:
        with zipfile.ZipFile(output_file, 'w', zipfile.ZIP_DEFLATED) as zipf:
            files_to_zip = []
            for root, dirs, files in os.walk(source_dir):
                for file in files:
                    files_to_zip.append(os.path.join(root, file))
            
            total = len(files_to_zip)
            for idx, file_path in enumerate(files_to_zip):
                # Process Control
                if check_stopped():
                    log("ZIP ABORTED BY USER.")
                    return False
                while task_control["is_paused"]:
                    time.sleep(0.5)
                
                zipf.write(file_path, os.path.relpath(file_path, source_dir))
                if idx % 100 == 0:
                    log(f"Zipping {idx}/{total} files...")
        return True
    except Exception as e:
        log(f"ZIP Error: {e}")
        return False

def fast_unzip_file(source_file, target_dir):
    """Decompress a ZIP backup with progress reporting and stop/pause support."""
    log(f"Decompressing ZIP backup: {source_file}...")
    try:
        with zipfile.ZipFile(source_file, 'r') as zipf:
            members = zipf.namelist()
            total = len(members)
            log(f"Extracting {total} files...")
            
            for idx, member in enumerate(members):
                # Process control
                if check_stopped():
                    log("EXTRACTION ABORTED BY USER.")
                    return False
                if wait_if_paused():
                    log("EXTRACTION ABORTED BY USER (during pause).")
                    return False
                
                zipf.extract(member, target_dir)
                if idx % 200 == 0:
                    log(f"Extracting {idx}/{total} files...")
            
            log(f"Extraction complete: {total} files extracted.")
        return True
    except Exception as e:
        log(f"Decompression failed: {e}")
        return False

def parse_robocopy_summary(output_lines):
    # Robocopy summary table parser
    stats = {"new": 0, "modified": 0, "skipped": 0}
    for line in output_lines:
        # Match Files: row:   Files :      1000        50       950 ...
        match = re.search(r'Files\s*:\s*(\d+)\s+(\d+)\s+(\d+)', line, re.IGNORECASE)
        if match:
            stats["new"] += int(match.group(2))
            stats["skipped"] += int(match.group(3))
            # Stats for modified are usually in the same line or inferred
    return stats

def deep_search_winget_app(app_name):
    log(f"Attempting Deep Search: {app_name}...")
    try:
        # Clean up the app name for search
        search_query = app_name.replace(" - en-us", "").replace("- x86", "").replace("- x64", "").strip()
        search_proc = subprocess.run(f'winget search "{search_query}" --limit 5 --source winget', capture_output=True, text=True, shell=True, timeout=30)
        
        # If not found in winget repo, try msstore
        if "No package found" in search_proc.stdout:
            search_proc = subprocess.run(f'winget search "{search_query}" --limit 5 --source msstore', capture_output=True, text=True, shell=True, timeout=30)

        lines = search_proc.stdout.splitlines()
        if not lines: return None
        
        # 1. Find column headers to get offsets (Name, Id, Version, Source)
        header_line = ""
        for line in lines:
            if "Name" in line and "Id" in line:
                header_line = line
                break
        
        if not header_line: return None
        
        id_idx = header_line.find("Id")
        version_idx = header_line.find("Version")
        source_idx = header_line.find("Source")
        
        if id_idx == -1 or version_idx == -1: return None
        
        # 2. Extract matches from search result rows
        for line in lines:
            # Skip noise (headers, empty lines, help tips starting with --)
            if not line.strip() or line == header_line or line.startswith("-") or "No package found" in line:
                continue
            
            # Use character offsets for higher precision
            # Some entries might be shorter than the header line
            if len(line) < id_idx: continue
            
            # Extract Id and Source columns
            found_id = line[id_idx:version_idx].strip()
            found_source = line[source_idx:].strip() if source_idx > 0 and len(line) > source_idx else "winget"
            
            # STRICT VALIDATION:
            # - ID must not have spaces
            # - Must not look like a help tip (like --verbose)
            if " " not in found_id and found_id and not found_id.startswith("-"):
                log(f"VALID MATCH: {app_name} -> {found_id} (Source: {found_source})")
                return found_id
    except subprocess.TimeoutExpired:
        log(f"Deep Search timed out for {app_name}")
    except Exception as e:
        log(f"Deep Search Error for {app_name}: {e}")
    return None

def compress_folder(source_dir, output_file):
    log(f"Starting High-Ratio Compression (LZMA2)... this may take a while.")
    try:
        with tarfile.open(output_file, "w:xz") as tar:
            total_files = sum([len(files) for r, d, files in os.walk(source_dir)])
            count = 0
            for root, dirs, files in os.walk(source_dir):
                for file in files:
                    full_path = os.path.join(root, file)
                    rel_path = os.path.relpath(full_path, source_dir)
                    tar.add(full_path, arcname=rel_path)
                    count += 1
                    if count % 100 == 0:
                        log(f"Compressed {count}/{total_files} files...")
        return True
    except Exception as e:
        log(f"Compression failed: {e}")
        return False

def decompress_file(source_file, target_dir):
    log(f"Decompressing backup: {source_file}...")
    try:
        with tarfile.open(source_file, "r:xz") as tar:
            tar.extractall(path=target_dir)
        return True
    except Exception as e:
        log(f"Decompression failed: {e}")
        return False

def get_dir_size_mb(path):
    total = 0
    for root, dirs, files in os.walk(path):
        for f in files:
            fp = os.path.join(root, f)
            total += os.path.getsize(fp)
    return round(total / (1024 * 1024), 2)

def install_apps_from_json(app_export_path):
    """Install apps one-by-one from a winget export JSON, with per-app timeouts.
    This replaces the monolithic 'winget import' which hangs indefinitely."""
    
    if not os.path.exists(app_export_path):
        log(f"Warning: {app_export_path} not found.")
        return
    
    try:
        with open(app_export_path, 'r') as f:
            data = json.load(f)
    except Exception as e:
        log(f"Error reading {app_export_path}: {e}")
        return
    
    packages = []
    for source in data.get('Sources', []):
        for pkg in source.get('Packages', []):
            pkg_id = pkg.get('PackageIdentifier', '')
            if pkg_id:
                packages.append(pkg_id)
    
    total = len(packages)
    if total == 0:
        log("No packages found in the export file.")
        return
    
    log(f"Found {total} apps to install. Installing one-by-one with timeout protection...")
    
    installed = 0
    skipped = 0
    failed = 0
    
    for idx, pkg_id in enumerate(packages):
        if check_stopped():
            log("APP INSTALLATION STOPPED BY USER.")
            break
        if wait_if_paused():
            log("APP INSTALLATION STOPPED BY USER (during pause).")
            break
        
        log(f"[{idx+1}/{total}] Installing: {pkg_id}...")
        
        cmd = f'winget install --id "{pkg_id}" --accept-source-agreements --accept-package-agreements --silent --no-upgrade'
        result = run_command_stream(cmd, f"Install {pkg_id}", timeout=WINGET_INSTALL_TIMEOUT)
        
        # Check last few log lines for success/failure indicators  
        recent_logs = backup_status["logs"][-5:] if backup_status["logs"] else []
        recent_text = " ".join(recent_logs).lower()
        
        if "successfully installed" in recent_text:
            installed += 1
        elif "already installed" in recent_text or "no applicable update" in recent_text:
            skipped += 1
            log(f"  [SKIP] {pkg_id} - already installed")
        elif "timeout" in recent_text or "stall" in recent_text or "terminated" in recent_text:
            failed += 1
            log(f"  [TIMEOUT] {pkg_id} - skipping (took too long)")
        elif "no package found" in recent_text:
            failed += 1
            log(f"  [NOT FOUND] {pkg_id} - not available in any source")
        else:
            # Assume success if no obvious error
            installed += 1
    
    log(f"App Installation Summary: {installed} installed, {skipped} already present, {failed} failed/timed out")
    backup_status["summary"]["mapped_apps"] = installed + skipped
    backup_status["summary"]["failed_apps"] = failed


def perform_export_task(destination, options):
    backup_status["is_running"] = True
    backup_status["logs"] = []
    backup_status["progress"] = 0
    backup_status["summary"] = {"new_files": 0, "modified_files": 0, "skipped_files": 0, "mapped_apps": 0, "failed_apps": 0, "original_size_mb": 0, "compressed_size_mb": 0}
    
    task_control["is_paused"] = False
    task_control["is_stopped"] = False
    
    log(f"Starting Export to {destination}...")
    os.makedirs(destination, exist_ok=True)
    
    try:
        if check_stopped(): return
        
        # 1. Applications Export
        if options.get("apps"):
            log("=== Exporting Installed Applications ===")
            
            # Ensure multiple sources are available
            log("Ensuring multiple winget sources (winget, msstore)...")
            subprocess.run("winget source add --name msstore --type Microsoft.Store https://storeedgefd.dsx.mp.microsoft.com/v9.0", capture_output=True, shell=True, timeout=30)
            run_command_stream("winget source update", "Winget Source Update", timeout=60)
            
            app_export_path = os.path.join(destination, "installed_apps.json")
            noise_filters = ["HEIF Image Extension", "HEVC Video Extension", "VP9 Video Extension", "Web Media Extension", "WebP Image Extension", "MPEG-2 Video Extension", "Microsoft.Net Native", "Microsoft Visual C++", "Ink.Handwriting", "DirectX", "Microsoft Engagement Framework", "Microsoft Advertising SDK", "WindowsAppRuntime", "Microsoft.Office.ActionsServer", "Store Experience Host", "Start Experiences App", "Intel(R) Graphics", "Dolby Access", "Dolby Settings", "Realtek", "NVIDIA"]
            
            # Capture output to find missing apps
            export_output = run_command_stream(f"winget export -o \"{app_export_path}\" --accept-source-agreements", "Winget Export", filter_keywords=noise_filters, capture_all=True, timeout=120)
            
            if check_stopped(): return
            
            # Post-processing: Deep Search for failed mappings
            missing_app_names = []
            if export_output:
                for line in export_output:
                    if "not available from any source" in line:
                        name = line.split("source:")[1].strip()
                        if not any(noise.lower() in name.lower() for noise in noise_filters):
                            missing_app_names.append(name)
            
            if missing_app_names:
                log(f"Attempting AUTO-HANDLING for {len(missing_app_names)} missing apps...")
                manually_mapped_ids = set() # Use a set to prevent duplicates
                for name in missing_app_names:
                    if check_stopped(): return
                    id = deep_search_winget_app(name)
                    if id:
                        manually_mapped_ids.add(id)
                
                if manually_mapped_ids and os.path.exists(app_export_path):
                    with open(app_export_path, 'r') as f:
                        data = json.load(f)
                    
                    # Ensure JSON structure exists
                    if 'Sources' not in data: data['Sources'] = [{'Packages': []}]
                    if not data['Sources']: data['Sources'] = [{'Packages': []}]
                    if 'Packages' not in data['Sources'][0]: data['Sources'][0]['Packages'] = []
                    
                    # Add new unique apps to the JSON
                    existing_ids = {pkg.get('PackageIdentifier') for pkg in data['Sources'][0]['Packages']}
                    for mid in manually_mapped_ids:
                        if mid not in existing_ids:
                            data['Sources'][0]['Packages'].append({'PackageIdentifier': mid})
                            log(f"Successfully added {mid} to export bundle.")
                            existing_ids.add(mid) # Update to avoid adding the same ID again if multiple search hits mapped to same ID
                    
                    with open(app_export_path, 'w') as f:
                        json.dump(data, f, indent=2)
            
            # Update app counts
            if os.path.exists(app_export_path):
                with open(app_export_path, 'r') as f:
                    data = json.load(f)
                    backup_status["summary"]["mapped_apps"] = len(data.get('Sources', [{}])[0].get('Packages', []))
            backup_status["summary"]["failed_apps"] = len(missing_app_names) - len(manually_mapped_ids) if 'manually_mapped_ids' in locals() else len(missing_app_names)
            
            ps_cmd = 'Get-ItemProperty HKLM:\\\\Software\\\\Wow6432Node\\\\Microsoft\\\\Windows\\\\CurrentVersion\\\\Uninstall\\\\* | Select-Object DisplayName, DisplayVersion | Export-Csv -Path "' + os.path.join(destination, 'apps_32bit.csv') + '" -NoTypeInformation'
            run_command_stream(f'powershell -Command "{ps_cmd}"', "App List Export (32-bit)", timeout=30)
            
            ps_cmd2 = 'Get-ItemProperty HKLM:\\\\Software\\\\Microsoft\\\\Windows\\\\CurrentVersion\\\\Uninstall\\\\* | Select-Object DisplayName, DisplayVersion | Export-Csv -Path "' + os.path.join(destination, 'apps_64bit.csv') + '" -NoTypeInformation'
            run_command_stream(f'powershell -Command "{ps_cmd2}"', "App List Export (64-bit)", timeout=30)
        backup_status["progress"] = 25
        
        if check_stopped(): return
        
        if options.get("settings"):
            log("=== Exporting Windows Settings & Registry ===")
            settings_dir = os.path.join(destination, "Settings")
            os.makedirs(settings_dir, exist_ok=True)
            run_command_stream(f'reg export HKCU "{os.path.join(settings_dir, "Current_User_Registry.reg")}" /y', "Registry Export", timeout=120)
            
            wifi_dir = os.path.join(settings_dir, "WiFi")
            os.makedirs(wifi_dir, exist_ok=True)
            run_command_stream(f'netsh wlan export profile key=clear folder="{wifi_dir}"', "Wi-Fi Passwords Export", timeout=30)
        backup_status["progress"] = 50
        
        if check_stopped(): return
        
        if options.get("appdata"):
            log("=== Backing up AppData (Aggressive Filter Enabled) ===")
            appdata_roaming = os.environ.get('APPDATA')
            appdata_local = os.environ.get('LOCALAPPDATA')
            dest_roaming = os.path.join(destination, "AppData", "Roaming")
            dest_local = os.path.join(destination, "AppData", "Local")
            
            # Aggressive list of cache and temp dirs to exclude
            exclude_dirs = [
                f'"{appdata_local}\\Temp"', f'"{appdata_local}\\Microsoft\\Windows\\INetCache"',
                "Cache", "CachedData", '"Code Cache"', "GPUCache", "Storage", "Logs", '"Service Worker"',
                "WidevineCdm", '"Safe Browsing"', "BrowserMetrics", "CrowdReports"
            ]
            xd_string = " ".join(exclude_dirs)
            
            log("Backing up Roaming AppData...")
            out1 = run_command_stream(f'robocopy "{appdata_roaming}" "{dest_roaming}" /E /COPY:DAT /R:0 /W:0 /XJ /XD {xd_string}', "Robocopy Roaming Data", capture_all=True, timeout=600)
            
            if check_stopped(): return
            
            log("Backing up Local AppData...")
            out2 = run_command_stream(f'robocopy "{appdata_local}" "{dest_local}" /E /COPY:DAT /R:0 /W:0 /XJ /XD {xd_string}', "Robocopy Local Data", capture_all=True, timeout=600)
            
            for out in [out1, out2]:
                if out:
                    rs = parse_robocopy_summary(out)
                    backup_status["summary"]["new_files"] += rs["new"]
                    backup_status["summary"]["skipped_files"] += rs["skipped"]
        backup_status["progress"] = 80
        
        if check_stopped(): return
        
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
            run_command_stream(f'pip freeze > "{os.path.join(dev_dir, "pip_requirements.txt")}"', "Pip Export", timeout=30)
            
            if check_stopped(): return
            
            log("Exporting WSL distributions (this may take a long time)...")
            try:
                proc = subprocess.run("wsl.exe -l -q", capture_output=True, text=True, encoding="utf-16le", shell=True, timeout=15)
                distros = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
                for distro in distros:
                    if check_stopped(): return
                    if distro and not distro.startswith("Windows Subsystem"):
                        log(f"Exporting WSL Distro: {distro}")
                        tar_path = os.path.join(dev_dir, f"WSL_{distro}.tar")
                        if os.path.exists(tar_path):
                            log(f"Skipped WSL Export ({distro}) - backup already exists. Delete it to force re-export.")
                        else:
                            run_command_stream(f'wsl.exe --export {distro} "{tar_path}"', f"WSL Export ({distro})", timeout=1800)
            except subprocess.TimeoutExpired:
                log("WSL listing timed out - skipping WSL export.")
            except Exception as e:
                log(f"Failed to export WSL: {e}")
            
            if check_stopped(): return
            
            log("Exporting Path and Environment Variables...")
            run_command_stream(f'reg export "HKCU\\Environment" "{os.path.join(dev_dir, "User_Environment.reg")}" /y', "Environment Vars", timeout=15)
            
            log("Backing up developer dotfiles (e.g., .ssh, .aws)...")
            user_profile = os.environ.get('USERPROFILE')
            dotfiles_dir = os.path.join(dev_dir, "Dotfiles")
            os.makedirs(dotfiles_dir, exist_ok=True)
            try:
                for item in os.listdir(user_profile):
                    if check_stopped(): return
                    if item.startswith('.') and item != '.appdata':
                        src_item = os.path.join(user_profile, item)
                        if os.path.isdir(src_item):
                            run_command_stream(f'robocopy "{src_item}" "{os.path.join(dotfiles_dir, item)}" /E /COPY:DAT /R:0 /W:0 /XJ', f"Dotfile Backup ({item})", timeout=60)
                        else:
                            run_command_stream(f'robocopy "{user_profile}" "{dotfiles_dir}" "{item}" /COPY:DAT /R:0 /W:0 /XJ', f"Dotfile Backup ({item})", timeout=30)
            except Exception as e:
                log(f"Error copying dotfiles: {e}")
        
        if check_stopped(): return
        
        # 3. Handle High-Speed ZIP Compression if selected
        if options.get("compress") and not check_stopped():
            log("=== Performing High-Speed ZIP Compression ===")
            backup_status["summary"]["original_size_mb"] = get_dir_size_mb(destination)
            
            archive_path = destination + ".lapbackup.zip"
            if fast_zip_folder(destination, archive_path):
                if not check_stopped():
                    backup_status["summary"]["compressed_size_mb"] = round(os.path.getsize(archive_path) / (1024 * 1024), 2)
                    log(f"SUCCESS: Created compressed archive: {os.path.basename(archive_path)}")
                    
                    # Optionally delete original folder to save space
                    try:
                        log("Cleaning up uncompressed folder to save disk space...")
                        shutil.rmtree(destination)
                        log("Cleanup complete.")
                    except Exception as e:
                        log(f"Warning: Cleanup failed: {e}")
            else:
                log("WARNING: Compression failed or was stopped.")

        backup_status["progress"] = 100
        log("=== EXPORT COMPLETE ===")
        log(f"FINAL SUMMARY:")
        log(f"- Apps Mapped Successfully: {backup_status['summary']['mapped_apps']}")
        log(f"- Apps Still Missing: {backup_status['summary']['failed_apps']}")
        log(f"- New/Updated Files: {backup_status['summary']['new_files']}")
        log(f"- Unchanged Files (Skipped): {backup_status['summary']['skipped_files']}")
        
        if backup_status["summary"]["compressed_size_mb"] > 0:
            log(f"- RAW Size: {backup_status['summary']['original_size_mb']} MB")
            log(f"- COMPRESSED Size: {backup_status['summary']['compressed_size_mb']} MB")
            log(f"-> SAVED: {round(max(0, 100 - (backup_status['summary']['compressed_size_mb'] / backup_status['summary']['original_size_mb'] * 100)), 1)}% SPACE!")
        
        log("Backup is finished! You can now move your backup to the new PC.")
    
    except Exception as e:
        log(f"Export failed: {str(e)}")
        
    finally:
        backup_status["is_running"] = False

def perform_import_task(source_dir, options):
    backup_status["is_running"] = True
    backup_status["logs"] = []
    backup_status["progress"] = 0
    
    task_control["is_paused"] = False
    task_control["is_stopped"] = False

    log(f"Starting Import from {source_dir}...")
    
    # Handle compressed backup file (.zip)
    if source_dir.endswith(".zip"):
        log("ZIP backup detected.")
        extract_to = source_dir.replace(".lapbackup.zip", "_Extracted")
        if fast_unzip_file(source_dir, extract_to):
            source_dir = extract_to # Update source_dir to point to extracted contents
        else:
            log("ERROR: Could not decompress backup.")
            backup_status["is_running"] = False
            return
    elif source_dir.endswith(".tar.xz"):
        log("Old LZMA2 backup detected. Using fallback decompression...")
        extract_to = source_dir.replace(".lapbackup.tar.xz", "_Extracted")
        if decompress_file(source_dir, extract_to):
            source_dir = extract_to
        else:
            log("ERROR: Could not decompress backup.")
            backup_status["is_running"] = False
            return

    if check_stopped():
        backup_status["is_running"] = False
        return

    if not os.path.exists(source_dir):
        log(f"ERROR: The source directory '{source_dir}' does not exist.")
        backup_status["is_running"] = False
        return
        
    try:
        if options.get("apps"):
            log("=== Importing Applications ===")
            app_export_path = os.path.join(source_dir, "installed_apps.json")
            if os.path.exists(app_export_path):
                log("Using per-app installation with timeout protection (instead of bulk winget import).")
                log("Each app gets up to 10 minutes. Stalled installs are automatically skipped.")
                install_apps_from_json(app_export_path)
            else:
                log(f"Warning: {app_export_path} not found.")
        backup_status["progress"] = 25
        
        if check_stopped():
            backup_status["is_running"] = False
            return
        
        if options.get("settings"):
            log("=== Restoring Windows Settings & Registry ===")
            reg_file = os.path.join(source_dir, "Settings", "Current_User_Registry.reg")
            if os.path.exists(reg_file):
                log("Importing HKCU Registry...")
                run_command_stream(f'regedit.exe /s "{reg_file}"', "Registry Import", timeout=60)
                
            wifi_dir = os.path.join(source_dir, "Settings", "WiFi")
            if os.path.exists(wifi_dir):
                log("Importing Wi-Fi Profiles...")
                # Iterate through exported wifi xml profiles
                for file in os.listdir(wifi_dir):
                    if check_stopped(): break
                    if file.endswith(".xml"):
                        xml_path = os.path.join(wifi_dir, file)
                        run_command_stream(f'netsh wlan add profile filename="{xml_path}" user=current', f"Wi-Fi Import: {file}", timeout=15)
        backup_status["progress"] = 50
        
        if check_stopped():
            backup_status["is_running"] = False
            return
        
        if options.get("appdata"):
            log("=== Restoring AppData ===")
            appdata_roaming = os.environ.get('APPDATA')
            appdata_local = os.environ.get('LOCALAPPDATA')
            
            src_roaming = os.path.join(source_dir, "AppData", "Roaming")
            src_local = os.path.join(source_dir, "AppData", "Local")
            
            log("Restoring Roaming AppData...")
            if os.path.exists(src_roaming):
                run_command_stream(f'robocopy "{src_roaming}" "{appdata_roaming}" /E /COPY:DAT /R:0 /W:0 /XJ', "Robocopy Restore Roaming Data", timeout=600)
            
            if check_stopped():
                backup_status["is_running"] = False
                return
            
            log("Restoring Local AppData...")
            if os.path.exists(src_local):
                run_command_stream(f'robocopy "{src_local}" "{appdata_local}" /E /COPY:DAT /R:0 /W:0 /XJ', "Robocopy Restore Local Data", timeout=600)
        
        if check_stopped():
            backup_status["is_running"] = False
            return
        
        if options.get("devtools"):
            log("=== Restoring Developer Tools ===")
            dev_dir = os.path.join(source_dir, "DeveloperTools")
            if os.path.exists(dev_dir):
                # 1. Restore Pip Requirements
                pip_reqs = os.path.join(dev_dir, "pip_requirements.txt")
                if os.path.exists(pip_reqs):
                    log("Reinstalling Pip requirements...")
                    run_command_stream(f'pip install -r "{pip_reqs}"', "Pip Install", timeout=600)
                
                if check_stopped():
                    backup_status["is_running"] = False
                    return
                
                # 2. Restore User Environment Variables
                env_file = os.path.join(dev_dir, "User_Environment.reg")
                if os.path.exists(env_file):
                    log("Restoring User Environment Variables...")
                    run_command_stream(f'regedit.exe /s "{env_file}"', "Environment Vars Import", timeout=30)
                
                # 3. Restore Dotfiles
                dotfiles_dir = os.path.join(dev_dir, "Dotfiles")
                if os.path.exists(dotfiles_dir):
                    log("Restoring dotfiles to home directory...")
                    user_profile = os.environ.get('USERPROFILE')
                    run_command_stream(f'robocopy "{dotfiles_dir}" "{user_profile}" /E /COPY:DAT /R:0 /W:0 /XJ', "Dotfiles Restore", timeout=120)
                
                if check_stopped():
                    backup_status["is_running"] = False
                    return
                
                # 4. Restore WSL Distributions
                log("Detecting WSL distributions to restore...")
                wsl_import_root = "C:\\WSL"
                os.makedirs(wsl_import_root, exist_ok=True)
                for file in os.listdir(dev_dir):
                    if check_stopped(): break
                    if file.startswith("WSL_") and file.endswith(".tar"):
                        distro_name = file.replace("WSL_", "").replace(".tar", "")
                        install_path = os.path.join(wsl_import_root, distro_name)
                        tar_path = os.path.join(dev_dir, file)
                        log(f"Importing WSL Distro: {distro_name} to {install_path}...")
                        os.makedirs(install_path, exist_ok=True)
                        run_command_stream(f'wsl --import {distro_name} "{install_path}" "{tar_path}"', f"WSL Import: {distro_name}", timeout=1800)
            else:
                log("Warning: DeveloperTools folder not found in backup.")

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

@app.route('/api/control', methods=['POST'])
def control_task():
    action = request.json.get('action')
    if action == 'pause':
        task_control["is_paused"] = True
        log("Process PAUSED.")
        if task_control["current_proc"]:
            try: task_control["current_proc"].suspend()
            except: pass
    elif action == 'resume':
        task_control["is_paused"] = False
        log("Process RESUMED.")
        if task_control["current_proc"]:
            try: task_control["current_proc"].resume()
            except: pass
    elif action == 'stop':
        task_control["is_stopped"] = True
        log("STOPPING Process...")
        if task_control["current_proc"]:
            try: task_control["current_proc"].terminate()
            except: pass
    return jsonify({"status": "ok"})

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

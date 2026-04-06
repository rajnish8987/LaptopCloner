let pollingInterval;
let currentMode = 'export';

function setMode(mode) {
    currentMode = mode;
    const btnExport = document.getElementById('btnExport');
    const btnImport = document.getElementById('btnImport');
    const modeTitle = document.getElementById('modeTitle');
    const targetPathLabel = document.getElementById('targetPathLabel');
    const pathHelper = document.getElementById('pathHelper');
    const startBtn = document.getElementById('startBtn');
    
    // reset visual buttons
    btnExport.style.background = 'var(--border)';
    btnExport.style.color = 'white';
    btnImport.style.background = 'var(--border)';
    btnImport.style.color = 'white';
    
    if (mode === 'export') {
        btnExport.style.background = 'var(--primary)';
        modeTitle.innerText = "Export Configuration";
        targetPathLabel.innerText = "Backup Destination Path:";
        pathHelper.innerText = "We recommend an external drive (like D: or E:) but you can use C: and move it later.";
        startBtn.innerText = "Start Backup Process";
        startBtn.style.background = 'var(--primary)';
        
        document.getElementById('desc-apps').innerText = "Lists of installed apps (Winget & Registry)";
        document.getElementById('desc-appdata').innerText = "100% of %AppData% (Local & Roaming)";
        document.getElementById('desc-settings').innerText = "HKCU Registry entries and Wi-Fi Profiles";
        document.getElementById('cred-container').style.display = 'block';
        document.getElementById('dev-container').style.display = 'block';
        document.getElementById('compress-container').style.display = 'block';
        document.getElementById('desc-devtools').innerText = "Pip requirements, WSL VMs, dotfiles";
    } else {
        btnImport.style.background = 'var(--accent)';
        modeTitle.innerText = "Import Configuration";
        targetPathLabel.innerText = "Backup Source Directory/File:";
        pathHelper.innerText = "Select the folder OR the .tar.xz file where your backup is located.";
        startBtn.innerText = "Start Import Process";
        startBtn.style.background = 'var(--accent)';
        
        document.getElementById('desc-apps').innerText = "Reinstall all apps via Winget";
        document.getElementById('desc-appdata').innerText = "Restore AppData to this PC";
        document.getElementById('desc-settings').innerText = "Import Registry & Wi-Fi Profiles";
        document.getElementById('cred-container').style.display = 'none'; 
        document.getElementById('dev-container').style.display = 'block';
        document.getElementById('compress-container').style.display = 'none';
        document.getElementById('desc-devtools').innerText = "Reinstall pip packages, import WSL VMs, restore dotfiles";
    }
}

function startProcess() {
    const destination = document.getElementById('destination').value;
    const options = {
        apps: document.getElementById('opt-apps').checked,
        appdata: document.getElementById('opt-appdata').checked,
        settings: document.getElementById('opt-settings').checked,
        credentials: document.getElementById('opt-credentials').checked,
        devtools: document.getElementById('opt-devtools').checked,
        compress: document.getElementById('opt-compress').checked
    };

    if(!destination) {
        alert("Please enter a path.");
        return;
    }

    const endpoint = currentMode === 'export' ? '/api/start' : '/api/import';
    
    document.getElementById('startBtn').disabled = true;
    document.getElementById('controlBar').style.display = 'flex';
    document.getElementById('pauseBtn').style.display = 'inline-block';
    document.getElementById('resumeBtn').style.display = 'none';

    fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ destination, options })
    })
    .then(response => response.json())
    .then(data => {
        if(data.error) {
            alert(data.error);
            resetStartButton();
        } else {
            document.getElementById('terminal').innerHTML = ''; 
            startPolling();
        }
    });
}

function controlTask(action) {
    if (action === 'pause') {
        document.getElementById('pauseBtn').style.display = 'none';
        document.getElementById('resumeBtn').style.display = 'inline-block';
    } else if (action === 'resume') {
        document.getElementById('resumeBtn').style.display = 'none';
        document.getElementById('pauseBtn').style.display = 'inline-block';
    } else if (action === 'stop') {
        document.getElementById('controlBar').style.display = 'none';
        resetStartButton();
    }

    fetch('/api/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: action })
    });
}

function resetStartButton() {
    const btn = document.getElementById('startBtn');
    btn.disabled = false;
    btn.innerText = currentMode === 'export' ? "Start Backup Process" : "Start Import Process";
}

function startPolling() {
    let pollingInterval = setInterval(() => {
        fetch('/api/status')
            .then(res => res.json())
            .then(data => {
                updateUI(data);
                if(!data.is_running) {
                    clearInterval(pollingInterval);
                    document.getElementById('controlBar').style.display = 'none';
                    resetStartButton();
                    if(data.progress === 100 && currentMode === 'import') {
                        alert("Import complete! Please restart your computer.");
                    }
                }
            });
    }, 1000);
}

function updateUI(data) {
    const term = document.getElementById('terminal');
    const progressBar = document.getElementById('progressBar');
    const percentage = document.getElementById('percentage');
    
    progressBar.style.width = data.progress + '%';
    percentage.innerText = data.progress + '%';
    
    const oldHtml = term.innerHTML;
    let newHtml = '';
    data.logs.forEach(msg => {
        let cleanMsg = msg.replace(/</g, "&lt;").replace(/>/g, "&gt;");
        let className = 'log-line';
        
        if (cleanMsg.includes('ERROR:') || cleanMsg.includes('Failed')) {
            className += ' log-error';
        } else if (cleanMsg.includes('WARNING:')) {
            className += ' log-warning';
        } else if (cleanMsg.includes('TIP:')) {
            className += ' log-tip';
        } else if (cleanMsg.includes('COMPLETE') || cleanMsg.includes('Finished:')) {
            className += ' log-success';
        } else if (cleanMsg.startsWith('===')) {
            className += ' log-header';
        } else if (cleanMsg.startsWith('- ')) {
            className += ' log-stat';
        }
        
        newHtml += `<div class="${className}">${cleanMsg}</div>`;
    });

    if(newHtml !== oldHtml) {
        term.innerHTML = newHtml;
        term.scrollTop = term.scrollHeight; // Auto-scroll to bottom
    }

    document.getElementById('progressBar').style.width = data.progress + '%';
    document.getElementById('percentage').innerText = data.progress + '%';
}

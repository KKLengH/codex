@echo off
setlocal
cd /d "C:\Users\zyb06\docviz"
set "URL=http://127.0.0.1:8770"
powershell -NoProfile -Command "try { $r=Invoke-WebRequest -Uri 'http://127.0.0.1:8770/' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { Start-Process 'http://127.0.0.1:8770'; exit 0 } } catch {}"
start "" /min "DOCVIZ 本地服务" "C:\Users\zyb06\docviz\.venv\Scripts\python.exe" "C:\Users\zyb06\docviz\app.py" --host 127.0.0.1 --port 8770
powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 30;$i++){ try{$r=Invoke-WebRequest -Uri 'http://127.0.0.1:8770/' -UseBasicParsing -TimeoutSec 2; if($r.StatusCode -eq 200){$ok=$true;break}}catch{}; Start-Sleep -Seconds 1 }; if($ok){Start-Process 'http://127.0.0.1:8770'}"
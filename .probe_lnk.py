import re, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
from pathlib import Path
desktop = Path.home() / 'OneDrive'
candidates = [p for p in desktop.iterdir() if p.is_dir() and (p / 'LinguaLive.lnk').exists()]
print('desktop candidates:', len(candidates))
for c in candidates:
    print('  dir ascii-check:', str(c).encode('ascii', errors='replace').decode())
    data = (c / 'LinguaLive.lnk').read_bytes()
    print('  lnk size:', len(data))
    text = data.decode('utf-16-le', errors='ignore')
    runs = re.findall(r'[ -~]{8,}', text)
    interesting = [r for r in runs if 'python' in r.lower() or 'lingua' in r.lower() or 'C:' in r]
    for r in interesting[:8]:
        print('  u16:', r[:110])
    asc = re.findall(rb'[ -~]{8,}', data)
    for a in asc[:10]:
        s = a.decode('ascii', errors='replace')
        if 'python' in s.lower() or 'lingua' in s.lower() or 'C:' in s or '.venv' in s:
            print('  ascii:', s[:110])

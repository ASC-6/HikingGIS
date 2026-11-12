"""检查 Git 暂存内容是否混入本地数据、截图或常见密钥；不打印密钥值。"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
names = subprocess.check_output(['git', '-C', str(ROOT), 'diff', '--cached', '--name-only', '--diff-filter=ACMR', '-z']).decode('utf-8').split('\0')
errors = []
local_reports = {'docs/SYSTEM_STATUS_AND_OPERATION_2026-11-10.md',
                 'docs/v2/data-integrity.json', 'docs/v2/browser-results.json'}
secret = re.compile(rb'(?<![A-Za-z0-9_])(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{24,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|eyJ[A-Za-z0-9_-]{30,}\.)')
for name in filter(None, names):
    parts = Path(name).parts
    if (name in local_reports or name.startswith(('data/raw/', 'data/dem/', 'data/landcover/', 'data/remote_sensing/', 'backend/storage/', 'backups/', '.chrome-'))
            or 'screenshots' in parts or Path(name).name.startswith('.env') and name != '.env.example'
            or Path(name).suffix.lower() in {'.tif', '.tiff', '.png', '.jpg', '.jpeg', '.bundle', '.zip', '.pem', '.key'}
            or Path(name).suffix.lower() == '.gpx' and not name.startswith('backend/tests/fixtures/')):
        errors.append(f'本地数据或敏感文件禁止入库：{name}')
        continue
    data = subprocess.check_output(['git', '-C', str(ROOT), 'show', ':' + name])
    if secret.search(data):
        errors.append(f'疑似密钥，需人工检查：{name}')
if errors:
    print('\n'.join(errors))
    raise SystemExit(1)
print(f'通过：已检查 {len(list(filter(None, names)))} 个暂存文件，未发现受限路径或常见密钥。')

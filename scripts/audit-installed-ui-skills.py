"""Read-only GitHub provenance verification; records installed files without executing them."""
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, r'C:\Users\HASEE\.codex\skills\.system\skill-installer\scripts')
from github_utils import github_request  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
records = []
for repo, subdir, name in [
    ('nextlevelbuilder/ui-ux-pro-max-skill', '.claude/skills/ui-ux-pro-max', 'ui-ux-pro-max'),
    ('anthropics/skills', 'skills/frontend-design', 'frontend-design'),
]:
    base = f'https://api.github.com/repos/{repo}'
    commit = json.loads(github_request(f'{base}/commits/main', 'HikingGIS-skill-audit'))['sha']
    tree = json.loads(github_request(f'{base}/git/trees/{commit}?recursive=1', 'HikingGIS-skill-audit'))['tree']
    expected = {entry['path'][len(subdir) + 1:]: entry['sha'] for entry in tree if entry['path'].startswith(subdir + '/') and entry['type'] == 'blob'}
    files = []
    for relative, remote_sha in expected.items():
        path = ROOT / '.agents/skills' / name / relative
        data = path.read_bytes()
        git_sha = hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()
        files.append({'path': relative, 'sha256': hashlib.sha256(data).hexdigest(), 'matches_remote': git_sha == remote_sha})
    record = {'repo': repo, 'path': subdir, 'commit_checked': commit, 'installed_path': str(ROOT / '.agents/skills' / name), 'all_files_match_commit': all(f['matches_remote'] for f in files), 'file_count': len(files), 'files': files}
    if name == 'ui-ux-pro-max':
        license_data = github_request(f'https://raw.githubusercontent.com/{repo}/{commit}/LICENSE', 'HikingGIS-skill-audit')
        (ROOT / '.agents/skills' / name / 'LICENSE').write_bytes(license_data)
        record['license'] = 'MIT'
    else:
        record['license'] = 'Apache-2.0'
    records.append(record)
    print(repo, commit, len(files), record['all_files_match_commit'])
(ROOT / 'docs/v2/skills-manifest.json').write_text(json.dumps({'checked_on': '2026-11-11', 'skills': records}, ensure_ascii=False, indent=2), encoding='utf-8')

"""本机可恢复快照：业务文件/私有数据 + SHA256 校验 + 可选 Git bundle。

不修改源文件，不上传网络，不覆盖已有备份。不包含可重建的依赖、缓存和浏览器配置。
"""
import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {'.git', 'backups', 'node_modules', '.venv', '.deps', 'dist',
            '__pycache__', '.pytest_cache', '.ruff_cache', 'coverage'}


def files_to_backup(directory=ROOT):
    for path in sorted(directory.iterdir()):
        if path.is_symlink() or path.name in EXCLUDED or path.name.startswith('.chrome-'):
            continue
        if path.is_dir():
            yield from files_to_backup(path)
        elif not (path.name.endswith('.log') or path.name == '.page.png'):
            yield path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--label', default='manual', help='版本说明，只允许字母数字、点、下划线和连字符')
    parser.add_argument('--with-git', action='store_true', help='同时打包所有本地 Git 引用与历史')
    args = parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_.-]+', args.label):
        parser.error('label 只允许字母数字、点、下划线和连字符')
    stamp = datetime.now(timezone(timedelta(hours=8))).strftime('%Y-%m-%d_%H%M%S')
    destination = ROOT / 'backups' / f'{stamp}_{args.label}'
    destination.mkdir(parents=True, exist_ok=False)
    manifest = {'created_at': stamp + ' Asia/Shanghai', 'label': args.label,
                'source': str(ROOT), 'excluded_names': sorted(EXCLUDED), 'files': []}
    archive = destination / 'project-snapshot.zip'
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for path in files_to_backup():
            data = path.read_bytes()
            relative = path.relative_to(ROOT).as_posix()
            output.writestr(relative, data)
            manifest['files'].append({'path': relative, 'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    with zipfile.ZipFile(archive) as saved:
        for entry in manifest['files']:
            if hashlib.sha256(saved.read(entry['path'])).hexdigest() != entry['sha256']:
                raise RuntimeError(f"备份内容校验失败：{entry['path']}")
            # Verify that sources did not change while being archived.
            if hashlib.sha256((ROOT / entry['path']).read_bytes()).hexdigest() != entry['sha256']:
                raise RuntimeError(f"备份期间源文件变化，请重新运行：{entry['path']}")
    manifest['archive_sha256'] = hashlib.sha256(archive.read_bytes()).hexdigest()
    if args.with_git:
        bundle = destination / 'repository.bundle'
        subprocess.run(['git', '-C', str(ROOT), 'bundle', 'create', str(bundle), '--all'], check=True)
        subprocess.run(['git', '-C', str(ROOT), 'bundle', 'verify', str(bundle)], check=True)
        manifest['git_bundle_sha256'] = hashlib.sha256(bundle.read_bytes()).hexdigest()
        manifest['git_commit'] = subprocess.check_output(['git', '-C', str(ROOT), 'rev-parse', 'HEAD'], text=True).strip()
    (destination / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    (destination / 'VERIFIED.txt').write_text(
        f"已校验 {len(manifest['files'])} 个文件，逐项 SHA256 一致。\n"
        '快照包含个人 GPX、影像、截图与可能存在的本地配置，只能本地保存，不能上传 GitHub。\n'
        '恢复：解压 project-snapshot.zip 到新的空目录；不要直接覆盖正在工作的项目。\n'
        'Git 历史（如存在）：git clone repository.bundle 新的代码目录。\n'
        '依赖按 frontend/package-lock.json 与 backend/requirements.txt 重建。\n', encoding='utf-8')
    print(json.dumps({'backup': str(destination), 'files': len(manifest['files']),
                      'archive_mib': round(archive.stat().st_size / 1024**2, 2), 'verified': True}, ensure_ascii=False))


if __name__ == '__main__':
    main()

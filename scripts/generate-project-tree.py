"""从当前目录生成中文 Markdown/离线 HTML 目录说明；不读取文件内容或暴露私有数据清单。"""
from html import escape
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
HIDE = {'.git', 'node_modules', '.deps', '.venv', '__pycache__', '.pytest_cache', '.ruff_cache', 'dist', 'coverage'}
LOCAL = {'data/raw', 'data/dem', 'data/landcover', 'data/remote_sensing', 'backend/storage', 'backups', 'docs/screenshots', 'docs/v2/screenshots'}
NOTES = {
    '.git': 'Git 历史与分支元数据，不手工编辑', '.agents': '本项目可复用的设计 Skill',
    'frontend': '前端：Vue 3 / TypeScript / Vite / ECharts', 'frontend/src': '前端业务源码',
    'frontend/src/App.vue': '首页、导航与 GPX 导入', 'frontend/src/currentTrack.ts': '唯一当前路线状态与恢复',
    'frontend/src/api.ts': '前后端 API 与类型约定', 'frontend/src/components': '地图、综合图和指标组件',
    'frontend/src/components/RouteAnalysis.vue': '二维路线地图、联动及全屏',
    'frontend/src/components/AnalysisChart.vue': '高程/坡度数值轴图表',
    'frontend/src/components/RouteMetrics.vue': '爬升下降、圆环及极值',
    'frontend/package-lock.json': '锁定前端依赖版本，必须提交',
    'backend': '后端：FastAPI / Python', 'backend/app': 'API 与分析算法',
    'backend/app/main.py': 'API 入口与内存轨迹存储', 'backend/app/gpx.py': 'GPX 安全解析与分段',
    'backend/app/analysis.py': '测地线、剖面、坡度与质量', 'backend/tests': '后端测试与合成夹具',
    'backend/tests/fixtures': '合成测试数据，可以入 Git', 'backend/requirements.txt': '锁定后端依赖版本，必须提交',
    'data': '数据来源说明入 Git，实际数据只在本地备份', 'data/SOURCES.md': '来源、许可、坐标系与分辨率',
    'data/raw': '原始个人 GPX：不可修改，不入 Git', 'data/remote_sensing': 'Sentinel-2 影像与元数据：本地保存',
    'data/landcover': 'WorldCover 原始/裁剪栅格：本地保存', 'backups': '历史快照与 Git bundle：不上传',
    'docs': '规格、任务、目录和操作文档', 'docs/v2': 'V2 交付与测试记录',
    'docs/PROJECT_TREE.html': '本页面：可展开、搜索的离线目录树', 'docs/PROJECT_TREE.md': '目录树文本版本',
    'docs/VERSION_CONTROL.md': '提交、回退、备份与 GitHub 使用说明',
    'scripts': '开发、验证与版本维护脚本', 'scripts/backup-project.py': '创建并校验完整本地快照',
    'scripts/generate-project-tree.py': '重新生成目录树', 'scripts/check-version-files.py': '提交前检查敏感路径与常见密钥',
    'README.md': '项目入口、运行方式和已知限制', 'AGENTS.md': '项目开发约束',
    '.gitignore': '哪些文件不得进入 Git', '.gitattributes': '统一文本换行规则', '.env.example': '无密钥配置模板',
}


def scan(folder):
    result = []
    for path in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if path.is_symlink() or path.name.startswith('.chrome-') or path.name in {'.page.png'} or path.suffix == '.log':
            continue
        if path.name.startswith('.env') and path.name != '.env.example':
            continue
        rel = path.relative_to(ROOT).as_posix()
        collapsed = path.name in HIDE or rel in LOCAL
        result.append({'name': path.name, 'path': rel, 'directory': path.is_dir(), 'local': collapsed,
                       'note': NOTES.get(rel, '生成内容/本地资源，仅展示目录' if collapsed else ''),
                       'children': scan(path) if path.is_dir() and not collapsed else []})
    return result


def markdown(nodes, prefix=''):
    lines = []
    for index, node in enumerate(nodes):
        end = index == len(nodes) - 1
        suffix = '/' if node['directory'] else ''
        note = ('  # ' + node['note']) if node['note'] else ''
        lines.append(prefix + ('└── ' if end else '├── ') + node['name'] + suffix + note)
        lines.extend(markdown(node['children'], prefix + ('    ' if end else '│   ')))
    return lines


def html_nodes(nodes, level=0):
    result = ['<ul>']
    for node in nodes:
        path = escape(node['path'], quote=True)
        title = escape(node['name']) + ('/' if node['directory'] else '')
        note = f'<span class="note">{escape(node["note"])}</span>' if node['note'] else ''
        badge = '<span class="badge">仅本地 / 不展开</span>' if node['local'] else ''
        result.append(f'<li data-path="{path}">')
        if node['children']:
            opened = ' open' if level < 1 else ''
            result.append(f'<details{opened}><summary><code>{title}</code>{note}{badge}</summary>{html_nodes(node["children"], level + 1)}</details>')
        elif node['directory']:
            result.append(f'<div class="leaf"><code>{title}</code>{note}{badge}</div>')
        else:
            result.append(f'<div class="leaf"><a href="../{quote(node["path"])}"><code>{title}</code></a>{note}</div>')
        result.append('</li>')
    result.append('</ul>')
    return ''.join(result)


def main():
    for name in ['PROJECT_TREE.md', 'PROJECT_TREE.html']:
        (ROOT / 'docs' / name).touch(exist_ok=True)
    nodes = scan(ROOT)
    text = '# HikingGIS 项目目录树\n\n由 `python scripts/generate-project-tree.py` 从当前目录生成。依赖、缓存、原始数据、截图和备份目录折叠，不列出私人数据文件。\n\n```text\nHikingGIS/\n' + '\n'.join(markdown(nodes)) + '\n```\n\n目录变化后重新运行生成命令。可视化版本：[PROJECT_TREE.html](PROJECT_TREE.html)。版本使用说明：[VERSION_CONTROL.md](VERSION_CONTROL.md)。\n'
    (ROOT / 'docs/PROJECT_TREE.md').write_text(text, encoding='utf-8')
    template = (ROOT / 'scripts/project-tree-template.html').read_text(encoding='utf-8')
    (ROOT / 'docs/PROJECT_TREE.html').write_text(template.replace('<!--PROJECT_TREE-->', html_nodes(nodes)), encoding='utf-8')
    print('已生成 docs/PROJECT_TREE.md 和 docs/PROJECT_TREE.html')


if __name__ == '__main__':
    main()

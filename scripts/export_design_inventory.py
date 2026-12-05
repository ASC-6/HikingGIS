"""Generate Chinese design appendices from OpenAPI and a read-only GeoPackage."""
import argparse
from pathlib import Path
import sqlite3

from app.main import app

ROOT = Path(__file__).resolve().parents[1]


def schema_label(schema):
    if ref := schema.get('$ref'):
        return ref.rsplit('/', 1)[-1]
    if variants := schema.get('anyOf'):
        return ' / '.join(schema_label(item) for item in variants)
    if schema.get('type') == 'array':
        return f"array<{schema_label(schema.get('items', {}))}>"
    return schema.get('type', '未声明')


def api_reference():
    spec = app.openapi()
    lines = ['# API 接口清单附录（OpenAPI 实测导出）', '',
             '此清单对应当前 FastAPI 路由注册。带 * 的参数为必填。业务错误码及本机信任边界见 [接口契约](API-catalog.md)。', '',
             '| 方法 | 路径 | 处理器摘要 | 参数与请求模型 | OpenAPI HTTP 状态 |',
             '| --- | --- | --- | --- | --- |']
    for path, operations in sorted(spec['paths'].items()):
        for method, details in sorted(operations.items()):
            params = [f"{item['in']}:{item['name']} {schema_label(item['schema'])}{'*' if item.get('required') else ''}"
                      for item in details.get('parameters', [])]
            body = details.get('requestBody', {})
            for content, value in body.get('content', {}).items():
                params.append(f"{content} {schema_label(value.get('schema', {}))}{'*' if body.get('required') else ''}")
            statuses = ', '.join(details['responses'])
            line = f"| `{method.upper()}` | `{path}` | {details['summary']} | {'；'.join(params) or '—'} | {statuses} |"
            lines.append(line)
    lines.extend(['', '## 请求模型字段', '', '| 模型 | 字段 | 类型 | 必填 | 默认值与边界 |',
                  '| --- | --- | --- | --- | --- |'])
    for model, definition in sorted(spec['components']['schemas'].items()):
        for name, schema in definition.get('properties', {}).items():
            properties = ('default', 'minimum', 'maximum', 'minLength', 'maxLength', 'minItems', 'maxItems', 'enum')
            limits = '; '.join(f'{key}={schema[key]}' for key in properties if key in schema)
            required = '是' if name in definition.get('required', []) else '否'
            lines.append(f'| `{model}` | `{name}` | `{schema_label(schema)}` | {required} | {limits or "—"} |')
    return '\n'.join(lines) + '\n'


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def database_reference(path):
    lines = ['# GeoPackage 字段及约束附录（只读实测导出）', '',
             '字段值只含结构、默认值和约束，不含业务记录。单位和用途见 [数据字典](data-dictionary.md)。', '']
    with sqlite3.connect(f'{path.resolve().as_uri()}?mode=ro', uri=True) as connection:
        connection.execute('PRAGMA query_only=ON')
        version, = connection.execute('SELECT MAX(version) FROM catalog_migrations').fetchone()
        lines.extend([f'HikingGIS schema 版本 `{version}`。', '', '| 几何表 | 字段 | 类型 | CRS | Z | M |',
                      '| --- | --- | --- | --- | --- | --- |'])
        for row in connection.execute('SELECT table_name,column_name,geometry_type_name,srs_id,z,m'
                                      ' FROM gpkg_geometry_columns ORDER BY table_name'):
            lines.append('| ' + ' | '.join(map(str, row)) + ' |')
        tables = connection.execute("SELECT name FROM sqlite_schema WHERE type='table' ORDER BY name").fetchall()
        for name, in tables:
            if name.startswith(('gpkg_', 'rtree_', 'sqlite_')):
                continue
            table = quote(name)
            lines.extend(['', f'## `{name}`', '', '| 字段 | SQLite 声明类型 | NOT NULL | 主键序号 | 默认值 |',
                          '| --- | --- | --- | --- | --- |'])
            for _, column, kind, required, default, pk in connection.execute(f'PRAGMA table_info({table})'):
                lines.append(f'| `{column}` | `{kind}` | {"是" if required else "否"} | {pk or "—"} | {default or "—"} |')
            lines.append('')
            for _, _, target, source, field, *_ in connection.execute(f'PRAGMA foreign_key_list({table})'):
                lines.append(f'- 外键 `{source}` → `{target}.{field}`。')
            for _, index, unique, *_ in connection.execute(f'PRAGMA index_list({table})'):
                fields = ', '.join(col for _, _, col in connection.execute(f'PRAGMA index_info({quote(index)})'))
                lines.append(f'- {"唯一" if unique else "普通"}索引 `{index}`（`{fields}`）。')
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', help='check saved appendices without modifying files')
    args = parser.parse_args()
    files = {
        ROOT / 'docs/design/interfaces/API-inventory.md': api_reference(),
        ROOT / 'docs/design/data/geopackage-inventory.md': database_reference(ROOT / 'data/catalog/hikinggis.gpkg'),
    }
    for path, body in files.items():
        if args.check:
            if path.read_text(encoding='utf-8') != body:
                raise SystemExit(f'设计附录与实测不一致: {path.name}')
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding='utf-8')
        print(path.relative_to(ROOT))


if __name__ == '__main__':
    main()

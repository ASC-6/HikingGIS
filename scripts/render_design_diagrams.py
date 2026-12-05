"""Render the V2.11 design figures as self-contained SVGs without network access."""
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'docs/design/diagrams'
PALETTE = {
    'actor': ('#edf1fa', '#3e5c8b'), 'process': ('#e8f5ef', '#23614e'),
    'store': ('#fff6e4', '#865813'), 'state': ('#e9f2fd', '#335a8e'),
    'problem': ('#fcece7', '#903c2d'), 'external': ('#f1e9fc', '#683b8f'),
}


def make(name, number, title, note, nodes, edges, legend, *, height=720):
    parts = [f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="{height}" viewBox="0 0 1200 {height}" role="img" aria-labelledby="title desc">
  <title id="title">{escape(title)}</title><desc id="desc">{escape(note)}</desc>
  <defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
    <path fill="context-stroke" d="M0 0l10 5L0 10z"/></marker></defs>
  <style>text{{font-family:'Microsoft YaHei','Noto Sans SC',sans-serif;fill:#172d32}}
  .edge-label{{paint-order:stroke;stroke:#f8fbf8;stroke-width:5;stroke-linejoin:round}}</style>
  <rect width="1200" height="{height}" fill="#f8fbf8"/>
  <path d="M42 105H1158" stroke="#cbd9d5"/>
  <text x="42" y="40" font-size="15" letter-spacing="2" fill="#246451">HIKINGGIS V2.11.0  /  {number}</text>
  <text x="42" y="78" font-size="30" font-weight="700">{escape(title)}</text>''']
    for points, label, at, external in edges:
        coordinates = ' '.join(f'{x},{y}' for x, y in points)
        color = '#683b8f' if external else '#496662'
        dash = ' stroke-dasharray="7 5"' if external else ''
        parts.append(f'  <polyline points="{coordinates}" fill="none" stroke="{color}" stroke-width="1.7"'
                     f'{dash} marker-end="url(#arrow)"/>')
        if label:
            parts.append(f'  <text class="edge-label" x="{at[0]}" y="{at[1]}" text-anchor="middle" '
                         f'font-size="14">{escape(label)}</text>')
    for x, y, w, h, kind, heading, *lines in nodes:
        fill, stroke = PALETTE[kind]
        parts.append(f'  <rect x="{x}" y="{y}" width="{w}" height="{h}" rx="11" fill="{fill}" '
                     f'stroke="{stroke}" stroke-width="1.4"/>')
        parts.append(f'  <text x="{x + w/2}" y="{y + 29}" text-anchor="middle" font-weight="700" '
                     f'font-size="16">{escape(heading)}</text>')
        for offset, line in enumerate(lines):
            parts.append(f'  <text x="{x + w/2}" y="{y + 52 + offset*18}" text-anchor="middle" '
                         f'font-size="13">{escape(line)}</text>')
    parts.append(f'  <path d="M42 {height-68}H1158" stroke="#cbd9d5"/>')
    parts.append(f'  <text x="42" y="{height-44}" font-size="14">{escape(legend)}</text>')
    parts.append(f'  <text x="42" y="{height-21}" font-size="13">{escape(note)}</text>')
    parts.append('</svg>')
    ROOT.mkdir(parents=True, exist_ok=True)
    (ROOT / f'{name}.svg').write_text('\n'.join(parts) + '\n', encoding='utf-8')


def edge(points, label='', at=(0, 0), *, external=False):
    return points, label, at, external


def main():
    make('ERD', 'D01', '正式 GeoPackage 实体关系', '完整字段、索引、复合主键和条件性成果表见数据字典与结构附录。', [
        (45, 152, 210, 72, 'store', 'data_sources', 'PK source_id'),
        (390, 152, 238, 72, 'store', 'dem_datasets', 'PK dataset_id · FK source_id'),
        (920, 130, 235, 69, 'store', 'dem_footprints', 'PK fid · MultiPolygon 4326'),
        (920, 243, 235, 69, 'store', 'tin_models', 'PK tin_id · FK dataset_id'),
        (725, 360, 245, 72, 'store', 'terrain_products', 'PK product_id · 可空 FK dataset_id'),
        (45, 360, 210, 72, 'store', 'routes_3d', 'PK route_id'),
        (390, 360, 240, 72, 'store', 'route_terrain_links', '复合 PK / FK route_id, product_id'),
        (45, 523, 210, 72, 'store', 'route_segments', 'PK fid · LineString 4326'),
        (390, 523, 240, 72, 'store', 'processing_jobs', 'PK job_id · 可空路线、输出 FK'),
        (725, 523, 208, 72, 'store', 'terrain_tiles', 'PK product_id, scheme, z/x/y'),
        (966, 523, 190, 72, 'store', 'artifact_dependencies', '复合 PK · 两个制品 FK'),
    ], [
        edge([(255, 188), (390, 188)], '1 对 0..N', (322, 177)),
        edge([(628, 177), (920, 169)], '逻辑关联 · 1 对 0..N', (773, 158), external=True),
        edge([(628, 207), (780, 207), (780, 274), (920, 274)], '1 对 0..N', (846, 261)),
        edge([(505, 224), (505, 290), (847, 290), (847, 360)], '0..1 对 0..N', (650, 279)),
        edge([(255, 396), (390, 396)], '1 对 0..N', (322, 384)),
        edge([(725, 396), (630, 396)], '1 对 0..N', (678, 384)),
        edge([(150, 432), (150, 523)], '逻辑 · 1 对 0..N', (150, 476), external=True),
        edge([(255, 432), (255, 473), (480, 473), (480, 523)], '0..1 对 0..N', (366, 462)),
        edge([(725, 431), (725, 485), (562, 485), (562, 523)], '可选输出', (651, 473)),
        edge([(825, 432), (825, 523)], '1 对 0..N', (825, 479)),
        edge([(970, 396), (1060, 396), (1060, 523)], '两端各 1 对 0..N', (1060, 449)),
    ], '实线 = SQL 外键（箭头指向依赖表）　·　紫色虚线 = 应用逻辑关联', height=700)

    make('DFD-context', 'D02', '系统上下文与外部边界', '发往 CDSE 的信息为经授权的公共矩形或路线外包矩形，以及查询日期、产品 UUID 或适用的认证资料。', [
        (55, 264, 230, 86, 'actor', 'E1 · 本机使用者', 'GPX、参数、确认与图层操作'),
        (471, 245, 258, 123, 'process', 'P0 · HikingGIS', '路线、地形、遥感、景观和成果', 'Windows 回环工作站'),
        (915, 264, 230, 86, 'external', 'E2 · Copernicus CDSE', '身份、目录、认证下载'),
    ], [
        edge([(285, 281), (471, 281)], '本机输入与授权', (378, 267)),
        edge([(471, 326), (285, 326)], '图层、状态、成果', (378, 352)),
        edge([(729, 281), (915, 281)], '经确认的范围或 UUID', (823, 266), external=True),
        edge([(915, 326), (729, 326)], '元数据、快览或 SAFE', (823, 351), external=True),
    ], '蓝 = 使用者　·　绿 = 处理系统　·　紫色虚线 = HTTPS 外部边界', height=510)

    make('DFD-level-1', 'D03', '一级数据流图', 'P3 和 P4 与 CDSE 的边界及 Token 流程在 D04 展开。', [
        (42, 147, 210, 71, 'actor', 'E1 · 本机使用者', '导入、分析、选景、发布'),
        (368, 145, 224, 74, 'process', 'P1 · 路线分析', '分段、测地统计、剖面'),
        (770, 145, 240, 74, 'store', 'D1 · 轨迹与当前会话', '原始 GPX / 内存 / GeoPackage 段'),
        (42, 331, 210, 74, 'process', 'P5 · 景观分析与导出', '视域、走廊、覆盖和成果'),
        (368, 331, 224, 74, 'process', 'P2 · 目录与三维', 'DEM、网格、TIN、路线与影像'),
        (770, 331, 240, 74, 'store', 'D2 · 空间目录和栅格', 'GeoPackage、DEM 及制品'),
        (42, 520, 210, 74, 'store', 'D5 · 本机景观成果', 'GeoTIFF / JSON 及清单'),
        (300, 520, 206, 74, 'process', 'P3 · 遥感检索', '范围授权、足迹和快览'),
        (585, 520, 226, 74, 'process', 'P4 · 认证、下载与处理', 'Token、SAFE 与真彩发布'),
        (921, 520, 237, 74, 'store', 'D3 / D4 · 影像与身份', 'ZIP、派生影像 / DPAPI 密文'),
        (921, 657, 237, 74, 'external', 'E2 · Copernicus CDSE', '目录、身份、下载'),
    ], [
        edge([(252, 182), (368, 182)], '导入参数', (310, 170)),
        edge([(592, 183), (770, 183)], '段和分析会话', (682, 173)),
        edge([(144, 218), (144, 331)], '分析参数', (144, 273)),
        edge([(480, 219), (480, 331)], '当前路线', (480, 275)),
        edge([(770, 370), (592, 370)], 'DEM 与制品', (680, 358)),
        edge([(368, 370), (252, 370)], '来源与范围', (310, 358)),
        edge([(144, 405), (144, 520)], '确认发布', (144, 463)),
        edge([(480, 405), (480, 520)], '路线范围', (480, 463)),
        edge([(506, 556), (585, 556)], '选景', (546, 543)),
        edge([(811, 556), (921, 556)], '持久化', (866, 543)),
        edge([(910, 520), (910, 465), (550, 465), (550, 405)], '本机 PNG', (720, 451)),
        edge([(403, 594), (403, 694), (921, 694)], '公开元数据', (580, 681), external=True),
        edge([(698, 594), (698, 668), (921, 668)], '官方下载 / 认证', (800, 655), external=True),
    ], '蓝 = 使用者　·　绿 = 处理　·　黄 = 数据存储　·　紫色虚线 = HTTPS 外部交换', height=845)

    make('DFD-level-2', 'D04', '遥感处理二级数据流图', '本机完整 AOI 用于相交和裁剪。线上范围先经用户预览确认。', [
        (42, 143, 210, 77, 'actor', 'E1 · 用户', '范围、单景预算与授权'),
        (322, 143, 216, 77, 'process', 'P3.1 · AOI 与查询', '投影、外包矩形、UTC 日期'),
        (635, 143, 217, 77, 'process', 'P3.2 · 选景与计划', 'ID、云量、覆盖、磁盘'),
        (954, 143, 205, 77, 'external', 'E2a · 公开目录', '目录元数据和快览'),
        (42, 322, 222, 77, 'store', 'D4 · DPAPI 密文', 'Windows CurrentUser'),
        (322, 322, 216, 77, 'process', 'P4.1 · 令牌管理', '缓存、续期、轮换'),
        (635, 322, 217, 77, 'process', 'P4.2 · 传输与验证', '流式 ZIP、长度、哈希、CRC'),
        (954, 322, 205, 77, 'external', 'E2b · 身份与下载', 'OAuth Token、产品 $value'),
        (42, 516, 222, 77, 'process', 'P2 · 三维场景', '局部 DEM 或椭球、显隐'),
        (322, 516, 216, 77, 'store', 'D3b · 派生影像登记', 'PNG / GeoTIFF / 清单'),
        (635, 516, 217, 77, 'process', 'P4.3 · 真彩处理', 'B04 / B03 / B02，SCL'),
        (954, 516, 205, 77, 'store', 'D3a · 已验证原件', 'SAFE ZIP 和源清单'),
    ], [
        edge([(252, 182), (322, 182)], '同意', (287, 168)),
        edge([(538, 168), (635, 168)], '候选', (587, 155)),
        edge([(852, 181), (954, 181)], '快览 ID', (901, 169), external=True),
        edge([(430, 143), (430, 119), (1058, 119), (1058, 143)], '外包矩形、日期 / 目录响应', (747, 116), external=True),
        edge([(744, 220), (744, 322)], '用户确认 UUID', (744, 260)),
        edge([(264, 361), (322, 361)], '密文', (292, 346)),
        edge([(538, 361), (635, 361)], 'Bearer', (586, 348)),
        edge([(538, 337), (565, 337), (565, 291), (1058, 291), (1058, 322)], '刷新与轮换', (794, 280), external=True),
        edge([(852, 361), (954, 361)], 'UUID / ZIP', (903, 346), external=True),
        edge([(852, 399), (852, 456), (1058, 456), (1058, 516)], '完整性通过后登记', (948, 445)),
        edge([(954, 554), (852, 554)], '校验后读取', (904, 541)),
        edge([(635, 554), (538, 554)], '真彩发布', (589, 541)),
        edge([(322, 554), (264, 554)], 'PNG', (292, 540)),
    ], '紫色虚线 = 外部请求/响应　·　黄色 = 本机持久化　·　Bearer 仅出现在后端链路', height=700)

    make('state-auth', 'D05', 'CDSE 认证状态转换', '状态轮询不发外部请求。已配置但暂无有效 Access Token 时，需要连接测试或已确认下载触发刷新。', [
        (43, 157, 225, 74, 'state', '未配置', 'unconfigured'),
        (376, 157, 225, 74, 'state', '未认证', 'unauthenticated'),
        (731, 157, 225, 74, 'state', '正在刷新', 'refreshing'),
        (731, 359, 225, 74, 'state', '已认证', 'authenticated'),
        (43, 515, 225, 74, 'problem', '配置错误', 'config_error'),
        (376, 515, 225, 74, 'problem', '需要重新授权', 'reauth_required'),
        (971, 515, 185, 74, 'problem', '服务暂不可用', 'unavailable'),
    ], [
        edge([(268, 192), (376, 192)], '本机导入', (323, 177)),
        edge([(601, 192), (731, 192)], '测试 / 下载', (666, 178)),
        edge([(844, 231), (844, 359)], '成功，缓存并保存轮换', (844, 292)),
        edge([(731, 390), (486, 390), (486, 231)], '期限或重启', (605, 375)),
        edge([(731, 213), (688, 213), (688, 465), (486, 465), (486, 515)], 'invalid_grant / 认证拒绝', (571, 452)),
        edge([(376, 547), (321, 547), (321, 245), (424, 245), (424, 231)], '重新导入', (321, 332)),
        edge([(731, 227), (646, 227), (646, 484), (150, 484), (150, 515)], '密文 / 客户端错误', (165, 471)),
        edge([(956, 192), (1062, 192), (1062, 515)], '网络 / 5xx', (1062, 301)),
        edge([(1012, 515), (1012, 254), (916, 254), (916, 231)], '到期后重试', (1012, 414)),
    ], '蓝 = 可继续的生命周期状态　·　红 = 恢复或重试所需状态', height=700)

    make('state-download', 'D06', 'Sentinel‑2 下载与处理状态转换', '上部浅绿节点是用户流程；蓝色和红色状态写入任务文件。处理任务另有 ID，原派生产品无需覆盖。', [
        (38, 143, 235, 72, 'process', '目录候选', '用户选择一景新产品'),
        (370, 143, 235, 72, 'process', '待明确确认', '预算、重复项与路径'),
        (743, 143, 235, 72, 'state', '排队 · queued', '写入新任务摘要'),
        (743, 290, 235, 72, 'state', '下载 · downloading', '取得 Bearer 后流式读写'),
        (370, 290, 235, 72, 'state', '校验 · verifying', '大小、哈希、ZIP、SAFE'),
        (38, 290, 235, 72, 'state', '已验证 · verified', '登记源 ZIP 和清单'),
        (38, 464, 235, 72, 'state', '处理 · processing', '另起任务，先排队'),
        (370, 464, 235, 72, 'state', '可用 · succeeded', '派生登记、地图和三维'),
        (743, 464, 414, 72, 'problem', '失败 / 取消 / 中断', 'failed · cancelled · interrupted'),
    ], [
        edge([(273, 179), (370, 179)], '本机预检', (319, 166)),
        edge([(605, 179), (743, 179)], '确认下载', (674, 166)),
        edge([(861, 215), (861, 290)], '到达队首', (861, 250)),
        edge([(743, 326), (605, 326)], '接收完整流', (674, 314)),
        edge([(370, 326), (273, 326)], '校验通过', (322, 314)),
        edge([(156, 362), (156, 464)], '开始处理', (156, 409)),
        edge([(273, 501), (370, 501)], '原子发布', (320, 488)),
        edge([(861, 362), (861, 464)], '下载异常 / 取消', (861, 411)),
        edge([(488, 362), (488, 421), (785, 421), (785, 464)], '完整性失败', (642, 408)),
        edge([(260, 536), (260, 573), (960, 573), (960, 536)], '处理异常 / 取消', (591, 560)),
        edge([(1093, 464), (1093, 178), (978, 178)], '用户重试，新任务', (1093, 302)),
    ], '绿 = 用户流程　·　蓝 = 正常持久化任务状态　·　红 = 异常或人工恢复状态', height=670)


if __name__ == '__main__':
    main()

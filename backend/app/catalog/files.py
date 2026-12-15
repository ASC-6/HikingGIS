"""Safe local publication of derived artifacts; no source data is overwritten."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Callable


def resolve_relative(root: Path, relative: str) -> Path:
    """Reject absolute paths, traversal and symlink escapes from the warehouse."""
    base = root.resolve(strict=True)
    item = Path(relative)
    if (item.is_absolute() or not item.parts or ':' in relative or '\\' in relative
            or any(p in ('.', '..') for p in item.parts)):
        raise ValueError('仓库路径必须是安全的相对路径')
    target = (base / item).resolve(strict=False)
    if not target.is_relative_to(base) or target == base:
        raise ValueError('仓库路径超出仓库范围')
    return target


def publish_bytes(root: Path, relative: str, data: bytes,
                  validate: Callable[[Path], None] | None = None) -> dict:
    """Validate a temporary file and atomically create a never-overwritten artifact.

    The caller registers the result in a database transaction and reconciles an
    unregistered published artifact after a crash. This function never deletes
    an existing artifact and does not claim filesystem/DB atomicity.
    """
    target = resolve_relative(root, relative)
    if target.exists():
        raise FileExistsError('目标文件已存在，拒绝覆盖')
    target.parent.mkdir(parents=True, exist_ok=True)
    # Resolve again after creation to detect existing symlink escapes.
    target = resolve_relative(root, relative)
    digest = hashlib.sha256(data).hexdigest()
    name = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.hikinggis-', suffix='.tmp', delete=False) as tmp:
            name = Path(tmp.name)
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
        if validate:
            validate(name)
        if hashlib.sha256(name.read_bytes()).hexdigest() != digest:
            raise ValueError('发布前文件校验失败')
        # Hard-link creation is atomic and fails if target already exists.
        os.link(name, target)
        return {'relative_path': Path(relative).as_posix(), 'size_bytes': len(data), 'sha256': digest}
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def _recovery_event(root: Path, relative: str, stage: str, error: Exception) -> None:
    """Append a local recovery marker; do not leak exception text or coordinates."""
    log = resolve_relative(root, '.hikinggis-recovery.jsonl')
    entry = {'path': relative, 'stage': stage, 'error_type': type(error).__name__}
    data = (json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n').encode('utf-8')
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        with os.fdopen(fd, 'ab') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except BaseException:
        raise


def publish_product(root: Path, relative: str, data: bytes, metadata: dict,
                    register: Callable[[dict], None],
                    validate: Callable[[Path], None] | None = None) -> dict:
    """Publish an immutable product and manifest, then invoke transactional registration.

    The callback owns its database transaction. If publication succeeds and
    registration fails, both files remain in place and a local recovery marker
    is appended; no automatic deletion or false atomicity claim is made.
    Metadata must already describe verified input provenance and height units.
    """
    required = ('kind', 'horizontal_crs', 'vertical_datum', 'unit', 'source_sha256')
    if (not isinstance(metadata, dict)
            or any(not isinstance(metadata.get(k), str) or not metadata[k].strip() for k in required)
            or metadata['unit'] != 'm'
            or not re.fullmatch(r'[0-9a-f]{64}', metadata['source_sha256'])
            or 'nodata' not in metadata):
        raise ValueError('产品元数据缺少来源、坐标系、垂直基准或 NoData 信息')
    try:
        json.dumps(metadata, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError('产品元数据无法序列化') from exc
    target = resolve_relative(root, relative)
    manifest_relative = relative + '.manifest.json'
    manifest_target = resolve_relative(root, manifest_relative)
    if target.exists() or manifest_target.exists():
        raise FileExistsError('目标文件或清单已存在，拒绝覆盖')
    published = False
    stage = 'product'
    try:
        item = publish_bytes(root, relative, data, validate)
        published = True
        stage = 'manifest'
        manifest = {'schema': 1, 'artifact': item, 'metadata': dict(metadata)}
        payload = json.dumps(manifest, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':'), allow_nan=False).encode('utf-8')
        publish_bytes(root, manifest_relative, payload)
        stage = 'registration'
        register(manifest)
        return manifest
    except Exception as exc:
        if published:
            try:
                _recovery_event(root, relative, stage, exc)
            except OSError:
                # The preserved files themselves remain discoverable by reconciliation.
                pass
        raise


def reconcile_products(root: Path, records: list[dict], product_dir: str) -> dict:
    """Read-only comparison of DB records to one managed product directory.

    Each record must contain ``relative_path`` and ``sha256``. The scan reports
    missing, changed and unregistered files, leaving every file untouched.
    """
    directory = resolve_relative(root, product_dir)
    if directory.exists() and not directory.is_dir():
        raise ValueError('产品扫描路径不是目录')
    expected = {}
    for row in records:
        rel, digest = row.get('relative_path'), row.get('sha256')
        if not isinstance(rel, str) or not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('目录记录路径或哈希无效')
        item = resolve_relative(root, rel)
        if not item.is_relative_to(directory) or rel in expected:
            raise ValueError('目录记录重复或不在产品目录内')
        expected[rel] = (item, digest)
    missing, changed, unregistered = [], [], []
    manifest_missing, manifest_invalid, manifest_orphan = [], [], []
    for rel, (item, digest) in expected.items():
        if not item.is_file():
            missing.append(rel)
        else:
            with item.open('rb') as stream:
                if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
                    changed.append(rel)
        manifest = resolve_relative(root, rel + '.manifest.json')
        if not manifest.is_file():
            manifest_missing.append(rel)
        else:
            try:
                payload = json.loads(manifest.read_text(encoding='utf-8'))
                # Earlier DEM-grid PoC manifests use a flat artifact filename;
                # later safe-publication manifests use a structured artifact.
                structured = (payload.get('schema') == 1 and isinstance(payload.get('artifact'), dict)
                              and payload['artifact'].get('relative_path') == rel
                              and payload['artifact'].get('sha256') == digest)
                flat_grid = (payload.get('format') == 'hikinggis-dem-grid-v1'
                             and payload.get('artifact') == item.name and payload.get('sha256') == digest)
                if not (structured or flat_grid):
                    raise ValueError('清单与记录不一致')
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                manifest_invalid.append(rel)
    if directory.exists():
        for item in directory.rglob('*'):
            parts = item.relative_to(directory).parts
            # The route/product cache is an index, not a DEM artifact. Leave
            # unrelated files (including unregistered PoC meshes) visible.
            cache_index = (len(parts) >= 3 and parts[0] == 'cache'
                           and parts[1] in ('product-index', 'tile-index'))
            if (not item.is_file() or item.name.startswith('.hikinggis-')
                    or item.name.endswith('.tmp') or cache_index):
                continue
            resolved = item.resolve()
            if not resolved.is_relative_to(directory):
                raise ValueError('产品目录包含指向外部的链接')
            rel = item.relative_to(root.resolve()).as_posix()
            if rel.endswith('.manifest.json'):
                artifact_rel = rel.removesuffix('.manifest.json')
                if not resolve_relative(root, artifact_rel).is_file():
                    manifest_orphan.append(rel)
                continue
            if rel not in expected:
                unregistered.append(rel)
    return {'missing': sorted(missing), 'hash_mismatch': sorted(changed),
            'unregistered': sorted(unregistered), 'manifest_missing': sorted(manifest_missing),
            'manifest_invalid': sorted(manifest_invalid), 'manifest_orphan': sorted(manifest_orphan)}

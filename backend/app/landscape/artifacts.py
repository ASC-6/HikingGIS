"""Explicit local publication of landscape outputs with catalogue provenance."""
import hashlib
import json
from uuid import uuid4

from app.catalog.files import publish_bytes, resolve_relative


def save_artifact(conn, root, *, kind, dataset_id, payload, suffix, provenance):
    artifact_id = f'landscape-{uuid4().hex}'
    relative = f'data/exports/landscape/{artifact_id}/result.{suffix}'
    data = publish_bytes(root, relative, payload)
    manifest = {'schema': 1, 'artifact_id': artifact_id, 'kind': kind, 'dataset_id': dataset_id,
                'output': data, 'provenance': provenance}
    encoded = json.dumps(manifest, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')
    publish_bytes(root, relative + '.manifest.json', encoded)
    with conn:
        conn.execute('BEGIN IMMEDIATE')
        conn.execute('''CREATE TABLE IF NOT EXISTS landscape_artifacts (
            artifact_id TEXT PRIMARY KEY, kind TEXT NOT NULL,
            dataset_id TEXT NOT NULL REFERENCES dem_datasets(dataset_id),
            relative_path TEXT NOT NULL UNIQUE, sha256 TEXT NOT NULL, manifest_sha256 TEXT NOT NULL,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)''')
        conn.execute('INSERT INTO landscape_artifacts VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)',
                     (artifact_id, kind, dataset_id, relative, data['sha256'], hashlib.sha256(encoded).hexdigest()))
        conn.execute("INSERT INTO catalog_audit(action,object_type,object_id) VALUES('register','landscape',?)",
                     (artifact_id,))
    return {'artifact_id': artifact_id, 'sha256': data['sha256'], 'persisted': True}


def list_artifacts(conn, root):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='landscape_artifacts'").fetchone():
        return []
    rows = conn.execute('SELECT artifact_id,kind,dataset_id,relative_path,sha256,manifest_sha256,created_at '
                        'FROM landscape_artifacts ORDER BY created_at DESC, artifact_id')
    results = []
    for artifact_id, kind, dataset_id, relative, digest, manifest_digest, created_at in rows:
        status = 'ready'
        try:
            for name, expected in ((relative, digest), (relative + '.manifest.json', manifest_digest)):
                with resolve_relative(root, name).open('rb') as stream:
                    if hashlib.file_digest(stream, 'sha256').hexdigest() != expected:
                        status = 'hash_mismatch'
                        break
        except (OSError, ValueError):
            status = 'missing'
        results.append({'artifact_id': artifact_id, 'kind': kind, 'dataset_id': dataset_id,
                        'sha256': digest, 'created_at': created_at, 'status': status})
    return results


def read_artifact(conn, root, artifact_id):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='landscape_artifacts'").fetchone():
        raise KeyError(artifact_id)
    row = conn.execute('SELECT kind,relative_path,sha256,manifest_sha256 FROM landscape_artifacts WHERE artifact_id=?',
                       (artifact_id,)).fetchone()
    if row is None:
        raise KeyError(artifact_id)
    kind, relative, digest, manifest_digest = row
    suffix = 'json' if kind == 'corridor' else 'tif'
    if relative != f'data/exports/landscape/{artifact_id}/result.{suffix}':
        raise ValueError('成果路径无效')
    data = resolve_relative(root, relative).read_bytes()
    manifest = resolve_relative(root, relative + '.manifest.json').read_bytes()
    if hashlib.sha256(data).hexdigest() != digest or hashlib.sha256(manifest).hexdigest() != manifest_digest:
        raise ValueError('成果哈希不一致')
    return data, suffix, manifest

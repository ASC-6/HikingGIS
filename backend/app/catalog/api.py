"""Local spatial catalogue controls; creation is explicit, never automatic."""
import hashlib
import json
import logging
import sqlite3
from pathlib import Path
from traceback import extract_tb
from urllib.parse import urlsplit
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from rasterio.errors import RasterioError

from app.landscape.capabilities import inspect_landscape_capabilities
from .footprints import dataset_dependencies, delete_dataset, get_dataset, list_datasets, update_dataset_label
from .files import reconcile_products, resolve_relative
from .ingest import register_existing_dem
from .repository import add_source, list_sources
from .recovery import assess_unfinished_jobs
from .imagery import ImageryCatalog
from .store import CatalogSchemaError, catalog_schema_version, connect_catalog, create_catalog
from .products import (create_job, get_job, get_product, get_tin, job_events, list_jobs,
                       list_products, list_tins, product_dependencies, register_mesh,
                       recover_mesh, register_tin, remove_product, retry_verification_job, run_verification_job,
                       transition_job, verify_product)

router = APIRouter(prefix='/api/catalog', tags=['catalog'])
CATALOG_PATH = Path(__file__).resolve().parents[3] / 'data' / 'catalog' / 'hikinggis.gpkg'
PROJECT_ROOT = Path(__file__).resolve().parents[3]
logger = logging.getLogger(__name__)


class DatasetRename(BaseModel):
    label: str = Field(min_length=1, max_length=200)


class ConfirmRemoval(BaseModel):
    confirmed: bool = False


class SourceRegistration(BaseModel):
    source_id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    license: str = Field(min_length=1, max_length=500)
    url: str | None = None
    attribution: str | None = None
    version: str | None = None
    acquired_on: str | None = None
    restrictions: str | None = None


class DemRegistration(BaseModel):
    source_id: str = Field(min_length=1, max_length=100)
    relative_path: str = Field(min_length=1, max_length=500)
    vertical_datum: str = Field(min_length=1, max_length=200)
    resolution_m: float = Field(gt=0, le=100000)


class ProductRegistration(BaseModel):
    product_id: str = Field(min_length=1, max_length=100)
    dataset_id: str = Field(min_length=1, max_length=100)
    relative_path: str = Field(min_length=1, max_length=500)
    product_version: str = Field(min_length=1, max_length=100)


class ProductRecovery(ProductRegistration):
    confirmed: bool = Field(default=False, strict=True)


class TinRegistration(BaseModel):
    tin_id: str = Field(min_length=1, max_length=100)
    dataset_id: str = Field(min_length=1, max_length=100)
    relative_path: str = Field(min_length=1, max_length=500)


class JobRegistration(BaseModel):
    job_id: str = Field(min_length=1, max_length=100)
    parameters: dict = Field(default_factory=dict)
    route_id: str | None = None


class ProductVerificationJob(BaseModel):
    job_id: str = Field(min_length=1, max_length=100)
    product_id: str = Field(min_length=1, max_length=100)


class VerificationRetry(BaseModel):
    job_id: str = Field(min_length=1, max_length=100)
    confirmed: bool = Field(default=False, strict=True)


class JobTransition(BaseModel):
    status: str = Field(min_length=1, max_length=30)
    progress: float | None = None
    error_message: str | None = None
    output_product_id: str | None = None


def _catalog_error(exc: Exception, *, operation: str = 'query') -> HTTPException:
    sqlite_code = getattr(exc, 'sqlite_errorcode', 0) & 255
    status, headers = 409, None
    if isinstance(exc, CatalogSchemaError):
        code, message = 'CATALOG_SCHEMA_UNSUPPORTED', '空间目录版本不兼容，请检查原有目录版本。'
    elif sqlite_code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        status, headers = 503, {'Retry-After': '1'}
        code, message = 'CATALOG_BUSY', '空间目录暂被占用，稍后可重试。'
    elif sqlite_code == sqlite3.SQLITE_READONLY:
        code, message = 'CATALOG_READ_ONLY', 'GeoPackage 当前只读，请核对该文件的写入权限。'
    elif isinstance(exc, PermissionError) or sqlite_code == sqlite3.SQLITE_PERM:
        code, message = 'CATALOG_INACCESSIBLE', '空间目录访问被拒绝，请核对 GeoPackage 文件对当前账户的权限。'
    elif sqlite_code == sqlite3.SQLITE_CANTOPEN:
        code, message = 'CATALOG_OPEN_FAILED', 'SQLite 无法打开 GeoPackage，请核对文件访问权限及 SQLite 日志文件。'
    elif isinstance(exc, OSError) or sqlite_code == sqlite3.SQLITE_IOERR:
        code, message = 'CATALOG_IO_ERROR', '读取空间目录时发生文件系统错误，请检查磁盘和日志。'
    else:
        code, message = 'CATALOG_INVALID', '空间目录文件损坏、格式无效或结构不完整。'
    details = {'operation': operation, 'path': 'data/catalog/hikinggis.gpkg', 'exception': type(exc).__name__}
    for key in ('errno', 'winerror', 'sqlite_errorcode', 'sqlite_errorname'):
        value = getattr(exc, key, None)
        if value is not None:
            details[key] = value
    if code != 'CATALOG_BUSY':
        frames = [f'{Path(frame.filename).name}:{frame.lineno}:{frame.name}' for frame in extract_tb(exc.__traceback__)]
        logger.warning('catalog %s %s stack=%s', code, details, ' > '.join(frames))
    return HTTPException(status, detail={'code': code, 'message': message, 'details': details}, headers=headers)


def _connection(*, timeout: float = 5.0, read_only: bool = False):
    operation = 'stat'
    try:
        CATALOG_PATH.stat()
        operation = 'open_read_only' if read_only else 'open_read_write'
        return connect_catalog(CATALOG_PATH, timeout=timeout, read_only=read_only)
    except FileNotFoundError as exc:
        directory_exists = CATALOG_PATH.parent.is_dir()
        reason = 'file_missing' if directory_exists else 'directory_missing'
        message = 'GeoPackage 文件尚不存在，可手动创建。' if directory_exists else '空间目录所在文件夹尚不存在，可手动创建。'
        raise HTTPException(404, detail={'code': 'CATALOG_MISSING', 'message': message, 'details': {'reason': reason}}) from exc
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise _catalog_error(exc, operation=operation) from exc


@router.get('/status')
def catalog_status():
    try:
        conn = _connection(timeout=.25, read_only=True)
        try:
            count = conn.execute('SELECT count(*) FROM dem_datasets').fetchone()[0]
            version = catalog_schema_version(conn)
        finally:
            conn.close()
        return {'available': True, 'schema_version': version, 'dem_count': count}
    except HTTPException as exc:
        if exc.status_code == 404 and exc.detail['code'] == 'CATALOG_MISSING':
            return {'available': False, 'message': exc.detail['message'], 'reason': exc.detail['details']['reason']}
        raise
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise _catalog_error(exc) from exc


def imagery_catalog():
    return ImageryCatalog(PROJECT_ROOT, CATALOG_PATH)


@router.get('/imagery')
def catalog_imagery():
    return {'products': imagery_catalog().list()}


@router.get('/imagery/{product_id}')
def catalog_imagery_product(product_id: str):
    index = imagery_catalog()
    return index.display(index.row(product_id))


@router.post('/create', status_code=201)
def catalog_create():
    try:
        CATALOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        create_catalog(CATALOG_PATH)
    except FileExistsError as exc:
        raise HTTPException(409, detail={'code': 'CATALOG_EXISTS', 'message': '空间目录已存在，未覆盖', 'details': {}}) from exc
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise HTTPException(500, detail={'code': 'CATALOG_CREATE_FAILED', 'message': '空间目录创建失败，请检查本地目录权限', 'details': {}}) from exc
    return {'created': True, 'message': '已创建本地空间目录。'}


@router.get('/datasets')
def catalog_datasets(landscape_capabilities: bool = False):
    conn = _connection()
    try:
        datasets = list_datasets(conn)
    finally:
        conn.close()
    if landscape_capabilities:
        for dataset in datasets:
            dataset['landscape_capabilities'] = inspect_landscape_capabilities(PROJECT_ROOT, dataset)
    return {'datasets': datasets}


@router.get('/sources')
def catalog_sources():
    conn = _connection()
    try:
        return {'sources': list_sources(conn)}
    finally:
        conn.close()


@router.post('/sources', status_code=201)
def catalog_add_source(request: SourceRegistration):
    if request.url:
        url = urlsplit(request.url)
        if url.scheme not in ('https', 'http') or not url.netloc or url.username or url.password or url.query or url.fragment:
            raise HTTPException(422, detail={'code': 'INVALID_SOURCE_URL', 'message': '来源网址必须是不含凭据和参数的公开地址', 'details': {}})
    conn = _connection()
    try:
        add_source(conn, source_id=request.source_id, name=request.name, license=request.license,
                   url=request.url, attribution=request.attribution, version=request.version,
                   acquired_on=request.acquired_on, restrictions=request.restrictions)
        return {'source_id': request.source_id}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'SOURCE_REGISTRATION_FAILED', 'message': '数据源无效或已存在', 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/datasets/register', status_code=201)
def catalog_register_dataset(request: DemRegistration):
    relative = request.relative_path.replace('\\', '/')
    try:
        candidate = resolve_relative(PROJECT_ROOT, relative)
        allowed = [(PROJECT_ROOT / 'data/dem').resolve(), (PROJECT_ROOT / 'data/terrain/sources').resolve()]
        valid_path = any(candidate.is_relative_to(directory) and candidate != directory for directory in allowed)
    except (OSError, ValueError):
        valid_path = False
    if not valid_path:
        raise HTTPException(422, detail={'code': 'INVALID_DEM_PATH', 'message': '仅支持项目本地 DEM 数据目录', 'details': {}})
    conn = _connection()
    try:
        return register_existing_dem(conn, root=PROJECT_ROOT, relative_path=relative,
                                     dataset_id=str(uuid4()), source_id=request.source_id,
                                     vertical_datum=request.vertical_datum, resolution_m=request.resolution_m)
    except (ValueError, OSError, RasterioError, sqlite3.IntegrityError) as exc:
        raise HTTPException(422, detail={'code': 'DEM_REGISTRATION_FAILED', 'message': 'DEM 登记失败，请检查文件、数据源许可和基准信息', 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/datasets/{dataset_id}')
def catalog_dataset(dataset_id: str):
    conn = _connection()
    try:
        item = get_dataset(conn, dataset_id)
        if item is None:
            raise HTTPException(404, detail={'code': 'DATASET_MISSING', 'message': '数据集不存在', 'details': {}})
        return {'dataset': item, 'dependencies': dataset_dependencies(conn, dataset_id)}
    finally:
        conn.close()


@router.patch('/datasets/{dataset_id}')
def catalog_rename_dataset(dataset_id: str, request: DatasetRename):
    conn = _connection()
    try:
        update_dataset_label(conn, dataset_id, request.label)
        return {'dataset': get_dataset(conn, dataset_id)}
    except ValueError as exc:
        raise HTTPException(422, detail={'code': 'DATASET_UPDATE_FAILED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/datasets/{dataset_id}/remove-registration')
def catalog_remove_registration(dataset_id: str, request: ConfirmRemoval):
    conn = _connection()
    try:
        delete_dataset(conn, dataset_id, confirmed=request.confirmed)
        return {'removed': True, 'message': '登记已移除；源文件未删除。'}
    except ValueError as exc:
        raise HTTPException(409, detail={'code': 'DATASET_REMOVAL_BLOCKED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/products')
def catalog_products():
    conn = _connection()
    try:
        return {'products': list_products(conn)}
    finally:
        conn.close()


@router.post('/products/register', status_code=201)
def catalog_register_product(request: ProductRegistration):
    conn = _connection()
    try:
        return {'product': register_mesh(conn, PROJECT_ROOT, **request.model_dump())}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'PRODUCT_REGISTRATION_FAILED', 'message': str(exc), 'details': {}}) from exc
    except OSError as exc:
        raise HTTPException(409, detail={'code': 'PRODUCT_REGISTRATION_FAILED', 'message': '产品或源 DEM 文件读取失败', 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/products/recover-registration', status_code=201)
def catalog_recover_product(request: ProductRecovery):
    conn = _connection()
    try:
        product = recover_mesh(conn, PROJECT_ROOT, **request.model_dump())
        return {'product': product, 'message': '已恢复产品登记；源 DEM、产品和清单均未更改。'}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'PRODUCT_RECOVERY_FAILED', 'message': str(exc), 'details': {}}) from exc
    except OSError as exc:
        raise HTTPException(409, detail={'code': 'PRODUCT_RECOVERY_FAILED', 'message': '产品或源 DEM 文件读取失败', 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/products/{product_id}')
def catalog_product(product_id: str):
    conn = _connection()
    try:
        product = get_product(conn, product_id)
        if product is None:
            raise HTTPException(404, detail={'code': 'PRODUCT_MISSING', 'message': '地形产品不存在', 'details': {}})
        return {'product': product, 'dependencies': product_dependencies(conn, product_id)}
    finally:
        conn.close()


@router.get('/products/{product_id}/verify')
def catalog_verify_product(product_id: str):
    conn = _connection()
    try:
        try:
            result = verify_product(conn, PROJECT_ROOT, product_id)
            return {'valid': True, 'product_id': product_id, 'verification': result}
        except KeyError as exc:
            raise HTTPException(404, detail={'code': 'PRODUCT_MISSING', 'message': '地形产品不存在', 'details': {}}) from exc
        except ValueError as exc:
            return {'valid': False, 'product_id': product_id, 'message': str(exc)}
        except OSError:
            return {'valid': False, 'product_id': product_id, 'message': '产品或源 DEM 文件读取失败'}
    finally:
        conn.close()


@router.get('/products/{product_id}/mesh')
def catalog_product_mesh(product_id: str):
    conn = _connection()
    try:
        try:
            verified = verify_product(conn, PROJECT_ROOT, product_id)
            relative = conn.execute('SELECT relative_path FROM terrain_products WHERE product_id=?',
                                    (product_id,)).fetchone()[0]
            data = resolve_relative(PROJECT_ROOT, relative).read_bytes()
            if hashlib.sha256(data).hexdigest() != verified['sha256']:
                raise ValueError('产品在读取期间发生变化')
            return Response(content=data, media_type='application/json',
                            headers={'X-Product-SHA256': verified['sha256'], 'Cache-Control': 'no-store'})
        except KeyError as exc:
            raise HTTPException(404, detail={'code': 'PRODUCT_MISSING', 'message': '地形产品不存在', 'details': {}}) from exc
        except (ValueError, OSError) as exc:
            raise HTTPException(409, detail={'code': 'PRODUCT_INVALID', 'message': '产品校验失败或文件不可读取', 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/products/{product_id}/remove-registration')
def catalog_remove_product(product_id: str, request: ConfirmRemoval):
    conn = _connection()
    try:
        remove_product(conn, product_id, confirmed=request.confirmed)
        return {'removed': True, 'message': '产品登记已移除；文件未删除。'}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'PRODUCT_REMOVAL_BLOCKED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/tins')
def catalog_tins():
    conn = _connection()
    try:
        return {'tins': list_tins(conn)}
    finally:
        conn.close()


@router.post('/tins/register', status_code=201)
def catalog_register_tin(request: TinRegistration):
    conn = _connection()
    try:
        return {'tin': register_tin(conn, PROJECT_ROOT, **request.model_dump())}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'TIN_REGISTRATION_FAILED', 'message': str(exc), 'details': {}}) from exc
    except OSError as exc:
        raise HTTPException(409, detail={'code': 'TIN_REGISTRATION_FAILED', 'message': 'TIN 或源 DEM 文件读取失败', 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/tins/{tin_id}')
def catalog_tin(tin_id: str):
    conn = _connection()
    try:
        tin = get_tin(conn, tin_id)
        if tin is None:
            raise HTTPException(404, detail={'code': 'TIN_MISSING', 'message': 'TIN 登记不存在', 'details': {}})
        return {'tin': tin}
    finally:
        conn.close()


@router.get('/reconciliation')
def catalog_reconciliation():
    """Read-only check of local terrain files against product registrations."""
    conn = _connection()
    try:
        rows = conn.execute('''SELECT relative_path,sha256 FROM terrain_products
            WHERE relative_path IS NOT NULL AND sha256 IS NOT NULL''').fetchall()
        try:
            result = reconcile_products(PROJECT_ROOT, [{'relative_path': row[0], 'sha256': row[1]} for row in rows],
                                        'data/terrain')
            return {'reconciliation': result}
        except (ValueError, OSError) as exc:
            raise HTTPException(409, detail={'code': 'RECONCILIATION_FAILED', 'message': '地形文件对账失败，请检查目录', 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/jobs')
def catalog_jobs():
    conn = _connection()
    try:
        return {'jobs': list_jobs(conn)}
    finally:
        conn.close()


@router.get('/jobs/recovery')
def catalog_job_recovery():
    """Inspect unfinished work without assuming any process has stopped."""
    conn = _connection()
    try:
        return {'jobs': assess_unfinished_jobs(conn, PROJECT_ROOT)}
    except sqlite3.Error as exc:
        raise HTTPException(409, detail={'code': 'RECOVERY_INSPECTION_FAILED',
                                        'message': '无法检查未完成任务', 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/jobs', status_code=201)
def catalog_create_job(request: JobRegistration):
    conn = _connection()
    try:
        return {'job': create_job(conn, **request.model_dump())}
    except (ValueError, TypeError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'JOB_CREATE_FAILED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/jobs/verify-product', status_code=201)
def catalog_verify_product_job(request: ProductVerificationJob):
    """Run a real, synchronous integrity check and persist its outcome."""
    conn = _connection()
    try:
        return {'job': run_verification_job(conn, PROJECT_ROOT, **request.model_dump())}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'VERIFY_JOB_FAILED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.get('/jobs/{job_id}')
def catalog_job(job_id: str):
    conn = _connection()
    try:
        job = get_job(conn, job_id)
        if job is None:
            raise HTTPException(404, detail={'code': 'JOB_MISSING', 'message': '任务不存在', 'details': {}})
        return {'job': job}
    finally:
        conn.close()


@router.get('/jobs/{job_id}/events')
def catalog_job_events(job_id: str):
    conn = _connection()
    try:
        try:
            return {'events': job_events(conn, job_id)}
        except KeyError as exc:
            raise HTTPException(404, detail={'code': 'JOB_MISSING', 'message': '任务不存在', 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/jobs/{original_job_id}/retry-verification', status_code=201)
def catalog_retry_verification(original_job_id: str, request: VerificationRetry):
    conn = _connection()
    try:
        return {'job': retry_verification_job(conn, PROJECT_ROOT, original_job_id=original_job_id,
                                               job_id=request.job_id, confirmed=request.confirmed)}
    except (ValueError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'VERIFY_RETRY_FAILED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()


@router.post('/jobs/{job_id}/transition')
def catalog_transition_job(job_id: str, request: JobTransition):
    conn = _connection()
    try:
        job = get_job(conn, job_id)
        if job and json.loads(job['parameters_json']).get('kind') == 'build_dem_grid':
            raise ValueError('自动处理任务的状态只能由实际执行器修改')
        return {'job': transition_job(conn, job_id, **request.model_dump())}
    except (ValueError, AttributeError, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, detail={'code': 'JOB_TRANSITION_FAILED', 'message': str(exc), 'details': {}}) from exc
    finally:
        conn.close()

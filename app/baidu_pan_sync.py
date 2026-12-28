"""百度网盘同步：授权凭据、合同文件夹创建、定时/手动拉取资料生成待确认预览。

流程（只做 网盘 → ERP，本期不做 ERP → 网盘归档）：
  1. 网盘约定目录：<授权根目录>/<合同号>/；
  2. 扫描该目录的直接子文件，只处理 PDF / STEP 族 / zip / 7z；其它扩展名、超 200MB、
     文件夹名对不上合同号的都记入 sync_files（status=skipped）作为同步记录；
  3. 按「远端 path + md5」增量：已确认/已忽略/已跳过的同内容文件不再处理；
  4. 新文件下载进资料 inbox 目录、解包（如有）后复用现有「按订单型号匹配工单」规则，
     生成和原来压缩包上传完全同构的预览（status.json），等人工在资料弹窗确认；
  5. 一个合同同时只保留一个待确认批次，确认/取消前定时任务不会重复拉取该合同。
"""

from __future__ import annotations

import json
import logging
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app import baidu_pan, drawing_match, drawing_storage
from app.baidu_pan import PanError
from app.config import settings
from app.database import SessionLocal
from app.models.baidu_pan import BaiduPanAuth, BaiduPanPullBatch, BaiduPanSyncFile
from app.models.contract import Contract
from app.models.drawing import DrawingFile

log = logging.getLogger(__name__)

SYNC_LOCK_MINUTES = 30
# 只拉这几种：PDF、常见 STEP/3D 源文件、zip/7z 压缩包（图片/文档等一律跳过并记录）
PULL_SUPPORTED_EXTS = (
    drawing_storage.PDF_EXTS | drawing_storage.THREE_D_EXTS | {".zip", ".7z"}
)


# ---------------------------------------------------------------- 授权凭据
def get_auth(db: Session) -> BaiduPanAuth | None:
    return db.query(BaiduPanAuth).filter(BaiduPanAuth.id == 1).first()


def authorized_paths(auth: BaiduPanAuth | None) -> list[str]:
    if not auth:
        return []
    try:
        raw = json.loads(auth.paths_json or "[]")
    except ValueError:
        raw = []
    return baidu_pan._normalize_paths(raw)


def sync_root(auth: BaiduPanAuth) -> str:
    """同步根目录 = 授权目录列表里的第一个（授权时选的目录）。"""
    paths = authorized_paths(auth)
    return paths[0] if paths else "/"


def path_allowed(auth: BaiduPanAuth, path: str) -> bool:
    paths = authorized_paths(auth)
    if not paths:
        # 兼容个别没返回 authorized_paths 的老应用：交给百度接口自己拦
        return True
    p = (path or "/").rstrip("/") or "/"
    for root in paths:
        r = root.rstrip("/") or "/"
        if r == "/" or p == r or p.startswith(r + "/"):
            return True
    return False


def _join_path(root: str, name: str) -> str:
    r = (root or "/").rstrip("/")
    return f"{r}/{name}" if r else f"/{name}"


def save_auth_from_token(token_data: dict, actor: str = "") -> None:
    """授权回调成功后写入/更新单行授权表。"""
    now = datetime.now()
    with SessionLocal() as s:
        row = s.query(BaiduPanAuth).filter(BaiduPanAuth.id == 1).first()
        if not row:
            row = BaiduPanAuth(id=1)
            s.add(row)
        row.access_token = token_data.get("access_token") or ""
        row.refresh_token = token_data.get("refresh_token") or row.refresh_token or ""
        row.expires_at = now + timedelta(
            seconds=int(token_data.get("expires_in") or 30 * 86400)
        )
        if token_data.get("scope"):
            row.scope = str(token_data["scope"])[:200]
        paths = token_data.get("authorized_paths") or []
        if paths:
            row.paths_json = json.dumps(paths, ensure_ascii=False)
        row.authorized_by = (actor or "").strip()[:100]
        row.authorized_at = now
        row.last_error = ""
        # 重新授权后清掉上一轮失败时间与残留锁：worker 很快就能按新授权再拉一次
        row.last_sync_at = None
        row.sync_lock_until = None
        s.commit()


def _refresh_locked(stale_token: str | None) -> str:
    """串行刷新 token（行锁）：refresh_token 是一次性的，并发刷新会互相作废。"""
    with SessionLocal() as s:
        row = (
            s.query(BaiduPanAuth)
            .filter(BaiduPanAuth.id == 1)
            .with_for_update()
            .first()
        )
        if not row:
            raise PanError("尚未授权百度网盘，请先在合同管理页点「授权」")
        now = datetime.now()
        fresh = bool(
            row.access_token
            and row.expires_at
            and row.expires_at > now + timedelta(hours=1)
        )
        if fresh and (stale_token is None or row.access_token != stale_token):
            return row.access_token
        if not row.refresh_token:
            row.access_token = ""
            row.expires_at = None
            row.last_error = "授权已失效，请重新授权"
            s.commit()
            raise PanError(row.last_error)
        try:
            data = baidu_pan.refresh_access_token(row.refresh_token)
        except PanError as exc:
            row.access_token = ""
            row.refresh_token = ""
            row.expires_at = None
            row.last_error = f"授权已失效，请重新授权（{str(exc)[:120]}）"
            s.commit()
            raise PanError(row.last_error) from exc
        row.access_token = data["access_token"]
        # 旧的 refresh_token 已作废，必须先落库新值再返回
        row.refresh_token = data.get("refresh_token") or row.refresh_token
        row.expires_at = now + timedelta(seconds=int(data.get("expires_in") or 30 * 86400))
        if data.get("scope"):
            row.scope = data["scope"][:200]
        if data.get("authorized_paths"):
            row.paths_json = json.dumps(data["authorized_paths"], ensure_ascii=False)
        row.last_error = ""
        s.commit()
        return row.access_token


def ensure_access_token() -> str:
    now = datetime.now()
    with SessionLocal() as s:
        row = s.query(BaiduPanAuth).filter(BaiduPanAuth.id == 1).first()
        if not row:
            raise PanError("尚未授权百度网盘，请先在合同管理页点「授权」")
        if row.access_token and row.expires_at and row.expires_at > now + timedelta(hours=1):
            return row.access_token
        if not row.refresh_token:
            raise PanError("百度网盘授权已失效，请重新授权")
    return _refresh_locked(None)


def with_token(fn):
    """带 token 调用百度接口；遇到 token 失效先刷新一次再重试。"""
    token = ensure_access_token()
    try:
        return fn(token)
    except PanError as exc:
        if not exc.token_invalid:
            raise
        new_token = _refresh_locked(token)
        return fn(new_token)


# ---------------------------------------------------------------- 同步互斥锁
def _acquire_sync_lock() -> bool:
    now = datetime.now()
    with SessionLocal() as s:
        if not s.query(BaiduPanAuth).filter(BaiduPanAuth.id == 1).first():
            return False
        n = (
            s.query(BaiduPanAuth)
            .filter(
                BaiduPanAuth.id == 1,
                or_(
                    BaiduPanAuth.sync_lock_until.is_(None),
                    BaiduPanAuth.sync_lock_until < now,
                ),
            )
            .update(
                {"sync_lock_until": now + timedelta(minutes=SYNC_LOCK_MINUTES)},
                synchronize_session=False,
            )
        )
        s.commit()
        return n == 1


def _release_sync_lock() -> None:
    try:
        with SessionLocal() as s:
            s.query(BaiduPanAuth).filter(BaiduPanAuth.id == 1).update(
                {"sync_lock_until": None}, synchronize_session=False
            )
            s.commit()
    except Exception:  # noqa: BLE001
        log.exception("释放百度网盘同步锁失败")


# ---------------------------------------------------------------- 状态与列表
def get_status(db: Session) -> dict:
    auth = get_auth(db)
    paths = authorized_paths(auth)
    authorized = bool(auth and auth.refresh_token and auth.access_token)
    pending = (
        db.query(BaiduPanPullBatch)
        .filter(BaiduPanPullBatch.status == "preview")
        .count()
    )
    now = datetime.now()
    return {
        "enabled": bool(settings.baidu_pan_enabled),
        "configured": baidu_pan.configured(),
        "authorized": authorized,
        "root_path": paths[0] if paths else "",
        "authorized_paths": paths,
        "expires_at": auth.expires_at.isoformat() if auth and auth.expires_at else "",
        "scope": auth.scope if auth else "",
        "authorized_by": auth.authorized_by if auth else "",
        "authorized_at": auth.authorized_at.isoformat() if auth and auth.authorized_at else "",
        "last_error": auth.last_error if auth else "",
        "last_sync_at": auth.last_sync_at.isoformat() if auth and auth.last_sync_at else "",
        "last_sync_summary": auth.last_sync_summary if auth else "",
        "sync_interval_minutes": int(settings.baidu_pan_sync_interval_minutes or 60),
        "syncing": bool(auth and auth.sync_lock_until and auth.sync_lock_until > now),
        "pending_count": pending,
    }


def list_pending_batches(db: Session, contract_id: str | None = None) -> list[dict]:
    q = db.query(BaiduPanPullBatch).filter(BaiduPanPullBatch.status == "preview")
    if contract_id:
        q = q.filter(BaiduPanPullBatch.contract_id == contract_id)
    rows = q.order_by(BaiduPanPullBatch.id.desc()).all()
    out: list[dict] = []
    for r in rows:
        box = drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / r.upload_id / "files"
        if not box.exists():
            mark_batch_status(r.upload_id, "ignored", "临时文件已过期")
            continue
        contract = db.query(Contract).filter(Contract.id == r.contract_id).first()
        out.append({
            "id": r.id,
            "contract_id": r.contract_id,
            "purchase_no": contract.purchase_no if contract else "",
            "upload_id": r.upload_id,
            "file_count": r.file_count,
            "folder_path": r.folder_path,
            "created_at": r.created_at.isoformat() if r.created_at else "",
        })
    return out


def get_pending_for_contract(db: Session, contract_id: str) -> dict | None:
    items = list_pending_batches(db, contract_id)
    if not items:
        return None
    r = items[0]
    # 预览状态内容直接读 inbox 里的 status.json（与上传流程同构）
    status_file = (
        drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / r["upload_id"] / "status.json"
    )
    try:
        payload = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    payload.setdefault("upload_id", r["upload_id"])
    payload.setdefault("batch_id", r["id"])
    payload["source"] = "baidu_pan"
    return payload


def list_sync_records(db: Session, limit: int = 100) -> list[dict]:
    rows = (
        db.query(BaiduPanSyncFile)
        .order_by(BaiduPanSyncFile.updated_at.desc(), BaiduPanSyncFile.id.desc())
        .limit(max(1, min(limit, 500)))
        .all()
    )
    return [
        {
            "id": r.id,
            "contract_id": r.contract_id,
            "folder_path": r.folder_path,
            "remote_path": r.remote_path,
            "file_name": r.file_name,
            "md5": r.md5,
            "size": r.size,
            "status": r.status,
            "reason": r.reason,
            "updated_at": r.updated_at.isoformat() if r.updated_at else "",
        }
        for r in rows
    ]


def mark_batch_status(upload_id: str, status: str, note: str = "") -> None:
    """资料确认/取消时回写批次及文件台账状态（confirmed / ignored）。"""
    if not upload_id:
        return
    try:
        with SessionLocal() as s:
            batch = (
                s.query(BaiduPanPullBatch)
                .filter(BaiduPanPullBatch.upload_id == upload_id)
                .first()
            )
            if not batch:
                return
            now = datetime.now()
            batch.status = status
            batch.note = (note or "")[:300]
            batch.finished_at = now
            if status in ("confirmed", "ignored"):
                s.query(BaiduPanSyncFile).filter(
                    BaiduPanSyncFile.batch_id == batch.id
                ).update(
                    {"status": status, "updated_at": now},
                    synchronize_session=False,
                )
            s.commit()
    except Exception:  # noqa: BLE001 - 回写台账失败不影响资料确认本身
        log.exception("更新百度网盘批次状态失败 upload_id=%s status=%s", upload_id, status)


# ---------------------------------------------------------------- 合同文件夹自动创建
def ensure_contract_folder(
    contract_id: str, *, db: Session | None = None
) -> tuple[bool, str]:
    """在授权根目录下创建 <合同号> 文件夹（幂等）。"""
    if not settings.baidu_pan_enabled:
        return False, "百度网盘功能暂未开放（API 权限审批中）"
    if not baidu_pan.configured():
        return False, "未配置百度网盘应用"
    s = db or SessionLocal()
    own = db is None
    try:
        if own:
            s.info["is_test"] = False
        auth = get_auth(s)
        if not auth or not auth.refresh_token:
            return False, "未授权百度网盘"
        root = sync_root(auth)
        path = _join_path(root, contract_id)
        if not path_allowed(auth, path):
            return False, "合同目录不在授权目录范围内"
        created = with_token(lambda tok: baidu_pan.create_folder(tok, path))
        return True, ("已创建" if created else "已存在")
    except PanError as exc:
        log.warning("创建百度网盘合同文件夹失败 contract=%s: %s", contract_id, exc)
        return False, str(exc)
    except Exception as exc:  # noqa: BLE001 - 后台任务绝不能把异常抛回业务
        log.exception("创建百度网盘合同文件夹异常 contract=%s", contract_id)
        return False, str(exc)[:200]
    finally:
        if own:
            s.close()


def ensure_contract_folder_bg(contract_id: str) -> None:
    """合同导入后的后台任务：未配置/未授权时静默跳过，不影响导入。"""
    ok, msg = ensure_contract_folder(contract_id)
    log.info("百度网盘合同目录 %s：%s（%s）", contract_id, "成功" if ok else "跳过", msg)


# ---------------------------------------------------------------- 拉取同步
def _unique_name(folder: Path, name: str) -> str:
    target = folder / name
    if not target.exists():
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    for i in range(1, 1000):
        cand = f"{stem}_{i}{suffix}"
        if not (folder / cand).exists():
            return cand
    return f"{stem}_{uuid.uuid4().hex[:6]}{suffix}"


def _upsert_skipped(
    db: Session, *, contract_id: str, folder_path: str, remote_path: str,
    file_name: str, md5: str, size: int, reason: str,
) -> None:
    row = (
        db.query(BaiduPanSyncFile)
        .filter(BaiduPanSyncFile.remote_path == remote_path)
        .first()
    )
    now = datetime.now()
    if not row:
        row = BaiduPanSyncFile(remote_path=remote_path)
        db.add(row)
    row.contract_id = contract_id
    row.folder_path = folder_path
    row.file_name = file_name
    row.md5 = md5
    row.size = size
    row.status = "skipped"
    row.reason = reason[:300]
    row.updated_at = now
    db.flush()


def _remote_md5(entry: dict) -> str:
    md5 = str(entry.get("md5") or "").strip()
    if md5:
        return md5
    size = int(entry.get("size") or 0)
    mtime = entry.get("server_mtime") or entry.get("local_mtime") or ""
    return f"size:{size}:mtime:{mtime}"


def _download_one(token: str, entry: dict, dest: Path) -> int:
    fs_id = entry.get("fs_id")
    if fs_id is None:
        raise PanError("网盘条目缺少 fs_id，无法下载")
    dlink = baidu_pan.get_dlink(token, int(fs_id), str(entry.get("path") or ""))
    return baidu_pan.download_file(
        token, dlink, dest, drawing_storage.MAX_ARCHIVE_BYTES
    )


def _existing_drawing_names(db: Session, contract_id: str) -> set[str]:
    rows = (
        db.query(DrawingFile.original_name)
        .filter(
            DrawingFile.contract_id == contract_id,
            DrawingFile.is_test.is_(False),
        )
        .all()
    )
    return {str(r[0] or "") for r in rows if r[0]}


def _build_preview_payload(
    db: Session, contract: Contract, upload_id: str, batch_id: int,
    files: list[dict], warnings: list[str],
) -> dict:
    # 匹配口径与普通压缩包上传完全同源（按订单型号匹配文件名）
    from app.routers.drawings import _contract_items, _existing_counts

    items = _contract_items(db, contract.id)
    existing = _existing_counts(db, contract.id, items)
    matches = drawing_match.match_files(items, files, existing)
    existing_names = _existing_drawing_names(db, contract.id)

    out_items = []
    for m in matches:
        duplicate = bool(m.get("original_name") in existing_names)
        conflict = bool(m.get("conflict")) or duplicate
        reason = m.get("reason") or ""
        if duplicate:
            extra = "；" + reason if reason else ""
            reason = f"合同中已存在同名资料，确认后覆盖旧资料{extra}"
        out_items.append({
            "rel_name": m["rel_name"],
            "original_name": m["original_name"],
            "kind": m["kind"],
            "size": m["size"],
            "hint_seq": m.get("hint_seq"),
            "suggested_order_id": m.get("suggested_order_id") or "",
            "suggested_seq": m.get("suggested_seq") or 0,
            "match_by": m.get("match_by") or "none",
            "conflict": conflict,
            "duplicate": duplicate,
            "reason": reason,
        })
    return {
        "status": "done",
        "upload_id": upload_id,
        "batch_id": batch_id,
        "contract_id": contract.id,
        "source": "baidu_pan",
        "oss_uploaded": True,
        "oss_message": "",
        "archive_size": 0,
        "orders": [
            {"order_id": i["order_id"], "seq": i["seq"], "model": i["model"]}
            for i in items if i["order_id"]
        ],
        "items": out_items,
        "warnings": warnings,
    }


def _make_batch(
    db: Session, contract: Contract, folder_path: str,
    to_download: list[dict], result: dict,
) -> bool:
    upload_id = str(uuid.uuid4())
    box = drawing_storage.inbox_dir(upload_id)
    files_dir = box / "files"
    dl_dir = box / "_downloads"
    files_dir.mkdir(parents=True, exist_ok=True)
    dl_dir.mkdir(parents=True, exist_ok=True)
    warnings: list[str] = []
    accepted: list[BaiduPanSyncFile] = []
    try:
        for item in to_download:
            entry = item["entry"]
            name = item["name"]
            md5 = item["md5"]
            size = item["size"]
            row: BaiduPanSyncFile = item["row"]

            dest_name = drawing_storage.safe_name(name)
            dest = dl_dir / dest_name
            if dest.exists():
                dest = dl_dir / _unique_name(dl_dir, dest_name)
            try:
                with_token(lambda tok: _download_one(tok, entry, dest))
            except Exception as exc:  # noqa: BLE001 - 单个文件失败不影响同批其它文件
                row.contract_id = contract.id
                row.folder_path = folder_path
                row.file_name = name
                row.md5 = md5
                row.size = size
                row.status = "failed"
                row.reason = f"下载失败：{exc}"[:300]
                row.batch_id = None
                row.updated_at = datetime.now()
                db.add(row)
                db.commit()
                result["files_failed"] += 1
                result["errors"].append(f"{contract.id}/{name}：下载失败（{str(exc)[:100]}）")
                continue

            ext = Path(name).suffix.lower()
            if ext in {".zip", ".7z"}:
                try:
                    archive = drawing_storage.normalize_archive(dest)
                    drawing_storage.unpack_archive(archive, files_dir)
                except Exception as exc:  # noqa: BLE001
                    row.contract_id = contract.id
                    row.folder_path = folder_path
                    row.file_name = name
                    row.md5 = md5
                    row.size = size
                    row.status = "failed"
                    row.reason = f"解包失败：{exc}"[:300]
                    row.batch_id = None
                    row.updated_at = datetime.now()
                    db.add(row)
                    db.commit()
                    result["files_failed"] += 1
                    result["errors"].append(f"{contract.id}/{name}：解包失败（{str(exc)[:100]}）")
                    continue
            else:
                target_name = _unique_name(files_dir, dest_name)
                shutil.move(str(dest), str(files_dir / target_name))

            row.contract_id = contract.id
            row.folder_path = folder_path
            row.file_name = name
            row.md5 = md5
            row.size = size
            row.reason = ""
            row.updated_at = datetime.now()
            db.add(row)
            db.flush()
            accepted.append(row)
            result["files_downloaded"] += 1

        if not accepted:
            drawing_storage.discard_inbox(upload_id)
            db.commit()
            return False

        try:
            files = drawing_storage._collect_files(files_dir)  # noqa: SLF001
        except Exception:  # noqa: BLE001
            files = []
        if not files:
            drawing_storage.discard_inbox(upload_id)
            for row in accepted:
                row.status = "failed"
                row.reason = "解包/下载后没有可识别的图纸文件"
                row.updated_at = datetime.now()
            db.commit()
            return False

        batch = BaiduPanPullBatch(
            contract_id=contract.id,
            folder_path=folder_path,
            upload_id=upload_id,
            status="preview",
            file_count=len(files),
        )
        db.add(batch)
        db.flush()
        for row in accepted:
            row.status = "preview"
            row.batch_id = batch.id
            row.updated_at = datetime.now()
        payload = _build_preview_payload(db, contract, upload_id, batch.id, files, warnings)
        meta = {
            "source": "baidu_pan",
            "batch_id": batch.id,
            "upload_id": upload_id,
            "contract_id": contract.id,
        }
        (box / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        (box / "status.json").write_text(
            json.dumps(payload, ensure_ascii=False), encoding="utf-8"
        )
        db.commit()
        result["batches_created"] += 1
        result["batches"].append({
            "contract_id": contract.id,
            "batch_id": batch.id,
            "upload_id": upload_id,
            "file_count": len(files),
        })
        return True
    except Exception:
        db.rollback()
        drawing_storage.discard_inbox(upload_id)
        raise
    finally:
        shutil.rmtree(dl_dir, ignore_errors=True)


def _processed_preview_exists(db: Session, contract_id: str) -> BaiduPanPullBatch | None:
    batch = (
        db.query(BaiduPanPullBatch)
        .filter(
            BaiduPanPullBatch.contract_id == contract_id,
            BaiduPanPullBatch.status == "preview",
        )
        .order_by(BaiduPanPullBatch.id.desc())
        .first()
    )
    if not batch:
        return None
    box = drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / batch.upload_id / "files"
    if box.exists():
        return batch
    mark_batch_status(batch.upload_id, "ignored", "临时文件已过期")
    return None


def _scan_contract_folder(
    db: Session, contract: Contract, folder_path: str, result: dict,
) -> None:
    pending = _processed_preview_exists(db, contract.id)
    if pending:
        result["notes"].append(f"{contract.id}：已有待确认资料批次，确认后再拉取")
        return
    try:
        entries = with_token(lambda tok: baidu_pan.list_dir(tok, folder_path))
    except PanError as exc:
        result["errors"].append(f"{contract.id}：列目录失败（{exc}）")
        return
    if not entries:
        return

    to_download: list[dict] = []
    for e in entries:
        if int(e.get("isdir") or 0):
            continue  # 暂不递归子目录
        path = str(e.get("path") or "")
        name = str(e.get("server_filename") or "").strip() or Path(path).name
        if not path or not name:
            continue
        try:
            size = int(e.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        md5 = _remote_md5(e)
        row = (
            db.query(BaiduPanSyncFile)
            .filter(BaiduPanSyncFile.remote_path == path)
            .first()
        )
        if row and row.md5 == md5 and row.status in ("confirmed", "ignored", "skipped", "preview"):
            continue
        ext = Path(name).suffix.lower()
        if ext not in PULL_SUPPORTED_EXTS:
            _upsert_skipped(
                db, contract_id=contract.id, folder_path=folder_path,
                remote_path=path, file_name=name, md5=md5, size=size,
                reason="不支持的格式，已跳过",
            )
            db.commit()
            result["files_skipped"] += 1
            continue
        if size > drawing_storage.MAX_ARCHIVE_BYTES:
            _upsert_skipped(
                db, contract_id=contract.id, folder_path=folder_path,
                remote_path=path, file_name=name, md5=md5, size=size,
                reason="文件超过 200MB 上限，已跳过",
            )
            db.commit()
            result["files_skipped"] += 1
            continue
        if not row:
            row = BaiduPanSyncFile(remote_path=path)
            db.add(row)
            db.flush()
        to_download.append({
            "entry": e, "path": path, "name": name, "md5": md5,
            "size": size, "row": row,
        })

    if to_download:
        _make_batch(db, contract, folder_path, to_download, result)


def _do_pull(db: Session, contract_id: str | None) -> dict:
    auth = get_auth(db)
    root = sync_root(auth)
    result = {
        "ok": True,
        "contracts_scanned": 0,
        "batches_created": 0,
        "files_downloaded": 0,
        "files_skipped": 0,
        "files_failed": 0,
        "batches": [],
        "errors": [],
        "notes": [],
    }
    if contract_id:
        contract = (
            db.query(Contract)
            .filter(Contract.id == contract_id, Contract.is_test.is_(False))
            .first()
        )
        if not contract:
            raise PanError(f"合同不存在：{contract_id}")
        folder_path = _join_path(root, contract.id)
        if not path_allowed(auth, folder_path):
            raise PanError("合同目录不在授权目录范围内")
        result["contracts_scanned"] += 1
        _scan_contract_folder(db, contract, folder_path, result)
        return result

    try:
        entries = with_token(lambda tok: baidu_pan.list_dir(tok, root))
    except PanError as exc:
        raise PanError(f"读取网盘根目录失败：{exc}") from exc
    contract_ids = {
        r[0]
        for r in db.query(Contract.id).filter(Contract.is_test.is_(False)).all()
    }
    folders: list[tuple[str, str]] = []
    for e in entries:
        if not int(e.get("isdir") or 0):
            continue
        name = str(e.get("server_filename") or "").strip()
        path = str(e.get("path") or "") or _join_path(root, name)
        if not name:
            name = Path(path).name
        if name in contract_ids:
            folders.append((name, path))
        else:
            # 网盘上有、ERP 没有的合同目录：记台账跳过（同一目录不重复记）
            row = (
                db.query(BaiduPanSyncFile)
                .filter(BaiduPanSyncFile.remote_path == path)
                .first()
            )
            if not row or row.status != "skipped" or row.reason != "网盘文件夹名未匹配到 ERP 合同号":
                _upsert_skipped(
                    db, contract_id="", folder_path=path, remote_path=path,
                    file_name=name, md5="", size=0,
                    reason="网盘文件夹名未匹配到 ERP 合同号",
                )
                db.commit()
    by_id = {
        c.id: c
        for c in db.query(Contract)
        .filter(Contract.id.in_([f[0] for f in folders]), Contract.is_test.is_(False))
        .all()
    }
    for cid, folder_path in folders:
        contract = by_id.get(cid)
        if not contract:
            continue
        result["contracts_scanned"] += 1
        try:
            _scan_contract_folder(db, contract, folder_path, result)
        except Exception as exc:  # noqa: BLE001 - 单个合同失败不拖垮整轮
            db.rollback()
            log.exception("百度网盘扫描合同失败 contract=%s", cid)
            result["errors"].append(f"{cid}：扫描失败（{str(exc)[:100]}）")
    return result


def pull(db: Session, contract_id: str | None = None, triggered_by: str = "manual") -> dict:
    """执行一次拉取（手动/定时共用）。失败抛 PanError（给路由转 400/409/502）。"""
    if not settings.baidu_pan_enabled:
        raise PanError("百度网盘功能暂未开放（API 权限审批中）")
    if not baidu_pan.configured():
        raise PanError("未配置百度网盘应用（服务器 .env 需填写 BAIDU_PAN_APP_KEY / BAIDU_PAN_SECRET_KEY）")
    db.info["is_test"] = False
    auth = get_auth(db)
    if not auth or not auth.refresh_token:
        raise PanError("尚未授权百度网盘，请先在合同管理页点「授权」")
    if not _acquire_sync_lock():
        raise PanError("百度网盘正在同步中，请稍后再试")
    try:
        result = _do_pull(db, contract_id)
        summary = (
            f"{'手动' if triggered_by == 'manual' else '定时'}拉取：扫描 {result['contracts_scanned']} 个合同，"
            f"生成待确认批次 {result['batches_created']} 个，下载 {result['files_downloaded']} 个文件，"
            f"跳过 {result['files_skipped']}，失败 {result['files_failed']}"
        )
        if result["errors"]:
            summary += f"；{len(result['errors'])} 条错误"
        result["summary"] = summary
        row = get_auth(db)
        if row:
            row.last_sync_at = datetime.now()
            row.last_sync_summary = summary[:500]
            db.commit()
        return result
    finally:
        _release_sync_lock()


def run_if_due(db: Session) -> bool:
    """worker 定时入口：到了间隔才拉一次，失败也不影响 worker 其它任务。"""
    if not settings.baidu_pan_enabled:
        return False
    if not baidu_pan.configured():
        return False
    try:
        db.info["is_test"] = False
        row = get_auth(db)
        if not row or not row.refresh_token or not row.access_token:
            return False
        now = datetime.now()
        interval = max(1, int(settings.baidu_pan_sync_interval_minutes or 60))
        if row.last_sync_at and (now - row.last_sync_at).total_seconds() < interval * 60:
            return False
        if row.sync_lock_until and row.sync_lock_until > now:
            return False
        pull(db, triggered_by="schedule")
        log.info("百度网盘定时拉取完成：%s", get_auth(db).last_sync_summary if get_auth(db) else "")
        return True
    except Exception as exc:  # noqa: BLE001
        log.exception("百度网盘定时拉取失败: %s", exc)
        try:
            row = get_auth(db)
            if row:
                row.last_sync_at = datetime.now()
                row.last_sync_summary = f"定时拉取失败：{str(exc)[:400]}"
                db.commit()
        except Exception:  # noqa: BLE001
            db.rollback()
        return False

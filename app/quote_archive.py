"""报价单资料压缩包：上传暂存、解包、按型号匹配报价明细、后台备份 OSS。

压缩包内的 PDF 进入图纸材料估价（quote_drawings，后台解析材质/长宽厚）；
3D/图片等非 PDF 存为报价附件（quote_attachments），不参与算价。

上传分两段：POST 只落盘立即返回 upload_id；后台解包+匹配写 status.json；
前端轮询完成后展示预览，人工确认后才写库（不入库前不污染材料估价面板）。
原压缩包在预览回传后静默备份 OSS，失败只记日志，不阻塞、不打扰用户。
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import uuid
from collections import Counter
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import func

from app import drawing_match, drawing_storage
from app.config import settings
from app.database import SessionLocal, scoped
from app.invoice_storage import ensure_root
from app.models.quote_material import QuoteDrawing

log = logging.getLogger(__name__)
STATUS_FILE = "status.json"
INBOX_DIR = ("quotes", "_inbox")
ARCHIVE_SYNC_DIR = ("quotes", "_archive_sync")


def safe_seg(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or ""))[:80] or "quote"


def _check_uuid(upload_id: str) -> None:
    try:
        uuid.UUID(upload_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(400, "upload_id 格式不正确") from exc


def inbox_box(upload_id: str) -> Path:
    _check_uuid(upload_id)
    return ensure_root().joinpath(*INBOX_DIR, upload_id)


def inbox_dir(upload_id: str) -> Path:
    d = inbox_box(upload_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


def discard_inbox(upload_id: str) -> None:
    try:
        _check_uuid(upload_id)
    except HTTPException:
        return
    box = ensure_root().joinpath(*INBOX_DIR, upload_id)
    if box.exists():
        shutil.rmtree(box, ignore_errors=True)


def write_status(upload_id: str, payload: dict) -> None:
    try:
        box = inbox_dir(upload_id)
    except HTTPException:
        return
    tmp = box / f"{STATUS_FILE}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(box / STATUS_FILE)


def read_status(upload_id: str, quote_id: str) -> dict:
    box = inbox_box(upload_id)
    status_file = box / STATUS_FILE
    if not status_file.exists():
        if drawing_storage.find_archive(box) is not None:
            return {"status": "processing", "step": "排队处理中…"}
        raise HTTPException(404, "上传任务不存在或已过期，请重新上传")
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "processing", "step": "处理中…"}
    if data.get("quote_id") and data.get("quote_id") != quote_id:
        raise HTTPException(404, "上传任务不存在或已过期，请重新上传")
    return data


def _match_items(db, quote_id: str) -> list[dict]:
    from app.models.quote import QuoteItem

    rows = (
        db.query(QuoteItem)
        .filter(QuoteItem.quote_id == quote_id)
        .order_by(QuoteItem.seq, QuoteItem.id)
        .all()
    )
    return [
        {
            "order_id": str(it.id),
            "item_id": it.id,
            "seq": it.seq or 0,
            "model": (it.model or "").strip(),
            "product": it.product or "",
            "material_no": it.material_no or "",
        }
        for it in rows
    ]


def _existing_counts(db, quote_id: str) -> Counter[str]:
    rows = (
        db.query(QuoteDrawing.item_id, func.count(QuoteDrawing.id))
        .filter(
            scoped(db, QuoteDrawing),
            QuoteDrawing.quote_id == quote_id,
            QuoteDrawing.item_id.isnot(None),
        )
        .group_by(QuoteDrawing.item_id)
        .all()
    )
    return Counter({str(int(i)): int(n) for i, n in rows})


def auto_match_map(db, quote_id: str, rel_names: list[str]) -> dict[str, dict]:
    """确认前按同一型号规则复算匹配建议（防止前端篡改/过期预览）。"""
    items = _match_items(db, quote_id)
    matches = drawing_match.match_files(
        items, [{"rel_name": r} for r in rel_names], {}
    )
    return {r: m for r, m in zip(rel_names, matches)}


def _backup_archive_silent(quote_id: str, upload_id: str, archive: Path) -> None:
    prefix = (settings.drawing_oss_prefix or "drawings").strip("/")
    key = (
        f"{prefix}/quotes/{safe_seg(quote_id)}/_archives/"
        f"{upload_id}{archive.suffix.lower()}"
    )
    try:
        synced, msg = drawing_storage.put_object(archive, key)
        if not synced:
            log.info("报价资料压缩包后台同步 OSS 未成功（%s）upload_id=%s", msg, upload_id)
    except Exception:  # noqa: BLE001 - 后台静默，失败不影响本地使用
        log.exception("报价资料压缩包后台同步 OSS 异常 upload_id=%s", upload_id)
    finally:
        try:
            archive.unlink(missing_ok=True)
        except OSError:
            pass


def process_upload(quote_id: str, upload_id: str, total: int, is_test: bool) -> None:
    """后台解包 → 先回传匹配结果（PDF 匹配报价明细型号；其余作附件）→ 原包静默备份。"""
    box = inbox_box(upload_id)
    archive = drawing_storage.find_archive(box)
    files_dir = box / "files"
    write_status(upload_id, {
        "status": "processing", "step": "正在解包压缩包…", "quote_id": quote_id,
    })
    try:
        if archive is None:
            raise HTTPException(400, "上传任务已过期，请重新上传压缩包")
        files_dir.mkdir(parents=True, exist_ok=True)
        files = drawing_storage.unpack_archive(archive, files_dir)

        db = SessionLocal()
        try:
            db.info["is_test"] = is_test
            items = _match_items(db, quote_id)
            existing = _existing_counts(db, quote_id)
        finally:
            db.close()
        matches = drawing_match.match_files(items, files, existing)

        preview: list[dict] = []
        for m in matches:
            kind = m.get("kind") or "other"
            base = {
                "rel_name": m["rel_name"],
                "original_name": m["original_name"],
                "kind": kind,
                "size": m["size"],
            }
            if kind == "pdf":
                oid = m.get("suggested_order_id") or ""
                preview.append({
                    **base,
                    "target": "drawing",
                    "suggested_item_id": int(oid) if oid else None,
                    "suggested_seq": m.get("suggested_seq") or 0,
                    "match_by": m.get("match_by") or "none",
                    "conflict": bool(m.get("conflict")),
                    "reason": m.get("reason") or "",
                })
            else:
                preview.append({
                    **base,
                    "target": "attachment",
                    "suggested_item_id": None,
                    "suggested_seq": 0,
                    "match_by": "",
                    "conflict": False,
                    "reason": "作为报价附件保存（不参与材料估价）",
                })

        sync_archive = archive
        try:
            sync_dir = ensure_root().joinpath(*ARCHIVE_SYNC_DIR)
            sync_dir.mkdir(parents=True, exist_ok=True)
            target = sync_dir / f"{upload_id}{archive.suffix.lower()}"
            target.unlink(missing_ok=True)
            shutil.move(str(archive), str(target))
            sync_archive = target
        except OSError:
            log.exception("报价原包移出 inbox 失败，继续用原路径备份 upload_id=%s", upload_id)

        write_status(upload_id, {
            "status": "done",
            "quote_id": quote_id,
            "upload_id": upload_id,
            "archive_size": total,
            "oss_uploaded": True,
            "oss_message": "",
            "quote_items": [
                {
                    "item_id": i["item_id"],
                    "seq": i["seq"],
                    "model": i["model"],
                    "product": i["product"],
                }
                for i in items
            ],
            "items": preview,
        })
        _backup_archive_silent(quote_id, upload_id, sync_archive)
    except Exception as exc:  # noqa: BLE001
        log.exception("后台处理报价资料压缩包失败 upload_id=%s", upload_id)
        write_status(upload_id, {
            "status": "error", "error": str(exc)[:300], "quote_id": quote_id,
        })


def remove_local(rel: str) -> None:
    """删除 uploads 下的相对文件（防路径穿越；失败只记日志）。"""
    if not rel:
        return
    try:
        root = ensure_root().resolve()
        path = (root / rel).resolve()
        if path.is_relative_to(root):
            path.unlink(missing_ok=True)
    except OSError:
        log.warning("删除报价本地文件失败：%s", rel)

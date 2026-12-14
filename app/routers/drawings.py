"""合同资料上传：压缩包 → 解包 → 匹配工单 → 图纸 PDF。

上传分两步是为了「先给人看、再落库」：
  upload 只解包到临时目录并返回匹配建议，人工在预览里改绑；
  confirm 才真正移动到正式目录、传 OSS、写库。
自动匹配永远只是建议，序号与型号打架时必须人工点头。
"""

from __future__ import annotations

import logging
import shutil
import uuid
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from sqlalchemy.orm import Session
from sqlalchemy import func

from app import audit, drawing_match, drawing_storage
from app.database import get_db, scoped
from app.drawing_pdf import build_order_pdf
from app.models.contract import Contract, ContractItem
from app.models.drawing import DrawingFile
from app.models.order import Order
from app.routers.orders import _label_seq_map
from app.schemas.drawing import DrawingConfirmIn, DrawingConfirmOut, DrawingOut

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/drawings", tags=["drawings"])


def _find_contract(db: Session, contract_id: str) -> Contract:
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")
    return contract


def _contract_items(db: Session, contract_id: str) -> list[dict]:
    rows = (
        db.query(ContractItem)
        .filter(ContractItem.contract_id == contract_id)
        .order_by(ContractItem.seq, ContractItem.id)
        .all()
    )
    return [
        {
            "seq": r.seq or 0,
            "order_id": r.order_id or "",
            "material_no": r.material_no or "",
            "model": r.model or "",
            "project_no": r.project_no or "",
        }
        for r in rows
    ]


def _existing_counts(db: Session, contract_id: str, items: list[dict]) -> dict[str, int]:
    rows = (
        db.query(DrawingFile.order_id, func.count(DrawingFile.id))
        .filter(scoped(db, DrawingFile))
        .filter(DrawingFile.contract_id == contract_id)
        .group_by(DrawingFile.order_id)
        .all()
    )
    return {oid: n for oid, n in rows if oid}


def _out(row: DrawingFile) -> dict:
    return {
        "id": row.id,
        "contract_id": row.contract_id,
        "order_id": row.order_id,
        "seq": row.seq,
        "original_name": row.original_name,
        "kind": row.kind,
        "size": row.size,
        "match_by": row.match_by,
        "note": row.note,
        "synced": row.synced,
        "local_url": f"/api/uploads/drawings/{row.local_path}" if row.local_path else "",
        "oss_key": row.oss_key,
    }


@router.post("/contracts/{contract_id}/upload")
async def upload_drawings(
    contract_id: str,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """上传并解包合同资料压缩包。只返回预览建议，不落库。"""
    _find_contract(db, contract_id)
    if not drawing_storage.archive_ext_ok(file.filename or ""):
        raise HTTPException(400, "请上传 .zip 压缩包（暂不支持 rar / 7z）")

    upload_id = str(uuid.uuid4())
    box = drawing_storage.inbox_dir(upload_id)
    archive = box / "archive.zip"
    total = 0
    with open(archive, "wb") as dst:
        while chunk := await file.read(1024 * 1024):
            total += len(chunk)
            if total > drawing_storage.MAX_ARCHIVE_BYTES:
                dst.close()
                drawing_storage.discard_inbox(upload_id)
                raise HTTPException(413, "压缩包超过 200MB，请拆分后再上传")
            dst.write(chunk)
    if total == 0:
        drawing_storage.discard_inbox(upload_id)
        raise HTTPException(400, "压缩包是空文件")

    files_dir = box / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    try:
        # 200MB 包解包是秒级阻塞活，丢线程池，别卡住整个 event loop
        files = await run_in_threadpool(drawing_storage.unpack_archive, archive, files_dir)
    except Exception:
        drawing_storage.discard_inbox(upload_id)
        raise

    items = _contract_items(db, contract_id)
    existing = _existing_counts(db, contract_id, items)
    matches = drawing_match.match_files(items, files, existing)

    # 原包也留一份云端档案：解包失败/日后要复核原始附件时还能找回来
    archive_key = drawing_storage.oss_key(contract_id, "", f"{upload_id}.zip", archive=True)
    synced, msg = await run_in_threadpool(drawing_storage.put_object, archive, archive_key)
    if not synced:
        log.info("压缩包云端备份未成功（%s），本地仍可继续匹配", msg)

    return {
        "upload_id": upload_id,
        "contract_id": contract_id,
        "oss_uploaded": synced,
        "oss_message": "" if synced else msg,
        "archive_size": total,
        "orders": [
            {"order_id": i["order_id"], "seq": i["seq"], "model": i["model"]}
            for i in items if i["order_id"]
        ],
        "items": [
            {
                "rel_name": m["rel_name"],
                "original_name": m["original_name"],
                "kind": m["kind"],
                "size": m["size"],
                "hint_seq": m["hint_seq"],
                "suggested_order_id": m["suggested_order_id"],
                "suggested_seq": m["suggested_seq"],
                "match_by": m["match_by"],
                "conflict": m["conflict"],
                "reason": m["reason"],
            }
            for m in matches
        ],
    }


@router.post("/contracts/{contract_id}/confirm", response_model=DrawingConfirmOut)
def confirm_drawings(
    contract_id: str, req: DrawingConfirmIn, db: Session = Depends(get_db)
):
    """把预览确认过的文件正式挂到工单，并同步 OSS 档案。"""
    contract = _find_contract(db, contract_id)
    try:
        uuid.UUID(req.upload_id)
    except ValueError as exc:
        raise HTTPException(400, "upload_id 格式不正确") from exc
    box = drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / req.upload_id
    files_dir = box / "files"
    if not files_dir.exists():
        raise HTTPException(410, "预览已过期，请重新上传压缩包")

    items = _contract_items(db, contract_id)
    allowed_orders = {i["order_id"] for i in items if i["order_id"]}
    seq_by_order = {i["order_id"]: i["seq"] for i in items if i["order_id"]}

    # 冲突判定只依赖文件名，重新算一遍是为了防止前端篡改预览结果
    disk_files = {
        str(p.relative_to(files_dir)).replace("\\", "/"): p
        for p in files_dir.rglob("*") if p.is_file()
    }

    conflicts: list[str] = []
    for b in req.bindings:
        if not b.enabled or not b.order_id:
            continue
        if b.order_id not in allowed_orders:
            raise HTTPException(400, f"工单 {b.order_id} 不属于合同 {contract_id}")
        auto = drawing_match.match_files(items, [{"rel_name": b.rel_name}])[0]
        if (
            auto["conflict"]
            and not b.override_conflict
            and b.order_id == auto["suggested_order_id"]
        ):
            conflicts.append(f"{b.rel_name}：{auto['reason']}")
    if conflicts:
        raise HTTPException(409, "以下资料序号与型号不一致，请改绑或确认后重试：" + "；".join(conflicts[:8]))

    # 整包替换：传错压缩包时把本合同旧图纸撤掉。只在上面的校验全通过后执行，
    # 冲突被拦下时这里根本不会走到 —— 避免"确认失败却把旧图删了"。
    replaced = 0
    stale_local: list[str] = []
    if req.replace_existing:
        old_rows = (
            db.query(DrawingFile)
            .filter(scoped(db, DrawingFile))
            .filter(DrawingFile.contract_id == contract_id)
            .all()
        )
        replaced = len(old_rows)
        stale_local = [r.local_path for r in old_rows if r.local_path]
        for r in old_rows:
            db.delete(r)
        db.flush()

    created = 0
    skipped = 0
    warnings: list[str] = []
    if replaced:
        # RAM 子账号刻意没给 DeleteObject，旧文件的 OSS 档案留着当历史，不影响图纸清单
        warnings.append(f"已移除旧图纸 {replaced} 个（云端历史档案保留）")
    for b in req.bindings:
        if not b.enabled or not b.order_id:
            skipped += 1
            continue
        src = disk_files.get(b.rel_name)
        if not src:
            warnings.append(f"{b.rel_name}：文件已丢失，跳过")
            skipped += 1
            continue
        filename = f"{uuid.uuid4().hex[:8]}_{drawing_storage.safe_name(src.name)}"
        folder = b.order_id or "_unassigned"
        rel = str(Path(drawing_storage.DRAWING_DIR) / contract_id / folder / filename)
        dest = drawing_storage.resolve_rel(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        key = drawing_storage.oss_key(contract_id, b.order_id or "", filename)
        synced, msg = drawing_storage.put_object(dest, key)
        if not synced:
            warnings.append(f"{src.name}：云端备份未成功（{msg}），本地文件已保存")
        row = DrawingFile(
            contract_id=contract_id,
            order_id=b.order_id,
            seq=b.seq or seq_by_order.get(b.order_id, 0),
            original_name=src.name,
            local_path=rel,
            oss_key=key,
            synced=synced,
            kind=drawing_storage.kind_of(src.name),
            size=dest.stat().st_size,
            # 走到 confirm 就说明用户已经看过预览并确认，统一按人工确认记
            match_by=drawing_match.MATCH_MANUAL,
            note="",
        )
        db.add(row)
        created += 1

    db.flush()
    audit.record(
        db, action="update", module="contracts", target_id=contract.id,
        target_label=f"合同 {contract.purchase_no}",
        summary=f"合同资料上传：新增 {created} 个图纸文件，跳过 {skipped} 个"
                + (f"，替换移除 {replaced} 个" if replaced else ""),
    )
    db.commit()
    # 旧本地文件等提交成功再删：万一上面任一步炸了，数据库回滚了、文件还在，不会两边都空
    for rel in stale_local:
        try:
            drawing_storage.resolve_rel(rel).unlink(missing_ok=True)
        except Exception:
            log.warning("替换时旧本地文件删除失败：%s", rel)
    drawing_storage.discard_inbox(req.upload_id)
    return DrawingConfirmOut(
        created=created, skipped=skipped, replaced=replaced, warnings=warnings
    )


@router.delete("/contracts/{contract_id}/uploads/{upload_id}")
def discard_upload(contract_id: str, upload_id: str):
    """预览弹窗取消时清临时文件。"""
    drawing_storage.discard_inbox(upload_id)
    return {"ok": True}


@router.get("/contracts/{contract_id}", response_model=list[DrawingOut])
def list_contract_drawings(contract_id: str, db: Session = Depends(get_db)):
    _find_contract(db, contract_id)
    rows = (
        db.query(DrawingFile)
        .filter(DrawingFile.contract_id == contract_id)
        .order_by(DrawingFile.seq, DrawingFile.id)
        .all()
    )
    return [_out(r) for r in rows]


@router.get("/orders/{order_id}", response_model=list[DrawingOut])
def list_order_drawings(order_id: str, db: Session = Depends(get_db)):
    rows = (
        db.query(DrawingFile)
        .filter(DrawingFile.order_id == order_id)
        .order_by(DrawingFile.kind.desc(), DrawingFile.seq, DrawingFile.id)
        .all()
    )
    return [_out(r) for r in rows]


def _resolve_drawing(row: dict) -> Path | None:
    """入参是 _out() 之后的字典，PDF 生成器不接触 ORM 对象。"""
    if row.get("local_path"):
        try:
            path = drawing_storage.resolve_rel(row["local_path"])
        except HTTPException:
            path = None
        if path and path.exists():
            return path
    if row.get("oss_key"):
        name = row.get("original_name") or "file"
        cache = drawing_storage.ensure_root() / "_cache" / f"{row['id']}_{drawing_storage.safe_name(name)}"
        if cache.exists():
            return cache
        ok, msg = drawing_storage.get_object(row["oss_key"], cache)
        if ok:
            return cache
        log.info("图纸 %s 云端也取不到：%s", row.get("id"), msg)
    return None


@router.get("/orders/{order_id}/pdf")
def order_drawings_pdf(order_id: str, db: Session = Depends(get_db)):
    """下载/打印带订单二维码的图纸 PDF（原始 PDF 每页叠加角标，首页是清单）。"""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    drawings = (
        db.query(DrawingFile)
        .filter(DrawingFile.order_id == order_id)
        .order_by(DrawingFile.kind.desc(), DrawingFile.seq, DrawingFile.id)
        .all()
    )
    seq = _label_seq_map(db, [order_id]).get(order_id, "")
    data = [
        {**_out(d), "source": "本地" if d.local_path else "云端"}
        for d in drawings
    ]
    try:
        pdf, warnings = build_order_pdf(order, seq, data, _resolve_drawing)
    except ImportError as exc:
        raise HTTPException(500, f"缺少 PDF 依赖（reportlab / pypdf）：{exc}") from exc
    except Exception as exc:
        raise HTTPException(500, f"图纸 PDF 生成失败：{exc}") from exc

    filename = quote(f"图纸-{order.id}.pdf")
    return StreamingResponse(
        iter([pdf]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Drawing-Warnings": quote("；".join(warnings[:5])) if warnings else "",
        },
    )


@router.patch("/{drawing_id}")
def update_drawing(drawing_id: int, req: dict, db: Session = Depends(get_db)):
    """人工改绑 / 解绑。只改归属，不删文件 —— 云端档案一直留着。"""
    row = db.query(DrawingFile).filter(DrawingFile.id == drawing_id).first()
    if not row:
        raise HTTPException(404, "图纸记录不存在")
    if "order_id" not in req:
        raise HTTPException(400, "缺少 order_id")
    order_id = req.get("order_id") or None
    if order_id:
        exists = (
            db.query(ContractItem.id)
            .filter(scoped(db, ContractItem))
            .filter(ContractItem.contract_id == row.contract_id)
            .filter(ContractItem.order_id == order_id)
            .first()
        )
        if not exists:
            raise HTTPException(400, f"工单 {order_id} 不属于合同 {row.contract_id}")
    row.order_id = order_id
    row.match_by = drawing_match.MATCH_MANUAL
    db.commit()
    return _out(row)

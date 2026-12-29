"""合同资料上传：压缩包 → 解包 → 匹配工单 → 图纸 PDF。

上传分两步是为了「先给人看、再落库」：
  upload 只解包到临时目录并按订单型号匹配文件名给出建议，人工在预览里改绑；
  confirm 才真正移动到正式目录并写库。
云端 OSS 同步（原包归档 + 正式图纸文件）都在后台静默处理，不阻塞预览/确认。
自动匹配永远只是建议，命中多个订单型号时必须人工点头。
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func

from app import audit, drawing_match, drawing_storage
from app.database import SessionLocal, get_db, scoped
from app.drawing_pdf import build_order_pdf, company_keywords, merge_pdfs
from app.models.contract import Contract, ContractItem
from app.models.drawing import KIND_3D, KIND_PDF, MATCH_NONE, DrawingFile
from app.models.ai import AiJob
from app.models.order import Order
from app.models.production import in_production_order_ids
from app.models.shipment import overridden_order_ids, shipped_qty_map
from app.routers.orders import (
    _contract_map,
    _label_seq_map,
    _quality_results_map,
    _to_response,
)
from app.schemas.drawing import (
    DrawingBatchPdfIn,
    DrawingConfirmIn,
    DrawingConfirmOut,
    DrawingOut,
    ProgramTaskOut,
)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/drawings", tags=["drawings"])


def _find_contract(db: Session, contract_id: str) -> Contract:
    contract = db.query(Contract).filter(Contract.id == contract_id).first()
    if not contract:
        raise HTTPException(404, f"合同不存在: {contract_id}")
    return contract


def _contract_items(db: Session, contract_id: str) -> list[dict]:
    """合同明细 + 真实工单型号：匹配图纸文件以 orders.model（订单型号）为准。"""
    rows = (
        db.query(ContractItem, Order)
        .outerjoin(Order, Order.id == ContractItem.order_id)
        .filter(ContractItem.contract_id == contract_id)
        .order_by(ContractItem.seq, ContractItem.id)
        .all()
    )
    out = []
    for ci, order in rows:
        order_model = (order.model if order is not None else "") or ""
        out.append({
            "seq": ci.seq or 0,
            "order_id": ci.order_id or "",
            "material_no": ci.material_no or "",
            # 订单型号优先（工单上可改）；极老数据工单为空时回落到合同明细里的型号
            "model": (order_model.strip() or (ci.model or "")).strip(),
            "project_no": ci.project_no or "",
            "product": ci.product or "",
        })
    return out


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


_STATUS_FILE = "status.json"


def _write_status(upload_id: str, payload: dict) -> None:
    """把处理进度写到 inbox 里的 status.json —— 多 worker 共享同一份 uploads 目录。"""
    try:
        uuid.UUID(upload_id)
    except (ValueError, TypeError, AttributeError):
        return
    box = drawing_storage.inbox_dir(upload_id)
    tmp = box / f"{_STATUS_FILE}.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(box / _STATUS_FILE)


_ARCHIVE_SYNC_DIR = "_archive_sync"


def _backup_archive_silent(contract_id: str, upload_id: str, archive: Path) -> None:
    """原包备份到 OSS：匹配结果已回传，云端同步静默做，失败只记日志。"""
    archive_key = drawing_storage.oss_key(
        contract_id, "", f"{upload_id}{archive.suffix.lower()}", archive=True
    )
    try:
        synced, msg = drawing_storage.put_object(archive, archive_key)
        if not synced:
            log.info("压缩包后台同步 OSS 未成功（%s）upload_id=%s", msg, upload_id)
    except Exception:  # noqa: BLE001 - 后台静默，失败不影响本地使用
        log.exception("压缩包后台同步 OSS 异常 upload_id=%s", upload_id)
    finally:
        try:
            archive.unlink(missing_ok=True)
        except OSError:
            pass


def _process_upload(contract_id: str, upload_id: str, total: int) -> None:
    """后台解包 → 先匹配订单回传结果 → 原包静默同步 OSS。"""
    box = drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / upload_id
    archive = drawing_storage.find_archive(box)
    files_dir = box / "files"
    _write_status(upload_id, {"status": "processing", "step": "正在解包压缩包…"})
    try:
        if archive is None:
            raise HTTPException(400, "上传任务已过期，请重新上传压缩包")
        files_dir.mkdir(parents=True, exist_ok=True)
        files = drawing_storage.unpack_archive(archive, files_dir)

        # 后台任务没有请求 db，自己开一个会话；匹配只读，用完即关
        db = SessionLocal()
        try:
            db.info["is_test"] = False
            items = _contract_items(db, contract_id)
            existing = _existing_counts(db, contract_id, items)
        finally:
            db.close()
        # 匹配规则：文件名截取型号 ↔ 当前合同订单型号（见 drawing_match）
        matches = drawing_match.match_files(items, files, existing)

        # 先回传匹配结果（预览要快），原包再放后台静默同步 OSS。
        # 备份前把包移出 inbox：确认/取消会 discard_inbox 清目录，避免与上传线程抢文件。
        sync_archive = archive
        try:
            sync_box = drawing_storage.ensure_root() / _ARCHIVE_SYNC_DIR
            sync_box.mkdir(parents=True, exist_ok=True)
            target = sync_box / f"{upload_id}{archive.suffix.lower()}"
            target.unlink(missing_ok=True)
            shutil.move(str(archive), str(target))
            sync_archive = target
        except OSError:
            log.exception("原包移出 inbox 失败，继续用原路径备份 upload_id=%s", upload_id)

        _write_status(upload_id, {
            "status": "done",
            "upload_id": upload_id,
            "contract_id": contract_id,
            # 云端同步已改为后台静默，不再让前端等/报 OSS 状态
            "oss_uploaded": True,
            "oss_message": "",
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
        })
        _backup_archive_silent(contract_id, upload_id, sync_archive)
    except Exception as exc:
        log.exception("后台处理压缩包失败 upload_id=%s", upload_id)
        _write_status(upload_id, {"status": "error", "error": str(exc)[:300]})


@router.post("/contracts/{contract_id}/upload")
async def upload_drawings(
    contract_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """接收压缩包后立即返回；解包/匹配/云端备份在后台跑，前端轮询 status。"""
    _find_contract(db, contract_id)
    if not drawing_storage.archive_ext_ok(file.filename or ""):
        raise HTTPException(400, "请上传 .zip 或 .7z 压缩包（暂不支持 rar）")

    upload_id = str(uuid.uuid4())
    box = drawing_storage.inbox_dir(upload_id)
    archive = box / drawing_storage.archive_name(file.filename or "")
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
    try:
        # 按文件头认真实格式，后缀不对就改名（供应商常把 .zip 改名成 .7z）。
        # 这样 inbox 与 OSS 原包后缀都和内容一致，后台不会选错解压器。
        archive = drawing_storage.normalize_archive(archive)
    except HTTPException:
        drawing_storage.discard_inbox(upload_id)
        raise

    # 落盘即返回，不让解包和 200MB 的 OSS 上传卡住 HTTP 请求（前端 5 分钟会超时）
    _write_status(upload_id, {"status": "processing", "step": "已上传，排队处理中…"})
    background_tasks.add_task(_process_upload, contract_id, upload_id, total)
    return {"upload_id": upload_id, "status": "processing", "contract_id": contract_id}


@router.get("/contracts/{contract_id}/uploads/{upload_id}/status")
def upload_status(contract_id: str, upload_id: str):
    """前端轮询：processing / done（带预览结果）/ error。"""
    try:
        uuid.UUID(upload_id)
    except ValueError as exc:
        raise HTTPException(400, "upload_id 格式不正确") from exc
    box = drawing_storage.ensure_root() / drawing_storage.INBOX_DIR / upload_id
    status_file = box / _STATUS_FILE
    if not status_file.exists():
        # 刚落盘、后台还没写第一条状态时按 processing 处理，别让前端误判失败
        if drawing_storage.find_archive(box) is not None:
            return {"status": "processing", "step": "排队处理中…"}
        raise HTTPException(404, "上传任务不存在或已过期，请重新上传")
    try:
        return json.loads(status_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "processing", "step": "处理中…"}


@router.post("/contracts/{contract_id}/confirm", response_model=DrawingConfirmOut)
def confirm_drawings(
    contract_id: str,
    req: DrawingConfirmIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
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

    # 百度网盘拉取批次：除自动匹配冲突外，还要处理「合同内已存在同名资料」的覆盖确认
    is_pan = False
    meta_file = box / "meta.json"
    if meta_file.exists():
        try:
            meta = json.loads(meta_file.read_text(encoding="utf-8"))
            is_pan = isinstance(meta, dict) and meta.get("source") == "baidu_pan"
        except (OSError, ValueError):
            is_pan = False
    existing_by_name: dict[str, list[DrawingFile]] = defaultdict(list)
    if is_pan and not req.replace_existing:
        old_rows = (
            db.query(DrawingFile)
            .filter(scoped(db, DrawingFile))
            .filter(DrawingFile.contract_id == contract_id)
            .all()
        )
        for r in old_rows:
            existing_by_name[r.original_name].append(r)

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
        if is_pan and existing_by_name.get(Path(b.rel_name).name) and not b.replace_duplicate:
            conflicts.append(f"{b.rel_name}：合同中已存在同名资料，确认请勾选「覆盖同名旧资料」")
    if conflicts:
        raise HTTPException(409, "以下资料文件名匹配有冲突（命中多个订单型号等），请改绑或确认后重试：" + "；".join(conflicts[:8]))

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

    # 网盘批次里勾选了「覆盖同名旧资料」的行：只删对应同名旧记录，不动其它资料
    if is_pan and not req.replace_existing and existing_by_name:
        replaced_ids: set[int] = set()
        for b in req.bindings:
            if not b.enabled or not b.order_id or not b.replace_duplicate:
                continue
            for r in existing_by_name.get(Path(b.rel_name).name, []):
                if r.id in replaced_ids:
                    continue
                replaced_ids.add(r.id)
                if r.local_path:
                    stale_local.append(r.local_path)
                db.delete(r)
                replaced += 1
        if replaced_ids:
            db.flush()

    created = 0
    skipped = 0
    warnings: list[str] = []
    # 新落库的 PDF 路径（绝对路径）：确认后拿去后台预热标签落点缓存，
    # 让第一次点「打印图纸」就命中缓存，而不是现场解析几十秒。
    prewarm_paths: list[str] = []
    if replaced:
        # RAM 子账号刻意没给 DeleteObject，旧文件的 OSS 档案留着当历史，不影响图纸清单
        warnings.append(f"已移除旧图纸 {replaced} 个（云端历史档案保留）")
    planned: list[dict] = []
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
        planned.append({
            "binding": b,
            "src_name": src.name,
            "rel": rel,
            "dest": dest,
            "key": key,
            "size": dest.stat().st_size,
        })

    # 文件先落本地并落库，确认接口立即返回；云端 OSS 同步放后台静默做，
    # 不再让用户等 OSS（几十张图串行/并发上传都可能把确认请求拖很久）。
    new_rows: list[dict] = []
    for item in planned:
        b = item["binding"]
        row = DrawingFile(
            contract_id=contract_id,
            order_id=b.order_id,
            seq=b.seq or seq_by_order.get(b.order_id, 0),
            original_name=item["src_name"],
            local_path=item["rel"],
            oss_key=item["key"],
            synced=False,
            kind=drawing_storage.kind_of(item["src_name"]),
            size=item["size"],
            # 走到 confirm 就说明用户已经看过预览并确认，统一按人工确认记
            match_by=drawing_match.MATCH_MANUAL,
            note="",
        )
        db.add(row)
        new_rows.append({"row": row, "key": item["key"], "path": str(item["dest"])})
        if row.kind == "pdf":
            # 3D 文件打印不出东西，不用预热
            prewarm_paths.append(str(item["dest"]))
        created += 1

    db.flush()
    sync_tasks = [
        {"id": nr["row"].id, "path": nr["path"], "key": nr["key"]}
        for nr in new_rows
    ]
    audit.record(
        db, action="update", module="contracts", target_id=contract.id,
        target_label=f"合同 {contract.purchase_no}",
        summary=f"合同资料上传：新增 {created} 个图纸文件，跳过 {skipped} 个"
                + (f"，替换移除 {replaced} 个" if replaced else ""),
    )
    db.commit()
    # 网盘拉取批次：确认成功后把批次及对应文件台账标记为 confirmed，避免重复拉取
    if is_pan:
        try:
            from app import baidu_pan_sync

            baidu_pan_sync.mark_batch_status(req.upload_id, "confirmed")
        except Exception:  # noqa: BLE001
            log.exception("标记百度网盘批次已确认失败 upload_id=%s", req.upload_id)
    # 旧本地文件等提交成功再删：万一上面任一步炸了，数据库回滚了、文件还在，不会两边都空
    for rel in stale_local:
        try:
            drawing_storage.resolve_rel(rel).unlink(missing_ok=True)
        except Exception:
            log.warning("替换时旧本地文件删除失败：%s", rel)
    drawing_storage.discard_inbox(req.upload_id)

    is_test = bool(db.info.get("is_test"))
    # 云端同步：后台静默上传 OSS（更新 synced），失败只记日志不打扰用户。
    if sync_tasks:
        background_tasks.add_task(_sync_drawings_oss, contract_id, sync_tasks, is_test)
    # 标签落点预热：放后台，响应先回。用户确认完就去干别的，
    # 等真点「打印图纸」时缓存已经就位；预热失败也不影响任何功能。
    if prewarm_paths:
        # 公司名按当前合同取（不用配置），预热和真正打印必须用同一套关键词，
        # 否则预热出来的落点缓存里没有遮盖框，第一次打印会漏遮。
        background_tasks.add_task(_prewarm_drawings, prewarm_paths, (contract.party_a,))

    return DrawingConfirmOut(
        created=created, skipped=skipped, replaced=replaced, warnings=warnings
    )


def _sync_drawings_oss(contract_id: str, tasks: list[dict], is_test: bool) -> None:
    """确认上传后的图纸后台静默同步 OSS：不阻塞响应，失败只记日志。

    tasks: [{"id": drawing_files.id, "path": 本地绝对路径, "key": OSS key}]
    """
    if not tasks:
        return
    results: list[tuple[bool, str]] = []
    try:
        workers = min(4, len(tasks))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(drawing_storage.put_object, Path(t["path"]), t["key"])
                for t in tasks
            ]
            results = [fut.result() for fut in futures]
    except Exception:  # noqa: BLE001
        log.exception("图纸后台同步 OSS 线程异常 contract=%s", contract_id)
        results = [(False, "线程异常")] * len(tasks)
    ok_ids: list[int] = []
    for t, res in zip(tasks, results):
        synced, msg = res
        if synced:
            ok_ids.append(t["id"])
        else:
            log.info("图纸后台同步 OSS 未成功（%s）contract=%s key=%s", msg, contract_id, t["key"])
    if ok_ids:
        db = SessionLocal()
        try:
            db.info["is_test"] = bool(is_test)
            rows = db.query(DrawingFile).filter(DrawingFile.id.in_(ok_ids)).all()
            for row in rows:
                row.synced = True
            db.commit()
        except Exception:  # noqa: BLE001
            log.exception("更新图纸 synced 状态失败 contract=%s", contract_id)
        finally:
            db.close()
    log.info("合同 %s 图纸后台同步 OSS：%d/%d", contract_id, len(ok_ids), len(tasks))


def _prewarm_drawings(paths: list[str], hide_texts: tuple[str, ...] = ()) -> None:
    """后台预热图纸标签落点缓存（小/中/大三档）。

    上传确认之后立刻跑，把「解析 PDF 找空白位置」这件慢活付掉。
    不预热也能用，只是第一次点打印要现场算（0.3~0.5s/页，几十张就很明显）。
    每个文件单独 try：单张图炸了不能拖累其余。
    """
    try:
        from app.drawing_pdf import prewarm_layout_cache
    except Exception as exc:  # noqa: BLE001
        log.info("跳过图纸预热（依赖不可用）：%s", exc)
        return
    # 一次传几百张的极端包里不必全预热：占着后台线程几分钟不划算，
    # 没预热的那部分第一次点打印时照常现场算，行为不变。
    limit = 200
    todo = paths[:limit]
    keywords = company_keywords(*hide_texts)
    started = time.time()
    pages = 0
    ok = 0
    for path in todo:
        try:
            n = prewarm_layout_cache(path, keywords=keywords)
            if n:
                pages += n
                ok += 1
        except Exception as exc:  # noqa: BLE001
            log.info("图纸预热失败 %s：%s", path, exc)
    log.info(
        "图纸落点预热：%d/%d 个文件（本轮共 %d），新算 %d 页×档，用时 %.1fs",
        ok, len(todo), len(paths), pages, time.time() - started,
    )


@router.delete("/contracts/{contract_id}/uploads/{upload_id}")
def discard_upload(contract_id: str, upload_id: str):
    """预览弹窗取消时清临时文件。"""
    # 网盘拉取批次被人工取消：标记 ignored，之后定时任务不再重复提示这批文件
    try:
        from app import baidu_pan_sync

        baidu_pan_sync.mark_batch_status(upload_id, "ignored", "人工取消预览")
    except Exception:  # noqa: BLE001
        pass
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


@router.get("/program-tasks", response_model=list[ProgramTaskOut])
def program_tasks(db: Session = Depends(get_db)):
    """编程页的程序任务：上传过资料的合同里，同时匹配到 PDF 与 STEP 的工单。

    口径（与「图纸」下载/打印保持同源，都是 drawing_files）：
      * 「上传了资料」= 该合同在 drawing_files 里有记录（结案清本地但记录与 OSS 保留）；
      * 「匹配」= order_id 非空且 match_by 不是 none（自动匹配或人工改绑都算）；
      * 同一工单下必须**同时**有 kind=pdf 的图纸和 kind=3d 的 STEP 族源文件。
        drawing_storage 把 .step/.stp/.igs/.x_t 等都归到 3d，现场给的不全是 .step，
        所以按 kind 判定、文件名照实返回，编程人员自己能核对具体是哪几份。
    """
    rows = (
        db.query(DrawingFile)
        .filter(
            scoped(db, DrawingFile),
            DrawingFile.order_id.isnot(None),
            DrawingFile.order_id != "",
            # 补列/早期数据可能留空串，和 none 一样都算「没匹配上」
            DrawingFile.match_by.notin_([MATCH_NONE, ""]),
        )
        .order_by(DrawingFile.contract_id, DrawingFile.order_id, DrawingFile.id)
        .all()
    )
    # 一个工单一个桶，桶里按类型分文件名；合同号取该工单第一条资料的（正常都相同）
    files: dict[str, dict] = defaultdict(
        lambda: {"pdf": [], "3d": [], "pdf_ids": [], "step_ids": [], "all": 0, "contract": ""}
    )
    for r in rows:
        if not r.order_id:
            continue
        bucket = files[r.order_id]
        bucket["all"] += 1
        if not bucket["contract"]:
            bucket["contract"] = r.contract_id
        if r.kind == KIND_PDF:
            bucket["pdf"].append(r.original_name)
            bucket["pdf_ids"].append(r.id)
        elif r.kind == KIND_3D:
            bucket["3d"].append(r.original_name)
            bucket["step_ids"].append(r.id)

    eligible = {
        oid: b for oid, b in files.items() if b["pdf"] and b["3d"]
    }
    if not eligible:
        return []
    ids = list(eligible)
    orders = (
        db.query(Order)
        .options(
            joinedload(Order.steps),
            joinedload(Order.materials),
            joinedload(Order.quality_results),
        )
        .filter(scoped(db, Order), Order.id.in_(ids))
        .all()
    )
    # 与 /api/orders 用同一组装函数，状态/合同/序号/质检口径不会漂
    contracts = _contract_map(db, ids)
    qualities = _quality_results_map(db, ids)
    producing = in_production_order_ids(db, ids)
    shipped = shipped_qty_map(db, ids)
    overridden = overridden_order_ids(db, ids)
    seqs = _label_seq_map(db, ids)
    # 最近一次 AI 出程序任务：一次查完按 target_id 取最新，列表上直接显示状态与产物
    ai_latest: dict[str, AiJob] = {}
    for j in (
        db.query(AiJob)
        .filter(AiJob.kind == "program", AiJob.target_id.in_(ids))
        .order_by(AiJob.id.desc())
        .all()
    ):
        ai_latest.setdefault(j.target_id, j)

    out = []
    for o in orders:
        b = eligible[o.id]
        cid, cstatus = contracts.get(o.id, (b["contract"], ""))
        data = _to_response(
            o, cid, cstatus, qualities.get(o.id, []), producing, shipped,
            o.id in overridden,
            contract_seq=seqs.get(o.id, ""),
            drawing_count=b["all"],
            drawing_pdf_count=len(b["pdf"]),
        )
        data["pdf_count"] = len(b["pdf"])
        data["step_count"] = len(b["3d"])
        data["pdf_files"] = b["pdf"]
        data["step_files"] = b["3d"]
        data["pdf_drawing_ids"] = b["pdf_ids"]
        data["step_drawing_ids"] = b["step_ids"]
        job = ai_latest.get(o.id)
        if job:
            data["ai_status"] = job.status or ""
            data["ai_job_id"] = job.id
            data["ai_error"] = job.error or ""
            if job.status == "done" and job.result_json:
                try:
                    ai_res = json.loads(job.result_json)
                    outputs = ai_res.get("outputs") if isinstance(ai_res, dict) else None
                    data["ai_outputs"] = outputs if isinstance(outputs, list) else []
                except ValueError:
                    data["ai_outputs"] = []
        out.append(data)

    def _seq_key(d):
        s = str(d.get("contract_seq") or "")
        return int(s) if s.isdigit() else 999999

    out.sort(key=lambda d: (d["contract_id"], _seq_key(d), d["id"]))
    return out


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


def _company_names_for_order(db: Session, order: Order) -> tuple[str, ...]:
    """抹图面公司信息的名字从合同来：甲方 party_a 为准，工单 customer 兜底。

    工单的 customer 是接单时从合同带过来的客户名；合同后来改了甲方，
    以合同为准但两个都遮，兼容历史工单与不同写法。都取不到就不遮盖。
    """
    row = (
        db.query(Contract.party_a)
        .join(ContractItem, ContractItem.contract_id == Contract.id)
        .filter(
            ContractItem.order_id == order.id,
            scoped(db, Contract),
            scoped(db, ContractItem),
        )
        .order_by(ContractItem.id)
        .first()
    )
    names = (row[0] if row else "", getattr(order, "customer", "") or "")
    return tuple(dict.fromkeys(x for x in names if x))


def _order_drawings_pdf_inputs(db: Session, order: Order):
    """组装生成带标签 PDF 所需的图纸清单 / 序号 / 遮盖公司名。"""
    drawings = (
        db.query(DrawingFile)
        .filter(DrawingFile.order_id == order.id)
        .order_by(DrawingFile.kind.desc(), DrawingFile.seq, DrawingFile.id)
        .all()
    )
    seq = _label_seq_map(db, [order.id]).get(order.id, "")
    # _out() 给前端的是 local_url；PDF 解析要用真实的相对路径，
    # 这里单独补一列，不然本地文件永远被当成「取不到」（只剩 OSS 那条路）。
    data = [
        {**_out(d), "local_path": d.local_path or "",
         "source": "本地" if d.local_path else "云端"}
        for d in drawings
    ]
    return data, seq, _company_names_for_order(db, order)


# 成品 PDF 缓存（整张工单的带标签图纸）。同一工单 + 同一标签尺寸复用上次生成的
# 字节结果；只有关联文件/订单信息变化（指纹变化）或前端点「重新出图」才重新生成。
# 放在 uploads/drawings/_cache/order_pdf 下，容器重建不丢、多个 worker 共享。
_ORDER_PDF_CACHE_VERSION = 1


def _order_pdf_fingerprint(order, seq, data, hide_texts, label_scale) -> str:
    parts = [
        f"v{_ORDER_PDF_CACHE_VERSION}",
        f"scale={float(label_scale):.4f}",
        "order=" + "|".join(str(x if x is not None else "") for x in (
            order.id, order.order_no, order.project_no, order.model,
            order.material_no, order.product, int(order.quantity or 0),
        )),
        f"seq={seq}",
        "hide=" + ";".join(hide_texts or ()),
    ]
    for d in data:
        sig = "|".join(str(x if x is not None else "") for x in (
            d.get("id"), d.get("kind"), d.get("seq"), d.get("original_name"),
            d.get("local_path"), d.get("oss_key"), d.get("size"),
        ))
        lp = d.get("local_path") or ""
        if lp:
            try:
                p = drawing_storage.resolve_rel(lp)
                if p.exists():
                    st = p.stat()
                    # 本地文件被替换（同名同路径但内容/时间变了）也要让缓存失效
                    sig += f"|{st.st_size}|{st.st_mtime_ns}"
            except Exception:  # noqa: BLE001
                pass
        parts.append(sig)
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()[:32]


def _order_pdf_cache_paths(order_id: str, label_scale: float, fp: str):
    folder = drawing_storage.ensure_root() / "_cache" / "order_pdf"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{drawing_storage.safe_name(order_id)}__{float(label_scale):.3f}__{fp}"
    return folder / f"{stem}.pdf", folder / f"{stem}.json", stem


def _order_pdf_state(db: Session, order: Order, label_scale: float) -> dict:
    """计算指纹与缓存路径（不生成 PDF），建缓存/查缓存/前端校验指纹共用。"""
    data, seq, hide_texts = _order_drawings_pdf_inputs(db, order)
    fp = _order_pdf_fingerprint(order, seq, data, hide_texts, label_scale)
    cache_pdf, cache_meta, stem = _order_pdf_cache_paths(order.id, label_scale, fp)
    return {
        "data": data, "seq": seq, "hide_texts": hide_texts,
        "fp": fp, "cache_pdf": cache_pdf, "cache_meta": cache_meta, "stem": stem,
    }


def _build_order_pdf(db: Session, order: Order, label_scale: float, *, refresh: bool = False):
    """一张工单 → 带标签的 PDF 字节 + 警告。单张下载与批量打印共用。

    默认走磁盘缓存：指纹（订单字段 + 图纸文件清单 + 本地文件大小/mtime + 标签尺寸）
    命中就直接读缓存；refresh=True（手动「重新出图」）跳过读取强制重生成并覆盖。
    """
    state = _order_pdf_state(db, order, label_scale)
    data, seq, hide_texts = state["data"], state["seq"], state["hide_texts"]
    cache_pdf, cache_meta, stem = state["cache_pdf"], state["cache_meta"], state["stem"]

    if not refresh and cache_pdf.exists():
        try:
            pdf_bytes = cache_pdf.read_bytes()
            if pdf_bytes:
                warnings: list[str] = []
                if cache_meta.exists():
                    try:
                        meta = json.loads(cache_meta.read_text(encoding="utf-8"))
                        warnings = list(meta.get("warnings") or [])
                    except (OSError, ValueError):
                        warnings = []
                return pdf_bytes, warnings
        except OSError:
            pass  # 缓存读失败就当未命中，继续重新生成

    pdf_bytes, warnings = build_order_pdf(
        order, seq, data, _resolve_drawing, label_scale=label_scale,
        hide_texts=hide_texts,
    )
    try:
        # 先写临时文件再原子替换，避免两个请求同时读半截 PDF
        tmp = cache_pdf.with_suffix(".pdf.tmp")
        tmp.write_bytes(pdf_bytes)
        tmp.replace(cache_pdf)
        mt = cache_meta.with_suffix(".json.tmp")
        mt.write_text(json.dumps({"warnings": warnings}, ensure_ascii=False), encoding="utf-8")
        mt.replace(cache_meta)
        # 清理同一工单同一尺寸下的旧指纹缓存（文件变更/重新出图后的历史版本）
        for old in cache_pdf.parent.glob(f"{drawing_storage.safe_name(order.id)}__{float(label_scale):.3f}__*"):
            if old.stem.startswith(stem):
                continue
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        log.warning("写入图纸 PDF 缓存失败 order=%s", order.id)
    return pdf_bytes, warnings


@router.post("/orders/pdf-batch")
def orders_drawings_pdf_batch(
    req: DrawingBatchPdfIn,
    db: Session = Depends(get_db),
):
    """批量打印图纸：按勾选顺序把多张工单的图纸合成一个 PDF。

    只接受「有可打印 PDF 图纸」的工单：3D 文件（kind=3d）算有图纸但打不出来，
    混进来会让打印队列里出现空页；这里逐张跳过并把原因带回前端。
    """
    ids = list(dict.fromkeys(req.order_ids))          # 去重且保序
    orders = db.query(Order).filter(Order.id.in_(ids)).all()
    by_id = {o.id: o for o in orders}

    printable_ids: set[str] = set()
    if ids:
        printable_ids = {
            oid
            for (oid,) in db.query(DrawingFile.order_id)
            .filter(
                scoped(db, DrawingFile),
                DrawingFile.order_id.in_(ids),
                DrawingFile.kind == "pdf",
            )
            .distinct()
        }

    warnings: list[str] = []
    parts: list[bytes] = []
    used = 0
    for oid in ids:
        order = by_id.get(oid)
        if not order:
            warnings.append(f"{oid}：工单不存在，已跳过")
            continue
        if oid not in printable_ids:
            warnings.append(f"{oid}：没有可打印的 PDF 图纸，已跳过")
            continue
        try:
            pdf, w = _build_order_pdf(db, order, req.label_scale)
            parts.append(pdf)
            used += 1
            warnings.extend(f"{oid}：{x}" for x in w)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"{oid}：生成失败（{str(exc)[:60]}），已跳过")
            log.warning("批量图纸生成失败 %s: %s", oid, exc)

    if not parts:
        raise HTTPException(400, "所选工单都没有可打印的图纸")

    pdf = merge_pdfs(parts)
    filename = quote(f"图纸批量-{used}张.pdf")
    return StreamingResponse(
        iter([pdf]),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
            "X-Drawing-Warnings": quote("；".join(warnings[:8])) if warnings else "",
            "X-Drawing-Orders": str(used),
        },
    )


@router.get("/orders/{order_id}/pdf/meta")
def order_drawings_pdf_meta(
    order_id: str,
    label_scale: float = Query(0.7, ge=0.35, le=1.4),
    db: Session = Depends(get_db),
):
    """轻量校验接口：返回当前图纸 PDF 内容指纹与是否已有缓存。

    前端打开弹窗时先用内存里的 PDF 秒开，再调这里比对指纹：
    文件/订单没变什么都不用传（省掉几 MB PDF 传输）；变了再重新拉。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    state = _order_pdf_state(db, order, label_scale)
    try:
        cached = bool(state["cache_pdf"].exists() and state["cache_pdf"].stat().st_size > 0)
    except OSError:
        cached = False
    return {"fingerprint": state["fp"], "cached": cached}


@router.get("/orders/{order_id}/pdf")
def order_drawings_pdf(
    order_id: str,
    label_scale: float = Query(0.7, ge=0.35, le=1.4),
    refresh: bool = Query(False),
    db: Session = Depends(get_db),
):
    """下载/打印图纸 PDF：原始 PDF 每页原样保留，在空白处叠一张订单码标签。

    label_scale 是标签尺寸系数（1.0 = 热敏标签原尺寸 80mm 宽）。
    前端图纸弹窗里可以调，调完重新请求就是新尺寸，不用改代码。
    refresh=true 表示手动「重新出图」：忽略缓存强制重新生成。
    """
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, "工单不存在")
    try:
        pdf, warnings = _build_order_pdf(db, order, label_scale, refresh=refresh)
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


# ---- 编程页「3D 视图」：按资料记录直出 STEP 源文件 ----
# occt-import-js（浏览器端 OpenCascade WASM）目前只吃 STEP/IGES 文本格式，
# 其它 3D 族源文件（.sldprt/.x_t/.igs 等）不能交给它，否则会静默给出空模型。
STEP_VIEW_EXTS = {".step", ".stp"}
MAX_STEP_VIEW_BYTES = 40 * 1024 * 1024


@router.get("/3d/{drawing_id}/content")
def step_3d_content(drawing_id: int, db: Session = Depends(get_db)):
    """给编程页新标签页的 3D 查看器读 STEP 源文件用。

    不直接让前端拼 _out() 里的 local_url：合同结案会 purge_local 清掉本地热缓存，
    而 drawing_files 记录与 OSS 档案仍在。_resolve_drawing 先查本地、再按 oss_key
    回源到 _cache，跟图纸 PDF 打印是同一条路径，避免「列表里显示有 STEP、点开 404」。
    路由挂在 drawings.router 上，登录态与 scoped 数据隔离沿用 include_router 的 AUTH。
    """
    row = (
        db.query(DrawingFile)
        .filter(scoped(db, DrawingFile), DrawingFile.id == drawing_id)
        .first()
    )
    if not row:
        raise HTTPException(404, "资料文件不存在")
    if row.kind != KIND_3D:
        raise HTTPException(400, "该文件不是 3D 源文件")
    ext = Path(row.original_name or "").suffix.lower()
    if ext not in STEP_VIEW_EXTS:
        raise HTTPException(
            400,
            "3D 视图目前只支持 .step / .stp；IGES、SolidWorks 原生格式等暂不支持",
        )
    data = {**_out(row), "local_path": row.local_path or ""}
    path = _resolve_drawing(data)
    if not path or not path.exists():
        raise HTTPException(404, "STEP 源文件本地与云端都取不到，请重新上传合同资料")
    size = path.stat().st_size
    if size > MAX_STEP_VIEW_BYTES:
        raise HTTPException(413, "STEP 文件超过 40 MB，浏览器端解析会卡住，请先拆件或换小模型")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=row.original_name or path.name,
        content_disposition_type="inline",
    )


@router.get("/{drawing_id}/download")
def download_drawing(drawing_id: int, db: Session = Depends(get_db)):
    """下载资料原始文件（PDF 图纸 / STEP / 3D / 其它），保留原文件名。

    编程页「资料文件」列的 PDF / STEP 标签点击下载走这里；文件定位与 3D 视图、
    图纸打印同一条路径（本地热缓存 → OSS 回源），合同结案清本地后仍可下载。
    """
    row = (
        db.query(DrawingFile)
        .filter(scoped(db, DrawingFile), DrawingFile.id == drawing_id)
        .first()
    )
    if not row:
        raise HTTPException(404, "资料文件不存在")
    data = {**_out(row), "local_path": row.local_path or ""}
    path = _resolve_drawing(data)
    if not path or not path.exists():
        raise HTTPException(404, "资料文件本地与云端都取不到，请重新上传合同资料")
    return FileResponse(
        path,
        media_type="application/octet-stream",
        filename=row.original_name or path.name,
        content_disposition_type="attachment",
    )

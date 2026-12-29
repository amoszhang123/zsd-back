"""报价图纸材料估价接口：材质价格表维护 + 报价关联图纸上传/解析/算价写回。"""

from __future__ import annotations

import logging
import re
import shutil
import uuid
from collections import Counter
from datetime import date
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import ai_client, ai_providers, audit, drawing_storage, quote_archive
from app.config import settings
from app.database import SessionLocal, get_db, scoped
from app.invoice_storage import ensure_root
from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteAttachment, QuoteDrawing
from app.routers.ai import _require_quote_module
from app.quote_material import (
    canonical_material,
    compute_drawing_row,
    estimate_market_prices,
    item_raw_material_costs,
    match_material_price,
    match_quote_item,
    parse_drawing_pdf,
    recognize_drawing_dimensions,
)
from app.schemas.quote import (
    MaterialPriceAiIn,
    MaterialPriceAiItem,
    MaterialPriceAiOut,
    MaterialPriceIn,
    MaterialPriceOut,
    MaterialPriceUpdate,
    QuoteApplyIn,
    QuoteApplyOut,
    QuoteArchiveConfirmIn,
    QuoteArchiveConfirmOut,
    QuoteAttachmentOut,
    QuoteDrawingOut,
    QuoteDrawingUpdate,
)

router = APIRouter(prefix="/api", tags=["quote_material"])
log = logging.getLogger(__name__)

MAX_PDF_BYTES = 50 * 1024 * 1024
QUOTE_DIR = "quotes"


def _safe_seg(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or ""))[:80] or "quote"


def _quote_or_404(db: Session, quote_id: str) -> Quote:
    quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not quote:
        raise HTTPException(404, f"报价记录单不存在: {quote_id}")
    return quote


def _quote_items(db: Session, quote_id: str) -> list[QuoteItem]:
    return (
        db.query(QuoteItem)
        .filter(QuoteItem.quote_id == quote_id)
        .order_by(QuoteItem.seq, QuoteItem.id)
        .all()
    )


def _prices(db: Session) -> list[MaterialPrice]:
    return db.query(MaterialPrice).order_by(MaterialPrice.id).all()


def _drawing_out(
    d: QuoteDrawing,
    items_by_id: dict[int, QuoteItem],
    prices: list[MaterialPrice],
    markup: float,
) -> QuoteDrawingOut:
    calc = compute_drawing_row(d, items_by_id, prices, markup)
    return QuoteDrawingOut(
        id=d.id,
        quote_id=d.quote_id,
        item_id=d.item_id,
        original_name=d.original_name,
        url=f"/api/uploads/{d.local_path}" if d.local_path else "",
        size=d.size or 0,
        drawing_no=d.drawing_no or "",
        part_name=d.part_name or "",
        material=d.material or "",
        weight_value=d.weight_value,
        weight_unit=d.weight_unit or "g",
        part_length=d.part_length,
        part_width=d.part_width,
        part_thickness=d.part_thickness,
        match_by=d.match_by or "",
        parse_state=d.parse_state or "done",
        note=d.note or "",
        created_at=d.created_at,
        **calc,
    )


def _mp_out(p: MaterialPrice) -> MaterialPriceOut:
    return MaterialPriceOut(
        id=p.id,
        name=p.name or "",
        aliases=p.aliases or "",
        density=float(p.density or 0),
        price_per_kg=float(p.price_per_kg or 0),
        remark=p.remark or "",
        active=bool(p.active),
        updated_at=p.updated_at,
    )


# ------------------------------------------------------------ 材质价格表
@router.get("/material-prices", response_model=list[MaterialPriceOut])
def list_material_prices(db: Session = Depends(get_db)):
    return [_mp_out(p) for p in _prices(db)]


@router.post("/material-prices", response_model=MaterialPriceOut)
def create_material_price(req: MaterialPriceIn, db: Session = Depends(get_db)):
    name = req.name.strip()
    if not name:
        raise HTTPException(400, "材质名称不能为空")
    dup = db.query(MaterialPrice).filter(func.lower(MaterialPrice.name) == name.lower()).first()
    if dup:
        raise HTTPException(400, f"材质「{name}」已存在")
    p = MaterialPrice(
        name=name,
        aliases=(req.aliases or "").strip(),
        density=float(req.density or 0),
        price_per_kg=float(req.price_per_kg or 0),
        price_unit="kg",
        remark=(req.remark or "").strip(),
        active=bool(req.active),
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _mp_out(p)


def _compact_name(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


@router.post("/material-prices/ai-refresh", response_model=MaterialPriceAiOut)
def refresh_material_prices_ai(
    req: MaterialPriceAiIn,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
):
    """手动触发：调用 AI 获取材质最新市场参考价，并写入材料单价（元/公斤）。

    不传 ids 时刷新所有启用中的材质；返回每条的前后价格与 AI 依据，记一条审计。
    AI 结果为行情估算，界面会提示人工核对后再用于报价。
    """
    if not settings.ai_enabled:
        raise HTTPException(400, "AI 功能未启用（服务器 .env 设置 AI_ENABLED=true 并重建容器）")
    if not ai_client.configured():
        raise HTTPException(503, f"{ai_providers.missing_key_message()}，无法使用 AI 询价")

    query = db.query(MaterialPrice)
    if req.ids:
        query = query.filter(MaterialPrice.id.in_([int(i) for i in req.ids]))
    else:
        query = query.filter(MaterialPrice.active == True)  # noqa: E712
    targets = query.order_by(MaterialPrice.id).all()
    if not targets:
        raise HTTPException(400, "没有可询价的材质（请先启用材质或传入 ids）")

    materials = [
        {
            "id": p.id,
            "name": p.name or "",
            "aliases": p.aliases or "",
            "density_g_cm3": float(p.density or 0),
            # 模型按元/吨理解行情价；当前维护的元/公斤 ×1000 换算成元/吨传给它
            "current_price_per_ton": round(float(p.price_per_kg or 0) * 1000, 2),
        }
        for p in targets
    ]
    try:
        suggestions, summary, market_date, usage = estimate_market_prices(
            materials, today=date.today().isoformat()
        )
    except ai_client.LlmError as exc:
        raise HTTPException(503, f"AI 询价失败：{exc}")

    by_id: dict[int, dict] = {}
    by_name: dict[str, dict] = {}
    for row in suggestions:
        if row.get("id") is not None:
            by_id[row["id"]] = row
        if row.get("name"):
            by_name[_compact_name(row["name"])] = row

    model = ai_providers.provider_config(db=db)["model"]
    items: list[MaterialPriceAiItem] = []
    changes: list[dict] = []
    updated = 0
    for p in targets:
        s = by_id.get(p.id) or by_name.get(_compact_name(p.name))
        before = round(float(p.price_per_kg or 0), 4)
        price = (s or {}).get("price_per_kg")
        if price is None:
            items.append(MaterialPriceAiItem(
                id=p.id, name=p.name or "", before=before, after=before,
                range_low=(s or {}).get("range_low"), range_high=(s or {}).get("range_high"),
                confidence=float((s or {}).get("confidence") or 0),
                basis=str((s or {}).get("basis") or ""),
                applied=False,
                reason="模型未返回有效价格" if s else "模型未返回该材质",
            ))
            continue
        p.price_per_kg = price
        p.price_unit = "kg"
        updated += 1
        items.append(MaterialPriceAiItem(
            id=p.id, name=p.name or "", before=before, after=price,
            range_low=(s or {}).get("range_low"), range_high=(s or {}).get("range_high"),
            confidence=float((s or {}).get("confidence") or 0),
            basis=str((s or {}).get("basis") or ""),
            applied=True,
        ))
        changes.append({
            "field": f"{p.name} 材料单价"[:40],
            "label": f"{p.name} 元/公斤"[:60],
            "before": f"{before:g}",
            "after": f"{price:g}",
        })

    if updated:
        tokens = int(usage.get("prompt_tokens") or 0) + int(usage.get("completion_tokens") or 0)
        audit.record(
            db,
            action="material_ai",
            module="quotes",
            target_id="material_prices",
            target_label="材质价格表",
            summary=(
                f"AI 获取材质市场价：更新 {updated}/{len(targets)} 条"
                f"（行情日期 {market_date or '未返回'}，模型 {model}，token {tokens}）"
            ),
            changes=changes,
        )
    db.commit()
    return MaterialPriceAiOut(
        total=len(targets),
        updated=updated,
        model=model,
        market_date=market_date,
        summary=summary,
        items=items,
    )


@router.patch("/material-prices/{price_id}", response_model=MaterialPriceOut)
def update_material_price(
    price_id: int, req: MaterialPriceUpdate, db: Session = Depends(get_db)
):
    p = db.query(MaterialPrice).filter(MaterialPrice.id == price_id).first()
    if not p:
        raise HTTPException(404, "材质价格不存在")
    fields = req.model_fields_set
    if "name" in fields:
        name = (req.name or "").strip()
        if not name:
            raise HTTPException(400, "材质名称不能为空")
        dup = (
            db.query(MaterialPrice)
            .filter(
                func.lower(MaterialPrice.name) == name.lower(),
                MaterialPrice.id != price_id,
            )
            .first()
        )
        if dup:
            raise HTTPException(400, f"材质「{name}」已存在")
        p.name = name
    if "aliases" in fields:
        p.aliases = (req.aliases or "").strip()
    if "density" in fields:
        p.density = float(req.density or 0)
    if "price_per_kg" in fields:
        p.price_per_kg = float(req.price_per_kg or 0)
        p.price_unit = "kg"
    if "remark" in fields:
        p.remark = (req.remark or "").strip()
    if "active" in fields:
        p.active = bool(req.active)
    db.commit()
    db.refresh(p)
    return _mp_out(p)


@router.delete("/material-prices/{price_id}")
def delete_material_price(price_id: int, db: Session = Depends(get_db)):
    p = db.query(MaterialPrice).filter(MaterialPrice.id == price_id).first()
    if not p:
        raise HTTPException(404, "材质价格不存在")
    db.delete(p)
    db.commit()
    return {"ok": True}


# ------------------------------------------------------------ 报价关联图纸
@router.get("/quotes/{quote_id}/drawings", response_model=list[QuoteDrawingOut])
def list_quote_drawings(quote_id: str, db: Session = Depends(get_db)):
    quote = _quote_or_404(db, quote_id)
    items_by_id = {it.id: it for it in _quote_items(db, quote_id)}
    prices = _prices(db)
    rows = (
        db.query(QuoteDrawing)
        .filter(QuoteDrawing.quote_id == quote_id)
        .order_by(QuoteDrawing.id)
        .all()
    )
    markup = float(quote.material_markup if quote.material_markup is not None else 5.0)
    return [_drawing_out(d, items_by_id, prices, markup) for d in rows]


def _drawing_counts(db: Session, quote_id: str, exclude_id: int | None = None) -> Counter[int]:
    q = db.query(QuoteDrawing.item_id, func.count(QuoteDrawing.id)).filter(
        scoped(db, QuoteDrawing),
        QuoteDrawing.quote_id == quote_id,
        QuoteDrawing.item_id.isnot(None),
    )
    if exclude_id is not None:
        q = q.filter(QuoteDrawing.id != exclude_id)
    return Counter({int(i): int(n) for i, n in q.group_by(QuoteDrawing.item_id).all()})


def _parse_drawing_task(quote_id: str, drawing_id: int, name: str, is_test: bool) -> None:
    """后台解析一张刚上传的图纸 PDF：标题栏文本 + AI 读图识别长/宽/厚 → 匹配明细。

    上传接口只负责校验落盘并立即返回，慢的 pdfplumber/视觉模型都放在这里跑：
    单个 PDF 的 AI 读图可能要几十秒到两分钟，放在请求里会顶穿前端/网关超时。
    """
    def _session() -> Session:
        s = SessionLocal()
        s.info["is_test"] = is_test
        return s

    try:
        # 第一段：只取路径，先关会话，避免 AI 调用期间一直占着数据库事务
        db = _session()
        try:
            row = (
                db.query(QuoteDrawing)
                .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                .first()
            )
            if not row or (row.parse_state or "done") != "pending":
                return
            rel = row.local_path or ""
        finally:
            db.close()
        root = ensure_root().resolve()
        path = (root / rel).resolve() if rel else None
        if path is None or not path.is_relative_to(root) or not path.exists():
            db = _session()
            try:
                row = (
                    db.query(QuoteDrawing)
                    .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                    .first()
                )
                if row and (row.parse_state or "done") == "pending":
                    row.parse_state = "done"
                    row.note = "图纸文件丢失或已被删除，请重新上传"
                    db.commit()
            finally:
                db.close()
            return

        data = path.read_bytes()
        db = _session()
        try:
            prices = _prices(db)
        finally:
            db.close()

        parsed = parse_drawing_pdf(data, prices, name)
        # 图纸外形尺寸（长/宽/厚）：视觉模型读图 + 标题栏文本互补；失败不阻断上传
        vision, vision_note = recognize_drawing_dimensions(data)
        part_length = vision.get("part_length")
        part_width = vision.get("part_width")
        part_thickness = vision.get("part_thickness")

        drawing_no = parsed["drawing_no"] or vision.get("drawing_no") or ""
        part_name = parsed["part_name"] or vision.get("part_name") or ""
        material = parsed["material"]
        if not material and vision.get("material"):
            raw_vis_material = vision["material"]
            material = canonical_material(raw_vis_material, prices) or raw_vis_material

        # 第二段：写回结果；期间若图纸已被删除或人工处理过（parse_state 已不是 pending）就放弃
        db = _session()
        try:
            row = (
                db.query(QuoteDrawing)
                .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                .first()
            )
            if not row or (row.parse_state or "done") != "pending":
                return
            items = _quote_items(db, quote_id)
            if row.item_id is not None:
                # 资料上传确认时已按预览/人工改绑写入关联明细，后台解析不再覆盖
                resolved_item_id = row.item_id
                match_by = row.match_by or "manual"
                match_note = ""
            else:
                resolved_item_id, match_by, match_note = match_quote_item(
                    filename=name,
                    drawing_no=drawing_no,
                    part_name=part_name,
                    items=items,
                    existing_counts=_drawing_counts(db, quote_id, exclude_id=drawing_id),
                )
            if not material and resolved_item_id is not None:
                item = next((i for i in items if i.id == resolved_item_id), None)
                if item is not None and (item.brand or "").strip():
                    material = canonical_material(item.brand.strip(), prices)
            notes = [
                x
                for x in (
                    parsed.get("note") or "",
                    vision_note,
                    vision.get("hint") or "",
                    match_note,
                )
                if x
            ]
            row.item_id = resolved_item_id
            row.drawing_no = drawing_no[:128]
            row.part_name = part_name[:200]
            row.material = (material or "")[:100]
            row.weight_value = parsed["weight_value"]
            row.weight_unit = parsed["weight_unit"] or "g"
            row.part_length = part_length
            row.part_width = part_width
            row.part_thickness = part_thickness
            row.match_by = match_by
            row.parse_state = "done"
            row.note = "；".join(notes)[:500]
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - 后台失败要落回界面，不能让图纸永远停在识别中
        log.exception("后台解析报价图纸失败 quote=%s drawing=%s", quote_id, drawing_id)
        try:
            db = _session()
            try:
                row = (
                    db.query(QuoteDrawing)
                    .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                    .first()
                )
                if row and (row.parse_state or "done") == "pending":
                    row.parse_state = "done"
                    row.note = f"图纸解析失败（{str(exc)[:120]}），长/宽/厚请手动填写"
                    db.commit()
            finally:
                db.close()
        except Exception:  # noqa: BLE001
            log.exception("回写图纸解析失败状态出错 quote=%s drawing=%s", quote_id, drawing_id)


def _sync_material_prices_after_recalc(
    db: Session, quote_id: str, drawing: QuoteDrawing
) -> list[dict]:
    """图纸尺寸重算后，联动重算由材料成本推导出的明细报价单价。

    只动 price_source 为 material（「计算并写入单价」）或 ai（按原料算的建议价）的明细：
    两者口径都是 原料材料成本 × (1 + 上浮%)；人工改过价（human）或未填价的明细保持不动。
    返回改前/改后列表供操作记录，明细对象已在本事务里改好（不 commit）。
    """
    if drawing.item_id is None:
        return []
    quote = db.query(Quote).filter(Quote.id == quote_id).first()
    markup = float(quote.material_markup if quote and quote.material_markup is not None else 5.0)
    db.flush()
    items = _quote_items(db, quote_id)
    raw_costs = item_raw_material_costs(db, quote_id, items)
    changes: list[dict] = []
    for it in items:
        if (it.price_source or "") not in ("material", "ai"):
            continue
        cost = raw_costs.get(it.id)
        if cost is None:
            continue
        new_price = round(float(cost) * (1 + markup / 100.0), 2)
        old = it.price
        if old is not None and abs(float(old) - new_price) <= 1e-9:
            continue
        it.price = new_price
        label = f"#{it.seq} {it.product or it.material_no or ''}".strip()
        changes.append({
            "field": label[:40],
            "label": f"{label} 单价"[:60],
            "before": "未填" if old is None else f"{old:g}",
            "after": f"{new_price:g}",
        })
    if changes:
        audit.record(
            db,
            action="material_estimate",
            module="quotes",
            target_id=quote_id,
            target_label=f"报价记录单 {quote_id}",
            summary=(
                f"图纸尺寸重算后联动更新 {len(changes)} 条明细报价单价"
                f"（原料成本×(1+上浮 {markup:g}%)）"
            ),
            changes=changes,
        )
    return changes


def _recalc_drawing_dimensions_task(
    quote_id: str, drawing_id: int, is_test: bool, actor: dict | None = None
) -> None:
    """后台重算一张已有图纸的零件长/宽/厚（只更新尺寸与识别信息，保留人工关联/材质）。

    用于修正旧算法算错的尺寸：重新从本地 PDF 跑标题栏解析 + 矢量几何/视觉读图，
    识别成功覆盖三个尺寸；一个都识别不到时保留原值并在 note 说明。
    尺寸变了还会联动重算原料尺寸/成本，并把由材料成本推导的明细报价单价一并更新。
    """
    def _session() -> Session:
        s = SessionLocal()
        s.info["is_test"] = is_test
        if actor:
            audit.set_actor(s, actor)
        return s

    db = _session()
    try:
        row = (
            db.query(QuoteDrawing)
            .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
            .first()
        )
        if not row or (row.parse_state or "done") != "pending":
            return
        rel = row.local_path or ""
        name = row.original_name or ""
    finally:
        db.close()

    root = ensure_root().resolve()
    path = (root / rel).resolve() if rel else None
    if path is None or not path.is_relative_to(root) or not path.exists():
        db = _session()
        try:
            row = (
                db.query(QuoteDrawing)
                .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                .first()
            )
            if row and (row.parse_state or "done") == "pending":
                row.parse_state = "done"
                row.note = "图纸文件已丢失，无法重新计算，请删除后重新上传"
                db.commit()
        finally:
            db.close()
        return

    try:
        data = path.read_bytes()
        db = _session()
        try:
            prices = _prices(db)
        finally:
            db.close()

        parsed = parse_drawing_pdf(data, prices, name)
        vision, vision_note = recognize_drawing_dimensions(data)

        def _dim(key: str) -> float | None:
            value = vision.get(key)
            if value is None:
                return None
            try:
                num = float(value)
            except (TypeError, ValueError):
                return None
            return round(num, 2) if 0 < num <= 20000 else None

        dims = {
            "part_length": _dim("part_length"),
            "part_width": _dim("part_width"),
            "part_thickness": _dim("part_thickness"),
        }
        notes: list[str] = []
        if any(v is not None for v in dims.values()):
            notes.extend(x for x in (vision_note, vision.get("hint") or "") if x)
        else:
            notes.append("重新识别未取得有效尺寸，已保留原尺寸")

        db = _session()
        try:
            row = (
                db.query(QuoteDrawing)
                .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                .first()
            )
            if not row or (row.parse_state or "done") != "pending":
                return
            if any(v is not None for v in dims.values()):
                row.part_length = dims["part_length"]
                row.part_width = dims["part_width"]
                row.part_thickness = dims["part_thickness"]
            # 仅在原本为空时补图号/名称/材质，不覆盖用户手工选择
            if not (row.drawing_no or "").strip():
                row.drawing_no = (parsed.get("drawing_no") or vision.get("drawing_no") or "")[:128]
            if not (row.part_name or "").strip():
                row.part_name = (parsed.get("part_name") or vision.get("part_name") or "")[:200]
            if not (row.material or "").strip():
                material = parsed.get("material") or ""
                if not material and vision.get("material"):
                    raw_mat = vision["material"]
                    material = canonical_material(raw_mat, prices) or raw_mat
                row.material = (material or "")[:100]
            if any(v is not None for v in dims.values()):
                # 尺寸变了：原料尺寸/重量/成本和明细里的报价单价要跟着重算
                price_changes = _sync_material_prices_after_recalc(db, quote_id, row)
                if price_changes:
                    notes.append(f"已联动更新 {len(price_changes)} 条明细报价单价")
            row.parse_state = "done"
            row.note = "；".join(dict.fromkeys(n for n in notes if n))[:500] or "已重新计算图纸尺寸"
            db.commit()
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - 后台失败要落回界面，别卡在识别中
        log.exception("重新计算报价图纸尺寸失败 quote=%s drawing=%s", quote_id, drawing_id)
        db = _session()
        try:
            row = (
                db.query(QuoteDrawing)
                .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
                .first()
            )
            if row and (row.parse_state or "done") == "pending":
                row.parse_state = "done"
                row.note = f"重新计算图纸尺寸失败（{str(exc)[:120]}），已保留原值"
                db.commit()
        except Exception:  # noqa: BLE001
            log.exception("回写重算失败状态出错 quote=%s drawing=%s", quote_id, drawing_id)
        finally:
            db.close()


@router.post("/quotes/{quote_id}/drawings/{drawing_id}/recalc", response_model=QuoteDrawingOut)
def recalc_quote_drawing_dimensions(
    quote_id: str,
    drawing_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """重新计算一张已有图纸的尺寸（长/宽/厚）：后台重跑解析+读图，前端轮询结果。"""
    quote = _quote_or_404(db, quote_id)
    d = (
        db.query(QuoteDrawing)
        .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
        .first()
    )
    if not d:
        raise HTTPException(404, "报价图纸不存在")
    if (d.parse_state or "done") == "pending":
        raise HTTPException(409, "图纸正在识别中，请稍候再试")
    rel = d.local_path or ""
    root = ensure_root().resolve()
    path = (root / rel).resolve() if rel else None
    if path is None or not path.is_relative_to(root) or not path.exists():
        raise HTTPException(400, "图纸文件已丢失，无法重新计算，请删除后重新上传")
    d.parse_state = "pending"
    d.note = "正在重新识别材质与尺寸，请稍候…"
    db.commit()
    db.refresh(d)
    background_tasks.add_task(
        _recalc_drawing_dimensions_task,
        quote_id, drawing_id, bool(db.info.get("is_test")),
        dict(db.info.get("audit_actor") or {}),
    )
    items = _quote_items(db, quote_id)
    items_by_id = {it.id: it for it in items}
    prices = _prices(db)
    markup = float(quote.material_markup if quote.material_markup is not None else 5.0)
    return _drawing_out(d, items_by_id, prices, markup)


@router.post("/quotes/{quote_id}/drawings", response_model=list[QuoteDrawingOut])
async def upload_quote_drawings(
    quote_id: str,
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    """接收图纸 PDF 立即返回（parse_state=pending），解析与 AI 读图在后台跑。"""
    quote = _quote_or_404(db, quote_id)
    if not files:
        raise HTTPException(400, "请选择要上传的图纸 PDF")
    folder = ensure_root() / QUOTE_DIR / _safe_seg(quote_id)
    folder.mkdir(parents=True, exist_ok=True)
    is_test = bool(db.info.get("is_test"))

    created: list[QuoteDrawing] = []
    tasks: list[tuple[int, str]] = []
    written: list[Path] = []
    try:
        for f in files:
            name = (f.filename or "").strip()
            if not name.lower().endswith(".pdf"):
                raise HTTPException(400, f"「{name or '未命名文件'}」不是 PDF 文件，仅支持 .pdf 图纸")
            data = await f.read()
            if not data:
                raise HTTPException(400, f"「{name}」是空文件")
            if len(data) > MAX_PDF_BYTES:
                raise HTTPException(400, f"「{name}」超过 50MB 上限")
            if not data[:5] == b"%PDF-":
                raise HTTPException(400, f"「{name}」不是有效的 PDF 文件")
            rel = f"{QUOTE_DIR}/{_safe_seg(quote_id)}/{uuid.uuid4().hex}.pdf"
            dest = ensure_root() / rel
            dest.write_bytes(data)
            written.append(dest)
            row = QuoteDrawing(
                quote_id=quote_id,
                item_id=None,
                original_name=name[:512],
                local_path=rel,
                size=len(data),
                drawing_no="",
                part_name="",
                material="",
                weight_unit="g",
                match_by="",
                parse_state="pending",
                note="AI 正在识别材质与尺寸，请稍候…",
            )
            db.add(row)
            db.flush()
            created.append(row)
            tasks.append((row.id, name[:512]))
        db.commit()
    except Exception:
        # 校验中途失败：把这次已落盘的文件清掉，不在 quotes 目录留孤儿
        for p in written:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    for row_id, name in tasks:
        background_tasks.add_task(_parse_drawing_task, quote_id, row_id, name, is_test)

    items = _quote_items(db, quote_id)
    prices = _prices(db)
    items_by_id = {it.id: it for it in items}
    markup = float(quote.material_markup if quote.material_markup is not None else 5.0)
    return [_drawing_out(d, items_by_id, prices, markup) for d in created]


@router.patch("/quotes/{quote_id}/drawings/{drawing_id}", response_model=QuoteDrawingOut)
def update_quote_drawing(
    quote_id: str,
    drawing_id: int,
    req: QuoteDrawingUpdate,
    db: Session = Depends(get_db),
):
    quote = _quote_or_404(db, quote_id)
    d = (
        db.query(QuoteDrawing)
        .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
        .first()
    )
    if not d:
        raise HTTPException(404, "报价图纸不存在")
    if (d.parse_state or "done") == "pending":
        raise HTTPException(409, "图纸正在 AI 识别中，请稍候再修改")
    items = _quote_items(db, quote_id)
    items_by_id = {it.id: it for it in items}
    prices = _prices(db)
    fields = req.model_fields_set
    if "item_id" in fields:
        if req.item_id is None:
            d.item_id = None
            d.match_by = "none"
        else:
            if req.item_id not in items_by_id:
                raise HTTPException(400, "关联的报价明细不属于当前报价单")
            d.item_id = req.item_id
            d.match_by = "manual"
    if "material" in fields:
        raw = (req.material or "").strip()
        d.material = canonical_material(raw, prices) if raw else ""
    if "weight_value" in fields:
        if req.weight_value is None:
            d.weight_value = None
        else:
            if req.weight_value <= 0:
                raise HTTPException(400, "重量必须大于 0")
            d.weight_value = float(req.weight_value)
    if "weight_unit" in fields:
        unit = (req.weight_unit or "").strip().lower()
        if unit not in ("g", "kg"):
            raise HTTPException(400, "重量单位只能是 g 或 kg")
        d.weight_unit = unit
    if "drawing_no" in fields:
        d.drawing_no = (req.drawing_no or "").strip()[:128]
    if "part_name" in fields:
        d.part_name = (req.part_name or "").strip()[:200]
    # 零件外包络尺寸（mm）：清空传 null；填写必须 >0 且不超过 20000mm
    for key, label in (
        ("part_length", "长"),
        ("part_width", "宽"),
        ("part_thickness", "厚"),
    ):
        if key in fields:
            val = getattr(req, key)
            if val is None:
                setattr(d, key, None)
            else:
                try:
                    num = float(val)
                except (TypeError, ValueError):
                    raise HTTPException(400, f"零件{label}必须是数字（mm）")
                if not (0 < num <= 20000):
                    raise HTTPException(400, f"零件{label}必须大于 0 且不超过 20000 mm")
                setattr(d, key, round(num, 2))
    db.commit()
    db.refresh(d)
    markup = float(quote.material_markup if quote.material_markup is not None else 5.0)
    return _drawing_out(d, items_by_id, prices, markup)


@router.delete("/quotes/{quote_id}/drawings/{drawing_id}")
def delete_quote_drawing(quote_id: str, drawing_id: int, db: Session = Depends(get_db)):
    _quote_or_404(db, quote_id)
    d = (
        db.query(QuoteDrawing)
        .filter(QuoteDrawing.id == drawing_id, QuoteDrawing.quote_id == quote_id)
        .first()
    )
    if not d:
        raise HTTPException(404, "报价图纸不存在")
    rel = d.local_path
    db.delete(d)
    db.commit()
    if rel:
        try:
            root = ensure_root().resolve()
            path = (root / rel).resolve()
            if path.is_relative_to(root):
                path.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - 文件删不掉不影响记录删除
            pass
    return {"ok": True}


@router.post("/quotes/{quote_id}/drawings/apply", response_model=QuoteApplyOut)
def apply_quote_material(
    quote_id: str, req: QuoteApplyIn, db: Session = Depends(get_db)
):
    quote = _quote_or_404(db, quote_id)
    items = _quote_items(db, quote_id)
    items_by_id = {it.id: it for it in items}
    prices = _prices(db)
    markup = round(float(req.markup_percent), 2)
    query = db.query(QuoteDrawing).filter(QuoteDrawing.quote_id == quote_id)
    if req.drawing_ids is not None:
        query = query.filter(QuoteDrawing.id.in_(req.drawing_ids))
    drawings = query.order_by(QuoteDrawing.id).all()

    quote.material_markup = markup
    applied = 0
    skipped: list[dict] = []
    applied_items: list[int] = []
    seen_items: set[int] = set()
    changes: list[dict] = []
    for d in drawings:
        calc = compute_drawing_row(d, items_by_id, prices, markup)
        if not calc["can_apply"]:
            skipped.append({
                "drawing_id": d.id,
                "file": d.original_name,
                "reason": calc["block_reason"] or "无法计算",
            })
            continue
        item_id = int(d.item_id)
        if item_id in seen_items:
            skipped.append({
                "drawing_id": d.id,
                "file": d.original_name,
                "reason": "同一明细已由另一张图纸算价，本张跳过",
            })
            continue
        item = items_by_id[item_id]
        old = item.price
        new = calc["estimated_price"]
        item.price = new
        item.price_source = "material"
        seen_items.add(item_id)
        applied += 1
        applied_items.append(item_id)
        old_text = "未填" if old is None else f"{old:g}"
        changes.append({
            "field": f"#{item.seq} {item.product or item.material_no}"[:40],
            "label": f"#{item.seq} {item.product or item.material_no} 单价"[:60],
            "before": old_text,
            "after": f"{new:g}" if new is not None else "",
        })
    if applied:
        audit.record(
            db,
            action="material_estimate",
            module="quotes",
            target_id=quote_id,
            target_label=f"报价记录单 {quote_id}",
            summary=(
                f"按图纸原料尺寸材料成本写入 {applied}/{len(drawings)} 条明细单价"
                f"（上浮 {markup:g}%）"
            ),
            changes=changes,
        )
    db.commit()
    return QuoteApplyOut(
        applied=applied,
        total=len(drawings),
        markup_percent=markup,
        skipped=skipped,
        applied_items=applied_items,
    )


# ------------------------------------------------------------ 报价资料压缩包上传
def _attachment_out(a: QuoteAttachment) -> QuoteAttachmentOut:
    return QuoteAttachmentOut(
        id=a.id,
        quote_id=a.quote_id or "",
        original_name=a.original_name or "",
        url=f"/api/uploads/{a.local_path}" if a.local_path else "",
        kind=a.kind or "other",
        size=a.size or 0,
        created_at=a.created_at,
    )


@router.post("/quotes/{quote_id}/attachments/upload")
async def upload_quote_archive(
    quote_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """接收报价资料压缩包（.zip/.7z ≤200MB）落盘立即返回，解包/匹配在后台跑。"""
    _quote_or_404(db, quote_id)
    if not drawing_storage.archive_ext_ok(file.filename or ""):
        raise HTTPException(400, "请上传 .zip 或 .7z 压缩包（暂不支持 rar）")
    upload_id = str(uuid.uuid4())
    box = quote_archive.inbox_dir(upload_id)
    archive = box / drawing_storage.archive_name(file.filename or "")
    total = 0
    try:
        with open(archive, "wb") as dst:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > drawing_storage.MAX_ARCHIVE_BYTES:
                    raise HTTPException(413, "压缩包超过 200MB，请拆分后再上传")
                dst.write(chunk)
        if total == 0:
            raise HTTPException(400, "压缩包是空文件")
        archive = drawing_storage.normalize_archive(archive)
    except HTTPException:
        quote_archive.discard_inbox(upload_id)
        raise
    except Exception:
        quote_archive.discard_inbox(upload_id)
        raise
    quote_archive.write_status(upload_id, {
        "status": "processing", "step": "已上传，排队处理中…", "quote_id": quote_id,
    })
    background_tasks.add_task(
        quote_archive.process_upload,
        quote_id, upload_id, total, bool(db.info.get("is_test")),
    )
    return {"upload_id": upload_id, "status": "processing", "quote_id": quote_id}


@router.get("/quotes/{quote_id}/attachments/uploads/{upload_id}/status")
def quote_archive_status(quote_id: str, upload_id: str, db: Session = Depends(get_db)):
    _quote_or_404(db, quote_id)
    return quote_archive.read_status(upload_id, quote_id)


@router.delete("/quotes/{quote_id}/attachments/uploads/{upload_id}")
def discard_quote_archive(quote_id: str, upload_id: str, db: Session = Depends(get_db)):
    _quote_or_404(db, quote_id)
    quote_archive.discard_inbox(upload_id)
    return {"ok": True}


@router.post("/quotes/{quote_id}/attachments/confirm", response_model=QuoteArchiveConfirmOut)
def confirm_quote_archive(
    quote_id: str,
    req: QuoteArchiveConfirmIn,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """确认报价资料压缩包：PDF 入 quote_drawings 后台解析，其余文件存报价附件。

    默认不替换：同名同类型文件跳过；勾选 replace_existing 才清掉该报价单旧图纸
    （含材质/尺寸/关联明细）与旧附件后整体替换。
    """
    _quote_or_404(db, quote_id)
    try:
        uuid.UUID(req.upload_id)
    except ValueError as exc:
        raise HTTPException(400, "upload_id 格式不正确") from exc
    box = quote_archive.inbox_box(req.upload_id)
    files_dir = box / "files"
    if not files_dir.exists():
        raise HTTPException(410, "预览已过期，请重新上传压缩包")
    disk_files = {
        str(p.relative_to(files_dir)).replace("\\", "/"): p
        for p in files_dir.rglob("*")
        if p.is_file()
    }
    items = _quote_items(db, quote_id)
    item_ids = {it.id for it in items}
    for b in req.bindings:
        if b.enabled and b.item_id is not None and b.item_id not in item_ids:
            raise HTTPException(400, f"关联的报价明细不属于当前报价单：#{b.item_id}")

    # 冲突复算：只校验启用中的 PDF
    enabled_pdf_rels = []
    for b in req.bindings:
        if not b.enabled:
            continue
        src = disk_files.get(b.rel_name)
        name = src.name if src else b.rel_name.rsplit("/", 1)[-1]
        if drawing_storage.kind_of(name) == "pdf":
            enabled_pdf_rels.append(b.rel_name)
    auto_map = quote_archive.auto_match_map(db, quote_id, enabled_pdf_rels)
    conflicts: list[str] = []
    for b in req.bindings:
        if not b.enabled or b.rel_name not in auto_map:
            continue
        auto = auto_map.get(b.rel_name) or {}
        auto_oid = auto.get("suggested_order_id") or ""
        auto_id = int(auto_oid) if auto_oid else None
        if auto.get("conflict") and not b.override_conflict and b.item_id == auto_id:
            conflicts.append(f"{b.rel_name}：{auto.get('reason') or '命中多个报价明细型号'}")
    if conflicts:
        raise HTTPException(
            409,
            "以下报价图纸文件名匹配有冲突，请改绑或确认后重试：" + "；".join(conflicts[:8]),
        )

    replaced_drawings = 0
    replaced_attachments = 0
    stale_local: list[str] = []
    if req.replace_existing:
        old_drawings = (
            db.query(QuoteDrawing)
            .filter(QuoteDrawing.quote_id == quote_id)
            .all()
        )
        old_attachments = (
            db.query(QuoteAttachment)
            .filter(QuoteAttachment.quote_id == quote_id)
            .all()
        )
        replaced_drawings = len(old_drawings)
        replaced_attachments = len(old_attachments)
        stale_local = [r.local_path for r in old_drawings if r.local_path] + [
            a.local_path for a in old_attachments if a.local_path
        ]
        for r in old_drawings:
            db.delete(r)
        for a in old_attachments:
            db.delete(a)
        db.flush()

    pdf_names: set[str] = set()
    att_names: set[str] = set()
    if not req.replace_existing:
        pdf_names = {
            r[0]
            for r in (
                db.query(QuoteDrawing.original_name)
                .filter(
                    scoped(db, QuoteDrawing),
                    QuoteDrawing.quote_id == quote_id,
                )
                .all()
            )
            if r[0]
        }
        att_names = {
            r[0]
            for r in (
                db.query(QuoteAttachment.original_name)
                .filter(
                    scoped(db, QuoteAttachment),
                    QuoteAttachment.quote_id == quote_id,
                )
                .all()
            )
            if r[0]
        }

    created_drawings = 0
    created_attachments = 0
    skipped = 0
    warnings: list[str] = []
    if req.replace_existing and (replaced_drawings or replaced_attachments):
        warnings.append(
            f"已替换移除旧报价图纸 {replaced_drawings} 张、旧附件 {replaced_attachments} 个"
        )
    parse_tasks: list[tuple[int, str]] = []
    folder_rel = f"{QUOTE_DIR}/{_safe_seg(quote_id)}"
    for b in req.bindings:
        if not b.enabled:
            skipped += 1
            continue
        src = disk_files.get(b.rel_name)
        if not src:
            warnings.append(f"{b.rel_name}：文件已丢失，跳过")
            skipped += 1
            continue
        name = src.name
        kind = drawing_storage.kind_of(name)
        ext = src.suffix.lower()
        if kind == "pdf":
            if not req.replace_existing and name in pdf_names:
                warnings.append(f"{name}：已存在同名图纸，跳过")
                skipped += 1
                continue
            rel = f"{folder_rel}/{uuid.uuid4().hex}.pdf"
            dest = ensure_root() / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            row = QuoteDrawing(
                quote_id=quote_id,
                item_id=b.item_id,
                original_name=name[:512],
                local_path=rel,
                size=dest.stat().st_size,
                drawing_no="",
                part_name="",
                material="",
                weight_unit="g",
                match_by="",
                parse_state="pending",
                note="AI 正在识别材质与尺寸，请稍候…",
            )
            db.add(row)
            db.flush()
            pdf_names.add(name)
            created_drawings += 1
            parse_tasks.append((row.id, name[:512]))
        else:
            if not req.replace_existing and name in att_names:
                warnings.append(f"{name}：已存在同名附件，跳过")
                skipped += 1
                continue
            rel = f"{folder_rel}/{uuid.uuid4().hex}{ext or '.bin'}"
            dest = ensure_root() / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            db.add(QuoteAttachment(
                quote_id=quote_id,
                original_name=name[:512],
                local_path=rel,
                kind=kind,
                size=dest.stat().st_size,
            ))
            att_names.add(name)
            created_attachments += 1

    if req.replace_existing and created_drawings + created_attachments == 0:
        db.rollback()
        raise HTTPException(400, "没有可上传的新文件，未执行替换")

    summary = (
        f"报价资料上传：新增图纸 {created_drawings} 张、附件 {created_attachments} 个，"
        f"跳过 {skipped} 个"
    )
    if replaced_drawings or replaced_attachments:
        summary += f"，替换移除旧图纸 {replaced_drawings} 张、旧附件 {replaced_attachments} 个"
    audit.record(
        db,
        action="update",
        module="quotes",
        target_id=quote_id,
        target_label=f"报价记录单 {quote_id}",
        summary=summary,
    )
    db.commit()
    for rel in stale_local:
        quote_archive.remove_local(rel)
    quote_archive.discard_inbox(req.upload_id)

    is_test = bool(db.info.get("is_test"))
    for row_id, name in parse_tasks:
        background_tasks.add_task(_parse_drawing_task, quote_id, row_id, name, is_test)

    return QuoteArchiveConfirmOut(
        created_drawings=created_drawings,
        created_attachments=created_attachments,
        skipped=skipped,
        replaced_drawings=replaced_drawings,
        replaced_attachments=replaced_attachments,
        warnings=warnings,
    )


@router.get("/quotes/{quote_id}/attachments", response_model=list[QuoteAttachmentOut])
def list_quote_attachments(quote_id: str, db: Session = Depends(get_db)):
    _quote_or_404(db, quote_id)
    rows = (
        db.query(QuoteAttachment)
        .filter(QuoteAttachment.quote_id == quote_id)
        .order_by(QuoteAttachment.id)
        .all()
    )
    return [_attachment_out(a) for a in rows]


@router.delete("/quotes/{quote_id}/attachments/{attachment_id}")
def delete_quote_attachment(
    quote_id: str, attachment_id: int, db: Session = Depends(get_db)
):
    _quote_or_404(db, quote_id)
    att = (
        db.query(QuoteAttachment)
        .filter(QuoteAttachment.id == attachment_id, QuoteAttachment.quote_id == quote_id)
        .first()
    )
    if not att:
        raise HTTPException(404, "报价附件不存在")
    rel = att.local_path
    db.delete(att)
    db.commit()
    quote_archive.remove_local(rel)
    return {"ok": True}

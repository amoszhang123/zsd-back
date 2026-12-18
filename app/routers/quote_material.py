"""报价图纸材料估价接口：材质价格表维护 + 报价关联图纸上传/解析/算价写回。"""

from __future__ import annotations

import re
import uuid
from collections import Counter
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import audit
from app.database import get_db, scoped
from app.invoice_storage import ensure_root
from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteDrawing
from app.quote_material import (
    canonical_material,
    compute_drawing_row,
    match_material_price,
    match_quote_item,
    parse_drawing_pdf,
    recognize_drawing_dimensions,
)
from app.schemas.quote import (
    MaterialPriceIn,
    MaterialPriceOut,
    MaterialPriceUpdate,
    QuoteApplyIn,
    QuoteApplyOut,
    QuoteDrawingOut,
    QuoteDrawingUpdate,
)

router = APIRouter(prefix="/api", tags=["quote_material"])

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
        price_per_ton=float(p.price_per_ton or 0),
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
        price_per_ton=float(req.price_per_ton or 0),
        remark=(req.remark or "").strip(),
        active=bool(req.active),
    )
    db.add(p)
    db.commit()
    db.refresh(p)
    return _mp_out(p)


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
    if "price_per_ton" in fields:
        p.price_per_ton = float(req.price_per_ton or 0)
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


@router.post("/quotes/{quote_id}/drawings", response_model=list[QuoteDrawingOut])
async def upload_quote_drawings(
    quote_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
):
    quote = _quote_or_404(db, quote_id)
    if not files:
        raise HTTPException(400, "请选择要上传的图纸 PDF")
    items = _quote_items(db, quote_id)
    prices = _prices(db)
    existing = (
        db.query(QuoteDrawing.item_id, func.count(QuoteDrawing.id))
        .filter(QuoteDrawing.quote_id == quote_id, QuoteDrawing.item_id.isnot(None))
        .group_by(QuoteDrawing.item_id)
        .all()
    )
    counts: Counter[int] = Counter({int(i): int(n) for i, n in existing})
    folder = ensure_root() / QUOTE_DIR / _safe_seg(quote_id)
    folder.mkdir(parents=True, exist_ok=True)

    created: list[QuoteDrawing] = []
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

        item_id, match_by, match_note = match_quote_item(
            filename=name,
            drawing_no=drawing_no,
            part_name=part_name,
            items=items,
            existing_counts=counts,
        )
        if not material and item_id is not None:
            item = next((i for i in items if i.id == item_id), None)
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
        rel = f"{QUOTE_DIR}/{_safe_seg(quote_id)}/{uuid.uuid4().hex}.pdf"
        (ensure_root() / rel).write_bytes(data)
        row = QuoteDrawing(
            quote_id=quote_id,
            item_id=item_id,
            original_name=name[:512],
            local_path=rel,
            size=len(data),
            drawing_no=drawing_no[:128],
            part_name=part_name[:200],
            material=material[:100],
            weight_value=parsed["weight_value"],
            weight_unit=parsed["weight_unit"] or "g",
            part_length=part_length,
            part_width=part_width,
            part_thickness=part_thickness,
            match_by=match_by,
            note="；".join(notes)[:500],
        )
        db.add(row)
        db.flush()
        if item_id is not None:
            counts[item_id] += 1
        created.append(row)
    db.commit()
    for row in created:
        db.refresh(row)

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

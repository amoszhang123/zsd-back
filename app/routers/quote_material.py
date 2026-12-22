"""报价图纸材料估价接口：材质价格表维护 + 报价关联图纸上传/解析/算价写回。"""

from __future__ import annotations

import logging
import re
import uuid
from collections import Counter
from datetime import date
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import ai_client, audit
from app.config import settings
from app.database import SessionLocal, get_db, scoped
from app.invoice_storage import ensure_root
from app.models.quote import Quote, QuoteItem
from app.models.quote_material import MaterialPrice, QuoteDrawing
from app.routers.ai import _require_quote_module
from app.quote_material import (
    canonical_material,
    compute_drawing_row,
    estimate_market_prices,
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


def _compact_name(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


@router.post("/material-prices/ai-refresh", response_model=MaterialPriceAiOut)
def refresh_material_prices_ai(
    req: MaterialPriceAiIn,
    user: dict = Depends(_require_quote_module),
    db: Session = Depends(get_db),
):
    """手动触发：调用 AI 获取材质最新市场参考价，并写入材料单价（元/吨）。

    不传 ids 时刷新所有启用中的材质；返回每条的前后价格与 AI 依据，记一条审计。
    AI 结果为行情估算，界面会提示人工核对后再用于报价。
    """
    if not settings.ai_enabled:
        raise HTTPException(400, "AI 功能未启用（服务器 .env 设置 AI_ENABLED=true 并重建容器）")
    if not ai_client.configured():
        raise HTTPException(503, "未配置 LLM_API_KEY，无法使用 AI 询价")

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
            "current_price_per_ton": float(p.price_per_ton or 0),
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

    model = settings.llm_model or "deepseek-chat"
    items: list[MaterialPriceAiItem] = []
    changes: list[dict] = []
    updated = 0
    for p in targets:
        s = by_id.get(p.id) or by_name.get(_compact_name(p.name))
        before = round(float(p.price_per_ton or 0), 2)
        price = (s or {}).get("price_per_ton")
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
        p.price_per_ton = price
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
            "label": f"{p.name} 元/吨"[:60],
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
            item_id, match_by, match_note = match_quote_item(
                filename=name,
                drawing_no=drawing_no,
                part_name=part_name,
                items=items,
                existing_counts=_drawing_counts(db, quote_id, exclude_id=drawing_id),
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
            row.item_id = item_id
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

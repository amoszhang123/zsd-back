"""预热某个合同的图纸标签落点缓存（在容器内一次性执行）。

为什么要单独跑：缓存是在「上传确认」时后台生成的，本次上线之前上传的图纸
没有缓存，首次打印仍要现场解析（0.3~0.5s/页）。跑一遍这个脚本就补齐了。

用法（在服务器 /opt/zsd-back 下）：

    docker compose exec -T web python - HT2026121002 < scripts/prewarm_drawings.py

不传参数默认 HT2026121002。只读数据库，不改任何业务数据；本地文件没了会自动
从 OSS 拉回缓存目录后再预热。重复跑无副作用（已缓存的档位直接跳过）。
"""

import os
import sys
import time

CONTRACT = (sys.argv[1] if len(sys.argv) > 1 else "HT2026121002").strip()

from sqlalchemy import create_engine, text  # noqa: E402

from app import drawing_storage  # noqa: E402
from app.config import settings  # noqa: E402
from app.drawing_pdf import company_keywords, prewarm_layout_cache  # noqa: E402

# 生产走 settings；本地自测可用 DIAG_DB_URL 指向一个 sqlite
engine = create_engine(os.environ.get("DIAG_DB_URL") or settings.database_url)
with engine.connect() as conn:
    # 遮盖的公司名与打印时同源：合同甲方，取不到就不遮盖（关键词为空）
    party = conn.execute(
        text("SELECT party_a FROM contracts WHERE id = :cid"), {"cid": CONTRACT}
    ).first()
    party_a = (party[0] if party else "") or ""
    keywords = company_keywords(party_a)
    print(f"合同甲方：{party_a or '（空）'}，遮盖关键词：{'/'.join(keywords) or '（不遮盖）'}")
    rows = [
        dict(r._mapping)
        for r in conn.execute(
            text(
                "SELECT id, order_id, original_name, local_path, oss_key, kind "
                "FROM drawing_files WHERE contract_id = :cid ORDER BY seq, id"
            ),
            {"cid": CONTRACT},
        )
    ]

pdfs = [r for r in rows if (r["kind"] or "").lower() == "pdf"]
print(f"合同 {CONTRACT}：图纸文件 {len(rows)} 个，其中 PDF {len(pdfs)} 个")
if not pdfs:
    print("没有 PDF 图纸，无需预热。")
    raise SystemExit(0)

started = time.time()
done, pages, missing = 0, 0, []
for i, r in enumerate(pdfs, 1):
    path = None
    if r["local_path"]:
        try:
            p = drawing_storage.resolve_rel(r["local_path"])
            if p.exists():
                path = p
        except Exception:  # noqa: BLE001
            path = None
    if path is None and r["oss_key"]:
        cache = (
            drawing_storage.ensure_root()
            / "_cache"
            / f"{r['id']}_{drawing_storage.safe_name(r['original_name'] or 'file.pdf')}"
        )
        if cache.exists():
            path = cache
        else:
            ok, msg = drawing_storage.get_object(r["oss_key"], cache)
            if ok:
                path = cache
            else:
                print(f"  [{i}/{len(pdfs)}] {r['original_name']} 云端取不回：{msg}")
    if path is None:
        missing.append(f"{r['order_id'] or '-'} {r['original_name']}")
        continue
    try:
        n = prewarm_layout_cache(path, keywords=keywords)
    except Exception as exc:  # noqa: BLE001
        print(f"  [{i}/{len(pdfs)}] {r['original_name']} 预热失败：{exc}")
        continue
    done += 1
    pages += n

print(
    f"完成：{done}/{len(pdfs)} 个 PDF 已预热，新算 {pages} 页×档，"
    f"用时 {time.time() - started:.1f}s"
)
if missing:
    print(f"跳过 {len(missing)} 个（本地和云端都取不到）：")
    for name in missing[:10]:
        print("  -", name)

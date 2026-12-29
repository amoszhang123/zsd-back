"""AI 图纸出程序：DeepSeek Agent 在隔离工作目录里驱动 cnc_skill 工具链。

流程（二期，2026-12-15 规划）：
  1. 取工单已匹配的 PDF + STEP（本地或 OSS 拉回），复制到独立工作目录 input/
  2. pdfplumber 抽 PDF 文字层（去标识：甲方/我方公司名替换为 [公司]）；
     chk_step.py 解析 STEP 得到毛坯包围盒/体积摘要
  3. 把 SKILL.md 与图纸信息交给 DeepSeek，通过白名单工具多轮循环：
       read_skill_file / read_pdf_page / write_spec / run_cnc /
       list_outputs / read_output / write_job_sheet / finish / fail
  4. 每轮最多 30 次工具调用、总时长 15 分钟；子进程用精简环境变量（无密钥）
  5. 通过后生成通用版程序加工单 xlsx（cnc_sheet.py），产物落到
     uploads/ai/jobs/<job_id>/outputs/，写回工单 machining_minutes + 审计
"""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote as url_quote

from sqlalchemy.orm import Session

from app import ai_client, ai_providers, audit, drawing_match, drawing_storage
from app.ai_quote import AiJobError
from app.cnc_sheet import build_sheet_xlsx
from app.config import settings
from app.invoice_storage import ensure_root as ensure_uploads_root
from app.models.ai import AiJob
from app.models.contract import Contract, ContractItem
from app.models.drawing import DrawingFile
from app.models.order import PROGRAM_STEP, Order, hours_from_machining_minutes

log = logging.getLogger("ai_program")

ROOT_DIR = Path(__file__).resolve().parent.parent
CNC_DIR = ROOT_DIR / "cnc_skill"
SCRIPTS = CNC_DIR / "scripts"

MAX_ROUNDS = 60
# 模型只输出文字、没调用任何工具时（常见于把单轮 8192 输出额度耗在长篇推演上），
# 不立刻判失败：丢回一句「立即行动」再给的机会（最多重试这么多次）
MAX_NO_TOOL_RETRY = 5
DEADLINE_SECONDS = 60 * 60
RUN_TIMEOUT = 180
MAX_PDF_CHARS = 60_000
MAX_PAGES_PER_PDF = 30
MAX_TOOL_CHARS = 12_000

_CNC_FIX_HINT = (
    "【下一步】请直接依据上面的【关键报错】用 write_spec 修改 spec 后重跑 run_cnc；"
    "不要返回去 read_skill_file 重读已看过的文档/示例（浪费时间与 token）。"
    "体积偏差：偏小多为漏孔/孔径或孔深偏小（Hole 只表示贯穿圆孔；盲孔/沉孔/锥面倒角需用 pockets/slots，"
    "图纸上的不通孔不能当通孔写），偏大说明多写了孔或外形/倒角少减；"
    "逐项核对 PDF 孔表的规格、数量、孔径与是否贯穿。"
    "若报「刀库无 M… 丝锥」→ 说明忘了把该螺纹写进 manual：顶面加 tap_mN（如 tap_m3/tap_m6），"
    "端面加 side_tap，程序只钻底孔、攻丝人工，任意规格都支持。确实图纸信息不足或不适用才 fail。"
)


def apply_ai_machining_minutes(order: Order, total_minutes: float) -> tuple[bool, list[dict]]:
    """AI 程序完成后写回加工时长并重算预估工时。

    重出程序（工单可能已过程序阶段）同样要自动重算工时，所以不再限定 PROGRAM_STEP。
    """
    if total_minutes is None or total_minutes <= 0:
        return False, []
    before_minutes = order.machining_minutes
    before_hours = order.estimated_hours
    order.machining_minutes = total_minutes
    order.estimated_hours = hours_from_machining_minutes(total_minutes)
    order.machining_source = "ai"
    changes = audit.changes_of(
        {"machining_minutes": before_minutes, "estimated_hours": before_hours},
        {
            "machining_minutes": order.machining_minutes,
            "estimated_hours": order.estimated_hours,
        },
        {"machining_minutes": "加工时长", "estimated_hours": "预估工时"},
    )
    return True, changes


def _summarize_cnc_output(output: str, limit: int = 1600) -> str:
    """从 cnc.py run 的长输出里提炼错误摘要，放最前面让模型一眼看到失败原因。"""
    lines: list[str] = []
    for raw in (output or "").splitlines():
        line = raw.rstrip()
        st = line.strip()
        if not st:
            continue
        if st.startswith("!!") or st.startswith("Traceback") or "Error" in st:
            lines.append(st[:260])
        elif st.startswith("- ") and lines:
            # 跟在 !! 后面的条目（spec 自检逐条原因）
            lines.append("  " + st[:240])
        elif st.startswith("已生成") or st.startswith("全部通过"):
            lines.append(st[:200])
    if not lines:
        return (output or "").strip()[-limit:]
    text = "\n".join(lines)
    if len(text) > limit:
        text = text[:limit] + "\n…（摘要截断）"
    return text
SKILL_FILE_MAX_CHARS = 24_000
_UNSUPPORTED_HINTS = (
    "钣金", "折弯", "满焊", "焊接", "焊后", "喷塑", "喷涂", "电泳",
    "铸造", "压铸", "注塑", "橡胶", "硅胶", "非金属",
)
# 这两份直接预附在首条消息里，模型不需要（也不该）再调 read_skill_file 去读
_PREFILLED_SKILL_FILES = {"references/spec-reference.md", "scripts/specs/_template.py"}
MAX_SKILL_READS = 25
MAX_BLOCKED_READ_STREAK = 8
MAX_SAME_CALL_STREAK = 5
MAX_RUN_CNC_FAILURES = 20

_DEFAULT_CAP = (
    "默认常备刀库：钻头 Φ2.5/3.3/3.4/4.2/5.0/5.5/6.8/6.6/14.0/14.5/34.5；平底铣刀 Φ3/4/6/8/10；"
    "铰刀 Φ15/35；丝锥 M4/M5/M8/M16。攻丝默认人工：任意螺纹规格（如 M3/M6）都把 tap_mN 写进 manual"
    "（端面 side_tap），程序只钻底孔、无需丝锥刀库。刀库可调整：表外规格会自动临时分配到本件未用刀位，"
    "也可在 Board(custom_tools={\"drill\": {4.5: 19}}) 显式指定刀位。"
)


def _tool_capabilities() -> str:
    """从 cnc_skill/scripts/tools.py 解析刀库硬能力，附进给模型的提示里（防它硬套不支持的孔）。"""
    try:
        tree = ast.parse((SCRIPTS / "tools.py").read_text(encoding="utf-8"))
        vals: dict = {}
        names = {
            "DRILL": "drills", "_BASE_DRILL": "drills",
            "TAP": "taps", "_BASE_TAP": "taps",
            "FLAT": "flats", "_BASE_FLAT": "flats",
            "REAMER": "reamers", "_BASE_REAMER": "reamers",
        }
        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                key = names.get(getattr(node.targets[0], "id", ""))
                if key and key not in vals:
                    try:
                        vals[key] = ast.literal_eval(node.value)
                    except Exception:
                        pass
        drills = vals.get("drills") or {}
        taps = vals.get("taps") or {}
        flats = vals.get("flats") or {}
        reamers = vals.get("reamers") or {}
        if not drills or not taps:
            return _DEFAULT_CAP
        taps_text = "、".join("M%g" % k for k in sorted(taps))
        return (
            "默认常备刀库（可调整）：钻头 " + "、".join("Φ%g" % k for k in sorted(drills))
            + "；平底铣刀 " + "、".join("Φ%g" % k for k in sorted(flats))
            + "；铰刀 " + "、".join("Φ%g" % k for k in sorted(reamers))
            + "。攻丝默认人工：任意螺纹规格（如 M3/M6）都可把 tap_mN 写进 manual（端面写 side_tap），"
            "程序只钻底孔、无需丝锥刀库；只有明确要机加工攻丝时才查丝锥表，当前常备 " + taps_text + "。"
            "\n**刀库可调整（重点）**：以上只是默认常备表，实际按本单需要装刀。图纸需要表外规格"
            "（如 Φ4.5 钻头、Φ11 平底刀、非标丝锥）**不要因此 fail**：run_cnc 会自动把它临时分配到"
            "本件未使用的刀位上（输出打印「[刀库] … → Txx」；加工单刀号按该 T 号写）；也可在 spec 里写 "
            "Board(custom_tools={\"drill\": {4.5: 19}, \"flat\": {11: (8, 9)}, \"tap\": {6: 20}}) 显式指定。"
            "只有 24 个工位实在不够（如螺纹全机攻 + 很多规格）才需把攻丝写 manual 或调整。"
        )
    except Exception:  # noqa: BLE001
        return _DEFAULT_CAP


def _hard_capability_error(summary: str) -> str:
    """原先用来拦「刀库无 Φ…」这类硬能力错误；现在刀库可调整（表外规格会自动临时
    分配到本件未用刀位，也可用 spec.custom_tools 指定），不再直接判失败，交回给 AI
    按 run_cnc 报错调整 spec。保留函数签名供调用方使用。"""
    return ""
PRE_SPEC_MAX_ROUNDS = 20
NUDGE_AFTER_ROUNDS = 4

_SPEC_NAME_RE = re.compile(r"^[A-Za-z0-9_]+\.py$")


def _clean(value, limit: int = 300) -> str:
    return " ".join(str(value or "").split())[:limit]


def _safe_file_part(value: str) -> str:
    text = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(value or "").strip())
    return text[:40] or "part"


def _clean_env(home: Path) -> dict:
    """子进程环境：不带任何密钥（LLM key / DB / OSS 都不进）。"""
    env = {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(home),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        # FreeCAD/TechDraw 在容器里无 X display：强制离屏，保证 freecadcmd 可用
        "QT_QPA_PLATFORM": "offscreen",
        # 自动出程序模式：skill 里给人用的硬闸门（STEP 特征核销清单/孔位图排版自检）
        # 对 AI 自动流程降级为告警不阻断；几何/NC/仿真/体积仍照常严格校验
        "CNC_AUTO_MODE": "1",
    }
    font = os.environ.get("CNC_FONT")
    if not font:
        # 线上镜像是 fonts-wqy-microhei；skill 的 views.py 默认候选里没有 microhei
        # 这个文件名，不显式指定会在服务器上「找不到中文字体」退出。
        for cand in (
            "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
            "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        ):
            if os.path.exists(cand):
                font = cand
                break
    if font:
        env["CNC_FONT"] = font
    return env


def _run_cmd(args: list[str], cwd: Path, env: dict, timeout: int) -> tuple[int, str]:
    """跑子进程并合并 stdout/stderr；超时杀整个进程组（cnc.py 还会再起子进程）。"""
    kwargs: dict = {
        "cwd": str(cwd),
        "env": env,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "posix":
        kwargs["start_new_session"] = True
    if sys.platform.startswith("linux"):
        def _limits():  # noqa: ANN202
            try:
                import resource

                resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout))
                resource.setrlimit(resource.RLIMIT_FSIZE, (200 * 1024 * 1024, 200 * 1024 * 1024))
            except Exception:  # noqa: BLE001
                pass

        kwargs["preexec_fn"] = _limits

    proc = subprocess.Popen(args, **kwargs)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out or ""
    except subprocess.TimeoutExpired:
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            else:
                proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            out, _ = proc.communicate(timeout=5)
        except Exception:  # noqa: BLE001
            out = ""
        return -9, (out or "") + f"\n[超时 {timeout}s，已终止]"


def _sample_for_model(model: str) -> str:
    """图号与本技能内置样例 spec 的 Board.name 完全一致时返回样例文件名。

    命中时让模型先读该样例做写法参考（仍要求按当前图纸/STEP 核对），
    避免它对着零散文字从零猜结构。
    """
    model = (model or "").strip()
    specs_dir = SCRIPTS / "specs"
    if not model or not specs_dir.is_dir():
        return ""
    needles = (f'name="{model}"', f"name='{model}'")
    for f in sorted(specs_dir.glob("*.py")):
        if f.name.startswith("_"):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(ndl in text for ndl in needles):
            return f.name
    return ""


_STEP_ASSIGN_RE = re.compile(r'^(STEP\s*=\s*)(["\']).*?\2', re.M)


def _seed_spec_from_sample(sample_path: Path, dest: Path, step_path: Path) -> bool:
    """把同图号内置样例 spec 原样复制成任务初始 spec，并把写死的 STEP 路径换成本工单的。

    样例是同一图号打磨过的既定工艺（几百行程序化刀路：偏置轮廓/螺旋下刀/仿真目标），
    让模型照着重写必然走样；直接复制起步，AI 只需 run_cnc 验证即可。
    """
    try:
        text = sample_path.read_text(encoding="utf-8")
    except OSError:
        return False
    new_text, n = _STEP_ASSIGN_RE.subn(
        lambda m: '%sr"%s"' % (m.group(1), str(step_path)), text, count=1
    )
    if n == 0:
        new_text = text
    try:
        dest.write_text(new_text, encoding="utf-8")
    except OSError:
        return False
    return True


_DERIVE_SHEET_CODE = r'''
import importlib.util, json, sys
scripts, spec_path = sys.argv[1], sys.argv[2]
sys.path.insert(0, scripts)
ms = importlib.util.spec_from_file_location("seeded_spec", spec_path)
mod = importlib.util.module_from_spec(ms)
ms.loader.exec_module(mod)
B = mod.SPEC
rows = []
for j in getattr(B, "jobs", []) or []:
    for o in getattr(j, "ops", []) or []:
        key = getattr(o, "key", "") or ""
        try:
            man = bool(B.manual_hit(key)) if key and hasattr(B, "manual_hit") else False
        except Exception:
            man = False
        rows.append({
            "prog": getattr(j, "prog", "") or "",
            "step": getattr(o, "name", "") or "",
            "tool": getattr(o, "cutter", "") or ("T%s" % getattr(o, "tool", "")),
            "t": getattr(o, "tool", None),
            "s": getattr(o, "s", None),
            "f": getattr(o, "f", None),
            "minutes": getattr(o, "time", 0) or 0,
            "manual": man,
            "note": getattr(o, "note", "") or "",
        })
jobs = getattr(B, "jobs", []) or []
blank = getattr(B, "blank", None)
try:
    blank_s = ("%g×%g×%g" % tuple(blank)) if blank else ""
except Exception:
    blank_s = ""
sheet = {
    "material": getattr(B, "material", "") or "",
    "blank": blank_s,
    "setup": getattr(jobs[0], "setup", "") if jobs else "",
    "z0": getattr(jobs[0], "z0", "") if jobs else "",
    "rows": rows,
    "notes": list(getattr(B, "conflicts", []) or []),
}
print("<<<SHEET_JSON>>>" + json.dumps(sheet, ensure_ascii=False))
'''


def _derive_sheet_from_spec(spec_path: Path, workdir: Path) -> dict | None:
    """从 table 模式 spec（Board.jobs/ops）导出加工单原始数据；不支持的 spec 返回 None。"""
    try:
        code, out = _run_cmd(
            [sys.executable, "-c", _DERIVE_SHEET_CODE, str(SCRIPTS), str(spec_path)],
            workdir, _clean_env(workdir), 30,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("从 spec 导出加工单数据异常：%s", exc)
        return None
    if code != 0:
        log.warning("从 spec 导出加工单数据失败（exit=%s）：%s", code, (out or "")[-300:])
        return None
    marker = "<<<SHEET_JSON>>>"
    pos = (out or "").find(marker)
    if pos < 0:
        return None
    try:
        return json.loads(out[pos + len(marker):].splitlines()[0])
    except (ValueError, IndexError):
        return None


def _clean_sheet(sheet: dict) -> tuple[dict | None, float, str]:
    """规范化 write_job_sheet / 自动提取的 sheet 数据，返回 (clean, total, error)。"""
    if not isinstance(sheet, dict):
        return None, 0.0, "错误：sheet 必须是对象"
    rows = sheet.get("rows")
    if not isinstance(rows, list) or not rows:
        return None, 0.0, "错误：rows 必须是非空数组"
    clean_rows: list[dict] = []
    total = 0.0
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            return None, 0.0, f"错误：rows[{i}] 不是对象"
        step = _clean(row.get("step") or row.get("name"), 80)
        if not step:
            return None, 0.0, f"错误：rows[{i}].step 不能为空"
        manual = bool(row.get("manual"))
        try:
            minutes = float(row.get("minutes") or 0)
        except (TypeError, ValueError):
            return None, 0.0, f"错误：rows[{i}].minutes 必须是数字"
        if minutes < 0:
            return None, 0.0, f"错误：rows[{i}].minutes 不能为负"
        if manual:
            minutes = 0.0
        else:
            total += minutes
        item = {
            "prog": _clean(row.get("prog"), 20),
            "step": step,
            "tool": _clean(row.get("tool"), 80),
            "t": row.get("t") if isinstance(row.get("t"), (int, float)) else None,
            "s": row.get("s") if isinstance(row.get("s"), (int, float)) else None,
            "f": row.get("f") if isinstance(row.get("f"), (int, float)) else None,
            "minutes": round(minutes, 2),
            "manual": manual,
            "note": _clean(row.get("note"), 160),
        }
        clean_rows.append(item)
    if total <= 0:
        return None, 0.0, "错误：合计程控切削用时必须大于 0（至少一行非人工工步 minutes>0）"
    clean = {
        "blank": _clean(sheet.get("blank"), 100),
        "material": _clean(sheet.get("material"), 60),
        "setup": _clean(sheet.get("setup"), 300),
        "z0": _clean(sheet.get("z0"), 200),
        "rows": clean_rows,
        "notes": [_clean(n, 240) for n in (sheet.get("notes") or []) if _clean(n)][:12],
    }
    return clean, round(total, 2), ""


def _dedicated_xlsx_script(model: str) -> Path | None:
    """与该图号内置样例配套的专用加工单生成器（cnc_skill/scripts/xlsx/mk_xlsx_<stem>.py）。

    例：工序样例 specs/foot2.py ↔ xlsx/mk_xlsx_foot2.py。专用版式（NX 范本四页：
    程序加工单 / 附页 / 孔位图 / 刀具排布）比通用 9 列版式详细；AI 的 spec 与模板
    同图号时优先用它出加工单，失败或无专用脚本时再回退 app.cnc_sheet 通用版式。
    """
    sample = _sample_for_model(model)
    if not sample:
        return None
    p = SCRIPTS / "xlsx" / ("mk_xlsx_%s.py" % Path(sample).stem)
    return p if p.is_file() else None


def _skill_generic_xlsx_script() -> Path | None:
    """skill 自带的通用表驱动加工单生成器（xlsx/mk_xlsx_gen.py，从 Board.jobs 反读工步/刀排）。"""
    p = SCRIPTS / "xlsx" / "mk_xlsx_gen.py"
    return p if p.is_file() else None


def _universal_xlsx_script() -> Path | None:
    """通用 NX 范本加工单生成器（xlsx/mk_xlsx_nx.py）：任意 Board spec + sheet.json，
    输出与本地 skill 交付范本同版式（程序加工单 + 附页 + 孔位图 + 刀具排布 + 三视图）。"""
    p = SCRIPTS / "xlsx" / "mk_xlsx_nx.py"
    return p if p.is_file() else None


def _spec_looks_table_mode(spec_path: Path) -> bool:
    """spec 是否为表驱动（Board.jobs 工序表）——决定能否走 skill 自己的通用加工单生成器。"""
    try:
        text = spec_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return bool(re.search(r"\bjobs\s*=", text))


def _xlsx_layout_issues(xlsx_path: Path, workdir: Path) -> str:
    """用 skill 的 xlsx_preview.py 过版面（与本地 skill 交付前检查一致）。

    返回空串 = 版面通过；否则返回问题摘要（只告警，不让整个 AI 出程序失败）。
    """
    try:
        code, out = _run_cmd(
            [sys.executable, str(SCRIPTS / "xlsx_preview.py"), str(xlsx_path),
             "--out", str(workdir / "xlsx_preview"), "--scale", "1", "--quiet"],
            workdir, _clean_env(workdir), 120,
        )
    except Exception as exc:  # noqa: BLE001
        return f"版面检查异常：{exc}"
    if code == 0:
        return ""
    lines = [ln.strip() for ln in (out or "").splitlines() if ln.strip()]
    return "；".join(lines[-3:])[:300] or f"xlsx_preview 退出码 {code}"


def _sheet_total_minutes(sheet: dict) -> float:
    """与 app.cnc_sheet 同口径：只累加非人工工步的 minutes（舍入 2 位）。"""
    total = 0.0
    for r in (sheet or {}).get("rows") or []:
        if not isinstance(r, dict) or r.get("manual"):
            continue
        try:
            total += max(0.0, float(r.get("minutes") or 0))
        except (TypeError, ValueError):
            pass
    return round(total, 2)


def _page_visible_text(page) -> str:
    """抽取 PDF 当前页面“可见范围内”的文字层。

    CAD 导出的 PDF 模板/图框外偶尔残留别件或旧模板的文字（例如 WO56746MD
    的气缸固定板 PDF 在页面右侧 x>页宽处藏着另一套“焊接/焊后酸洗”技术要求），
    pdfplumber 的 extract_text 默认连页外字符一起抽，会误导模型把机加工件当
    焊接件直接 fail。这里只保留落在页面可见范围内的字符。
    """
    w, h = float(page.width), float(page.height)

    def keep(obj) -> bool:
        if obj.get("object_type") != "char":
            return True
        return (
            (obj.get("x1") or 0) > 0
            and (obj.get("x0") or 0) < w
            and (obj.get("bottom") or 0) > 0
            and (obj.get("top") or 0) < h
        )

    try:
        return page.filter(keep).extract_text() or ""
    except Exception:  # noqa: BLE001 - 过滤失败退回整页抽取，不影响主流程
        return page.extract_text() or ""


def _resolve_drawing_file(row: DrawingFile) -> Path | None:
    """按本地 → OSS 缓存顺序取图纸真实文件（与 routers/drawings.py 的解析器同口径）。"""
    if row.local_path:
        try:
            path = drawing_storage.resolve_rel(row.local_path)
        except Exception:  # noqa: BLE001
            path = None
        if path and path.exists():
            return path
    if row.oss_key:
        name = row.original_name or "file"
        cache = (
            drawing_storage.ensure_root()
            / "_cache"
            / f"{row.id}_{drawing_storage.safe_name(name)}"
        )
        if cache.exists():
            return cache
        try:
            ok, msg = drawing_storage.get_object(row.oss_key, cache)
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, str(exc)
        if ok and cache.exists():
            return cache
        log.warning("AI 出程序取图纸失败 %s: %s", row.id, msg)
    return None


def _company_names(db: Session, order: Order) -> list[str]:
    """需要从发给模型的文字里替换掉的公司名：合同甲方 + 工单客户 + 我方公司名。"""
    names: set[str] = set()
    rows = (
        db.query(Contract.party_a)
        .join(ContractItem, ContractItem.contract_id == Contract.id)
        .filter(ContractItem.order_id == order.id)
        .all()
    )
    for (party_a,) in rows:
        if party_a:
            names.add(str(party_a).strip())
    if getattr(order, "customer", ""):
        names.add(str(order.customer).strip())
    if settings.ship_from_company:
        names.add(str(settings.ship_from_company).strip())
    return sorted((n for n in names if len(n) >= 4), key=len, reverse=True)


def _redact(text: str, names: list[str]) -> str:
    for name in names:
        if name in text:
            text = text.replace(name, "[公司]")
    return text


def _system_prompt() -> str:
    try:
        skill = (CNC_DIR / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        skill = ""
    return _AGENT_RULES + "\n\n=================== cnc_skill / SKILL.md ===================\n\n" + skill


_AGENT_RULES = """你是工厂 ERP 后端的 CNC 编程 Agent。任务：根据工单的 PDF 图纸与客户 STEP，使用 cnc_skill 工具链产出 FANUC 三轴加工程序 .nc、程序加工单数据和孔位图。

你只能通过工具工作（白名单），不能直接读写服务器文件，也没有 shell：
- read_skill_file：读 SKILL.md / references/*.md / scripts/specs/*.py 示例 / scripts/tools.py（加工单 xlsx 由后端自动生成，不用读 scripts/xlsx/）
- read_pdf_page：按 文件名+页码 读取 PDF 文字层
- write_spec：写入 specs/<filename>.py（只写 spec 数据，不写 NC 程序、不改库）
- run_cnc：用指定 spec 跑完整工具链（几何自检→STEP 核对→NC 生成→NC 检查→人工终检，并出孔位图）
- list_outputs / read_output：查看生成的文件与内容
- write_job_sheet：提交程序加工单数据（工步表/用时/备注）
- finish：成功结束；fail：图纸不适用或信息不足、无法可靠编程时如实失败

工作流程（必须遵守）：
0. **若首条消息说「同图号样例 spec 已就绪」**：spec 已按本工单图号的内置样例复制好（STEP 已指向本工单），加工单数据也已自动提取；**直接 `run_cnc(spec_filename=…)` 验证 → `list_outputs`/`read_output` 抽查 → `finish`**，不要重写 spec、不要读参考文档。只有 run_cnc 报错时，先 read_skill_file(path="specs/该文件名") 看内容再针对性 write_spec 修改。
1. 先通读首条消息里的图纸文字与 STEP 几何摘要；需要规范时用 read_skill_file 读 references/spec-reference.md、references/process-rules.md、scripts/specs/_template.py 和与结构最接近的样例（如 scripts/specs/c06.py、c05014.py、0e26604217.py）。
2. 把图纸读成参数表，用 write_spec 写一份 spec（SPEC = Board(...)）；尺寸/孔位/台阶必须来自图纸或 STEP，不要编造。**孔位坐标优先用首条消息 STEP 几何摘要末尾的「竖直圆柱」实测清单**（中心 XY、Φ、Z 范围/深，同一 XY 多直径是沉头/阶梯孔）；图纸文字用来定孔径/螺纹/数量/倒角语义。工具会在写盘前做 Python 语法检查。
3. 用 run_cnc 跑全链；失败就根据输出改 spec 重跑（用同名 write_spec 覆盖），直到退出码 0。不要手写 NC 冒充结果。
4. 通过后用 list_outputs / read_output 抽查 NC（程序号、刀段、人工留痕是否合理）。
5. 用 write_job_sheet 提交加工单数据：
   - rows 至少覆盖关键工步：step 中文工步名、prog 程序号（如 O0010）、tool 刀具、t 刀号、s 转速、f 进给、minutes 程控切削用时（分钟）、manual 是否人工（人工行 time 不计入合计）、note 备注。
   - 合计「切削用时」只计程控切削（= 非 manual 行的 minutes 之和，必须 > 0）。可依据路径长度/进给或钻深/进给×孔数估算，估算的写进 note；装夹、去毛刺、首检、手工攻丝一律不计入。人工工步在 note 写【人工】。
   - notes 写毛坯/装夹/刀位/图纸与 3D 冲突等待确认项。
6. 最后调用 finish(summary) 结束。最多 30 轮工具调用、15 分钟；尽量在 10~15 轮内完成。

重要：
- **字段参考与模板已预附在首条用户消息里**（`references/spec-reference.md` 与 `scripts/specs/_template.py`），**不要**再调 read_skill_file 读这两份；已附过的 PDF 页也不要读第二遍。
- **板类件即使有上百个孔也用普通 Board（`mode="plate"`）**：`holes`/`slots`/`side_holes` 是列表，可以放任意多个；`mode="table"`（表驱动）只用于带悬臂立板/多级台阶/非板类结构的复合件，不要因为「孔多」就改成 table。
- **每轮必须调用工具，正文最多 2~3 句**：不要把单轮输出额度耗在长篇推演孔位对应/体积算式/自我辩论上（单轮上限 8192 tokens，写满即被截断、白跑一轮）；孔位直接照 STEP 实测清单写进 spec，对不对交给 run_cnc 的 STEP 核对与体积反算。每一轮（除最终 finish/fail）都必须带 tool_call。
- **用最少步骤开工**：读完订单/图纸文字后，最多再 read_skill_file 看 1 个最相近的样例 spec，然后**必须立刻 write_spec 写一版初版**（写错 run_cnc 会报错，靠它迭代，不要靠继续翻文档）。`scripts/xlsx/*.py` 不用读（加工单由后端自动生成）。重复调用同一工具/参数第 2 次只回提示、连续第 3 次判定死循环中止；read_skill_file 实际读取累计超过 10 次或连续 12 轮仍没写 spec 也会中止。
- **run_cnc 失败是正常迭代，不是回去翻文档的信号**：工具返回开头的【关键报错】就是原因，直接据此用 write_spec 改 spec 后重跑 run_cnc。失败后**不要**再 read_skill_file 重读已看过的文档/示例（会只回「已读过」并直接给回上次报错）。常见报错对应：`offset_via='macro'`/`coord` 冲突→改 `coord="G55"` 或 `offset_via="g52"`；`spec 自检不通过`→按 `-` 列出的字段改；**STEP 体积偏差**→ spec 的孔/槽/倒角/外形和客户 3D 不一致：偏小说明漏孔/孔径或孔深偏小（Hole 只能表示贯穿圆孔，盲孔/沉孔/沉头倒角要用 pockets/slots，图纸上的不通孔不能当通孔写），偏大说明多写孔或外形少减；`NC 检查`/`人工工步`→按列出条目改字段/参数；缺刀具/刀位冲突→刀库可调整：表外规格（Φ4.5 等）自动临时分配到本件未用刀位，若仍报刀位不足/冲突，把攻丝写 manual 或在 Board(custom_tools={...}) 指定/释放刀位，不要因为表外直径 fail。
- **攻丝默认人工（厂规，skill 的 SKILL.md 同款规则；任意螺纹规格都支持人工）**：新写的 spec 只要存在螺纹孔（顶面 `Hole(thread=…)` 或端面 `SideHole(thread=…)`），必须把对应的攻丝工步写进 `manual`（顶面写 `tap_mN`，如 `tap_m3`/`tap_m6`/`tap_m5`，或用前缀 `"tap"` 汇总全部顶面攻丝；端面写 `side_tap`；只写本件实际存在的攻丝代号——**M3/M6 等任意规格都合法**），程序只钻底孔、攻丝留给人工，加工单对应行标【人工】。底孔直径若不在默认钻头表（M3→Φ2.5、M4→Φ3.3、M5→Φ4.2、M6→Φ5.0、M8→Φ6.8）也会自动临时装刀，不用 fail。除非用户当次明确要求机加工攻丝。
- **判断适用性优先于找样例**：cnc_skill 只适用于**机加工板类件**（铣/钻/攻/镗的矩形板件，或表驱动复合件）。若图纸/文字出现「钣金、折弯、满焊、焊接、焊后酸洗、喷塑、铸造、注塑、橡胶/硅胶件」等非机加工特征，或 STEP 与图纸明显对不上，**立即调用 fail 说明原因**，不要翻示例 spec。
- **刀库只是默认常备表，可以调整（重要）**：首条消息里的【刀库/工步硬能力】只是 tools.py 的默认常备刀库，**不是硬限制**。`Hole` 是顶面贯穿圆孔（用底孔/孔径）；盲孔/沉孔用 `Pocket`（圆沉窝没有等径平底刀时程序会自动用最大可用小刀圈铣）。图纸需要表外规格（如 **Φ4.5 钻头、Φ11 平底刀、非标丝锥、Φ246 大孔**等）时**不要因此 fail、也不要避开**：`run_cnc` 生成前会自动把本单需要的表外刀临时分配到本件未使用的工位上（输出打印「[刀库] … → Txx，下机清回」，加工单刀号按该 T 号写）；若显式指定可用 `Board(custom_tools={"drill": {4.5: 19}, "flat": {11: (8, 9)}, "tap": {6: 20}})`（值为刀位 1..24）。只有 24 工位实在不够时才把部分攻丝写 manual 或 fail 说明。
- **PDF 文字层只有零散数字/缺孔位坐标时不要直接 fail**：先看 STEP 几何摘要末尾的「竖直圆柱」实测孔位清单（客户 3D 是几何基准：中心 XY、直径、Z 深度/贯穿一目了然），按清单定位孔再对照图纸文字写 spec；图纸与 STEP 个别数值矛盾时以 STEP 为准，并在 write_job_sheet 的 notes 写明冲突。只有 STEP 也没有可用孔位（无圆柱清单/无孔）且图纸确实读不出时，才调用 fail 说明原因，不要硬套模板编数据。若图纸是曲面/五轴/明显超出 cnc_skill 能力，同样直接 fail。
- 程序与加工单给车间前必须经编程员复核；finish 的 summary 要用中文说清产出了哪些程序、哪些工步人工、需确认项。
"""


def _tools_schema() -> list[dict]:
    def fn(name: str, desc: str, props: dict | None = None, required: list[str] | None = None):
        params: dict = {"type": "object", "properties": props or {}}
        if required:
            params["required"] = required
        return {"type": "function", "function": {"name": name, "description": desc, "parameters": params}}

    row_props = {
        "prog": {"type": "string", "description": "程序号，如 O0010"},
        "step": {"type": "string", "description": "工步中文名，如 面铣 / 钻 Φ6 通孔"},
        "tool": {"type": "string", "description": "刀具描述"},
        "t": {"type": "integer", "description": "刀号（与 T 号一致）"},
        "s": {"type": "integer", "description": "转速 S"},
        "f": {"type": "integer", "description": "进给 F"},
        "minutes": {"type": "number", "description": "程控切削用时（分钟）；人工工步填 0"},
        "manual": {"type": "boolean", "description": "是否人工工步"},
        "note": {"type": "string", "description": "备注"},
    }
    return [
        fn(
            "read_skill_file",
            "读取 cnc_skill 文档或示例代码（SKILL.md、references/*.md、scripts/specs/*.py、scripts/xlsx/*.py、scripts/tools.py）。",
            {"path": {"type": "string", "description": "相对 cnc_skill 的路径"}},
            ["path"],
        ),
        fn(
            "read_pdf_page",
            "按文件名与页码读取 PDF 图纸文字层（首条消息已给出截断后的文字时用）。",
            {"file": {"type": "string"}, "page": {"type": "integer"}},
            ["file", "page"],
        ),
        fn(
            "write_spec",
            "把 Python spec 写入工作目录 specs/<filename>（只允许字母数字下划线+.py，如 part.py）。内容用 `from spec import Board, Hole, Slot, Pocket, SideHole` 定义 SPEC = Board(...)。",
            {"filename": {"type": "string"}, "content": {"type": "string"}},
            ["filename", "content"],
        ),
        fn(
            "run_cnc",
            "对已写入的 spec 跑 cnc_skill 全链（自动带该工单 STEP 作为 --ref），成功返回退出码 0 与输出尾部；失败为非 0，按报错修改 spec 后重跑。",
            {"spec_filename": {"type": "string"}},
            ["spec_filename"],
        ),
        fn("list_outputs", "列出输出目录里的文件与大小。", {}, []),
        fn(
            "read_output",
            "读取输出目录里的文本文件（如 .nc），用于检查程序。",
            {"filename": {"type": "string"}, "max_chars": {"type": "integer"}},
            ["filename"],
        ),
        fn(
            "write_job_sheet",
            "提交/覆盖程序加工单数据（sheet 对象）：blank 毛坯、material 材质、setup 装夹、z0 基准、rows 工步表（必填，每行至少 step 与 minutes）、notes 备注数组。合计用时=非 manual 行 minutes 之和，必须 > 0。",
            {
                "sheet": {
                    "type": "object",
                    "properties": {
                        "blank": {"type": "string"},
                        "material": {"type": "string"},
                        "setup": {"type": "string"},
                        "z0": {"type": "string"},
                        "rows": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": row_props,
                                "required": ["step", "minutes"],
                            },
                        },
                        "notes": {"type": "array", "items": {"type": "string"}},
                    },
                    "required": ["rows"],
                }
            },
            ["sheet"],
        ),
        fn(
            "finish",
            "结束任务并提交一句话总结。调用前必须已 run_cnc 产出 .nc 且已 write_job_sheet 提交加工单数据。",
            {"summary": {"type": "string"}},
            ["summary"],
        ),
        fn(
            "fail",
            "图纸不适用或信息不足、无法可靠产出程序时调用，说明原因（任务将标记失败，不改工单）。",
            {"reason": {"type": "string"}},
            ["reason"],
        ),
    ]


class ProgramAgent:
    def __init__(self, db: Session, job: AiJob, order: Order, workdir: Path):
        self.db = db
        self.job = job
        self.order = order
        self.order_id = order.id
        self.order_info = {
            "id": order.id,
            "order_no": order.order_no or "",
            "product": order.product or "",
            "model": order.model or "",
            "material_no": order.material_no or "",
            "quantity": int(order.quantity or 0),
        }
        self.workdir = workdir
        self.input_dir = workdir / "input"
        self.specs_dir = workdir / "specs"
        self.out_dir = workdir / "out"
        self.pdf_pages: dict[str, list[dict]] = {}
        self.step_name = ""
        self.step_path: Path | None = None
        self.step_summary = ""
        self.company_names: list[str] = []
        self.sheet_data: dict | None = None
        self.finished = False
        self.fail_reason = ""
        self.summary = ""
        self.rounds = 0
        self.no_tool_rounds = 0
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "cache_hit_tokens": 0}
        self.events: list[dict] = []
        self.messages: list[dict] = []
        self.tool_calls_seen: dict[str, int] = {}
        self.last_tool_sig = ""
        self.consecutive_same = 0
        self.last_cnc_error = ""
        self.run_cnc_failures = 0
        self.read_skill_calls = 0
        self.blocked_read_streak = 0
        self.wrote_spec = False
        self.seeded_spec = ""        # 同图号样例已复制成的初始 spec 文件名
        self.seeded_sample = ""      # 对应的内置样例文件名（脚本说明用）
        self.nudged_after_reads = False
        self.included_pdf_pages: set[tuple[str, int]] = set()
        self.start = time.time()

    # ------------------------------------------------------------ 准备输入
    def prepare(self) -> None:
        self.input_dir.mkdir(parents=True, exist_ok=True)
        self.specs_dir.mkdir(parents=True, exist_ok=True)
        self.company_names = _company_names(self.db, self.order)

        rows = (
            self.db.query(DrawingFile)
            .filter(
                DrawingFile.order_id == self.order_id,
                DrawingFile.match_by.notin_([drawing_match.MATCH_NONE, ""]),
            )
            .order_by(DrawingFile.kind, DrawingFile.seq, DrawingFile.id)
            .all()
        )
        pdfs = [r for r in rows if r.kind == "pdf"]
        steps = [r for r in rows if r.kind == "3d"]
        if not pdfs:
            raise AiJobError("该工单没有匹配到 PDF 图纸，无法 AI 出程序")
        if not steps:
            raise AiJobError("该工单没有匹配到 STEP/3D 文件，无法 AI 出程序")

        self._set_step("正在读取 PDF 图纸文字层与 STEP 几何摘要…")

        import pdfplumber

        for idx, row in enumerate(pdfs, start=1):
            src = _resolve_drawing_file(row)
            if not src:
                raise AiJobError(f"PDF 图纸「{row.original_name or row.id}」本地与云端都取不到")
            dst = self.input_dir / f"drawing{idx}.pdf"
            shutil.copy2(src, dst)
            try:
                with pdfplumber.open(str(dst)) as pdf:
                    total_pages = len(pdf.pages)
                    pages = []
                    for page_no, page in enumerate(pdf.pages[:MAX_PAGES_PER_PDF], start=1):
                        try:
                            text = _page_visible_text(page)
                            if not text.strip():
                                text = page.extract_text() or ""
                        except Exception as exc:  # noqa: BLE001
                            text = f"(文字提取失败: {exc})"
                        pages.append({
                            "page": page_no,
                            "total": total_pages,
                            "width": round(float(page.width), 1),
                            "height": round(float(page.height), 1),
                            "text": _redact(text, self.company_names),
                        })
            except Exception as exc:  # noqa: BLE001
                # 单个 PDF 解析失败不中止整单：仍把 STEP 实测特征给 AI 尝试，实在读不出再走 fail
                log.warning("PDF 图纸解析失败 %s：%s", row.original_name or dst.name, exc)
                total_pages = 1
                pages = [{
                    "page": 1, "total": 1, "width": 0, "height": 0,
                    "text": f"（PDF 解析失败：{exc}；请结合 STEP 实测特征与文件名尽力编程，无法确认尺寸时再 fail）",
                }]
            self.pdf_pages[dst.name] = pages
            if total_pages > MAX_PAGES_PER_PDF:
                log.info("PDF %s 共 %d 页，只抽取前 %d 页", dst.name, total_pages, MAX_PAGES_PER_PDF)

        # STEP：取第一个可读的 3D 文件作为 --ref
        chosen_step = None
        for idx, row in enumerate(steps, start=1):
            src = _resolve_drawing_file(row)
            if not src:
                log.warning("AI 出程序取不到 3D 文件 %s", row.original_name)
                continue
            suffix = Path(row.original_name or "model.step").suffix.lower()
            if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
                suffix = ".step"
            dst = self.input_dir / f"model{idx}{suffix}"
            shutil.copy2(src, dst)
            if chosen_step is None:
                chosen_step = dst
        if chosen_step is None:
            raise AiJobError("该工单的 STEP/3D 文件本地与云端都取不到")
        self.step_path = chosen_step
        self.step_name = chosen_step.name

        try:
            code, out = _run_cmd(
                [sys.executable, str(SCRIPTS / "chk_step.py"), str(self.step_path)],
                self.workdir, _clean_env(self.workdir), 60,
            )
            summary = _redact((out or "").strip(), self.company_names)
            self.step_summary = summary[:16000] if summary else f"STEP 自检无输出（退出码 {code}）"
        except Exception as exc:  # noqa: BLE001
            self.step_summary = f"STEP 解析失败：{exc}"

        self._seed_spec_if_sample()

    def _seed_spec_if_sample(self) -> None:
        """图号命中内置样例 spec 时，直接把样例复制为初始 spec（改好 STEP 路径）并导出加工单。

        模型照样例手写几百行程序化 spec 极易走样（字段幻觉、混入别件孔位），
        直接以同图号既定工艺起步，AI 只剩验证与核对。
        """
        sample = _sample_for_model(str(self.order_info.get("model") or ""))
        if not sample or not self.step_path:
            return
        src = SCRIPTS / "specs" / sample
        dst = self.specs_dir / sample
        if not _seed_spec_from_sample(src, dst, self.step_path):
            return
        self.seeded_spec = sample
        self.seeded_sample = sample
        self.wrote_spec = True
        raw = _derive_sheet_from_spec(dst, self.workdir)
        if raw:
            clean, total, err = _clean_sheet(raw)
            if clean and not err:
                self.sheet_data = clean
                (self.workdir / "sheet.json").write_text(
                    json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                log.info("AI 出程序 %s：同图号样例 %s 已复制为初始 spec，自动提取加工单 %d 行 / %s 分钟",
                         self.order_id, sample, len(clean["rows"]), total)
            else:
                log.warning("AI 出程序 %s：从样例 %s 导出加工单失败：%s", self.order_id, sample, err)
        else:
            log.warning("AI 出程序 %s：同图号样例 %s 已复制但未能自动导出加工单", self.order_id, sample)

    def _set_step(self, text: str) -> None:
        try:
            self.job.step = text[:200]
            self.db.flush()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------ 提示词
    def _user_message(self) -> str:
        if self.seeded_spec:
            seeded_total = _sheet_total_minutes(self.sheet_data or {})
            sheet_note = (
                f"加工单数据已按 spec 的工步自动提取（{len((self.sheet_data or {}).get('rows') or [])} 行，"
                f"合计程控 {seeded_total:g} 分钟）"
                if self.sheet_data else
                "加工单数据需你按 spec 工步用 write_job_sheet 提交"
            )
            parts = [
                "请在当前工单上完成 CNC 编程：同图号样例 spec 已就绪 → run_cnc 跑通 → "
                "list_outputs / read_output 抽查 → finish。",
                "【工单】" + json.dumps(self.order_info, ensure_ascii=False),
                "【已就绪 spec —— 不要重写】本工单图号与本技能内置样例 scripts/specs/%s 的 Board.name "
                "完全一致：后端已把该样例原样复制为 specs/%s，并把其中写死的 STEP 路径改为本工单的 %s。"
                "这是同图号的既定工艺，**第一步直接调用 run_cnc(spec_filename=\"%s\")**；"
                "退出码 0 后 list_outputs / read_output 抽查 NC 即可 finish（%s）。"
                "只有 run_cnc 报错时才针对报错修改：先 read_skill_file(path=\"specs/%s\") 看当前内容，"
                "再用 write_spec 整份写回；不要套用其它样例的孔位/视图，也不要重写整份 spec。"
                % (self.seeded_sample, self.seeded_spec, self.step_name,
                   self.seeded_spec, sheet_note, self.seeded_spec),
            ]
        else:
            parts = [
                "请在当前工单上完成 CNC 编程：读图纸与 STEP → 写 spec → run_cnc 跑通 → "
                "write_job_sheet → finish。",
                "【工单】" + json.dumps(self.order_info, ensure_ascii=False),
            ]
        files_meta = [
            {"file": name, "kind": "pdf", "pages": pages[0]["total"] if pages else 0}
            for name, pages in self.pdf_pages.items()
        ] + [{"file": self.step_name or "model1.step", "kind": "step"}]
        parts.append("【输入文件】" + json.dumps(files_meta, ensure_ascii=False))
        parts.append(
            "【刀库/工步能力（来自 tools.py，默认常备表可调整）】" + _tool_capabilities()
            + " Hole 只表示顶面贯穿圆孔（直径用底孔/孔径，不是螺纹规格）；"
            "盲孔/沉孔用 Pocket（圆沉窝无等径平底刀时程序自动用最大可用小刀圈铣）。"
            "螺纹（含 M3/M6 等任意规格）默认人工攻丝：把 tap_mN/side_tap 写进 manual，程序只钻底孔。"
            "**表外直径（如 Φ4.5 钻头、Φ11 平底刀）不是失败理由**：run_cnc 会自动临时分配到本件未用刀位"
            "（输出 [刀库] 行给出 T 号，加工单刀号写该 T 号），也可用 Board(custom_tools={...}) 显式指定；"
            "只有 24 工位不够才需要把攻丝写 manual 或调整。"
        )
        parts.append(
            "【STEP 几何摘要（chk_step.py 输出；末尾「竖直圆柱 / 水平圆柱 / 锥面」是客户 3D 实测特征清单："
            "竖直圆柱=孔位坐标 X/Y + 直径 + Z 范围/深度/是否贯穿，同一 XY 多直径=沉头或阶梯孔）】\n"
            + self.step_summary
        )
        parts.append(
            "【孔位依据】PDF 文字层缺孔位坐标（只有尺寸线/零散数字）时，用上面 STEP 实测的竖直圆柱清单定位每个孔："
            "中心 (X,Y) 即孔位坐标，Φ 与 Z 范围/深决定孔型（贯穿/盲孔/沉头），再对照图纸文字定孔径/螺纹/数量语义"
            "（例如 Φ6.8 + 图纸写 M8 = M8 底孔，人工攻丝写 tap_m8；Φ14 + 图纸写 M16 = M16 底孔，人工攻丝写 tap_m16）。"
            "圆弧跨度 <330° 的是圆角/弧面，不是孔。图纸文字与 STEP 实测的孔型/深度冲突时（如写「贯穿」但 STEP 是盲孔/阶梯孔），"
            "按 STEP 实测写 Hole/Pocket 并在 notes 记冲突，不要停在推演。只有 STEP 清单也没有可用孔位且图纸读不出时才 fail。"
        )
        blocks: list[str] = []
        budget = MAX_PDF_CHARS
        truncated = False
        for name, pages in self.pdf_pages.items():
            for pg in pages:
                block = (
                    f"--- {name} 第 {pg['page']}/{pg['total']} 页"
                    f"（{pg['width']}x{pg['height']}pt）---\n{pg['text'].strip()}\n"
                )
                if len(block) > budget:
                    truncated = True
                    break
                blocks.append(block)
                self.included_pdf_pages.add((name, int(pg["page"])))
                budget -= len(block)
            if truncated:
                break
        if blocks:
            parts.append("【PDF 图纸文字层】\n" + "\n".join(blocks))
        else:
            parts.append("【PDF 图纸文字层】（未提取到文字，可用 read_pdf_page 逐页查看；若为扫描件请 fail）")
        if truncated:
            parts.append(
                f"注意：PDF 文字层超过 {MAX_PDF_CHARS} 字符已截断，未显示的页用 read_pdf_page(file, page) 读取。"
            )
        all_text = "\n".join(blocks)
        hits = [k for k in _UNSUPPORTED_HINTS if k in all_text]
        if hits:
            # 只是提示：CAD 模板有时会残留别件的“焊接/折弯”等字样（甚至藏在页面外），
            # 不能只凭这几个字就判非机加工件，要以图纸标题/视图/STEP 几何为准。
            parts.insert(
                0,
                "【图纸类型提示】PDF 可见文字里出现「" + "、".join(hits) + "」字样。"
                "PDF 模板偶尔会混入别件/页外的技术要求，不代表本件就是该类件。"
                "请以本页图纸标题、视图与 STEP 几何为准：只有确认本件确实是钣金折弯/焊接/铸造/注塑/橡胶等"
                "非机加工件时才调用 fail；若它是机加工板类件（尺寸标注清楚且 STEP 对得上），照常写 spec，"
                "不要仅凭这几个字 fail。",
            )
        # 把字段参考与模板直接预附，省掉模型反复 read_skill_file 摸文档的轮次
        # （同图号 spec 已就绪时不需要：不写新 spec，省掉 2 万多字符参考文档）
        if not self.seeded_spec:
            for label, rel, cap in (
                ("spec 字段参考（已附，无需 read_skill_file）", "references/spec-reference.md", 14000),
                ("新件模板（已附，无需 read_skill_file）", "scripts/specs/_template.py", 12000),
            ):
                try:
                    text = (CNC_DIR / rel).read_text(encoding="utf-8")
                    if len(text) > cap:
                        text = text[:cap] + f"\n…（截断，共 {len(text)} 字符）"
                    parts.append(f"【{label}】\n{text}")
                except OSError:
                    pass
        sample = _sample_for_model(str(self.order_info.get("model") or ""))
        sample_hint = ""
        if sample and not self.seeded_spec:
            sample_hint = (
                f"【同图号样例】工单图号与本技能内置样例 scripts/specs/{sample} 的 Board.name 完全一致："
                f"先 read_skill_file 读它作写法参考（其中沉窝/槽/侧孔等结构可直接对照），"
                "再按本页图纸文字与 STEP 核对后写 spec；不要因为 STEP 体积比外形方料小就判无法编程"
                "（沉窝/槽/侧孔都会减体积）。"
            )
        if self.seeded_spec:
            parts.append(
                "【执行顺序】1) run_cnc(spec_filename=\"%s\")；2) list_outputs / read_output 抽查 NC；"
                "3) finish（加工单已自动提取，无需再 write_job_sheet，除非你要修正内容）；"
                "不要 read_skill_file 读其它样例/参考文档，也不要只输出文字不调工具。"
                % self.seeded_spec
            )
        else:
            parts.append(
                "字段参考与模板已在上方给出：**不要再调用 read_skill_file 读 references/spec-reference.md "
                "或 scripts/specs/_template.py**，已附过的 PDF 页也不要重读。最多再 read_skill_file 看 1 个最相近的"
                "样例 spec（普通板 scripts/specs/c06.py、带外形/侧孔 c05014.py、复合件 0e26604217.py）"
                + ("；本次优先读同图号样例 " + sample if sample else "")
                + "，然后**立刻 write_spec → run_cnc**；连续多轮只读资料还不写 spec 会按过度探索中止。"
            )
        if sample_hint:
            parts.append(sample_hint)
        parts.append(
            "【输出要求】每轮正文最多 2~3 句，直接调用工具（write_spec / run_cnc / …），"
            "不要长篇推导孔位或体积（这些由 run_cnc 的 STEP 核对反馈）；只输出文字不调工具会被打回。"
        )
        return "\n\n".join(parts)

    def _prefilled_hint(self, name: str, args: dict) -> str:
        """已预附/已给过的内容：不再重复返回，提示模型直接进入下一步。"""
        if name == "read_skill_file":
            rel = os.path.normpath(str(args.get("path") or "").strip().lstrip("/"))
            if rel in _PREFILLED_SKILL_FILES:
                if self.seeded_spec:
                    return (
                        "提示：本次同图号样例 spec 已复制就绪（specs/%s），无需读字段参考/模板；"
                        "请直接 run_cnc(spec_filename=\"%s\") 验证。"
                        % (self.seeded_spec, self.seeded_spec)
                    )
                return (
                    "提示：references/spec-reference.md 与 scripts/specs/_template.py 已完整附在首条消息里，"
                    "无需再读；请直接使用已有内容 write_spec，最多再看 1 个相近样例，不适用就 fail。"
                )
        elif name == "read_pdf_page":
            try:
                fname = str(args.get("file") or "")
                page_no = int(args.get("page"))
            except (TypeError, ValueError):
                return ""
            if (fname, page_no) in self.included_pdf_pages:
                return (
                    f"提示：{fname} 第 {page_no} 页的文字已完整附在首条消息中，无需重复读取；"
                    "请直接基于已有文字写 spec，若图纸不适用请 fail。"
                )
        return ""

    # ------------------------------------------------------------ 工具实现
    def _tool_read_skill_file(self, args: dict) -> str:
        rel = str(args.get("path") or "").strip().lstrip("/")
        if not rel or ".." in Path(rel).parts:
            return "错误：path 非法"
        if self.seeded_spec and rel in (f"specs/{self.seeded_spec}", self.seeded_spec):
            p_seed = self.specs_dir / self.seeded_spec
            if p_seed.is_file():
                try:
                    text = p_seed.read_text(encoding="utf-8", errors="replace")
                except OSError as exc:
                    return f"错误：读取失败 {exc}"
                if len(text) > SKILL_FILE_MAX_CHARS * 2:
                    text = text[:SKILL_FILE_MAX_CHARS * 2] + f"\n…（截断，共 {len(text)} 字符）"
                return text
        if rel.startswith("scripts/xlsx/"):
            return (
                "提示：程序加工单 xlsx 由后端自动生成，不需要读 scripts/xlsx/*.py；"
                "请直接 write_spec 写 spec，再 run_cnc 校验。"
            )
        allowed = (
            rel == "SKILL.md"
            or (rel.startswith("references/") and rel.endswith(".md"))
            or (rel.startswith("scripts/specs/") and rel.endswith(".py"))
            or rel == "scripts/tools.py"
        )
        if not allowed:
            return "错误：只能读取 SKILL.md、references/*.md、scripts/specs/*.py、scripts/tools.py"
        path = (CNC_DIR / rel).resolve()
        if not path.is_relative_to(CNC_DIR.resolve()):
            return "错误：path 非法"
        if not path.is_file():
            return f"错误：文件不存在 {rel}"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"错误：读取失败 {exc}"
        if len(text) > SKILL_FILE_MAX_CHARS:
            text = text[:SKILL_FILE_MAX_CHARS] + f"\n…（截断，共 {len(text)} 字符）"
        return text

    def _tool_read_pdf_page(self, args: dict) -> str:
        name = str(args.get("file") or "").strip()
        pages = self.pdf_pages.get(name)
        if not pages:
            return f"错误：没有这个 PDF 文件：「{name}」。可用文件：{', '.join(self.pdf_pages) or '无'}"
        try:
            page_no = int(args.get("page"))
        except (TypeError, ValueError):
            return "错误：page 必须是整数"
        if page_no < 1 or page_no > len(pages):
            return f"错误：页码超出范围（1..{len(pages)}）"
        pg = pages[page_no - 1]
        return pg["text"] or "（这一页没有文字层）"

    def _tool_write_spec(self, args: dict) -> str:
        filename = str(args.get("filename") or "").strip()
        content = args.get("content")
        if not _SPEC_NAME_RE.match(filename):
            return "错误：filename 只允许字母数字下划线，并以 .py 结尾（如 part.py）"
        if not isinstance(content, str) or not content.strip():
            return "错误：content 不能为空"
        if len(content) > 300_000:
            return "错误：spec 过大（>300000 字符）"
        try:
            compile(content, filename, "exec")
        except SyntaxError as exc:
            return f"错误：Python 语法错误（第 {exc.lineno} 行）：{exc.msg}"
        self.specs_dir.mkdir(parents=True, exist_ok=True)
        (self.specs_dir / filename).write_text(content, encoding="utf-8")
        self.wrote_spec = True
        return f"已写入 specs/{filename}（{len(content)} 字符，{content.count(chr(10)) + 1} 行）"

    def _tool_run_cnc(self, args: dict) -> str:
        spec_filename = str(args.get("spec_filename") or "").strip()
        if not _SPEC_NAME_RE.match(spec_filename):
            return "错误：spec_filename 非法"
        spec_path = self.specs_dir / spec_filename
        if not spec_path.is_file():
            return f"错误：spec 不存在 specs/{spec_filename}，请先 write_spec"
        if not self.step_path:
            return "错误：缺少 STEP 参考文件，无法运行"
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._set_step_once("正在运行 cnc_skill 生成程序（几何自检→NC→检查）…")
        cmd = [
            sys.executable, str(SCRIPTS / "cnc.py"), "run",
            str(spec_path), str(self.out_dir), "--ref", str(self.step_path),
        ]
        code, output = _run_cmd(cmd, self.workdir, _clean_env(self.workdir), RUN_TIMEOUT)
        tail = output[-5000:] if len(output) > 5000 else output
        files = sorted(p.name for p in self.out_dir.iterdir() if p.is_file()) if self.out_dir.exists() else []
        if code == 0:
            self.last_cnc_error = ""
            self.run_cnc_failures = 0
            return (
                f"退出码 0（全部通过）。\n{tail}\n输出目录文件：{', '.join(files) or '无'}"
            )
        summary = _summarize_cnc_output(output)
        self.last_cnc_error = summary[:400]
        self.run_cnc_failures += 1
        hard = _hard_capability_error(summary)
        if hard:
            raise self._error(hard)
        if self.run_cnc_failures >= MAX_RUN_CNC_FAILURES:
            raise self._error(
                f"AI 连续 {MAX_RUN_CNC_FAILURES} 次 run_cnc 未通过校验（最后报错：{summary[:240]}），"
                "判定超出 cnc_skill 能力或图纸信息不足，已中止，未产出半成品"
            )
        return (
            f"退出码 {code}（失败，未通过校验）。\n【关键报错】\n{summary}\n\n"
            f"{_CNC_FIX_HINT}\n\n【完整输出尾部（用于核对细节）】\n{tail}\n"
            f"输出目录文件：{', '.join(files) or '无'}"
        )

    def _set_step_once(self, text: str) -> None:
        self._set_step(text)

    def _tool_list_outputs(self, args: dict) -> str:
        if not self.out_dir.exists():
            return "输出目录还没有文件"
        lines = []
        for p in sorted(self.out_dir.iterdir()):
            if p.is_file():
                lines.append(f"{p.name}  {p.stat().st_size} 字节")
        return "\n".join(lines) or "输出目录为空"

    def _tool_read_output(self, args: dict) -> str:
        name = str(args.get("filename") or "").strip()
        if not name or "/" in name or "\\" in name or ".." in name:
            return "错误：filename 非法"
        path = self.out_dir / name
        if not path.is_file():
            return f"错误：输出文件不存在 {name}"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return f"错误：读取失败 {exc}"
        try:
            max_chars = int(args.get("max_chars") or 12000)
        except (TypeError, ValueError):
            max_chars = 12000
        max_chars = max(500, min(24000, max_chars))
        if len(text) > max_chars:
            return text[:max_chars] + f"\n…（截断，共 {len(text)} 字符）"
        return text

    def _tool_write_job_sheet(self, args: dict) -> str:
        clean, total, err = _clean_sheet(args.get("sheet"))
        if err:
            return err
        self.sheet_data = clean
        (self.workdir / "sheet.json").write_text(
            json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        self._set_step("已提交加工单数据，等待收尾…")
        return f"已提交加工单：{len(clean['rows'])} 行工步，合计程控切削用时 {total} 分钟"

    def _ensure_fallback_sheet(self) -> bool:
        """AI 忘了/写不出有效 write_job_sheet 时的兜底加工单数据（保证不因缺工步表失败）。

        优先从 spec（表驱动 jobs）导出；板类 spec 没有 jobs 时按 NC 里的刀段注释拼行，
        时间先按每段 1.0 min 兜底并在 note/备注里标注需人工核对。
        """
        if self.sheet_data:
            return True
        raw = None
        specs = sorted(self.specs_dir.glob("*.py"), key=lambda p: p.stat().st_mtime, reverse=True)
        if specs:
            raw = _derive_sheet_from_spec(specs[0], self.workdir)
        if raw:
            clean, _total, err = _clean_sheet(raw)
            if clean and not err:
                self.sheet_data = clean
                try:
                    (self.workdir / "sheet.json").write_text(
                        json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
                except OSError:
                    pass
                log.warning("AI 出程序 %s：AI 未提交加工单数据，已从 spec 兜底导出 %d 行",
                            self.order_id, len(clean["rows"]))
                return True
        rows = []
        if self.out_dir.exists():
            for nc in sorted(self.out_dir.glob("*.nc")):
                prog = nc.stem
                try:
                    txt = nc.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                segs = [m.group(1).strip() for m in re.finditer(r"^\(===\s*(.*?)\s*===\s*\)?", txt, re.M)]
                if not segs:
                    segs = ["%s 程序段" % prog]
                for i, seg in enumerate(segs, 1):
                    tm = re.search(r"\bT(\d+)\b", seg)
                    clean_seg = re.sub(r"\s+", " ", seg).strip()
                    rows.append({
                        "prog": prog,
                        "step": ("%s 段%d %s" % (prog, i, clean_seg))[:80],
                        "tool": clean_seg[:80],
                        "t": int(tm.group(1)) if tm else None,
                        "s": None, "f": None,
                        "minutes": 1.0, "manual": False,
                        "note": "后端兜底：AI 未提交工步表，用时/刀号请对照 NC 人工核对",
                    })
        if not rows:
            return False
        clean, _total, err = _clean_sheet({
            "material": (raw or {}).get("material") or "",
            "blank": (raw or {}).get("blank") or "",
            "setup": (raw or {}).get("setup") or "X/Y 分中、Z 顶零；按图纸与 NC 装夹",
            "z0": (raw or {}).get("z0") or "Z0 = 成品顶面",
            "rows": rows,
            "notes": list((raw or {}).get("notes") or []) + [
                "加工单工步表由后端按 NC 自动兜底（AI 未提交），请编程员复核工步/刀号/用时。"],
        })
        if err or not clean:
            log.warning("AI 出程序 %s：兜底加工单数据失败：%s", self.order_id, err)
            return False
        self.sheet_data = clean
        try:
            (self.workdir / "sheet.json").write_text(
                json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError:
            pass
        log.warning("AI 出程序 %s：AI 未提交加工单数据，已按 NC 兜底生成 %d 行", self.order_id, len(rows))
        return True

    def _tool_finish(self, args: dict) -> str:
        if not self.out_dir.exists() or not any(self.out_dir.glob("*.nc")):
            return "错误：还没有通过 run_cnc 生成 .nc 程序，不能结束"
        if not self.sheet_data and not self._ensure_fallback_sheet():
            return "错误：还没有调用 write_job_sheet 提交加工单数据，不能结束"
        self.finished = True
        self.summary = _clean(args.get("summary"), 500)
        return "已结束"

    def _tool_fail(self, args: dict) -> str:
        self.fail_reason = _clean(args.get("reason"), 500) or "AI 判断无法可靠产出程序"
        self.finished = True
        return f"已标记失败：{self.fail_reason}"

    def _dispatch(self, name: str, args: dict) -> str:
        handler = {
            "read_skill_file": self._tool_read_skill_file,
            "read_pdf_page": self._tool_read_pdf_page,
            "write_spec": self._tool_write_spec,
            "run_cnc": self._tool_run_cnc,
            "list_outputs": self._tool_list_outputs,
            "read_output": self._tool_read_output,
            "write_job_sheet": self._tool_write_job_sheet,
            "finish": self._tool_finish,
            "fail": self._tool_fail,
        }.get(name)
        if not handler:
            return f"错误：未知工具 {name}"
        try:
            return handler(args)
        except AiJobError:
            raise
        except Exception as exc:  # noqa: BLE001 - 工具异常回传给模型而不是打断整个任务
            log.exception("工具 %s 执行异常", name)
            return f"错误：工具执行异常：{exc}"

    def _add_usage(self, usage: dict) -> None:
        for key in ("prompt_tokens", "completion_tokens", "cache_hit_tokens"):
            self.usage[key] = int(self.usage.get(key) or 0) + int(usage.get(key) or 0)

    def _save_log(self) -> None:
        """把每轮事件与对话落到 job 目录，失败后可回溯模型卡在哪（debug-log 接口读它）。"""
        try:
            self.workdir.mkdir(parents=True, exist_ok=True)
            payload = {"events": self.events, "messages": self.messages}
            (self.workdir / "agent_log.json").write_text(
                json.dumps(payload, ensure_ascii=False), encoding="utf-8"
            )
        except Exception:  # noqa: BLE001
            pass

    def _error(self, message: str) -> AiJobError:
        return AiJobError(message, usage=self.usage)

    def _seeded_summary(self) -> str:
        ncs = sorted(p.name for p in self.out_dir.glob("*.nc"))
        rows = (self.sheet_data or {}).get("rows") or []
        total = _sheet_total_minutes(self.sheet_data or {})
        return (
            f"采用同图号内置工艺 {self.seeded_sample}（与本地 skill 同源同参，未改写 spec）："
            f"产出 {'、'.join(ncs) or '无'}；加工单 {len(rows)} 行工步、合计程控 {total:g} 分钟；"
            "人工工步与待确认项见加工单与备注。"
        )

    # ------------------------------------------------------------ 主循环
    def run(self) -> dict:
        self.messages = [
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": self._user_message()},
        ]
        tools = _tools_schema()
        try:
            # 同图号样例已就绪：按本地 skill 的方式直接执行（cnc.py run → 打包），不调用 LLM。
            # 与本地 skill 完全同源同参，快且确定性一致；只有直跑失败才落入 AI 修复流程。
            if self.seeded_spec and self.sheet_data:
                self._set_step("按同图号内置工艺生成程序（与本地 skill 一致）…")
                run_out = self._tool_run_cnc({"spec_filename": self.seeded_spec})
                if run_out.startswith("退出码 0"):
                    self.finished = True
                    self.summary = self._seeded_summary()
                    self.events.append({"round": 0, "mode": "seeded", "spec": self.seeded_spec})
                    self._save_log()
                    return self._pack_outputs()
                log.warning("AI 出程序 %s：同图号样例直跑失败，转 AI 修复流程：%s",
                            self.order_id, self.last_cnc_error[:300])
                self.messages[-1]["content"] += (
                    "\n\n【预跑失败】后端已直接对同图号样例 spec 跑了 run_cnc，未通过：\n"
                    + self.last_cnc_error
                    + "\n请先 read_skill_file(path='specs/" + self.seeded_spec
                    + "') 看当前 spec，再针对性 write_spec 修改后重跑 run_cnc。"
                )
            while not self.finished:
                if self.rounds >= MAX_ROUNDS:
                    raise self._error(f"AI 超过最大轮数（{MAX_ROUNDS} 轮）仍未完成")
                if time.time() - self.start > DEADLINE_SECONDS:
                    raise self._error("AI 出程序超过 15 分钟时限，已中止")
                limit_tokens = int(settings.ai_job_token_limit or 0)
                if limit_tokens > 0 and (
                    self.usage["prompt_tokens"] + self.usage["completion_tokens"]
                ) > limit_tokens:
                    raise self._error(
                        f"单任务 token 已超过上限 {limit_tokens}（防失控消耗），已中止"
                    )
                if not self.wrote_spec and self.rounds >= PRE_SPEC_MAX_ROUNDS:
                    raise self._error(
                        f"AI 连续 {PRE_SPEC_MAX_ROUNDS} 轮只读资料仍未开始写 spec，"
                        "判定过度探索，已中止"
                    )
                if (
                    not self.wrote_spec
                    and self.rounds >= NUDGE_AFTER_ROUNDS
                    and not self.nudged_after_reads
                ):
                    self.nudged_after_reads = True
                    self.messages.append({
                        "role": "user",
                        "content": (
                            "【提醒】资料已读够：下一轮请立刻调用 write_spec 写一版 spec 初版"
                            "（普通板用 Board + holes/slots/side_holes，孔多也能用；不确定的地方先写，"
                            "run_cnc 会指出错哪），不要再调用 read_skill_file 读文档/示例；"
                            "确实不适用再 fail。"
                        ),
                    })
                self.rounds += 1
                self._set_step(f"AI 编程中（第 {self.rounds}/{MAX_ROUNDS} 轮）…")
                message = None
                usage = None
                for _attempt in range(3):
                    try:
                        message, usage = ai_client.chat_raw(
                            self.messages, tools=tools, max_tokens=8192,
                            temperature=0.2,
                            timeout=max(30.0, float(settings.ai_request_timeout or 90)),
                        )
                        break
                    except ai_client.LlmError as exc:
                        # 429/5xx/网络超时（_post_retry 已试 3 次）：Agent 层再给 2 次机会，
                        # 避免接口短暂抖动让整单失败；其余错误（鉴权/参数等）直接抛出。
                        if getattr(exc, "retryable", False) and _attempt < 2:
                            log.warning("AI 出程序 %s 第 %d 轮调用模型失败，重试 %d/2：%s",
                                        self.order_id, self.rounds, _attempt + 1, exc)
                            time.sleep(2.0 * (_attempt + 1))
                            continue
                        if not getattr(exc, "usage", None):
                            exc.usage = dict(self.usage)
                        else:
                            # 本次响应已消耗的 token 也要并入累计，随异常带回 worker 记账
                            merged = dict(self.usage)
                            for key in ("prompt_tokens", "completion_tokens", "cache_hit_tokens"):
                                merged[key] = int(merged.get(key) or 0) + int(exc.usage.get(key) or 0)
                            exc.usage = merged
                        raise
                if message is None:
                    raise self._error("调用模型失败（重试后仍无响应）")
                self._add_usage(usage)

                tool_calls = message.get("tool_calls") or []
                self.events.append({
                    "round": self.rounds,
                    "usage": usage,
                    "content": _clean(message.get("content"), 300),
                    "tools": [
                        str((tc.get("function") or {}).get("name") or "")
                        for tc in tool_calls
                    ],
                })
                if not tool_calls:
                    # 模型只说话不调工具（单轮 8192 tokens 常被长篇推演耗光被截断）：
                    # 不立刻判死，丢掉长独白、催它直接调工具，连续 MAX_NO_TOOL_RETRY 次才失败
                    self.no_tool_rounds += 1
                    finish_reason = str(message.get("finish_reason") or "")
                    text = str(message.get("content") or "")
                    if self.no_tool_rounds <= MAX_NO_TOOL_RETRY:
                        short = text[:300] + "…（后略）" if len(text) > 300 else text
                        self.messages.append({
                            "role": "assistant",
                            "content": (short or "（无正文）") + "\n\n（上一轮只有文字分析、未调用任何工具，已丢弃其余独白）",
                        })
                        self.messages.append({
                            "role": "user",
                            "content": (
                                "【立即行动】上一轮没有调用任何工具就结束了"
                                + ("（输出达到单轮上限被截断）" if finish_reason in ("length", "max_tokens") else "")
                                + "。不要再长篇推演或反复自问自答：现在直接调用工具——"
                                "用 write_spec 写一版 spec（孔位照 STEP 实测清单填，对不对交给 run_cnc 校验反馈），"
                                "或最多再调用一次 read_pdf_page / read_skill_file，"
                                "或确认不适用时直接调用 fail。正文最多 1~2 句。"
                            ),
                        })
                        self._save_log()
                        continue
                    raise self._error(
                        f"AI 连续 {self.no_tool_rounds} 轮没调用任何工具就结束输出"
                        f"（{finish_reason or '无 finish_reason'}）：{_clean(text, 160) or '（空）'}"
                    )
                self.no_tool_rounds = 0
                assistant_msg: dict = {"role": "assistant", "content": message.get("content") or ""}
                assistant_msg["tool_calls"] = tool_calls
                self.messages.append(assistant_msg)

                for tc in tool_calls:
                    fn = tc.get("function") or {}
                    name = str(fn.get("name") or "")
                    raw_args = fn.get("arguments") or "{}"
                    try:
                        args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                        if not isinstance(args, dict):
                            args = {}
                    except ValueError:
                        result = "错误：工具参数不是合法 JSON"
                    else:
                        sig = name + ":" + json.dumps(args, sort_keys=True, ensure_ascii=False)
                        seen = self.tool_calls_seen.get(sig, 0) + 1
                        self.tool_calls_seen[sig] = seen
                        self.consecutive_same = (
                            self.consecutive_same + 1 if sig == self.last_tool_sig else 1
                        )
                        self.last_tool_sig = sig
                        if name in (
                            "read_skill_file", "read_pdf_page", "list_outputs", "read_output"
                        ):
                            hint = self._prefilled_hint(name, args)
                            if hint or (name == "read_skill_file" and str(args.get("path") or "").strip().lstrip("/").startswith("scripts/xlsx/")):
                                self.blocked_read_streak += 1
                                if self.blocked_read_streak >= MAX_BLOCKED_READ_STREAK:
                                    raise self._error(
                                        "AI 连续重复读取已提供过/无需读取的内容，判定陷入循环，已中止"
                                    )
                                result = hint or self._tool_read_skill_file(args)
                                if self.last_cnc_error and "上次 run_cnc" not in result:
                                    result += (
                                        "\n【上次 run_cnc 失败原因】" + self.last_cnc_error
                                        + "\n请据此修改 spec 后重跑 run_cnc，不要重读文档/示例。"
                                    )
                            elif seen >= 2:
                                self.blocked_read_streak += 1
                                if self.blocked_read_streak >= MAX_BLOCKED_READ_STREAK:
                                    raise self._error(
                                        "AI 连续重复读取已看过的内容，判定陷入循环，已中止"
                                    )
                                if self.consecutive_same >= MAX_SAME_CALL_STREAK:
                                    raise self._error(
                                        f"AI 连续 {self.consecutive_same} 次重复调用同一工具（{name}），"
                                        "判定陷入循环，已中止"
                                    )
                                # 分散重复：只回提示不重灌内容，让模型带着已有信息继续
                                result = (
                                    "提示：这个工具+参数之前已经调用过，结果在上文，不再重复返回。"
                                    "请勿再重复调用；直接进入下一步：write_spec 写 spec，或 run_cnc 跑程序，"
                                    "或 write_job_sheet / finish / fail；若图纸不适用请立即 fail。"
                                )
                                if self.last_cnc_error:
                                    result += (
                                        "\n【上次 run_cnc 失败原因】" + self.last_cnc_error
                                        + "\n请据此修改 spec 后重跑 run_cnc，不要重读文档/示例。"
                                    )
                            else:
                                self.blocked_read_streak = 0
                                if name == "read_skill_file":
                                    self.read_skill_calls += 1
                                    if self.read_skill_calls > MAX_SKILL_READS:
                                        raise self._error(
                                            f"AI 读取文档/示例超过 {MAX_SKILL_READS} 次仍未开始写 spec，"
                                            "判定过度探索或图纸不属于 cnc_skill 适用件，已中止"
                                        )
                                result = self._dispatch(name, args)
                        else:
                            self.blocked_read_streak = 0
                            if (
                                name in ("write_spec", "run_cnc", "write_job_sheet")
                                and seen >= 3
                                and self.consecutive_same >= MAX_SAME_CALL_STREAK
                            ):
                                raise self._error(
                                    f"AI 连续 {self.consecutive_same} 次重复调用 {name} 且参数完全一致，"
                                    "判定陷入循环，已中止"
                                )
                            result = self._dispatch(name, args)
                    if not isinstance(result, str):
                        result = json.dumps(result, ensure_ascii=False)
                    if len(result) > MAX_TOOL_CHARS:
                        result = result[:MAX_TOOL_CHARS] + f"\n…（截断，共 {len(result)} 字符）"
                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id") or "",
                        "content": result,
                    })
                    if self.finished:
                        break
                self._save_log()

            if self.fail_reason:
                raise self._error(f"AI 判定无法出程序：{self.fail_reason}")
            if not self.out_dir.exists() or not any(self.out_dir.glob("*.nc")):
                raise self._error("AI 未生成 .nc 程序")
            if not self.sheet_data:
                self._ensure_fallback_sheet()
            if not self.sheet_data:
                raise self._error("AI 未提交加工单数据（write_job_sheet）")
            return self._pack_outputs()
        finally:
            self._save_log()

    # ------------------------------------------------------------ 产物落盘
    def _pack_outputs(self) -> dict:
        self._set_step("正在生成程序加工单并整理产物…")
        job_id = self.job.id
        outputs_dir = self.workdir / "outputs"
        outputs_dir.mkdir(parents=True, exist_ok=True)

        order = self.db.query(Order).filter(Order.id == self.order_id).first() or self.order
        product = _safe_file_part(order.product or order.id)
        views_png = self.out_dir / "img_views.png"
        xlsx_name = f"程序加工单_{product}_{order.id}.xlsx"
        xlsx_path = outputs_dir / xlsx_name
        sheet_view_png = outputs_dir / "img_sheet_view.png"

        # 与本地 skill 执行顺序一致：
        #   1) 同图号专用生成器（如 foot2 ↔ xlsx/mk_xlsx_foot2.py，产出 NX 范本四页 + 三视图）；
        #   2) 通用 NX 范本生成器 xlsx/mk_xlsx_nx.py（任意 spec + sheet.json + 三视图，新件也走模板）；
        #   3) 表驱动 spec 再试 skill 通用生成器 xlsx/mk_xlsx_gen.py；
        #   4) 最后兜底后端旧版式 app.cnc_sheet。
        # 每级失败都只降级，不让出单失败导致整单 AI 产出失败。
        total_minutes = 0.0
        used_skill_xlsx = False
        spec_files = sorted(self.specs_dir.glob("*.py"),
                            key=lambda p: p.stat().st_mtime, reverse=True)
        spec_path = spec_files[0] if spec_files else None
        dedicated = _dedicated_xlsx_script(getattr(order, "model", "") or "")
        if dedicated and spec_path and self.step_path:
            cmd = [
                sys.executable, str(dedicated), str(xlsx_path),
                "--spec", str(spec_path),
                "--png", str(views_png),
                "--step", str(self.step_path),
                "--view", str(sheet_view_png),
            ]
            code, out = _run_cmd(cmd, SCRIPTS, _clean_env(self.workdir), 240)
            if code == 0 and xlsx_path.is_file() and xlsx_path.stat().st_size > 0:
                used_skill_xlsx = True
                total_minutes = _sheet_total_minutes(self.sheet_data or {})
                log.info("AI 出程序 %s：使用专用加工单生成器 %s", self.order_id, dedicated.name)
            else:
                log.warning("AI 出程序 %s：专用生成器 %s 失败（exit=%s）%s，尝试 skill 通用生成器",
                            self.order_id, dedicated.name, code, (out or "")[-300:])
                try:
                    xlsx_path.unlink()
                except OSError:
                    pass
        # 2) 通用 NX 范本生成器（任意板类/表驱动 spec + 加工单数据 sheet.json）
        universal = _universal_xlsx_script()
        if not used_skill_xlsx and universal and spec_path and self.sheet_data:
            sheet_json = self.workdir / "sheet.json"
            try:
                if not sheet_json.is_file():
                    sheet_json.write_text(
                        json.dumps(self.sheet_data, ensure_ascii=False, indent=2),
                        encoding="utf-8",
                    )
            except OSError:
                pass
            cmd = [
                sys.executable, str(universal), str(xlsx_path),
                "--spec", str(spec_path),
                "--sheet", str(sheet_json),
                "--png", str(views_png),
            ]
            if self.step_path:
                cmd += ["--step", str(self.step_path), "--view", str(sheet_view_png)]
            code, out = _run_cmd(cmd, SCRIPTS, _clean_env(self.workdir), 240)
            if code == 0 and xlsx_path.is_file() and xlsx_path.stat().st_size > 0:
                used_skill_xlsx = True
                total_minutes = _sheet_total_minutes(self.sheet_data or {})
                log.info("AI 出程序 %s：使用通用 NX 范本生成器 %s", self.order_id, universal.name)
            else:
                log.warning("AI 出程序 %s：通用 NX 生成器失败（exit=%s）%s，尝试表驱动生成器",
                            self.order_id, code, (out or "")[-300:])
                try:
                    xlsx_path.unlink()
                except OSError:
                    pass
        generic = _skill_generic_xlsx_script()
        if not used_skill_xlsx and generic and spec_path and _spec_looks_table_mode(spec_path):
            cmd = [
                sys.executable, str(generic), str(spec_path), str(xlsx_path),
                "--png", str(views_png),
            ]
            code, out = _run_cmd(cmd, SCRIPTS, _clean_env(self.workdir), 240)
            if code == 0 and xlsx_path.is_file() and xlsx_path.stat().st_size > 0:
                used_skill_xlsx = True
                total_minutes = _sheet_total_minutes(self.sheet_data or {})
                log.info("AI 出程序 %s：使用 skill 通用加工单生成器 %s", self.order_id, generic.name)
            else:
                log.warning("AI 出程序 %s：通用生成器 %s 失败（exit=%s）%s，回退后端版式",
                            self.order_id, generic.name, code, (out or "")[-300:])
                try:
                    xlsx_path.unlink()
                except OSError:
                    pass
        if not used_skill_xlsx:
            info = build_sheet_xlsx(
                order, self.sheet_data or {},
                views_png if views_png.exists() else None,
                xlsx_path,
                model=(getattr(self.job, "model", "") or ai_providers.provider_config()["model"]),
                job_id=job_id,
            )
            total_minutes = float(info.get("total_minutes") or 0)

        # 与 skill 交付前一致：用 xlsx_preview 过版面（文字溢出/图片异常），有问题记日志
        layout_issues = _xlsx_layout_issues(xlsx_path, self.workdir)
        if layout_issues:
            log.warning("AI 出程序 %s：加工单版面自检有问题：%s", self.order_id, layout_issues)

        for nc in sorted(self.out_dir.glob("*.nc")):
            shutil.copy2(nc, outputs_dir / nc.name)
        if views_png.exists():
            shutil.copy2(views_png, outputs_dir / "img_views.png")
        # 留一份 spec 存档（不列进交付输出，供追溯）
        for spec in sorted(self.specs_dir.glob("*.py")):
            try:
                shutil.copy2(spec, outputs_dir / f"spec_{spec.name}")
            except OSError:
                pass

        rel_base = f"ai/jobs/{job_id}/outputs"

        def entry(kind: str, path: Path) -> dict:
            return {
                "kind": kind,
                "name": path.name,
                "size": path.stat().st_size,
                "url": f"/api/uploads/{rel_base}/{url_quote(path.name)}",
            }

        outputs: list[dict] = []
        for nc in sorted(outputs_dir.glob("*.nc")):
            outputs.append(entry("nc", nc))
        outputs.append(entry("sheet", xlsx_path))
        if sheet_view_png.exists():
            outputs.append(entry("sheetview", sheet_view_png))
        if (outputs_dir / "img_views.png").exists():
            outputs.append(entry("views", outputs_dir / "img_views.png"))

        # 写回工单加工时长并自动重算预估工时（重出程序同样生效，不限程序阶段）
        written, changes = apply_ai_machining_minutes(order, total_minutes)

        result = {
            "order_id": self.order_id,
            "summary": self.summary,
            "machining_minutes": round(total_minutes, 2),
            "machining_written": written,
            "outputs": outputs,
            "spec_count": len(list(self.specs_dir.glob("*.py"))),
            "tool_rounds": self.rounds,
            "model": (getattr(self.job, "model", "") or ai_providers.provider_config()["model"]),
        }

        actor = {
            "user_id": self.job.created_by_id or "",
            "user_name": self.job.created_by or "AI",
            "user_kind": self.job.created_by_kind or "web",
            "ip": "",
        }
        summary_text = (
            f"AI 出程序完成：{len(outputs)} 个产物（NC/加工单/孔位图）"
            + (
                f"，自动重算工时：加工时长 {total_minutes:g} 分钟、"
                f"预估工时 {order.estimated_hours:g} 小时"
                if written
                else "，未生成有效加工时长，未更新工时"
            )
            + f"（{self.rounds} 轮工具调用）"
        )
        audit.record(
            self.db,
            action="ai_program",
            module="program",
            target_id=self.order_id,
            target_label=f"工单 {self.order_id}",
            summary=summary_text,
            changes=changes,
            actor=actor,
        )
        return result


def run_program_job(db: Session, job: AiJob) -> tuple[dict, dict]:
    """执行一条 program 任务。返回 (result, usage)；不提交事务，由 worker 统一提交。"""
    order = db.query(Order).filter(Order.id == job.target_id).first()
    if not order:
        raise AiJobError(f"工单不存在: {job.target_id}")

    job_id = job.id
    uploads_root = ensure_uploads_root()
    workdir = uploads_root / "ai" / "jobs" / str(job_id)
    if workdir.exists():
        shutil.rmtree(workdir, ignore_errors=True)
    workdir.mkdir(parents=True, exist_ok=True)

    agent = ProgramAgent(db, job, order, workdir)
    agent.prepare()
    result = agent.run()
    return result, agent.usage


# ======================================================================
# 谷时定时入队（二期）
# ======================================================================

AUTO_NIGHTLY_LIMIT = 20
AUTO_MAX_FAILED_RETRIES = 1   # 失败后最多再自动重试 1 次（= 总共 2 次自动尝试）
_PRIORITY_RANK = {"特急": 0, "加急": 1, "普通": 2}


def _program_task_order_ids(db: Session) -> set[str]:
    """与 /api/drawings/program-tasks 同口径：同时有 PDF 与 3D 的工单集合。"""
    rows = (
        db.query(DrawingFile)
        .filter(
            DrawingFile.order_id.isnot(None),
            DrawingFile.order_id != "",
            DrawingFile.match_by.notin_([drawing_match.MATCH_NONE, ""]),
        )
        .all()
    )
    kinds: dict[str, set[str]] = {}
    for r in rows:
        if r.kind in ("pdf", "3d"):
            kinds.setdefault(r.order_id, set()).add(r.kind)
    return {oid for oid, ks in kinds.items() if {"pdf", "3d"} <= ks}


def enqueue_scheduled_program_jobs(db: Session) -> int:
    """谷时定时任务：为空闲时段自动入队「程序阶段、未填加工时长、无 AI 产物」的工单。

    只在 AI 开启、程序 AI 分项开启、key 已配、当前为空闲时段、当日额度未用完时执行；
    每晚（按北京时间自然日）最多入队 AUTO_NIGHTLY_LIMIT 张。
    返回本次入队数量。
    """
    from app.ai_schedule import cn_now, is_peak
    from app.ai_jobs import active_job_for, daily_tokens_used
    from app.models.ai import AiJob

    if not settings.ai_enabled or not settings.ai_program_enabled:
        return 0
    if not settings.ai_program_auto_enabled:
        # 定时批量默认关：先手动点几张验证 AI 产物，确认后再显式打开
        return 0
    if not ai_client.configured():
        return 0
    if is_peak():
        return 0
    limit = int(settings.ai_daily_token_limit or 0)
    if limit > 0 and daily_tokens_used(db) >= limit:
        return 0

    today = cn_now().strftime("%Y-%m-%d")
    scheduled_today = (
        db.query(AiJob)
        .filter(AiJob.kind == "program", AiJob.schedule_date == today)
        .count()
    )
    room = AUTO_NIGHTLY_LIMIT - scheduled_today
    if room <= 0:
        return 0

    candidate_ids = _program_task_order_ids(db)
    if not candidate_ids:
        return 0

    orders = (
        db.query(Order)
        .filter(
            Order.id.in_(list(candidate_ids)),
            Order.current_step == PROGRAM_STEP,
            Order.machining_minutes.is_(None),
        )
        .all()
    )
    # 已有 AI 任务的工单状态：done 不再自动跑；active 跳过；failed 最多重试 1 次
    jobs = (
        db.query(AiJob)
        .filter(AiJob.kind == "program", AiJob.target_id.in_([o.id for o in orders]))
        .order_by(AiJob.id)
        .all()
    )
    by_order: dict[str, list[AiJob]] = {}
    for j in jobs:
        by_order.setdefault(j.target_id, []).append(j)

    def eligible(o: Order) -> bool:
        hist = by_order.get(o.id, [])
        if any(j.status in ("queued", "running", "done") for j in hist):
            return False
        failed = sum(1 for j in hist if j.status == "failed")
        return failed <= AUTO_MAX_FAILED_RETRIES

    todo = [o for o in orders if eligible(o)]
    todo.sort(key=lambda o: (
        _PRIORITY_RANK.get(o.priority or "普通", 2),
        o.deadline is None,
        o.deadline or datetime.max.date(),
        o.id,
    ))
    created = 0
    for o in todo:
        if created >= room:
            break
        job = AiJob(
            kind="program",
            target_id=o.id,
            status="queued",
            step="谷时定时任务已入队，等待 AI worker 领取…",
            created_by="AI 定时任务",
            created_by_id="system",
            created_by_kind="system",
            schedule_date=today,
        )
        db.add(job)
        by_order.setdefault(o.id, []).append(job)
        created += 1
    if created:
        db.commit()
        log.info("谷时定时入队 program 任务 %d 条（%s）", created, today)
    return created

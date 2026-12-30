import hashlib
import json
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Header, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app import audit, production_board
from app.database import get_db, scoped
from app.models.contract import blocked_orders
from app.models.cash import CashVoucher
from app.models.cost import CostInvoice
from app.models.order import (
    ORDER_STATUS_FULFILLED,
    ORDER_STATUS_IN_PRODUCTION,
    ORDER_STATUS_WAITING_PRODUCTION,
    PRODUCTION_STEP,
    PROGRAM_STEP,
    SHIPPING_STEP,
    STEP_LABELS,
    Order,
    hours_from_machining_minutes,
    resolve_order_status,
)
from app.models.production import (
    POSITION_ADMIN,
    POSITION_SUPER_ADMIN,
    ADMIN_POSITIONS,
    POSITION_OPERATOR,
    POSITION_PROGRAMMER,
    POSITION_QC,
    WORK_ORDER_STATUS_DONE,
    Employee,
    Machine,
    OrderContribution,
    OrderProgrammer,
    WorkOrder,
    WorkOrderEmployee,
    WorkOrderItem,
    in_production_order_ids,
)
from app.models.quality import (
    DISPOSITION_COST_LABELS,
    DISPOSITION_TYPE_LABELS,
    STAGES,
    STAGE_LABELS,
    DispositionOwner,
    QcInspection,
    RepairOrder,
    ReworkOrder,
    ScrapOrder,
)
from app.models.shipment import fulfilled_order_ids, shipped_qty_map
from app.program_sheet import ProgramSheetError, parse_program_sheet
from app.qr_image import render_qr_data_uri
from app.quote_excel import XLSX_MIME, QuoteExportError, build_quote_xlsx, quote_filename
from app.routers.auth import (
    _get_mp_session,
    _issue_mp_session,
    _mp_employee_active,
    _revoke_mp_sessions,
    cancel_qr_login,
    confirm_qr_login,
    scan_qr_login,
)
from app.routers.contracts import (
    get_contract,
    import_contract,
    list_contracts,
    update_contract_item_quantity,
    update_contract_status,
)
from app.routers.costs import (
    _is_super,
    create_batch_core,
    list_batches,
    upload_batch_invoice,
    attach_invoice,
    create_cost_record,
    get_cost_or_404,
    list_cost_records,
    record_out,
    remove_invoice,
    update_invoice,
)
from app.routers.cash import (
    attach_voucher,
    create_cash_entry,
    delete_cash_entry,
    get_entry_or_404,
    list_cash_entries,
    remove_voucher,
    update_cash_entry,
)
from app.routers.revenue import (
    board as revenue_board,
    confirm_revenue,
    get_revenue_or_404,
    update_revenue_record,
    withdraw_revenue,
)
from app.routers.attendance import (
    approve_leave,
    approve_makeup,
    list_makeups,
    makeup_out,
    reject_leave,
    reject_makeup,
    WEEKDAY_LABELS,
    _balance_rows,
    _person_month,
    calendar as attendance_calendar,
    create_leave,
    expand_leaves,
    list_leaves,
    list_types,
    settings_or_default,
)
from app.models.attendance import (
    AttendanceMakeup,
    AttendanceRecord,
    MAKEUP_PENDING,
    SOURCE_MP,
)
from app import attendance_calc as att_calc
from app import attendance_schedule as sched_mod
from app.routers.orders import (
    batch_confirm,
    confirm_order,
    create_order,
    get_order,
    list_orders,
    update_order,
)
from app.routers.production import complete_work, list_order_employees, startable_error
from app.routers.quality import pending_qty, stage_pending_map, submit_judgment
from app.routers.quotes import (
    get_quote,
    import_quote,
    list_quotes,
    quote_history,
    update_quote_item,
)
from app.schemas.production_board import BoardContractDetailOut, BoardOverviewOut
from app.schemas.contract import (
    ContractDetail,
    ContractImport,
    ContractItemQuantityUpdate,
    ContractStatusUpdate,
    ContractSummary,
)
from app.schemas.cost import CostInvoiceOut, CostInvoiceUpdate, CostRecordIn, CostRecordOut
from app.schemas.cost import CostBatchIn, CostBatchOut
from app.schemas.cost import CostGroupsOut, CostStatsOut
from app.cost_query import CostFilter
from app.schemas.attendance import (
    AttendanceCalendarOut,
    AttendancePendingOut,
    ClockIn,
    LeaveRejectIn,
    LeaveRequestIn,
    LeaveRequestOut,
    LeaveTypeOut,
    MakeupIn,
    MakeupOut,
    MakeupRejectIn,
    TodayOut,
)
from app.schemas.cash import CashEntryIn, CashEntryOut, CashEntryUpdate
from app.schemas.revenue import (
    RevenueBoardOut,
    RevenueConfirmIn,
    RevenueOut,
    RevenueUpdate,
)
from app.schemas.order import (
    BatchConfirmRequest,
    BatchConfirmResponse,
    OrderCreate,
    OrderResponse,
    OrderUpdate,
)
from app.schemas.production import CompleteWorkItem, CompleteWorkRequest, ContributionIn
from app.schemas.quality import OwnerIn, QcJudgmentRequest, Stage
from app.schemas.quote import (
    QuoteDetail,
    QuoteImport,
    QuoteItemHistory,
    QuoteItemOut,
    QuoteItemUpdate,
    QuoteSummary,
)
from app.work_order_code import next_code

router = APIRouter(prefix="/api/mp", tags=["mp"])

DISPOSITION_MODELS = {"rework": ReworkOrder, "scrap": ScrapOrder, "repair": RepairOrder}

WX_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/stable_token"
WX_PHONE_URL = "https://api.weixin.qq.com/wxa/business/getuserphonenumber"

_access_token_cache: dict[str, object] = {"token": "", "expires_at": 0.0}


class WxLoginRequest(BaseModel):
    code: str
    # wx.login() 的 js_code：用于 jscode2session 换 openid 并绑定到员工，
    # 供后续 openid 静默登录。老版本小程序不发这个字段，留空则不绑定。
    login_code: str = ""


class WxSilentLoginRequest(BaseModel):
    code: str


class WxLoginResponse(BaseModel):
    token: str
    phone: str


class BindRequest(BaseModel):
    phone: str
    id_card_last4: str


class EmployeeQrResponse(BaseModel):
    employee_id: str
    name: str
    qr_image: str
    # 二维码里承载的签名 token，以及它还能用多少秒。
    # 小程序按 expires_in 倒计时，归零就重新请求本接口换新码。
    token: str = ""
    expires_in: int = 0


class VerifyQrRequest(BaseModel):
    token: str


class VerifyQrResponse(BaseModel):
    valid: bool
    employee_id: str = ""
    name: str = ""


# 员工二维码是「谁在干活」的身份凭证，web 端开工/完工靠扫它确认身份。
# 所以必须短时效 + 签名：编码裸工号的话，拍一张照片就能永久冒充那个人。
QR_TOKEN_TTL = 60     # 小程序上显示的倒计时秒数
QR_TOKEN_GRACE = 10   # 额外宽限：扫码到调 verify-qr 之间有网络往返，
#                     # 卡在第 59 秒扫的码不该在验证时被判过期
QR_TOKEN_LEN = 32


def _mint_qr_token(emp: Employee, ts: int) -> str:
    """签发员工二维码 token：sha256(工号:姓名:签发秒:密钥) 的前 32 位十六进制。"""
    raw = f"{emp.id}:{emp.name}:{ts}:{settings.qr_secret}"
    return hashlib.sha256(raw.encode()).hexdigest()[:QR_TOKEN_LEN]


def _get_mp_user(
    request: Request,
    authorization: str = Header(""),
    db: Session = Depends(get_db),
):
    token = authorization.replace("Bearer ", "")
    info = _get_mp_session(db, token)
    if not info:
        raise HTTPException(401, "未登录或已过期")
    # 小程序的写操作同样要留痕：谁在手机上改了完工数量、报了损耗、批了假
    from app.routers.auth import _remember_actor

    _remember_actor(db, info, request, kind="mp")
    return info


def _wx_request(url: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.URLError as exc:
        raise HTTPException(502, f"请求微信接口失败: {exc.reason}") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(502, "微信接口返回内容无法解析") from exc


def _get_access_token() -> str:
    if _access_token_cache["token"] and _access_token_cache["expires_at"] > time.time() + 60:
        return str(_access_token_cache["token"])
    # 用稳定版接口：POST + JSON；force_refresh=False 保证多实例/多次调用不会互相顶掉 token
    data = _wx_request(
        WX_TOKEN_URL,
        {
            "grant_type": "client_credential",
            "appid": settings.wx_appid,
            "secret": settings.wx_app_secret,
            "force_refresh": False,
        },
    )
    token = data.get("access_token")
    if not token:
        raise HTTPException(
            502,
            f"获取微信 access_token 失败: {data.get('errmsg')} (errcode={data.get('errcode')})，"
            f"appid={settings.wx_appid or '(未配置)'}",
        )
    _access_token_cache["token"] = token
    _access_token_cache["expires_at"] = time.time() + int(data.get("expires_in", 7200))
    return str(token)


def _resolve_wx_phone(code: str) -> str:
    data = _wx_request(f"{WX_PHONE_URL}?access_token={_get_access_token()}", {"code": code})
    if data.get("errcode"):
        # errcode=40013（invalid appid）在这里几乎总是「后端配的 appid 跟小程序不是同一个」：
        # access_token 能拿到说明后端 appid 本身有效，但 code 是另一个小程序签发的。
        # 把后端在用的 appid 一并回给前端，不用登服务器就能判断是哪边配错了。
        raise HTTPException(
            400,
            f"微信手机号解析失败: {data.get('errmsg')} (errcode={data['errcode']})，"
            f"后端使用的 appid={settings.wx_appid or '(未配置)'}",
        )

    phone = (data.get("phone_info") or {}).get("purePhoneNumber") or ""
    if not phone:
        raise HTTPException(400, "微信未返回手机号")
    return phone


WX_SESSION_URL = "https://api.weixin.qq.com/sns/jscode2session"


def _resolve_wx_openid(login_code: str) -> str:
    """用 wx.login() 的 js_code 换 openid（jscode2session）。

    失败一律返回空串而不是抛异常：openid 绑定只是「以后免手机号授权」的加速项，
    换不到不应该把本次手机号登录整个挡掉（旧版微信/网络抖动/阶段配置问题时仍能登录）。
    """
    if not (login_code and settings.wx_appid and settings.wx_app_secret):
        return ""
    qs = urllib.parse.urlencode({
        "appid": settings.wx_appid,
        "secret": settings.wx_app_secret,
        "js_code": login_code,
        "grant_type": "authorization_code",
    })
    try:
        with urllib.request.urlopen(f"{WX_SESSION_URL}?{qs}", timeout=10) as resp:
            data = json.loads(resp.read().decode())
    except Exception:
        return ""
    if not isinstance(data, dict) or data.get("errcode"):
        return ""
    return str(data.get("openid") or "")


@router.post("/wx-login", response_model=WxLoginResponse)
def wx_login(req: WxLoginRequest, db: Session = Depends(get_db)):
    # 配了 AppID/Secret 就走真实 code2session；没配时用 .env 的 MP_MOCK_PHONE 兜底，
    # 方便开发者工具（测试号跑不通 code2session）与真机调试。
    # 线上（APP_ENV=production）绝不走 mock：否则任何人 POST 一个 code=mock 就能拿到
    # MP_MOCK_PHONE 那名员工的 token，等于把登录整个绕过。
    if settings.wx_appid and settings.wx_app_secret:
        phone = _resolve_wx_phone(req.code)
    elif settings.mp_mock_phone and settings.app_env != "production":
        phone = settings.mp_mock_phone
    elif settings.app_env == "production":
        raise HTTPException(503, "线上未配置 WX_APPID/WX_APP_SECRET，微信登录不可用")
    else:
        raise HTTPException(503, "未配置 WX_APPID/WX_APP_SECRET，也未配置 MP_MOCK_PHONE")

    # token 里的 name 要放**姓名**：审计日志、界面问候语都读它。
    # 以前直接写 phone，导致操作记录的操作人是一串手机号。
    emp = db.query(Employee).filter(Employee.phone == phone).first()
    if emp and not _mp_employee_active(emp):
        raise HTTPException(403, "员工账号已停用，请联系管理员")
    display = emp.name if emp and emp.name else phone

    # 顺手把这次微信的 openid 绑到员工身上（供以后静默登录）。
    # 一个 openid 只能挂一个人：同一微信换绑到另一员工时先清掉旧员工上的。
    openid = _resolve_wx_openid(req.login_code) if req.login_code else ""
    if emp and openid:
        db.query(Employee).filter(
            Employee.wx_openid == openid, Employee.id != emp.id
        ).update({Employee.wx_openid: ""}, synchronize_session=False)
        if (emp.wx_openid or "") != openid:
            emp.wx_openid = openid
        db.commit()

    token = _issue_mp_session(
        db,
        phone=phone,
        name=display,
        employee_id=emp.id if emp else "",
        is_test=False,
        openid=openid if emp else "",
    )
    return WxLoginResponse(token=token, phone=phone)


@router.post("/wx-silent-login", response_model=WxLoginResponse)
def wx_silent_login(req: WxSilentLoginRequest, db: Session = Depends(get_db)):
    """openid 静默登录：wx.login() 的 code → openid → 已绑定的在职员工直接签发会话。

    失败用 400/403/404 而**不用 401**：小程序 request 拦截到 401 会立刻 reLaunch
    登录页，而静默登录本身就是登录页发起的探测，失败时应该由登录页静默回落到
    手机号授权，不能再触发跳转。
    """
    if not (settings.wx_appid and settings.wx_app_secret):
        raise HTTPException(400, "未配置微信登录")
    openid = _resolve_wx_openid(req.code)
    if not openid:
        raise HTTPException(400, "微信登录凭证无效")
    emp = db.query(Employee).filter(Employee.wx_openid == openid).first()
    if not emp:
        raise HTTPException(404, "当前微信未绑定员工")
    if not _mp_employee_active(emp):
        _revoke_mp_sessions(db, employee_id=emp.id, phone=emp.phone)
        db.commit()
        raise HTTPException(403, "员工账号已停用")
    token = _issue_mp_session(
        db,
        phone=emp.phone,
        name=emp.name,
        employee_id=emp.id,
        is_test=bool(emp.is_test),
        openid=openid,
    )
    return WxLoginResponse(token=token, phone=emp.phone)


class CheckPhoneRequest(BaseModel):
    phone: str


class CheckPhoneResponse(BaseModel):
    found: bool
    name: str = ""
    employee_id: str = ""
    gender: str = ""
    position: str = ""
    status: str = ""


@router.post("/check-phone", response_model=CheckPhoneResponse)
def check_phone(req: CheckPhoneRequest, db: Session = Depends(get_db)):
    emp = db.query(Employee).filter(Employee.phone == req.phone).first()
    if not emp:
        return CheckPhoneResponse(found=False)
    return CheckPhoneResponse(
        found=True,
        name=emp.name,
        employee_id=emp.id,
        gender=emp.gender,
        position=emp.position,
        status=emp.status,
    )


# ------------------------- 提审用的固定验证码登录 -------------------------
#
# 微信审核员没有公司微信、也没有能走 getPhoneNumber 的账号，微信一键登录在他们
# 那儿必然失败，小程序就会以「无法登录/无法体验」被拒。所以补一个「手机号 + 固定
# 验证码」入口：不发真短信，验证码写在后端配置里。
#
# 三条同时成立才签发，缺一条都回同一句错误：
#   1. MP_SMS_TEST_ENABLED 打开（默认关；关闭时两个接口直接 404）
#   2. 手机号 == MP_SMS_TEST_PHONE
#   3. 验证码 == MP_SMS_TEST_CODE，且 10 分钟内确实请求过一次验证码
# 错误文案统一，是为了不让人区分「这个号没开通」和「码不对」——
# 否则等于把白名单里的手机号告诉了对方。

SMS_CODE_TTL = 600        # 验证码有效期（秒）
SMS_RESEND_SECONDS = 60   # 同一手机号的重新获取间隔

# 发送记录落共享文件，理由与 token 相同：生产是多 worker，「获取验证码」和
# 「提交验证码」很可能落到不同进程，存内存会出现「刚发的码转头就说没发过」。
_SMS_FILE = Path(os.getenv("SMS_CODE_FILE", "/tmp/zsd_sms_codes.json"))
_sms_lock = threading.Lock()


def _load_sms_sent() -> dict[str, float]:
    try:
        with open(_SMS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_sms_sent(data: dict[str, float]) -> None:
    tmp = _SMS_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, _SMS_FILE)


def _require_sms_enabled() -> None:
    """开关关闭时按「接口不存在」处理，审核结束关掉就彻底没有入口。"""
    if not settings.mp_sms_test_enabled:
        raise HTTPException(404, "Not Found")


class MpSmsCodeRequest(BaseModel):
    phone: str = Field(min_length=6, max_length=20)


class MpSmsCodeResponse(BaseModel):
    sent: bool
    expires_in: int
    # 还要等多少秒才能重新获取（前端倒计时以它为准，不自己拍 60）
    resend_in: int


@router.post("/sms-code", response_model=MpSmsCodeResponse)
def send_sms_code(req: MpSmsCodeRequest):
    """「获取验证码」：不真发短信，只记一次发送时间用于倒计时和有效期。"""
    _require_sms_enabled()
    phone = req.phone.strip()
    now = time.time()
    with _sms_lock:
        data = _load_sms_sent()
        last = float(data.get(phone, 0))
        remain = int(SMS_RESEND_SECONDS - (now - last))
        if remain <= 0:
            data[phone] = now
            _save_sms_sent(data)
            remain = SMS_RESEND_SECONDS
    return MpSmsCodeResponse(sent=True, expires_in=SMS_CODE_TTL, resend_in=remain)


class MpSmsLoginRequest(BaseModel):
    phone: str = Field(min_length=6, max_length=20)
    code: str = Field(min_length=4, max_length=8)


@router.post("/sms-login", response_model=WxLoginResponse)
def sms_login(req: MpSmsLoginRequest, db: Session = Depends(get_db)):
    """固定验证码登录。签发的 token 与 wx-login 完全同构，只多一个 is_test 标记 ——
    数据域由这个标记决定，登录之后的流程一行都不用改。"""
    _require_sms_enabled()
    phone = req.phone.strip()
    code = req.code.strip()

    ok_phone = bool(settings.mp_sms_test_phone) and phone == settings.mp_sms_test_phone
    ok_code = bool(settings.mp_sms_test_code) and code == settings.mp_sms_test_code
    with _sms_lock:
        data = _load_sms_sent()
        sent_at = float(data.get(phone, 0))
    if not (ok_phone and ok_code) or time.time() - sent_at > SMS_CODE_TTL:
        raise HTTPException(400, "验证码错误或已失效，请重新获取")

    # 用过即作废：同一个码不能反复换 token
    with _sms_lock:
        data = _load_sms_sent()
        data.pop(phone, None)
        _save_sms_sent(data)

    emp = db.query(Employee).filter(Employee.phone == phone).first()
    display = emp.name if emp and emp.name else phone

    token = _issue_mp_session(
        db,
        phone=phone,
        name=display,
        employee_id=emp.id if emp else "",
        is_test=True,
    )
    return WxLoginResponse(token=token, phone=phone)


@router.post("/logout")
def mp_logout(authorization: str = Header(""), db: Session = Depends(get_db)):
    """退出登录：吊销当前会话，并解除这个微信在员工身上的 openid 绑定。

    用 Header 直接取 token、不用 _get_mp_user 拦截：token 已过期时前端也要退出，
    接口保持幂等。解绑只按「当前会话记录的那个 openid」清，员工后来换了微信
    重新绑定的话不会被误清。
    """
    from app.models.production import MpSession

    token = authorization.replace("Bearer ", "").strip()
    if token:
        row = db.query(MpSession).filter(MpSession.token == token).first()
        if row:
            openid = row.openid or ""
            if openid:
                db.query(Employee).filter(Employee.wx_openid == openid).update(
                    {Employee.wx_openid: ""}, synchronize_session=False
                )
            db.delete(row)
            db.commit()
    return {"ok": True}


@router.post("/bind-employee")
def bind_employee(req: BindRequest, db: Session = Depends(get_db)):
    emp = db.query(Employee).filter(
        Employee.phone == req.phone,
        Employee.id_card.like(f"%{req.id_card_last4}")
    ).first()

    if not emp:
        raise HTTPException(400, "手机号与身份证后四位不匹配")

    return {
        "id": emp.id,
        "name": emp.name,
        "gender": emp.gender,
        "position": emp.position,
        "status": emp.status,
        "phone": req.phone,
    }


@router.get("/employee-info")
def get_employee_info(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    phone = user.get("phone", "")
    emp = db.query(Employee).filter(Employee.phone == phone).first()
    if not emp:
        raise HTTPException(404, "未绑定员工")
    return {
        "id": emp.id,
        "name": emp.name,
        "gender": emp.gender,
        "position": emp.position,
        "status": emp.status,
        # 报销/对公只有超管能改：小程序据此显示或隐藏那两个开关
        "is_super": bool(emp.is_super_admin) or emp.position == POSITION_SUPER_ADMIN,
        "phone": phone,
        # 工作台在姓名旁显示「在职 N 天」。入职当天算第 1 天，没录入职日期就给 None，
        # 前端据此把这一小块整个隐掉 —— 显示「在职 0 天」比不显示更容易让人误会
        "hire_date": emp.hire_date.isoformat() if emp.hire_date else None,
        "tenure_days": ((date.today() - emp.hire_date).days + 1) if emp.hire_date else None,
        # 本人名下未完工开工单数：工作台「我的工单」卡片据此显示红色数量角标
        "open_work_orders": int(
            db.query(func.count(WorkOrder.id))
            .join(WorkOrderEmployee, WorkOrderEmployee.work_order_id == WorkOrder.id)
            .filter(
                WorkOrderEmployee.employee_id == emp.id,
                WorkOrder.status != WORK_ORDER_STATUS_DONE,
            )
            .scalar()
            or 0
        ),
    }


@router.get("/employee-qr", response_model=EmployeeQrResponse)
def get_employee_qr(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """签发一张 60 秒时效的员工二维码。

    二维码内容是签名 token 而不是工号，web 端扫到后必须调 /mp/verify-qr 换身份，
    过期即失效。小程序按 expires_in 倒计时，归零重新请求本接口。
    """
    phone = user.get("phone", "")
    emp = db.query(Employee).filter(Employee.phone == phone).first()
    if not emp:
        raise HTTPException(404, "未绑定员工")

    token = _mint_qr_token(emp, int(time.time()))
    return EmployeeQrResponse(
        employee_id=emp.id,
        name=emp.name,
        qr_image=render_qr_data_uri(token),
        token=token,
        expires_in=QR_TOKEN_TTL,
    )


@router.post("/verify-qr", response_model=VerifyQrResponse)
def verify_qr(req: VerifyQrRequest, db: Session = Depends(get_db)):
    """校验员工二维码 token，换出员工身份。web 端扫到码后调这里。

    有效期 QR_TOKEN_TTL 秒，另加 QR_TOKEN_GRACE 秒宽限给「扫码 → 调本接口」的
    网络往返，否则卡在第 59 秒扫的码会在验证时被判过期。

    token 是单向哈希，反推不出工号，只能拿每个员工 × 每个候选秒数去撞。
    员工数 × 70 次 sha256，几十上百人规模是亚毫秒级；真到上万员工再改成
    「二维码里带明文工号、只校验那一个员工」的形式。
    """
    token = (req.token or "").strip()
    if len(token) != QR_TOKEN_LEN:
        return VerifyQrResponse(valid=False)

    now = int(time.time())
    oldest = now - (QR_TOKEN_TTL + QR_TOKEN_GRACE)
    for emp in db.query(Employee).all():
        for ts in range(now, oldest - 1, -1):
            if _mint_qr_token(emp, ts) == token:
                return VerifyQrResponse(valid=True, employee_id=emp.id, name=emp.name)

    return VerifyQrResponse(valid=False)


class MpQrLoginRequest(BaseModel):
    # web 登录二维码里的 challenge，小程序扫码后从 JSON 里取出来
    challenge: str = Field(min_length=16, max_length=64)


class MpQrLoginScanOut(BaseModel):
    """扫码结果：告诉手机上即将登录哪个网页账号，用于确认弹框。"""

    account_name: str
    username: str = ""
    position: str = ""
    employee_name: str = ""


@router.post("/qr-login/scan", response_model=MpQrLoginScanOut)
def mp_qr_login_scan(
    req: MpQrLoginRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """快捷扫码扫到 web 登录码：按扫码人的工种匹配网页账号，标记为待确认。

    工种没有对应网页账号时返回 403，文案由 auth.scan_qr_login 给。
    """
    emp = _current_employee(user, db)
    if emp.is_test:
        # 测试账号岗位是「管理员」，不拦就会被映射到 web 的 admin 账号，
        # 等于把真实生产后台连同写权限一起交出去，隔离直接白做。
        raise HTTPException(403, "当前账号不支持登录管理后台")
    return MpQrLoginScanOut(**scan_qr_login(req.challenge, emp.phone, emp.name, emp.position, db))


@router.post("/qr-login/confirm")
def mp_qr_login_confirm(
    req: MpQrLoginRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """手机上点「确认登录」：签发 web 会话，web 端下一次轮询即登录成功。"""
    emp = _current_employee(user, db)
    return {"ok": True, "account_name": confirm_qr_login(req.challenge, emp.phone, db)}


@router.post("/qr-login/cancel")
def mp_qr_login_cancel(
    req: MpQrLoginRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """手机上点「取消」：web 端立刻显示已取消并换新码，不用干等二维码过期。"""
    emp = _current_employee(user, db)
    cancel_qr_login(req.challenge, emp.phone)
    return {"ok": True}


class DispositionLossItem(BaseModel):
    doc_type: str
    type_label: str = ""
    cost_label: str = ""
    doc_id: int
    order_id: str
    product: str = ""
    stage: str = ""
    stage_label: str = ""
    quantity: int = 0
    labor_hours: float = 0.0
    # 报废单这里是物料损失，返工/维修单是额外支出，含义见 cost_label
    material_cost: float = 0.0
    created_at: datetime
    # 同一张单上的其他负责人，便于本人知道是几个人一起担的
    co_owners: list[str] = []


class LossByType(BaseModel):
    doc_type: str
    type_label: str = ""
    cost_label: str = ""
    doc_count: int = 0
    labor_hours: float = 0.0
    material_cost: float = 0.0


class DispositionLossResponse(BaseModel):
    employee_id: str
    name: str = ""
    doc_count: int = 0
    total_quantity: int = 0
    total_labor_hours: float = 0.0
    total_material_cost: float = 0.0
    by_type: list[LossByType] = []
    items: list[DispositionLossItem] = []


@router.get("/disposition-losses", response_model=DispositionLossResponse)
def get_my_disposition_losses(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """当前登录员工涉及的报废 / 返工 / 维修单，以及分摊到他头上的工时与金额。"""
    phone = user.get("phone", "")
    emp = db.query(Employee).filter(Employee.phone == phone).first()
    if not emp:
        raise HTTPException(404, "未绑定员工")

    empty = DispositionLossResponse(employee_id=emp.id, name=emp.name)
    mine = (
        db.query(DispositionOwner)
        .filter(DispositionOwner.employee_id == emp.id)
        .all()
    )
    if not mine:
        return empty

    # 按类型分组取出对应的单据
    ids_by_type: dict[str, list[int]] = {}
    for m in mine:
        ids_by_type.setdefault(m.disposition_type, []).append(m.disposition_id)
    loss_by_key = {(m.disposition_type, m.disposition_id): m for m in mine}

    docs: dict[tuple[str, int], object] = {}
    for doc_type, ids in ids_by_type.items():
        model = DISPOSITION_MODELS.get(doc_type)
        if not model:
            continue
        for d in db.query(model).filter(model.id.in_(ids)).all():
            docs[(doc_type, d.id)] = d
    if not docs:
        return empty

    # 同一张单上的其他负责人
    co: dict[tuple[str, int], list[str]] = {}
    for doc_type, ids in ids_by_type.items():
        rows = (
            db.query(DispositionOwner)
            .options(joinedload(DispositionOwner.employee))
            .filter(
                DispositionOwner.disposition_type == doc_type,
                DispositionOwner.disposition_id.in_(ids),
            )
            .all()
        )
        for o in rows:
            if o.employee_id != emp.id:
                name = o.employee.name if o.employee else o.employee_id
                co.setdefault((doc_type, o.disposition_id), []).append(name)

    items = []
    for key, doc in docs.items():
        doc_type, doc_id = key
        row = loss_by_key.get(key)
        items.append(
            DispositionLossItem(
                doc_type=doc_type,
                type_label=DISPOSITION_TYPE_LABELS.get(doc_type, doc_type),
                cost_label=DISPOSITION_COST_LABELS.get(doc_type, "金额"),
                doc_id=doc_id,
                order_id=doc.order_id,
                product=doc.order.product if doc.order else "",
                stage=doc.stage,
                stage_label=STAGE_LABELS.get(doc.stage, doc.stage),
                quantity=doc.quantity,
                labor_hours=row.labor_hours if row else 0.0,
                material_cost=row.material_cost if row else 0.0,
                created_at=doc.created_at,
                co_owners=co.get(key, []),
            )
        )
    items.sort(key=lambda i: (i.created_at, i.doc_id), reverse=True)

    by_type = []
    for doc_type in sorted(ids_by_type):
        group = [i for i in items if i.doc_type == doc_type]
        if not group:
            continue
        by_type.append(
            LossByType(
                doc_type=doc_type,
                type_label=DISPOSITION_TYPE_LABELS.get(doc_type, doc_type),
                cost_label=DISPOSITION_COST_LABELS.get(doc_type, "金额"),
                doc_count=len(group),
                labor_hours=round(sum(i.labor_hours for i in group), 2),
                material_cost=round(sum(i.material_cost for i in group), 2),
            )
        )

    return DispositionLossResponse(
        employee_id=emp.id,
        name=emp.name,
        doc_count=len(items),
        total_quantity=sum(i.quantity for i in items),
        total_labor_hours=round(sum(i.labor_hours for i in items), 2),
        total_material_cost=round(sum(i.material_cost for i in items), 2),
        by_type=by_type,
        items=items,
    )


# --------------------------------------------------------------- 工单（开工单）


class MpWorkOrderOut(BaseModel):
    """列表项：工单号 + 开工时间 + 完工时间 + 单内工时。"""

    id: int
    # 工单号：14 位开单时间戳。界面只显示它，id 仅用于详情页路由参数
    code: str = ""
    work_date: date
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    item_count: int = 0
    # 单内工时（小时）= 完工时间 − 开工时间；未完工为 0，前端显示「进行中」
    hours: float = 0.0
    # 这张单是否含当前登录人。管理员看全厂时据此区分「我的」与「只读查看的」，
    # 前端只在含本人时给出可操作暗示，别的单点进去仍只读
    is_mine: bool = False


class MpWorkOrderListOut(BaseModel):
    work_orders: list[MpWorkOrderOut] = []
    # 能不能再开一张：名下没有未完工的开工单时为 True。
    # 由后端算好给前端，免得前端自己判断跟建单校验对不上。
    can_start: bool = True
    open_work_order_id: int | None = None
    # 未完工那张单的工单号，前端提示「你还有未完工的工单 2026…」时直接用
    open_work_order_code: str = ""
    # 前端是否显示「全厂 / 我的」切换。管理员与演示账号为 True，
    # 由后端下发而不是前端按岗位猜，避免两边口径漂移
    can_view_all: bool = False
    # 本次返回的是哪个视图，前端据此高亮切换按钮
    scope: str = "mine"
    # 本次筛选的月份（YYYY-MM）及该月列表内工单的总工时（小时）
    month: str = ""
    total_hours: float = 0.0


class MpParticipantOut(BaseModel):
    employee_id: str
    employee_name: str = ""


class MpWorkOrderItemOut(BaseModel):
    order_id: str
    order_no: str = ""
    project_no: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    # 本张开工单填的完工数，未完工时为 None
    completed_qty: int | None = None
    # 加工机台（订单行级）。为空 = 走老链路开工没关联机台，界面上显示「未关联」。
    machine_id: str | None = None
    machine_name: str = ""
    # 其它开工单已累计完工的数量，用来算「本次再做多少就够全量」
    already_done: int = 0
    order_status: str = ""
    # 接力生产（同一订单被多名员工做过）时，完工要按人分配参与度
    participants: list[MpParticipantOut] = []


class MpWorkOrderDetailOut(BaseModel):
    id: int
    # 工单号：14 位开单时间戳，详情页标题显示它
    code: str = ""
    work_date: date
    status: str
    created_at: datetime
    completed_at: datetime | None = None
    can_scan: bool = False
    can_complete: bool = False
    items: list[MpWorkOrderItemOut] = []


class MpScanRequest(BaseModel):
    # 扫码拿到的原始内容。解析放后端做：图纸码是 JSON，也要容忍扫到裸编号。
    content: str = Field(min_length=1, max_length=500)
    # 仅 /work-orders/{id}/scan 使用：选中的加工机台；未选机台不允许加单
    machine_id: str | None = Field(default=None, max_length=20)


class MpScanPreviewOut(BaseModel):
    """扫码识别结果（不落库）：先给前端确认订单并选机台，选完机台才真正加入工单。"""

    order_id: str
    order_no: str = ""
    project_no: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0


class MpQuickScanOut(BaseModel):
    """快捷扫码的分流结果。前端按 action 决定跳转还是弹窗。"""

    position: str
    order_id: str
    order_no: str = ""
    status: str = ""
    current_step: int = 0
    # work_order_added 操作工已把订单加进开工单（现有的或新建的）
    # program          编程，可跳「订单程序时间」页
    # qc               质检，可跳「质检判定」页
    # order_detail     管理员，只读跳「订单详情」页
    # reject           不满足加单/跳转条件，message 为提醒文案
    action: str
    work_order_id: int | None = None
    work_order_is_new: bool = False
    message: str = ""


class MpMachineScanOut(BaseModel):
    """扫机台码的结果：机台信息 + 名下那张未完工开工单。

    前端拿到后进「机台开工」页：上面显示机台，下面列 work_order 里已有的订单
    （可以点选直接绑机台），或再扫订单码。work_order 为 None 表示名下还没有
    未完工单 —— 此时扫到第一个有效订单才会建单，扫完机台就放弃不会留空单。
    """

    machine_id: str
    machine_name: str = ""
    machine_model: str = ""
    work_order: MpWorkOrderDetailOut | None = None


class MpMachineOptionOut(BaseModel):
    """小程序选机台用：number 取编码里的数字位（MC0001 → 1）。"""

    id: str
    name: str = ""
    model: str = ""
    number: int = 0


@router.get("/machines", response_model=list[MpMachineOptionOut])
def list_mp_machines(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """在用工台列表（按编号排序），供工单添加图纸后弹窗选机台编号。"""
    machines = (
        db.query(Machine).filter(Machine.active.is_(True)).order_by(Machine.id).all()
    )
    return [
        MpMachineOptionOut(
            id=m.id,
            name=m.name,
            model=m.model,
            number=int(re.sub(r"\D", "", m.id) or 0),
        )
        for m in machines
    ]


class MpMachineBindRequest(BaseModel):
    machine_id: str = Field(min_length=1, max_length=20)
    # 二选一：点选单里已有订单时直接给 order_id；现场扫订单码时传扫码原文 content，
    # 由后端解析（与 scan_add_order / quick_scan 同一套解析规则，前端不重复实现）。
    order_id: str | None = Field(default=None, max_length=20)
    content: str | None = Field(default=None, max_length=500)


class MpMachineBindOut(BaseModel):
    work_order_id: int
    # 14 位工单号，前端提示「已新建工单 2026…」用；work_order_id 只做路由参数
    work_order_code: str = ""
    work_order_is_new: bool = False
    order_id: str
    machine_id: str
    # 覆盖前那一行的机台，前端用来提示「已从 MC0003 改为 MC0001」
    replaced_machine_id: str | None = None
    message: str = ""


class MpCompleteItem(BaseModel):
    order_id: str
    completed_qty: int = Field(default=0, ge=0)
    contributions: list[ContributionIn] | None = None


class MpCompleteRequest(BaseModel):
    items: list[MpCompleteItem] = []


def _current_employee(user, db: Session) -> Employee:
    """token 里只有手机号，员工身份靠手机号反查（与 employee-info 同口径）。"""
    emp = db.query(Employee).filter(Employee.phone == user.get("phone", "")).first()
    if not emp:
        raise HTTPException(404, "未绑定员工")
    return emp


def _wo_label(work_order: WorkOrder) -> str:
    """文案里对外的开工单标识：优先 14 位工单号，空号的历史单退回 #id。

    界面和提示一律用它，别再手拼 ``#{id}`` —— 自增 id 会断号（本地库就有
    1/2/20/37 这种），当单号用会让人对不上。
    """
    return work_order.code or f"#{work_order.id}"


def _owned_work_order(db: Session, work_order_id: int, employee_id: str) -> WorkOrder:
    work_order = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
    if not work_order:
        raise HTTPException(404, f"工单不存在: #{work_order_id}")
    if employee_id not in [link.employee_id for link in work_order.employees]:
        raise HTTPException(403, f"工单 {_wo_label(work_order)} 不在你名下，无权操作")
    return work_order


def _open_work_order(db: Session, employee_id: str) -> WorkOrder | None:
    return (
        db.query(WorkOrder)
        .join(WorkOrderEmployee, WorkOrderEmployee.work_order_id == WorkOrder.id)
        .filter(
            WorkOrderEmployee.employee_id == employee_id,
            WorkOrder.status != WORK_ORDER_STATUS_DONE,
        )
        .order_by(WorkOrder.id.desc())
        .first()
    )


def _new_work_order(
    db: Session, emp: Employee, order_id: str | None = None, machine_id: str | None = None
) -> WorkOrder:
    """建一张空开工单。订单随后扫码逐个加，建单时不校验订单。

    order_id 给了就顺带带上第一行 —— 机台开工链路要求「扫到第一个有效订单才
    建单」，建单和加第一行是同一个动作，分两步会留下一个可观测的空单窗口。
    """
    today = date.today()
    work_order = WorkOrder(work_date=today, code=next_code(db))
    work_order.employees = [WorkOrderEmployee(employee_id=emp.id, work_date=today)]
    if order_id:
        work_order.items = [WorkOrderItem(order_id=order_id, machine_id=machine_id)]
    db.add(work_order)
    db.commit()
    db.refresh(work_order)
    return work_order


def _get_or_create_open_work_order(db: Session, emp: Employee) -> tuple[WorkOrder, bool]:
    """快捷扫码用：有未完工的就用现有的，没有就新开一张。返回 (开工单, 是否新建)。"""
    existing = _open_work_order(db, emp.id)
    if existing:
        return existing, False
    return _new_work_order(db, emp), True


def _order_add_error(db: Session, order: Order) -> str | None:
    """与开工单无关的加单校验（订单阶段 / 合同状态），返回错误文案；None 表示通过。"""
    reason = startable_error([order], "加入开工单")
    if reason:
        return reason
    blocked = blocked_orders(db, [order.id])
    if blocked:
        return f"订单 {order.id} 所属合同状态为「{blocked[order.id]}」，不能开工"
    return None


def _work_order_add_error(db: Session, work_order: WorkOrder, order: Order) -> str | None:
    """把订单加进某张开工单前的全部校验，返回错误文案；None 表示可以加。

    /work-orders/{id}/scan 与 /quick-scan 共用这一份，加单规则不允许有两套。
    """
    if work_order.status == WORK_ORDER_STATUS_DONE:
        return f"工单 {_wo_label(work_order)} 已完工，不能再添加订单"
    if any(item.order_id == order.id for item in work_order.items):
        return f"订单 {order.id} 已在本张工单里，不用重复扫"
    return _order_add_error(db, order)


def _require_operator(emp: Employee) -> None:
    """开工单由操作工与管理员共同承担。前端只藏了入口，接口层必须自己拦 ——
    否则编程/质检拿到 token 就能替车间开工、完工、改产量。
    只读查看（列表 / 详情）不受此限制。

    管理员放开的只是「开工链」：建单 / 扫码加单 / 机台绑定 / 完工结单。
    程序时长与质检判定仍归编程、质检岗位（见 _require_programmer / _require_qc），
    别把这里的口子顺手扩到那两条链路上。

    测试账号（is_test）例外：它是微信审核用的演示身份，岗位并集覆盖
    操作工/编程/质检三条链路，否则审核员永远点不到开工与质检。
    """
    if emp.is_test:
        return
    if emp.position not in (POSITION_OPERATOR, *ADMIN_POSITIONS):
        raise HTTPException(
            403,
            f"只有「{POSITION_OPERATOR}」或「{POSITION_ADMIN}」岗位可以操作开工单，"
            f"你当前岗位是「{emp.position}」",
        )


def _participants_map(db: Session, order_ids: list[str]) -> dict[str, list[MpParticipantOut]]:
    """订单 → 做过的员工。一次查完，避免逐单 N+1。"""
    if not order_ids:
        return {}
    rows = (
        db.query(WorkOrderItem.order_id, Employee.id, Employee.name)
        .join(WorkOrderEmployee, WorkOrderEmployee.work_order_id == WorkOrderItem.work_order_id)
        .join(Employee, Employee.id == WorkOrderEmployee.employee_id)
        .filter(WorkOrderItem.order_id.in_(order_ids))
        .distinct()
        .all()
    )
    out: dict[str, list[MpParticipantOut]] = {}
    for order_id, emp_id, name in rows:
        out.setdefault(order_id, []).append(
            MpParticipantOut(employee_id=emp_id, employee_name=name)
        )
    return out


def _work_order_detail(
    db: Session, work_order: WorkOrder, readonly: bool = False
) -> MpWorkOrderDetailOut:
    # readonly=True（管理员只读查看）时把 can_scan / can_complete 都关掉，
    # 前端按钮由这两个字段驱动，自然就不显示了，不必在前端再判一次岗位
    items = list(work_order.items)
    order_ids = [i.order_id for i in items]

    orders = (
        {o.id: o for o in db.query(Order).filter(Order.id.in_(order_ids)).all()}
        if order_ids
        else {}
    )
    producing = in_production_order_ids(db, order_ids)
    already: dict[str, int] = {}
    if order_ids:
        already = {
            oid: int(total or 0)
            for oid, total in db.query(
                WorkOrderItem.order_id, func.sum(WorkOrderItem.completed_qty)
            )
            .filter(
                WorkOrderItem.order_id.in_(order_ids),
                WorkOrderItem.work_order_id != work_order.id,
                WorkOrderItem.completed_qty.isnot(None),
                scoped(db, WorkOrderItem),
            )
            .group_by(WorkOrderItem.order_id)
            .all()
        }
    participants = _participants_map(db, order_ids)

    out_items = []
    for item in items:
        order = orders.get(item.order_id)
        out_items.append(
            MpWorkOrderItemOut(
                order_id=item.order_id,
                order_no=order.order_no if order else "",
                project_no=order.project_no if order else "",
                product=order.product if order else "",
                model=order.model if order else "",
                quantity=order.quantity if order else 0,
                completed_qty=item.completed_qty,
                machine_id=item.machine_id,
                machine_name=item.machine.name if item.machine else "",
                already_done=already.get(item.order_id, 0),
                order_status=resolve_order_status(order, producing) if order else "",
                participants=participants.get(item.order_id, []),
            )
        )

    actionable = work_order.status != WORK_ORDER_STATUS_DONE and not readonly
    return MpWorkOrderDetailOut(
        id=work_order.id,
        code=work_order.code,
        work_date=work_order.work_date,
        status=work_order.status,
        created_at=work_order.created_at,
        completed_at=work_order.completed_at,
        can_scan=actionable,
        can_complete=actionable,
        items=out_items,
    )


def _parse_scan_candidates(content: str) -> list[str]:
    """从扫码内容里取出能定位订单的候选编号。

    图纸二维码是 orders.get_qrcode 生成的 JSON：
      {"workOrderNo": "WO41765CH", "orderNo": "OD...", "projectNo": "..."}
    注意 workOrderNo 装的是 orders.id（ERP 里显示为工单号），不是 order_no。
    扫到裸编号也认（现场也可能直接手输）。
    """
    text = (content or "").strip()
    if not text:
        return []
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return [text]
        keys = ("workOrderNo", "orderNo", "order_id", "order_no", "id")
        found = [str(data[k]).strip() for k in keys if data.get(k)]
        return found or [text]
    return [text]


def _resolve_scanned_order(db: Session, candidates: list[str]) -> Order:
    """按扫码内容定位订单。

    order.id 是主键、全局唯一，图纸二维码里的 workOrderNo 装的就是它，所以先按 id
    精确匹配，命中即返回。

    order_no 是**采购单号**，同一合同下几百张订单共用一个值（实测 259 张共用
    「2026090324」），所以只有在唯一命中时才接受。这里原先写的是
    `filter(id.in_(c) | order_no.in_(c)).first()` —— OR 会同时匹配到 259 张，
    而 .first() 没有 ORDER BY，扫 WO41765CH 的码实际返回 WO41581AA，
    把一张毫不相干的订单加进了开工单。
    """
    for cand in candidates:
        order = db.query(Order).filter(Order.id == cand).first()
        if order:
            return order

    for cand in candidates:
        matched = db.query(Order).filter(Order.order_no == cand).limit(2).all()
        if len(matched) == 1:
            return matched[0]
        if matched:
            total = (
                db.query(func.count(Order.id))
                .filter(Order.order_no == cand, scoped(db, Order))
                .scalar()
                or 0
            )
            raise HTTPException(
                400,
                f"编号「{cand}」是采购单号，对应 {total} 张订单，无法确定扫的是哪一张；"
                f"请扫图纸上的订单二维码，或直接输入工单号",
            )

    raise HTTPException(404, f"二维码里的编号「{candidates[0]}」找不到对应订单")


def _work_order_hours_float(w: WorkOrder) -> float:
    """单内工时（小时）= Σ 订单预估工时 × 本单完工数 ÷ 订单数量。

    不是拿「完工时间 − 开工时间」凑时长：工人实际在车间耗的时间包含等料、
    换刀、闲聊，和工单真正完成的活量对不上。按完成度折算，例如一张开工单
    做了某订单的一半、订单预估 0.17h，这张单记 0.085h。
    未完工时 completed_qty 尚未回写，自然按 0 计。
    """
    total = Decimal("0")
    for item in w.items or []:
        order = getattr(item, "order", None)
        if order is None:
            continue
        qty = order.quantity or 0
        if qty <= 0:
            continue
        est = Decimal(str(order.estimated_hours or 0))
        if est <= 0:
            continue
        done = max(0, item.completed_qty or 0)
        if done <= 0:
            continue
        ratio = min(Decimal("1"), Decimal(done) / Decimal(qty))
        total += est * ratio
    return float(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _work_order_rows(
    work_orders: list[WorkOrder], mine_ids: set[int] | None = None
) -> list[MpWorkOrderOut]:
    return [
        MpWorkOrderOut(
            id=w.id,
            code=w.code,
            work_date=w.work_date,
            status=w.status,
            created_at=w.created_at,
            completed_at=w.completed_at,
            item_count=len(w.items),
            hours=_work_order_hours_float(w),
            is_mine=w.id in (mine_ids or set()),
        )
        for w in work_orders
    ]


@router.get("/work-orders", response_model=MpWorkOrderListOut)
def list_my_work_orders(
    scope: str | None = None,
    month: str | None = None,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """开工单列表（按月份筛选，默认当月），按开工时间倒序。

    scope=mine（默认）→ 只返回含本人的单；scope=all → 全厂。
    只有管理员能切到 all，操作工/编程/质检传什么都按 mine 处理，不会因为
    手改参数就看到别人的单。每行带 is_mine，前端据此区分可操作与只读。

    month=YYYY-MM 按工单开工日期（work_date）所在月份筛选；默认当月。
    每行带 hours（Σ 订单预估工时 × 本单完工数 ÷ 订单数量），返回 total_hours
    为当月列表内工单的工时合计。

    can_start 一律按「本人名下有无未完工单」算 —— 管理员现在也能开工，
    不能再像改造前那样恒为 False（那会让他的开工按钮永远是灰的）。

    测试账号（演示身份）默认给全厂，与改造前一致；但它也能切回「我的」。
    """
    emp = _current_employee(user, db)
    month = (month or "").strip() or date.today().strftime("%Y-%m")
    if not re.match(r"^\d{4}-(0[1-9]|1[0-2])$", month):
        raise HTTPException(400, "月份格式应为 YYYY-MM")
    y, m = int(month[:4]), int(month[5:7])
    month_start = date(y, m, 1)
    month_end = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)

    # items 用来算 item_count 与单内工时（按订单预估工时×完成度），
    # 连带 order 一起 joinedload，避免循环里逐行查订单
    query = (
        db.query(WorkOrder)
        .options(
            joinedload(WorkOrder.items).joinedload(WorkOrderItem.order)
        )
        .filter(WorkOrder.work_date >= month_start, WorkOrder.work_date < month_end)
    )

    is_demo = emp.is_test
    can_view_all = is_demo or emp.position in ADMIN_POSITIONS
    if not can_view_all:
        scope = "mine"
    elif scope not in ("mine", "all"):
        # 管理员默认「我的」；演示账号默认「全厂」，保持审核时的观感不变
        scope = "all" if is_demo else "mine"

    if scope == "all":
        work_orders = query.order_by(
            WorkOrder.created_at.desc(), WorkOrder.id.desc()
        ).all()
    else:
        work_orders = (
            query.join(WorkOrderEmployee, WorkOrderEmployee.work_order_id == WorkOrder.id)
            .filter(WorkOrderEmployee.employee_id == emp.id)
            .order_by(WorkOrder.created_at.desc(), WorkOrder.id.desc())
            .all()
        )

    # is_mine 标记：一次查完本人参与过的单号，别在循环里逐张查
    mine_ids = {
        row[0]
        for row in db.query(WorkOrderEmployee.work_order_id)
        .filter(WorkOrderEmployee.employee_id == emp.id)
        .all()
    }
    # 是否还能开工，必须和建单（create_my_work_order）用同一个查询，
    # 否则会出现「列表里只剩完工单、开工按钮却还是灰的」这种自相矛盾
    open_wo = _open_work_order(db, emp.id)
    rows = _work_order_rows(work_orders, mine_ids)
    total_hours = round(sum(r.hours for r in rows), 2)
    return MpWorkOrderListOut(
        work_orders=rows,
        can_start=open_wo is None,
        open_work_order_id=open_wo.id if open_wo else None,
        open_work_order_code=(open_wo.code if open_wo else ""),
        can_view_all=can_view_all,
        scope=scope,
        month=month,
        total_hours=total_hours,
    )


@router.post("/work-orders", response_model=MpWorkOrderDetailOut)
def create_my_work_order(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """开工：先建一张**空**工单，订单随后在机台边扫图纸二维码逐个加进来。

    与 web 端 start_work 的差别就在这：web 是先选好订单再开工，所以要求 order_ids
    非空；小程序开工时还没确定做哪几张，故建单不校验订单，订单的阶段/合同校验
    挪到扫码添加那一步做。「名下不能有未完工的单」这条两端一致。
    """
    emp = _current_employee(user, db)
    _require_operator(emp)
    open_wo = _open_work_order(db, emp.id)
    if open_wo:
        raise HTTPException(
            400,
            f"你还有未完工的工单 {_wo_label(open_wo)}（{open_wo.work_date}），必须先完工结单",
        )

    return _work_order_detail(db, _new_work_order(db, emp))


@router.get("/work-orders/{work_order_id}", response_model=MpWorkOrderDetailOut)
def get_my_work_order(
    work_order_id: int, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """工单详情。

    含本人 → 可操作（加单 / 完工）；不含本人且是管理员 → 只读查看（全厂视图里
    点进去看别人的单）。普通岗位看别人的单仍然 403，口径与 _owned_work_order 一致。
    """
    emp = _current_employee(user, db)
    work_order = db.query(WorkOrder).filter(WorkOrder.id == work_order_id).first()
    if not work_order:
        raise HTTPException(404, f"工单不存在: #{work_order_id}")
    if emp.id in [link.employee_id for link in work_order.employees]:
        return _work_order_detail(db, work_order)
    if emp.position in ADMIN_POSITIONS or emp.is_test:
        # 管理员 / 演示账号可只读查看任意工单，动作开关由 readonly 关掉
        return _work_order_detail(db, work_order, readonly=True)
    raise HTTPException(403, f"工单 {_wo_label(work_order)} 不在你名下，无权操作")


@router.post("/work-orders/{work_order_id}/scan-preview", response_model=MpScanPreviewOut)
def preview_scanned_order(
    work_order_id: int,
    req: MpScanRequest,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """扫图纸二维码，只识别并校验订单能否加入本工单，不写入工单。

    新流程：扫码 → 选加工机台 → 点击机台数字才调 /scan 真正加单；
    弹窗点「取消」时什么都不写进工单。
    """
    emp = _current_employee(user, db)
    _require_operator(emp)
    work_order = _owned_work_order(db, work_order_id, emp.id)

    candidates = _parse_scan_candidates(req.content)
    if not candidates:
        raise HTTPException(400, "二维码内容为空，识别不出订单")
    order = _resolve_scanned_order(db, candidates)
    err = _work_order_add_error(db, work_order, order)
    if err:
        raise HTTPException(400, err)
    return MpScanPreviewOut(
        order_id=order.id,
        order_no=order.order_no or "",
        project_no=order.project_no or "",
        product=order.product or "",
        model=order.model or "",
        quantity=int(order.quantity or 0),
    )


@router.post("/work-orders/{work_order_id}/scan", response_model=MpWorkOrderDetailOut)
def scan_add_order(
    work_order_id: int,
    req: MpScanRequest,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """扫图纸二维码，选好加工机台后把订单加进本张开工单。

    machine_id 必填：新流程只有点了机台数字按钮才调这里，未选机台不能落单。
    """
    emp = _current_employee(user, db)
    _require_operator(emp)
    work_order = _owned_work_order(db, work_order_id, emp.id)

    mid = (req.machine_id or "").strip()
    if not mid:
        raise HTTPException(400, "请选择加工机台后再添加订单")
    machine = db.query(Machine).filter(Machine.id == mid).first()
    if not machine:
        raise HTTPException(404, f"机台不存在: {mid}")
    if not machine.active:
        raise HTTPException(400, f"机台 {machine.id} 已停用，不能开工")

    candidates = _parse_scan_candidates(req.content)
    if not candidates:
        raise HTTPException(400, "二维码内容为空，识别不出订单")

    order = _resolve_scanned_order(db, candidates)

    err = _work_order_add_error(db, work_order, order)
    if err:
        raise HTTPException(400, err)

    db.add(WorkOrderItem(work_order_id=work_order.id, order_id=order.id, machine_id=machine.id))
    db.commit()
    db.refresh(work_order)
    return _work_order_detail(db, work_order)


@router.delete("/work-orders/{work_order_id}/items/{order_id}", response_model=MpWorkOrderDetailOut)
def remove_work_order_item(
    work_order_id: int,
    order_id: str,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """从本张未完工开工单里移除一个订单（只解除本工单的关联，不影响订单本身）。"""
    emp = _current_employee(user, db)
    _require_operator(emp)
    work_order = _owned_work_order(db, work_order_id, emp.id)
    if work_order.status == WORK_ORDER_STATUS_DONE:
        raise HTTPException(400, "该工单已完工，不能移除订单")
    item = next((i for i in work_order.items if i.order_id == order_id), None)
    if not item:
        raise HTTPException(404, f"订单 {order_id} 不在本工单内")
    db.delete(item)
    db.commit()
    db.refresh(work_order)
    return _work_order_detail(db, work_order)


@router.post("/quick-scan", response_model=MpQuickScanOut)
def quick_scan(req: MpScanRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """快捷扫码：扫订单二维码，按岗位分流，前端拿 action 决定跳转还是弹窗。

    操作工 → 把订单加进当前未完工开工单（没有就新开一张）；加单规则与
             /work-orders/{id}/scan 完全一致（同一份 _work_order_add_error）。
    编程   → 订单已到程序阶段才返回 program，否则 reject 让前端弹窗提醒。
    质检   → 订单已有待检阶段才返回 qc，否则 reject。
    管理员 → 与操作工同一条开工链路：能加单就加，加不了跳订单详情（并带提示）。
    程序/质检的放行口径与各目标页面自身一致，避免「跳过去才发现做不了」。
    """
    emp = _current_employee(user, db)
    if emp.position not in (
        POSITION_OPERATOR, POSITION_PROGRAMMER, POSITION_QC, *ADMIN_POSITIONS
    ):
        raise HTTPException(403, f"「{emp.position}」岗位不支持快捷扫码")

    candidates = _parse_scan_candidates(req.content)
    if not candidates:
        raise HTTPException(400, "二维码内容为空，识别不出订单")
    order = _resolve_scanned_order(db, candidates)

    out = MpQuickScanOut(
        position=emp.position,
        order_id=order.id,
        order_no=order.order_no,
        status=resolve_order_status(order, in_production_order_ids(db, [order.id])),
        current_step=order.current_step,
        action="reject",
    )

    if emp.is_test:
        # 审核账号是岗位并集，一个码要能串起整条流程，所以按"这张单现在最该
        # 干的事"分流。顺序有讲究：有待检数量就先去质检（上游已经做完），
        # 停在程序阶段且没填时长就去编程，还能开工就开工，其余当只读详情。
        detail = _order_detail(db, order, emp)
        if any(st.pending_qty > 0 for st in detail.qc_stages):
            out.action = "qc"
            return out
        if _can_edit_program(order):
            out.action = "program"
            return out
        add_error = _order_add_error(db, order)
        if add_error is None:
            work_order, is_new = _get_or_create_open_work_order(db, emp)
            err = _work_order_add_error(db, work_order, order)
            if err is None:
                db.add(WorkOrderItem(work_order_id=work_order.id, order_id=order.id))
                db.commit()
                out.work_order_id = work_order.id
                out.work_order_is_new = is_new
                out.action = "work_order_added"
                out.message = (
                    f"订单 {order.id} 已加入{'新建的' if is_new else ''}工单 {_wo_label(work_order)}"
                )
                return out
            # 已经在别的开工单里之类：不新增，但也没必要拦着看详情
            out.message = err
        else:
            out.message = add_error
        out.action = "order_detail"
        return out

    if emp.position in (POSITION_OPERATOR, *ADMIN_POSITIONS):
        # 操作工与管理员共用同一条开工链路：能开工就加进本人未完工开工单
        # （没有就新建一张），工时与参与度都记在扫码人自己头上。
        # 加不进去时管理员仍跳订单详情（还能看一眼这张单），操作工只弹提示。
        err = _order_add_error(db, order)
        if err:
            out.message = err
            if emp.position in ADMIN_POSITIONS:
                out.action = "order_detail"
            return out
        work_order, is_new = _get_or_create_open_work_order(db, emp)
        out.work_order_id = work_order.id
        out.work_order_is_new = is_new
        err = _work_order_add_error(db, work_order, order)
        if err:
            out.message = err
            if emp.position in ADMIN_POSITIONS:
                out.action = "order_detail"
            return out
        db.add(WorkOrderItem(work_order_id=work_order.id, order_id=order.id))
        db.commit()
        out.action = "work_order_added"
        out.message = f"订单 {order.id} 已加入{'新建的' if is_new else ''}工单 {_wo_label(work_order)}"
        return out

    if emp.position == POSITION_PROGRAMMER:
        if _program_state(order) == "":
            out.message = f"订单 {order.id} 当前状态「{out.status}」，还没到程序阶段"
            return out
        out.action = "program"
        return out

    # 质检：与质检判定页同口径 —— 有待检数量的阶段才值得跳过去
    detail = _order_detail(db, order, emp)
    if not any(s.pending_qty > 0 for s in detail.qc_stages):
        out.message = f"订单 {order.id} 当前状态「{out.status}」，还没到质检阶段或当前无待检"
        return out
    out.action = "qc"
    return out


# ---------------------------------------------------------------- 机台开工
#
# 链路：工作台「快捷扫码」扫到机台码 → 前端本地认出 type=machine → 进「机台开工」页
# → 页面调 /machine-scan 拿机台 + 名下未完工单 → 点选已有订单或再扫订单码
# → /machine-bind 落库。
#
# 机台不是开工的必需品：老链路（扫订单码）照旧能开工，machine_id 留空。

def _parse_machine_code(content: str) -> str:
    """从扫码内容里取出机台编号；不是机台码就返回空串。

    标签上的内容是 {"type":"machine","machineId":"MC0001"}，type 字段是与订单码
    （{"workOrderNo":...}）区分的唯一依据。也容忍直接扫到裸编号 MC0001 ——
    现场有人会把码抄在纸上，或者用别的方式生成。
    """
    text = (content or "").strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return ""
        if data.get("type") != "machine":
            return ""
        return str(data.get("machineId") or "").strip()
    return text if re.fullmatch(r"MC\d{4,6}", text) else ""


@router.post("/machine-scan", response_model=MpMachineScanOut)
def machine_scan(
    req: MpScanRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """扫机台码：返回机台信息 + 本人名下未完工的开工单（含各订单已绑机台）。"""
    emp = _current_employee(user, db)
    _require_operator(emp)

    code = _parse_machine_code(req.content)
    if not code:
        raise HTTPException(400, "这不是机台码，请扫机台上贴的二维码")

    machine = db.query(Machine).filter(Machine.id == code).first()
    if not machine:
        raise HTTPException(404, f"机台 {code} 不存在，可能是旧标签")
    if not machine.active:
        raise HTTPException(400, f"机台 {machine.id} 已停用，不能开工")

    open_wo = _open_work_order(db, emp.id)
    return MpMachineScanOut(
        machine_id=machine.id,
        machine_name=machine.name,
        machine_model=machine.model,
        work_order=_work_order_detail(db, open_wo) if open_wo else None,
    )


@router.post("/machine-bind", response_model=MpMachineBindOut)
def machine_bind(
    req: MpMachineBindRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """把机台绑到某个订单上。三条分支，全走同一套校验：

    1. 订单已经在本人的未完工单里 → 只改机台（原机台不同则覆盖并在 message 里说明）
    2. 订单不在单里 → 走 _work_order_add_error 校验后加一行，并带上机台
    3. 名下还没有未完工单 → 订单校验通过后**连单带行一起建**，不留空单窗口
    """
    emp = _current_employee(user, db)
    _require_operator(emp)

    machine = db.query(Machine).filter(Machine.id == req.machine_id).first()
    if not machine:
        raise HTTPException(404, f"机台不存在: {req.machine_id}")
    if not machine.active:
        raise HTTPException(400, f"机台 {machine.id} 已停用，不能开工")

    # 扫码原文就地解析成订单号，后面的分支只认 order_id
    order_id = (req.order_id or "").strip()
    if not order_id:
        if _parse_machine_code(req.content or ""):
            raise HTTPException(400, "这是机台码，请扫图纸上的订单二维码")
        candidates = _parse_scan_candidates(req.content or "")
        if not candidates:
            raise HTTPException(400, "请提供订单号，或扫订单二维码")
        order_id = _resolve_scanned_order(db, candidates).id

    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, f"订单不存在: {order_id}")

    open_wo = _open_work_order(db, emp.id)
    if open_wo:
        existing = next((i for i in open_wo.items if i.order_id == order.id), None)
        if existing:
            if existing.machine_id == machine.id:
                return MpMachineBindOut(
                    work_order_id=open_wo.id,
                    order_id=order.id,
                    machine_id=machine.id,
                    message=f"订单 {order.id} 已经关联 {machine.id}，不用重复扫",
                )
            replaced = existing.machine_id
            existing.machine_id = machine.id
            db.commit()
            return MpMachineBindOut(
                work_order_id=open_wo.id,
                order_id=order.id,
                machine_id=machine.id,
                replaced_machine_id=replaced,
                message=(
                    f"订单 {order.id} 的机台已改为 {machine.id}"
                    + (f"（原为 {replaced}）" if replaced else "（原来未关联）")
                ),
            )

        err = _work_order_add_error(db, open_wo, order)
        if err:
            raise HTTPException(400, err)
        db.add(
            WorkOrderItem(
                work_order_id=open_wo.id, order_id=order.id, machine_id=machine.id
            )
        )
        db.commit()
        return MpMachineBindOut(
            work_order_id=open_wo.id,
            work_order_code=_wo_label(open_wo),
            order_id=order.id,
            machine_id=machine.id,
            message=f"订单 {order.id} 已加入工单 {_wo_label(open_wo)}，机台 {machine.id}",
        )

    # 没有未完工单：先把订单本身的开工条件校验完再建单，避免留下空单
    err = _order_add_error(db, order)
    if err:
        raise HTTPException(400, err)
    work_order = _new_work_order(db, emp, order_id=order.id, machine_id=machine.id)
    return MpMachineBindOut(
        work_order_id=work_order.id,
        work_order_code=_wo_label(work_order),
        work_order_is_new=True,
        order_id=order.id,
        machine_id=machine.id,
        message=f"已新建工单 {_wo_label(work_order)}，订单 {order.id} 关联机台 {machine.id}",
    )


@router.post("/work-orders/{work_order_id}/complete", response_model=MpWorkOrderDetailOut)
def complete_my_work_order(
    work_order_id: int,
    req: MpCompleteRequest,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """完工。有明细时复用 web 端 complete_work，累计完工数 / 达全量流转质检1 /
    接力参与度那套逻辑不重写第二遍。
    """
    emp = _current_employee(user, db)
    _require_operator(emp)
    work_order = _owned_work_order(db, work_order_id, emp.id)
    if work_order.status == WORK_ORDER_STATUS_DONE:
        raise HTTPException(400, "该开工单已完工，不能重复提交")

    # 空单直接结掉。误点了开工又没有删除入口，留着会永久卡住开工按钮；
    # 没有明细就没有完工数、也不会触发流转质检，直接置完工是安全的。
    if not work_order.items:
        work_order.status = WORK_ORDER_STATUS_DONE
        work_order.completed_at = datetime.now()
        db.commit()
        db.refresh(work_order)
        return _work_order_detail(db, work_order)

    if not req.items:
        raise HTTPException(400, "请填写各订单的本次完工数（本次没做的填 0）")

    complete_work(
        CompleteWorkRequest(
            work_order_id=work_order.id,
            employee_id=emp.id,
            items=[
                CompleteWorkItem(
                    order_id=i.order_id,
                    completed_qty=i.completed_qty,
                    contributions=i.contributions,
                )
                for i in req.items
            ],
        ),
        db,
    )
    db.refresh(work_order)
    return _work_order_detail(db, work_order)


# ------------------------------------------------------------------- 我的订单

PROGRAM_STATE_PENDING = "待编程"
PROGRAM_STATE_DONE = "已编程"
QC_STATE_PENDING = "待质检"
QC_STATE_DONE = "已质检"
class MpMyOrderOut(BaseModel):
    """「我的订单」列表项：订单号 + 订单状态 + 能不能编辑。"""

    order_id: str
    order_no: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    # 流水线状态：齐备 / 待生产 / 生产中 / 质检中 …
    status: str = ""
    # 编程维度：待编程 / 已编程 / ""（还没走到程序阶段）
    program_state: str = ""
    # 质检维度：待质检 / 已质检 / ""（非质检岗、或这单与质检无关）
    qc_state: str = ""
    qc_stage: str = ""
    qc_stage_label: str = ""
    qc_pending_qty: int = 0
    # 列表「订单状态」那一列显示它：编程岗看待编程/已编程、质检岗看待质检/已质检
    # 才有意义，其余情况看流水线状态
    display_status: str = ""
    machining_minutes: float | None = None
    estimated_hours: float = 0
    # True → 小程序里显示绿色的「编辑」按钮
    can_edit: bool = False
    # True → 显示绿色的「判定」按钮
    can_judge: bool = False
    programmers: list[str] = []
    # 这一行属于哪几张统计卡（all / intake / program_pending /
    # waiting_production / in_production / qc_pending / shipping）。
    # 前端点统计卡就按它筛，判定口径只留在后端一处，别在前端用 status 再猜一遍。
    stat_keys: list[str] = []


class MpMyOrderStatOut(BaseModel):
    """「我的订单」顶部的一张统计卡。key 是筛选依据，count 是这一类有几单。

    卡片的集合与顺序按工序走：订单总数 → 待接单 → 待编程 → 待生产 →
    生产中 → 待质检 → 待出货。给哪几张由岗位决定（管理员全给、编程只看
    自己这条链、质检只看待质检），前端只负责渲染 + 按 key 过滤。
    """

    key: str
    label: str
    count: int = 0


class MpMyOrderListOut(BaseModel):
    orders: list[MpMyOrderOut] = []
    # 顶部统计卡（按岗位给）。点击哪张就按 key 过滤 orders
    stats: list[MpMyOrderStatOut] = []
    is_programmer: bool = False
    is_qc: bool = False
    # 下面几个计数是给工作台角标 / 兼容旧前端留的。新前端只用 stats，
    # 「已编程」「已质检」两张卡已按工序口径去掉，done 类恒为 0。
    pending_count: int = 0
    programmed_count: int = 0
    qc_pending_count: int = 0
    qc_done_count: int = 0


class MpMyOrderBadgeOut(BaseModel):
    """工作台「我的订单」入口的角标。

    can_open 决定入口显不显示（操作工不开放），pending 是红色角标上的数字：
    编程岗 = 待编程单数，质检岗 = 待质检单数，管理员与其他岗恒为 0。
    """

    can_open: bool = False
    pending: int = 0
    label: str = ""


class MpQcStageOut(BaseModel):
    """某个质检阶段的待检情况。前端据此决定判定页里能选哪些阶段。"""

    stage: str
    label: str = ""
    upstream_qty: int = 0
    inspected_qty: int = 0
    pending_qty: int = 0


class MpOwnerCandidateOut(BaseModel):
    """可选的工单负责人（做过这张订单的员工），带出参与度帮着分配损耗。"""

    employee_id: str
    employee_name: str = ""
    percent: int | None = None


class MpInspectionOut(BaseModel):
    """这张订单上已有的一条质检批次记录。"""

    id: int
    stage: str
    stage_label: str = ""
    quantity: int = 0
    pass_count: int = 0
    fail_count: int = 0
    scrap_qty: int = 0
    verdict: str = ""
    remark: str = ""
    inspector_id: str | None = None
    inspector_name: str = ""
    # 是不是当前登录的质检员做的
    is_mine: bool = False
    created_at: datetime | None = None


class MpOrderDetailOut(BaseModel):
    """小程序端的订单详情。

    **刻意不含客户名称、单价、金额等商务字段** —— 小程序是给车间员工用的，
    这些不该让他们看到。注意不能只在前端不渲染：接口照样返回的话，抓包或
    开发者工具里就直接看到了，所以从 schema 层就不给。
    """

    order_id: str
    order_no: str = ""
    project_no: str = ""
    material_no: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    priority: str = ""
    order_type: str = ""
    status: str = ""
    program_state: str = ""
    qc_state: str = ""
    create_date: date | None = None
    deadline: date | None = None
    machining_minutes: float | None = None
    estimated_hours: float = 0
    can_edit: bool = False
    can_judge: bool = False
    # 待检的那个阶段，判定页默认用它
    qc_stage: str = ""
    qc_stage_label: str = ""
    qc_pending_qty: int = 0
    programmers: list[str] = []
    qc_stages: list[MpQcStageOut] = []
    owner_candidates: list[MpOwnerCandidateOut] = []
    inspections: list[MpInspectionOut] = []


class MpJudgmentRequest(BaseModel):
    """小程序端的质检判定入参，字段与 web 端 QcJudgmentDialog 提交的一致。

    比 QcJudgmentRequest 少了 order_id（走路径）和 inspector_id（后端从登录态取）。
    """

    stage: Stage
    quantity: int | None = Field(default=None, gt=0)
    scrap_qty: int = Field(default=0, ge=0)
    verdict: Literal["pass", "rework", "repair"] = "pass"
    remark: str = ""
    owners: list[OwnerIn] = []
    return_owners: list[OwnerIn] = []


class MpJudgmentResultOut(BaseModel):
    """判定结果 + 刷新后的订单详情，省一次往返。"""

    message: str = ""
    qc_status: str = ""
    inspected_qty: int = 0
    scrap_qty: int = 0
    passed_qty: int = 0
    rejected_qty: int = 0
    pending_qty: int = 0
    returned_to_production: bool = False
    created_docs: list[str] = []
    detail: MpOrderDetailOut


class MpProgramTimeRequest(BaseModel):
    # 程序时间（分钟），落到 orders.machining_minutes；预估工时由后端按 ÷60÷0.8 算
    machining_minutes: float = Field(ge=0, le=10_000_000)


class MpProgramSheetRowOut(BaseModel):
    name: str
    minutes: float


class MpProgramSheetOut(BaseModel):
    """图纸解析结果。只回算出来的数、不落库 —— 员工核对后再调 program-time 保存。"""

    total_minutes: float
    estimated_hours: float
    sheet_name: str = ""
    rows: list[MpProgramSheetRowOut] = []


def _program_state(order: Order) -> str:
    """待编程 / 已编程 / ""。

    判定口径：停在程序阶段(step 2)且还没填过程序时间 → 待编程；
    填过了、或已推进到投产及之后 → 已编程；还没走到程序阶段 → 空串。
    """
    if order.current_step == PROGRAM_STEP:
        return PROGRAM_STATE_PENDING if order.machining_minutes is None else PROGRAM_STATE_DONE
    if order.current_step > PROGRAM_STEP:
        return PROGRAM_STATE_DONE
    return ""


def _can_edit_program(order: Order) -> bool:
    """只有「待编程」的订单给出编辑入口（小程序里那个绿色按钮）。

    已经填过的不在手机上改：两个编程员同时开着同一张单时，后保存的会静默盖掉
    前一个人的数。要改走 web 端程序管理，那边有全局视角。
    """
    return order.current_step == PROGRAM_STEP and order.machining_minutes is None


def _require_programmer(emp: Employee) -> None:
    """编程岗与管理员都能填程序时间。

    管理员这一条是「我的订单」里待编程单开放给管理员后才需要的：
    前端给了绿色「编辑」入口，后端还按岗位 403 的话，点进去就是白点。
    """
    if emp.is_test:
        return
    if emp.position not in (POSITION_PROGRAMMER, *ADMIN_POSITIONS):
        raise HTTPException(
            403,
            f"只有「{POSITION_PROGRAMMER}」或「{POSITION_ADMIN}」岗位可以填写程序时间，"
            f"你当前岗位是「{emp.position}」",
        )


def _require_qc(emp: Employee) -> None:
    if emp.is_test:
        return
    if emp.position != POSITION_QC:
        raise HTTPException(
            403,
            f"只有「{POSITION_QC}」岗位可以做质检判定，你当前岗位是「{emp.position}」",
        )


def _qc_pending_by_order(db: Session) -> dict[str, tuple[str, int]]:
    """订单 → (待检阶段, 待检数量)。

    口径直接复用 quality.stage_pending_map，也就是 web 端待检队列用的那套
    （待检 = 上游产出 − 本阶段已检），两端不会出现「一边算待检一边算检完」。
    流水线是顺序的，一张订单正常只有一个阶段在等检；真出现多个时取靠前的那个
    —— STAGES 本身就按流水线顺序排。
    """
    out: dict[str, tuple[str, int]] = {}
    for stage in STAGES:
        for order_id, qty in stage_pending_map(db, stage).items():
            out.setdefault(order_id, (stage, qty))
    return out


def _remember_programmer(db: Session, order_id: str, employee_id: str) -> None:
    """记下「这人编程过这张单」。(order_id, employee_id) 有唯一约束，重复保存不再插。"""
    exists = (
        db.query(OrderProgrammer.id)
        .filter(
            OrderProgrammer.order_id == order_id,
            OrderProgrammer.employee_id == employee_id,
        )
        .first()
    )
    if not exists:
        db.add(OrderProgrammer(order_id=order_id, employee_id=employee_id))


def _programmers_map(db: Session, order_ids: list[str]) -> dict[str, list[str]]:
    """订单 → 参与编程的人名，按首次参与先后排。一次查完，避免逐单 N+1。"""
    if not order_ids:
        return {}
    rows = (
        db.query(OrderProgrammer.order_id, Employee.name)
        .join(Employee, Employee.id == OrderProgrammer.employee_id)
        .filter(OrderProgrammer.order_id.in_(order_ids))
        .order_by(OrderProgrammer.created_at, OrderProgrammer.id)
        .all()
    )
    out: dict[str, list[str]] = {}
    for order_id, name in rows:
        out.setdefault(order_id, []).append(name)
    return out


# 「我的订单」顶部统计卡：严格按工序顺序排（备料总开关关闭，没有备料卡）。
# 第一个元素是筛选 key，第二个是卡片文案。给哪几张由岗位决定，见 my_orders。
MY_ORDER_STATS = [
    ("all", "订单总数"),
    ("intake", "待接单"),
    ("program_pending", "待编程"),
    ("waiting_production", "待生产"),
    ("in_production", "生产中"),
    ("qc_pending", "待质检"),
    ("shipping", "待出货"),
]

# 能进「我的订单」的三个岗位。操作工不在其中 —— 他看「我的工单」。
MY_ORDER_POSITIONS = (*ADMIN_POSITIONS, POSITION_PROGRAMMER, POSITION_QC)


def _can_open_my_orders(emp: Employee) -> bool:
    """「我的订单」是否对该岗位开放。

    操作工一律不开放：他手上要看的是「我的工单」（开工单视角），订单维度的
    排产进展属于编程 / 质检 / 管理层的活。前端据此隐藏入口，这里负责兜底。
    """
    return emp.is_test or emp.position in MY_ORDER_POSITIONS


def _stat_keys_of(
    order: Order,
    step: int,
    producing: set[str],
    qc_pending: dict[str, tuple[str, int]],
    fulfilled: set[str],
) -> list[str]:
    """一张订单落在哪几张统计卡上。

    工序口径（备料总开关关闭，一张单在生产链上只落一张卡）：
      待接单 = step0；待编程 = step2 未填程序时间；待生产 = step2 已填（齐备）
      或 step3 未开工；生产中 = step3 已开工；待出货 = step7 且还没开送货单。
    「待生产」把「齐备」也算进来：程序填完就是在等开工，否则这些单只会出现在
    「订单总数」里，点不出来。
    「待质检」是叠加维度 —— 质检1 / 表处 / 质检2 任一阶段还有没检完的数量就挂上。
    「待出货」要排掉已完结：部分出货的单还欠着货，仍然挂在待出货里；
    只有累计出货量够数（orders.fulfilled_at）才算真出完（与仪表盘交期预警同一份
    判断，见 fulfilled_order_ids）。
    """
    keys = ["all"]
    if step == 0:
        keys.append("intake")
    elif step == PROGRAM_STEP:
        keys.append(
            "program_pending" if order.machining_minutes is None else "waiting_production"
        )
    elif step == PRODUCTION_STEP:
        keys.append("in_production" if order.id in producing else "waiting_production")
    elif step == SHIPPING_STEP and order.id not in fulfilled:
        keys.append("shipping")
    if order.id in qc_pending:
        keys.append("qc_pending")
    return keys


def _my_order_ids(
    db: Session, emp: Employee, qc_pending: dict[str, tuple[str, int]] | None = None
) -> list[str]:
    """「我的订单」列表的取数口径，按岗位分三种。

    管理员：全厂订单，与「接单管理」同一数据范围。
    编程岗：所有待编程的订单（还没人填程序时间，谁都能领）+ 我参与编程过、
            但还没开工的订单（程序阶段已填 / 投产待生产）。一旦开工，
            这张单就从他的列表里消失 —— 活已经交给车间了。
    质检岗：只列待质检的订单（待检数量 > 0），检过的单不再占位置。

    操作工不开放，调用方先用 _can_open_my_orders 拦掉，这里兜底抛 403。
    """
    if emp.position in ADMIN_POSITIONS or emp.is_test:
        # 测试账号按管理员口径看全厂：演示库里就十几张单，审核员要能一次看全
        # 各个阶段的样例单，而不是只有他"参与过"的那几张
        return [row[0] for row in db.query(Order.id).all()]

    if emp.position == POSITION_PROGRAMMER:
        pending = [
            row[0]
            for row in db.query(Order.id)
            .filter(
                Order.current_step == PROGRAM_STEP,
                Order.machining_minutes.is_(None),
            )
            .all()
        ]
        mine = [
            row[0]
            for row in db.query(OrderProgrammer.order_id)
            .filter(OrderProgrammer.employee_id == emp.id)
            .all()
        ]
        candidates = list(dict.fromkeys(pending + mine))
        if not candidates:
            return []
        mine_set = set(mine)
        producing = in_production_order_ids(db, candidates)
        rows = (
            db.query(Order.id, Order.current_step)
            .filter(Order.id.in_(candidates))
            .all()
        )
        keep: list[str] = []
        for order_id, step in rows:
            if order_id in mine_set:
                # 我编过的：只留还没开工的（程序阶段 / 待生产）
                if step == PROGRAM_STEP or (
                    step == PRODUCTION_STEP and order_id not in producing
                ):
                    keep.append(order_id)
            elif step == PROGRAM_STEP:
                # 还没人认领的待编程单，谁都能领
                keep.append(order_id)
        return keep

    if emp.position == POSITION_QC:
        # qc_pending 允许调用方传进来复用，列表接口已经算过一遍了，别再算第二次
        wait = qc_pending if qc_pending is not None else _qc_pending_by_order(db)
        return list(wait)

    raise HTTPException(
        403,
        f"「我的订单」只对「{POSITION_ADMIN}」「{POSITION_PROGRAMMER}」"
        f"「{POSITION_QC}」岗位开放，你当前岗位是「{emp.position}」。"
        "车间开工请在「我的工单」里查看。",
    )



def _order_accessible(db: Session, order_id: str, emp: Employee) -> bool:
    """这张订单该不该给他打开详情。

    口径比列表宽一档：列表是「待办」，详情是「这条记录」。质检判完的单还要能
    回看，编程编完、已经开工的单同理 —— 否则从扫码或聊天里点进来就 403，
    人会以为系统坏了。
    """
    if emp.position in ADMIN_POSITIONS or emp.is_test:
        return True
    if emp.position == POSITION_PROGRAMMER:
        pending = db.query(Order.id).filter(
            Order.id == order_id,
            Order.current_step == PROGRAM_STEP,
            Order.machining_minutes.is_(None),
        ).first()
        if pending:
            return True
        return bool(
            db.query(OrderProgrammer.order_id)
            .filter(
                OrderProgrammer.order_id == order_id,
                OrderProgrammer.employee_id == emp.id,
            )
            .first()
        )
    if emp.position == POSITION_QC:
        if (
            db.query(QcInspection.id)
            .filter(
                QcInspection.order_id == order_id,
                QcInspection.inspector_id == emp.id,
            )
            .first()
        ):
            return True
        return order_id in _qc_pending_by_order(db)
    return False


def _visible_order(db: Session, order_id: str, emp: Employee) -> Order:
    """取订单，并确认它在「我的订单」范围内 —— 否则拿工单号就能遍历全厂订单。"""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(404, f"订单不存在: {order_id}")
    if not _order_accessible(db, order_id, emp):
        raise HTTPException(403, f"订单 {order_id} 不在你的「我的订单」范围内")
    return order



def _order_detail(db: Session, order: Order, emp: Employee) -> MpOrderDetailOut:
    status = resolve_order_status(order, in_production_order_ids(db, [order.id]))
    is_qc = emp.position == POSITION_QC or emp.is_test

    qc_stage = ""
    qc_pending_qty = 0
    qc_stages: list[MpQcStageOut] = []
    qc_state = ""
    owner_candidates: list[MpOwnerCandidateOut] = []
    if is_qc:
        # 三个阶段的待检情况都带上，判定页据此列出可选阶段（通常只有一个有待检）
        for stage in STAGES:
            upstream, left = pending_qty(db, order.id, stage)
            qc_stages.append(
                MpQcStageOut(
                    stage=stage,
                    label=STAGE_LABELS[stage],
                    upstream_qty=upstream,
                    inspected_qty=max(0, upstream - left),
                    pending_qty=left,
                )
            )
            if not qc_stage and left > 0:
                qc_stage, qc_pending_qty = stage, left
        owner_candidates = [
            MpOwnerCandidateOut(
                employee_id=c.employee_id, employee_name=c.employee_name, percent=c.percent
            )
            for c in list_order_employees(order.id, db)
        ]

    batches = (
        db.query(QcInspection)
        .filter(QcInspection.order_id == order.id)
        .order_by(QcInspection.created_at, QcInspection.id)
        .all()
    )
    if is_qc:
        if qc_pending_qty > 0:
            qc_state = QC_STATE_PENDING
        elif any(b.inspector_id == emp.id for b in batches):
            qc_state = QC_STATE_DONE

    return MpOrderDetailOut(
        order_id=order.id,
        order_no=order.order_no,
        project_no=order.project_no,
        material_no=order.material_no,
        product=order.product,
        model=order.model,
        quantity=order.quantity,
        priority=order.priority,
        order_type=order.order_type,
        status=status,
        program_state=_program_state(order),
        qc_state=qc_state,
        create_date=order.create_date,
        deadline=order.deadline,
        machining_minutes=order.machining_minutes,
        estimated_hours=order.estimated_hours,
        # 绿色编辑按钮只给编程岗与管理员，否则质检员会看到一个点了就 403 的按钮
        can_edit=_can_edit_program(order)
        and (emp.position in (POSITION_PROGRAMMER, *ADMIN_POSITIONS) or emp.is_test),
        can_judge=is_qc and qc_pending_qty > 0,
        qc_stage=qc_stage,
        qc_stage_label=STAGE_LABELS.get(qc_stage, ""),
        qc_pending_qty=qc_pending_qty,
        programmers=_programmers_map(db, [order.id]).get(order.id, []),
        qc_stages=qc_stages,
        owner_candidates=owner_candidates,
        inspections=[
            MpInspectionOut(
                id=b.id,
                stage=b.stage,
                stage_label=STAGE_LABELS.get(b.stage, b.stage),
                quantity=b.quantity,
                pass_count=b.pass_count,
                fail_count=b.fail_count,
                scrap_qty=b.scrap_qty,
                verdict=b.verdict,
                remark=b.remark,
                inspector_id=b.inspector_id,
                inspector_name=b.inspector.name if b.inspector else "",
                is_mine=b.inspector_id == emp.id,
                created_at=b.created_at,
            )
            for b in batches
        ],
    )


@router.get("/my-orders/badge", response_model=MpMyOrderBadgeOut)
def my_order_badge(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """工作台「我的订单」入口：能不能进 + 有几单待处理（红色角标）。

    只给编程（待编程）和质检（待质检）出数字 —— 管理员看的是全厂，没有"属于
    他的待办"；操作工入口本来就不给。数量与列表接口同一口径（同一份合同过滤），
    不会出现「角标 3、点进去 0 条」。
    """
    emp = _current_employee(user, db)
    if not _can_open_my_orders(emp):
        return MpMyOrderBadgeOut(can_open=False)
    if emp.position in ADMIN_POSITIONS or emp.is_test:
        return MpMyOrderBadgeOut(can_open=True)

    if emp.position == POSITION_PROGRAMMER:
        rows = (
            db.query(Order)
            .filter(
                Order.current_step == PROGRAM_STEP,
                Order.machining_minutes.is_(None),
            )
            .all()
        )
        blocked = blocked_orders(db, [o.id for o in rows])
        return MpMyOrderBadgeOut(
            can_open=True,
            pending=sum(1 for o in rows if o.id not in blocked),
            label=PROGRAM_STATE_PENDING,
        )

    # 剩下的就是质检岗（_can_open_my_orders 已经挡掉其他岗位）
    wait = _qc_pending_by_order(db)
    rows = db.query(Order.id).filter(Order.id.in_(list(wait))).all() if wait else []
    blocked = blocked_orders(db, [row[0] for row in rows])
    return MpMyOrderBadgeOut(
        can_open=True,
        pending=sum(1 for row in rows if row[0] not in blocked),
        label=QC_STATE_PENDING,
    )


@router.get("/my-orders", response_model=MpMyOrderListOut)
def my_orders(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """「我的订单」：按工序顺序给出各环节堆积了多少活。

    统计卡与列表共用**同一份口径**，点哪张卡就筛哪一类，不会出现「卡上有数、
    列表空着」。可见范围按岗位收窄：

      管理员 = 全厂订单，七张卡全给，能看整条产线每个环节的堆积；
      编程岗 = 所有待编程 + 我编过且还没开工的（待生产），开工之后不再展示；
      质检岗 = 只有待质检；
      操作工 = 不开放（403），他看「我的工单」。

    全部岗位都只保留**当前有效合同**（状态=正常）下的订单，见下面的 blocked 过滤。
    """
    emp = _current_employee(user, db)
    factory_wide = emp.position in ADMIN_POSITIONS or emp.is_test
    # 管理员也算编程视角：不给 program_state 的话，界面上看不出哪张待编程。
    is_programmer = (
        emp.position in (POSITION_PROGRAMMER, *ADMIN_POSITIONS) or emp.is_test
    )
    is_qc = emp.position == POSITION_QC or emp.is_test
    # 待检标注给质检岗和全厂口径（管理员要知道哪张在等检），
    # 但只有质检岗能判定，can_judge 在下面单独判。
    show_qc = is_qc or factory_wide

    # 待检映射算一次，_my_order_ids 和下面的行构造共用，别重复扫三张表
    qc_pending = _qc_pending_by_order(db) if show_qc else {}
    ids = _my_order_ids(db, emp, qc_pending)
    orders = db.query(Order).filter(Order.id.in_(ids)).all() if ids else []
    # 只留「当前有效合同」下的工单：blocked_orders 给出挂在取消/暂停/结案合同
    # 底下的那些。这类合同已经推不动了（BLOCKING_STATUSES），工单堆积在待办里
    # 只会把真正要干的活淹掉。不挂合同的工单一并保留 —— 手工建单没有合同归属，
    # 不该因为这条规则凭空消失。
    blocked = blocked_orders(db, [o.id for o in orders])
    if blocked:
        orders = [o for o in orders if o.id not in blocked]
    orders.sort(key=lambda o: (o.create_date or date.min, o.id), reverse=True)

    producing = in_production_order_ids(db, [o.id for o in orders])
    programmers = _programmers_map(db, [o.id for o in orders])
    # 出货阶段的单要再查一次送货单才能分「待出货 / 已完结」和「已出 x/y」，
    # 只查一次复用给所有行
    has_shipping = any(o.current_step == SHIPPING_STEP for o in orders)
    fulfilled = fulfilled_order_ids(db) if has_shipping else set()
    shipped_qty = shipped_qty_map(db, [o.id for o in orders]) if has_shipping else {}

    items = []
    for o in orders:
        status = resolve_order_status(o, producing)
        program_state = _program_state(o) if is_programmer else ""
        qc_state = ""
        qc_stage = ""
        qc_qty = 0
        if show_qc:
            hit = qc_pending.get(o.id)
            if hit:
                qc_state = QC_STATE_PENDING
                qc_stage, qc_qty = hit
        # 状态列先说「这张单该谁动手」，再退到流水线状态。文案与统计卡一一对应：
        # 待质检 → 待编程 → 待接单 → 待生产（含「齐备」）→ 其余流水线状态。
        # 「待确认」「齐备」是 web 端接单 / 备料视角的词，车间看不懂，这里不出现。
        display_status = status
        if qc_state == QC_STATE_PENDING:
            display_status = QC_STATE_PENDING
        elif program_state == PROGRAM_STATE_PENDING:
            display_status = PROGRAM_STATE_PENDING
        elif o.current_step == 0:
            display_status = "待接单"
        elif o.current_step == PROGRAM_STEP:
            display_status = ORDER_STATUS_WAITING_PRODUCTION
        elif o.current_step == SHIPPING_STEP:
            # 出货阶段三种说法：出完 = 已完结；出了一部分 = 待出货（已出 x/y）；
            # 一件没发 = 待出货。只写「已出货」会把只发了一半的单说成做完了。
            done = shipped_qty.get(o.id, 0)
            if o.id in fulfilled:
                display_status = ORDER_STATUS_FULFILLED
            elif done > 0:
                display_status = f"待出货（已出 {done}/{o.quantity}）"
        items.append(
            MpMyOrderOut(
                order_id=o.id,
                order_no=o.order_no,
                product=o.product,
                model=o.model,
                quantity=o.quantity,
                status=status,
                program_state=program_state,
                qc_state=qc_state,
                qc_stage=qc_stage,
                qc_stage_label=STAGE_LABELS.get(qc_stage, ""),
                qc_pending_qty=qc_qty,
                display_status=display_status,
                machining_minutes=o.machining_minutes,
                estimated_hours=o.estimated_hours,
                can_edit=_can_edit_program(o) and is_programmer,
                # 管理员看得到「待质检」标注，但判定只归质检岗
                can_judge=qc_state == QC_STATE_PENDING and is_qc,
                programmers=programmers.get(o.id, []),
                # 这一行属于哪几张统计卡。口径只在服务端算一次，前端点卡片就按
                # key 筛，不用拿 status 字符串再猜一遍（猜错就是「点了没反应」）。
                stat_keys=_stat_keys_of(o, o.current_step, producing, qc_pending, fulfilled),
            )
        )

    # ---- 顶部统计卡：给哪几张由岗位决定，点哪张就筛哪一类 ----
    if factory_wide:
        stat_keys = [key for key, _ in MY_ORDER_STATS]
    elif emp.position == POSITION_PROGRAMMER:
        # 编程只看自己这条链：待编程 + 编完还没开工的，生产中的单已经交出去了
        stat_keys = ["all", "program_pending", "waiting_production"]
    elif emp.position == POSITION_QC:
        stat_keys = ["all", "qc_pending"]
    else:
        stat_keys = ["all"]
    stat_labels = dict(MY_ORDER_STATS)
    stats = [
        MpMyOrderStatOut(
            key=key,
            label=stat_labels[key],
            count=sum(1 for i in items if key in i.stat_keys),
        )
        for key in stat_keys
    ]
    return MpMyOrderListOut(
        orders=items,
        stats=stats,
        is_programmer=is_programmer,
        is_qc=is_qc,
        pending_count=sum(1 for i in items if i.program_state == PROGRAM_STATE_PENDING),
        programmed_count=sum(1 for i in items if i.program_state == PROGRAM_STATE_DONE),
        qc_pending_count=sum(1 for i in items if i.qc_state == QC_STATE_PENDING),
    )



@router.get("/orders/{order_id}", response_model=MpOrderDetailOut)
def my_order_detail(order_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    emp = _current_employee(user, db)
    return _order_detail(db, _visible_order(db, order_id, emp), emp)


@router.post("/orders/{order_id}/program-sheet", response_model=MpProgramSheetOut)
async def upload_program_sheet(
    order_id: str,
    file: UploadFile = File(...),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """上传钢料设定单图纸（.xls），累加「时间」列算出程序时间。

    只解析、不落库：结果回给前端填进输入框，员工核对无误后再调 program-time 保存。
    这样图纸算出来的数不对还能手动改，不会一上传就直接写进库。
    """
    emp = _current_employee(user, db)
    _require_programmer(emp)
    _visible_order(db, order_id, emp)

    filename = file.filename or ""
    if not filename.lower().endswith(".xls"):
        raise HTTPException(400, f"只支持 .xls 图纸，收到的是「{filename or '未命名文件'}」")

    try:
        result = parse_program_sheet(await file.read())
    except ProgramSheetError as e:
        raise HTTPException(400, str(e)) from e

    return MpProgramSheetOut(
        total_minutes=result.total_minutes,
        estimated_hours=hours_from_machining_minutes(result.total_minutes),
        sheet_name=result.sheet_name,
        rows=[MpProgramSheetRowOut(name=r.name, minutes=r.minutes) for r in result.rows],
    )


@router.put("/orders/{order_id}/program-time", response_model=MpOrderDetailOut)
def save_program_time(
    order_id: str,
    req: MpProgramTimeRequest,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """保存程序时间（分钟）：重算预估工时，并把本人记为该订单的编程参与人。

    阶段限制与 web 端 PATCH /orders/{id}/machining 一致 —— 只有停在程序阶段的
    订单能填，推进到投产后预估工时就不该再变。
    """
    emp = _current_employee(user, db)
    _require_programmer(emp)
    order = _visible_order(db, order_id, emp)

    if order.current_step != PROGRAM_STEP:
        current = resolve_order_status(order, in_production_order_ids(db, [order.id]))
        raise HTTPException(
            409,
            f"只有处于「{STEP_LABELS[PROGRAM_STEP]}」阶段的订单可以填写程序时间，"
            f"{order_id} 当前为「{current}」",
        )

    order.machining_minutes = req.machining_minutes
    order.estimated_hours = hours_from_machining_minutes(req.machining_minutes)
    _remember_programmer(db, order.id, emp.id)
    db.commit()
    db.refresh(order)
    return _order_detail(db, order, emp)


# ------------------------------------------------- 报价管理（仅管理员岗位）


def _require_admin(user, db: Session, feature: str = "报价管理") -> Employee:
    """取当前登录员工并确认是管理员。

    报价单、合同、成本全是商务/财务数据（单价、总价、甲方、银行账户、税号、支出），
    车间员工一律 403。业务逻辑不重写，各端点直接委托 web 端那套实现，
    这里只负责把门。feature 只用于把报错文案说对，别让人以为是权限配错了。
    """
    emp = _current_employee(user, db)
    if emp.position not in ADMIN_POSITIONS:
        raise HTTPException(
            403,
            f"只有「{POSITION_ADMIN}」岗位可以访问{feature}，"
            f"你当前岗位是「{emp.position}」",
        )
    return emp


@router.get("/quotes", response_model=list[QuoteSummary])
def mp_list_quotes(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    _require_admin(user, db)
    return list_quotes(db)


@router.post("/quotes/import", response_model=QuoteDetail)
def mp_import_quote(
    payload: QuoteImport, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    _require_admin(user, db)
    return import_quote(payload, db)


@router.get("/quotes/{quote_id}", response_model=QuoteDetail)
def mp_get_quote(quote_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    _require_admin(user, db)
    return get_quote(quote_id, db)


@router.get("/quotes/{quote_id}/history", response_model=list[QuoteItemHistory])
def mp_quote_history(quote_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    _require_admin(user, db)
    return quote_history(quote_id, db)


@router.get("/quotes/{quote_id}/export")
def mp_export_quote(quote_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """生成报价单 xlsx，作为附件返回。

    小程序用 uni.downloadFile 拿这个 URL，再 uni.openDocument 直接打开。
    版式由 app/quote_excel.py 保证与 web 端 exportQuote.js 一致。
    """
    _require_admin(user, db)
    quote = get_quote(quote_id, db)
    try:
        data = build_quote_xlsx(quote)
    except QuoteExportError as e:
        raise HTTPException(400, str(e)) from e

    filename = quote_filename(quote.id)
    # 文件名含中文，只能用 RFC 5987 的 filename*；直接塞进 filename= 会乱码。
    # 同时给一个 ASCII 兜底名，照顾不认 filename* 的老客户端。
    ascii_name = f"quote-{quote.id}.xlsx"
    return Response(
        content=data,
        media_type=XLSX_MIME,
        headers={
            "Content-Disposition": (
                f"attachment; filename=\"{ascii_name}\"; "
                f"filename*=UTF-8''{urllib.parse.quote(filename)}"
            ),
            "Content-Length": str(len(data)),
        },
    )


@router.patch("/quotes/{quote_id}/items/{item_id}", response_model=QuoteItemOut)
def mp_update_quote_item(
    quote_id: str,
    item_id: int,
    req: QuoteItemUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db)
    return update_quote_item(quote_id, item_id, req, db)


@router.get("/contracts", response_model=list[ContractSummary])
def mp_list_contracts(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    _require_admin(user, db)
    return list_contracts(db)


@router.post("/contracts/import", response_model=ContractDetail)
def mp_import_contract(
    payload: ContractImport, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    _require_admin(user, db)
    return import_contract(payload, db)


@router.get("/contracts/{contract_id}", response_model=ContractDetail)
def mp_get_contract(
    contract_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    _require_admin(user, db)
    return get_contract(contract_id, db)


@router.patch("/contracts/{contract_id}/status", response_model=ContractDetail)
def mp_update_contract_status(
    contract_id: str,
    req: ContractStatusUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db)
    return update_contract_status(contract_id, req, db)


@router.patch("/contracts/{contract_id}/items/{item_id}", response_model=ContractDetail)
def mp_update_contract_item(
    contract_id: str,
    item_id: int,
    req: ContractItemQuantityUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db)
    return update_contract_item_quantity(contract_id, item_id, req, db)


# ------------------------------------------------- 接单管理（仅管理员岗位）


class MpAdminOrderOut(BaseModel):
    """接单管理列表项，字段与 web 端接单管理表格的列一一对应。

    额外带上 customer：web 的搜索框支持按客户搜，移动端也是前端过滤，所以得给。
    刻意不含 steps / materials / quality_results —— 777 张工单带上这些嵌套数据是
    882KB，精简到这些字段是 233KB，而列表页根本用不到那些嵌套内容。
    """

    id: str
    order_no: str = ""
    contract_id: str = ""
    project_no: str = ""
    material_no: str = ""
    customer: str = ""
    product: str = ""
    model: str = ""
    quantity: int = 0
    estimated_hours: float = 0
    priority: str = "普通"
    order_type: str = "自主"
    current_step: int = 0
    status: str = ""
    create_date: date | None = None
    deadline: date | None = None


@router.get("/admin/orders", response_model=list[MpAdminOrderOut])
def mp_admin_list_orders(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """全部工单（精简字段）。

    一次拉全量、搜索/筛选/分页都放前端，和 web 端接单管理完全同构 ——
    那边也是后端返回全部、前端 Pager 切片，这样筛选和翻页都是零延迟。
    """
    _require_admin(user, db)
    fields = set(MpAdminOrderOut.model_fields)
    return [
        MpAdminOrderOut(**{k: v for k, v in row.items() if k in fields})
        for row in list_orders(search="", priority="", db=db)
    ]


@router.get("/admin/orders/{order_id}", response_model=OrderResponse)
def mp_admin_get_order(
    order_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """单张工单完整信息。编辑页靠它回填表单（列表接口是精简字段，不够用）。"""
    _require_admin(user, db)
    return get_order(order_id, db)


@router.post("/admin/orders", response_model=OrderResponse)
def mp_admin_create_order(
    data: OrderCreate, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    _require_admin(user, db)
    return create_order(data, db)


@router.put("/admin/orders/{order_id}", response_model=OrderResponse)
def mp_admin_update_order(
    order_id: str,
    data: OrderUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db)
    return update_order(order_id, data, db)


@router.post("/admin/orders/{order_id}/confirm", response_model=OrderResponse)
def mp_admin_confirm_order(
    order_id: str, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """单张接单。已接过的会被 confirm_order 自己拦下（400 + 当前状态）。"""
    _require_admin(user, db)
    return confirm_order(order_id, db)


@router.post("/admin/orders/batch-confirm", response_model=BatchConfirmResponse)
def mp_admin_batch_confirm(
    req: BatchConfirmRequest, user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """批量接单。目标阶段由订单类型 + 备料总开关 + skip_material 共同决定：

    备料总开关关闭（现阶段）→ 自主/半外协恒为齐备/程序，skip_material 不参与判定；
    开关打开时勾选「跳过备料阶段」（默认）→ 齐备/程序，不勾选 → 备料中。
    全外协恒为质检中，开关无效。
    合同状态非「正常」的、以及不在待确认阶段的都会被跳过并在 skipped 里回报原因。
    """
    _require_admin(user, db)
    return batch_confirm(req, db)


@router.post("/orders/{order_id}/judgment", response_model=MpJudgmentResultOut)
def submit_my_judgment(
    order_id: str,
    req: MpJudgmentRequest,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """质检判定。判定逻辑全部复用 web 端那个 submit_judgment，不另写一套：
    报废/返工/维修单、损耗负责人、整批打回投产、合格后推进下一阶段，口径完全一致。

    差别只有一个：inspector_id 一律取登录态，不接受前端传 —— 否则能替别人记功，
    「我已质检过的订单」这个列表也就不可信了。
    """
    emp = _current_employee(user, db)
    _require_qc(emp)
    order = _visible_order(db, order_id, emp)

    result = submit_judgment(
        QcJudgmentRequest(
            order_id=order.id,
            stage=req.stage,
            quantity=req.quantity,
            scrap_qty=req.scrap_qty,
            verdict=req.verdict,
            # 与 web 端 QcJudgmentDialog 一致：employee_id 这个历史单选列取第一位负责人
            employee_id=req.owners[0].employee_id if req.owners else None,
            inspector_id=emp.id,
            remark=req.remark,
            owners=req.owners,
            return_owners=req.return_owners,
        ),
        db,
    )
    db.refresh(order)
    return MpJudgmentResultOut(
        message=result.message,
        qc_status=result.qc_status,
        inspected_qty=result.inspected_qty,
        scrap_qty=result.scrap_qty,
        passed_qty=result.passed_qty,
        rejected_qty=result.rejected_qty,
        pending_qty=result.pending_qty,
        returned_to_production=result.returned_to_production,
        created_docs=result.created_docs,
        detail=_order_detail(db, order, emp),
    )


# ---------------- 成本管理（仅管理员：看板 + 补发票 + 记一笔） ----------------
# 小程序端放开「新增」，仍不做编辑/删除，也不做纳入库存/撤销入库：
# 改数、删记录、入库都涉及账实一致，错误代价高且需要看全局上下文，
# 留在 web 端。现场真正高频的是两件事 —— 买完当场记一笔、拍张发票补上去。
# 录错了不提供撤销，卡片展开区和列表顶部都提示「要改请到 web 端」。


@router.get("/costs/groups", response_model=CostGroupsOut)
def mp_list_cost_groups(
    f: CostFilter = Depends(),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """按组游标分页的成本明细。与 web 的 /api/costs/groups 同一套筛选与口径。"""
    _require_admin(user, db, "成本管理")
    from app.cost_query import list_groups

    return list_groups(db, f)


@router.get("/costs/stats", response_model=CostStatsOut)
def mp_cost_stats(
    f: CostFilter = Depends(),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """月度合计、分类分布、缺票数与筛选项，全由 SQL 聚合，不再拉全量明细。"""
    _require_admin(user, db, "成本管理")
    from app.cost_query import stats

    return stats(db, f)


@router.get("/costs/batches", response_model=list[CostBatchOut])
def mp_list_cost_batches(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """采购单列表（带发票与合计）。与 web 端同一个 list_batches。"""
    _require_admin(user, db, "成本管理")
    return list_batches(db)


@router.post("/costs/batches", response_model=CostBatchOut)
def mp_create_cost_batch(
    req: CostBatchIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """建一张采购单。业务逻辑全走 costs.create_batch，与 web 同一条路径。

    这里只负责把门：成本是财务数据，车间员工 403。
    **不能省这一步**：web 的 /api/costs/batches 只要求登录，
    小程序若直接调它，车间员工拿着自己的 mp token 就能建单录支出。
    """
    emp = _require_admin(user, db, "成本管理")
    return create_batch_core(
        req, db,
        allow_reimburse=bool(emp.is_super_admin) or emp.position == POSITION_SUPER_ADMIN,
    )


@router.post("/costs/batches/{batch_id}/invoices", response_model=CostInvoiceOut)
async def mp_upload_batch_invoice(
    batch_id: int,
    file: UploadFile = File(...),
    is_formal: bool = Form(False),
    invoice_kind: str = Form(""),
    invoice_no: str = Form(""),
    invoice_date: str = Form(""),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """给采购单传发票（手机拍照/相册/拍照识别入账）。校验与落盘走 web 同一个实现。"""
    _require_admin(user, db, "成本管理")
    # is_formal 必须显式传：直接调路由函数时它的默认值是 Form 对象而不是 bool，
    # 交给 SQLAlchemy 写 Boolean 列会炸。invoice_kind/invoice_no/invoice_date 同理显式透传。
    return await upload_batch_invoice(
        batch_id,
        file,
        is_formal=is_formal,
        invoice_kind=invoice_kind,
        invoice_no=invoice_no,
        invoice_date=invoice_date,
        source="mp",
        db=db,
    )


@router.get("/costs", response_model=list[CostRecordOut])
def mp_list_costs(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """全部成本记录，筛选/统计交给前端 —— 与 web 端同一个 list_cost_records。

    返回里带 invoices 和 invoice_missing，前端不用自己去算「哪几笔缺票」。
    """
    _require_admin(user, db, "成本管理")
    return list_cost_records(db)


@router.post("/costs", response_model=CostRecordOut)
def mp_create_cost(
    req: CostRecordIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """记一笔支出。业务逻辑全走 costs.create_cost_record，与 web 是同一条路径。

    这里只负责把门：成本是财务数据（单价、供应商、支出总额），车间员工 403。
    新建记录的数据域由 Session 的 before_flush 自动打标，
    测试账号录的不会混进真实账目，也不需要业务代码判断。
    """
    emp = _require_admin(user, db, "成本管理")
    return create_cost_record(
        req, db,
        allow_reimburse=bool(emp.is_super_admin) or emp.position == POSITION_SUPER_ADMIN,
    )


@router.post("/costs/{cost_id}/invoices", response_model=CostRecordOut)
async def mp_upload_cost_invoice(
    cost_id: int,
    file: UploadFile = File(...),
    is_formal: bool = Form(False),
    invoice_kind: str = Form(""),
    invoice_no: str = Form(""),
    invoice_date: str = Form(""),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """补一张发票。校验、落盘、置「已开票」全走 costs.attach_invoice，与 web 同一条路径。"""
    emp = _require_admin(user, db, "成本管理")
    record = get_cost_or_404(db, cost_id)
    attach_invoice(
        db,
        record,
        await file.read(),
        file.filename or "",
        source="mp",
        uploaded_by=f"{emp.id} {emp.name}".strip(),
        is_formal=is_formal,
        invoice_kind=invoice_kind,
        invoice_no=invoice_no,
        invoice_date=invoice_date,
    )
    return record_out(db, record)


@router.patch("/costs/invoices/{invoice_id}", response_model=CostInvoiceOut)
def mp_update_cost_invoice(
    invoice_id: int,
    req: CostInvoiceUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """改一张票的「正式 / 非正式」。逻辑与 web 同一条 update_invoice（含审计）。"""
    _require_admin(user, db, "成本管理")
    return update_invoice(invoice_id, req, db)


@router.delete("/costs/invoices/{invoice_id}")
def mp_delete_cost_invoice(
    invoice_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """删一张传错的发票。查询走 ORM，is_test 过滤自动生效，删不到别人数据域的票。"""
    _require_admin(user, db, "成本管理")
    invoice = db.query(CostInvoice).filter(CostInvoice.id == invoice_id).first()
    if not invoice:
        raise HTTPException(404, f"发票不存在: #{invoice_id}")
    remove_invoice(db, invoice)
    return {"deleted": invoice_id}


# ---------------- 经营管理：费用收支（仅管理员，全功能） ----------------
# 小程序端开的是全功能（增/改/删 + 传凭证），业务逻辑全走 routers/cash.py，
# 与 web 完全同一条路径；这里只负责把门和记录操作人。
# 误操作的防线放在前端（删除二次确认），后端不做软删 —— 与成本页口径一致：
# 改错就删了重录，留软删标记会让每一处统计都要额外排除它。


@router.get("/cash", response_model=list[CashEntryOut])
def mp_list_cash(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """全部费用收支。筛选与统计交给前端，与 web 的 GET /api/cash 返回一致。"""
    _require_admin(user, db, "费用收支")
    return list_cash_entries(db)


@router.post("/cash", response_model=CashEntryOut)
def mp_create_cash(
    req: CashEntryIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """记一笔收付款。数据域由 Session 的 before_flush 按 token 自动打标。"""
    _require_admin(user, db, "费用收支")
    return create_cash_entry(req, db)


@router.delete("/cash/vouchers/{voucher_id}")
def mp_delete_voucher(
    voucher_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """删一张传错的凭证。查询走 ORM，is_test 过滤自动生效。"""
    _require_admin(user, db, "费用收支")
    voucher = db.query(CashVoucher).filter(CashVoucher.id == voucher_id).first()
    if not voucher:
        raise HTTPException(404, f"凭证不存在: #{voucher_id}")
    return {"deleted": remove_voucher(db, voucher)}


@router.post("/cash/{entry_id}/vouchers", response_model=CashEntryOut)
async def mp_upload_voucher(
    entry_id: int,
    file: UploadFile = File(...),
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """补一张凭证（转账截图/收据）。校验与落盘全走 cash.attach_voucher。"""
    emp = _require_admin(user, db, "费用收支")
    entry = get_entry_or_404(db, entry_id)
    return attach_voucher(
        db,
        entry,
        await file.read(),
        file.filename or "",
        source="mp",
        uploaded_by=f"{emp.id} {emp.name}".strip(),
    )


@router.patch("/cash/{entry_id}", response_model=CashEntryOut)
def mp_update_cash(
    entry_id: int,
    req: CashEntryUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db, "费用收支")
    return update_cash_entry(get_entry_or_404(db, entry_id), req, db)


@router.delete("/cash/{entry_id}")
def mp_delete_cash(
    entry_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db, "费用收支")
    return {"deleted": delete_cash_entry(get_entry_or_404(db, entry_id), db)}


# ---------------- 经营管理：订单收入（仅管理员，全功能） ----------------
# 待确认清单、确认、改金额、撤回全部开放。手机上这两个动作风险最高
# （确认会生成账目、撤回会抹掉一笔收入），前端各加一道 showModal 二次确认，
# 后端仍按「累计确认不能超过出货额」把关 —— 前端提示挡得住手滑，挡不住看错客户，
# 但账目本身不会因为误点而错账。


@router.get("/revenue", response_model=RevenueBoardOut)
def mp_revenue_board(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """待确认清单 + 已确认列表，与 web 的 GET /api/revenue 同一份实现。"""
    _require_admin(user, db, "订单收入")
    return revenue_board(db)


@router.post("/revenue/confirm", response_model=RevenueOut)
def mp_confirm_revenue(
    req: RevenueConfirmIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db, "订单收入")
    return confirm_revenue(req, db)


@router.patch("/revenue/{record_id}", response_model=RevenueOut)
def mp_update_revenue(
    record_id: int,
    req: RevenueUpdate,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db, "订单收入")
    return update_revenue_record(get_revenue_or_404(db, record_id), req, db)


@router.delete("/revenue/{record_id}")
def mp_withdraw_revenue(
    record_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    _require_admin(user, db, "订单收入")
    return {"deleted": withdraw_revenue(get_revenue_or_404(db, record_id), db)}


# ---------------- 考勤（小程序：打卡 + 我的考勤 + 请假） ----------------
# 打卡时间一律用服务器时间：手机本地时间可以随便改，把时间调到 08:00 再打卡，
# 用客户端时间的系统就会认。客户端只负责把定位一起发上来。
#
# 定位只留底、不拦截。铁皮厂房里 GPS 漂移几百米是常事，硬拦会让「人在车间却
# 打不上卡」，那种怨气比考勤漏洞更难处理；漂移记录留着，事后核查用得上。


def _today_payload(db: Session, emp: Employee) -> TodayOut:
    settings = settings_or_default(db)
    workdays = att_calc.parse_workdays(settings["workdays"])
    now = datetime.now()
    yday = now.date() - timedelta(days=1)
    schedules = sched_mod.load_range(db, yday, now.date(), emp.id)

    def schedule_of(d):
        return schedules.get((emp.id, d))

    # 夜班跨零点：次日早上仍显示昨天那张夜班记录，方便打下班卡
    day = att_calc.active_work_date(now, schedule_of)
    explicit = schedule_of(day)
    shift = att_calc.effective_shift(day, explicit, workdays)
    start_dt, end_dt, _rest, start_t, end_t = att_calc.shift_bounds(
        day, emp, settings, shift
    )
    rec = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.employee_id == emp.id, AttendanceRecord.work_date == day)
        .first()
    )
    leaves = expand_leaves(db, day, day)
    cell = att_calc.day_status(
        day, emp, rec, leaves.get((emp.id, day)), settings, workdays,
        schedule_shift=explicit, now=now,
    )
    return TodayOut(
        geofence_enabled=bool(settings.get("enforce_geofence")) and settings.get("work_lat") is not None,
        date=day.isoformat(),
        weekday_label=WEEKDAY_LABELS[day.isoweekday() - 1],
        shift=shift,
        shift_label=att_calc.SHIFT_LABELS.get(shift, ""),
        work_start=start_t.strftime("%H:%M"),
        work_end=end_t.strftime("%H:%M"),
        clock_in=cell["clock_in"],
        clock_out=cell["clock_out"],
        status=cell["status"],
        status_label=cell["status_label"],
        leave_type=cell["leave_type"],
        server_time=now.strftime("%H:%M:%S"),
    )


@router.get("/attendance/today", response_model=TodayOut)
def mp_attendance_today(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    return _today_payload(db, _current_employee(user, db))


@router.post("/attendance/clock", response_model=TodayOut)
def mp_attendance_clock(
    req: ClockIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    emp = _current_employee(user, db)
    settings = settings_or_default(db)
    now = datetime.now()
    yday = now.date() - timedelta(days=1)
    schedules = sched_mod.load_range(db, yday, now.date(), emp.id)

    def schedule_of(d):
        return schedules.get((emp.id, d))

    # 先确定这一下打的是哪天的哪个班次（夜班次日早上打的是昨天夜班的下班卡）
    info = att_calc.resolve_punch(now, emp, settings, schedule_of)
    day = info["work_date"]
    # 排了日班/夜班的人只能在有效打卡时段内打卡（班次前后各 2 小时）
    vf, vt = info.get("valid_from"), info.get("valid_to")
    if vf and vt and not (vf <= now <= vt):
        raise HTTPException(400, att_calc.window_error(info))

    enabled_from = settings.get("enabled_from")
    if enabled_from and day < enabled_from:
        raise HTTPException(400, f"考勤从 {enabled_from} 起启用，今天还打不了卡")

    # 地理围栏：配置了打卡点才判，且要 enforce_geofence 打开才真的拦人。
    # 未启用时只记录距离，方便上线前观察真实的 GPS 漂移有多大。
    from app.attendance_geo import judge

    dist, flagged, reject = judge(settings, req.lat, req.lng)
    if reject:
        raise HTTPException(400, reject)

    row = (
        db.query(AttendanceRecord)
        .filter(AttendanceRecord.employee_id == emp.id, AttendanceRecord.work_date == day)
        .first()
    )

    if req.action == "in":
        if row and row.clock_in:
            raise HTTPException(400, f"本班次已经打过上班卡了（{row.clock_in:%m-%d %H:%M}）")
        if row is None:
            row = AttendanceRecord(
                employee_id=emp.id, work_date=day, source=SOURCE_MP, operator_id=emp.id
            )
            db.add(row)
        row.clock_in = now
        row.in_lat = req.lat
        row.in_lng = req.lng
        row.in_addr = req.addr
        row.in_distance = dist
        row.in_out_of_range = flagged
    else:
        if row is None or not row.clock_in:
            raise HTTPException(400, "还没打上班卡，先打上班卡")
        if row.clock_out:
            raise HTTPException(400, f"本班次已经打过下班卡了（{row.clock_out:%m-%d %H:%M}）")
        row.clock_out = now
        row.out_lat = req.lat
        row.out_lng = req.lng
        row.out_addr = req.addr
        row.out_distance = dist
        row.out_out_of_range = flagged

    db.commit()
    return _today_payload(db, emp)


@router.get("/attendance/makeups", response_model=list[MakeupOut])
def mp_list_makeups(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """我提交过的补卡申请。只能看自己的。"""
    emp = _current_employee(user, db)
    rows = (
        db.query(AttendanceMakeup)
        .filter(AttendanceMakeup.employee_id == emp.id)
        .order_by(AttendanceMakeup.created_at.desc())
        .limit(50)
        .all()
    )
    return makeup_out(db, rows)


@router.get("/attendance/makeups/pending", response_model=list[MakeupOut])
def mp_pending_makeups(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """待审批的补卡申请（管理员在手机上审批用）。

    web 的 /api/attendance/makeups 只要求登录，小程序直接调它会绕过岗位校验 ——
    车间员工拿着自己的 token 就能看所有人的补卡申请。所以这里走 _require_admin。
    """
    _require_admin(user, db, "补卡审批")
    return list_makeups(status="pending", db=db)


@router.post("/attendance/makeups/{makeup_id}/approve", response_model=MakeupOut)
def mp_approve_makeup(
    makeup_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """手机上批准补卡。业务逻辑复用 web 的 approve_makeup。"""
    emp = _require_admin(user, db, "补卡审批")
    return approve_makeup(
        makeup_id, db=db,
        user={"name": emp.name, "employee_id": emp.id, "position": emp.position},
    )


@router.post("/attendance/makeups/{makeup_id}/reject", response_model=MakeupOut)
def mp_reject_makeup(
    makeup_id: int,
    req: MakeupRejectIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """手机上驳回补卡。"""
    emp = _require_admin(user, db, "补卡审批")
    return reject_makeup(
        makeup_id, req, db=db,
        user={"name": emp.name, "employee_id": emp.id, "position": emp.position},
    )


@router.post("/attendance/makeups", response_model=MakeupOut)
def mp_create_makeup(
    req: MakeupIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """提交补卡申请。审批人是管理员，批准后才写进考勤记录。

    当天已经打过这个卡时直接拒绝 —— 让人提交一张注定被驳的单子没有意义。
    """
    emp = _current_employee(user, db)
    today = datetime.now().date()
    if req.work_date > today:
        raise HTTPException(400, "不能给未来日期补卡")
    if req.work_date < today - timedelta(days=7):
        raise HTTPException(400, "只能补最近 7 天内的卡，更早的请找管理员")

    dup = (
        db.query(AttendanceMakeup)
        .filter(
            AttendanceMakeup.employee_id == emp.id,
            AttendanceMakeup.work_date == req.work_date,
            AttendanceMakeup.action == req.action,
            AttendanceMakeup.status == MAKEUP_PENDING,
        )
        .first()
    )
    if dup:
        raise HTTPException(400, "这一天的这个卡点已经提交过申请，等管理员处理")

    rec = (
        db.query(AttendanceRecord)
        .filter(
            AttendanceRecord.employee_id == emp.id,
            AttendanceRecord.work_date == req.work_date,
        )
        .first()
    )
    if rec and ((req.action == "in" and rec.clock_in) or (req.action == "out" and rec.clock_out)):
        raise HTTPException(400, "这个卡点已经有打卡记录了，不需要补卡")

    row = AttendanceMakeup(
        employee_id=emp.id,
        work_date=req.work_date,
        action=req.action,
        clock_time=req.clock_time,
        reason=req.reason.strip(),
        status=MAKEUP_PENDING,
    )
    db.add(row)
    db.flush()
    audit.record(
        db, action="create", module="attendance",
        target_id=str(row.id),
        target_label=f"补卡申请 {req.work_date} {req.clock_time}",
        summary=f"提交补卡：{emp.name} {req.work_date} {req.action} {req.clock_time}（{req.reason.strip()}）",
    )
    db.commit()
    db.refresh(row)
    return makeup_out(db, [row])[0]


@router.get("/attendance/calendar", response_model=AttendanceCalendarOut)
def mp_attendance_calendar(
    month: str = "",
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """只看自己的。员工之间互不可见 —— 谁几点来、请了几天假是隐私。"""
    emp = _current_employee(user, db)
    return attendance_calendar(month=month, employee_id=emp.id, db=db)


# ==================== 考勤看板 / 待审批（仅超级管理员） ====================

def _require_super_admin(user, db: Session, feature: str = "全员考勤") -> Employee:
    """超管门禁：全员考勤与审批只给「超级管理员」岗位或被授权的超管标记。

    管理员（车间主任那一级）能看本部门但不能一次拉走全厂考勤 ——
    这里刻意比 _require_admin 更严，和 web 的 require_super_admin 同口径。
    """
    emp = _current_employee(user, db)
    if not (emp.is_super_admin or emp.position == POSITION_SUPER_ADMIN):
        raise HTTPException(
            403,
            f"只有超级管理员可以查看{feature}，你当前岗位是「{emp.position}」",
        )
    return emp


@router.get("/attendance/admin/board", response_model=AttendanceCalendarOut)
def mp_attendance_board(
    month: str = "",
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """全员考勤看板：一个月内所有在职员工的逐日考勤。

    直接复用 web 的 calendar（employee_id 留空即全员），只是把门换成超管。
    一次返回全月数据（20 人 × 31 天 ≈ 150KB），手机上翻月份不卡。
    """
    _require_super_admin(user, db)
    return attendance_calendar(month=month, employee_id="", db=db)


@router.get("/attendance/admin/pending", response_model=AttendancePendingOut)
def mp_attendance_pending(
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """待超管审批的请假单与补卡申请。"""
    _require_super_admin(user, db)
    return AttendancePendingOut(
        leaves=list_leaves(status="pending", month="", employee_id="", db=db),
        makeups=list_makeups(status="pending", db=db),
    )


@router.post("/attendance/leaves/{leave_id}/approve", response_model=LeaveRequestOut)
def mp_approve_leave(
    leave_id: int,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """手机上批准请假。余额校验、审计、状态流转复用 web 的 approve_leave。"""
    emp = _require_super_admin(user, db, "请假审批")
    return approve_leave(leave_id, approver=emp.id, db=db)


@router.post("/attendance/leaves/{leave_id}/reject", response_model=LeaveRequestOut)
def mp_reject_leave(
    leave_id: int,
    req: LeaveRejectIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """手机上驳回请假。"""
    emp = _require_super_admin(user, db, "请假审批")
    return reject_leave(leave_id, req, approver=emp.id, db=db)


@router.get("/attendance/types", response_model=list[LeaveTypeOut])
def mp_attendance_types(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """启用的假期类型，提交请假时选。"""
    return [t for t in list_types(db=db) if t.active]


@router.get("/attendance/leave-balance")
def mp_attendance_balance(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    """自己的假期余额（只有管余额的类型才有行）。"""
    emp = _current_employee(user, db)
    rows = _balance_rows(db, datetime.now().year)
    return [r for r in rows if r.employee_id == emp.id]


@router.get("/attendance/leaves", response_model=list[LeaveRequestOut])
def mp_attendance_leaves(user=Depends(_get_mp_user), db: Session = Depends(get_db)):
    emp = _current_employee(user, db)
    return list_leaves(status="", month="", employee_id=emp.id, db=db)


@router.post("/attendance/leaves", response_model=LeaveRequestOut)
def mp_attendance_create_leave(
    req: LeaveRequestIn,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """给自己请假。业务校验（天数自洽、余额够不够）全走 web 那套。"""
    emp = _current_employee(user, db)
    if req.employee_id and req.employee_id != emp.id:
        raise HTTPException(403, "只能给自己提交请假")
    req.employee_id = emp.id
    return create_leave(req, backfilled=False, created_by=emp.id, db=db)

# ------------------------------------------------- 生产大盘（仅管理员/超级管理员，只读）

@router.get("/production-board", response_model=BoardOverviewOut)
def mp_production_board(
    user=Depends(_get_mp_user), db: Session = Depends(get_db)
):
    """正常合同及合同内工单的生产进度总览（仅管理员/超级管理员）。"""
    _require_admin(user, db, "生产大盘")
    return production_board.get_board_overview(db)


@router.get(
    "/production-board/contracts/{contract_id}",
    response_model=BoardContractDetailOut,
)
def mp_production_board_contract(
    contract_id: str,
    user=Depends(_get_mp_user),
    db: Session = Depends(get_db),
):
    """单个正常合同的进度与订单明细（仅管理员/超级管理员）。"""
    _require_admin(user, db, "生产大盘")
    detail = production_board.get_contract_detail(db, contract_id)
    if detail is None:
        raise HTTPException(404, "合同不存在或不是正常状态")
    return detail

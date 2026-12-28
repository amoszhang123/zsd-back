import hashlib
import hmac
import json
import os
import secrets
import threading
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.security import (
    is_hashed,
    login_throttle,
    parse_users,
    password_fingerprint,
    verify_password,
)

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from pydantic import BaseModel

from app.qr_image import render_qr_data_uri

router = APIRouter(prefix="/api/auth", tags=["auth"])

# position 是员工管理里的工种：web 模块可见性按工种配置（见 routers/permissions.py），
# 登录账号在这里绑定一个工种，token 里带上它，前端据此拉可见模块。
# 账号从 .env 的 WEB_USERS 读，密码存 scrypt 哈希（见 app/security.py）。
# 没配时回落到这套内置默认 —— 不是鼓励用默认密码，而是避免「漏配一个环境变量
# 就登不进后台」这种更难排查的故障；启动日志会明确警告。
DEFAULT_USERS = {
    "admin": {"password": "admin123", "name": "管理员", "role": "admin", "position": "管理员"},
    "operator": {"password": "123456", "name": "操作员", "role": "operator", "position": "操作工"},
}

USERS: dict[str, dict] = parse_users(settings.web_users) or dict(DEFAULT_USERS)
USING_DEFAULT_USERS = not settings.web_users.strip()
# 明文密码只在本地开发时容忍：哈希格式固定以 scrypt$ 开头
PLAINTEXT_USERS = [u for u, v in USERS.items() if not is_hashed(v["password"])]

# token 落到共享文件：多个 gunicorn worker 读写同一份，重启也不丢。
# 用 os.replace 原子替换，避免并发写坏文件；expires 存 ISO 字符串（JSON 不能存 datetime）。
_TOKEN_FILE = Path(os.getenv("TOKEN_FILE", "/tmp/zsd_tokens.json"))
_token_lock = threading.Lock()


def _load_tokens() -> dict[str, dict]:
    try:
        with open(_TOKEN_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_tokens(data: dict[str, dict]) -> None:
    tmp = _TOKEN_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, _TOKEN_FILE)


def _set_token(token: str, info: dict) -> None:
    with _token_lock:
        now = datetime.now().isoformat()
        data = {k: v for k, v in _load_tokens().items()
                if v.get("expires", "") > now}          # 顺手清理过期
        data[token] = info
        _save_tokens(data)


def _get_token(token: str, db: Session | None = None) -> dict | None:
    info = _load_tokens().get(token)
    if not info:
        return None
    if info.get("expires", "") < datetime.now().isoformat():
        return None
    # 密码改过之后旧 token 全部作废：指纹不一致就当没登录。
    # 升级前签发的 token 没有 pv 字段，同样作废 —— 放行等于给已泄露的会话
    # 留最多 12 小时的窗口。代价是上线后所有人重新登录一次，
    # 这在换密码的当口是应该的。
    # 只对 web 会话校验密码指纹。
    #
    # 这里踩过一次坑：最早是靠「有没有 username」来区分，但小程序 token 的
    # username 存的是手机号，被当成 web 会话拿去 USERS 里查，查不到就判定失效 ——
    # 结果是「登录成功，下一个请求立刻被踢回登录页」，全员登不进小程序。
    # 现在两边签发时都打了 kind，判定不再依赖字段猜测；
    # 升级前签发的老 token 没有 kind，靠 role 兜底识别（小程序恒为 employee）。
    kind = info.get("kind")
    if kind == "mp" or (kind is None and info.get("role") == "employee"):
        # 小程序会话已迁到数据库 mp_sessions（30 天滑动续期、按员工吊销、部署不丢）；
        # 旧文件里的 mp token 一律作废，上线后重新授权一次即可绑定 openid 静默登录。
        return None

    pv = info.get("pv")
    if not pv:
        return None

    # 员工账号（手机号登录）不在 USERS 里，指纹要去库里比对自己那条 web_password。
    # 不这样做的话，员工登录会成功但下一个请求就被判失效 —— 表现是"刚登进去就被踢出来"。
    emp_id = info.get("employee_id")
    if emp_id:
        if db is None:      # 没有 db 的调用点（扫码轮询等）不做指纹校验
            return info
        from app.models.production import Employee

        emp = db.query(Employee).filter(Employee.id == emp_id).first()
        if not emp or not emp.web_password:
            return None
        return info if password_fingerprint(emp.web_password) == pv else None

    user = USERS.get(info.get("username", ""))
    if not user or password_fingerprint(user["password"]) != pv:
        return None
    return info


def _delete_token(token: str) -> None:
    with _token_lock:
        data = _load_tokens()
        data.pop(token, None)
        _save_tokens(data)


# ---- 小程序会话（数据库 mp_sessions）----
# 30 天滑动有效期：每次带 token 的请求都会检查，剩余不足 29 天就续到 now+30 天。
# 这样天天用的员工相当于永不过期（每天最多回写一次），连续 30 天没打开才失效；
# 而「退出登录」或员工离职会立刻删掉会话，不会等自然过期。
MP_SESSION_DAYS = 30
MP_SESSION_RENEW_BELOW_DAYS = 29


def _mp_employee_active(emp) -> bool:
    """员工是否仍在职。历史空状态等同于在职（与前端「(status||'在职')==='在职'」同口径）。"""
    return bool(emp) and (emp.status or "在职") == "在职"


def _issue_mp_session(
    db: Session,
    *,
    phone: str,
    name: str,
    employee_id: str = "",
    is_test: bool = False,
    openid: str = "",
) -> str:
    """签发一条小程序会话并返回 token（同时顺手清理已过期的会话行）。"""
    from app.models.production import MpSession

    now = datetime.now()
    token = secrets.token_hex(24)
    db.query(MpSession).filter(MpSession.expires_at < now).delete(synchronize_session=False)
    db.add(
        MpSession(
            token=token,
            employee_id=employee_id or "",
            phone=phone or "",
            name=name or phone or "",
            openid=openid or "",
            is_test=bool(is_test),
            created_at=now,
            last_used_at=now,
            expires_at=now + timedelta(days=MP_SESSION_DAYS),
        )
    )
    db.commit()
    return token


def _revoke_mp_sessions(db: Session, *, employee_id: str = "", phone: str = "") -> int:
    """吊销某员工（或某手机号）名下全部小程序会话，返回删除条数。"""
    from app.models.production import MpSession

    if employee_id:
        q = db.query(MpSession).filter(MpSession.employee_id == employee_id)
    elif phone:
        q = db.query(MpSession).filter(MpSession.phone == phone)
    else:
        return 0
    return q.delete(synchronize_session=False)


def _get_mp_session(db: Session, token: str) -> dict | None:
    """校验小程序会话并滑动续期。

    返回与旧文件 token 同构的 info 字典（phone/name/is_test/kind…），
    并且每次都会确认员工仍在职：离职/停用/已删除的员工连同其全部会话一起吊销，
    避免离职后旧 token 还能用满 30 天。
    """
    from app.models.production import Employee, MpSession

    token = (token or "").strip()
    if not token:
        return None
    row = db.query(MpSession).filter(MpSession.token == token).first()
    if not row:
        return None
    now = datetime.now()
    if row.expires_at <= now:
        db.delete(row)
        db.commit()
        return None

    emp = None
    if row.employee_id:
        emp = db.query(Employee).filter(Employee.id == row.employee_id).first()
    if emp is None and row.phone:
        emp = db.query(Employee).filter(Employee.phone == row.phone).first()
    if not _mp_employee_active(emp):
        _revoke_mp_sessions(db, employee_id=row.employee_id, phone=row.phone)
        db.commit()
        return None

    changed = False
    if row.expires_at - now < timedelta(days=MP_SESSION_RENEW_BELOW_DAYS):
        row.expires_at = now + timedelta(days=MP_SESSION_DAYS)
        changed = True
    if row.last_used_at is None or (now - row.last_used_at).total_seconds() > 300:
        row.last_used_at = now
        changed = True
    if changed:
        db.commit()

    return {
        "kind": "mp",
        "username": row.phone,
        "name": emp.name or row.name or row.phone,
        "role": "employee",
        "phone": emp.phone or row.phone,
        "employee_id": emp.id,
        "is_test": bool(row.is_test),
        "openid": row.openid or "",
        "expires": row.expires_at.isoformat(),
    }


class LoginRequest(BaseModel):
    username: str
    password: str


class LoginResponse(BaseModel):
    token: str
    name: str
    role: str
    position: str
    # 是否超级管理员。前端据此决定要不要显示「授超管」这类入口 ——
    # 注意这只是界面控制，真正的权限判定在后端每个接口上，前端不可信。
    is_super: bool = False


class UserInfo(BaseModel):
    username: str
    name: str
    role: str
    position: str


def _client_ip(request: Request) -> str:
    """取真实客户端 IP。

    生产在 nginx 后面，request.client 拿到的是反代地址，必须读
    X-Forwarded-For 的第一段；没有反代（本地直连）时回落到 socket 地址。
    """
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@router.post("/login", response_model=LoginResponse)
def login(
    req: LoginRequest, request: Request, db: Session = Depends(get_db)
):
    """账号密码登录。两套账号并存：

      * .env 的 WEB_USERS —— 后台固定账号（管理员/超管）
      * 员工表 —— 超管在「员工管理」里逐个授权，用**手机号 + 密码**登录

    失败一律报同一句话，不区分「账号不存在」和「密码错」—— 分开报等于告诉别人
    哪些账号是真的。失败计数按 IP 与账号分别累计，任一超限就锁 5 分钟。
    """
    from app.models.production import Employee

    ip = _client_ip(request)
    wait = login_throttle.blocked_for(ip, req.username)
    if wait:
        raise HTTPException(
            429,
            f"密码错误次数太多，请 {max(1, wait // 60)} 分钟后再试",
            headers={"Retry-After": str(wait)},
        )

    user = USERS.get(req.username)
    if user is not None:
        stored = user["password"]
        if is_hashed(stored):
            ok = verify_password(req.password, stored)
        else:
            # 明文只在本地开发/漏配 WEB_USERS 时出现（启动日志会警告），
            # 仍用定长比较，避免按字符提前返回泄露时序
            ok = bool(stored) and hmac.compare_digest(req.password, stored)
        payload = user
    else:
        # 员工账号：用手机号登录。web_password 为空 = 从没被授权，直接算失败 ——
        # 这样「员工存在但没授权」和「员工不存在」对外表现一致。
        emp = db.query(Employee).filter(Employee.phone == req.username).first()
        stored = (emp.web_password or "") if emp else ""
        ok = bool(stored) and verify_password(req.password, stored)
        payload = (
            {
                "name": emp.name,
                # 只用于生成密码指纹（改密码后旧 token 失效），不会出现在响应里
                "password": stored,
                # 超管才给 admin 角色；普通授权的员工仍按自己的工种看模块
                "role": "admin" if emp.is_super_admin else "employee",
                "position": emp.position,
                "is_super": bool(emp.is_super_admin),
                "employee_id": emp.id,
            }
            if emp
            else {}
        )

    if not ok:
        login_throttle.record_failure(ip, req.username)
        raise HTTPException(401, "用户名或密码错误")

    login_throttle.clear(ip, req.username)
    # 会话签发与扫码登录共用 _issue_session，两种方式拿到的 token 完全同构
    return _issue_session(req.username, payload)


def get_current_user(
    request: Request,
    authorization: str = Header(""),
    db: Session = Depends(get_db),
):
    token = authorization.replace("Bearer ", "")
    info = _get_token(token, db)
    if not info:
        raise HTTPException(401, "未登录或已过期")
    # 把操作者挂在本次请求的 Session 上，业务代码写审计日志时不必再层层传 user
    _remember_actor(db, info, request, kind="web")
    return info


def _remember_actor(db, info: dict, request: Request | None, kind: str) -> None:
    """记下当前请求的操作者，供 app/audit.py 取用。

    web 会话用账号（admin），小程序会话用工号（999991）—— 同一个姓名在
    后台和小程序里可能是两个人，user_kind 区分开才追得清。
    """
    from app import audit as audit_mod

    audit_mod.set_actor(db, {
        "user_id": info.get("employee_id") or info.get("username") or info.get("phone") or "",
        "user_name": info.get("name") or "",
        "user_kind": kind,
        "ip": _client_ip(request) if request else "",
    })


def require_admin(user: dict = Depends(get_current_user)):
    """web 端管理员门禁。

    此前 web 侧的 CRUD 路由都没挂鉴权，只有 /api/mp/* 自己校验岗位；权限配置的读写
    会直接决定别人能看到哪些模块，所以这里必须挡住非 admin。
    """
    # 以**岗位**为准，role 只作兼容。
    #
    # 系统里有两个身份字段：role（admin/operator，历史遗留）和 position（岗位）。
    # 权限系统一直按 position 走（模块可见性、审计日志门禁都是），
    # 但这里原本只认 role —— 于是新建「超级管理员」账号时，岗位写对了、
    # role 没写 admin，就会被挡在权限页外，提示"需要管理员权限"。
    from app.models.production import ADMIN_POSITIONS

    if (
        user.get("role") == "admin"
        or user.get("position") in ADMIN_POSITIONS
        or user.get("is_super")
    ):
        return user
    raise HTTPException(403, "需要管理员权限")


def require_super_admin(user: dict = Depends(get_current_user)):
    """超管门禁：操作记录（审计日志）只给「超级管理员」岗位。

    管理员工种虽然全模块可见，但**不含审计** —— 谁能改数据、谁就能掩盖痕迹，
    让管理员看完整账本等于让被审计的人自己审自己。
    """
    from app.models.production import POSITION_SUPER_ADMIN

    # OR 上 is_super：超管既能由 .env 账号的岗位授予，也能由「员工被授权为超管」
    # 得到（那种情况下员工岗位还是操作工/质检，不能改，否则丢了小程序权限）
    if user.get("position") != POSITION_SUPER_ADMIN and not user.get("is_super"):
        raise HTTPException(403, "只有超级管理员可以查看操作记录")
    return user


def _issue_session(username: str, user: dict) -> LoginResponse:
    """签发一个 24 小时的 web 会话。账号密码登录与扫码登录共用，避免两处各写一份。

    web 后台只有生产域：账号密码登录天然是生产数据域；扫码登录在 mp_qr_login_scan
    里已经拒绝了测试账号，所以这里恒写 is_test=False。
    """
    token = secrets.token_hex(24)
    _set_token(token, {
        "username": username,
        "name": user["name"],
        "role": user["role"],
        "position": user["position"],
        # 只有员工账号（手机号登录）会带这两个；配置账号靠 position 判定
        "is_super": bool(user.get("is_super")),
        "employee_id": str(user.get("employee_id") or ""),
        "is_test": False,
        # 会话类型标记。之前靠「有没有 username」区分 web 与小程序，
        # 结果小程序的 username 是手机号，被当成 web 会话拿去校验密码指纹，
        # 校验必然失败 → 登录后被立刻踢出去。现在两边显式打标记。
        "kind": "web",
        # 密码指纹：改密码后这里对不上，旧 token 自动失效（不用维护吊销表）
        # 员工账号的 payload 也带 web_password 哈希，指纹才有效 ——
        # 超管重置某员工密码后，他手上的旧 token 会立刻失效
        "pv": password_fingerprint(user.get("password") or ""),
        # 12 小时：车间公用电脑挂着登录过夜，等于整晚敞着门
        "expires": (datetime.now() + timedelta(hours=12)).isoformat(),
    })
    return LoginResponse(
        token=token,
        name=user["name"],
        role=user["role"],
        position=user["position"],
        is_super=bool(user.get("is_super"))
        or user.get("position") == "超级管理员",
    )


# ------------------------- web 扫码登录 -------------------------
# 流程：web 登录页建一个一次性挑战并显示二维码 → 小程序「快捷扫码」扫到后调
# /api/mp/qr-login/scan 标记已扫码 → 手机上弹框确认 → /confirm 签发 web 会话 →
# web 轮询 /api/auth/qr-login/{challenge} 取走 token（取走即销毁）。
#
# 二维码内容是 {"type":"web_login","challenge":"..."} 而不是裸 challenge：
# 小程序靠 type 字段把它和订单二维码分开，不会拿去查工单。
QR_LOGIN_TTL = 180  # 二维码有效期（秒），过期由 web 端换一张

QR_STATUS_PENDING = "pending"      # 等待扫码
QR_STATUS_SCANNED = "scanned"      # 已扫码，等手机上确认
QR_STATUS_CONFIRMED = "confirmed"  # 已确认，token 待 web 取走
QR_STATUS_CANCELLED = "cancelled"  # 手机上点了取消
QR_STATUS_EXPIRED = "expired"      # 超时未确认

# 挑战落共享文件，理由与 token 相同：生产是多 worker，建码和轮询可能落在不同进程，
# 用内存字典会出现「刚建的码转头就查不到」。
_QR_LOGIN_FILE = Path(os.getenv("QR_LOGIN_FILE", "/tmp/zsd_qr_login.json"))
_qr_lock = threading.Lock()


def _load_challenges() -> dict[str, dict]:
    try:
        with open(_QR_LOGIN_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_challenges(data: dict[str, dict]) -> None:
    tmp = _QR_LOGIN_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, _QR_LOGIN_FILE)


def _write_challenge(challenge: str, record: dict) -> None:
    with _qr_lock:
        # 过期超过一个 TTL 的直接丢掉：留着没用，还会让文件无限增长。
        # 刚过期的要保留，否则 web 端轮询只能看到「码不存在」而不是「已过期」。
        cutoff = (datetime.now() - timedelta(seconds=QR_LOGIN_TTL)).isoformat()
        data = {k: v for k, v in _load_challenges().items() if v.get("expires", "") > cutoff}
        data[challenge] = record
        _save_challenges(data)


def _delete_challenge(challenge: str) -> None:
    with _qr_lock:
        data = _load_challenges()
        data.pop(challenge, None)
        _save_challenges(data)


def _read_challenge(challenge: str) -> dict | None:
    """取一条挑战；已过有效期但还停在待扫码/待确认的，就地判成 expired。"""
    record = _load_challenges().get(challenge)
    if not record:
        return None
    if (
        record.get("expires", "") < datetime.now().isoformat()
        and record.get("status") in (QR_STATUS_PENDING, QR_STATUS_SCANNED)
    ):
        record["status"] = QR_STATUS_EXPIRED
    return record


def account_for_position(position: str) -> tuple[str, dict] | None:
    """工种 → web 登录账号（USERS 里每个账号绑定一个工种）。

    扫码登录不造新身份，只是换一种方式登入已有账号：谁扫的码就按他的工种找到
    对应账号，web 端拿到的模块可见性与账号密码登录完全一致。
    没有对应账号的工种返回 None，由调用方拒绝。
    """
    for username, user in USERS.items():
        if user["position"] == position:
            return username, user
    return None


class QrLoginCreateResponse(BaseModel):
    challenge: str
    qr_image: str
    expires_in: int


class QrLoginStatusResponse(BaseModel):
    status: str
    # 仅 confirmed 时有值；web 取走一次后这条挑战即销毁
    token: str = ""
    name: str = ""
    role: str = ""
    position: str = ""


@router.post("/qr-login", response_model=QrLoginCreateResponse)
def create_qr_login():
    """签发一张扫码登录二维码。无需登录 —— 这时用户还没登进来。"""
    challenge = secrets.token_hex(16)
    payload = json.dumps({"type": "web_login", "challenge": challenge}, separators=(",", ":"))
    _write_challenge(challenge, {
        "status": QR_STATUS_PENDING,
        "expires": (datetime.now() + timedelta(seconds=QR_LOGIN_TTL)).isoformat(),
        "phone": "",
        "employee_name": "",
        "username": "",
        "name": "",
        "role": "",
        "position": "",
        "token": "",
    })
    return QrLoginCreateResponse(
        challenge=challenge,
        qr_image=render_qr_data_uri(payload),
        expires_in=QR_LOGIN_TTL,
    )


@router.get("/qr-login/{challenge}", response_model=QrLoginStatusResponse)
def poll_qr_login(challenge: str):
    """web 端轮询扫码进度。

    challenge 本身就是凭证（128 位随机），只有拿到它的人能取到 token；
    取到后立刻销毁这条挑战，同一个码不能反复换会话。
    """
    record = _read_challenge(challenge)
    if not record:
        return QrLoginStatusResponse(status=QR_STATUS_EXPIRED)

    if record["status"] == QR_STATUS_CONFIRMED:
        response = QrLoginStatusResponse(
            status=QR_STATUS_CONFIRMED,
            token=record["token"],
            name=record["name"],
            role=record["role"],
            position=record["position"],
        )
        _delete_challenge(challenge)
        return response

    return QrLoginStatusResponse(status=record["status"])


def scan_qr_login(
    challenge: str,
    phone: str,
    employee_name: str,
    position: str,
    db: Session | None = None,
) -> dict:
    """小程序扫码：标记为「已扫码待确认」。

    身份规则（按优先级）：
      1. **本人有后台权限**（员工表里设过 web_password）→ 按本人身份登录。
         这是后加的能力：以前后台只有 admin/operator 两个账号，扫码只能
         「按工种借用」一个现成账号，于是被授权超管的操作工扫码进来还是「操作员」，
         看不到操作记录；而质检/编程干脆被拒（没有对应工种账号）。
      2. 本人没有后台权限 → 维持原逻辑，按工种借用 WEB_USERS 里的账号（向后兼容）。

    只由 routers/mp.py 的鉴权接口调用，扫码人身份取自小程序自己的 token。
    """
    record = _read_challenge(challenge)
    if not record or record["status"] == QR_STATUS_EXPIRED:
        raise HTTPException(400, "二维码已过期，请在网页上刷新后重新扫描")
    if record["status"] == QR_STATUS_CANCELLED:
        raise HTTPException(400, "这次登录已取消，请在网页上刷新二维码")
    if record["status"] != QR_STATUS_PENDING:
        raise HTTPException(409, "该二维码已被扫描")

    # 先看本人有没有被授权过后台
    emp = None
    if db is not None:
        from app.models.production import Employee

        emp = db.query(Employee).filter(Employee.phone == phone).first()

    if emp is not None and emp.web_password:
        record.update({
            "status": QR_STATUS_SCANNED,
            "phone": phone,
            "employee_name": employee_name,
            "username": phone,
            "name": emp.name,
            "role": "admin" if emp.is_super_admin else "employee",
            "position": emp.position,
            "employee_id": emp.id,
            "is_super": bool(emp.is_super_admin),
        })
        _write_challenge(challenge, record)
        return {
            "account_name": emp.name,
            "username": phone,
            "position": emp.position,
            "employee_name": employee_name,
        }

    # 本人没有后台权限：退回「按工种借账号」，保持改造前的行为
    matched = account_for_position(position)
    if not matched:
        raise HTTPException(403, f"工种「{position}」还没有对应的网页登录账号，不能扫码登录")
    username, user = matched

    record.update({
        "status": QR_STATUS_SCANNED,
        "phone": phone,
        "employee_name": employee_name,
        "username": username,
        "name": user["name"],
        "role": user["role"],
        "position": user["position"],
    })
    _write_challenge(challenge, record)
    return {
        "account_name": user["name"],
        "username": username,
        "position": user["position"],
        "employee_name": employee_name,
    }


def confirm_qr_login(challenge: str, phone: str, db: Session | None = None) -> str:
    """手机上确认登录，签发 web 会话，返回登录账号的显示名。

    扫的是本人身份就按本人签发；扫的是借用来的工种账号就按那个账号签发。
    两者只差 payload，会话结构完全一致。
    """
    record = _read_challenge(challenge)
    if not record or record["status"] == QR_STATUS_EXPIRED:
        raise HTTPException(400, "二维码已过期，请在网页上刷新后重新扫描")
    if record["status"] == QR_STATUS_CANCELLED:
        raise HTTPException(400, "这次登录已取消，请在网页上刷新二维码")
    if record["status"] != QR_STATUS_SCANNED:
        raise HTTPException(409, "该二维码还没被扫描，或已经确认过了")
    # 只认扫码本人：否则谁拿到 challenge 都能替别人确认登录
    if record["phone"] != phone:
        raise HTTPException(403, "只有扫码本人可以确认这次登录")

    employee_id = record.get("employee_id")
    if employee_id and db is not None:
        from app.models.production import Employee

        emp = db.query(Employee).filter(Employee.id == employee_id).first()
        # 扫码到确认之间可能被收权了 —— 这时不能只信 challenge 里那份快照
        if not emp or not emp.web_password:
            raise HTTPException(400, "你的后台权限已被收回，请重新扫码")
        session = _issue_session(phone, {
            "name": emp.name,
            "password": emp.web_password,
            "role": "admin" if emp.is_super_admin else "employee",
            "position": emp.position,
            "is_super": bool(emp.is_super_admin),
            "employee_id": emp.id,
        })
    else:
        session = _issue_session(record["username"], USERS[record["username"]])
    record.update({"status": QR_STATUS_CONFIRMED, "token": session.token})
    _write_challenge(challenge, record)
    return session.name


def cancel_qr_login(challenge: str, phone: str) -> None:
    """手机上取消登录，让 web 端立刻停止等待，而不是干等到二维码过期。"""
    record = _read_challenge(challenge)
    if not record or record["status"] not in (QR_STATUS_PENDING, QR_STATUS_SCANNED):
        return
    if record["phone"] and record["phone"] != phone:
        raise HTTPException(403, "只有扫码本人可以取消这次登录")
    record["status"] = QR_STATUS_CANCELLED
    _write_challenge(challenge, record)

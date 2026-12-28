"""百度网盘开放平台客户端（官方 OAuth 目录授权 + 文件读取）。

只封装本期要用的能力：OAuth 授权/刷新、列目录、创建文件夹、下载文件。
所有请求显式带 `User-Agent: pan.baidu.com`（不带会被防盗链拦成 errno 31326）。

接口变体说明：
  百度网盘「目录授权」新旧应用有两套换票地址 —— 新的是
  `pan.baidu.com/union/oauth/authorize`（带 show_dir=1）+ `pan.baidu.com/xpan/oauth/get`，
  老应用是 `openapi.baidu.com/oauth/2.0/authorize` + `/oauth/2.0/token`。
  这里优先走新的目录授权地址；换票/刷新若新接口失败再回落到老接口，兼容已有应用。

日志与异常里绝不拼 access_token / refresh_token / client_secret。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from app.config import settings

USER_AGENT = "pan.baidu.com"
AUTHORIZE_URL = "https://pan.baidu.com/union/oauth/authorize"
XPAN_OAUTH_URL = "https://pan.baidu.com/xpan/oauth/get"
OPENAPI_AUTHORIZE_URL = "https://openapi.baidu.com/oauth/2.0/authorize"
OPENAPI_TOKEN_URL = "https://openapi.baidu.com/oauth/2.0/token"
XPAN_FILE_URL = "https://pan.baidu.com/rest/2.0/xpan/file"
XPAN_MULTIMEDIA_URL = "https://pan.baidu.com/rest/2.0/xpan/multimedia"

# token 失效类错误：清 token 并重新授权 / 先刷新一次再重试
TOKEN_INVALID_ERRNOS = {-6, 110, 111, 31045}
STATE_TTL_SECONDS = 600


class PanError(RuntimeError):
    """百度网盘接口错误。message 面向用户，不含任何凭据。"""

    def __init__(self, message: str, *, errno: int | None = None,
                 token_invalid: bool = False):
        super().__init__(message)
        self.errno = errno
        self.token_invalid = token_invalid


def configured() -> bool:
    return bool(settings.baidu_pan_app_key and settings.baidu_pan_secret_key)


def _require_configured() -> None:
    if not configured():
        raise PanError("未配置百度网盘应用（服务器 .env 需填写 BAIDU_PAN_APP_KEY / BAIDU_PAN_SECRET_KEY）")


# ---------------------------------------------------------------- OAuth state
def _state_secret() -> bytes:
    return (f"{settings.qr_secret or 'factory_qr_secret'}:baidu-pan").encode()


def make_state(actor: str) -> str:
    """带时间戳与 HMAC 的 OAuth state，防 CSRF 且无状态（不落库）。"""
    ts = int(time.time())
    who = (actor or "").replace(":", "").strip()[:40]
    raw = f"{ts}:{who}"
    sig = hmac.new(_state_secret(), raw.encode(), hashlib.sha256).hexdigest()[:24]
    payload = f"{raw}:{sig}".encode()
    return base64.urlsafe_b64encode(payload).decode()


def verify_state(state: str) -> str:
    """校验 state，返回发起授权的操作人；失败抛 PanError。"""
    try:
        decoded = base64.urlsafe_b64decode((state or "").encode()).decode()
        ts_s, actor, sig = decoded.split(":", 2)
        ts = int(ts_s)
    except Exception as exc:  # noqa: BLE001
        raise PanError("授权回调参数无效，请重新发起授权") from exc
    raw = f"{ts}:{actor}"
    expect = hmac.new(_state_secret(), raw.encode(), hashlib.sha256).hexdigest()[:24]
    if not hmac.compare_digest(sig, expect):
        raise PanError("授权回调签名无效，请重新发起授权")
    if abs(time.time() - ts) > STATE_TTL_SECONDS:
        raise PanError("授权已超时，请重新发起授权")
    return actor


def build_authorize_url(actor: str) -> str:
    _require_configured()
    params = {
        "response_type": "code",
        "client_id": settings.baidu_pan_app_key,
        # 目录授权：show_dir=1 让用户在授权页勾选允许访问的网盘目录
        "scope": "basic,netdisk",
        "show_dir": "1",
        "redirect_uri": settings.baidu_pan_redirect_uri,
        "state": make_state(actor),
    }
    return f"{AUTHORIZE_URL}?{urllib.parse.urlencode(params)}"


# ---------------------------------------------------------------- HTTP 基础
def _http_json(url: str, *, params: dict | None = None, form: dict | None = None,
               timeout: float = 30) -> dict:
    full = url
    if params:
        qs = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        full = f"{url}?{qs}" if "?" not in url else f"{url}&{qs}"
    data = None
    headers = {"User-Agent": USER_AGENT}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(full, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        try:
            obj = json.loads(body)
        except Exception:  # noqa: BLE001
            obj = {}
        errno = obj.get("errno")
        if errno is None:
            try:
                errno = int(obj.get("error_code")) if obj.get("error_code") else None
            except (TypeError, ValueError):
                errno = None
        msg = obj.get("errmsg") or obj.get("error_msg") or obj.get("error_description") or obj.get("error") or ""
        invalid = exc.code == 401 or errno in TOKEN_INVALID_ERRNOS
        raise PanError(
            f"百度网盘接口错误（HTTP {exc.code}{f'，errno={errno}' if errno is not None else ''}）"
            + (f"：{msg}" if msg else ""),
            errno=errno, token_invalid=invalid,
        ) from exc
    except urllib.error.URLError as exc:
        raise PanError(f"请求百度网盘失败：{exc.reason}") from exc
    try:
        obj = json.loads(body)
    except ValueError as exc:
        raise PanError("百度网盘返回内容无法解析") from exc
    if not isinstance(obj, dict):
        raise PanError("百度网盘返回内容格式异常")
    return obj


def _check_errno(obj: dict, action: str) -> dict:
    errno = obj.get("errno")
    if errno not in (None, 0, "0"):
        try:
            errno_i = int(errno)
        except (TypeError, ValueError):
            errno_i = None
        msg = obj.get("errmsg") or obj.get("error_msg") or ""
        raise PanError(
            f"{action}失败（errno={errno}{f'：{msg}' if msg else ''}）",
            errno=errno_i, token_invalid=errno_i in TOKEN_INVALID_ERRNOS,
        )
    return obj


def _normalize_paths(raw) -> list[str]:
    """authorized_paths 可能是数组 / JSON 字符串 / 逗号分隔；统一成 ['/xxx', ...]。"""
    if raw is None or raw == "":
        return []
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("["):
            try:
                raw = json.loads(s)
            except ValueError:
                raw = [s]
        else:
            raw = [p.strip() for p in s.split(",") if p.strip()]
    if isinstance(raw, dict):
        raw = [raw]
    out: list[str] = []
    if isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                item = item.get("path") or item.get("authorized_path") or ""
            p = str(item or "").strip().replace("\\", "/")
            if not p:
                continue
            if not p.startswith("/"):
                p = "/" + p
            p = p.rstrip("/") or "/"
            if p not in out:
                out.append(p)
    return out


def _normalize_token(obj: dict) -> dict:
    if obj.get("error") or obj.get("error_code"):
        msg = obj.get("error_description") or obj.get("error_msg") or obj.get("error")
        raise PanError(f"百度授权失败：{msg}")
    token = obj.get("access_token")
    if not token:
        msg = obj.get("error_description") or obj.get("error_msg") or obj.get("error") or "未返回 access_token"
        raise PanError(f"百度授权失败：{msg}")
    try:
        expires_in = int(obj.get("expires_in") or 30 * 86400)
    except (TypeError, ValueError):
        expires_in = 30 * 86400
    return {
        "access_token": str(token),
        "refresh_token": str(obj.get("refresh_token") or ""),
        "expires_in": expires_in,
        "scope": str(obj.get("scope") or ""),
        "authorized_paths": _normalize_paths(obj.get("authorized_paths")),
    }


def exchange_code(code: str) -> dict:
    """授权码换 token（先新目录授权接口，失败回落老 openapi 接口）。"""
    _require_configured()
    errors: list[str] = []
    # 1) 目录授权（新接口）
    try:
        obj = _http_json(XPAN_OAUTH_URL, params={
            "method": "token",
            "client_id": settings.baidu_pan_app_key,
            "client_secret": settings.baidu_pan_secret_key,
            "code": code,
            "redirect_uri": settings.baidu_pan_redirect_uri,
        })
        return _normalize_token(obj)
    except PanError as exc:
        errors.append(str(exc))
    # 2) 老授权码模式
    try:
        obj = _http_json(OPENAPI_TOKEN_URL, params={
            "grant_type": "authorization_code",
            "code": code,
            "client_id": settings.baidu_pan_app_key,
            "client_secret": settings.baidu_pan_secret_key,
            "redirect_uri": settings.baidu_pan_redirect_uri,
        })
        return _normalize_token(obj)
    except PanError as exc:
        errors.append(str(exc))
    raise PanError(errors[-1] if errors else "百度授权失败")


def refresh_access_token(refresh_token: str) -> dict:
    """用 refresh_token 换新 access_token + 新 refresh_token（旧的立刻失效）。"""
    _require_configured()
    if not refresh_token:
        raise PanError("缺少 refresh_token，请重新授权百度网盘")
    errors: list[str] = []
    try:
        obj = _http_json(XPAN_OAUTH_URL, params={
            "method": "refresh_token",
            "client_id": settings.baidu_pan_app_key,
            "client_secret": settings.baidu_pan_secret_key,
            "refresh_token": refresh_token,
        })
        return _normalize_token(obj)
    except PanError as exc:
        errors.append(str(exc))
    try:
        obj = _http_json(OPENAPI_TOKEN_URL, params={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": settings.baidu_pan_app_key,
            "client_secret": settings.baidu_pan_secret_key,
        })
        return _normalize_token(obj)
    except PanError as exc:
        errors.append(str(exc))
    raise PanError(errors[-1] if errors else "刷新百度网盘授权失败")


# ---------------------------------------------------------------- 文件 API
def _xpan_file(token: str, method: str, *, params: dict | None = None,
               form: dict | None = None) -> dict:
    base = {"method": method, "access_token": token}
    if form is not None:
        body = {**base, **form}
        obj = _http_json(XPAN_FILE_URL, params=params, form=body)
    else:
        obj = _http_json(XPAN_FILE_URL, params={**base, **(params or {})})
    return _check_errno(obj, f"百度网盘 {method} ")


def list_dir(token: str, path: str) -> list[dict]:
    """列目录（自动翻页，limit=1000）。目录不存在按空列表处理。"""
    out: list[dict] = []
    start = 0
    while True:
        try:
            obj = _xpan_file(token, "list", params={
                "dir": path, "start": start, "limit": 1000, "web": 1,
            })
        except PanError as exc:
            # -9 = 文件/目录不存在：合同还没建目录时按空目录
            if exc.errno == -9:
                return out
            raise
        batch = obj.get("list") or []
        if not isinstance(batch, list):
            break
        out.extend(x for x in batch if isinstance(x, dict))
        if len(batch) < 1000:
            break
        start += len(batch)
    return out


def create_folder(token: str, path: str) -> bool:
    """创建目录（已存在视作成功）。返回 True 表示新建，False 表示原本已存在。"""
    try:
        _xpan_file(token, "create", form={
            "path": path, "isdir": 1, "rtype": 0, "size": 0,
        })
        return True
    except PanError as exc:
        # -8 = 同名文件/目录已存在
        if exc.errno == -8:
            return False
        raise


def get_dlink(token: str, fs_id: int, path: str = "") -> str:
    """拿下载直链：优先 multimedia/filemetas，失败再试 file/download。"""
    try:
        q = urllib.parse.urlencode({
            "method": "filemetas",
            "access_token": token,
            "fsids": json.dumps([int(fs_id)]),
            "dlink": 1,
        })
        obj = _http_json(f"{XPAN_MULTIMEDIA_URL}?{q}")
        _check_errno(obj, "获取下载链接")
        items = obj.get("list") or []
        if items and isinstance(items[0], dict) and items[0].get("dlink"):
            return str(items[0]["dlink"])
    except PanError as exc:
        if exc.token_invalid:
            raise
    if not path:
        raise PanError("获取下载链接失败：未返回 dlink")
    obj = _xpan_file(token, "download", params={
        "path": path, "check_blue": 1, "esl": 0,
    })
    dlink = obj.get("dlink") or ""
    if not dlink:
        raise PanError("获取下载链接失败：未返回 dlink")
    return str(dlink)


def download_file(token: str, dlink: str, dest: Path, max_bytes: int) -> int:
    """按直链下载到 dest，超过 max_bytes 中止并抛 PanError。返回写入字节数。"""
    url = dlink
    if "access_token=" not in url:
        url += ("&" if "?" in url else "?") + "access_token=" + urllib.parse.quote(token)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    total = 0
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            with open(dest, "wb") as dst:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        raise PanError(f"文件超过 {max_bytes // (1024 * 1024)}MB 上限，已跳过")
                    dst.write(chunk)
    except PanError:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    except urllib.error.HTTPError as exc:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise PanError(f"下载文件失败（HTTP {exc.code}）") from exc
    except urllib.error.URLError as exc:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise PanError(f"下载文件失败：{exc.reason}") from exc
    if total == 0:
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise PanError("下载到的文件为空")
    return total

"""合同资料压缩包的落盘、解包与 OSS 长期档案。

为什么独立成模块：
  * 200MB 的压缩包是普通发票图片的 100 倍，解包又涉及路径穿越（zip slip）、
    中文文件名编码、压缩包炸弹，这些校验只能在后端做一次，不能交给两个入口各写一遍。
  * OSS 配置缺失是**正常降级**，不是故障：本地上传、匹配、打印都要照常可用。
    所以这里所有云端操作都返回 (ok, message)，由调用方放进「部分成功」结果里，
    不因为云端没配就把用户已经传完的文件判成失败。
"""

from __future__ import annotations

import io
import logging
import shutil
import uuid
import zipfile
from pathlib import Path

from fastapi import HTTPException

from app.config import settings

log = logging.getLogger(__name__)

DRAWING_DIR = "drawings"
INBOX_DIR = "_inbox"

# 前端提示文案与这里必须一致。200MB 是用户在需求里给的「最坏情况」。
MAX_ARCHIVE_BYTES = 200 * 1024 * 1024
# 解包后的总量上限：压缩比正常的图纸包远低于此，真撞上说明是压缩包炸弹。
MAX_UNPACK_BYTES = 800 * 1024 * 1024
MAX_UNPACK_FILES = 800

PDF_EXTS = {".pdf"}
THREE_D_EXTS = {
    ".step", ".stp", ".igs", ".iges", ".sldprt", ".sldasm", ".prt", ".asm",
    ".stl", ".obj", ".dxf", ".dwg", ".x_t", ".x_b", ".catpart", ".jt",
    ".par", ".psm", ".ipt", ".iam", ".3mf",
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
ALLOWED_EXTS = PDF_EXTS | THREE_D_EXTS | IMAGE_EXTS

_ARCHIVE_EXTS = {".zip"}


def _root() -> Path:
    base = Path(settings.upload_dir).expanduser()
    if not base.is_absolute():
        base = Path(__file__).resolve().parent.parent / base
    return base


def ensure_root() -> Path:
    root = _root() / DRAWING_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


def resolve_rel(rel: str) -> Path:
    """把库里存的相对路径还原成绝对路径，并挡住 `../` 穿越。"""
    root = ensure_root()
    path = (root / rel).resolve()
    if not path.is_relative_to(root.resolve()):
        raise HTTPException(400, "非法的文件路径")
    return path


def archive_ext_ok(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in _ARCHIVE_EXTS


def kind_of(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in PDF_EXTS:
        return "pdf"
    if ext in THREE_D_EXTS:
        return "3d"
    return "other"


def safe_name(name: str, max_len: int = 160) -> str:
    """落盘用的安全文件名：保留中文，去掉路径分隔符和控制字符。"""
    base = Path((name or "file").replace("\\", "/")).name
    cleaned = "".join(
        ch for ch in base
        if ch.isalnum() or ch in "._-（）() "
    ).strip(" .")
    return (cleaned or "file")[:max_len]


def inbox_dir(upload_id: str) -> Path:
    d = ensure_root() / INBOX_DIR / upload_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def discard_inbox(upload_id: str) -> None:
    """清理预览临时目录。upload_id 只允许 uuid 格式，避免被拿来删任意目录。"""
    try:
        uuid.UUID(upload_id)
    except (ValueError, TypeError, AttributeError):
        return
    d = ensure_root() / INBOX_DIR / upload_id
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)


def _decode_zip_name(info: zipfile.ZipInfo) -> str:
    """Windows 生成的 zip 常不带 UTF-8 标志，zipfile 会按 cp437 读成乱码。"""
    name = info.filename
    if info.flag_bits & 0x800:
        return name
    try:
        return name.encode("cp437").decode("gbk")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name


def unpack_archive(archive: Path, dest: Path) -> list[dict]:
    """解包到临时目录，返回可读文件清单。

    清单里的 rel_name 保留包内相对路径 —— 供应商常把型号写在目录名上，
    丢掉目录信息会让匹配准确率明显下降。
    """
    files: list[dict] = []
    total = 0
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                name = _decode_zip_name(info).replace("\\", "/").lstrip("/")
                parts = [p for p in name.split("/") if p not in ("", ".", "..")]
                if not parts:
                    continue
                low = [p.lower() for p in parts]
                if any(p == "__macosx" for p in low):
                    continue
                basename = parts[-1]
                if basename.startswith(".") or basename.lower() in {"thumbs.db", "desktop.ini"}:
                    continue
                ext = Path(basename).suffix.lower()
                if ext not in ALLOWED_EXTS:
                    continue
                target = dest.joinpath(*parts).resolve()
                if not target.is_relative_to(dest.resolve()):
                    continue  # zip slip：包里有 ../../ 直接丢掉
                if len(files) >= MAX_UNPACK_FILES or total + info.file_size > MAX_UNPACK_BYTES:
                    raise HTTPException(413, "压缩包解开后文件太多或太大，请分批上传")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)
                real_size = target.stat().st_size
                total += real_size
                files.append({
                    "rel_name": "/".join(parts),
                    "original_name": basename,
                    "ext": ext,
                    "kind": kind_of(basename),
                    "size": real_size,
                    "path": str(target),
                })
    except zipfile.BadZipFile as exc:
        raise HTTPException(400, f"压缩包已损坏或不是有效的 zip：{exc}") from exc
    if not files:
        raise HTTPException(400, "压缩包里没有找到可识别的图纸文件（支持 PDF、常见 3D 格式与图片）")
    return files


# ---- OSS（oss2 SDK，独立 RAM 子账号，只授权 drawings/*） ----

_client = None
_client_checked = False


def oss_enabled() -> bool:
    return all([
        settings.drawing_oss_endpoint,
        settings.drawing_oss_bucket,
        settings.drawing_oss_ak,
        settings.drawing_oss_sk,
    ])


def _oss_client():
    global _client, _client_checked
    if _client_checked:
        return _client
    _client_checked = True
    if not oss_enabled():
        log.info("OSS 未配置，合同资料只保留本地副本")
        return None
    try:
        import oss2
    except ImportError:
        log.warning("oss2 未安装，合同资料只保留本地副本（pip install oss2）")
        return None
    try:
        auth = oss2.Auth(settings.drawing_oss_ak, settings.drawing_oss_sk)
        _client = oss2.Bucket(auth, settings.drawing_oss_endpoint, settings.drawing_oss_bucket)
    except Exception:
        log.exception("OSS 客户端初始化失败，合同资料只保留本地副本")
        _client = None
    return _client


def oss_key(contract_id: str, order_id: str, filename: str, archive: bool = False) -> str:
    prefix = (settings.drawing_oss_prefix or "drawings").strip("/")
    parts = [prefix, contract_id]
    if archive:
        parts.append("_archives")
    elif order_id:
        parts.append(order_id)
    parts.append(filename)
    return "/".join(parts)


def put_object(local: Path, key: str) -> tuple[bool, str]:
    client = _oss_client()
    if client is None:
        return False, "云端未配置"
    try:
        with open(local, "rb") as f:
            client.put_object(key, f)
        return True, ""
    except Exception as exc:
        log.warning("OSS 上传失败 %s: %s", key, exc)
        return False, str(exc)[:200]


def get_object(key: str, dest: Path) -> tuple[bool, str]:
    """结案后本地已清时按 key 拉回临时文件，用于生成带二维码的 PDF。"""
    client = _oss_client()
    if client is None:
        return False, "云端未配置"
    try:
        obj = client.get_object(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with obj, open(dest, "wb") as f:
            shutil.copyfileobj(obj, f, 1024 * 1024)
        return True, ""
    except Exception as exc:
        log.warning("OSS 下载失败 %s: %s", key, exc)
        return False, str(exc)[:200]


def purge_local(contract_id: str) -> int:
    """合同结案时清本地热缓存；OSS 档案不动。返回删掉的文件数。"""
    root = ensure_root() / contract_id
    if not root.exists():
        return 0
    count = sum(1 for p in root.rglob("*") if p.is_file())
    shutil.rmtree(root, ignore_errors=True)
    return count

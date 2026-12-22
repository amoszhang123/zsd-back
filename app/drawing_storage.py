"""合同资料压缩包的落盘、解包与 OSS 长期档案。

为什么独立成模块：
  * 200MB 的压缩包是普通发票图片的 100 倍，解包又涉及路径穿越（zip slip）、
    中文文件名编码、压缩包炸弹，这些校验只能在后端做一次，不能交给两个入口各写一遍。
  * OSS 配置缺失是**正常降级**，不是故障：本地上传、匹配、打印都要照常可用。
    所以这里所有云端操作都返回 (ok, message)，由调用方放进「部分成功」结果里，
    不因为云端没配就把用户已经传完的文件判成失败。
"""

from __future__ import annotations

import logging
import shutil
import threading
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

_ARCHIVE_EXTS = {".zip", ".7z"}
# inbox 里落盘统一叫 archive.<ext>：后台任务只认扩展名，不依赖用户传的中文名，
# 也不会把用户文件名带进 OSS key 或本地路径。
ARCHIVE_STEM = "archive"
# 压缩包文件头。供应商常把 .zip 直接改名成 .7z（或反过来）发过来，
# 只按后缀挑解压器就会误报「不是有效的 7z」，所以一切以内容为准。
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")  # 普通/空包/分卷
_7Z_MAGIC = b"7z\xbc\xaf\x27\x1c"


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


def archive_ext(filename: str) -> str:
    """压缩包后缀（小写、含点）；不支持的返回空串。"""
    ext = Path(filename or "").suffix.lower()
    return ext if ext in _ARCHIVE_EXTS else ""


def archive_ext_ok(filename: str) -> bool:
    return bool(archive_ext(filename))


def archive_name(filename: str) -> str:
    """落盘文件名，如 archive.zip / archive.7z。"""
    return f"{ARCHIVE_STEM}{archive_ext(filename) or '.zip'}"


def find_archive(box: Path) -> Path | None:
    """在 inbox 里找已落盘的原包（后台任务与 status 轮询共用）。"""
    for ext in (".zip", ".7z"):
        p = box / f"{ARCHIVE_STEM}{ext}"
        if p.exists():
            return p
    return None


def sniff_archive(archive: Path) -> str:
    """按文件头判定真实格式，返回 '.zip' / '.7z'；认不出返回空串。"""
    try:
        with open(archive, "rb") as f:
            head = f.read(8)
    except OSError:
        return ""
    if head.startswith(_7Z_MAGIC):
        return ".7z"
    if head[:4] in _ZIP_MAGICS:
        return ".zip"
    return ""


def normalize_archive(archive: Path) -> Path:
    """落盘后按真实格式校正后缀，返回（可能改名后的）路径。

    顺手把「后缀与内容不符」这个坑在上传时就堵住：inbox 里的文件名和 OSS
    原包 key 后缀都与内容一致，后台任务/以后从云端取回都不会再选错解压器。
    """
    real = sniff_archive(archive)
    if not real:
        raise HTTPException(
            400,
            "文件内容不是有效的 zip / 7z 压缩包（后缀可能被改过或文件已损坏），"
            "请用 7-Zip 打开确认后另存为 .zip 或 .7z 再上传",
        )
    if archive.suffix.lower() == real:
        return archive
    target = archive.with_name(f"{ARCHIVE_STEM}{real}")
    target.unlink(missing_ok=True)
    archive.rename(target)
    log.info("压缩包后缀与内容不符，已按真实格式改名：%s → %s",
             archive.name, target.name)
    return target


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


def _safe_parts(name: str, strict: bool) -> list[str] | None:
    """包内路径 → 安全的相对路径段；该跳过的条目返回 None。

    zip 由我们自己按 parts 写盘，所以只要滤掉 '..' 段就不会穿越；
    7z 的 extract(targets=...) 按**包内原名**写盘，故 strict 模式直接拒绝
    绝对路径、盘符和任何含 '..' 的条目，不做"洗白"后继续用。
    """
    original = (name or "").replace("\\", "/")
    raw = original.lstrip("/")
    segs = raw.split("/")
    if strict and (raw != original or ".." in segs):
        return None
    parts = [p for p in segs if p not in ("", ".", "..")]
    if not parts:
        return None
    if strict and ":" in parts[0]:
        return None
    low = [p.lower() for p in parts]
    if any(p == "__macosx" for p in low):
        return None
    basename = parts[-1]
    if basename.startswith(".") or basename.lower() in {"thumbs.db", "desktop.ini"}:
        return None
    if Path(basename).suffix.lower() not in ALLOWED_EXTS:
        return None
    return parts


def _checked(entries, strict: bool) -> list[tuple[str, int, object]]:
    """统一预检：白名单、隐藏文件、路径穿越、文件数与解包总量上限。

    entries 是 (包内名, 解压后大小, extra) 三元组；extra 给各自的解压分支用
    （zip 是 ZipInfo，7z 是包内原名），返回 (安全相对路径, 大小, extra)。
    """
    kept: list[tuple[str, int, object]] = []
    total = 0
    for name, size, extra in entries:
        parts = _safe_parts(name, strict)
        if parts is None:
            continue
        size = int(size or 0)
        if len(kept) >= MAX_UNPACK_FILES or total + size > MAX_UNPACK_BYTES:
            raise HTTPException(413, "压缩包解开后文件太多或太大，请分批上传")
        kept.append(("/".join(parts), size, extra))
        total += size
    return kept


def _zip_entries(zf: zipfile.ZipFile):
    for info in zf.infolist():
        if info.is_dir():
            continue
        yield _decode_zip_name(info), info.file_size, info


def _7z_entries(z):
    for info in z.list():
        if info.is_directory or info.is_symlink:
            continue
        yield info.filename, info.uncompressed, info.filename


def _extract_7z(archive: Path, dest: Path) -> None:
    """7z 走 py7zr，一次顺序解压（7z 常为 solid 压缩，逐文件读会退化成 O(n²)）。"""
    try:
        import py7zr
    except ImportError as exc:
        raise HTTPException(
            500, "服务端未安装 7z 解压组件（py7zr），请让运维执行 ./deploy.sh 重建镜像"
        ) from exc
    try:
        with py7zr.SevenZipFile(archive, "r", max_extract_size=MAX_UNPACK_BYTES) as z:
            kept = _checked(_7z_entries(z), strict=True)
            targets = [extra for _, _, extra in kept]
            if targets:
                z.extract(path=dest, targets=targets)
    except py7zr.PasswordRequired as exc:
        raise HTTPException(400, "7z 压缩包已加密，请上传未加密的压缩包") from exc
    except py7zr.Bad7zFile as exc:
        raise HTTPException(400, f"压缩包已损坏或不是有效的 7z：{exc}") from exc
    except py7zr.DecompressionBombError as exc:
        raise HTTPException(413, "压缩包解开后文件太多或太大，请分批上传") from exc
    except py7zr.UnsupportedCompressionMethodError as exc:
        raise HTTPException(400, f"7z 用了不支持的压缩算法，请用 7-Zip 另存为 LZMA2 后重试：{exc}") from exc
    except py7zr.DecompressionError as exc:
        raise HTTPException(400, f"7z 解压失败，文件可能已损坏：{exc}") from exc


def _collect_files(dest: Path) -> list[dict]:
    """扫描解包目录组装清单，两个格式共用同一套过滤口径。"""
    files: list[dict] = []
    for target in sorted(dest.rglob("*")):
        if not target.is_file():
            continue
        parts = list(target.relative_to(dest).parts)
        if not _safe_parts("/".join(parts), strict=True):
            continue
        basename = parts[-1]
        files.append({
            "rel_name": "/".join(parts),
            "original_name": basename,
            "ext": Path(basename).suffix.lower(),
            "kind": kind_of(basename),
            "size": target.stat().st_size,
            "path": str(target),
        })
    return files


def unpack_archive(archive: Path, dest: Path) -> list[dict]:
    """解包到临时目录，返回可读文件清单。

    清单里的 rel_name 保留包内相对路径 —— 供应商常把型号写在目录名上，
    丢掉目录信息会让匹配准确率明显下降。
    """
    # 以内容为准：历史落盘的包后缀可能仍与内容不符（改过后缀的文件在旧版本里
    # 已经进过 inbox / OSS），不能用 archive.suffix 挑解压器。
    ext = sniff_archive(archive)
    if ext == ".zip":
        try:
            with zipfile.ZipFile(archive) as zf:
                for rel_name, _, info in _checked(_zip_entries(zf), strict=True):
                    target = (dest / rel_name).resolve()
                    if not target.is_relative_to(dest.resolve()):
                        continue  # zip slip 双保险
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info) as src, open(target, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
        except zipfile.BadZipFile as exc:
            raise HTTPException(400, f"压缩包已损坏或不是有效的 zip：{exc}") from exc
    elif ext == ".7z":
        _extract_7z(archive, dest)
    else:
        raise HTTPException(
            400,
            "压缩包内容不是有效的 zip / 7z（后缀可能被改过或文件已损坏），"
            "请用 7-Zip 打开确认后另存为 .zip 或 .7z 再上传",
        )
    files = _collect_files(dest)
    if not files:
        raise HTTPException(400, "压缩包里没有找到可识别的图纸文件（支持 PDF、常见 3D 格式与图片）")
    return files


# ---- OSS（oss2 SDK，独立 RAM 子账号，只授权 drawings/*） ----

_client = None
_client_checked = False
_init_lock = threading.Lock()
_local = threading.local()


def oss_enabled() -> bool:
    return all([
        settings.drawing_oss_endpoint,
        settings.drawing_oss_bucket,
        settings.drawing_oss_ak,
        settings.drawing_oss_sk,
    ])


def _oss_client():
    """每个线程一个 oss2 Bucket（自带连接池）：确认上传时会并发传多个文件。"""
    cached = getattr(_local, "client", None)
    if cached is not None:
        return cached
    global _client, _client_checked
    with _init_lock:
        cached = getattr(_local, "client", None)
        if cached is not None:
            return cached
        if not _client_checked:
            _client_checked = True
            if not oss_enabled():
                log.info("OSS 未配置，合同资料只保留本地副本")
                _client = None
            else:
                try:
                    import oss2
                except ImportError:
                    log.warning("oss2 未安装，合同资料只保留本地副本（pip install oss2）")
                    _client = None
                else:
                    try:
                        auth = oss2.Auth(settings.drawing_oss_ak, settings.drawing_oss_sk)
                        _client = oss2.Bucket(auth, settings.drawing_oss_endpoint, settings.drawing_oss_bucket)
                    except Exception:
                        log.exception("OSS 客户端初始化失败，合同资料只保留本地副本")
                        _client = None
        if _client is not None:
            _local.client = _client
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

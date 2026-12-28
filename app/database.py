from fastapi import Header
from sqlalchemy import Boolean, create_engine, event, text, true
from sqlalchemy.orm import Session, sessionmaker, DeclarativeBase, Mapped, mapped_column, with_loader_criteria

from app.config import settings

# connect_timeout 防止数据库抖动时启动阶段无限卡在 TCP/握手（默认无超时，
# 健康检查只会看到一直 Waiting for application startup）。
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=3600,
    connect_args={"connect_timeout": 10},
)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


class Base(DeclarativeBase):
    pass


class TenantScoped:
    """测试数据域标记（混入类）。

    微信审核用的测试账号登录后产生的所有业务数据都带 is_test=1，与真实生产数据
    共用同一套表、同一套编号规则，但两条数据流永远互相看不见。

    做成混入类而不是逐表加列，是为了让 Session 上的全局过滤能用
    with_loader_criteria(TenantScoped, ...) 一次覆盖全部继承它的实体 ——
    新增业务表只要继承这个混入类，就自动进入隔离范围，不需要再改任何查询。
    """

    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


# 只查列、不查实体的语句（func.sum/count、db.query(Order.id)）不会走
# with_loader_criteria，必须由调用方显式补条件，用 scoped() 取。
def scoped(db: Session, model):
    """返回当前会话数据域的过滤条件；会话未指定数据域时返回恒真条件。

    用法：db.query(func.sum(Order.estimated_hours)).filter(scoped(db, Order))
    """
    flag = db.info.get("is_test")
    if flag is None:
        return true()
    return model.is_test == flag


@event.listens_for(Session, "do_orm_execute")
def _apply_tenant_filter(state):
    """给每个查询自动追加 is_test 条件。

    get_db() 会按请求的 token 在 session.info 里写好 is_test（生产域写 False，
    测试域写 True）；没有这个键的会话（种子脚本、运维脚本）不做任何过滤。
    """
    if not state.is_select or state.is_column_load or state.is_relationship_load:
        return
    flag = state.session.info.get("is_test")
    if flag is None:
        return
    state.statement = state.statement.options(
        with_loader_criteria(
            TenantScoped, lambda cls: cls.is_test == flag, include_aliases=True
        )
    )


@event.listens_for(Session, "before_flush")
def _stamp_tenant(session, flush_context, instances):
    """新建对象自动打上当前会话的数据域标记，业务代码不用管这件事。"""
    flag = session.info.get("is_test")
    if flag is None:
        return
    for obj in session.new:
        if isinstance(obj, TenantScoped):
            obj.is_test = flag


def _token_is_test(authorization: str) -> bool:
    """从 Authorization 头判断这次请求属于哪个数据域。

    解析失败/无 token 一律按生产域处理：匿名接口本来就读不到业务数据，
    而「拿不准就当生产」比「拿不准就当测试」安全 —— 后者会把生产数据藏起来。
    """
    token = authorization.replace("Bearer ", "").strip()
    if not token:
        return False
    from app.routers.auth import _get_token  # 局部导入，避免 database ↔ auth 循环

    info = _get_token(token) or {}
    if info:
        return bool(info.get("is_test"))
    # 小程序会话落在 mp_sessions 表里（不在文件 token 中）：单独查一次数据域标记。
    # 查不到/查询失败一律按生产域处理（与上面「拿不准就当生产」一致）。
    try:
        from app.models.production import MpSession

        with SessionLocal() as s:
            row = (
                s.query(MpSession.is_test)
                .filter(MpSession.token == token)
                .first()
            )
            return bool(row[0]) if row else False
    except Exception:
        return False


def get_db(authorization: str = Header("")):
    db = SessionLocal()
    db.info["is_test"] = _token_is_test(authorization)
    try:
        yield db
    finally:
        db.close()


def init_db():
    """服务启动初始化。

    gunicorn 多 worker 同时启动时，每个 worker 都会进 lifespan 跑一遍 init_db。
    建表/补列/历史回填同时并发会在表上抢锁（此前 4 个 worker 一起卡在
    Waiting for application startup 的典型原因）。这里用容器内文件锁串行化：
    第一个 worker 完整跑完，后面的拿到锁时库已经是最新，秒过。
    """
    import fcntl
    import os
    import tempfile

    lock_file = None
    try:
        lock_file = open(os.path.join(tempfile.gettempdir(), "zsd_init_db.lock"), "w")
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        _init_db_locked()
    finally:
        if lock_file is not None:
            try:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
            except Exception:
                pass
            lock_file.close()


def _init_db_locked():
    import logging

    log = logging.getLogger("uvicorn.error")
    log.info("init_db: 连接数据库...")
    import pymysql

    # 先直接用目标库连一次：库存在时完全不做 DDL。
    # 以前每次启动都执行 CREATE DATABASE IF NOT EXISTS，4 个 gunicorn worker
    # 同时跑会在 MySQL 里互相卡 schema metadata lock（曾有 4 条 CREATE DATABASE
    # 卡 1000+ 秒，导致全部 worker 停在 Waiting for application startup）。
    try:
        probe = pymysql.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password,
            database=settings.db_name,
            charset="utf8mb4",
            connect_timeout=10,
        )
        probe.close()
        log.info("init_db: 数据库已存在，跳过 CREATE DATABASE")
    except pymysql.err.OperationalError as exc:
        code = exc.args[0] if exc.args else None
        if code not in (1049, 1044, 1045):
            raise
        # 1049 库不存在 → 尝试建库；1044/1045 无权限 → 沿用原逻辑记录提示，
        # 让后面的 create_all 报出更具体的错误（生产用最小权限账号是正常配置）。
        conn = pymysql.connect(
            host=settings.db_host,
            port=settings.db_port,
            user=settings.db_user,
            password=settings.db_password,
            charset="utf8mb4",
            connect_timeout=10,
        )
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"CREATE DATABASE IF NOT EXISTS `{settings.db_name}` "
                    "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
            conn.commit()
            log.info("init_db: 已创建数据库 %s", settings.db_name)
        except pymysql.err.OperationalError as create_exc:
            if create_exc.args and create_exc.args[0] in (1044, 1045):
                log.info(
                    "当前账号无建库权限（属最小权限配置），跳过 CREATE DATABASE；"
                    "如首次部署请先用 root 建好库 %s", settings.db_name
                )
            else:
                raise
        finally:
            conn.close()

    # 建表：多 worker 并发时会撞 "Table already exists"，忽略即可
    log.info("init_db: create_all 建表...")
    try:
        from app.models import order, production
        Base.metadata.create_all(bind=engine)
    except Exception as e:
        log.warning("create_all 并发冲突，已忽略: %s", e)

    log.info("init_db: ensure_schema 补列检查...")
    ensure_schema()
    log.info("init_db: 历史回填开始...")

    # 工单号（work_orders.code，14 位开单时间戳）是后加的列：ensure_schema 只能把它
    # 补成空串，历史单还得在这里补齐，否则旧单在界面上会显示成空工单号。
    # 幂等：只处理 code 为空的行，补过的不会再动，多 worker 同时启动也不会互相踩。
    # 失败不阻断启动 —— 少一个工单号的服务，总比起不来的服务好。
    try:
        from app.work_order_code import backfill_codes

        filled = backfill_codes()
        if filled["filled"]:
            import logging

            logging.getLogger(__name__).info(
                "开工单号回填完成：%s 张（共 %s 张空号）",
                filled["filled"],
                filled["total"],
            )
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "开工单号回填失败，可手动重跑：python -m app.work_order_code"
        )

    # fulfilled_at 是后加的列：之前开过送货单、而且已经出满的工单要补上完结时间，
    # 否则它们会卡在「待出货（已出 16/16）」——既不算待出货，也不算已完结。
    # 幂等：只补 fulfilled_at 为空且累计出货量够数的行。
    try:
        from app.models.shipment import backfill_fulfilled

        fixed = backfill_fulfilled()
        if fixed:
            import logging

            logging.getLogger(__name__).info("出货完结状态回填：%s 张工单", fixed)
    except Exception:
        import logging

        logging.getLogger(__name__).exception("出货完结状态回填失败，不影响启动")

    # ship_date 是后加的列：之前开出的送货单要按开单当天补上出货日期，
    # 否则 _to_out 每次都得回落到 created_at，改过的和没改过的在库里分不清。
    try:
        from app.models.shipment import backfill_ship_date

        filled = backfill_ship_date()
        if filled:
            import logging

            logging.getLogger(__name__).info("出货日期回填：%s 张送货单", filled)
    except Exception:
        log.exception("出货日期回填失败，不影响启动")

    # 采购单交期列是 Excel 日期单元格时，旧数据被导成了 46380 这类序列号；
    # 启动时批量转成 YYYY-MM-DD（幂等），旧报价重新打开也能看到日期。
    try:
        from app.quote_delivery import backfill_quote_deliveries

        fixed = backfill_quote_deliveries()
        if fixed:
            log.info("报价交期回填：%s 条", fixed)
    except Exception:
        log.exception("报价交期回填失败，不影响启动")

    # 材质价格表首次启动灌入常见牌号密度默认值（单价留 0 待人工维护）
    try:
        from app.models.quote_material import MaterialPrice
        from app.quote_material import (
            migrate_material_price_unit_to_kg,
            seed_material_prices,
        )

        session = SessionLocal()
        try:
            seeded = seed_material_prices(session)
            if seeded:
                log.info("材质价格表初始化：%s 条常见材质（材料单价待维护）", seeded)
            # 2026-12-25 材质单价单位 元/吨 → 元/公斤：旧数据 ÷1000，幂等（price_unit 标记）
            migrated = migrate_material_price_unit_to_kg(session)
            if migrated:
                log.info("材质单价单位迁移为元/公斤：%s 条（旧元/吨值 ÷1000）", migrated)
        finally:
            session.close()
    except Exception:
        log.exception("材质价格表初始化失败，不影响启动")
    log.info("init_db: 初始化完成")


def _column_ddl(table: str, col) -> str:
    """把模型上的一列渲染成 MySQL 的 ADD COLUMN 语句。

    nullable=False 且没有 server_default 的列，在已有数据的表上是加不进去的
    （MySQL 严格模式会报 "Invalid default value"），所以按类型补一个兜底默认值。
    Python 侧的 default（如 default=datetime.now）不会出现在 DDL 里，这里没有忽略它，
    只是它只对之后的写入生效，存量行仍需这个兜底值。
    """
    from sqlalchemy.schema import CreateColumn

    ddl = str(CreateColumn(col).compile(dialect=engine.dialect))
    if not col.nullable and col.server_default is None:
        type_name = type(col.type).__name__.upper()
        lit = None if type_name in _NO_DEFAULT_TYPES else _TYPE_DEFAULT.get(type_name)
        if lit is None:
            # TEXT/BLOB/JSON 不能有默认值，复合类型（枚举等）也拿不准 ——
            # 就地放宽为可空：宁可少一个约束，也别让这一列永远加不上
            ddl = ddl.replace(" NOT NULL", "")
        else:
            ddl += f" DEFAULT {lit}"
    return f"ALTER TABLE `{table}` ADD COLUMN {ddl}"


# MySQL 不允许 TEXT/BLOB/JSON 列带默认值（错误 1101）。
# 这里原本给 TEXT 配了 ''，导致**所有后加的 TEXT 列永远补不上**，
# 而失败提示写的是「并发时属正常」，把真原因盖住了一周
# （audit_logs.snapshot 就这样一直缺列，页面打开就 500）。
_NO_DEFAULT_TYPES = {
    "TEXT", "TINYTEXT", "MEDIUMTEXT", "LONGTEXT",
    "BLOB", "TINYBLOB", "MEDIUMBLOB", "LONGBLOB",
    "JSON", "GEOMETRY",
}

_TYPE_DEFAULT = {
    "STRING": "''", "VARCHAR": "''", "CHAR": "''",
    "INTEGER": "0", "BIGINT": "0", "SMALLINT": "0", "TINYINT": "0",
    "BOOLEAN": "0",
    "NUMERIC": "0", "DECIMAL": "0", "FLOAT": "0", "REAL": "0", "DOUBLE": "0",
    "DATETIME": "CURRENT_TIMESTAMP", "DATE": "'1970-01-01'", "TIME": "'00:00:00'",
}


def ensure_schema(apply: bool = True) -> dict[str, list[str]]:
    """把数据库结构对齐到模型定义：只加表、只加列，绝不删列或改类型。

    create_all 只建「缺失的表」，从不 ALTER「已存在的表」；而 deploy.sh 只有
    git pull + 重建镜像，没有迁移步骤。生产上因此连着踩了两次：缺 is_test 列让
    所有业务查询 500，缺 machines.model 让机台种子直接写不进去。

    幂等：已有的列跳过；多 worker 同时启动撞 Duplicate column 也当成功。
    DDL 失败只记日志，不阻断启动 —— 少一列的服务总比起不来的服务好。
    返回 {"added": [...], "failed": [...], "extra": [...]}；extra 是库里有、模型里
    没有的列（比如历史遗留的 work_orders.machine_id），只报告，不动。
    """
    import logging

    import app.models  # noqa: F401  确保所有模型都已注册到 metadata
    from sqlalchemy import inspect

    result: dict[str, list[str]] = {"added": [], "failed": [], "raced": [], "extra": []}
    try:
        insp = inspect(engine)
        existing_tables = set(insp.get_table_names())
        for table_name, table in Base.metadata.tables.items():
            if table_name not in existing_tables:
                continue  # 缺表由 create_all 负责
            columns = insp.get_columns(table_name)
            have = {c["name"] for c in columns}
            for col in table.columns:
                if col.name in have:
                    continue
                if not apply:
                    result["added"].append(f"{table_name}.{col.name}")
                    continue
                try:
                    with engine.begin() as conn:
                        conn.execute(text(_column_ddl(table_name, col)))
                    result["added"].append(f"{table_name}.{col.name}")
                except Exception as e:
                    msg = str(e)[:120]
                    # 多 worker 同时启动会撞 Duplicate column，属正常；
                    # 其它错误（比如 TEXT 不能带默认值）是真问题，必须醒目
                    if "Duplicate column" in msg or "1060" in msg:
                        result["raced"].append(f"{table_name}.{col.name}")
                    else:
                        result["failed"].append(f"{table_name}.{col.name}: {msg}")
            result["extra"].extend(
                f"{table_name}.{c}" for c in sorted(have - {c.name for c in table.columns})
            )
        if apply and result["added"]:
            logging.warning("表结构已补齐: %s", ", ".join(result["added"]))
        if apply:
            # 并发撞列名的走 info；真正的失败用 ERROR，别让它在 warning 堆里沉底
            for item in result.get("raced", []):
                logging.info("列已存在（并发添加，正常）: %s", item)
            for item in result["failed"]:
                logging.error("补列失败（需人工处理）: %s", item)
    except Exception as e:
        logging.warning("检查表结构失败，跳过: %s", e)
    return result

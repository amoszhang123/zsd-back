from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app import audit
from app.database import get_db
from app.models.permission import PositionModulePermission
from app.models.production import (
    ADMIN_POSITIONS,
    POSITION_ADMIN,
    POSITION_SUPER_ADMIN,
    Employee,
)
from app.routers.auth import get_current_user, require_admin
from app.schemas.permission import (
    MyPermissionsResponse,
    PermissionConfigResponse,
    PositionModulesUpdate,
    PositionPermissions,
)

router = APIRouter(prefix="/api/permissions", tags=["permissions"])

# 权限管理页自身只对「管理员」工种开放：读写配置的接口要求 web admin，而 web admin
# 账号绑定的工种就是管理员（恒全可见），其它工种给了也只会得到一个 403 的空菜单项
SELF_MODULE_KEY = "permissions"

# 「操作记录」= 审计日志，超管专属。它既不出现在工种权限矩阵里（不能配给别人），
# 也不被管理员的「全可见」自动包含。
AUDIT_MODULE_KEY = "audit"

# 可配置模块全集（与前端 config/modules.js 对齐）。后端并不认识前端注册表，
# 这份清单只在「管理员该看到哪些模块」这一处用到，新增模块时要同步。
ALL_CONFIGURABLE_MODULES = [
    "orders", "contracts", "quotes", "shipping",
    "program", "production", "quality1", "surface", "quality2",
    "costs", "cashflow", "revenue", "inventory", "bank",
    "materials", "machines", "employees", "attendance", "salary", "permissions",
    "system_config",
]

# 仅管理员/超管可用的模块：不随工种授权，也不允许被配给其它工种。
ADMIN_ONLY_MODULE_KEYS = {"salary", "permissions", "system_config"}

# 工种从没被配置过时的预置可见范围，与改造前车间实际在用的页面保持一致。
# 表里没列到的新工种默认什么都看不到，由管理员在权限管理页逐个放开。
DEFAULT_VISIBLE: dict[str, list[str]] = {
    "操作工": ["production", "quality1", "surface", "quality2"],
    "质检": ["quality1", "quality2"],
    "编程": ["program", "production"],
}

# 车间的固定工种。页签如果只从 employees 表现取，员工还没录进系统时（生产库刚开
# 账号就只有三个管理员）整个页面是空的、一个开关都没有，管理员会以为功能坏了。
# 所以这几类工种无论有没有在职员工都列出来，先配好、后面加人直接生效。
PRESET_POSITIONS: list[str] = list(DEFAULT_VISIBLE)


def _known_positions(db: Session) -> list[str]:
    """权限管理页可配置的工种 = 员工在职工种 ∪ 已存过配置的工种 ∪ 预置工种，去掉管理员。"""
    from_employees = {
        p for (p,) in db.query(Employee.position).distinct().all() if p
    }
    configured = {
        p for (p,) in db.query(PositionModulePermission.position).distinct().all() if p
    }
    # 管理员与超管都不参与配置：前者恒全可见（除审计），后者恒全集
    positions = (from_employees | configured | set(PRESET_POSITIONS)) - set(ADMIN_POSITIONS)
    # 预置工种按固定顺序排在前面（操作工 → 质检 → 编程），其余按名称兜底排序。
    # 直接 sorted 中文是按 unicode 码位排，页签顺序会看着莫名其妙。
    preset = [p for p in PRESET_POSITIONS if p in positions]
    return preset + sorted(positions - set(PRESET_POSITIONS))


def _employee_counts(db: Session) -> dict[str, int]:
    rows = db.query(Employee.position, func.count(Employee.id)).group_by(Employee.position).all()
    return {p: n for p, n in rows if p}


def _load(
    db: Session, position: str, is_super: bool = False
) -> tuple[bool, list[str]]:
    """返回 (是否全部可见, 可见模块 key 列表)。

    is_super 是员工表上的超管标记：被授权的员工岗位仍是操作工/质检，
    不能靠 position 判断，否则他要么看不到操作记录，要么丢了小程序的工种权限。
    """
    if is_super or position == POSITION_SUPER_ADMIN:
        # 超管：真正全集，包含「操作记录」（审计日志）
        return True, []
    if position == POSITION_ADMIN:
        # 管理员工种不读配置（否则可能被配得进不了管理页），但**不含操作记录**：
        # 审计日志是超管专属，管理员连菜单都不该看到。
        # 这里返回 False + 显式列表，而不是 True —— True 会被前端展开成注册表全集，
        # 里面就有 audit。前端也知道 audit 属于 superOnly，两边口径一致。
        return False, [k for k in ALL_CONFIGURABLE_MODULES if k != AUDIT_MODULE_KEY]

    rows = (
        db.query(PositionModulePermission)
        .filter(PositionModulePermission.position == position)
        .all()
    )
    if not rows:
        return False, list(DEFAULT_VISIBLE.get(position, []))

    modules = [
        r.module_key
        for r in rows
        if r.visible
        and r.module_key != SELF_MODULE_KEY
        and r.module_key not in ADMIN_ONLY_MODULE_KEYS
    ]
    return False, modules


@router.get("/my", response_model=MyPermissionsResponse)
def get_my_permissions(
    user: dict = Depends(get_current_user), db: Session = Depends(get_db)
):
    position = user.get("position", "")
    all_modules, modules = _load(db, position, bool(user.get("is_super")))
    return MyPermissionsResponse(
        position=position, all_modules=all_modules, modules=modules
    )


@router.get("/config", response_model=PermissionConfigResponse)
def get_config(user: dict = Depends(require_admin), db: Session = Depends(get_db)):
    counts = _employee_counts(db)
    positions = []
    for position in _known_positions(db):
        all_modules, modules = _load(db, position)
        positions.append(
            PositionPermissions(
                position=position,
                all_modules=all_modules,
                modules=modules,
                employee_count=counts.get(position, 0),
            )
        )
    return PermissionConfigResponse(positions=positions)


@router.put("/positions/{position}", response_model=PositionPermissions)
def update_position_modules(
    position: str,
    data: PositionModulesUpdate,
    user: dict = Depends(require_admin),
    db: Session = Depends(get_db),
):
    if position in ADMIN_POSITIONS:
        raise HTTPException(400, f"「{position}」权限固定，无需配置")
    if position not in _known_positions(db):
        raise HTTPException(404, "工种不存在")

    visible = {m.key: m.visible for m in data.modules}
    visible.pop(SELF_MODULE_KEY, None)
    for key in ADMIN_ONLY_MODULE_KEYS:
        visible.pop(key, None)

    # 改权限是高危操作：谁能看到哪些模块直接决定哪些数据被谁看见，
    # 记下改前后的可见清单，出问题能对上时间点。
    old_visible = sorted(
        r.module_key
        for r in db.query(PositionModulePermission)
        .filter(PositionModulePermission.position == position)
        .all()
        if r.visible
    )
    new_visible = sorted(k for k, v in visible.items() if v)

    db.query(PositionModulePermission).filter(
        PositionModulePermission.position == position
    ).delete()
    for key, is_visible in visible.items():
        db.add(PositionModulePermission(position=position, module_key=key, visible=is_visible))

    audit.record(
        db, action="update", module="permissions",
        target_id=position, target_label=f"工种权限 {position}",
        summary=f"修改「{position}」可见模块：{len(old_visible)} 个 → {len(new_visible)} 个",
        changes=[{
            "field": "visible_modules", "label": "可见模块",
            "before": "、".join(old_visible) or "（无）",
            "after": "、".join(new_visible) or "（无）",
        }],
    )
    db.commit()

    return PositionPermissions(
        position=position,
        all_modules=False,
        modules=[k for k, v in visible.items() if v],
        employee_count=_employee_counts(db).get(position, 0),
    )

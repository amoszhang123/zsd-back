#!/bin/bash
#===============================================================
# zsd-back 一键部署脚本
# 用法: ./deploy.sh [分支名]   默认 main
#===============================================================
set -euo pipefail

#----------- 配置区（按需修改）-----------#
APP_DIR="/opt/zsd-back"
BRANCH="${1:-main}"
COMPOSE="docker compose"
HEALTH_URL="http://127.0.0.1:8000/health"
HEALTH_RETRY=24          # 健康检查重试次数（4 worker 冷启动可能较慢，给到 2 分钟）
HEALTH_INTERVAL=5        # 每次间隔秒数
DB_BACKUP_TIMEOUT=30     # mysqldump 超时秒数：正常 5M 库几秒导完，30s 还不出说明卡住了
UPLOAD_BACKUP_TIMEOUT=120  # uploads 打包超时（随图片量增长，留宽裕）
LOG_KEEP_DAYS=7          # 部署日志保留天数

#----------- 颜色 -----------#
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
info()  { echo -e "${BLUE}[INFO]${NC}  $*"; }
ok()    { echo -e "${GREEN}[ OK ]${NC}  $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error() { echo -e "${RED}[FAIL]${NC}  $*"; }

# 清理 compose 在 recreate 中途异常退出留下的临时容器。
# 这种容器名形如 <12位hash>_zsd-web（只认 web / ai-worker，不会碰 zsd-web/db 本体与数据卷）。
# 不清理的话，下次 up 可能报：
#   Conflict. The container name "/xxxx_zsd-web" is already in use by container ...
cleanup_stale_containers() {
    local ids
    ids=$(docker ps -a --format '{{.ID}} {{.Names}}' 2>/dev/null \
        | awk '$2 ~ /^[0-9a-f]+_zsd-(web|ai-worker)$/ {print $1}')
    if [ -n "$ids" ]; then
        warn "清理 compose 异常残留的临时容器: $(echo $ids | tr '\n' ' ')"
        docker rm -f $ids >/dev/null 2>&1 || true
    fi
}

#----------- 全程错误捕获：失败自动回滚 -----------#
PREV_COMMIT=""
rollback() {
    if [ -n "$PREV_COMMIT" ]; then
        error "部署失败，回滚到上一个版本: $PREV_COMMIT"
        cd "$APP_DIR"
        git reset --hard "$PREV_COMMIT"
        cleanup_stale_containers
        $COMPOSE up -d --build || error "回滚也失败了，请手动检查！"
    fi
}
trap 'rollback' ERR

#----------- 0. 前置检查 -----------#
cd "$APP_DIR"
[ -f docker-compose.yml ] || { error "找不到 docker-compose.yml"; exit 1; }
command -v docker >/dev/null || { error "Docker 未安装"; exit 1; }

# 磁盘水位前置检查：部署流程要备份、构建镜像。磁盘写满后 MySQL 连 redo log
# 都写不进去会直接启动失败（Error 28 No space left on device），比部署失败严重得多。
# 这里留 1GB 余量；低于该值直接停止，不触发回滚（此时 PREV_COMMIT 还未赋值）。
AVAIL_KB=$(df -Pk "$APP_DIR" 2>/dev/null | awk 'NR==2 {print $4}')
if [ -n "${AVAIL_KB:-}" ] && [ "$AVAIL_KB" -lt 1048576 ]; then
    error "磁盘剩余空间不足 1GB（可用 $(df -h "$APP_DIR" | awk 'NR==2 {print $4}')），停止部署"
    error "请先清理旧备份（backups/ 目录）与悬空镜像（docker system df），再重新执行 ./deploy.sh"
    exit 1
fi

# 记录当前版本（用于回滚）
PREV_COMMIT=$(git rev-parse HEAD 2>/dev/null || echo "")

echo ""
echo "=================================================="
echo "   zsd-back 自动部署  $(date '+%Y-%m-%d %H:%M:%S')"
echo "   分支: $BRANCH   当前版本: ${PREV_COMMIT:0:8}"
echo "=================================================="

#----------- 1. 更新代码 -----------#
info "1/6 拉取最新代码..."
git fetch --all --prune
git checkout "$BRANCH"
git reset --hard "origin/$BRANCH"
NEW_COMMIT=$(git rev-parse HEAD)
if [ "$PREV_COMMIT" = "$NEW_COMMIT" ]; then
    warn "代码无变化 (${NEW_COMMIT:0:8})，仍将继续重建"
else
    ok "代码已更新: ${PREV_COMMIT:0:8} → ${NEW_COMMIT:0:8}"
fi

#----------- 2. 备份数据库 + 上传文件 -----------#
info "2/6 备份数据库与上传文件..."
BACKUP_DIR="$APP_DIR/backups"
mkdir -p "$BACKUP_DIR"
BACKUP_FILE="$BACKUP_DIR/db_$(date +%Y%m%d_%H%M%S).sql"
# 只备份应用库（不再 --all-databases 把 mysql 系统库也导进来）
DB_NAME=$(grep -E '^DB_NAME=' "$APP_DIR/.env" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '"' | tr -d "'" | tr -d '\r')
DB_NAME=${DB_NAME:-factory_erp}
if $COMPOSE ps db 2>/dev/null | grep -q "Up"; then
    # 先导到容器内 /tmp，再 docker cp 出来：不把几 MB 的 dump 通过 docker exec 的
    # stdout 实时转发（曾出现连接 Sleep、0 字节 dump 挂死 4 分钟）。
    # timeout -k 10：docker compose exec 对 SIGTERM 不一定退，超时后 SIGKILL 兜底。
    TMP_DUMP="/tmp/zsd_db_backup.sql"
    $COMPOSE exec -T db rm -f "$TMP_DUMP" >/dev/null 2>&1 || true
    if timeout -k 10 "$DB_BACKUP_TIMEOUT" $COMPOSE exec -T db sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction --skip-lock-tables --quick --no-tablespaces --routines --triggers --events "$1" > /tmp/zsd_db_backup.sql' _ "$DB_NAME" 2>/dev/null \
       && $COMPOSE cp "db:$TMP_DUMP" "$BACKUP_FILE" >/dev/null 2>&1; then
        $COMPOSE exec -T db rm -f "$TMP_DUMP" >/dev/null 2>&1 || true
        ok "数据库已备份: $(basename "$BACKUP_FILE") ($(du -h "$BACKUP_FILE" | cut -f1))"
    else
        RC=$?
        $COMPOSE exec -T db rm -f "$TMP_DUMP" >/dev/null 2>&1 || true
        rm -f "$BACKUP_FILE"
        if [ "$RC" = "124" ] || [ "$RC" = "137" ]; then
            warn "数据库备份超时（${DB_BACKUP_TIMEOUT}s），已跳过并继续部署"
        else
            warn "数据库备份失败（可能首次部署无数据），继续..."
        fi
    fi
else
    warn "数据库容器未运行，跳过备份"
fi

# 发票图片不在库里：只备份 sql 会出现「库恢复了、发票全没了」这种最难解释的故障。
# 图和库分开存、分开备，但要一起留、一起恢复。
UPLOAD_SRC="$APP_DIR/uploads"
if [ -d "$UPLOAD_SRC" ] && [ -n "$(ls -A "$UPLOAD_SRC" 2>/dev/null)" ]; then
    UPLOAD_FILE="$BACKUP_DIR/uploads_$(date +%Y%m%d_%H%M%S).tar.gz"
    if timeout -k 10 "$UPLOAD_BACKUP_TIMEOUT" tar czf "$UPLOAD_FILE" -C "$APP_DIR" uploads 2>/dev/null; then
        ok "上传文件已备份: $(basename "$UPLOAD_FILE") ($(du -h "$UPLOAD_FILE" | cut -f1))"
    else
        UPLOAD_RC=$?
        rm -f "$UPLOAD_FILE"
        if [ "$UPLOAD_RC" = "124" ]; then
            warn "上传文件备份超时（${UPLOAD_BACKUP_TIMEOUT}s），已跳过并继续部署"
        else
            warn "上传文件备份失败，继续..."
        fi
    fi
else
    info "还没有上传文件，跳过"
fi

# 部署失败留下的 0 字节 dump 立即清掉；各保留最近 3 份控制磁盘占用
find "$BACKUP_DIR" -maxdepth 1 -name 'db_*.sql' -size 0 -delete 2>/dev/null || true
# 注意 set -o pipefail：没有匹配文件时 ls 退出码 2 会经管道让整个脚本触发 ERR
# 回滚（之前 0 字节 dump 被清掉后没有 db_*.sql，部署直接在这里失败）。必须 || true。
ls -t "$BACKUP_DIR"/db_*.sql 2>/dev/null | tail -n +4 | xargs -r rm -f || true
ls -t "$BACKUP_DIR"/uploads_*.tar.gz 2>/dev/null | tail -n +4 | xargs -r rm -f || true

#----------- 3. 构建镜像 -----------#
info "3/6 构建镜像..."
$COMPOSE build
ok "镜像构建完成"

#----------- 4. 优雅重启服务 -----------#
info "4/6 重启服务（后台常驻）..."
cleanup_stale_containers
$COMPOSE up -d --remove-orphans
ok "容器已启动"

#----------- 4.5 对齐表结构 -----------#
# create_all 只建缺失的表，从不 ALTER 已存在的表；而这里没有独立的迁移执行环节，
# 结果就是「代码上线、库没改」→ 查询报 Unknown column → 全站 500。
# ensure_schema 只补缺失的列（不删不改），幂等，失败也不阻断部署。
info "4.5/6 对齐表结构（补齐模型新增的列）..."
# 注意不能写成 `if ... | tail -20; then`：管道的退出码取的是 tail 的，
# 永远为 0，ensure_schema 失败也会显示"已对齐"。必须单独接退出码。
# 也不能写成 `SCHEMA_OUT=$(...)` 再取 $?：脚本开了 set -e，
# 命令替换失败会直接终止整个部署，后面的告警根本执行不到。
# if 条件里的命令失败不触发 set -e，所以用这种方式接退出码。
if SCHEMA_OUT=$($COMPOSE exec -T web python -m app.ensure_schema 2>&1); then
    SCHEMA_RC=0
else
    SCHEMA_RC=1
fi
printf '%s\n' "$SCHEMA_OUT" | tail -20
if [ "$SCHEMA_RC" -eq 0 ]; then
    ok "表结构已对齐"
else
    warn "表结构对齐失败（上面带 ! 的行就是原因）：服务仍会启动，但涉及新列的接口会 500"
fi

#----------- 5. 健康检查 -----------#
info "5/6 等待服务就绪..."
HEALTHY=false
for i in $(seq 1 "$HEALTH_RETRY"); do
    if curl -sf --max-time 3 "$HEALTH_URL" >/dev/null 2>&1; then
        HEALTHY=true
        break
    fi
    echo -n "."
    sleep "$HEALTH_INTERVAL"
done
echo ""

if [ "$HEALTHY" = true ]; then
    ok "健康检查通过: $HEALTH_URL"
else
    error "健康检查失败！容器状态与最近日志："
    $COMPOSE ps || true
    echo "-----"
    $COMPOSE logs --tail=80 web || true
    exit 1        # 触发 trap 回滚
fi

#----------- 6. 清理旧镜像与缓存 -----------#
info "6/6 清理旧镜像和缓存..."
# 只清理悬空镜像和构建缓存，不碰正在用的
docker image prune -f >/dev/null 2>&1 || true
docker builder prune -f --filter "until=24h" >/dev/null 2>&1 || true
docker system df | head -5
ok "清理完成"

#----------- 记录部署日志 -----------#
DEPLOY_LOG="$APP_DIR/deploy.log"
echo "$(date '+%Y-%m-%d %H:%M:%S') 部署成功 commit=${NEW_COMMIT:0:8} branch=$BRANCH" >> "$DEPLOY_LOG"
# 日志轮转
find "$APP_DIR" -maxdepth 1 -name "deploy.log" -mtime +$LOG_KEEP_DAYS -exec truncate -s 0 {} \; 2>/dev/null || true

#----------- 完成 -----------#
echo ""
echo "=================================================="
ok "部署成功！"
echo "   版本:   ${NEW_COMMIT:0:8}"
echo "   时间:   $(date '+%Y-%m-%d %H:%M:%S')"
echo "   服务:   $HEALTH_URL"
echo "   状态:   $($COMPOSE ps --format '{{.Name}} ({{.Status}})' | tr '\n' ' ')"
echo "=================================================="
echo ""
echo "常用命令："
echo "  查看日志:  docker compose logs -f web"
echo "  服务状态:  docker compose ps"
echo "  停止服务:  docker compose down"
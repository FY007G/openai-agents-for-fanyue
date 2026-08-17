#!/bin/bash
# =====================================================================
# openai_agents 一键部署脚本
#
# 用法:
#   ./deploy.sh <test|prod> [--skip-deps] [--skip-health] [-y|--yes]
#
# 示例:
#   ./deploy.sh test                    # 部署到测试服 (your-test-server)
#   ./deploy.sh prod                    # 部署到线上服 (your-prod-server)
#   ./deploy.sh test --skip-deps        # 依赖未变时加速
#   ./deploy.sh prod -y                 # CI 场景跳过交互（仍要求显式 -y）
# =====================================================================

set -euo pipefail
IFS=$'\n\t'

# ================= 配置区域 =================
PROJECT_NAME="openai_agents"
LOCAL_PATH="/path/to/your/repos/openai_agents/"
REMOTE_PATH="/home/your-user/code/${PROJECT_NAME}"
SERVICE_PORT=9876
CONDA_ENV_NAME="openai-agents-sdk"

# 测试服务器 (Stage)
STAGE_SERVER="root@your-test-server"
STAGE_HEALTH_URL="http://your-test-server:${SERVICE_PORT}/health"

# 线上服务器 (Prod)
# 使用 root 登录：systemctl restart 需要 root 权限，且 systemd unit 已硬编码
# 以 your-user + conda env 启动，无需 sudoers 配置。
PROD_SERVER="root@your-prod-server"
PROD_HEALTH_URL="http://your-prod-server:${SERVICE_PORT}/health"

# SSH 预检参数（优先尝试免密）
# 使用数组，避免 IFS=$'\n\t' 导致字符串空格分割失效
SSH_OPTS=(-o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new)

# 版本信息文件（随代码同步，远端可通过此文件获知 git 版本）
GIT_VERSION_FILE=".git_version"

# rsync 排除项
RSYNC_EXCLUDES=(
    --exclude='.git/'
    --exclude='.gitignore'
    --exclude='.DS_Store'
    --exclude='.cursor/'
    --exclude='.claude/'
    --exclude='.vscode/'
    --exclude='.idea/'
    --exclude='__pycache__/'
    --exclude='*.pyc'
    --exclude='.pytest_cache/'
    --exclude='.mypy_cache/'
    --exclude='node_modules/'
    --exclude='venv/'
    --exclude='.venv/'
    --exclude='env/'
    --exclude='docs/'
    --exclude='instructions/'
    # 所有文档类文件一律不同步（仅同步代码）
    --exclude='*.md'
    --exclude='*.docx'
    --exclude='*.doc'
    --exclude='*.pdf'
    --exclude='return.txt'
    --exclude='test_result*.txt'
    --exclude='agent_return.txt'
    --exclude='.env'
    --exclude='*.log'
    --exclude='logs/'
    --exclude='nohup.out'
    --exclude='dump.rdb'
    --exclude='*.bak'
    --exclude='*.bak.*'
    --exclude='TEMP.bak/'
    --exclude='*.ipynb'
    --exclude='.ipynb_checkpoints/'
    --exclude='*.swp'
    --exclude='*.swo'
    --exclude='local.env'
    --exclude='run.log'
    --exclude='debug.log'
    --exclude='downloaded_files/'
    # 项目特有排除
    --exclude='openai-agents-python/'
    --exclude='*.db'
    --exclude='*.db-shm'
    --exclude='*.db-wal'
    --exclude='traces.jsonl'
    --exclude='workspace/'
    --exclude='sessions.db'
    --exclude='server.log'
    --exclude='agent_return.txt'
    --exclude='scripts/shops.json'
    # 不同步的本地目录
    --exclude='src/gateway/'
    --exclude='frontend/'
    # 本地临时 / 构建产物 / 调试目录（仅本地使用）
    --exclude='.tmp/'
    --exclude='.agents/'
    --exclude='.cache/'
    --exclude='.ruff_cache/'
    --exclude='tmp/'
    --exclude='build/'
    --exclude='dist/'
    --exclude='docker/'
    --exclude='.dockerignore'
    # 数据库导出 / 备份压缩包（大文件，不应上线）
    --exclude='db_export/'
    --exclude='db_export.zip'
    --exclude='*.zip'
    --exclude='*.tar'
    --exclude='*.tar.gz'
    --exclude='*.tgz'
    --exclude='*.gz'
    --exclude='*.7z'
    --exclude='*.rar'
    # 图片 / PPT / 视频等大二进制（仅前端/文档场景，服务端不需要）
    --exclude='*.png'
    --exclude='*.jpg'
    --exclude='*.jpeg'
    --exclude='*.gif'
    --exclude='*.bmp'
    --exclude='*.svg'
    --exclude='*.pptx'
    --exclude='*.ppt'
    --exclude='*.xlsx'
    --exclude='*.xls'
    --exclude='*.mp4'
    --exclude='*.mov'
    --exclude='*.mp3'
    --exclude='*.wav'
    # SQLite 等本地数据库（避免覆盖远端数据）
    --exclude='*.sqlite'
    --exclude='*.sqlite3'
)

# ================= 彩色日志 =================
if [[ -t 1 ]] && [[ -z "${NO_COLOR:-}" ]]; then
    C_RED=$'\033[0;31m'
    C_GREEN=$'\033[0;32m'
    C_YELLOW=$'\033[0;33m'
    C_BLUE=$'\033[0;34m'
    C_BOLD=$'\033[1m'
    C_RESET=$'\033[0m'
else
    C_RED=""; C_GREEN=""; C_YELLOW=""; C_BLUE=""; C_BOLD=""; C_RESET=""
fi

log_info()  { printf "%s[INFO]%s %s\n"  "$C_BLUE"   "$C_RESET" "$*"; }
log_ok()    { printf "%s[ OK ]%s %s\n"  "$C_GREEN"  "$C_RESET" "$*"; }
log_warn()  { printf "%s[WARN]%s %s\n"  "$C_YELLOW" "$C_RESET" "$*" >&2; }
log_error() { printf "%s[FAIL]%s %s\n"  "$C_RED"    "$C_RESET" "$*" >&2; }

die() { log_error "$*"; exit 1; }

usage() {
    cat <<EOF
用法: $0 <test|prod> [选项]

参数:
  test                 部署到测试服务器 (${STAGE_SERVER})
  prod                 部署到线上服务器 (${PROD_SERVER})

选项:
  --skip-deps          跳过远端 pip install (依赖未变时加速)
  --skip-health        跳过部署后健康检查
  -y, --yes            自动确认 (prod 仍需要显式传入)
  -h, --help           显示此帮助

示例:
  $0 test
  $0 prod
  $0 test --skip-deps
EOF
}

# ================= 参数解析 =================
ENV=""
SKIP_DEPS=0
SKIP_HEALTH=0
AUTO_YES=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        test|prod)
            [[ -n "$ENV" ]] && die "环境参数只能传一次，已传: $ENV"
            ENV="$1"
            shift
            ;;
        --skip-deps)
            SKIP_DEPS=1
            shift
            ;;
        --skip-health)
            SKIP_HEALTH=1
            shift
            ;;
        -y|--yes)
            AUTO_YES=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            usage
            die "未知参数: $1"
            ;;
    esac
done

[[ -z "$ENV" ]] && { usage; die "缺少环境参数 (test|prod)"; }

# 根据 ENV 映射目标
if [[ "$ENV" == "test" ]]; then
    TARGET_SERVER="$STAGE_SERVER"
    HEALTH_URL="$STAGE_HEALTH_URL"
    REMOTE_ENV_ARG="dev"
    LOCAL_ENV_FILE="develop.env"
    ENV_LABEL="测试服 (STAGE)"
else
    TARGET_SERVER="$PROD_SERVER"
    HEALTH_URL="$PROD_HEALTH_URL"
    REMOTE_ENV_ARG="prod"
    LOCAL_ENV_FILE="production.env"
    ENV_LABEL="线上服 (PROD)"
fi

# ================= 预检 =================
preflight_checks() {
    log_info "执行预检..."

    # 1. 必需工具
    for tool in rsync ssh curl git; do
        command -v "$tool" >/dev/null 2>&1 \
            || die "缺少必需工具: $tool"
    done

    # 2. 本地 env 文件存在
    if [[ ! -f "${LOCAL_PATH}${LOCAL_ENV_FILE}" ]]; then
        die "本地配置文件不存在: ${LOCAL_PATH}${LOCAL_ENV_FILE}"
    fi
    log_ok "本地 env 文件存在: ${LOCAL_ENV_FILE}"

    # 3. SSH 连通性
    log_info "检测 SSH 连通性: ${TARGET_SERVER} ..."
    WORKING_SSH_OPTS=("${SSH_OPTS[@]}")
    if ! ssh "${SSH_OPTS[@]}" "$TARGET_SERVER" 'echo ok' >/dev/null 2>&1; then
        if [[ -t 0 ]]; then
            log_warn "免密 SSH 检测失败，尝试交互式 SSH（可能需要输入密码）..."
            if ! ssh -o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new "$TARGET_SERVER" 'echo ok' >/dev/null; then
                log_error "SSH 连不上 ${TARGET_SERVER}"
                log_error "请确认: 网络可达 / 账号密码或密钥可用"
                exit 1
            fi
            WORKING_SSH_OPTS=(-o ConnectTimeout=8 -o StrictHostKeyChecking=accept-new)
        else
            log_error "SSH 连不上 ${TARGET_SERVER}"
            log_error "当前为非交互环境，且免密登录不可用"
            log_error "请配置免密登录: ssh-copy-id ${TARGET_SERVER}"
            exit 1
        fi
    fi
    log_ok "SSH 连通正常"

    # 4. 远端 conda 环境可达性
    # Stage/Prod 都以 root 登录，但 conda 装在 /home/your-user/miniconda3。
    REMOTE_CONDA_HOME="/home/your-user/miniconda3"
    REMOTE_PY="${REMOTE_CONDA_HOME}/envs/${CONDA_ENV_NAME}/bin/python"
    log_info "检测远端 conda env: ${REMOTE_PY}"
    if ! ssh "${WORKING_SSH_OPTS[@]}" "$TARGET_SERVER" \
        "test -x '${REMOTE_PY}'" >/dev/null 2>&1; then
        log_error "远端 conda env 不可用: ${TARGET_SERVER}:${REMOTE_PY}"
        log_error "请先安装 miniconda 并创建 env ${CONDA_ENV_NAME}:"
        log_error "  ssh ${TARGET_SERVER}"
        log_error "  wget https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-x86_64.sh"
        log_error "  bash Miniconda3-latest-Linux-x86_64.sh -b -p ${REMOTE_CONDA_HOME}"
        log_error "  conda create -n ${CONDA_ENV_NAME} python=3.12 -y"
        exit 1
    fi
    log_ok "远端 conda 可达"

    # 5. git 状态
    if git -C "$LOCAL_PATH" rev-parse --git-dir >/dev/null 2>&1; then
        local branch commit dirty
        branch=$(git -C "$LOCAL_PATH" rev-parse --abbrev-ref HEAD)
        commit=$(git -C "$LOCAL_PATH" log -1 --pretty=format:'%h %s')
        dirty=$(git -C "$LOCAL_PATH" status --porcelain | wc -l | tr -d ' ')

        log_info "git 分支: ${C_BOLD}${branch}${C_RESET}"
        log_info "最新 commit: ${commit}"

        if [[ "$dirty" -gt 0 ]]; then
            log_warn "检测到 ${dirty} 个未提交改动"
            if [[ "$ENV" == "prod" ]] && [[ "$AUTO_YES" -ne 1 ]]; then
                read -r -p "${C_YELLOW}prod 部署强烈建议先提交。仍要继续? 输入 yes 确认: ${C_RESET}" reply
                [[ "$reply" == "yes" ]] || die "已取消"
            fi
        fi
    else
        log_warn "当前目录不是 git 仓库，跳过 git 检查"
    fi

    # 6. 端口 9876 防火墙提醒
    log_warn "请确认远端服务器 ${TARGET_SERVER} 的端口 ${SERVICE_PORT} 已在防火墙/安全组中放行"

    log_ok "预检通过"
}

# ================= Prod 二次确认 =================
confirm_prod() {
    [[ "$ENV" != "prod" ]] && return 0
    [[ "$AUTO_YES" -eq 1 ]] && { log_warn "已传 -y，跳过 prod 交互确认"; return 0; }

    cat <<EOF

${C_BOLD}${C_RED}========== 即将部署到生产环境 ==========${C_RESET}
  目标服务器:  ${PROD_SERVER}
  远端路径:    ${REMOTE_PATH}
  使用配置:    ${LOCAL_ENV_FILE}
  服务端口:    ${SERVICE_PORT}
  健康检查:    ${PROD_HEALTH_URL}
${C_BOLD}${C_RED}=========================================${C_RESET}

EOF
    read -r -p "请输入 ${C_BOLD}yes${C_RESET} 继续 (其它任何输入将取消): " reply
    [[ "$reply" == "yes" ]] || die "已取消 prod 部署"
}

# ================= 生成版本信息 =================
generate_git_version() {
    if git -C "$LOCAL_PATH" rev-parse --git-dir >/dev/null 2>&1; then
        local branch commit short_commit timestamp
        branch=$(git -C "$LOCAL_PATH" rev-parse --abbrev-ref HEAD)
        commit=$(git -C "$LOCAL_PATH" rev-parse HEAD)
        short_commit=$(git -C "$LOCAL_PATH" rev-parse --short HEAD)
        timestamp=$(date '+%Y-%m-%d %H:%M:%S')

        cat > "${LOCAL_PATH}${GIT_VERSION_FILE}" <<VEREOF
branch=${branch}
commit=${commit}
short_commit=${short_commit}
deploy_time=${timestamp}
deploy_env=${ENV}
VEREOF
        log_ok "版本信息已写入 ${GIT_VERSION_FILE}: ${branch} @ ${short_commit}"
    else
        log_warn "非 git 仓库，跳过版本信息生成"
    fi
}

# ================= 同步代码 =================
sync_code() {
    log_info "rsync 同步代码到 ${TARGET_SERVER}:${REMOTE_PATH} ..."
    # macOS 自带 rsync 2.6.9 不支持 --info=progress2，使用更通用的 --progress
    rsync -avz \
        --progress \
        "${RSYNC_EXCLUDES[@]}" \
        "$LOCAL_PATH" \
        "${TARGET_SERVER}:${REMOTE_PATH}/"
    log_ok "代码同步完成"
}

# ================= 远端部署 =================
remote_deploy() {
    log_info "远端执行部署 (env=${REMOTE_ENV_ARG}, skip_deps=${SKIP_DEPS}, port=${SERVICE_PORT}) ..."

    ssh "$TARGET_SERVER" \
        "REMOTE_PATH='${REMOTE_PATH}' REMOTE_ENV_ARG='${REMOTE_ENV_ARG}' SKIP_DEPS='${SKIP_DEPS}' SERVICE_PORT='${SERVICE_PORT}' CONDA_ENV_NAME='${CONDA_ENV_NAME}' bash -s" <<'REMOTE_EOF'
set -euo pipefail

cd "$REMOTE_PATH"

echo "[remote] cwd: $(pwd)"
echo "[remote] env arg: $REMOTE_ENV_ARG"
echo "[remote] service port: $SERVICE_PORT"

if [ -f .git_version ]; then
    echo "[remote] 部署版本信息:"
    cat .git_version | sed 's/^/  /'
fi

# ── a) Conda 环境处理 ──
# 用绝对路径调用 conda env 的 python/pip，避免 conda activate 在
# non-interactive shell 下行为不稳定。Stage/Prod 都以 root 登录，
# 但 conda 装在 /home/your-user/miniconda3 下。
CONDA_HOME="/home/your-user/miniconda3"
REMOTE_PY="${CONDA_HOME}/envs/${CONDA_ENV_NAME}/bin/python"
REMOTE_PIP="${CONDA_HOME}/envs/${CONDA_ENV_NAME}/bin/pip"

if [ ! -x "$REMOTE_PY" ]; then
    echo "[remote] ERROR: conda env python 不存在: $REMOTE_PY"
    echo "[remote] 请先在远端创建 env: conda create -n ${CONDA_ENV_NAME} python=3.12 -y"
    exit 1
fi
echo "[remote] python: $REMOTE_PY"
echo "[remote] python version: $($REMOTE_PY --version)"

# ── b) 安装依赖 ──
if [ "$SKIP_DEPS" != "1" ]; then
    echo "[remote] 安装/更新依赖..."
    "$REMOTE_PIP" install -q -r requirements.txt
else
    echo "[remote] 跳过依赖安装 (--skip-deps)"
fi

# ── c) 确定配置文件 ──
if [ "$REMOTE_ENV_ARG" = "dev" ]; then
    ENV_SRC="develop.env"
else
    ENV_SRC="production.env"
fi

if [ ! -f "$ENV_SRC" ]; then
    echo "[remote] ERROR: 配置文件不存在: $ENV_SRC"
    exit 1
fi
echo "[remote] 使用配置文件: ${ENV_SRC}"

# ── d) 重启服务 ──
# Test/Prod 均由 systemd 托管 (openai-agents.service)，unit 文件已配置
#       User=your-user / WorkingDirectory=$REMOTE_PATH / conda env 启动
# 早期 dev 服务器曾用 nohup 方式，但与 systemd unit 同端口会冲突
#       (nohup 进程占端口 → systemd Restart=always 永远 bind 失败 → 死循环)
#       现统一走 systemctl restart。
SERVICE_NAME="openai-agents"
UNIT_FILE="/etc/systemd/system/${SERVICE_NAME}.service"
echo "[remote] 通过 systemd 重启 ${SERVICE_NAME}..."

# 注意：不要用 `systemctl list-unit-files | grep -q` —— 在 set -o pipefail 下
# grep -q 匹配后立即退出会让 systemctl 收到 SIGPIPE，整个 pipeline 退出码非 0，
# 导致误判 unit 不存在。直接检查文件 + is-enabled 更可靠。
if [ ! -f "$UNIT_FILE" ]; then
    echo "[remote] ERROR: systemd unit 文件不存在: $UNIT_FILE"
    exit 1
fi
if ! systemctl is-enabled "$SERVICE_NAME" >/dev/null 2>&1; then
    echo "[remote] ERROR: ${SERVICE_NAME} 未 enable，请先 systemctl enable ${SERVICE_NAME}"
    exit 1
fi

systemctl restart "$SERVICE_NAME"
sleep 3

if systemctl is-active --quiet "$SERVICE_NAME"; then
    local_pid=$(systemctl show -p MainPID --value "$SERVICE_NAME")
    echo "[remote] ${SERVICE_NAME} 已启动 (active, PID=${local_pid})"
else
    echo "[remote] ERROR: ${SERVICE_NAME} 启动失败，最近日志："
    journalctl -u "$SERVICE_NAME" --no-pager -n 30 | sed 's/^/  /'
    tail -n 30 "${REMOTE_PATH}/run.log" 2>/dev/null | sed 's/^/  /'
    exit 1
fi

REMOTE_EOF

    log_ok "远端部署命令执行完成"
}

# ================= 健康检查 =================
health_check() {
    if [[ "$SKIP_HEALTH" -eq 1 ]]; then
        log_warn "已传 --skip-health，跳过健康检查"
        return 0
    fi

    log_info "等待服务启动 (sleep 5)..."
    sleep 5

    local max_attempts=5
    for ((i=1; i<=max_attempts; i++)); do
        if curl -fsS --max-time 5 "$HEALTH_URL" >/dev/null 2>&1; then
            log_ok "健康检查通过: ${HEALTH_URL}"
            return 0
        fi
        log_warn "第 ${i}/${max_attempts} 次健康检查失败，2s 后重试..."
        sleep 2
    done

    log_error "健康检查失败: ${HEALTH_URL}"
    log_error "请远端排查:"
    log_error "  ssh ${TARGET_SERVER}"
    log_error "  cd ${REMOTE_PATH}"
    log_error "  tail -n 200 run.log"
    exit 1
}

# ================= 主流程 =================
main() {
    log_info "目标环境: ${C_BOLD}${ENV_LABEL}${C_RESET} (${TARGET_SERVER})"

    preflight_checks
    confirm_prod
    generate_git_version
    sync_code
    remote_deploy
    health_check

    cat <<EOF

${C_BOLD}${C_GREEN}========== 部署成功 ==========${C_RESET}
  环境:        ${ENV_LABEL}
  服务器:      ${TARGET_SERVER}
  服务端口:    ${SERVICE_PORT}
  健康检查:    ${HEALTH_URL}
${C_BOLD}${C_GREEN}==============================${C_RESET}

EOF
}

main "$@"

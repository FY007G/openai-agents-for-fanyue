#!/bin/bash
# =====================================================================
# 拉取 traces.jsonl 并启动本地可视化
#
# 用法:
#   ./scripts/pull_traces.sh                        # 默认 test 环境，拉取+可视化
#   ./scripts/pull_traces.sh --env prod             # prod 环境，拉取+可视化
#   ./scripts/pull_traces.sh --env test --pull      # 仅拉取 test
#   ./scripts/pull_traces.sh --env prod --view      # 仅可视化 prod
#   ./scripts/pull_traces.sh --view                 # 默认 test，仅可视化
# =====================================================================
set -euo pipefail

# ================= 配置 =================
# --- test 环境 ---
TEST_SERVER="your-user@your-test-server"
TEST_REMOTE_TRACES="/home/your-user/code/openai_agents/traces.jsonl"

# --- prod 环境 (请替换为实际值) ---
PROD_SERVER="your-user@your-prod-server"          # e.g. your-user@1.2.3.4
PROD_REMOTE_TRACES="/home/your-user/code/openai_agents/traces.jsonl"

# --- 通用 ---
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VIEWER_PORT=9988

# ================= 颜色 =================
if [[ -t 1 ]] && [[ -z "${NO_COLOR:-}" ]]; then
    C_GREEN=$'\033[0;32m'
    C_BLUE=$'\033[0;34m'
    C_YELLOW=$'\033[0;33m'
    C_BOLD=$'\033[1m'
    C_RESET=$'\033[0m'
else
    C_GREEN=""; C_BLUE=""; C_YELLOW=""; C_BOLD=""; C_RESET=""
fi

log_info()  { printf "%s[INFO]%s %s\n" "$C_BLUE" "$C_RESET" "$*"; }
log_ok()    { printf "%s[ OK ]%s %s\n" "$C_GREEN" "$C_RESET" "$*"; }
log_warn()  { printf "%s[WARN]%s %s\n" "$C_YELLOW" "$C_RESET" "$*"; }

# ================= 参数解析 =================
ENV="test"
MODE="all"

while [[ $# -gt 0 ]]; do
    case "$1" in
        --env)
            if [[ -z "${2:-}" ]]; then
                echo "错误: --env 需要参数 (test|prod)"; exit 1
            fi
            case "$2" in
                test|prod) ENV="$2"; shift ;;
                *) echo "错误: 未知环境 '$2'，支持: test, prod"; exit 1 ;;
            esac
            ;;
        --pull) MODE="pull" ;;
        --view) MODE="view" ;;
        -h|--help)
            echo "用法: $0 [--env test|prod] [--pull|--view]"
            echo ""
            echo "  --env test|prod   选择环境 (默认: test)"
            echo "  --pull            仅拉取远端 traces.jsonl"
            echo "  --view            仅启动本地可视化"
            echo "  (无参数)          拉取 + 可视化"
            echo ""
            echo "示例:"
            echo "  $0                         # test: 拉取 + 可视化"
            echo "  $0 --env prod              # prod: 拉取 + 可视化"
            echo "  $0 --env prod --pull       # 仅拉取 prod traces"
            echo "  $0 --env test --view       # 仅可视化 test traces"
            exit 0
            ;;
        *) echo "未知参数: $1"; exit 1 ;;
    esac
    shift
done

# ================= 根据环境选择配置 =================
if [[ "$ENV" == "test" ]]; then
    SERVER="$TEST_SERVER"
    REMOTE_TRACES="$TEST_REMOTE_TRACES"
else
    SERVER="$PROD_SERVER"
    REMOTE_TRACES="$PROD_REMOTE_TRACES"
fi

LOCAL_TRACES_DIR="${PROJECT_DIR}/traces/${ENV}"
LOCAL_TRACES="${LOCAL_TRACES_DIR}/traces.jsonl"

# 校验占位符
if [[ "$SERVER" == PLACEHOLDER* ]] || [[ "$REMOTE_TRACES" == PLACEHOLDER* ]]; then
    log_warn "环境 '${ENV}' 的服务器配置尚未填写，请编辑脚本顶部 ${ENV^^}_SERVER / ${ENV^^}_REMOTE_TRACES"
    exit 1
fi

log_info "环境: ${C_BOLD}${ENV}${C_RESET}  |  服务器: ${SERVER}"

# ================= 拉取 =================
do_pull() {
    log_info "从 ${SERVER} 拉取 traces.jsonl ..."
    log_info "远端路径: ${REMOTE_TRACES}"
    log_info "本地路径: ${LOCAL_TRACES}"

    # 检查远端文件是否存在并获取大小
    remote_size=$(ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new \
        "$SERVER" "stat -c '%s' ${REMOTE_TRACES} 2>/dev/null" || echo "0")

    if [[ "$remote_size" == "0" ]]; then
        echo "远端 traces.jsonl 不存在或为空，请确认服务端已配置 TRACE_JSONL_PATH"
        exit 1
    fi

    remote_mb=$((remote_size / 1024 / 1024))
    log_info "远端文件大小: ${remote_mb}MB"

    # 确保本地目录存在
    mkdir -p "${LOCAL_TRACES_DIR}"

    rsync -az --progress --partial --append \
        -e "ssh -o ConnectTimeout=10 -o StrictHostKeyChecking=accept-new" \
        "${SERVER}:${REMOTE_TRACES}" "${LOCAL_TRACES}"

    local_lines=$(wc -l < "${LOCAL_TRACES}" | tr -d ' ')
    log_ok "拉取完成: ${local_lines} 条 trace 记录 → ${LOCAL_TRACES}"
}

# ================= 可视化 =================
do_view() {
    if [[ ! -f "${LOCAL_TRACES}" ]]; then
        echo "本地 traces.jsonl 不存在: ${LOCAL_TRACES}"
        echo "请先运行: $0 --env ${ENV} --pull"
        exit 1
    fi

    local_lines=$(wc -l < "${LOCAL_TRACES}" | tr -d ' ')
    log_info "本地 traces.jsonl [${ENV}]: ${local_lines} 条记录"

    # 检查端口是否已占用
    if lsof -i :${VIEWER_PORT} >/dev/null 2>&1; then
        log_info "端口 ${VIEWER_PORT} 已被占用，尝试停止旧进程..."
        lsof -t -i :${VIEWER_PORT} | xargs kill 2>/dev/null || true
        sleep 1
    fi

    export TRACE_JSONL_PATH="${LOCAL_TRACES}"
    export TRACE_VIEWER_PORT=${VIEWER_PORT}

    log_info "启动 Trace Viewer [${ENV}]: http://localhost:${VIEWER_PORT}"
    log_info "按 Ctrl+C 停止"

    cd "${PROJECT_DIR}"
    python -m src.trace_viewer.server
}

# ================= 执行 =================
if [[ "$MODE" == "pull" || "$MODE" == "all" ]]; then
    do_pull
fi

if [[ "$MODE" == "view" || "$MODE" == "all" ]]; then
    do_view
fi

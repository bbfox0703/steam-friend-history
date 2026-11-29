# Stage 0: fallback 時區來源（含 tzdata）
FROM python:3.13-slim-trixie AS tzfallback

ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Taipei

RUN apt-get update && \
    apt-get install -y tzdata && \
    echo "Asia/Taipei" > /etc/timezone && \
    ln -snf /usr/share/zoneinfo/Asia/Taipei /etc/localtime && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# Stage 1: 主建置階段
FROM python:3.13-slim-trixie

# --- 基本環境設定 ---
ENV DEBIAN_FRONTEND=noninteractive
ENV TZ=Asia/Taipei
WORKDIR /app

# --- 嘗試使用主機掛載時區，否則 fallback copy ---
COPY --from=tzfallback /etc/timezone /etc/timezone
COPY --from=tzfallback /etc/localtime /etc/localtime

# --- 安裝必要套件 ---
RUN apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y cron curl supervisor logrotate procps tzdata jq zip sqlite3 && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

# --- 安裝 Python 套件 ---
# 依賴由 pyproject.toml / uv.lock 管理，用 uv 依鎖定版本裝進系統 Python。
# 不建 venv：cron script 使用固定路徑 /usr/local/bin/python3。uv 只在此步驟掛載，不留在 image 內。
COPY pyproject.toml uv.lock ./
RUN --mount=from=ghcr.io/astral-sh/uv:0.13.10,source=/uv,target=/usr/local/bin/uv \
    set -e; \
    export UV_PYTHON=/usr/local/bin/python3 UV_PYTHON_DOWNLOADS=never; \
    uv export --locked --no-dev --no-emit-project -o /tmp/requirements.txt > /dev/null; \
    uv pip install --system --no-cache -r /tmp/requirements.txt; \
    rm /tmp/requirements.txt

# --- 恢復互動模式（可選）---
ENV DEBIAN_FRONTEND=dialog

# --- 複製專案與設定檔 ---
COPY . .

# --- 確保 utils 是 Python 模組 ---
RUN touch /app/utils/__init__.py

# --- shell script 與 cron 設定 ---
COPY cronjob /app/cronjob
RUN chmod +x /app/cronjob/*.sh

COPY logrotate/steam-friend-logs /etc/logrotate.d/steam-friend-logs
RUN chmod 0644 /app/cronjob/steam-friend-cron && \
    cp /app/cronjob/steam-friend-cron /etc/cron.d/steam-friend-cron

# --- Supervisor 啟動配置 ---
COPY supervisord.conf /etc/supervisor/conf.d/supervisord.conf

# --- 容器啟動入口 ---
CMD ["/usr/bin/supervisord"]

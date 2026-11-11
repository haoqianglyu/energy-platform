# 一个镜像，四个进程（simulator / collector / ingest / api），靠 compose 的 command 区分
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY newco ./newco
COPY config ./config
COPY tests ./tests
# 非 root 运行；/data 给 collector 存会话状态（命名卷会继承这里的属主）
RUN useradd -u 10001 -m app && mkdir -p /data && chown app:app /data
USER app

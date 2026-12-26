# 基础镜像源：原来用 docker.1ms.run，服务器上拉取 30MB 层长时间 0B/超时（部署卡在
# build 第一步）。换成和 mysql 同源的 daocloud 镜像；仍可用 build-arg PYTHON_IMAGE 覆盖。
ARG PYTHON_IMAGE=docker.m.daocloud.io/library/python:3.12-slim
FROM ${PYTHON_IMAGE}

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TZ=Asia/Shanghai \
    DEBIAN_FRONTEND=noninteractive \
    QT_QPA_PLATFORM=offscreen

# fonts-wqy-microhei：标签渲染（订单码/机台码/物料码）要画中文，slim 镜像里
# 一个中文字体都没有，缺了会让三个标签接口全部 500。
# freecad：AI 出程序与本地 skill 执行保持一致需要它（STEP 特征核销 chk_cover、
# 高度场目标遗漏/过切比对、三视图轴测 HLR 线框、STEP 体积复核）；装不上不阻断构建，
# 届时 skill 会自动降级跳过这些依赖 FreeCAD 的检查。
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' \
        /etc/apt/sources.list.d/debian.sources 2>/dev/null || true \
    && apt-get update \
    && apt-get install -y --no-install-recommends gcc \
    && (apt-get install -y --no-install-recommends fonts-wqy-microhei fonts-wqy-zenhei \
        || echo "WARN: wqy 字体安装失败，标签/视图渲染将缺中文字体") \
    && (apt-get install -y --no-install-recommends freecad \
        || apt-get install -y --no-install-recommends freecad-python3 \
        || echo "WARN: freecad 安装失败，AI 出程序将跳过 STEP 特征核销/遗漏比对且三视图轴测留空") \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*


COPY requirements.txt .
RUN pip install --no-cache-dir -i https://mirrors.aliyun.com/pypi/simple/ -r requirements.txt

COPY . .

EXPOSE 8000

CMD ["gunicorn", "app.main:app", \
     "--worker-class", "uvicorn.workers.UvicornWorker", \
     "--workers", "4", \
     "--bind", "0.0.0.0:8000", \
     "--access-logfile", "-", \
     "--error-logfile", "-"]

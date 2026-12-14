# 在容器里运行 mini-agent

mini-agent 没有沙箱：模型运行的命令以你的权限执行（见
[security.md](security.md)）。当你处理**不受信任的仓库**，或希望某个任务**无人值守**
运行时，请把边界放在 mini-agent 本身外面。一个"只能看到你的项目、且拥有自己独立
home"的容器是最简单的做法。

**能带来什么**：命令只能改动你挂载进去的项目目录，读不到你的 home 目录、SSH key、
云凭证或其它仓库。
**不能带来什么**：容器仍要联网（否则访问不到模型），所以挂载目录里的任何内容都可
能被发出去；模型写进目录的东西（包括 `.git/hooks`、`.git/config`）在你在宿主机上
再次运行前请先审阅。

## 镜像

把下面保存为某个空目录里的 `Dockerfile`：

```dockerfile
FROM python:3.13-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends git curl ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# 从本地源码或 GitHub 构建；--build-arg SPEC=<path or URL> 可替换来源
ARG SPEC=.
COPY . /opt/mini-agent
RUN pip install --no-cache-dir "/opt/mini-agent[web]"

# mini-agent 自己的 home（会话、配置）放卷里，不落在宿主机 home
ENV MINI_AGENT_HOME=/mini-home
RUN mkdir -p /mini-home /work && chmod 700 /mini-home && chmod 777 /work
WORKDIR /work
ENTRYPOINT ["mini-agent-web", "--host", "0.0.0.0", "--db", "/mini-home/sessions.db"]
```

> 容器内监听 `0.0.0.0` 只是为了把端口通过 `-p` 映射出来；请务必用
> `-p 127.0.0.1:8000:8000` 只绑定宿主机回环，**不要** `-p 8000:8000` 暴露到公网。
> 待「Web 一次性 token 鉴权」（security.md 第 2 条）落地后，再按需放宽。

## 构建与运行

```bash
docker build -t mini-agent .

# 用环境变量传密钥（推荐），只挂项目目录与独立的 home 卷
docker run --rm -it \
  -p 127.0.0.1:8000:8000 \
  -v "$PWD":/work \
  -v mini-home:/mini-home \
  -e DEEPSEEK_API_KEY \
  mini-agent
```

- **文件属主（Linux）**：容器以 root 运行，生成的文件归 root。可加
  `--user "$(id -u):$(id -g)" -e HOME=/tmp` 以你的身份运行（同一卷要一直用同一
  身份，否则会写不进去）。
- **提交与推送**：容器里没有 SSH key / git 凭证，模型能 `commit` 但不能 `push`；
  在你审阅之后从宿主机 push。
- **不要挂载**：`~/.ssh`、`/var/run/docker.sock`、SSH agent socket，以及你的整个
  home 目录——每一个都会把容器"拿走的东西"还回去。
- **端口**：容器内 `mini-agent-web` 监听的是容器自己的地址；在你的浏览器里请通过
  `-p 127.0.0.1:8000:8000` 映射后在 `http://127.0.0.1:8000` 访问。

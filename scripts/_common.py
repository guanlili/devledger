"""共享工具：限流感知的 gh 调用、Project 分页读取与值归一（scripts/ 内各脚本公用）。

读操作根据限流响应退避，写操作失败后由调用方读回。
"""
import json
import subprocess
import time

# 看板字段名：6 个自定义字段（new-project.sh 建）加系统字段 Status；交付轮次为休眠扩展。
# 各脚本一律引用常量，避免手写字面量漂移（与 new-project.sh 的一致性由单测锁定）。
FIELD_STATUS = "Status"
FIELD_TYPE = "类型"
FIELD_SOURCE = "来源"
FIELD_REQUESTER = "需求人"
FIELD_HOURS = "工时(h)"
FIELD_START = "开始"
FIELD_END = "结束"
FIELD_ROUND = "交付轮次"


def retry_delay(status, headers, error, attempt):
    """返回下一次读取前等待的秒数，None 表示立即返回错误。"""
    error = error.lower()
    rate_limited = (status == 429 or "rate limit" in error
                    or (status == 403 and (headers.get("x-ratelimit-remaining") == "0"
                                           or "retry-after" in headers)))
    if rate_limited:
        retry_after = headers.get("retry-after", "")
        reset = headers.get("x-ratelimit-reset", "")
        if retry_after.isdecimal():
            return int(retry_after)
        if headers.get("x-ratelimit-remaining") == "0" and reset.isdecimal():
            return max(0, int(reset) - time.time() + 1)
        return 60 * 2 ** attempt
    if status in (408, 500, 502, 503, 504) or error == "timeout":
        return 15 * (attempt + 1)
    if any(message in error for message in ("connection reset", "connection refused", "i/o timeout", "tls handshake timeout")):
        return 15 * (attempt + 1)
    return None


def split_response(out):
    """拆分 gh api --include 输出 → (状态码, 响应头, 正文)。

    兼容 \\r\\n 行尾；代理（HTTPS_PROXY）可能前置一段 `HTTP/1.1 200 Connection established`，
    以最后一段 HTTP/ 响应头为准，其后全部视为正文。
    """
    blocks = out.replace("\r\n", "\n").replace("\r", "\n").split("\n\n")
    index = 0
    while index + 1 < len(blocks) and blocks[index].startswith("HTTP/"):
        index += 1
    if index == 0:
        return None, {}, out
    status_line, *lines = blocks[index - 1].split("\n")
    headers = {}
    for line in lines:
        key, _, value = line.partition(":")
        headers[key.lower().strip()] = value.strip()
    try:
        status = int(status_line.split()[1])
    except (IndexError, ValueError):
        status = None
    return status, headers, "\n\n".join(blocks[index:])


def run(args, retries=5, timeout=180, pace=0):
    """读取可按响应退避。写入调用应传 retries=1，失败后读回再决定是否补写。"""
    include = args[:2] == ["gh", "api"] and "--paginate" not in args and "--jq" not in args
    command = [*args[:2], "--include", *args[2:]] if include else args
    for attempt in range(retries):
        status, headers = None, {}
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
            rc, out, err = result.returncode, result.stdout, result.stderr.strip()
        except subprocess.TimeoutExpired:
            rc, out, err = 1, "", "timeout"
        if include and out.startswith("HTTP/"):
            status, headers, out = split_response(out)
        if rc == 0:
            if pace:
                time.sleep(pace)
            return rc, out.strip(), err
        delay = retry_delay(status, headers, err, attempt)
        if delay is None or attempt + 1 == retries:
            return rc, out.strip(), err
        time.sleep(delay)
    return 1, "", "重试次数必须大于 0"


# fieldValues 取 30：条目带 6 个自定义字段加 Title 等系统字段，first: 20 会静默截断
PROJECT_ITEMS_QUERY = """query($cursor: String) { viewer { projectV2(number: %d) { title items(first: 100, after: $cursor) {
  pageInfo { hasNextPage endCursor }
  nodes { content { ... on Issue { number title url state } }
    fieldValues(first: 30) { nodes {
      ... on ProjectV2ItemFieldTextValue { text field { ... on ProjectV2FieldCommon { name } } }
      ... on ProjectV2ItemFieldNumberValue { number field { ... on ProjectV2FieldCommon { name } } }
      ... on ProjectV2ItemFieldDateValue { date field { ... on ProjectV2FieldCommon { name } } }
      ... on ProjectV2ItemFieldSingleSelectValue { name field { ... on ProjectV2FieldCommon { name } } }
    } } }
} } } }"""


def read_project(number, retries=5):
    """GraphQL 分页读取用户级 Project 的全部 issue 条目（export / reconcile / fill-field 共用）。

    返回 {"title": 项目名, "items": [{"number", "title", "url", "state", "fields": {字段名: 值}}]}，
    只含带 URL 的条目。读取失败或 Project 不存在时抛 RuntimeError，原因可直接展示给用户。
    """
    items, cursor = [], None
    while True:
        args = ["gh", "api", "graphql", "-f", f"query={PROJECT_ITEMS_QUERY % number}"]
        if cursor:
            args += ["-f", f"cursor={cursor}"]
        rc, out, err = run(args, retries=retries)
        if rc != 0:
            raise RuntimeError(f"gh api graphql 失败：{err[:200]}")
        try:
            project = json.loads(out)["data"]["viewer"]["projectV2"]
            page = project["items"]
        except (KeyError, TypeError, ValueError):
            raise RuntimeError(f"读取 Project #{number} 失败，请检查项目编号和访问权限") from None
        for node in page["nodes"]:
            content = node.get("content") or {}
            if not content.get("url"):
                continue
            fields = {}
            for value in (node.get("fieldValues") or {}).get("nodes", []):
                name = (value.get("field") or {}).get("name")
                if name and name not in fields:
                    fields[name] = value.get("text", value.get("name", value.get("number", value.get("date"))))
            items.append({"number": content.get("number"), "title": content.get("title", ""),
                          "url": content["url"], "state": content.get("state"), "fields": fields})
        if not page["pageInfo"]["hasNextPage"]:
            return {"title": project["title"], "items": items}
        cursor = page["pageInfo"]["endCursor"]


def norm(v):
    """字段值归一：数字与数字字符串等价，其余按去空白字符串比较（与 read 侧归一规则一致）。"""
    if v is None:
        return None
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        f = float(v)
        return str(int(f)) if f.is_integer() else str(f)
    s = str(v).strip()
    try:
        f = float(s)
        return str(int(f)) if f.is_integer() else str(f)
    except ValueError:
        return s

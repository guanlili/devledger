"""单测夹具：替身 gh api graphql 的响应正文，以及内存版 GitHub Contents API。"""
import base64
import hashlib
import json
from urllib.parse import quote, unquote


def page(has_next, cursor, nodes, title="看板"):
    """一段 gh api graphql 响应正文；title=None 表示 projectV2 为 null。"""
    project = None if title is None else {
        "title": title,
        "items": {"pageInfo": {"hasNextPage": has_next, "endCursor": cursor}, "nodes": nodes},
    }
    return json.dumps({"data": {"viewer": {"projectV2": project}}}, ensure_ascii=False)


def node(number, **values):
    """一个 issue 条目；values 形如 Status={"name": "已完成"}、工时(h)={"number": 0}。"""
    return {"content": {"number": number, "title": f"issue {number}",
                        "url": f"https://github.com/a/r/issues/{number}", "state": "OPEN"},
            "fieldValues": {"nodes": [dict({"field": {"name": name}}, **value) for name, value in values.items()]}}


class FakeContents:
    """内存版 Contents API：files 为 {仓库内路径: 内容}，puts 记录每次写入的 (路径, 字段)。"""

    def __init__(self, files):
        self.files = dict(files)
        self.puts = []

    def __call__(self, path, method="GET", fields=None):
        name = unquote(path.removeprefix("repos/a/r/contents/"))
        if method == "GET":
            if name not in self.files:
                return 1, "", "gh: Not Found (HTTP 404)"
            body = self.files[name].encode()
            digest = hashlib.sha1(body).hexdigest()
            return 0, json.dumps({"content": base64.b64encode(body).decode(), "sha": digest}), ""
        self.puts.append((name, dict(fields or {})))
        self.files[name] = base64.b64decode(fields["content"]).decode()
        return 0, json.dumps({"content": {"sha": "new", "path": quote(name)}}), ""

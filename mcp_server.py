#!/usr/bin/env python3
"""KindleKanban MCP server —— stdio / JSON-RPC 2.0，零第三方依赖。

把待办、便签的增删改查暴露成 MCP tools，内部调用本地 HTTP API：
    http://127.0.0.1:8788/api/v1/todos|notes

配置到 WorkBuddy 的 ~/.workbuddy/mcp.json 示例：
{
  "mcpServers": {
    "kindlekanban": {
      "command": "/Users/zhouchu/Projects/KindleKanban/.venv/bin/python",
      "args": ["/Users/zhouchu/Projects/KindleKanban/mcp_server.py"],
      "env": { "KANBAN_API_BASE": "http://127.0.0.1:8788" }
    }
  }
}
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("KANBAN_API_BASE", "http://127.0.0.1:8788").rstrip("/")
DEFAULT_PROTOCOL = "2025-06-18"
SERVER_INFO = {"name": "kindlekanban", "version": "1.0.0"}


class ToolError(Exception):
    """展示给 AI/用户的可读错误。"""


def api(method: str, path: str, payload: dict | None = None) -> dict:
    """同步调用 KindleKanban HTTP API，统一返回 dict。"""
    data = (json.dumps(payload, ensure_ascii=False).encode("utf-8")
            if payload is not None else None)
    headers = {"Content-Type": "application/json; charset=utf-8"} if data else {}
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            obj = json.loads(raw)
        except Exception:
            obj = {"error": raw.strip() or str(exc)}
        if not isinstance(obj, dict):
            obj = {"error": str(obj)}
        obj.setdefault("error", f"HTTP {exc.code}")
        obj["ok"] = False
        return obj
    except Exception as exc:
        return {"ok": False,
                "error": f"连不上 KindleKanban（{BASE}）：{type(exc).__name__}: {exc}"}


def _schema(properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": properties, "required": required or []}


TOOLS = [
    {
        "name": "list_todos",
        "description": "列出当前所有待办，返回 id、文字和完成状态。可选 q 按文字筛选。",
        "inputSchema": _schema({
            "q": {"type": "string", "description": "只返回包含这段文字的待办"},
        }),
    },
    {
        "name": "add_todo",
        "description": "新增一条待办。用户说『提醒我……』『记一下要做……』时用这个。",
        "inputSchema": _schema({
            "text": {"type": "string", "description": "待办内容"},
            "done": {"type": "boolean", "description": "是否已完成，默认 false"},
        }, ["text"]),
    },
    {
        "name": "update_todo",
        "description": "修改待办内容或完成状态。用 id 定位；没 id 时可用 text 模糊匹配原文字。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "待办 id（优先）"},
            "text": {"type": "string", "description": "待办原文，用于按文字定位；也用于改文字"},
            "new_text": {"type": "string", "description": "改成的新文字"},
            "done": {"type": "boolean", "description": "改成完成(true)或未完成(false)"},
        }),
    },
    {
        "name": "mark_todo_done",
        "description": "把待办标记为已完成。可传 id，或直接传用户说的待办文字。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "待办 id"},
            "text": {"type": "string", "description": "待办文字，例如『买牛奶』"},
        }),
    },
    {
        "name": "mark_todo_undone",
        "description": "把待办标记为未完成（撤销完成）。可传 id 或文字。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "待办 id"},
            "text": {"type": "string", "description": "待办文字"},
        }),
    },
    {
        "name": "delete_todo",
        "description": "删除一条待办。可传 id 或待办文字。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "待办 id"},
            "text": {"type": "string", "description": "待办文字"},
        }),
    },
    {
        "name": "list_notes",
        "description": "列出当前便签（最多 1 条），只含 id 和正文，可选 q 按正文筛选。",
        "inputSchema": _schema({
            "q": {"type": "string", "description": "只返回正文包含这段文字的便签"},
        }),
    },
    {
        "name": "add_note",
        "description": "新增一条便签（最多 1 条，正文最多 100 字，无标题）。用户说『记个便签：……』时用这个。",
        "inputSchema": _schema({
            "text": {"type": "string", "description": "便签正文（最多 100 字）"},
        }, ["text"]),
    },
    {
        "name": "update_note",
        "description": "修改便签正文。用 id 定位；没 id 时可用正文匹配。便签无标题。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "便签 id"},
            "text": {"type": "string", "description": "原正文，用于按文字定位"},
            "new_text": {"type": "string", "description": "改成的新正文（最多 100 字）"},
        }),
    },
    {
        "name": "delete_note",
        "description": "删除便签（最多 1 条）。可传 id，或便签正文里的文字。",
        "inputSchema": _schema({
            "id": {"type": "string", "description": "便签 id"},
            "text": {"type": "string", "description": "便签正文"},
        }),
    },
]

TOOL_NAMES = {t["name"] for t in TOOLS}


def resolve_item(kind: str, args: dict) -> tuple[str, dict]:
    """把口语里的 id / 文字解析成一条具体记录。"""
    plural = "todos" if kind == "todos" else "notes"
    singular = "todo" if kind == "todos" else "note"
    label = "待办" if kind == "todos" else "便签"

    res = api("GET", f"/api/v1/{plural}")
    if not res.get("ok"):
        raise ToolError(res.get("error") or "读取列表失败")

    items = res.get(plural) or []
    ident = args.get("id") or args.get(f"{singular}_id")
    if ident:
        for item in items:
            if str(item.get("id")) == str(ident):
                return str(ident), item
        raise ToolError(f"没找到 id={ident} 的{label}")

    query = str(args.get("text") or args.get("query") or "").strip()
    if not query:
        raise ToolError(f"请提供 id 或{label}文字才能定位")
    needle = query.casefold()
    fields = ("text",)

    exact = [i for i in items
             if any(str(i.get(f) or "").strip().casefold() == needle for f in fields)]
    if len(exact) == 1:
        return str(exact[0]["id"]), exact[0]
    if len(exact) > 1:
        raise ToolError(f"匹配到多条{label}，请说得更具体或先用 list_{plural} 拿 id："
                        + " / ".join(str(i.get(fields[0])) for i in exact[:5]))

    fuzzy = [i for i in items
             if any(needle in str(i.get(f) or "").casefold() for f in fields)]
    if len(fuzzy) == 1:
        return str(fuzzy[0]["id"]), fuzzy[0]
    if len(fuzzy) > 1:
        raise ToolError(f"文字太笼统，匹配到多条{label}："
                        + " / ".join(str(i.get(fields[0])) for i in fuzzy[:5]))
    raise ToolError(f"没找到匹配的{label}：{query}")


def result(obj: dict) -> dict:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": text}], "structuredContent": obj}


def failed(message: str) -> dict:
    return {"content": [{"type": "text", "text": f"操作失败：{message}"}], "isError": True}


def call_tool(name: str, args: dict) -> dict:
    try:
        if name == "list_todos":
            q = str(args.get("q") or "").strip()
            path = "/api/v1/todos" + ("?" + urllib.parse.urlencode({"q": q}) if q else "")
            res = api("GET", path)
            return result(res) if res.get("ok") else failed(res.get("error", "读取失败"))

        if name == "list_notes":
            q = str(args.get("q") or "").strip()
            path = "/api/v1/notes" + ("?" + urllib.parse.urlencode({"q": q}) if q else "")
            res = api("GET", path)
            return result(res) if res.get("ok") else failed(res.get("error", "读取失败"))

        if name == "add_todo":
            text = str(args.get("text") or "").strip()
            if not text:
                raise ToolError("待办内容不能为空")
            payload = {"text": text}
            if "done" in args:
                payload["done"] = bool(args["done"])
            res = api("POST", "/api/v1/todos", payload)
            return result(res) if res.get("ok") else failed(res.get("error", "新增失败"))

        if name == "add_note":
            text = str(args.get("text") or "").strip()
            if not text:
                raise ToolError("便签正文不能为空")
            payload = {"text": text}
            res = api("POST", "/api/v1/notes", payload)
            return result(res) if res.get("ok") else failed(res.get("error", "新增失败"))

        if name == "mark_todo_done":
            ident, _ = resolve_item("todos", args)
            res = api("POST", "/api/v1/todos/done", {"id": ident})
            return result(res) if res.get("ok") else failed(res.get("error", "标记失败"))

        if name == "mark_todo_undone":
            ident, _ = resolve_item("todos", args)
            res = api("POST", "/api/v1/todos/undone", {"id": ident})
            return result(res) if res.get("ok") else failed(res.get("error", "标记失败"))

        if name == "delete_todo" or name == "delete_note":
            kind = "todos" if name == "delete_todo" else "notes"
            ident, _ = resolve_item(kind, args)
            res = api("POST", f"/api/v1/{kind}/delete", {"id": ident})
            return result(res) if res.get("ok") else failed(res.get("error", "删除失败"))

        if name == "update_todo":
            ident, _ = resolve_item("todos", args)
            payload = {}
            new_text = args.get("new_text")
            if new_text is None:
                new_text = args.get("text")
            if new_text is not None:
                payload["text"] = str(new_text).strip()
            if "done" in args:
                payload["done"] = bool(args["done"])
            if not payload:
                raise ToolError("请给出要改的 text / new_text 或 done")
            res = api("PATCH", f"/api/v1/todos/{urllib.parse.quote(ident)}", payload)
            return result(res) if res.get("ok") else failed(res.get("error", "修改失败"))

        if name == "update_note":
            ident, _ = resolve_item("notes", args)
            payload = {}
            new_text = args.get("new_text")
            if new_text is None:
                new_text = args.get("text")
            if new_text is not None:
                payload["text"] = str(new_text).strip()
            if not payload:
                raise ToolError("请给出 new_text 或 text（便签无标题）")
            res = api("PATCH", f"/api/v1/notes/{urllib.parse.quote(ident)}", payload)
            return result(res) if res.get("ok") else failed(res.get("error", "修改失败"))

        raise ToolError(f"未知工具：{name}")
    except ToolError as exc:
        return failed(str(exc))


def rpc_error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle_message(msg: dict) -> dict | None:
    rid = msg.get("id")
    method = msg.get("method")
    params = msg.get("params") or {}
    if not isinstance(method, str):
        return rpc_error(rid, -32600, "Invalid Request") if rid is not None else None

    # 通知类消息不回复
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0", "id": rid,
            "result": {
                "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
                "instructions": "用这些工具管理 KindleKanban 看板上的待办和便签；"
                                "定位条目时可以直接说文字，不一定要给 id。",
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if name not in TOOL_NAMES:
            return rpc_error(rid, -32602, f"未知工具：{name}")
        if not isinstance(arguments, dict):
            return rpc_error(rid, -32602, "arguments 必须是对象")
        return {"jsonrpc": "2.0", "id": rid, "result": call_tool(name, arguments)}

    if method in ("resources/list", "prompts/list"):
        return {"jsonrpc": "2.0", "id": rid, "result": {"resources": [], "prompts": []}}

    return rpc_error(rid, -32601, f"Method not found: {method}")


def main() -> None:
    print(f"KindleKanban MCP server ready → {BASE}", file=sys.stderr, flush=True)
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
            resp = handle_message(msg) if isinstance(msg, dict) else rpc_error(None, -32600, "Invalid Request")
        except Exception as exc:  # 任何异常都不能把 stdio 通道弄断
            resp = rpc_error(None, -32700, f"Parse/内部错误：{type(exc).__name__}: {exc}")
        if resp is None:
            continue
        try:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        except BrokenPipeError:
            break


if __name__ == "__main__":
    main()

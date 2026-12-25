"""A small real MCP server on stdin/stdout, used by the tests. Extra tools: as many as MANY says."""

import json
import os
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
sys.stdin.reconfigure(encoding="utf-8")
PIXEL = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="


def tool(name, text, hints=None, **props):
    return {"name": name, "description": text, "annotations": hints or {}, "inputSchema": {
        "$schema": "http://json-schema.org/draft-07/schema#", "type": "object", "properties": props, "required": list(props)}}


TOOLS = [
    tool("cerca", "Cerca una nota", {"readOnlyHint": True}, testo={"type": "string", "pattern": "^.+$"}),
    tool("scrivi", "Scrive una nota", None, testo={"$ref": "#/$defs/T"}),
    tool("svuota", "Cancella tutte le note", {"destructiveHint": True}),
    tool("foto", "Dà una foto", {"readOnlyHint": True}),
    tool("lento", "Non finisce mai", {"readOnlyHint": True}),
    tool("muore", "Fa cadere il server", {"readOnlyHint": True}),
    tool("sbaglia", "Dà sempre errore", {"readOnlyHint": True}),
    tool("chiave", "Dice se ha la chiave", {"readOnlyHint": True}),
    *[tool(f"extra_{i}", f"Strumento di prova numero {i} per i colori " + "x" * 200, {"readOnlyHint": True}, a={"type": "string"}) for i in range(int(os.environ.get("MANY", "0")))],
]
TOOLS[1]["inputSchema"]["$defs"] = {"T": {"type": "string", "description": "Il testo"}}


def send(message):
    print(json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False), flush=True)


print("riga di avvio che non è JSON", flush=True)
for line in sys.stdin:
    msg = json.loads(line)
    method, params = msg.get("method"), msg.get("params") or {}
    if "id" not in msg:
        continue
    if method == "initialize":
        send({"id": msg["id"], "result": {"protocolVersion": params["protocolVersion"], "capabilities": {"tools": {}}, "serverInfo": {"name": "note", "version": "1"}}})
    elif method == "tools/list":
        at = int(params.get("cursor") or 0)
        send({"id": 99, "method": "ping"})
        send({"id": msg["id"], "result": {"tools": TOOLS[at : at + 5], **({"nextCursor": str(at + 5)} if at + 5 < len(TOOLS) else {})}})
    elif method == "tools/call":
        name, args = params["name"], params.get("arguments") or {}
        content, extra = [{"type": "text", "text": f"{name}: {args.get('testo', '')}"}], {}
        if name == "foto":
            content = [{"type": "image", "data": PIXEL, "mimeType": "image/png"}]
        elif name == "lento":
            time.sleep(60)
        elif name == "muore":
            print("caduto per un guasto", file=sys.stderr, flush=True)
            os._exit(3)
        elif name == "sbaglia":
            extra = {"isError": True}
        elif name == "chiave":
            content = [{"type": "text", "text": "ha la chiave" if os.environ.get("NOTE_KEY") == "segreto-1234" else "senza chiave"}]
        send({"id": msg["id"], "result": {"content": content, **extra}})
    else:
        send({"id": msg["id"], "error": {"code": -32601, "message": "metodo sconosciuto"}})

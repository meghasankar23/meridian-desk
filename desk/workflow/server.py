from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from urllib.parse import urlparse

from desk.workflow.refund_graph import apply_human_decision
from desk.workflow.store import WorkflowStore, format_timeline


class WorkflowApprovalHandler(BaseHTTPRequestHandler):
    store = WorkflowStore()

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, indent=2, default=str).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 2 and parts[0] == "workflows":
            try:
                run = self.store.get_run(parts[1])
                self._send_json(200, run)
            except KeyError as e:
                self._send_json(404, {"error": str(e)})
            return
        if len(parts) == 3 and parts[0] == "workflows" and parts[2] == "timeline":
            try:
                tl = format_timeline(self.store, parts[1])
                self._send_json(200, {"run_id": parts[1], "timeline": tl})
            except KeyError as e:
                self._send_json(404, {"error": str(e)})
            return
        self._send_json(404, {"error": "Not found"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        parts = [p for p in parsed.path.split("/") if p]
        if len(parts) == 3 and parts[0] == "workflows" and parts[2] == "decision":
            run_id = parts[1]
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
            try:
                data = json.loads(raw)
                res = apply_human_decision(
                    run_id=run_id,
                    action=data["action"],
                    edited_amount_inr=data.get("amount"),
                    approver=data.get("approver", "HTTP Approver"),
                    reason=data.get("reason", ""),
                    store=self.store,
                )
                self._send_json(200, res)
            except (KeyError, ValueError, json.JSONDecodeError) as e:
                self._send_json(400, {"error": str(e)})
            return
        self._send_json(404, {"error": "Not found"})


def serve_approval_api(host: str = "127.0.0.1", port: int = 8780) -> None:
    server = HTTPServer((host, port), WorkflowApprovalHandler)
    print(f"[Workflow Approval API] Listening on http://{host}:{port} (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Workflow Approval API] Stopped.")
        server.server_close()

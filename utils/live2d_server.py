"""Live2D 静态资源服务器。"""
import http.server
import json
import socketserver
from pathlib import Path
from urllib.parse import urlsplit

from utils.live_history import recent


class ThreadedStaticServer(socketserver.ThreadingTCPServer):
    """浏览器会并行请求动作、纹理和模型资源，必须并发处理连接。"""

    allow_reuse_address = True
    daemon_threads = True
    # 模型启动时会并行请求数十份动作、表情和纹理文件。
    request_queue_size = 128


class StageHandler(http.server.SimpleHTTPRequestHandler):
    def send_head(self):
        if Path(self.translate_path(self.path)).name.lower().startswith("live-dialogue.db"):
            self.send_error(404)
            return None
        return super().send_head()

    def do_GET(self):
        if urlsplit(self.path).path != "/live-dialogue":
            return super().do_GET()
        body = json.dumps(recent(limit=4, public=True), ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def create_live2d_server(port):
    return ThreadedStaticServer(("127.0.0.1", port), StageHandler)

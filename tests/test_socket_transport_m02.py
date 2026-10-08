"""A real local TCP transfer with redirects, cookie auth, truncation and resume.

This is a protocol integration test, NOT ASF internet integration. The transport
rewrite is confined to this test file; production rejects arbitrary source hosts.
"""
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx
from insar_monitor.transfer import BurstDownloader, Credentials
from m02_helpers import URL,GRANULE,safe_zip
from test_transfer_m02 import settings


def test_local_http_interrupted_then_range_resumed(tmp_path):
    payload=safe_zip();seen=[];partial_sent=False
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_GET(self):
            nonlocal partial_sent
            seen.append((self.path,dict(self.headers)))
            if self.path.startswith('/METADATA_RAW/'):
                self.send_response(200)
                self.send_header('Set-Cookie','asf-urs=LOCAL_TEST; Domain=.asf.alaska.edu; Path=/; Secure')
                self.send_header('Content-Length','6');self.end_headers();self.wfile.write(b'<xml/>');return
            if self.path.endswith('/2.zip'):
                self.send_response(307);self.send_header('Location','https://test-bucket.s3.us-west-2.amazonaws.com/file.zip')
                self.send_header('Content-Length','0');self.end_headers();return
            requested_range=self.headers.get('Range')
            offset=int(requested_range.split('=')[1].split('-')[0]) if requested_range else 0
            self.send_response(206 if offset else 200)
            self.send_header('Content-Type','application/zip');self.send_header('ETag','"local-v1"')
            self.send_header('Content-Length',str(len(payload)-offset))
            self.send_header('Content-Disposition',f'attachment; filename="{GRANULE}.zip"')
            if offset:self.send_header('Content-Range',f'bytes {offset}-{len(payload)-1}/{len(payload)}')
            self.end_headers()
            if not partial_sent:
                partial_sent=True;self.wfile.write(payload[:1024]);self.wfile.flush();self.close_connection=True
            else:self.wfile.write(payload[offset:])
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    class LocalTransport(httpx.BaseTransport):
        def __init__(self):self.inner=httpx.HTTPTransport(trust_env=False)
        def handle_request(self,request):
            rewritten=httpx.Request(request.method,f'http://127.0.0.1:{server.server_port}{request.url.raw_path.decode()}',
                                    headers=request.headers,content=request.content,extensions=request.extensions)
            return self.inner.handle_request(rewritten)
        def close(self):self.inner.close()
    try:
        with httpx.Client(transport=LocalTransport()) as client:
            d=BurstDownloader(settings(tmp_path),client=client,credentials=Credentials(token='TEST_ONLY'))
            result=d.fetch(URL,GRANULE+'.zip')
        assert Path(result['path']).read_bytes()==payload
        assert any(h.get('Range')=='bytes=1024-' for path,h in seen if path=='/file.zip')
        assert all('Authorization' not in h and 'Cookie' not in h for path,h in seen if path=='/file.zip')
        assert result['asset_response_body_bytes']==len(payload)
        assert result['resumed_from_bytes']==1024
    finally:
        server.shutdown();server.server_close();thread.join(timeout=2)

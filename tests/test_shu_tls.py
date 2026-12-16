"""学校站点严格 TLS校验回归测试，只连接临时环回服务。"""

import socket
import ssl
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread

import pytest
import requests

from assistant import shu_auth
from assistant.shu import ScheduleError


@pytest.fixture
def local_school_tls(tmp_path, monkeypatch):
    """生成测试证书并将学校域名的解析指向临时环回服务。"""
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    received, attempts = [], []
    trial = None

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    def start(expired):
        nonlocal trial
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, shu_auth.JWXT)])
        now = datetime.now(timezone.utc)
        san = x509.SubjectAlternativeName([x509.DNSName(host) for host in (shu_auth.JWXT, shu_auth.SSO)])
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=2))
                .not_valid_after(now + timedelta(days=-1 if expired else 2))
                .add_extension(san, critical=False).sign(key, hashes.SHA256()))
        chain = tmp_path / "test_certificate.pem"
        private = tmp_path / "test_key.pem"
        chain.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        private.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(chain, private)
        server = HTTPServer(("127.0.0.1", 0), Handler)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        trial = server, thread
        resolve = socket.getaddrinfo

        def loopback(host, port, *args, **kwargs):
            assert host in (shu_auth.JWXT, shu_auth.SSO) and port == 443
            attempts.append(host)
            return resolve("127.0.0.1", server.server_port, *args, **kwargs)

        monkeypatch.setattr(socket, "getaddrinfo", loopback)
        monkeypatch.setattr(requests.adapters, "DEFAULT_CA_BUNDLE_PATH", str(chain))
        if hasattr(requests.adapters, "_preloaded_ssl_context"):
            monkeypatch.setattr(requests.adapters, "_preloaded_ssl_context", ssl.create_default_context(cafile=str(chain)))
        return received, attempts

    yield start
    if trial:
        server, thread = trial
        server.shutdown()
        thread.join(timeout=2)
        server.server_close()


@pytest.mark.parametrize("host", [shu_auth.JWXT, shu_auth.SSO])
@pytest.mark.parametrize("expired", [False, True])
def test_strict_tls_before_sending_http(tmp_path, local_school_tls, host, expired):
    received, attempts = local_school_tls(expired)
    auth = shu_auth.ShuSession(tmp_path / "shu_session.json")
    payload = b"test body"
    with auth.http:
        if expired:
            with pytest.raises(ScheduleError, match="学校站点的证书校验失败") as caught:
                auth.request("POST", f"https://{host}/read", data=payload)
            assert caught.value.__suppress_context__
            assert not received
        else:
            assert auth.request("POST", f"https://{host}/read", data=payload).status == 200
            assert received == [payload]
        assert attempts == [host]

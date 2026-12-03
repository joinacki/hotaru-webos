"""Local-only TLS policy regression; no PSN credentials or external endpoints."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shlex
import ssl
import subprocess
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]

TEST = r'''
#include "psn_http.h"
#include <stdio.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)
int main(int argc, char **argv)
{
    CHECK(argc == 4);
    CHECK(curl_global_init(CURL_GLOBAL_DEFAULT) == CURLE_OK);
    CURL *h = curl_easy_init();
    struct http_buf out = {0};
    CHECK(psn_http_configure(h, argv[1], &out));
    CHECK(curl_easy_setopt(h, CURLOPT_CAINFO, argv[2]) == CURLE_OK);
    CHECK(curl_easy_setopt(h, CURLOPT_NOPROXY, "*") == CURLE_OK);
    CURLcode rc = curl_easy_perform(h);
    long status = 0;
    CHECK(curl_easy_getinfo(h, CURLINFO_RESPONSE_CODE, &status) == CURLE_OK);
    if (!strcmp(argv[3], "ok")) {
        CHECK(rc == CURLE_OK && status == 200 && out.len == 2 && !strcmp(out.data, "ok"));
    } else if (!strcmp(argv[3], "redirect")) {
        CHECK(rc == CURLE_OK && status == 302);
    } else if (!strcmp(argv[3], "certificate")) {
        CHECK(rc == CURLE_PEER_FAILED_VERIFICATION);
    } else if (!strcmp(argv[3], "protocol")) {
        CHECK(rc == CURLE_UNSUPPORTED_PROTOCOL);
    } else if (!strcmp(argv[3], "limit")) {
        CHECK(rc == CURLE_WRITE_ERROR && out.len <= PSN_HTTP_MAX_RESPONSE);
    } else return 1;
    CHECK(http_write_cb("x", SIZE_MAX, 2, &out) == 0);
    http_buf_free(&out);
    CHECK(!out.data && !out.len);
    curl_easy_cleanup(h);
    curl_global_cleanup();
    return 0;
}
'''


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/must-not-follow")
            self.end_headers()
            return
        if self.path == "/must-not-follow":
            self.server.redirect_followed = True
        payload = b"x" * (65 * 1024) if self.path == "/large" else b"ok"
        self.send_response(200)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
            pass


def run(*args, **kwargs):
    subprocess.run(args, check=True, timeout=60, **kwargs)


def certificate(root, name):
    key, cert = root / (name + ".key"), root / (name + ".pem")
    run("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
        "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost",
        "-keyout", str(key), "-out", str(cert), stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)
    return key, cert


with tempfile.TemporaryDirectory(prefix="hotaru-psn-tls-") as tmp:
    root = Path(tmp)
    key, cert = certificate(root, "trusted")
    _, other = certificate(root, "untrusted")
    source, binary = root / "test.c", root / "test"
    source.write_text(TEST)
    flags = shlex.split(subprocess.check_output(["pkg-config", "--cflags", "--libs", "libcurl"], text=True))
    run("cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-I" + str(ROOT / "src/chiaki"),
        str(source), *flags, "-o", str(binary))
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.redirect_followed = False
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.minimum_version = ssl.TLSVersion.TLSv1_2
        tls.load_cert_chain(cert, key)
        server.socket = tls.wrap_socket(server.socket, server_side=True)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        host = f"https://localhost:{server.server_port}"
        try:
            for url, ca, mode in [
                (host + "/ok", cert, "ok"),
                (host + "/ok", other, "certificate"),
                (f"https://127.0.0.1:{server.server_port}/ok", cert, "certificate"),
                (host + "/redirect", cert, "redirect"),
                (f"http://localhost:{server.server_port}/ok", cert, "protocol"),
                (host + "/large", cert, "limit"),
            ]:
                run(str(binary), url, str(ca), mode)
            if server.redirect_followed:
                raise RuntimeError("redirect was followed")
        finally:
            server.shutdown()
            thread.join()
    print("PSN_HTTPS_POLICY=PASS (trusted, untrusted, hostname, redirect, protocol, response limit)")

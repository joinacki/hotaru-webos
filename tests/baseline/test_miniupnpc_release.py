"""Static MiniUPnPc API/IGD regression against a loopback HTTP/SOAP fixture only."""
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[2]
COMP = next(c for c in json.loads((ROOT / "native-dependencies.lock.json").read_text())["components"]
            if c["name"] == "miniupnpc")
SERVICE = "urn:schemas-upnp-org:service:WANIPConnection:1"
DESCRIPTION = f"""<?xml version="1.0"?>
<root xmlns="urn:schemas-upnp-org:device-1-0"><device>
<deviceType>urn:schemas-upnp-org:device:InternetGatewayDevice:1</deviceType>
<serviceList><service><serviceType>urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1</serviceType>
<controlURL>/cif</controlURL><SCPDURL>/cif.xml</SCPDURL></service>
<service><serviceType>{SERVICE}</serviceType><controlURL>/wan</controlURL>
<SCPDURL>/wan.xml</SCPDURL></service></serviceList></device></root>"""


class IGD(BaseHTTPRequestHandler):
    def reply(self, body):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/xml; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path.startswith("/igd"):
            self.reply(DESCRIPTION.replace("/wan", "/wan" + self.path[4:]))
        else:
            self.send_error(404)

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", "0")))
        action = self.headers.get("SOAPAction", "").strip('"').split("#")[-1]
        mode = self.path.removeprefix("/wan")
        if action == "GetStatusInfo":
            status = "Disconnected" if mode == "/disconnected" else "Connected"
            fields = f"<NewConnectionStatus>{status}</NewConnectionStatus><NewLastConnectionError>ERROR_NONE</NewLastConnectionError><NewUptime>42</NewUptime>"
        elif action == "GetExternalIPAddress":
            ip = "192.168.1.1" if mode == "/private" else "8.8.8.8"
            fields = f"<NewExternalIPAddress>{ip}</NewExternalIPAddress>"
        else:
            self.send_error(400)
            return
        self.reply(f'<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><u:{action}Response xmlns:u="{SERVICE}">{fields}</u:{action}Response></s:Body></s:Envelope>')


TEST = r'''
#include <miniupnpc/miniupnpc.h>
#include <miniupnpc/upnpcommands.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)
int main(int argc, char **argv)
{
    CHECK(argc == 4 && strcmp(MINIUPNPC_VERSION, argv[1]) == 0);
    CHECK(MINIUPNPC_API_VERSION == atoi(argv[2]));
    struct UPNPUrls urls = {0};
    struct IGDdatas data = {0};
    char lan[64] = {0}, wan[64] = {0}, path[256];
    CHECK(UPNP_GetValidIGD(NULL, &urls, &data, lan, sizeof(lan), NULL, 0) == UPNP_NO_IGD);
    const char *modes[] = {"/public", "/private", "/disconnected"};
    int expected[] = {UPNP_CONNECTED_IGD, UPNP_PRIVATEIP_IGD, UPNP_DISCONNECTED_IGD};
    for (int i = 0; i < 3; i++) {
        struct UPNPDev dev = {0};
        CHECK(snprintf(path, sizeof(path), "%s/igd%s", argv[3], modes[i]) < (int)sizeof(path));
        dev.descURL = path;
        dev.st = "urn:schemas-upnp-org:device:InternetGatewayDevice:1";
        int ret = UPNP_GetValidIGD(&dev, &urls, &data, lan, sizeof(lan), NULL, 0);
        CHECK(ret == expected[i]);
        CHECK(strcmp(lan, "127.0.0.1") == 0);
        if (i == 0) {
            CHECK(UPNP_GetExternalIPAddress(urls.controlURL, data.first.servicetype, wan) == UPNPCOMMAND_SUCCESS);
            CHECK(strcmp(wan, "8.8.8.8") == 0);
        }
        FreeUPNPUrls(&urls);
    }
    puts("MINIUPNPC_STATIC_IGD=PASS");
    return 0;
}
'''


def run(*args):
    subprocess.run(args, check=True, timeout=180)


with tempfile.TemporaryDirectory(prefix="hotaru-miniupnpc-") as tmp:
    root = Path(tmp)
    archive = root / COMP["download"]
    run("curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
        "--proto", "=https", "--proto-redir", "=https", "--output", str(archive), COMP["url"])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != COMP["sha256"]:
        raise RuntimeError("miniupnpc archive checksum mismatch")
    run("tar", "-xzf", str(archive), "-C", str(root))
    src = root / ("miniupnpc-" + COMP["version"])
    build, stage = root / "build", root / "stage"
    run("cmake", "-S", str(src), "-B", str(build), "-DCMAKE_BUILD_TYPE=Release",
        "-DCMAKE_INSTALL_PREFIX=" + str(stage), "-DCMAKE_INSTALL_LIBDIR=lib",
        "-DUPNPC_BUILD_STATIC=ON", "-DUPNPC_BUILD_SHARED=OFF",
        "-DUPNPC_BUILD_TESTS=OFF", "-DUPNPC_BUILD_SAMPLE=OFF")
    run("cmake", "--build", str(build), "--parallel", "2")
    run("cmake", "--install", str(build))
    test = root / "regression.c"
    test.write_text(TEST)
    binary = root / "regression"
    run("cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I" + str(stage / "include"),
        str(test), str(stage / "lib/libminiupnpc.a"), "-o", str(binary))
    with ThreadingHTTPServer(("127.0.0.1", 0), IGD) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            run(str(binary), COMP["version"], str(COMP["api_version"]),
                f"http://127.0.0.1:{server.server_port}")
        finally:
            server.shutdown()
            thread.join()

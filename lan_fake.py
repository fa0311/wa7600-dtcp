"""STB の機器一覧に自分を出すための最小限のダミー (任意)。

STB と同じ L2 の PC で実行する。

    python3 lan_fake.py [自分のIP]

STB の「接続サポート > ネットワーク上の録画機器の設定 > 新しい録画機器を追加する」
に出るだけで、録画・受信はしない。
"""

import http.server
import socket
import socketserver
import sys
import threading
import time

STB = "192.168.0.96"
PORT = 40623
UDN = "uuid:5f2b7c1e-9a44-4d3e-8c11-7a6b0d2e9f31"


def detect_ip() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect((STB, 1900))
        return s.getsockname()[0]


IP = sys.argv[1] if len(sys.argv) > 1 else detect_ip()
LOC = f"http://{IP}:{PORT}/desc.xml"

DESC = f"""<?xml version="1.0" encoding="utf-8"?>
<root xmlns="urn:schemas-upnp-org:device-1-0" xmlns:dlna="urn:schemas-dlna-org:device-1-0" xmlns:jlabs="urn:schemas-jlabs-or-jp:device-1-0">
<specVersion><major>1</major><minor>0</minor></specVersion>
<device>
<deviceType>urn:schemas-upnp-org:device:MediaServer:1</deviceType>
<jlabs:X_JLABSDOC>SERVER-1.0</jlabs:X_JLABSDOC>
<jlabs:X_JLABSCAP>serve-1.0,upload_rec_sink-1.0,upload_dub_sink-1.0</jlabs:X_JLABSCAP>
<dlna:X_DLNADOC>DMS-1.50</dlna:X_DLNADOC>
<friendlyName>[PC] fakerec</friendlyName>
<manufacturer>fa0311</manufacturer>
<modelName>fakerec</modelName>
<UDN>{UDN}</UDN>
<serviceList>
<service><serviceType>urn:schemas-upnp-org:service:ContentDirectory:1</serviceType><serviceId>urn:upnp-org:serviceId:ContentDirectory</serviceId><SCPDURL>/cds.xml</SCPDURL><controlURL>/cd</controlURL><eventSubURL>/cd</eventSubURL></service>
<service><serviceType>urn:schemas-upnp-org:service:ConnectionManager:1</serviceType><serviceId>urn:upnp-org:serviceId:ConnectionManager</serviceId><SCPDURL>/cms.xml</SCPDURL><controlURL>/cm</controlURL><eventSubURL>/cm</eventSubURL></service>
</serviceList></device></root>"""

SEARCH_TARGETS = (
    "upnp:rootdevice",
    "urn:schemas-upnp-org:device:MediaServer:1",
    "urn:schemas-jlabs-or-jp:device:DREC:1",
)


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = DESC.encode() if "desc" in self.path else b"<scpd/>"
        self.send_response(200)
        self.send_header("Content-Type", 'text/xml; charset="utf-8"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


def notify() -> None:
    for target in SEARCH_TARGETS:
        packet = (
            "NOTIFY * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
            f"CACHE-CONTROL: max-age=1800\r\nLOCATION: {LOC}\r\n"
            f"NT: {target}\r\nNTS: ssdp:alive\r\n"
            "SERVER: POSIX DLNADOC/1.50 UPnP/1.0 JLABSDOC/1.0\r\n"
            f"USN: {UDN}::{target}\r\n\r\n"
        ).encode()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.sendto(packet, ("239.255.255.250", 1900))


def respond() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("0.0.0.0", 1900))
        while True:
            data, addr = s.recvfrom(4096)
            if data.startswith(b"M-SEARCH"):
                for target in SEARCH_TARGETS:
                    reply = (
                        "HTTP/1.1 200 OK\r\nCACHE-CONTROL: max-age=1800\r\nEXT:\r\n"
                        f"LOCATION: {LOC}\r\n"
                        "SERVER: POSIX DLNADOC/1.50 UPnP/1.0 JLABSDOC/1.0\r\n"
                        f"ST: {target}\r\nUSN: {UDN}::{target}\r\n\r\n"
                    ).encode()
                    s.sendto(reply, addr)


def main() -> None:
    print(f"LOCATION: {LOC}")
    server = socketserver.ThreadingTCPServer(("0.0.0.0", PORT), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=respond, daemon=True).start()
    try:
        while True:
            notify()
            time.sleep(20)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

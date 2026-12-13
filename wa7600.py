"""WA-7600 の DTCP-IP 配信を Mirakurun のチューナーとして使う。

    wa7600.py channels          # Mirakurun の channels.yml 断片を出す
    wa7600.py rec <HCHANNEL>    # 復号した TS を stdout に出す (Mirakurun が spawn する)
    wa7600.py serve             # HTTP で配信する (wa7600 コンテナ)

環境変数:
    WA7600_HOST          STB の IP (必須)
    WA7600_PORT          メディアのポート (既定 9000)
    WA7600_CREDENTIALS   証明書ペアの env ファイル
    WA7600_NAME          rec のときのサービス名
    WA7600_TYPE          rec のときの種別 (GR/BS/CS)
    WA7600_TUNERS        同時接続数 (serve, 既定 1)
"""

import argparse
import asyncio
import os
import struct
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET

from pydtcpip.client import DTCPClient
from pydtcpip.dtcp.crypto import DeviceCredentials
from pydtcpip.errors import DLNAError

HOST = os.environ.get("WA7600_HOST")
PORT = os.environ.get("WA7600_PORT", "9000")
CREDENTIALS = os.environ.get("WA7600_CREDENTIALS", "/app/credentials.env")

NETWORK_IDS = {"GR": 1, "BS": 2, "CS": 3}

CDS = "http://{host}:50001/ContentDirectory/control"
BROWSE = """<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
<u:Browse xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1">
<ObjectID>{oid}</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>
<StartingIndex>0</StartingIndex><RequestedCount>200</RequestedCount><SortCriteria></SortCriteria>
</u:Browse></s:Body></s:Envelope>"""

DC_TITLE = "{http://purl.org/dc/elements/1.1/}title"
DIDL_RES = "{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}res"


def browse(oid: str) -> ET.Element:
    body = BROWSE.format(oid=oid).encode()
    request = urllib.request.Request(
        CDS.format(host=HOST),
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": '"urn:schemas-upnp-org:service:ContentDirectory:1#Browse"',
        },
    )
    outer = ET.fromstring(urllib.request.urlopen(request, timeout=15).read())
    return ET.fromstring(outer.find(".//Result").text)


def list_channels() -> list[tuple[str, str, str]]:
    """(種別, 名前, HCHANNEL) を返す。"""
    groups = {"地上": "GR", "ＢＳ": "BS", "ＣＡＴＶ": "CS"}
    found = []
    for group in browse("0\\tuner"):
        title = group.findtext(DC_TITLE)
        if title not in groups:
            continue
        for mode in browse(group.get("id")):
            if mode.findtext(DC_TITLE) != "ＤＲモード":
                continue
            for item in browse(mode.get("id")):
                res = item.find(DIDL_RES)
                hchannel = res.text.split("HCHANNEL:")[1].split(".")[0]
                name = item.findtext(DC_TITLE).split(" ", 1)[1]
                found.append((groups[title], name, hchannel))
    return found


def url_of(hchannel: str) -> str:
    return (
        f"http://{HOST}:{PORT}/web/tuner/HCHANNEL:{hchannel}.ts?profile=0"
        f"?CONTENTPROTECTIONTYPE=DTCP1&DTCP1HOST={HOST}&DTCP1PORT=9001"
    )


# --- NIT / SDT / PAT の合成 -------------------------------------------------
# STB のストリームは PAT と PMT しか持たないため、Mirakurun がサービスを
# 認識できるよう最低限の PSI を足す。

_CRC_TABLE = []
for _i in range(256):
    _crc = _i << 24
    for _ in range(8):
        _crc = ((_crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if _crc & 0x80000000 else (_crc << 1) & 0xFFFFFFFF
    _CRC_TABLE.append(_crc)


def _crc32(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ _CRC_TABLE[((crc >> 24) ^ byte) & 0xFF]
    return crc


def _section(table_id: int, extension: int, body: bytes) -> bytes:
    payload = struct.pack(">H", extension) + b"\xC1\x00\x00" + body
    length = len(payload) + 4
    section = bytes([table_id, 0xB0 | (length >> 8), length & 0xFF]) + payload
    return section + struct.pack(">I", _crc32(section))


def _arib(text: str) -> bytes:
    """ARIB の文字符号 (ESC で GL を切り替え、漢字は JIS) にする。"""
    out = bytearray(b"\x1b\x28\x42")
    ascii_mode = True
    for char in text:
        if ord(char) < 0x80:
            if not ascii_mode:
                out += b"\x1b\x28\x42"
                ascii_mode = True
            out.append(ord(char))
        else:
            if ascii_mode:
                out += b"\x1b\x24\x42"
                ascii_mode = False
            out += bytes(byte - 0x80 for byte in char.encode("euc_jp"))
    return bytes(out)


def _packet(pid: int, section: bytes, cc: int) -> bytes:
    header = bytes([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x10 | (cc & 0x0F)])
    return header + (b"\x00" + section).ljust(184, b"\xFF")


def _psi(tsid: int, service_id: int, pmt_pid: int, network_id: int, name: str) -> list[tuple[int, bytes]]:
    pat = _section(
        0x00,
        tsid,
        struct.pack(">HH", 0, 0xE000 | 0x10) + struct.pack(">HH", service_id, 0xE000 | pmt_pid),
    )
    nit = _section(0x40, network_id, b"\x00\x00\x00\x00")
    provider = b"WA-7600"
    encoded = _arib(name)
    descriptor = bytes([0x48, 3 + len(provider) + len(encoded), 0x01, len(provider)]) + provider + bytes([len(encoded)]) + encoded
    service = struct.pack(">H", service_id) + b"\xFC" + bytes([0x80 | (len(descriptor) >> 8), len(descriptor) & 0xFF]) + descriptor
    sdt = _section(0x42, tsid, struct.pack(">HB", network_id, 0xFF) + service)
    return [(0, pat), (0x10, nit), (0x11, sdt)]


def load_credentials() -> DeviceCredentials:
    env = dict(line.strip().split("=", 1) for line in open(CREDENTIALS))
    return DeviceCredentials(
        certificate=bytes.fromhex(env["PYDTCPIP_CERTIFICATE"]),
        private_key=bytes.fromhex(env["PYDTCPIP_PRIVATE_KEY"]),
    )


async def stream(hchannel: str, write, name: str = "", kind: str = "GR", aborted=None) -> None:
    """192 バイト M2TS を 188 バイト TS に直して write に渡す。"""
    buffer = bytearray()
    state = {"tsid": 0, "service_id": 0, "pmt_pid": 0, "cc": {0: 0, 0x10: 0, 0x11: 0}, "count": 0, "ready": False}

    async def inject() -> None:
        for pid, section in _psi(
            state["tsid"], state["service_id"], state["pmt_pid"], NETWORK_IDS.get(kind, 9), name
        ):
            await write(_packet(pid, section, state["cc"][pid]))
            state["cc"][pid] = (state["cc"][pid] + 1) & 0x0F

    async def on_data(chunk: bytes) -> None:
        nonlocal written, last
        written += len(chunk)
        last = time.monotonic()
        buffer.extend(chunk)
        while len(buffer) >= 192:
            if buffer[4] != 0x47:
                # パケット境界を探す (4 バイトヘッダ + 0x47 が 192 間隔で 3 回)
                start = next(
                    (
                        i
                        for i in range(len(buffer) - 388)
                        if buffer[i + 4] == buffer[i + 196] == buffer[i + 388] == 0x47
                    ),
                    None,
                )
                if start is None:
                    del buffer[:-192 * 3]
                    return
                del buffer[:start]

            packet = bytes(buffer[4:192])
            del buffer[:192]

            # 最初の PAT から TSID / サービス ID / PMT PID を取る
            if state["ready"] is False and packet[1] & 0x40 and packet[1] & 0x1F == 0 and packet[2] == 0:
                section = packet[5:]
                if len(section) >= 12 and section[0] == 0x00:
                    state["tsid"] = struct.unpack(">H", section[3:5])[0]
                    end = 3 + (((section[1] & 0x0F) << 8) | section[2])
                    for i in range(8, min(end, len(section)) - 3, 4):
                        service_id = struct.unpack(">H", section[i : i + 2])[0]
                        if service_id:
                            state["service_id"] = service_id
                            state["pmt_pid"] = ((section[i + 2] & 0x1F) << 8) | section[i + 3]
                            state["ready"] = True
                            break
                    if state["ready"]:
                        await inject()

            await write(packet)

            if state["ready"]:
                state["count"] += 1
                if state["count"] % 512 == 0:
                    await inject()

    written = 0
    last = time.monotonic()
    task = asyncio.current_task()

    async def watchdog() -> None:
        while True:
            await asyncio.sleep(5)
            if (aborted is not None and aborted()) or time.monotonic() - last > 20:
                task.cancel()
                return

    watcher = asyncio.create_task(watchdog())
    try:
        async with DTCPClient(load_credentials(), timeout=15) as client:
            for attempt in range(6):
                last = time.monotonic()
                try:
                    await client.stream(url_of(hchannel), on_data)
                    return
                except DLNAError as error:
                    # STB は直後の再接続を 404 で弾くので、少し待ってやり直す
                    if written or error.http_status not in (None, 404) or attempt == 5:
                        raise
                    await asyncio.sleep(5)
    finally:
        watcher.cancel()


async def rec(hchannel: str) -> None:
    async def write(data: bytes) -> None:
        sys.stdout.buffer.write(data)

    name, kind = "", "GR"
    if not os.environ.get("WA7600_NAME"):
        name, kind = {h: (n, k) for k, n, h in list_channels()}.get(hchannel, ("", "GR"))
    await stream(hchannel, write, name, kind)


async def serve() -> None:
    from aiohttp import web

    info = {hchannel: (name, kind) for kind, name, hchannel in list_channels()}
    semaphore = asyncio.Semaphore(int(os.environ.get("WA7600_TUNERS", "1")))

    async def handler(request: web.Request) -> web.StreamResponse:
        hchannel = request.match_info["hchannel"]
        name, kind = info.get(hchannel, ("", "GR"))
        response = web.StreamResponse(headers={"Content-Type": "video/mp2t"})
        await response.prepare(request)
        async with semaphore:
            try:
                await stream(
                    hchannel,
                    response.write,
                    name,
                    kind,
                    lambda: request.transport is None or request.transport.is_closing(),
                )
            except (ConnectionResetError, asyncio.CancelledError):
                pass
            finally:
                await asyncio.sleep(float(os.environ.get("WA7600_COOLDOWN", "8")))
        return response

    app = web.Application()
    app.router.add_get("/{hchannel:[0-9]+}.ts", handler)
    app.router.add_get("/health", lambda _: web.Response(text="ok"))
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("WA7600_HTTP_PORT", "47622"))
    await web.TCPSite(runner, "0.0.0.0", port).start()
    print(f"listening on {port}")
    await asyncio.Event().wait()


def main() -> None:
    if HOST is None:
        sys.exit("WA7600_HOST is required")
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("channels", "rec", "serve"))
    parser.add_argument("hchannel", nargs="?")
    args = parser.parse_args()
    if args.mode == "channels":
        for kind, name, hchannel in list_channels():
            print(f'- name: "{name}"\n  type: {kind}\n  channel: "{hchannel}"')
        return
    try:
        if args.mode == "rec":
            asyncio.run(rec(args.hchannel))
        else:
            asyncio.run(serve())
    except BrokenPipeError:
        pass


if __name__ == "__main__":
    main()

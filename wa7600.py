"""WA-7600 の DTCP-IP 配信を Mirakurun のチューナーとして使う。

    wa7600.py channels          # Mirakurun の channels.yml 断片を出す
    wa7600.py rec <HCHANNEL>    # 復号した TS を stdout に出す (Mirakurun が spawn する)

環境変数:
    WA7600_HOST          STB の IP (必須)
    WA7600_PORT          メディアのポート (既定 9000)
    WA7600_CREDENTIALS   証明書ペアの env ファイル
"""

import argparse
import asyncio
import os
import sys
import urllib.request
import xml.etree.ElementTree as ET

from pydtcpip.client import DTCPClient
from pydtcpip.dtcp.crypto import DeviceCredentials

HOST = os.environ.get("WA7600_HOST")
PORT = os.environ.get("WA7600_PORT", "9000")
CREDENTIALS = os.environ.get("WA7600_CREDENTIALS", "/app/credentials.env")

CDS = "http://{host}:50001/ContentDirectory/control"
BROWSE = """<?xml version="1.0"?>
<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
<u:Browse xmlns:u="urn:schemas-upnp-org:service:ContentDirectory:1">
<ObjectID>{oid}</ObjectID><BrowseFlag>BrowseDirectChildren</BrowseFlag><Filter>*</Filter>
<StartingIndex>0</StartingIndex><RequestedCount>200</RequestedCount><SortCriteria></SortCriteria>
</u:Browse></s:Body></s:Envelope>"""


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
    didl = outer.find(".//Result").text
    return ET.fromstring(didl)


def url_of(hchannel: str) -> str:
    return (
        f"http://{HOST}:{PORT}/web/tuner/HCHANNEL:{hchannel}.ts?profile=0"
        f"?CONTENTPROTECTIONTYPE=DTCP1&DTCP1HOST={HOST}&DTCP1PORT=9001"
    )


def channels() -> None:
    groups = {"地上": "GR", "ＢＳ": "BS", "ＣＡＴＶ": "CS"}
    for group in browse("0\\tuner"):
        title = group.findtext("{http://purl.org/dc/elements/1.1/}title")
        if title not in groups:
            continue
        for mode in browse(group.get("id")):
            if mode.findtext("{http://purl.org/dc/elements/1.1/}title") != "ＤＲモード":
                continue
            for item in browse(mode.get("id")):
                res = item.find("{urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/}res")
                hchannel = res.text.split("HCHANNEL:")[1].split(".")[0]
                name = item.findtext("{http://purl.org/dc/elements/1.1/}title").split(" ", 1)[1]
                print(f'- name: "{name}"\n  type: {groups[title]}\n  channel: "{hchannel}"')


def load_credentials() -> DeviceCredentials:
    env = dict(line.strip().split("=", 1) for line in open(CREDENTIALS))
    return DeviceCredentials(
        certificate=bytes.fromhex(env["PYDTCPIP_CERTIFICATE"]),
        private_key=bytes.fromhex(env["PYDTCPIP_PRIVATE_KEY"]),
    )


async def stream(hchannel: str, write) -> None:
    """192 バイト M2TS を 188 バイト TS に直して write に渡す。"""
    buffer = bytearray()

    async def on_data(chunk: bytes) -> None:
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
            await write(bytes(buffer[4:192]))
            del buffer[:192]

    async with DTCPClient(load_credentials(), timeout=15) as client:
        await client.stream(url_of(hchannel), on_data)


async def rec(hchannel: str) -> None:
    async def write(data: bytes) -> None:
        sys.stdout.buffer.write(data)

    await stream(hchannel, write)


async def serve() -> None:
    from aiohttp import web

    semaphore = asyncio.Semaphore(int(os.environ.get("WA7600_TUNERS", "1")))

    async def handler(request: web.Request) -> web.StreamResponse:
        response = web.StreamResponse(headers={"Content-Type": "video/mp2t"})
        await response.prepare(request)
        async with semaphore:
            try:
                await stream(request.match_info["hchannel"], response.write)
            except (ConnectionResetError, asyncio.CancelledError):
                pass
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
        channels()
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

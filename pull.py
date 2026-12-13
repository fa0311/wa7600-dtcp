"""STB の DTCP-IP ストリームを復号して保存する。

    python pull.py <URL> <credentials.env> <byte数>

出力は 4 バイトの ATS ヘッダ付き (192 バイト) のまま。188 バイト TS にするなら
4 バイトを捨ててください。
"""

import asyncio
import sys

from pydtcpip.client import DTCPClient
from pydtcpip.dtcp.crypto import DeviceCredentials

URL, CREDENTIALS, LIMIT = sys.argv[1], sys.argv[2], int(sys.argv[3])

env = dict(line.strip().split("=", 1) for line in open(CREDENTIALS))
credentials = DeviceCredentials(
    certificate=bytes.fromhex(env["PYDTCPIP_CERTIFICATE"]),
    private_key=bytes.fromhex(env["PYDTCPIP_PRIVATE_KEY"]),
)


class Done(Exception):
    pass


async def main() -> None:
    written = 0
    with open("sample.m2ts", "wb") as output:

        async def on_data(chunk: bytes) -> None:
            nonlocal written
            output.write(chunk)
            written += len(chunk)
            if written >= LIMIT:
                raise Done

        async with DTCPClient(credentials) as client:
            try:
                await client.stream(URL, on_data)
            except Done:
                pass

    print(f"{written} bytes -> sample.m2ts")


asyncio.run(main())

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from functools import partial

from aiohttp import web
from pydtcpip import PyDTCPIPError

from wa7600_dtcp.channels import Channel, list_channels
from wa7600_dtcp.psi import Program
from wa7600_dtcp.services import ServiceStore
from wa7600_dtcp.settings import Settings
from wa7600_dtcp.stream import stream

_LOGGER = logging.getLogger(__name__)


def serve(settings: Settings) -> None:
    """`/<HCHANNEL>.ts` で復号した TS を配信する。"""
    credentials = settings.load_credentials()
    channels = {channel.id: channel for channel in asyncio.run(list_channels())}
    services = ServiceStore(settings.services) if settings.services is not None else None
    semaphore = asyncio.Semaphore(settings.tuners)

    def record(channel: Channel, program: Program) -> None:
        if services is not None:
            services.record(channel, program)

    @asynccontextmanager
    async def session() -> AsyncIterator[None]:
        await semaphore.acquire()
        try:
            yield
        finally:
            # STB は切断後しばらく次の配信を受け付けないので、間隔を空けてから次に譲る
            asyncio.get_running_loop().call_later(settings.cooldown, semaphore.release)

    async def handle_stream(request: web.Request) -> web.StreamResponse:
        nonlocal channels
        channel_id = request.match_info["channel"]
        if channel_id not in channels:
            raise web.HTTPNotFound
        response = web.StreamResponse(headers={"Content-Type": "video/mp2t"})
        await response.prepare(request)
        async with session():
            # 順番を待つ間に探し直されていることがあるので、ここで引く
            channel = channels.get(channel_id)
            if channel is None:
                return response
            try:
                await stream(channel, credentials, response.write, partial(record, channel))
            except ConnectionResetError:
                pass
            except (PyDTCPIPError, TimeoutError) as error:
                _LOGGER.warning("%s の配信が止まりました: %r", channel.name, error)
                # STB の IP が変わっていても次の配信でつながるよう、探し直す
                try:
                    channels = {found.id: found for found in await list_channels()}
                except PyDTCPIPError as discovery_error:
                    _LOGGER.warning("STB を探し直せませんでした: %r", discovery_error)
        return response

    async def handle_health(_: web.Request) -> web.Response:
        return web.Response(text="ok")

    app = web.Application()
    app.add_routes([web.get(r"/{channel:\d+}.ts", handle_stream), web.get("/health", handle_health)])
    # クライアントが切断したら STB との接続もすぐ閉じる
    web.run_app(app, port=settings.http_port, handler_cancellation=True)

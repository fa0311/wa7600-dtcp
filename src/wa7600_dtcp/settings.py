from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydtcpip import DeviceCredentials, DeviceStore


class Settings(BaseSettings):
    """環境変数 `WA7600_*` から読む設定。"""

    model_config = SettingsConfigDict(env_prefix="WA7600_")

    # STB の IP
    host: str
    # 証明書ペアの env ファイル (無指定なら pydtcpip の既定の場所か PYDTCPIP_* 環境変数)
    credentials: Path | None = None
    # serve が配信して分かったサービスの ID を残す YAML (無指定なら残さない)
    services: Path | None = None
    # serve の同時接続数
    tuners: int = 1
    # serve が切断後に次の配信を受けるまでの秒数
    cooldown: float = 8
    # serve の待ち受けポート
    http_port: int = 47622

    def load_credentials(self) -> DeviceCredentials:
        return DeviceStore().load_credentials(self.credentials)


class EpgSettings(BaseSettings):
    """epg が環境変数 `WA7600_*` から読む設定。"""

    model_config = SettingsConfigDict(env_prefix="WA7600_")

    # serve が残したサービスの YAML
    services: Path
    # EDCB の Setting/EpgData
    epg_dir: Path
    # 番組表を読み直させる EpgTimerSrv
    edcb_host: str
    edcb_port: int = 4510
    # J:COM の番組表サイトの地域
    guide_area: int = 108
    # 番組表を取り直す間隔の時間数。EDCB は 7 日より古い EpgData を消す
    epg_interval: float = 6

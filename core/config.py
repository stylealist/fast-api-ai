# app/core/config.py

import os
# socket은 이제 필요 없으니 주석 처리하거나 지우셔도 됩니다.
# import socket
from pydantic_settings import BaseSettings

class Settings(BaseSettings):
    APP_NAME: str = "fast-api-ai"
    PORT: int = 8000
    EUREKA_SERVER: str = "http://localhost:8761/eureka"

    INSTANCE_IP: str | None = os.getenv("POD_IP")

    # 실거래 DB 읽기 전용 접속(2026-12-24, 비슷한 단지 찾기). 값은 환경변수로만 받는다 —
    # 운영은 Secret openapi-db-credentials(url 은 JDBC 꼴). 셋 중 하나라도 비면 그 기능만 꺼진다.
    AI_DB_URL: str = ""
    AI_DB_USERNAME: str = ""
    AI_DB_PASSWORD: str = ""
    # 비슷한 단지 색인을 새로 만드는 시각(한국 시각). 수집 배치(03:10 ~ 05:40)가 끝난 뒤로 둔다.
    SIMILAR_REBUILD_HOUR: int = 6
    SIMILAR_REBUILD_MINUTE: int = 40
    # 0 이면 기동할 때 색인을 만들지 않는다(로컬에서 화면만 볼 때).
    SIMILAR_BUILD_ON_START: int = 1

    def model_post_init(self, __context):
        if not self.INSTANCE_IP:
            self.INSTANCE_IP = self._get_host_ip()

    def _get_host_ip(self):
        # [수정 전 - 이 코드가 10.10.10.55를 가져와서 문제입니다]
        # try:
        #     s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        #     s.connect(("8.8.8.8", 80))
        #     ip = s.getsockname()[0]
        #     s.close()
        #     return ip
        # except Exception:
        #     return "localhost"

        # [수정 후 - 무조건 127.0.0.1 반환]
        # 로컬 개발(POD_IP 없음) 환경에서는 uvicorn이 기본적으로 127.0.0.1로 뜹니다.
        # 따라서 Eureka에도 127.0.0.1이라고 알려줘야 Gateway가 찾아올 수 있습니다.
        return "127.0.0.1"

settings = Settings()

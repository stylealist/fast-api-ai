# db/connection.py
"""
실거래 DB(sjlab) 읽기 전용 연결.

- 접속 정보는 환경변수로만 받는다(이 저장소는 public). 운영은 쿠버네티스 Secret
  `openapi-db-credentials` 의 url · username · password 를 그대로 넣는다 — sj-lab-estate 와
  같은 Secret 이라 **url 이 JDBC 꼴**(`jdbc:postgresql://호스트:포트/DB`)로 들어온다.
  그래서 JDBC 꼴과 `postgresql://` 꼴을 둘 다 받는다.
- **연결마다 읽기 전용 트랜잭션을 기본값으로 건다**(`default_transaction_read_only=on`).
  이 서비스는 표를 읽어 계산만 한다 — 실수로 쓰기 문장이 들어가도 DB 가 거절하게 한다.
- 문장 하나가 오래 걸리면 끊는다(`statement_timeout`). 개발 DB 와 운영 DB 가 같은 인스턴스라
  여기서 오래 붙잡으면 운영 화면이 함께 느려진다.
"""
import logging
from urllib.parse import parse_qs, unquote, urlparse

from core.config import settings

logger = logging.getLogger("uvicorn")


def db_configured() -> bool:
    return bool(settings.AI_DB_URL and settings.AI_DB_USERNAME and settings.AI_DB_PASSWORD)


def _parse_url(url: str) -> dict:
    """JDBC 꼴이든 postgresql:// 꼴이든 host · port · dbname · sslmode 로 나눈다."""
    raw = url.strip()
    if raw.startswith("jdbc:"):
        raw = raw[len("jdbc:"):]
    if raw.startswith("postgres://"):
        raw = "postgresql://" + raw[len("postgres://"):]
    parsed = urlparse(raw)
    if parsed.scheme != "postgresql" or not parsed.hostname:
        # 값을 로그에 찍지 않는다(비밀번호가 섞여 있을 수 있다)
        raise ValueError("AI_DB_URL 형식을 읽지 못했습니다")
    params = {"host": parsed.hostname, "port": parsed.port or 5432, "dbname": unquote(parsed.path.lstrip("/")) or "postgres"}
    query = parse_qs(parsed.query)
    if "sslmode" in query:
        params["sslmode"] = query["sslmode"][0]
    return params


def connect(statement_timeout_ms: int = 60000):
    """읽기 전용 연결을 하나 연다. 쓰고 나면 반드시 닫을 것(with 문으로 쓴다)."""
    import psycopg  # 설치 전에도 서비스는 떠야 하므로 여기서 불러온다

    params = _parse_url(settings.AI_DB_URL)
    return psycopg.connect(
        **params,
        user=settings.AI_DB_USERNAME,
        password=settings.AI_DB_PASSWORD,
        connect_timeout=10,
        application_name="fast-api-ai",
        options=f"-c default_transaction_read_only=on -c statement_timeout={int(statement_timeout_ms)}",
        autocommit=True,
    )

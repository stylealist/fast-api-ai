# fast-api-ai — MSA 생태계 연동 Python AI/RAG 마이크로서비스

`fast-api-ai`는 Spring Cloud 기반 마이크로서비스 아키텍처(MSA) 생태계에 Python 환경을 연동하기 위해 구축된 FastAPI 마이크로서비스입니다. Netflix Eureka를 통한 동적 서비스 등록 및 Spring Cloud Gateway 라우팅 규격을 준수하며, sj-lab 의 AI 기능을 담당합니다. 첫 기능은 임장 노트의 **비슷한 단지 찾기**(2026-12-24)이며, 유료 AI API 없이 공공 실거래 데이터로 직접 계산합니다.

---

## 1. 서비스 역할 및 핵심 책임

- **Polyglot MSA 연동**: Java/Spring 중심의 MSA 인프라(Spring Cloud Gateway, Netflix Eureka)와 완벽히 호환되는 Python 백엔드 인터페이스 제공.
- **동적 수명 주기 관리(Lifespan Management)**: FastAPI의 비동기 수명 주기(`lifespan`)를 활용하여 서비스 기동 시 Eureka 레지스트리에 인스턴스를 자동 등록하고, 종료 시 정상 해제(Unregister)하여 좀비 인스턴스 발생을 방지.
- **비슷한 단지 찾기(구현됨, 2026-12-24)**: 아파트 단지 2.8만 곳(같은 날 오피스텔 · 연립다세대도 종류마다 따로)의 평당가 · 전세가율 · 준공 · 대표 평형 · 단지 규모(영역 넓이) · 거래량 · 주변 시설 거리를 모아 표준화하고, 가장 가까운 이웃(최근접 이웃)과 k-평균 유형으로 "닮은 단지" 를 골라 줍니다. 아래 4.4.
- **AI/ML 파이프라인 기반 인프라(예정)**: 시설물 현장 음성 메모 STT 요약, 이상 상태 텍스트 분류, 임베딩 기반 유사 사례 검색 등 향후 AI 워크로드를 처리할 수 있는 모듈화된 아키텍처 제공.

---

## 2. 기술 스택

- **언어 및 런타임**: Python 3.12, Uvicorn (ASGI Server)
- **웹 프레임워크**: FastAPI
- **설정 및 유효성 검증**: Pydantic Settings
- **데이터 · 계산**: psycopg 3(읽기 전용 연결), NumPy, scikit-learn(StandardScaler · KMeans)
- **서비스 디스커버리**: `py-eureka-client`
- **배포 환경**: Docker, Kubernetes (ClusterIP 80 -> 8000), Helm, Jenkins CI, ArgoCD (GitOps)

---

## 3. 시스템 아키텍처 및 라우팅 구조

```
[클라이언트 브라우저]
       │
       ▼ (/fast-api-ai/**)
[sj-lab-apigateway] (:8100) ──서비스 조회──> [Eureka Server] (:8761)
       │ (lb://FAST-API-AI)                       ▲
       ▼                                         │ py-eureka-client
[fast-api-ai] (:8000) ───────────────────────────┘
  ├── core/eureka.py  (비동기 등록/해제)
  ├── core/config.py  (환경변수 및 설정)
  ├── db/connection.py (실거래 DB 읽기 전용 연결)
  ├── service/        (비슷한 단지 색인)
  └── routes/         (도메인별 API 엔드포인트)
       │ 읽기만
       ▼
[PostgreSQL + PostGIS] estate.apt_complex · apt_trade · apt_rent · map.school · park · bus_stop_info · convenience_store · hospital
```

### 경로 처리 규칙 (Path Transparency)
- Spring Cloud Gateway의 기본 정책인 "경로 유지(Preserve Path)"를 지원하기 위해 `FastAPI(root_path="/fast-api-ai")`를 적용합니다.
- 게이트웨이 경유 시 Swagger 문서(`/fast-api-ai/docs`)와 OpenAPI 스키마가 올바른 URL 프리픽스를 인식합니다.

---

## 4. 핵심 엔지니어링 구현 상세

### 4.1 비동기 수명 주기(Lifespan) 기반 Eureka 등록 및 해제
Spring Cloud Eureka와의 일관된 인스턴스 라이프사이클을 보장하기 위해 `@asynccontextmanager` 수명 주기를 구현했습니다.

```python
# core/eureka.py
@asynccontextmanager
async def lifespan(app: FastAPI):
    if settings.EUREKA_SERVER:
        await eureka_client.init_async(
            eureka_server=settings.EUREKA_SERVER,
            app_name=settings.APP_NAME,
            instance_port=settings.PORT,
            instance_host=settings.INSTANCE_IP,
        )
    yield
    if settings.EUREKA_SERVER:
        await eureka_client.stop_async()
```

### 4.2 컨테이너 및 로컬 환경 IP 바인딩 전략
- 네트워크 인터페이스 자동 감지 시 발생할 수 있는 가상 NIC 바인딩 오류를 방지하기 위해, Kubernetes Pod 환경에서는 `POD_IP` 환경변수를 우선 참조하고 로컬 환경에서는 `127.0.0.1`로 명시적 고정 바인딩을 수행합니다.

### 4.3 확장 가능한 프로젝트 디렉터리 레이아웃
```
fast-api-ai/
├── core/            # 설정(Config) 및 Eureka 연동 모듈
├── routes/          # 도메인별 APIRouter 정의
├── service/         # 비즈니스 로직 및 AI 모델 추론 계층
├── db/              # 데이터베이스 커넥션 및 모델
├── main.py          # 애플리케이션 엔트리포인트
└── requirements.txt # 런타임 및 AI 의존성 명세
```

### 4.4 비슷한 단지 찾기 (2026-12-24)

| 경로 (게이트웨이) | 설명 |
|---|---|
| `GET /fast-api-ai/similar/status` | 색인 상태 — 준비 여부(`ready`, `reason`), 만든 시각, 단지 수, 유형 8개 |
| `GET /fast-api-ai/similar/{propertyType}/{seq}?limit=5` | 그 단지와 닮은 단지 한 목록(`apt` 아파트 · `offi` 오피스텔 · `villa` 연립다세대, **같은 종류끼리만**). 20km 안에서만 고르고, 가까울수록 · 같은 구일수록 앞에 둡니다. 단지마다 평당가 · 준공 · 대표 평형 · 전세가율 · 초등학교 거리와 "왜 비슷한지" 문장(`reasons`)을 준다. 단독 · 다가구는 `NOT_SUPPORTED` |

- **만드는 법**: 기동하면 뒤쪽 스레드가 시군구 220곳을 차례로 읽어 단지마다 특징 12개를 모읍니다(단지 영역 넓이로 낸 단지 규모, 재작년 1월부터의 매매 평당가 가운데값 · 대표 평형 · 거래 건수, 전세 평당 보증금으로 낸 전세가율, 준공 연차, 가장 가까운 초등학교 · 중학교 · 공원 · 버스정류장 · 편의점 · 병원까지의 직선거리). 값을 로그로 펴고 표준화(StandardScaler)한 뒤 항목마다 무게를 곱해(평당가가 가장 큼) 유클리드 거리를 잽니다. 순위는 그 거리에 떨어진 거리 · 다른 시군구 · 다른 시도 벌점을 더해 매기고, 20km 를 넘는 단지는 내지 않습니다. k-평균(KMeans, 8개)으로 묶은 무리는 평균에서 가장 멀리 벗어난 특징으로 이름을 붙입니다(예: "전세가율 낮음 · 가격 높음 · 오래된 단지").
- **속도**: 전국 색인을 만드는 데 약 2분(로컬 실측 127초), 한 번 묻는 데 수십 ms 입니다. 전국을 한 문장으로 모으면 실거래 표를 통째로 훑어 33초가 걸려, 시군구마다 인덱스를 타는 짧은 문장으로 나눴습니다. 매일 06:40 다시 만듭니다.
- **안전장치**: DB 연결은 읽기 전용 트랜잭션을 기본값으로 겁니다(쓰기 문장은 DB 가 거절). DB 설정이 없거나 색인을 만드는 중이면 오류 대신 `ready:false` 로 답해 화면이 그 칸만 숨깁니다. 다시 만들다 실패하면 전에 만든 색인을 계속 씁니다.
- **확인 예**: 은마(대치동) → 개포주공6단지 · 개포주공7단지 · 신반포2 · 잠실 우성. 분당 시범삼성 → 양지마을(금호1) · 이매촌(동신9). 단지 300곳 표본에서 20km 를 넘은 결과는 0줄, 같은 구가 76% 였습니다.
- **종류마다 따로**(2026-12-24 추가): 오피스텔 5,421곳 · 연립다세대 25,363곳도 같은 방법으로 색인을 만듭니다. 두 종류는 실거래 표에 단지 키가 없어 시군구 · 읍면동 · 지번 · 이름으로 단지와 잇고, 건물 한 동이라 "단지 규모" 대신 "대지 넓이" 라고 적습니다. 확인 예: 대청타워(개포동 오피스텔) → 거평타운오피스텔 · 사이룩스 · 제일오피스텔. 대명이튼캐슬(망원동 연립다세대) → 아성뜨란채 · 연희베로니스. 세 종류를 든 뒤 메모리는 약 235MB 입니다.

### 현재 한계

- 가격을 예측하지 않습니다. 지난 거래로 닮은 단지를 고를 뿐입니다.
- 단독 · 다가구는 견주지 않습니다(읍면동마다 한 곳으로 모아 보여 주는 자리라 단지가 아닙니다). 재작년 1월부터 매매가 3건 이상이고 좌표가 있는 곳만 들어가 아파트 44,390곳 중 27,827곳(63%), 오피스텔 19,900곳 중 5,421곳, 연립다세대 26만 곳 중 25,363곳입니다.
- 지하철역 거리는 없습니다(역 위치 표가 아직 없습니다). 거리는 모두 직선거리입니다.
- 색인은 서버 메모리에만 있어 다시 띄우면 아파트 2분 · 오피스텔 30초 · 연립다세대 1분 동안 차례로 `ready:false` 입니다.
- 광주광역시 · 전라남도는 원천 실거래가 0건이라 색인에 없습니다.

---

## 5. 실행 및 개발 환경

### 로컬 실행
```bash
# 의존성 설치
pip install -r requirements.txt

# 단독 실행 (기본 포트 8000)
# 비슷한 단지 찾기를 켜려면 실거래 DB 읽기 계정을 환경변수로 준다(값은 저장소에 적지 않는다)
#   AI_DB_URL=jdbc:postgresql://<호스트>:<포트>/sjlab  (postgresql:// 꼴도 됨)
#   AI_DB_USERNAME=...  AI_DB_PASSWORD=...
#   SIMILAR_BUILD_ON_START=0  이면 기동할 때 색인을 만들지 않는다
python main.py

# 핫 리로드 실행
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### Docker 빌드 및 실행
```bash
docker build -t fast-api-ai .
docker run -p 8000:8000 -e EUREKA_SERVER=http://host.docker.internal:8761/eureka fast-api-ai
```

운영(쿠버네티스)에서는 Helm 차트가 Secret `openapi-db-credentials`(`url` · `username` · `password`, 부동산 서비스와 같은 읽기 계정)를 `optional: true` 로 넣습니다. Secret 이 없어도 파드는 뜨고 비슷한 단지 찾기만 `NOT_CONFIGURED` 로 꺼집니다. 메모리는 요청 384Mi · 한도 768Mi 입니다.

### API 문서 확인
- 로컬 단독: `http://localhost:8000/docs`
- 게이트웨이 경유: `http://localhost:8100/fast-api-ai/docs`

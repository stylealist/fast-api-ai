# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 프로젝트 개요

FastAPI 기반 백엔드 서비스(`fast-api-ai`)로, Spring Cloud 기반 MSA(Eureka + Gateway) 생태계에 클라이언트로 등록되어 동작하는 마이크로서비스입니다. Kubernetes 환경에서 Gateway 뒤에 배치되며, 이름에서 알 수 있듯 AI 기능을 담당합니다. 첫 기능은 **비슷한 단지 찾기**(2026-12-24, 임장 노트)이고, 유료 AI API 없이 우리 데이터로 직접 계산합니다.

## 개발 명령어

- 의존성 설치: `pip install -r requirements.txt`
- 로컬 서버 실행: `python main.py` (내부적으로 `uvicorn`을 `settings.PORT`(기본 8000)로 구동)
  - 리로드가 필요하면 `uvicorn main:app --host 0.0.0.0 --port 8000 --reload` 사용
- Docker 빌드/실행: `docker build -t fast-api-ai .` → `docker run -p 8000:8000 fast-api-ai`
- 테스트/린트: 현재 테스트 스위트(pytest 등)와 린터(ruff/black 등)가 구성되어 있지 않음. 새로 도입 시 `requirements.txt`에 명시할 것

## 아키텍처

- [main.py](main.py): FastAPI 앱 엔트리포인트. `eureka`를 `lifespan`으로 주입하고, `root_path="/fast-api-ai"`로 설정(Gateway 하위 경로 매핑용). 라우터는 여기서 `app.include_router()`로 명시적으로 등록해야 실제로 노출됨
- [core/config.py](core/config.py): `pydantic-settings` 기반 전역 설정 싱글턴(`settings`). `APP_NAME`, `PORT`, `EUREKA_SERVER`, `INSTANCE_IP`, 실거래 DB 접속(`AI_DB_URL`·`AI_DB_USERNAME`·`AI_DB_PASSWORD`)과 비슷한 단지 색인 시각(`SIMILAR_REBUILD_HOUR`·`SIMILAR_REBUILD_MINUTE`·`SIMILAR_BUILD_ON_START`)을 관리
  - `INSTANCE_IP`는 `POD_IP` 환경변수를 우선 사용하고, 없으면(로컬 개발) 무조건 `127.0.0.1`로 고정됨 — 이 값이 Eureka에 등록되는 주소이므로 임의로 IP 자동탐지 로직을 되살리지 말 것(과거 `socket` 기반 자동탐지 방식에서 의도적으로 변경된 이력이 주석으로 남아 있음)
- [core/eureka.py](core/eureka.py): `@asynccontextmanager`로 구현된 Eureka 등록/해제 로직. FastAPI `lifespan`에 주입되어 앱 시작 시 `eureka_client.init_async()`, 종료 시 `eureka_client.stop_async()` 호출
- [routes/](routes/): 도메인별 하위 폴더 + `APIRouter` 조합으로 구성(예: [routes/test/connect_test.py](routes/test/connect_test.py)는 `prefix="/test"`). 새 라우터를 추가하면 반드시 `main.py`에 `include_router()`로 등록해야 함
- [db/connection.py](db/connection.py): 실거래 DB **읽기 전용** 연결. url 은 JDBC 꼴(`jdbc:postgresql://…`, 운영 Secret `openapi-db-credentials` 그대로)도 받는다. 연결마다 `default_transaction_read_only=on` · `statement_timeout` 을 건다 — **이 서비스에서 DB 에 쓰지 말 것**(개발 DB = 운영 DB)
- [service/](service/): 계산 계층. [service/similar_complex.py](service/similar_complex.py) 가 비슷한 단지 색인을 만든다(아래 "비슷한 단지 찾기")

## 참고

- **부동산 실거래 조회는 이 저장소에 두지 않는다**(2026-10-12). 한동안 `routes/estate/` 로 서비스했지만,
  이 서비스는 AI 기능만 담기로 하고 `sj-lab-estate`(Spring Boot, 게이트웨이 `/estate/**`)로 옮겼다.
  옛 코드는 `sj-lab/trash/2026-10-12/fast-api-ai/` 에 있다. psycopg 는 비슷한 단지 찾기(2026-12-24)가 DB 를 읽게 되어 다시 켰다 — 조회 API 를 이 저장소에 되살리지는 말 것.
- `requirements.txt`에는 향후 AI/RAG 기능(PyTorch, transformers, OpenAI SDK, tiktoken, numpy/pandas 등)을 위한 의존성이 주석 처리된 채로 미리 정리되어 있음. 실제로 해당 기능을 구현할 때 필요한 항목만 주석 해제할 것(2026-12-24 numpy · scikit-learn · psycopg 를 켰다). **유료 AI API(OpenAI 등)는 쓰지 않는다**(사용자 지정) — 모델은 이 서버에서 직접 돌린다
- `Dockerfile`은 `python:3.12.7-slim` 기반이며 OpenCV 등 CNN 이미지 처리에 필요한 `libgl1-mesa-glx`, 빌드 도구용 `build-essential`, 헬스체크용 `curl`을 설치함 — 이미지 처리 관련 의존성을 추가로 쓸 경우 이 목록도 함께 검토할 것
- 커밋 메시지는 `[fix]`, `[feat]`, `[test]`, `[refactor]` 형태의 접두사 컨벤션을 사용함
- 코드 내 주석은 한글로 작성되어 있고 설정값의 의도(예: `INSTANCE_IP` 고정 이유)를 설명하는 용도로 쓰이는 경우가 많음 — 이런 맥락 주석은 삭제하지 말고 유지할 것

## 비슷한 단지 찾기 (2026-12-24)

- 경로: `GET /similar/status`(색인 상태) · `GET /similar/{propertyType}/{seq}?limit=`(`apt` · `offi` · `villa`, 게이트웨이 `/fast-api-ai/similar/...`). 로그인 불필요. **공개 API(`sj-lab-openapi`)가 `/v1/similar/{propertyType}/{seq}` 로 중계한다**(2026-12-24, 카탈로그 묶음 `ai`, 원천 이름 `fast-api-ai`). 그래서 이 경로나 응답 키(`ready` · `items` · `NOT_SUPPORTED` 등)를 바꾸면 카탈로그 설명도 함께 고친다. 상태 주소는 운영 정보라 공개하지 않고 관리자 수집 현황(`AiIndexStatusService`)이 읽는다 — 그 응답의 `types` · `complexes` · `built_at` · `ready` 를 바꿔도 관리자 쪽을 함께 고친다. 새 라우트를 더하면 `python C:\developer\workspace\sj-lab\scripts\check-feature-sync.py` 가 공개 API 판단을 요구한다. 옛 주소 `/similar/apt/{aptSeq}` 도 같은 라우트로 그대로 된다.
- **오피스텔 · 연립다세대도 본다**(같은 날 사용자 요청: "비슷한단지 기능이 오피스텔, 빌라다가구에도 있으면 좋겠어"). 종류마다 색인을 **따로** 둔다(`KINDS` · `KIND_ORDER`) — 아파트와 오피스텔을 한 목록에 섞으면 평당가 · 평형이 서로 다른 시장이라 이웃이 모두 한쪽으로 쏠린다. 표 이름 · 키 칸 · 이름 칸은 `KINDS` 한 곳에서 SQL 을 만들어 쓴다(`_sql_*`).
  - 오피스텔 · 연립다세대 거래 표는 단지 키가 없어 **(시군구, 읍면동, 지번, 이름) 자연키로** 단지 표와 잇는다(`natural: True`). 그래서 묶는 칸도 그 넷이다. 단지 표는 시군구마다 읽어 키로 맞춘다.
  - 거리 질의는 **그 시군구에서 색인에 든 단지만** 잰다(`seq = any(%(seqs)s)`). 연립다세대는 단지 표가 26.7만 줄이라 다 재면 한 곳에 몇 초다.
  - **단독 · 다가구(빌라 탭의 `…-S…` 키)는 견주지 않는다** — 읍면동마다 한 곳으로 모아 보여 주는 핀이라 "단지" 가 아니다. 200 + `available:false` + `NOT_SUPPORTED` 로 답하고 화면은 탭을 그리지 않는다.
  - 오피스텔 · 빌라는 건물 한 동이라 "단지 규모" 를 **"대지 넓이"** 로, 오래된 쪽 유형 이름을 "오래된 건물" 로 부른다(`size_label` · `size_words` · `size_reasons` · `age_words`). 화면 설명 창의 말(`SimilarComplexes.js` 의 `KIND_TEXT`)과 맞춰 둘 것.
  - **유형 이름이 겹치지 않게 한다**(같은 날). 오피스텔에서 "가격 낮음 · 오래된 건물" 이 두 무리에 붙어 서로 다른 유형이 같은 유형으로 읽혔다. 평소에는 평균에서 0.45 넘게 벗어난 특징을 세 개까지 쓰고, 앞서 붙인 이름과 같으면 다음 특징을 하나씩 더 붙인다(기준보다 약한 특징이어도). 아파트 이름은 그대로였다.
  - 2026-12-24 로컬 실측: 아파트 27,827곳 118.7초 · 오피스텔 5,421곳 29.9초 · 연립다세대 25,363곳 61.1초(차례로 만든다, 한 종류가 끝날 때마다 바꿔 끼운다). `GET /similar/status` 의 `types` 에 종류마다 상태가 있고 맨 위 칸은 아파트 값 그대로다(옛 화면 대비). 한 종류라도 실패하면 10분 뒤 다시 만든다.
- **기동하면 뒤쪽 스레드가 색인을 만든다**(전국 2분 안팎, 로컬 실측 127초). 그동안은 200 + `ready:false`(`BUILDING`) 다. 그 뒤 매일 06:40(한국 시각, 수집 배치가 끝난 뒤) 다시 만들고, 실패하면 전에 만든 색인을 계속 쓴다.
- **시군구마다 나눠 읽는다.** 전국을 한 문장으로 묶으면 실거래 표 전체를 훑어 33초였다. 시군구로 나누면 `(sgg_cd, deal_year, deal_month)` 인덱스를 타 한 곳에 0.2 ~ 2초다. 사이에 50ms 씩 쉰다(운영 DB 와 같은 인스턴스).
- **`+ 0` 을 지우지 말 것.** 전세 집계에서 `monthly_rent + 0 = 0` · `exclu_use_ar + 0 > 0` · `deposit + 0 > 0` 은 넓은 자연키 인덱스 대신 기간 인덱스를 타게 하려고 붙였다(5.9초 → 0.29초). 기간도 `deal_year >= 연도` 하나로 둔다(`deal_year * 100 + deal_month` 같은 식은 인덱스를 못 탄다).
- 평형 식은 `sj-lab-estate` 와 같다(`round(전용 ÷ 3.3058 ÷ 0.75)`). 해제 거래(`cdeal_type='O'`)는 뺀다. 주변 시설 거리는 KNN(`geom <-> 점`)으로 고르고 지구 거리(m)로 다시 잰다 — 편의점 표의 `geom` 을 `ST_SetSRID` 로 감싸지 말 것(인덱스를 잃는다).
- 특징 12개(평당가 · 전세가율 · 준공 연차 · 대표 평형 · 단지 규모 · 거래량 · 초등학교 · 중학교 · 공원 · 버스정류장 · 편의점 · 병원 거리)를 표준화하고 무게를 곱해 유클리드 거리(특징 거리)를 잰다.
  - **단지 규모**(2026-12-24 사용자 요청: "단지수도 고려해 줄 수 있어?")는 세대수가 아니라 **단지 영역(필지) 넓이**다 — 실거래 원천에 세대수가 없다. `estate.apt_complex.boundary`(3857)의 넓이에 cos²(위도)를 곱해 되돌린다(geography 값과 0.2% 안쪽, 4.4만 개 0.1초). 로그로 펴고 300㎡ ~ 40만㎡ 로 자르며 없으면(0.5%) 가운데값, 무게 0.8. 필지를 같이 쓰는 단지(개포주공6 · 7)는 넓이가 같고 몇 곳(파크리오)은 작게 잡혀 있다. 진짜 세대수는 K-apt(공동주택관리정보시스템)를 받아야 한다. 이유 줄에는 1.5배 안쪽이면 "단지 규모 비슷", 두 배 넘게 다르면 "단지 더 큼/작음" 을 붙인다. 화면 설명 창(`sj-lab-estate-web` `SimilarComplexes.js` 의 `CRITERIA`)도 함께 고쳤다. 무게는 300곳으로 재서 정했다 — 규모 무게 0 · 0.8 · 1.2 에서 넓이가 두 배 안쪽인 결과가 54% · 70% · 79%, 평당가 차이 가운데값이 10.9% · 11.3% · 11.8% 였다. 넓이가 어림값이라 평당가를 덜 흔드는 0.8 로 두었다.
- **결과는 한 목록이고 20km 안에서만 고른다**(같은 날 사용자 지적으로 바꿈). 처음 판은 `scope=near|sido|all` 로 가까운 곳 · 같은 시도 · 전국을 따로 골랐는데 "같은 시도는 경기도 · 서울 단위라 보던 지역과 너무 다르다" 는 말을 들었다. 지금은 `sqrt(특징 거리² + 벌점²)` 으로 순위를 매기고 벌점은 `0.09 × km + 0.25 × (다른 시군구) + 0.35 × (다른 시도)` 다(`GEO_*` 상수). 단지 300곳 표본에서 20km 를 넘은 결과 0줄 · 가장 먼 곳 17.5km · 같은 구 76% 였다. `scope` 는 이제 받지 않는다(옛 화면이 붙여 보내도 FastAPI 가 무시한다). k-평균(8개)으로 "단지 유형" 이름을 붙인다. **가격을 예측하지 않는다**(임장 노트가 하지 않는 일).
- 재작년 1월부터 매매가 3건 이상이고 좌표가 있는 아파트만 색인에 든다(2026-12-24 기준 27,827 / 44,390곳). 빠진 단지는 `available:false` + `NOT_IN_INDEX` 로 답하고 화면은 그 사실을 적는다.
- 메모리는 로컬 실측 약 220MB(아파트만) → 세 종류를 든 뒤 약 235MB(전용 메모리)다. 차트는 요청 384Mi · 한도 768Mi 라 그대로 둔다.
- 로컬 실행: DB 값은 `sj-lab/.claude/settings.local.json` 의 `ESTATE_DB_URL`·`ESTATE_DB_USERNAME`·`ESTATE_DB_PASSWORD` 를 `AI_DB_*` 로 넣어 띄운다(값을 파일에 적지 말 것). 설정이 없으면 그 기능만 꺼진다(`NOT_CONFIGURED`).

## README 유지 규칙

- **이 저장소에 기능·API·화면·실행 방법·설정(환경변수/시크릿)·배포 방식이 추가되거나 바뀌면, 같은 작업에서 `README.md`도 함께 갱신할 것.** 코드만 고치고 README를 그대로 두지 말 것.
- 갱신 대상 예: 새 엔드포인트·화면·모듈, 빌드/실행 명령 변경, 포트·의존 서비스 변경, 환경변수·Secret 추가, 배포 절차 변경, 해결한 이슈·새로 생긴 한계.
- **README는 면접관·처음 보는 사람이 읽는 문서**다(이 프로젝트는 포트폴리오). 사용자·리뷰어 관점의 설명(무엇을·왜·어떻게 확인하는지)은 README에, 에이전트/내부 작업 규칙은 이 문서(CLAUDE.md)에 둔다.
- 문구가 실제 코드와 어긋나지 않는지 확인하고, 구현되지 않은 기능을 적지 말 것. 한계·미구현 항목은 숨기지 말고 "현재 한계"에 적는다.

## 통합 허브

저장소를 넘나드는 작업(DB → 백엔드 → 디스커버리 → 게이트웨이 → 프론트엔드)의 총괄 기준 저장소는 `C:\developer\workspace\sj-lab`입니다. 시스템 전체 구조·API 계약은 그 저장소의 `docs/system-architecture.md`, 로컬 포트·기동 순서·CORS는 `docs/dev-environment.md`에 있고, MCP(GitHub/DB)와 로컬 비밀값도 그 저장소에서만 관리합니다.
# app/main.py
import sys
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI
from core.eureka import eureka  # 분리한 eureka 가져오기
from core.config import settings    # 분리한 설정 가져오기
from routes.test.connect_test import router as test_router
from routes.similar.similar_complex import router as similar_router
from service.similar_complex import similar_index


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 비슷한 단지 색인은 뒤에서 만든다(전국 2~3분). 기다리지 않고 바로 Eureka 에 등록해
    # 그동안에도 /test/health 와 /similar/status(ready:false) 가 답하게 한다.
    similar_index.start_background()
    async with eureka(app):
        yield
    similar_index.stop()


# FastAPI 앱 생성 (lifespan 주입)
app = FastAPI(lifespan=lifespan, root_path="/fast-api-ai")

# [핵심] 여기서 라우터를 앱에 등록합니다!
app.include_router(test_router, tags=["Connect Test"])
# 비슷한 단지 찾기(2026-12-24) — 임장 노트 단지 상세의 "비슷한 단지" 칸
app.include_router(similar_router, tags=["Similar Complex"])
# 부동산 실거래 조회는 2026-10-12 에 sj-lab-estate(Spring Boot)로 옮겼다.
# 이 서비스는 AI 기능만 담는다 — 옛 코드는 sj-lab/trash/2026-10-12/fast-api-ai/ 에 있다.

if __name__ == "__main__":
    # 포트 정보도 settings에서 가져옴
    uvicorn.run(app, host="0.0.0.0", port=settings.PORT)

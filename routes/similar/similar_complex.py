# routes/similar/similar_complex.py
"""
비슷한 단지 찾기 API(2026-12-24). 게이트웨이 경로는 /fast-api-ai/similar/...

- GET /similar/status               색인 상태(준비됐는지 · 단지 수 · 유형 목록)
- GET /similar/apt/{apt_seq}?limit=  그 단지와 비슷한 단지(20km 안, 한 목록)

처음 판에는 scope(near · sido · all)가 있었다. 사용자 지적으로 한 목록으로 합쳐 지금은 받지 않는다 —
옛 화면이 scope 를 붙여 보내도 FastAPI 가 모르는 파라미터를 무시하므로 그대로 동작한다.

공공 실거래로 만든 결과라 로그인 없이 부를 수 있다(회원 기록은 읽지 않는다).
색인이 아직 없거나 DB 설정이 없으면 오류가 아니라 200 + ready:false 로 답한다 —
화면이 그 칸만 숨길 수 있게 한다(sj-lab-estate 의 status 와 같은 규칙).
"""
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from service.similar_complex import similar_index

router = APIRouter(prefix="/similar")

APT_SEQ_PATTERN = re.compile(r"^\d{5}-\d{1,10}$")


@router.get("/status")
def similar_status():
    return JSONResponse(similar_index.status(), headers={"Cache-Control": "no-store"})


@router.get("/apt/{apt_seq}")
def similar_apt(apt_seq: str, limit: int = 5):
    if not APT_SEQ_PATTERN.match(apt_seq):
        raise HTTPException(status_code=400, detail={"code": "INVALID_APT_SEQ", "message": "단지 키 형식이 아닙니다(예: 11680-3674)"})
    body = similar_index.lookup(apt_seq, limit)
    # 색인은 하루 한 번 바뀐다. 준비 전 응답은 담아 두지 않는다(곧 바뀐다).
    cache = "public, max-age=600" if body.get("ready") else "no-store"
    return JSONResponse(body, headers={"Cache-Control": cache})

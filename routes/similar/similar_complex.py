# routes/similar/similar_complex.py
"""
비슷한 단지 찾기 API(2026-12-24). 게이트웨이 경로는 /fast-api-ai/similar/...

- GET /similar/status                       색인 상태(준비됐는지 · 단지 수 · 유형 목록, 종류별은 types)
- GET /similar/{property_type}/{seq}?limit=  그 단지와 비슷한 단지(20km 안, 같은 종류만, 한 목록)
  property_type 은 화면의 매물 종류와 같다 — apt · offi · villa. 빌라 탭은 키 꼴로 연립 · 다세대(…-R…)만 받고,
  단독 · 다가구(…-S…)는 읍면동 대표 핀이라 견줄 단지가 없어 available:false 로 답한다(2026-12-24).

처음 판에는 scope(near · sido · all)가 있었다. 사용자 지적으로 한 목록으로 합쳐 지금은 받지 않는다 —
옛 화면이 scope 를 붙여 보내도 FastAPI 가 모르는 파라미터를 무시하므로 그대로 동작한다.

공공 실거래로 만든 결과라 로그인 없이 부를 수 있다(회원 기록은 읽지 않는다).
색인이 아직 없거나 DB 설정이 없으면 오류가 아니라 200 + ready:false 로 답한다 —
화면이 그 칸만 숨길 수 있게 한다(sj-lab-estate 의 status 와 같은 규칙).
"""
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from service.similar_complex import kind_of, similar_index

router = APIRouter(prefix="/similar")

# 아파트 11680-3674 · 오피스텔 28177-Oda605e251c966 · 연립 11500-R7ecff6c440a89 · 단독 11680-S1168010100
SEQ_PATTERN = re.compile(r"^\d{5}-[A-Za-z0-9]{1,24}$")
PROPERTY_TYPES = ("apt", "offi", "villa")


@router.get("/status")
def similar_status():
    return JSONResponse(similar_index.status(), headers={"Cache-Control": "no-store"})


@router.get("/{property_type}/{seq}")
def similar_complexes(property_type: str, seq: str, limit: int = 5):
    if property_type not in PROPERTY_TYPES:
        raise HTTPException(status_code=400, detail={"code": "INVALID_PROPERTY_TYPE", "message": "매물 종류는 apt · offi · villa 중 하나입니다"})
    if not SEQ_PATTERN.match(seq):
        raise HTTPException(status_code=400, detail={"code": "INVALID_APT_SEQ", "message": "단지 키 형식이 아닙니다(예: 11680-3674)"})
    kind = kind_of(property_type, seq)
    if kind is None:
        body = {
            "ready": True,
            "property_type": property_type,
            "apt_seq": seq,
            "available": False,
            "reason": "NOT_SUPPORTED",
            "message": "단독 · 다가구는 읍면동마다 한 곳으로 모아 보여 주어 단지끼리 견줄 수 없습니다",
            "items": [],
        }
        return JSONResponse(body, headers={"Cache-Control": "public, max-age=600"})
    body = similar_index.lookup(kind, seq, limit)
    # 색인은 하루 한 번 바뀐다. 준비 전 응답은 담아 두지 않는다(곧 바뀐다).
    cache = "public, max-age=600" if body.get("ready") else "no-store"
    return JSONResponse(body, headers={"Cache-Control": cache})
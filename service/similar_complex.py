# service/similar_complex.py
"""
비슷한 단지 찾기(2026-12-24, 임장 노트 "후보 고르기").

마음에 든 단지와 **가격대 · 준공 · 평형 · 단지 규모 · 거래량 · 전세가율 · 주변 시설 거리**가 비슷한 단지를
골라 준다. 유료 AI API 를 쓰지 않고 우리 실거래로 직접 만든다.

**매물 종류마다 색인을 따로 만든다**(같은 날 사용자 요청: "오피스텔, 빌라다가구에도 있으면 좋겠어").
아파트(`apt`) · 오피스텔(`offi`) · 연립 · 다세대(`rh`) 세 가지다. 종류가 다르면 평당가 자체가 다른 세상이라
한 색인에 섞지 않는다. 단독 · 다가구는 지도에서 읍면동마다 한 핀으로 모아 보여 주는 것이라 단지가 없어 넣지 않는다.

만드는 순서(하루 한 번, 서버 메모리에만 둔다)
  1. 시군구마다 ① 재작년 1월부터(약 2 ~ 3년)의 매매(평당가 가운데값 · 대표 평형 · 건수)를 먼저 모으고
     매매가 3건 이상인 단지만 남긴다. ② 그 단지들의 좌표 · 준공 · 단지 영역 넓이 ③ 같은 기간 전세
     (평당 보증금 가운데값) ④ 가장 가까운 초등학교 · 공원 · 버스정류장 · 편의점 · 병원까지의 직선거리.
     **전국을 한 문장으로 모으지 않는다** — 표 전체를 훑어 33초가 걸렸다(2026-12-24 실측).
     시군구로 나누면 인덱스를 타서 한 곳에 0.2 ~ 2초다. 단지 표도 시군구마다 읽는다 — 연립 · 다세대 표가
     26만 개라 한꺼번에 올리면 그것만으로 메모리를 수백 MB 쓴다(기준을 넘는 곳은 2.5만 개).
  2. 특징을 표준화(StandardScaler)하고 항목마다 무게를 곱한다.
  3. k-평균(KMeans)으로 단지를 8가지 유형으로 묶고, 유형마다 두드러진 특징으로 이름을 붙인다.
  4. 물어보면 **20km 안**의 같은 종류 단지 중에서 "특징 거리 + 떨어진 거리 벌점" 이 가장 작은 단지를 돌려준다.
     한때 가까운 곳 · 같은 시도 · 전국을 따로 골랐는데(2026-12-24 처음 판) 사용자 지적으로 한 목록이 됐다 —
     "같은 시도는 경기도 · 서울 단위라 내가 보던 지역과 너무 다르다" · "가까운 곳인데 20km 넘는 곳도 있다".
     그래서 범위는 20km 로 못 박고, 그 안에서는 가까울수록 · 같은 구일수록 · 같은 시도일수록 앞에 둔다.

**가격을 예측하지 않는다**(임장 노트가 하지 않는 일). 지난 거래로 "닮은 단지" 를 고를 뿐이다.
"""
import datetime as dt
import logging
import math
import threading
import time

from core.config import settings
from db.connection import connect, db_configured

logger = logging.getLogger("uvicorn")

KST = dt.timezone(dt.timedelta(hours=9))

# 거래가 이보다 적으면 평당가가 흔들려 색인에 넣지 않는다
MIN_TRADES = 3
MIN_RENTS = 3
# 올해를 빼고 몇 해 전 1월부터 볼지
WINDOW_YEARS = 2
# 후보 범위(km). 이보다 먼 단지는 아무리 닮아도 내지 않는다.
NEAR_KM = 20.0
# 순위 벌점(특징 거리와 같은 단위). 특징 거리는 무게를 곱한 표준화 값의 유클리드 거리다.
# 1km 마다 · 다른 시군구 · 다른 시도. 특징 거리와 제곱합으로 더한다(sqrt(특징² + 벌점²)).
GEO_PER_KM = 0.09
GEO_OTHER_SGG = 0.25
GEO_OTHER_SIDO = 0.35
MAX_LIMIT = 10
CLUSTER_COUNT = 8
# 거리 특징의 상한(m). 시골 단지는 시설이 수십 km 떨어져 있어 그대로 두면 그 한 칸이 거리를 다 먹는다.
DIST_CAP_M = 5000.0

# (키, 화면 이름, 무게). 무게는 표준화한 값에 곱한다 — 평당가를 가장 크게 둔다.
# 종류마다 이름만 바뀌는 칸("size")은 KINDS 의 size_label 로 덮어쓴다.
FEATURES = [
    ("price", "평당가", 2.2),
    ("jeonse", "전세가율", 0.9),
    ("age", "준공 연차", 1.3),
    ("pyeong", "대표 평형", 1.2),
    ("size", "단지 규모", 0.8),
    ("volume", "거래량", 0.6),
    ("elem_m", "초등학교 거리", 0.9),
    ("mid_m", "중학교 거리", 0.5),
    ("park_m", "공원 거리", 0.5),
    ("bus_m", "버스정류장 거리", 0.4),
    ("conv_m", "편의점 거리", 0.4),
    ("hosp_m", "병원 거리", 0.4),
]

# 유형 이름. (특징, 높을 때, 낮을 때). 거리는 낮을수록 "가까움" 이다.
CLUSTER_WORDS = {
    "price": ("가격 높음", "가격 낮음"),
    "jeonse": ("전세가율 높음", "전세가율 낮음"),
    "age": ("오래된 단지", "신축"),
    "pyeong": ("큰 평형", "작은 평형"),
    "size": ("대단지", "소규모 단지"),
    "volume": ("거래 많음", "거래 적음"),
    "elem_m": ("초등학교 멂", "초등학교 가까움"),
    "mid_m": ("중학교 멂", "중학교 가까움"),
    "park_m": ("공원 멂", "공원 가까움"),
    "bus_m": ("버스정류장 멂", "버스정류장 가까움"),
    "conv_m": ("생활시설 멂", "생활시설 가까움"),
    "hosp_m": ("병원 멂", "병원 가까움"),
}

# 매물 종류. 표 이름은 여기 박아 두고 SQL 에 끼워 넣는다(사용자 입력이 들어가지 않는다).
# - natural: 거래 표에 단지 키가 없어 (읍면동, 지번, 이름)으로 단지와 잇는다. sj-lab-estate 의 핀 질의와 같은 짝이다.
# - size_*: 오피스텔 · 빌라는 한 필지에 건물 하나라 "단지 규모" 대신 "대지 넓이" 로 부른다.
# - api: 화면이 부르는 경로 조각(`/similar/{api}/{seq}`)이자 응답의 property_type.
KINDS = {
    "apt": {
        "label": "아파트",
        "api": "apt",
        "complex": "estate.apt_complex",
        "seq": "apt_seq",
        "name": "apt_nm",
        "trade": "estate.apt_trade",
        "rent": "estate.apt_rent",
        "natural": False,
        "size_label": "단지 규모",
        "size_words": ("대단지", "소규모 단지"),
        "size_reasons": ("단지 규모 비슷", "단지 더 큼", "단지 더 작음"),
    },
    "offi": {
        "label": "오피스텔",
        "api": "offi",
        "complex": "estate.offi_complex",
        "seq": "offi_seq",
        "name": "offi_nm",
        "trade": "estate.offi_trade",
        "rent": "estate.offi_rent",
        "natural": True,
        "size_label": "대지 넓이",
        "size_words": ("넓은 대지", "좁은 대지"),
        "size_reasons": ("대지 넓이 비슷", "대지 더 넓음", "대지 더 좁음"),
        "age_words": ("오래된 건물", "신축"),
    },
    "rh": {
        "label": "연립 · 다세대",
        "api": "villa",
        "complex": "estate.rh_complex",
        "seq": "rh_seq",
        "name": "mhouse_nm",
        "trade": "estate.rh_trade",
        "rent": "estate.rh_rent",
        "natural": True,
        "size_label": "대지 넓이",
        "size_words": ("넓은 대지", "좁은 대지"),
        "size_reasons": ("대지 넓이 비슷", "대지 더 넓음", "대지 더 좁음"),
        "age_words": ("오래된 건물", "신축"),
    },
}
# 만드는 순서. 아파트를 먼저 끝내 바로 쓸 수 있게 한다.
KIND_ORDER = ["apt", "offi", "rh"]

SQL_SIDO = "select sido_cd, sido_nm from public.g_sido"
SQL_SGG_NAMES = "select sgg_cd, sgg_nm from public.g_sgg"


def _sql_sggs(k):
    return f"select distinct sgg_cd from {k['complex']} where lon is not null and lat is not null and sgg_cd is not null"


# 단지 규모(2026-12-24 사용자 요청: "단지수도 고려해 줄 수 있어?"). 실거래 원천에 세대수가 없어
# **지도에 그린 단지 영역(필지) 넓이**로 대신한다 — 좌표가 있는 단지의 99.5% 에 있고 거래량과 상관 0.64.
# 영역은 3857 이라 넓이가 위도만큼 부풀려진다. geography 로 바꾸면 4.4만 개를 다시 투영해야 해서
# cos²(위도)를 곱해 되돌린다(위도 37도에서 오차 1% 안쪽). 필지를 같이 쓰는 단지(개포주공6 · 7)는 넓이가 같다.
def _sql_complexes(k):
    return f"""
select c.{k['seq']}, c.umd_nm, c.jibun, c.{k['name']}, c.build_year, c.lon, c.lat,
       case when c.boundary is not null
            then st_area(c.boundary) * power(cos(radians(c.lat)), 2) end as site_m2
  from {k['complex']} c
 where c.sgg_cd = %(sgg)s and c.lon is not null and c.lat is not null and c.{k['seq']} is not null
"""


# 분양 평형 식은 sj-lab-estate 와 같다(전용 ÷ 3.3058 ÷ 0.75). 해제된 거래('O')는 뺀다.
# `+ 0` 은 넓은 자연키 인덱스 대신 (sgg_cd, deal_year, deal_month) 인덱스를 타게 하려고 붙였다
# (전세는 이것 하나로 5.9초 → 0.29초, 2026-12-24 실측).
# 묶는 키: 아파트는 단지 키(apt_seq), 오피스텔 · 빌라는 (읍면동, 지번, 이름) 세 칸이다.
def _group_cols(k):
    return "apt_seq" if not k["natural"] else f"umd_nm, jibun, {k['name']}"


def _sql_trade(k):
    g = _group_cols(k)
    not_null = "apt_seq is not null" if not k["natural"] else f"{k['name']} is not null"
    return f"""
select {g}, count(*)::int as n,
       percentile_cont(0.5) within group (
           order by deal_amount::float8 / greatest(1, round(exclu_use_ar / 3.3058 / 0.75))) as ppp,
       mode() within group (order by greatest(1, round(exclu_use_ar / 3.3058 / 0.75))::int) as main_pyeong
  from {k['trade']}
 where sgg_cd = %(sgg)s and deal_year >= %(year)s
   and coalesce(cdeal_type, '') <> 'O'
   and exclu_use_ar + 0 > 0 and deal_amount + 0 > 0 and {not_null}
 group by {g}
"""


def _sql_rent(k):
    g = _group_cols(k)
    not_null = "apt_seq is not null" if not k["natural"] else f"{k['name']} is not null"
    return f"""
select {g}, count(*)::int as n,
       percentile_cont(0.5) within group (
           order by deposit::float8 / greatest(1, round(exclu_use_ar / 3.3058 / 0.75))) as jpp
  from {k['rent']}
 where sgg_cd = %(sgg)s and deal_year >= %(year)s
   and monthly_rent + 0 = 0 and exclu_use_ar + 0 > 0 and deposit + 0 > 0 and {not_null}
 group by {g}
"""


# 가장 가까운 한 곳은 KNN(`geom <-> 점`)으로 인덱스를 타고, 돌려주는 거리는 지구 거리(m)로 다시 잰다.
# 편의점 표는 SRID 가 0 으로 적혀 있지만 값은 3857 이라 컬럼을 감싸지 않는다(sj-lab-estate 와 같은 규칙).
# 매매 기준을 넘은 단지만 잰다(`= any`) — 연립 · 다세대는 시군구 하나에 수천 곳이라 다 재면 열 배가 넘게 걸린다.
def _sql_distance(k):
    return f"""
with c as (
  select {k['seq']} as seq,
         ST_Transform(ST_SetSRID(ST_MakePoint(lon, lat), 4326), 3857) as p,
         ST_SetSRID(ST_MakePoint(lon, lat), 4326)::geography as g
    from {k['complex']}
   where sgg_cd = %(sgg)s and {k['seq']} = any(%(seqs)s) and lon is not null and lat is not null)
select c.seq,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.school x
    where x.school_level = '초등학교' and coalesce(x.operation_state, '') not in ('폐교', '폐지')
    order by x.geom <-> c.p limit 1) as elem_m,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.school x
    where x.school_level = '중학교' and coalesce(x.operation_state, '') not in ('폐교', '폐지')
    order by x.geom <-> c.p limit 1) as mid_m,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.park x
    order by x.geom <-> c.p limit 1) as park_m,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.bus_stop_info x
    order by x.geom <-> c.p limit 1) as bus_m,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.convenience_store x
    order by x.geom <-> c.p limit 1) as conv_m,
  (select round(ST_Distance(ST_Transform(x.geom, 4326)::geography, c.g))::int from map.hospital x
    order by x.geom <-> c.p limit 1) as hosp_m
from c
"""


DIST_KEYS = ["elem_m", "mid_m", "park_m", "bus_m", "conv_m", "hosp_m"]


def kind_of(property_type: str, seq: str):
    """화면의 매물 종류 + 단지 키 → 색인 종류. 빌라 탭은 키 꼴로 연립(R) · 단독(S)을 가른다. 없으면 None."""
    if property_type == "apt":
        return "apt"
    if property_type == "offi":
        return "offi"
    if property_type == "villa":
        part = seq.split("-", 1)[1] if "-" in seq else ""
        if part.startswith("R"):
            return "rh"
        return None  # 단독 · 다가구(S)
    return None


def _feature_labels(k):
    return [k["size_label"] if key == "size" else label for key, label, _ in FEATURES]


def _haversine_km(lat1, lon1, lats, lons):
    import numpy as np

    r = 6371.0088
    p1 = math.radians(lat1)
    p2 = np.radians(lats)
    dp = p2 - p1
    dl = np.radians(lons) - math.radians(lon1)
    a = np.sin(dp / 2) ** 2 + math.cos(p1) * np.cos(p2) * np.sin(dl / 2) ** 2
    return 2 * r * np.arcsin(np.sqrt(a))


class SimilarComplexIndex:
    def __init__(self):
        self._lock = threading.Lock()
        # 종류 → 다 만든 색인. 종류 하나를 다 만들 때마다 사전을 통째로 바꿔 끼운다(읽는 쪽은 잠그지 않는다)
        self._data = {}
        self._building = False
        self._building_kind = None
        self._last_error = {}
        self._progress = None
        self._thread = None
        self._stop = threading.Event()

    # ---------- 상태 ----------

    def _kind_reason(self, kind):
        if not db_configured():
            return "NOT_CONFIGURED"
        if kind in self._data:
            return "READY"
        if self._building:
            return "BUILDING"
        if self._last_error.get(kind):
            return "FAILED"
        return "WAITING"

    def _kind_status(self, kind) -> dict:
        k = KINDS[kind]
        data = self._data.get(kind)
        body = {
            "type": kind,
            "property_type": k["api"],
            "label": k["label"],
            "ready": data is not None,
            "reason": self._kind_reason(kind),
            "building": self._building_kind == kind,
            "features": _feature_labels(k),
        }
        if self._last_error.get(kind) and data is None:
            body["error"] = self._last_error[kind]
        if data is not None:
            body.update(
                {
                    "built_at": data["built_at"],
                    "build_seconds": data["build_seconds"],
                    "window_from": data["window_from"],
                    "complexes": len(data["seq"]),
                    "complexes_with_coords": data["with_coords"],
                    "clusters": [
                        {"id": i, "label": c["label"], "size": c["size"]} for i, c in enumerate(data["clusters"])
                    ],
                }
            )
        return body

    def status(self) -> dict:
        # 맨 위 칸은 아파트 값이다(처음 판과 같은 꼴 — 옛 화면이 그대로 읽는다). 종류별은 types 에 있다.
        body = self._kind_status("apt")
        body.pop("type", None)
        body.update(
            {
                "building": self._building,
                "building_type": self._building_kind,
                "progress": self._progress,
                "near_km": NEAR_KM,
                "types": [self._kind_status(kind) for kind in KIND_ORDER],
            }
        )
        return body

    # ---------- 만들기 ----------

    def start_background(self):
        if not db_configured():
            logger.warning("비슷한 단지: AI_DB_URL · AI_DB_USERNAME · AI_DB_PASSWORD 가 없어 꺼 둡니다")
            return
        self._thread = threading.Thread(target=self._loop, name="similar-index", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()

    def _loop(self):
        if settings.SIMILAR_BUILD_ON_START:
            self._safe_build()
        while not self._stop.is_set():
            # 한 종류라도 못 만들었으면 10분 뒤 다시 해 본다
            complete = all(kind in self._data for kind in KIND_ORDER)
            wait = self._seconds_until_next() if complete else 600
            if self._stop.wait(wait):
                break
            self._safe_build()

    def _seconds_until_next(self) -> float:
        now = dt.datetime.now(KST)
        target = now.replace(hour=settings.SIMILAR_REBUILD_HOUR, minute=settings.SIMILAR_REBUILD_MINUTE, second=0, microsecond=0)
        if target <= now:
            target += dt.timedelta(days=1)
        return max(60.0, (target - now).total_seconds())

    def _safe_build(self):
        with self._lock:
            if self._building:
                return
            self._building = True
        try:
            for kind in KIND_ORDER:
                if self._stop.is_set():
                    break
                self._building_kind = kind
                try:
                    built = self._build(kind)
                    self._data = {**self._data, kind: built}
                    self._last_error.pop(kind, None)
                except Exception as e:  # 실패해도 전에 만든 색인은 그대로 쓴다. 다음 종류는 계속 만든다
                    self._last_error[kind] = type(e).__name__
                    logger.exception("비슷한 단지(%s): 색인 만들기 실패 — 전에 만든 색인을 계속 씁니다", kind)
        finally:
            self._building = False
            self._building_kind = None
            self._progress = None

    def _build(self, kind) -> dict:
        import numpy as np
        from sklearn.cluster import KMeans
        from sklearn.preprocessing import StandardScaler

        k = KINDS[kind]
        natural = k["natural"]
        started = time.time()
        # 재작년 1월부터(2026-12-24). 작년 1월부터로 두었더니 좌표가 있는 44,390곳 중 25,087곳(57%)만
        # 들어갔다 — 작은 단지는 한 해에 매매가 한두 건뿐이다.
        year = dt.datetime.now(KST).year - WINDOW_YEARS
        items = []
        sido_names = {}
        sgg_names = {}
        with_coords = 0
        sql_complexes, sql_trade, sql_rent, sql_distance = _sql_complexes(k), _sql_trade(k), _sql_rent(k), _sql_distance(k)
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute(SQL_SIDO)
                for sido_cd, sido_nm in cur.fetchall():
                    sido_names[str(sido_cd)] = sido_nm
                cur.execute(SQL_SGG_NAMES)
                for sgg_cd, sgg_nm in cur.fetchall():
                    sgg_names[str(sgg_cd)] = sgg_nm
                cur.execute(_sql_sggs(k))
                sggs = sorted(str(r[0]) for r in cur.fetchall())
                for i, sgg in enumerate(sggs):
                    if self._stop.is_set():
                        raise RuntimeError("stopped")
                    self._progress = {"type": kind, "done": i, "total": len(sggs)}
                    args = {"sgg": sgg, "year": year}

                    # ① 매매 — 기준(3건)을 넘는 단지만 남긴다
                    cur.execute(sql_trade, args)
                    trades = {}
                    for rec in cur.fetchall():
                        key = rec[0] if not natural else tuple(rec[:3])
                        n, ppp, main_pyeong = rec[-3:]
                        if n >= MIN_TRADES and ppp is not None:
                            trades[key] = (n, float(ppp), main_pyeong)
                    if not trades:
                        continue

                    # ② 단지(좌표 · 준공 · 넓이) — 이 시군구만
                    cur.execute(sql_complexes, args)
                    picked = {}
                    for seq, umd_nm, jibun, name, build_year, lon, lat, site_m2 in cur.fetchall():
                        with_coords += 1
                        key = seq if not natural else (umd_nm, jibun, name)
                        t = trades.get(key)
                        if t is None:
                            continue
                        picked[seq] = {
                            "apt_seq": seq,
                            "sgg_cd": sgg,
                            "apt_nm": name,
                            "umd_nm": umd_nm,
                            "build_year": build_year,
                            "lon": float(lon),
                            "lat": float(lat),
                            "sgg_nm": sgg_names.get(sgg),
                            "site_m2": float(site_m2) if site_m2 and site_m2 > 0 else None,
                            "trade_n": t[0],
                            "ppp": t[1],
                            "main_pyeong": t[2],
                            "_key": key,
                        }
                    if not picked:
                        continue
                    by_key = {r["_key"]: r for r in picked.values()}

                    # ③ 전세
                    cur.execute(sql_rent, args)
                    for rec in cur.fetchall():
                        key = rec[0] if not natural else tuple(rec[:3])
                        r = by_key.get(key)
                        if r is not None:
                            r["rent_n"] = rec[-2]
                            r["jpp"] = float(rec[-1]) if rec[-1] is not None else None

                    # ④ 주변 시설 거리 — 남은 단지만
                    cur.execute(sql_distance, {"sgg": sgg, "seqs": list(picked.keys())})
                    for rec in cur.fetchall():
                        r = picked.get(rec[0])
                        if r is not None:
                            for key, value in zip(DIST_KEYS, rec[1:]):
                                r[key] = value
                    for r in picked.values():
                        r.pop("_key", None)
                        items.append(r)
                    # 운영 DB 와 같은 인스턴스라 쉬지 않고 몰아치지 않는다
                    time.sleep(0.05)

        if len(items) < CLUSTER_COUNT * 10:
            raise RuntimeError("단지가 너무 적습니다")
        this_year = dt.datetime.now(KST).year

        def col(key, transform, default=None):
            values = []
            for r in items:
                v = transform(r)
                values.append(np.nan if v is None else v)
            arr = np.array(values, dtype=float)
            fill = np.nanmedian(arr) if default is None else default
            arr[np.isnan(arr)] = fill
            return arr

        def jeonse(r):
            if (r.get("rent_n") or 0) >= MIN_RENTS and r.get("jpp"):
                return min(1.5, max(0.1, r["jpp"] / r["ppp"]))
            return None

        raw = {
            "price": col("price", lambda r: math.log(r["ppp"])),
            "jeonse": col("jeonse", jeonse),
            "age": col("age", lambda r: min(60, max(0, this_year - r["build_year"])) if r.get("build_year") else None),
            "pyeong": col("pyeong", lambda r: math.log(min(100, max(5, r["main_pyeong"]))) if r.get("main_pyeong") else None),
            # 넓이는 수백 ㎡ ~ 수십만 ㎡ 로 퍼져 있어 로그로 편다. 필지를 잘못 받은 몇 곳(50만㎡ 가까이)이
            # 한쪽 끝을 끌지 않게 300㎡ ~ 40만㎡ 로 자른다(오피스텔 · 빌라도 같은 범위 — 작은 쪽 300㎡ 에 붙는 곳이 많다).
            # 없으면 가운데값이다.
            "size": col("size", lambda r: math.log(min(400000.0, max(300.0, r["site_m2"]))) if r.get("site_m2") else None),
            "volume": col("volume", lambda r: math.log1p(r["trade_n"])),
        }
        for key in DIST_KEYS:
            raw[key] = col(key, lambda r, k=key: math.log1p(min(DIST_CAP_M, r[k])) if r.get(k) is not None else None, math.log1p(DIST_CAP_M))

        matrix = np.column_stack([raw[key] for key, _, _ in FEATURES])
        scaler = StandardScaler()
        z = scaler.fit_transform(matrix)
        weights = np.array([w for _, _, w in FEATURES])
        x = z * weights

        kmeans = KMeans(n_clusters=CLUSTER_COUNT, n_init=4, random_state=42)
        labels = kmeans.fit_predict(x)
        clusters = []
        used_labels = set()
        for c in range(CLUSTER_COUNT):
            member = labels == c
            center = z[member].mean(axis=0)
            candidates = []
            strong = 0   # 평균에서 0.45 넘게 벗어난 특징 수 — 평소에는 이것만 이름에 쓴다
            for idx in np.argsort(-np.abs(center)):
                if abs(center[idx]) >= 0.45:
                    strong += 1
                key = FEATURES[idx][0]
                if key == "size":
                    high, low = k["size_words"]
                elif key == "age" and k.get("age_words"):
                    high, low = k["age_words"]   # 오피스텔 · 빌라는 "단지" 가 아니라 건물 한 동이다
                else:
                    high, low = CLUSTER_WORDS[key]
                candidates.append(high if center[idx] > 0 else low)
            # 세 낱말까지 쓰되, 앞서 붙인 이름과 같으면 다음 특징을 하나 더 붙인다(2026-12-24 — 오피스텔에서
            # "가격 낮음 · 오래된 건물" 이 두 무리에 붙어 서로 다른 유형이 같은 유형으로 읽혔다).
            count = min(3, strong)
            plain = "평균적인 건물" if k.get("age_words") else "평균적인 단지"
            label = " · ".join(candidates[:count]) or plain
            while label in used_labels and count < len(candidates):
                count += 1
                label = " · ".join(candidates[:count])
            used_labels.add(label)
            clusters.append({"label": label, "size": int(member.sum())})

        seq = [r["apt_seq"] for r in items]
        data = {
            "kind": kind,
            "built_at": dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S"),
            "build_seconds": round(time.time() - started, 1),
            "window_from": f"{year}-01",
            "with_coords": with_coords,
            "seq": seq,
            "pos": {s: i for i, s in enumerate(seq)},
            "items": items,
            "x": x,
            "labels": labels,
            "clusters": clusters,
            "lat": np.array([r["lat"] for r in items]),
            "lon": np.array([r["lon"] for r in items]),
            "sido": np.array([str(r["sgg_cd"])[:2] for r in items]),
            "sgg": np.array([str(r["sgg_cd"]) for r in items]),
            "sido_names": sido_names,
            "jeonse": raw["jeonse"],
        }
        logger.info(
            "비슷한 단지(%s): 색인 완료 — 단지 %d개(좌표 %d개) · %.1f초", kind, len(seq), with_coords, data["build_seconds"]
        )
        return data

    # ---------- 찾기 ----------

    def lookup(self, kind: str, apt_seq: str, limit: int) -> dict:
        import numpy as np

        k = KINDS[kind]
        data = self._data.get(kind)
        if data is None:
            return {
                "ready": False,
                "type": kind,
                "reason": self._kind_reason(kind),
                "building": self._building,
                "progress": self._progress,
            }
        base = {
            "ready": True,
            "type": kind,
            "property_type": k["api"],
            "apt_seq": apt_seq,
            "max_km": NEAR_KM,
            "built_at": data["built_at"],
            "window_from": data["window_from"],
        }
        i = data["pos"].get(apt_seq)
        if i is None:
            return {
                **base,
                "available": False,
                "reason": "NOT_IN_INDEX",
                "message": f"{data['window_from']} 이후 매매 거래가 {MIN_TRADES}건 미만이거나 좌표가 없는 곳이라 견줄 수 없습니다",
                "items": [],
            }
        limit = max(1, min(MAX_LIMIT, int(limit)))
        lat0, lon0 = float(data["lat"][i]), float(data["lon"][i])
        km = _haversine_km(lat0, lon0, data["lat"], data["lon"])
        mask = km <= NEAR_KM
        mask[i] = False
        candidates = np.nonzero(mask)[0]
        if candidates.size == 0:
            return {**base, "available": True, "base": self._describe(data, i, i, 0.0), "items": [], "candidates": 0}
        feat = np.linalg.norm(data["x"][candidates] - data["x"][i], axis=1)
        geo = (
            GEO_PER_KM * km[candidates]
            + GEO_OTHER_SGG * (data["sgg"][candidates] != data["sgg"][i])
            + GEO_OTHER_SIDO * (data["sido"][candidates] != data["sido"][i])
        )
        score = np.sqrt(feat**2 + geo**2)
        picked = np.argsort(score)[:limit]
        return {
            **base,
            "available": True,
            "base": self._describe(data, i, i, 0.0),
            "candidates": int(candidates.size),
            "items": [
                self._describe(data, int(candidates[j]), i, float(km[candidates[j]]), float(feat[j]), float(score[j]))
                for j in picked
            ],
        }

    def _describe(self, data, j, i, km, feature_distance=None, score=None):
        k = KINDS[data["kind"]]
        r = data["items"][j]
        b = data["items"][i]
        cluster = int(data["labels"][j])
        jeonse = float(data["jeonse"][j]) if (r.get("rent_n") or 0) >= MIN_RENTS and r.get("jpp") else None
        out = {
            "apt_seq": r["apt_seq"],
            "apt_nm": r["apt_nm"],
            "sgg_cd": r["sgg_cd"],
            "sgg_nm": r["sgg_nm"],
            "sido_nm": data["sido_names"].get(str(r["sgg_cd"])[:2]),
            "umd_nm": r["umd_nm"],
            "lon": r["lon"],
            "lat": r["lat"],
            "property_type": k["api"],
            "price_per_pyeong": int(round(r["ppp"])),
            "main_pyeong": r.get("main_pyeong"),
            "build_year": r.get("build_year"),
            "trade_count": r.get("trade_n"),
            "jeonse_ratio": round(jeonse, 3) if jeonse is not None else None,
            "elem_m": r.get("elem_m"),
            "mid_m": r.get("mid_m"),
            "park_m": r.get("park_m"),
            "site_m2": int(round(r["site_m2"])) if r.get("site_m2") else None,
            "cluster": {"id": cluster, "label": data["clusters"][cluster]["label"]},
        }
        if j != i:
            out["distance_km"] = round(km, 1)
            out["feature_distance"] = round(feature_distance, 3) if feature_distance is not None else None
            out["score"] = round(score, 3) if score is not None else None
            out["same_sgg"] = r["sgg_cd"] == b["sgg_cd"]
            out["same_cluster"] = cluster == int(data["labels"][i])
            out["reasons"] = self._reasons(r, b, k)
        return out

    @staticmethod
    def _reasons(r, b, k):
        """그 단지가 왜 비슷한지 사람이 읽는 짧은 말(기준 단지와 견준 것)."""
        reasons = []
        pct = (r["ppp"] / b["ppp"] - 1) * 100
        reasons.append("평당가 비슷" if abs(pct) < 3 else f"평당가 {abs(pct):.0f}% {'높음' if pct > 0 else '낮음'}")
        if r.get("build_year") and b.get("build_year"):
            dy = r["build_year"] - b["build_year"]
            reasons.append("준공 같은 해" if dy == 0 else f"준공 {abs(dy)}년 {'늦음' if dy > 0 else '빠름'}")
        if r.get("main_pyeong"):
            same = r.get("main_pyeong") == b.get("main_pyeong")
            reasons.append(f"대표 {r['main_pyeong']}평" + (" 같음" if same else ""))
        # 단지 규모: 넓이가 1.5배 안쪽이면 "비슷", 두 배가 넘게 다를 때만 크다 · 작다를 적는다(그 사이는 말하지 않는다).
        if r.get("site_m2") and b.get("site_m2"):
            alike_word, bigger_word, smaller_word = k["size_reasons"]
            ratio = r["site_m2"] / b["site_m2"]
            if 1 / 1.5 <= ratio <= 1.5:
                reasons.append(alike_word)
            elif ratio >= 2:
                reasons.append(bigger_word)
            elif ratio <= 0.5:
                reasons.append(smaller_word)
        if r.get("elem_m") is not None:
            reasons.append(f"초등학교 {r['elem_m']:,}m")
        # 주변 환경이 닮았는지: 시설 거리 여섯 가지가 모두 기준 단지와 비슷할 때만(150m 안 차이 또는 1.5배 안쪽).
        # 처음에는 300m · 두 배 · 하나는 달라도 됨으로 두었더니 거의 모든 줄에 붙어 뜻이 없었다.
        alike = 0
        known = 0
        for key in DIST_KEYS:
            a, c = r.get(key), b.get(key)
            if a is None or c is None:
                continue
            known += 1
            if abs(a - c) <= 150 or (min(a, c) > 0 and max(a, c) / min(a, c) <= 1.5):
                alike += 1
        if known >= 5 and alike == known:
            reasons.append("주변 시설 거리 비슷")
        return reasons


similar_index = SimilarComplexIndex()

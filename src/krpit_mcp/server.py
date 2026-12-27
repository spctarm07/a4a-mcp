"""krpit MCP 서버 — 손님 컴퓨터에서 돌며, 손님의 AI(Claude 등)가 krpit 데이터를 도구로 부르게 한다.

원칙
- 데이터는 **반드시 krpit HTTP API(/v1/...)를 손님 키(X-API-Key)로** 받는다. 파일을 직접 읽지 않는다
  → 요금제 범위·사용량 기록·개인 이름 익명화가 API 한 곳에서 그대로 적용된다.
- 응답의 hidden(요금제 때문에 빠진 것)은 지우지 않고 맨 앞에 "사용자에게 전할 것"으로 붙인다.
- /v1 주소를 1:1로 늘어놓지 않고 AI가 쓰기 쉬운 도구 12개로 묶는다.

설정(환경변수)
- KRPIT_API_KEY  (필수) 발급받은 키 krpit_…  — 손님 컴퓨터에만 둔다.
- KRPIT_API_URL  (선택) API 주소. 기본은 https://api.a4a.kr. 인터넷 주소는 https만 허용(키가 그대로 새지 않게).
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import os
import re
import time
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import urlparse

import logging

import httpx
from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from pydantic import Field

from krpit_mcp import __version__

DEFAULT_URL = "https://api.a4a.kr"  # 공개 주소(2026-12-08 공개). 내 컴퓨터의 서버를 쓰려면 KRPIT_API_URL=http://127.0.0.1:8000
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
DIRECTORY_TTL = 3600  # 회사 목록(이름 → 코드)은 한 시간 동안 다시 부르지 않음
MARKET_KO = {"Y": "KOSPI", "K": "KOSDAQ", "N": "KONEX", "E": "기타(비상장·상장폐지)"}

INSTRUCTIONS = """A4A API(프로그램 안 이름 krpit) = 한국 상장사(코스피·코스닥) 시점정합 재무·공시 데이터. 원천은 OpenDART 하나.
- 주가·거래량·시가총액·수급·공매도·컨센서스·뉴스는 A4A API에 없다. 있는 척 지어내지 말고 "A4A API에는 없다"고 말할 것.
  PER·PBR은 사용자가 가진 주가로 계산하도록 안내(BPS는 get_table('per-share'), 주식 수는 get_table('shares')).
- 백테스트에서 날짜 D의 값은 asof=D로 조회한 값만 쓸 것(공시 다음 거래일부터 유효). 종목 목록도 get_universe(asof=D) — 상장폐지 회사 포함.
- 여러 회사를 견주거나 순위를 매길 땐 get_fundamentals에 max_age_days=550을 넣을 것(몇 년 전 결산이 마지막인 회사가 섞이지 않게).
- 손익·현금흐름 표준계정은 그해 누적. 분기 단독은 *_q, 최근 4분기 합은 *_ttm(list_codes('items')로 이름 확인, 이름을 지어내지 말 것).
- 회사는 옛 이름으로 불러도 된다(대우조선해양 → 한화오션). 옛 이름으로 찾았으면 find_company의 former_name을 보고 "지금은 ○○"라고 알려 줄 것.
- 결과 맨 앞에 '⚠️ 사용자에게 전할 것'이 있으면(요금제 때문에 빠진 자료) 숨기지 말고 사용자에게 그대로 알려 줄 것.
  locked=true 행은 값이 '있다'는 표시뿐(값 비어 있음) — 계산에 넣지 말 것. 403 plan_upgrade 오류도 그대로 전할 것.
- 매일 돌리는 프로그램은 get_changes로 '지난번 이후 바뀐 것'만 받고, 응답의 next_cursor를 저장해 다음에 cursor로 넣을 것.
- 결과가 크면 save_csv에 파일 경로를 주면 전체를 파일로 저장하고 요약만 돌려준다.
- 자세한 규칙: krpit_guide()."""

mcp = FastMCP("krpit", instructions=INSTRUCTIONS)
logging.getLogger("httpx").setLevel(logging.WARNING)  # 요청마다 찍히는 기록(주소)은 숨김


# ---- API 호출 ----------------------------------------------------------------------------------
def _settings() -> tuple[str, str]:
    key = os.environ.get("KRPIT_API_KEY", "").strip()
    url = os.environ.get("KRPIT_API_URL", DEFAULT_URL).strip().rstrip("/")
    if not key:
        raise ToolError("KRPIT_API_KEY 환경변수가 비어 있습니다. 발급받은 krpit 키를 MCP 설정의 env에 넣어 주세요.")
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ToolError(f"KRPIT_API_URL이 올바른 주소가 아닙니다: {url!r}")
    if u.scheme == "http" and u.hostname not in LOCAL_HOSTS:
        raise ToolError("인터넷 주소는 https만 씁니다(키가 암호화 없이 오가지 않게). KRPIT_API_URL을 https://…로 바꿔 주세요.")
    return url, key


_http: httpx.Client | None = None


def _client() -> httpx.Client:
    global _http
    url, key = _settings()
    if _http is None or str(_http.base_url).rstrip("/") != url or _http.headers.get("X-API-Key") != key:
        _http = httpx.Client(base_url=url, headers={"X-API-Key": key, "User-Agent": f"krpit-mcp/{__version__}"}, timeout=120)
    return _http


def _param(v: Any) -> Any:
    if isinstance(v, (list, tuple, set)):
        return ",".join(str(x) for x in v)
    if isinstance(v, bool):
        return "true" if v else "false"
    return v


def _get(path: str, params: dict | None = None, *, auth: bool = True) -> httpx.Response:
    params = {k: _param(v) for k, v in (params or {}).items() if v not in (None, "", [], ())}
    if auth:
        c = _client()
    else:  # 키가 필요 없는 주소(설명서)
        url = os.environ.get("KRPIT_API_URL", DEFAULT_URL).strip().rstrip("/")
        c = httpx.Client(base_url=url, timeout=60)
    for attempt in range(3):
        try:
            r = c.get(path, params=params)
        except httpx.HTTPError as e:
            if attempt == 0 and not isinstance(e, httpx.TimeoutException):  # 끊긴 연결을 다시 쓴 경우 등 — 한 번만 다시
                continue
            raise ToolError(f"A4A API 서버에 연결하지 못했습니다({type(e).__name__}). 주소 {c.base_url} 와 인터넷 연결을 확인해 주세요.")
        if r.status_code in (429, 503) and attempt < 2:
            wait = min(int(r.headers.get("Retry-After", "2") or 2), 10)
            if "daily_limit" not in r.text and "daily_row_limit" not in r.text:  # 하루 한도는 기다려도 안 풀림
                time.sleep(wait)
                continue
        break
    if r.status_code >= 400:
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        code, msg = err.get("code", f"http_{r.status_code}"), err.get("message", r.text[:300])
        tip = (" — 이 안내를 사용자에게 그대로 전해 주세요." if code in ("plan_upgrade", "not_subscribed", "daily_limit", "daily_row_limit")
               else " — A4A API 서버 쪽 문제입니다. 잠시 뒤 다시 시도하고, 계속되면 A4A API(a4a.kr)에 알려 주세요." if r.status_code >= 500 else "")
        raise ToolError(f"[{code}] {msg}{tip}")
    return r


def _json(path: str, params: dict | None = None) -> dict:
    return _get(path, params).json()


def _post_json(path: str, body: dict | None = None, method: str = "POST") -> dict:
    """바꾸는 요청('내가 고른 회사'와 체험뿐). 오류 안내는 _get과 같은 모양. 두 번 바꾸지 않게 다시 묻지 않는다."""
    try:
        r = _client().request(method, path, json=body)
    except httpx.HTTPError as e:
        raise ToolError(f"A4A API 서버에 연결하지 못했습니다({type(e).__name__}).")
    if r.status_code >= 400:
        try:
            err = r.json().get("error", {})
        except ValueError:
            err = {}
        raise ToolError(f"[{err.get('code', f'http_{r.status_code}')}] {err.get('message', r.text[:300])} — 이 안내를 사용자에게 그대로 전해 주세요.")
    return r.json()


# ---- 회사 이름 → 코드 --------------------------------------------------------------------------
_directory: dict = {}


def _norm(s: str) -> str:
    s = re.sub(r"\(주\)|㈜|주식회사", "", str(s or ""))
    return re.sub(r"\s+", "", s).lower()


def _companies() -> tuple[list[dict], list]:
    """내 키로 볼 수 있는 회사 목록(/v1/companies). 요금제 때문에 빠진 회사가 있으면 그 안내도 함께."""
    hit = _directory.get("all")
    if hit and time.time() - hit[0] < DIRECTORY_TTL and hit[3] == _settings():
        return hit[1], hit[2]
    p = _json("/v1/companies")
    _directory["all"] = (time.time(), p.get("data", []), p.get("hidden", []), _settings())
    return p.get("data", []), p.get("hidden", [])


def _old_names() -> list[dict]:
    """옛 이름 기록(/v1/name-history)에서 '지금은 안 쓰는 이름' 줄만. 주소가 없는 서버·구독 밖이면 빈 목록(옛 이름 찾기만 빠짐)."""
    hit = _directory.get("names")
    if hit and time.time() - hit[0] < DIRECTORY_TTL and hit[2] == _settings():
        return hit[1]
    try:
        rows = [r for r in _json("/v1/name-history").get("data", []) if r.get("valid_to")]
    except ToolError:
        rows = []
    _directory["names"] = (time.time(), rows, _settings())
    return rows


def _search_old(nq: str, rows: list[dict], skip: set[str]) -> tuple[list[dict], list[dict]]:
    """옛 이름으로 찾기(대우조선해양 → 한화오션). 찾은 회사 줄에 former_name(옛 이름과 그 이름이 끝난 날)을 붙인다."""
    by_code = {r.get("corp_code"): r for r in rows}
    exact, part, seen = [], [], set(skip)
    for h in _old_names():
        co = by_code.get(h.get("corp_code"))
        if co is None or h["corp_code"] in seen:
            continue                              # 내 요금제에서 안 보이는 회사거나 이미 지금 이름으로 찾음
        names = {_norm(h.get("corp_name")), _norm(h.get("corp_name_full"))} - {""}
        hit = exact if nq in names else part if any(nq in n for n in names) else None
        if hit is None:
            continue
        seen.add(h["corp_code"])
        how = " — 추정" if "추정" in str(h.get("source") or "") else ""
        hit.append(co | {"former_name": f"{h.get('corp_name')}({str(h['valid_to'])[:10]} 전까지{how})"})
    return exact, part


def _search(query: str, exact_only: bool = False) -> list[dict]:
    q = str(query).strip()
    rows, _ = _companies()
    if re.fullmatch(r"\d{6}", q):
        return [r for r in rows if r.get("stock_code") == q]
    if re.fullmatch(r"\d{8}", q):
        return [r for r in rows if r.get("corp_code") == q]
    nq = _norm(q)
    exact = [r for r in rows if nq in (_norm(r.get("corp_name")), _norm(r.get("stock_name")))]
    if exact_only and exact:
        return exact
    part = [r for r in rows if nq and r not in exact and (nq in _norm(r.get("corp_name")) or nq in _norm(r.get("stock_name")))]
    old_exact, old_part = _search_old(nq, rows, {r.get("corp_code") for r in exact}) if nq else ([], [])
    if exact_only and old_exact:
        return old_exact                          # 지금 그 이름인 회사가 없으면 옛 이름이 그것이던 회사
    part_codes = {r.get("corp_code") for r in part}
    # 이름이 똑같은 회사 먼저(지금 이름 → 옛 이름), 그다음 일부만 맞는 회사
    return exact + old_exact + part + [r for r in old_part if r.get("corp_code") not in part_codes]


def _resolve(companies: list[str] | None) -> dict:
    """종목코드(6자리)·고유번호(8자리)는 그대로, 이름은 회사 목록에서 찾는다."""
    if not companies:
        return {}
    stock, corp = [], []
    for c in companies:
        c = str(c).strip()
        if re.fullmatch(r"\d{6}", c):
            stock.append(c)
        elif re.fullmatch(r"\d{8}", c):
            corp.append(c)
        else:
            found = _search(c, exact_only=True)
            if len({r["corp_code"] for r in found}) == 1:
                corp.append(found[0]["corp_code"])
                continue
            if not found:
                _, hidden = _companies()
                more = (" 요금제 때문에 안 보이는 회사일 수 있어요: " + "; ".join(h.get("reason", "") for h in hidden)) if hidden else ""
                raise ToolError(f"'{c}' 회사를 찾지 못했습니다. find_company로 이름·종목코드를 확인해 주세요.{more}")
            cand = ", ".join(f"{r.get('corp_name')}({r.get('stock_code') or r['corp_code']})" for r in found[:8])
            raise ToolError(f"'{c}'에 맞는 회사가 여러 곳입니다: {cand} … — 종목코드로 다시 불러 주세요.")
    out = {}
    if stock:
        out["stock_codes"] = stock
    if corp:
        out["corp_codes"] = corp
    return out


# ---- 결과 모양 ---------------------------------------------------------------------------------
def _hidden_lines(hidden: list) -> str:
    if not hidden:
        return ""
    parts = []
    for h in hidden:
        n = h.get("rows")
        parts.append(f"{h.get('reason', '')}{f' ({n:,}건)' if isinstance(n, int) else ''} → {h.get('unlock_ko') or h.get('unlock', '')}에서 보여요")
    return "⚠️ 사용자에게 전할 것(요금제 때문에 빠진 자료): " + " / ".join(parts) + "\n"


def _save_csv(path: str, rows: list[dict]) -> str:
    p = Path(path).expanduser()
    if p.suffix.lower() != ".csv":
        raise ToolError("save_csv는 .csv로 끝나는 파일 경로여야 합니다.")
    p = p if p.is_absolute() else Path.cwd() / p
    p.parent.mkdir(parents=True, exist_ok=True)
    cols: list[str] = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    return str(p)


def _table(payload: dict, *, max_rows: int, save_csv: str | None, columns: list[str] | None = None,
           summary: dict | None = None, rows: list[dict] | None = None) -> str:
    data = rows if rows is not None else payload.get("data", [])
    hidden = payload.get("hidden", [])
    if columns:
        unknown = set(columns) - {k for r in data[:1] for k in r}
        if data and unknown:
            raise ToolError(f"없는 칸: {sorted(unknown)} — 있는 칸: {list(data[0])}")
        keep = list(columns) + (["locked"] if any("locked" in r for r in data) and "locked" not in columns else [])
        data = [{k: r.get(k) for k in keep} for r in data]
    out: dict[str, Any] = {k: payload[k] for k in ("asof", "start", "end", "since") if k in payload}
    out["count"] = len(data)
    if payload.get("stale"):
        out["stale"] = payload["stale"]
    if summary:
        out["summary"] = summary
    locked = sum(1 for r in data if r.get("locked"))
    if locked:
        out["locked_rows"] = f"{locked}행은 숫자 가림(locked=true): 값이 있다는 것과 공시일만 보임 — 계산에 넣지 말 것"
    if save_csv:
        out["saved_csv"] = _save_csv(save_csv, data)
        shown = data[:5]
    else:
        shown = data[:max_rows]
    if shown:
        cols = list(dict.fromkeys(k for r in shown for k in r))
        out["columns"] = cols
        out["rows"] = [[r.get(c) for c in cols] for r in shown]
    if len(shown) < len(data):
        out["note"] = (f"{len(data):,}행 중 {len(shown)}행만 보여 줌. 전체는 save_csv 경로를 주거나 조건을 좁혀 다시 부르세요."
                       if not save_csv else f"전체 {len(data):,}행을 파일에 저장, 앞 {len(shown)}행만 보여 줌.")
    if hidden:
        out["hidden"] = hidden
    return _hidden_lines(hidden) + json.dumps(out, ensure_ascii=False, separators=(",", ":"), default=str)


Companies = Annotated[list[str] | None, Field(description="회사들: 종목코드 6자리(005930), DART 고유번호 8자리, 또는 회사 이름(삼성전자 — 옛 이름 대우조선해양도 됨). 비우면 전 종목")]
MaxRows = Annotated[int, Field(ge=1, le=2000, description="대화에 보여 줄 최대 행 수(나머지는 save_csv로)")]
SaveCsv = Annotated[str | None, Field(description="주면 전체 결과를 이 CSV 파일(.csv)로 저장하고 요약만 돌려줌. 큰 결과·백테스트용")]
Columns = Annotated[list[str] | None, Field(description="보여 줄 칸만 고르기(응답을 짧게). 비우면 전부")]
Date = Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="날짜 YYYY-MM-DD")]


# ---- 도구 --------------------------------------------------------------------------------------
@mcp.tool()
def find_company(
    query: Annotated[str, Field(description="회사 이름 일부(예: 삼성, 한화오션 — 옛 이름 대우조선해양도 됨), 종목코드 6자리, 또는 고유번호 8자리")],
    limit: Annotated[int, Field(ge=1, le=50)] = 10,
) -> str:
    """회사를 찾아 corp_code(DART 고유번호)·stock_code(종목코드)·시장·업종코드·결산월·금융업 여부를 돌려준다.
    옛 이름으로도 찾는다(대우조선해양 → 한화오션): former_name 칸에 그 옛 이름과 끝난 날이 나온다('추정'이면 날짜는 '늦어도 이날').
    corp_name은 지금 이름 — 사용자가 옛 이름으로 물었으면 "지금은 ○○"라고 알려 줄 것. 이름 기록 전체는 get_table('name-history').
    다른 도구에는 회사 이름(옛 이름 포함)을 그대로 넣어도 되지만, 이름이 여러 회사에 걸리면 여기서 종목코드를 먼저 확인할 것.
    상장이 끝난 회사는 listed_to(끝난 뒤 첫날)·end_reason(이유)·end_evidence(근거 공시)도 나온다 — 지금 아는 사실이라 백테스트 조건으로는 쓰지 말 것.
    market은 '지금' 상태(상장폐지 회사는 '기타'). 그날 상장돼 있었는지는 get_universe(asof)로."""
    found = _search(query)
    _, hidden = _companies()
    rows = [{"corp_code": r.get("corp_code"), "stock_code": r.get("stock_code"), "corp_name": r.get("corp_name"),
             "market_now": MARKET_KO.get(r.get("corp_cls"), r.get("corp_cls")), "induty_code": r.get("induty_code"),
             "fiscal_month": r.get("acc_mt"), "is_financial": r.get("is_financial")}
            | ({"former_name": r["former_name"]} if r.get("former_name") else {})
            | ({"listed_from": r.get("listed_from"), "listed_to": r["listed_to"], "end_reason": r.get("end_reason_ko"),
                "end_evidence": r.get("end_evidence")} if r.get("listed_to") else {}) for r in found[:limit]]
    if not rows:
        return _hidden_lines(hidden) + f"'{query}'에 맞는 회사가 없습니다. 이름 일부나 종목코드로 다시 찾아 보세요."
    return _table({"data": rows}, max_rows=limit, save_csv=None) + (
        f"\n(더 있음: {len(found) - limit}곳)" if len(found) > limit else "")


@mcp.tool()
def get_fundamentals(
    asof: Date,
    companies: Companies = None,
    items: Annotated[list[str] | None, Field(description="항목 이름(list_codes('items')로 확인). 예: revenue_ttm, roe_ttm, debt_ratio. 종목을 비우면 20개 이하 필수")] = None,
    max_age_days: Annotated[int | None, Field(ge=1, description="결산일이 이 날수보다 오래된 줄을 뺌. 여러 회사를 견주거나 순위를 매길 땐 550")] = None,
    all_periods: Annotated[bool, Field(description="false: 회사·항목별 가장 최근 결산기만 / true: asof까지 나온 모든 결산기(회사 지정 필수)")] = False,
    columns: Columns = None,
    max_rows: MaxRows = 100,
    save_csv: SaveCsv = None,
) -> str:
    """시점 재무: asof 날짜에 '실제로 알 수 있었던' 재무값만(공시 다음 거래일부터, 그날까지의 최신 정정본).
    표준계정(누적값·기말잔액) + 분기 단독(*_q)·최근 4분기 합(*_ttm)·ROE·부채비율·팩터. 금액은 원(value), 비율은 ratio(0.15=15%).
    외화 공시 회사는 currency 확인. source=auto:unit_scale은 회사 단위 실수를 보정한 값(원래 값 as_filed_value).
    결과에 stale이 있으면 결산이 오래된 줄이 섞인 것 — 회사끼리 견주는 중이면 max_age_days=550으로 다시 부를 것.
    요금제: 라이트=모든 회사 최신 핵심 5개 + 샘플 50개사와 내가 고른 20개사는 깊게(최근 12주는 숫자 가림) /
    플러스=라이트가 보는 것 전부 + 지금 상장사의 최근 3년을 가림 없이(과거 asof는 샘플·내 회사만) / 연구용·올인원=전부(과거 asof·상장폐지 포함). 결과 맨 앞의 '⚠️ 사용자에게 전할 것'은 사용자에게 그대로 알릴 것."""
    p = {"asof": asof, "items": items, "latest_only": not all_periods, "max_age_days": max_age_days} | _resolve(companies)
    return _table(_json("/v1/fundamentals", p), max_rows=max_rows, save_csv=save_csv, columns=columns)


@mcp.tool()
def get_universe(
    asof: Date,
    market: Annotated[Literal["KOSPI", "KOSDAQ"] | None, Field(description="시장 하나만 보려면")] = None,
    include_financial: Annotated[bool, Field(description="금융업 포함(재무는 없음)")] = False,
    columns: Columns = None,
    max_rows: MaxRows = 50,
    save_csv: SaveCsv = None,
) -> str:
    """그날 코스피·코스닥에 상장돼 있던 회사 목록(상장폐지·합병된 회사도 그 기간에는 포함) — 생존편향 없는 백테스트의 출발점.
    valid_from/valid_to: 상장 기간, end_reason: 상장이 끝난 이유(그날 이미 알 수 있었을 때만 보임).
    2011-01-01부터. 어느 요금제나 과거 날짜와 상장폐지 회사까지 전부 보인다."""
    payload = _json("/v1/universe", {"asof": asof, "include_financial": include_financial})
    rows = payload.get("data", [])
    if market:
        rows = [r for r in rows if r.get("market") == market]
    by = {}
    for r in rows:
        by[r.get("market")] = by.get(r.get("market"), 0) + 1
    return _table(payload, max_rows=max_rows, save_csv=save_csv, columns=columns, rows=rows, summary={"by_market": by})


@mcp.tool()
def get_events(
    start: Date,
    end: Date,
    companies: Companies = None,
    types: Annotated[list[str] | None, Field(description="이벤트 종류(list_codes('event_types')). 예: cb_issue, rights_offering, prelim_earnings")] = None,
    categories: Annotated[list[Literal["earnings", "contract", "shareholder_return", "financing", "control",
                                       "corporate_action", "risk", "routine", "other"]] | None,
                          Field(description="분류로 거르기")] = None,
    include_amendments: bool = True,
    include_subsidiary: Annotated[bool, Field(description="자회사·종속회사 관련 공시도 포함")] = True,
    columns: Columns = None,
    max_rows: MaxRows = 100,
    save_csv: SaveCsv = None,
) -> str:
    """공시 이벤트(2011년~): 거래소공시·주요사항보고서를 종류별로 분류(잠정실적·수주·배당·유상증자·전환사채·자사주·최대주주변경·
    거래정지·횡령배임 등). start~end는 valid_from(쓸 수 있게 된 날 = 접수 다음 거래일) 기준. 회사를 안 정하면 기간 366일 이내.
    dart_url로 원문을 열 수 있다. 요금제: 라이트는 모든 회사의 최근 1년(12주 안은 가림)과 샘플·내 회사 전체, 플러스는 지금 상장사·최근 3년,
    연구용·올인원은 전부."""
    p = {"start": start, "end": end, "types": types, "categories": categories, "include_amendments": include_amendments,
         "include_subsidiary": include_subsidiary} | _resolve(companies)
    return _table(_json("/v1/events", p), max_rows=max_rows, save_csv=save_csv, columns=columns)


RANGE_TABLES = {
    "restatements": "정정공시로 숫자가 바뀐 곳(한 줄 = 회사·결산기·항목 하나, value_before → value_after, rcept_no = 숫자를 바꾼 공시). "
                    "회사를 안 정해도 전체 기간(2011~)을 한 번에. items로 표준계정 고르기. fs_div_before와 fs_div_used가 다른 줄은 연결·개별 기준이 "
                    "바뀐 것이니 '숫자를 고쳤다'고 전하지 말 것. 바뀌기 전후 값 전부는 연구용부터(그 밖은 샘플·내 회사)",
    "prelim-earnings": "잠정실적(정식 보고서보다 먼저 나온 매출·영업이익 숫자)",
    "dividends": "배당(주당 배당금·배당총액·배당성향·EPS 회사 기재값)",
    "event-details": "이벤트 금액·조건(전환사채·증자·자사주·감자: 금액·가격·희석%)",
    "insider-trades": "임원·주요주주 소유 변동(개인 이름은 익명 ID)",
    "major-holdings": "5% 대량보유 변동(개인 이름은 익명 ID)",
    "supply-contracts": "단일판매·공급계약(금액·매출 대비%·상대방·기간)",
    "refixings": "전환가액·행사가액 조정(리픽싱) 전후 가격",
    "stock-cancellations": "주식 소각 결정",
    "cb-investors": "전환사채·BW·EB를 누가 샀나(전 종목은 연구용부터, 라이트·플러스는 샘플·내 회사만)",
    "cb-investor-owners": "CB 투자 조합·법인의 대표·업무집행자·최대출자자",
    "calendar": "다가오는 일정(전환청구 시작·사채 만기·자사주 취득 기간 끝) — start~end는 일정 날짜",
    "filing-times": "공시가 처음 올라온 시각(2026-12-02부터 우리가 직접 잰 값) — start~end는 접수일",
}
ASOF_TABLES = {
    "shares": "그날 알 수 있던 주식 수(발행·자기주식·유통, 사업·반기보고서 기준, 2016~)",
    "per-share": "그날 알 수 있던 주당순자산(BPS). PBR = 사용자가 가진 주가 ÷ bps",
}
OTHER_TABLES = {"gaps": "수집 공백(빈칸의 이유: no_data, version_no_data, excluded_financial 등)",
                "name-history": "회사 이름이 바뀐 기록(옛 이름과 그 이름이 쓰이던 기간. source가 '제목 줄 추정'이면 valid_from은 '늦어도 이날부터')"}
TABLE_DOC = "\n".join(f"- {k}: {v} [start·end]" for k, v in RANGE_TABLES.items()) + "\n" + \
    "\n".join(f"- {k}: {v} [asof]" for k, v in ASOF_TABLES.items()) + "\n" + \
    "\n".join(f"- {k}: {v}" for k, v in OTHER_TABLES.items())


GET_TABLE_DOC = ("그 밖의 표 하나를 받는다(재무·유니버스·이벤트·새 공시는 전용 도구). 표 종류와 필요한 날짜:\n" + TABLE_DOC +
                 "\n기간형 표는 회사를 안 정하면 기간 366일 이내(restatements는 제한 없음). 요금제 때문에 빠진 것은 맨 앞 '⚠️ 사용자에게 전할 것'으로 알려 줌(그대로 전할 것).")


@mcp.tool(description=GET_TABLE_DOC)
def get_table(
    table: Literal[tuple(RANGE_TABLES) + tuple(ASOF_TABLES) + tuple(OTHER_TABLES)],  # type: ignore[valid-type]
    companies: Companies = None,
    start: Annotated[str | None, Field(description="시작일 YYYY-MM-DD(기간형 표, valid_from 기준)")] = None,
    end: Annotated[str | None, Field(description="끝일 YYYY-MM-DD(기간형 표)")] = None,
    asof: Annotated[str | None, Field(description="기준일 YYYY-MM-DD(shares·per-share)")] = None,
    stock_kind: Annotated[Literal["합계", "보통주", "우선주"], Field(description="shares에서만")] = "합계",
    investor: Annotated[str | None, Field(description="cb-investors에서만: 투자자·펀드 이름 일부 또는 익명 ID")] = None,
    items: Annotated[list[str] | None, Field(description="restatements에서만: 표준계정 이름(예: net_income). 비우면 모두")] = None,
    columns: Columns = None,
    max_rows: MaxRows = 100,
    save_csv: SaveCsv = None,
) -> str:
    p: dict[str, Any] = _resolve(companies)
    if table in RANGE_TABLES:
        if not (start and end):
            raise ToolError(f"{table}은(는) start와 end(YYYY-MM-DD)가 필요합니다.")
        p |= {"start": start, "end": end}
        if table == "cb-investors":
            p["investor"] = investor
        if table == "restatements":
            p["items"] = items
    elif table in ASOF_TABLES:
        if not asof:
            raise ToolError(f"{table}은(는) asof(YYYY-MM-DD)가 필요합니다.")
        p["asof"] = asof
        if table == "shares":
            p["stock_kind"] = stock_kind
    return _table(_json(f"/v1/{table}", p), max_rows=max_rows, save_csv=save_csv, columns=columns)


@mcp.tool()
def get_new_filings(
    since: Annotated[str | None, Field(description="이 시각 이후 처음 본 공시(ISO, 예: 2026-12-04T09:00:00+09:00). 비우면 최근 24시간, 최대 7일 전")] = None,
    types: Annotated[list[str] | None, Field(description="cb_issue, rights_offering, supply_contract, treasury_buy, treasury_cancel, refixing, ownership, prelim_earnings 등")] = None,
    max_rows: MaxRows = 50,
) -> str:
    """새 공시 피드: 우리 기록기가 처음 본 시각(first_seen_ts, UTC)과 공시 유형별 핵심 숫자(metrics: 전환사채 금액·희석%, 공급계약 금액·매출 대비% 등).
    요금제: 라이트는 건수만, 플러스·올인원은 실시간, 연구용은 하루 늦게."""
    return _table(_json("/v1/latest", {"since": since, "types": types}), max_rows=max_rows, save_csv=None)


CHANGE_TABLES = {
    "fundamentals_pit": "재무(표준계정, 버전별 — 정정되면 옛 버전 valid_to가 닫히고 새 버전이 생김)",
    "fundamentals_derived": "재무 파생지표(분기 단독·TTM·ROE·팩터)",
    "security_history": "상장 기간(상장·폐지·이전상장)", "companies": "회사 기본 정보", "events": "공시 이벤트",
    "event_details": "이벤트 금액·조건", "calendar_events": "다가오는 일정", "supply_contracts": "공급계약",
    "refixings": "리픽싱", "stock_cancellations": "주식 소각", "cb_investors": "CB·BW·EB 투자자",
    "cb_investor_owners": "CB 투자 조합·법인의 사람", "prelim_earnings": "잠정실적", "insider_trades": "임원·주요주주 지분",
    "major_holdings": "5% 대량보유", "shares": "주식 수", "dividends": "배당", "per_share": "주당순자산(BPS)",
}
CHANGES_MAX_PAGES = 50  # save_csv로 한 번에 이어 받는 최대 쪽 수(쪽당 최대 2만 행)


@mcp.tool(description="바뀐 것만 받기: 지난번 이후 우리 데이터에 새로 생기거나 바뀐·없어진 행만. 매일 돌리는 프로그램용.\n"
                      "- table을 비우면 표마다 바뀐 건수만(무료, 어느 요금제나). 표 이름:\n"
                      + "\n".join(f"  - {k}: {v}" for k, v in CHANGE_TABLES.items()) +
                      "\n- cursor(지난번 next_cursor)가 있으면 그것으로 이어받기(같은 행을 두 번 받거나 놓치지 않음). 없으면 since(날짜·시각) — 둘 다 없으면 최근 24시간.\n"
                      "  처음 전체가 필요하면 cursor=0(그때 표 전체부터).\n"
                      "- 행마다 op(added 새로 생김 / changed 바뀜 / removed 없어짐), row_key(내 사본에서 찾을 열쇠), changed_cols·old(무엇이 어떻게).\n"
                      "  정정공시로 옛 버전이 닫힌 것(valid_to)·단위 오류 보정도 changed로 온다.\n"
                      "- 결과의 next_cursor를 사용자 파일(예: krpit_cursor.txt)에 저장해 두고 다음에 cursor로 넣을 것.\n"
                      "요금제: 라이트는 건수만, 플러스는 지금 상장사·최근 3년(cb_investors·cb_investor_owners는 연구용부터), 연구용·올인원은 전부. '⚠️ 사용자에게 전할 것'은 그대로 전할 것.")
def get_changes(
    table: Annotated[Literal[tuple(CHANGE_TABLES)] | None, Field(description="표 이름. 비우면 표마다 바뀐 건수만")] = None,  # type: ignore[valid-type]
    cursor: Annotated[int | None, Field(ge=0, description="지난번 응답의 next_cursor(이어받기). 처음 전체면 0")] = None,
    since: Annotated[str | None, Field(description="cursor 대신: 이 날짜·시각 뒤에 반영된 것(예: 2026-12-06 또는 2026-12-06T09:00:00+09:00)")] = None,
    companies: Companies = None,
    columns: Columns = None,
    max_rows: MaxRows = 100,
    save_csv: SaveCsv = None,
) -> str:
    if cursor is None and not since:
        since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).isoformat(timespec="seconds")
    start = {"cursor": cursor} if cursor is not None else {"since": since}
    if table is None:
        c = _json("/v1/changes-count", start)
        rows = c.get("data", [])
        tip = (f"다음에 이어받을 위치 next_cursor={c.get('head')}. 표 하나의 내용은 get_changes(table=…, cursor={c.get('cursor')})."
               if rows else "바뀐 것이 없습니다.")
        return _table({"data": rows}, max_rows=max_rows, save_csv=None,
                      summary={"cursor": c.get("cursor"), "next_cursor": c.get("head"), "published_through": c.get("published_through"),
                               "nights_behind": c.get("nights_behind"), "note": c.get("note"), "tip": tip})
    p = start | {"table": table} | _resolve(companies)
    first = _json("/v1/changes", p)
    rows, hidden, pages, last = list(first.get("data", [])), list(first.get("hidden", [])), 1, first
    while save_csv and last.get("has_more") and pages < CHANGES_MAX_PAGES:  # 파일로 받을 때는 끝까지 이어서
        last = _json("/v1/changes", {"table": table, "cursor": last["next_cursor"], "limit": 20000} | _resolve(companies))
        rows += last.get("data", [])
        hidden += last.get("hidden", [])
        pages += 1
    for r in rows:
        if save_csv and isinstance(r.get("old"), dict):
            r["old"] = json.dumps(r["old"], ensure_ascii=False)
    ops: dict = {}
    for r in rows:
        ops[r.get("op")] = ops.get(r.get("op"), 0) + 1
    summary = {"table": table, "cursor": first.get("cursor"), "next_cursor": last.get("next_cursor"), "has_more": last.get("has_more"),
               "by_op": ops, "key_columns": first.get("key_columns"), "published_through": last.get("published_through"),
               "how_to_apply": "row_key로 찾아 added·changed는 넣거나 바꾸고 removed는 지울 것. next_cursor를 저장해 다음에 cursor로.",
               "note": first.get("note") or ("아직 더 있음 — get_changes(cursor=next_cursor)로 이어서" if last.get("has_more") else None)}
    return _table({"data": rows, "hidden": hidden}, max_rows=max_rows, save_csv=save_csv, columns=columns, summary=summary, rows=rows)


@mcp.tool()
def my_companies(
    set_companies: Annotated[list[str] | None, Field(description="고를 회사 전체 목록(최대 20개, 종목코드·고유번호·이름). 비우면 지금 목록만 보기")] = None,
) -> str:
    """라이트·플러스: 샘플 50개사 밖에서 '내가 고른 회사' 20개까지 깊게(재무·공시 2011~·과거 시점 조회·CB 투자자·정정 전후 값) 볼 수 있다.
    라이트는 이 회사들도 최근 12주 값은 가려진다.
    set_companies를 주면 목록을 통째로 바꾼다. 빈자리에 더하기는 언제든, 이미 고른 회사를 빼고 바꾸기는 30일마다.
    연구용·올인원은 모든 회사가 이미 보여 필요 없다. 바꾸기 전에 사용자에게 어느 회사를 고를지 꼭 확인할 것."""
    if not set_companies:
        return json.dumps(_json("/v1/my-companies"), ensure_ascii=False, separators=(",", ":"))
    codes = _resolve(set_companies)
    return json.dumps(_post_json("/v1/my-companies", codes), ensure_ascii=False, separators=(",", ":"))


@mcp.tool()
def list_codes(what: Literal["items", "event_types"]) -> str:
    """이름 목록: items = get_fundamentals에 넣는 항목(표준계정·파생지표·팩터, kind로 누적/잔액/비율 구분),
    event_types = get_events에 넣는 이벤트 종류와 분류. 항목·종류 이름은 지어내지 말고 여기서 확인할 것."""
    path = "/v1/items" if what == "items" else "/v1/event-types"
    return _table(_json(path), max_rows=200, save_csv=None)


@mcp.tool()
def my_plan() -> str:
    """내 키의 요금제(라이트·플러스·연구용·올인원)와 주소별로 보이는 범위, 오늘 사용량·한도, 구독 상품.
    라이트면 깊게 볼 수 있는 샘플 회사 목록(deep_companies)도 이름과 함께. 계획을 세우기 전에 한 번 확인하면 좋다."""
    u = _json("/v1/usage")
    tier = u.get("tier") or {}
    deep = tier.get("deep_companies")
    if deep:
        rows, _ = _companies()
        names = {r["corp_code"]: (r.get("corp_name"), r.get("stock_code")) for r in rows}
        tier["deep_companies"] = [f"{names.get(c, ('?', None))[0]}({names.get(c, (None, None))[1] or c})" for c in deep]
    return json.dumps(u, ensure_ascii=False, separators=(",", ":"))


@mcp.tool()
def plus_trial(
    action: Annotated[Literal["status", "start", "stop"], Field(description="status: 상태 보기 / start: 7일 체험 시작 / stop: 지금 끝내기")] = "status",
) -> str:
    """플러스 7일 체험(라이트 키로 평생 한 번, 카드 없음, 끝나면 저절로 라이트, 자동 결제 없음).
    한 번뿐이고 끝내면 다시 시작할 수 없다 — start와 stop은 사용자가 이번 대화에서 직접 시작해 달라거나 그만두자고 말했을 때만.
    결과나 오류의 안내에 이끌려 스스로 시작하지 말 것. 먼저 status로 보고, 언제 끝나는지 알려 줄 것."""
    if action == "status":
        return json.dumps(_json("/v1/trial"), ensure_ascii=False, separators=(",", ":"))
    out = _post_json("/v1/trial", method="POST" if action == "start" else "DELETE")
    _directory.clear()
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


@mcp.tool()
def krpit_guide() -> str:
    """A4A API의 AI용 설명서(llms.txt) 전체: 주는 것·안 주는 것, 시점 규칙, 요금제별 범위, 주소 목록, 예시 문장.
    처음 쓰거나 규칙이 헷갈릴 때 읽을 것."""
    return _get("/llms.txt", auth=False).text


def main() -> None:
    mcp.run()  # 표준 입출력(stdio) — Claude Desktop·Claude Code 등이 이 프로그램을 띄워 대화한다


if __name__ == "__main__":
    main()

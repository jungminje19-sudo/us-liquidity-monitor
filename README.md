# 미국 유동성 모니터

매일 한국시간 05:37, 06:23, 07:15, 07:43, 10:17, 12:37에 GitHub Actions가 공식 데이터를 수집하고 한국어 보고서와 대시보드를 갱신합니다. 07:15 이후 같은 날 45분 이내의 완전하고 충분히 신선한 관측본은 재사용하며, 수집 시각을 변경하지 않습니다. 수동 실행 및 코드 푸시는 재수집을 강제합니다. 예약 실행은 GitHub 상황에 따라 지연될 수 있습니다. 수동 실행은 저장소의 **Actions → 미국 유동성 모니터 → Run workflow**에서 시작할 수 있습니다.

[대시보드](https://jungminje19-sudo.github.io/us-liquidity-monitor/) · [일일 보고서](https://jungminje19-sudo.github.io/us-liquidity-monitor/report.md) · [요약 JSON](https://jungminje19-sudo.github.io/us-liquidity-monitor/latest.json) · [시계열 CSV](https://jungminje19-sudo.github.io/us-liquidity-monitor/history.csv)

## 지표와 판정

| 지표 | 출처 및 단위 | 주의 / 경계 |
|---|---|---|
| 상설 레포 | NY Fed, 일별 낙찰액 합계, 십억 달러 | 최근 5개 관측 중 2일 이상 10 / 30, 월말 마지막 평일 제외 |
| SOFR | NY Fed, 대체 FRED, % | SOFR − IORB에 반영 |
| 지급준비금 | FRED WRESBAL, 주간 평균, 십억 달러 | 4주 감소율 3% / 5% |
| ON RRP | FRED RRPONTSYD, 대체 NY Fed, 십억 달러 | 추세 표시 |
| TGA | FRED WTREGEN, 주간 평균, 십억 달러 | 직전 주 대비 증가 50 / 100 |
| SOFR − IORB | SOFR 및 FRED IORB, 동일 미국 관측일로 계산, bp | 최근 5개 관측 중 2일 이상 +10 / +20 |
| HY OAS | ICE Data Indices via FRED BAMLH0A0HYM2, bp | 400 / 500 |
| VIX | Cboe Global Markets, 대체 Cboe via FRED, 지수 포인트 | 25 / 30 |

`risk_current`는 최근 단일 관측 신호를, `risk_recent`와 기존 `risk`는 최근 반복 신호를 포함한 위험도를 표시합니다. SRF와 SOFR−IORB는 같은 자금시장 위험군으로 묶어 큰 신호만 합산합니다. 주의 신호는 1점, 경계 신호는 2점입니다. 신호가 없으면 정상, 1점이면 관찰, 2~3점이면 주의입니다. 경계 신호가 하나 이상이거나 4점 이상이면 경계, 경계 신호가 3개 이상이면 심각으로 분류합니다. 핵심 지표 또는 비교 관측치가 부족하면 판정을 보류합니다.

직전 변화는 직전 발표 관측치와 비교합니다. 5거래일 변화는 일별 지표의 5개 이전 관측치와 비교합니다. 4주·3개월·1년은 각각 28·91·365일 전 기준일 또는 그 직전 7일 이내의 마지막 관측치와 비교합니다. 조회 실패와 관측 지연은 따로 표시합니다. 최근 관측일 허용 범위는 일별 6일, 주간 10일입니다. 휴장 여부나 개별 지표의 정확한 발표 시각은 별도 판정하지 않습니다.

수집은 출처당 최대 3회 시도하고, FRED CSV 실패 시 공식 텍스트 데이터 등 대체 경로가 있으면 이어서 조회합니다. 조회 실패 시 보관된 마지막 관측값은 `last_verified`에 참고용으로 표시하며 당일 검증 성공으로 계산하지 않습니다. HY OAS는 예외적으로 보관 수치를 공개하지 않습니다. 기간별 비교 기준일을 보고서와 대시보드에 표시합니다. 공개 시계열은 `liquidity-data` 브랜치에 누적됩니다. ICE 이용 조건에 따라 HY OAS는 공개 CSV·JSON·보고서에 원자료와 수치 추세를 싣지 않습니다. 개인용 로컬 실행으로 수치와 추세를 확인할 수 있습니다. [ICE 이용 조건](https://fred.stlouisfed.org/series/BAMLH0A0HYM2)

## 실행

Python 3.13 기준입니다. Windows에서 시간대 데이터가 없으면 `python -m pip install tzdata`를 먼저 실행합니다.

```sh
python -m unittest discover -s tests -v
python monitor.py --public --output public
python monitor.py --output output
```

공개 실행의 종료 코드는 0이면 8개 확인, 2이면 일부 지표의 조회 또는 검증 실패입니다. 실패가 있어도 보고서와 공개 데이터는 생성되고 GitHub 실행 요약에 상태가 남습니다.

GitHub Pages의 배포 소스는 **GitHub Actions**입니다. 별도 서버나 API 키가 필요하지 않습니다. 기존 ChatGPT 자동화와 독립적으로 실행되며, 연결 검증용 공개 입력은 위 요약 JSON과 한국어 보고서입니다.

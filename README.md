# 한국 M&A 뉴스 클리핑

한국 M&A, 투자, 기업결합, 스타트업/VC 뉴스를 매일 아침 브리핑하기 위한 수집·분류·출력 파이프라인입니다.

이 프로젝트의 전제는 간단합니다. **100% 누락 없는 M&A 뉴스 수집은 보장할 수 없습니다.** 대신 공식 소스, 포털 뉴스 검색, 전문매체 감시를 계층화하고, 내부 품질 점수와 거래 상태를 이용해 노이즈를 줄입니다.

## 목표 출력

- 매일 08:00 KST 기준 브리핑
- `국내 M&A 핵심`은 뉴스 근거가 있는 국내 M&A 거래·상태 업데이트만 최대 3건 표시하며, 적격 거래가 부족하면 다른 유형으로 채우지 않음
- 텔레그램 M&A 본문은 `국내 M&A`, `한국 연계 크로스보더`, `해외 주요 딜`로 표시하고 내부 JSON에는 세부 지역 판정을 유지
- 순수 해외 거래는 현재 제목에 1조원 또는 10억달러 이상의 규모가 확인된 상위 3건만 `해외 주요 딜`에 표시
- 스타트업 투자유치와 구체적인 IPO 이정표는 텔레그램에서 `스타트업·IPO`로 합치되 내부 거래 유형은 분리 유지
- 회사별 지배구조·승계 변화와 확정된 상법·자본시장법 이정표는 `지배구조·승계·제도`에 표시
- 특정 거래의 공정위·기업결합 심사는 해당 M&A 지역 섹션에 유지하고 `지배구조·승계·제도`와 섞지 않음
- DART만 있는 카드는 `주요 공시`, 뉴스와 같은 거래인 DART는 해당 뉴스 카드의 관련 공시로 표시
- 구체적인 당사자·대상이 있는 M&A 소문은 버리지 않고 `[관측]`으로 표시하되, 추정된 거래 성격은 메타데이터에서 `지분 향방 관측`, `인수 가능성`처럼 사실과 분리
- 확정·진행 거래의 상태와 투자 라운드는 기사 제목 앞 태그로 표시
- 제목은 일반 텍스트로 표시하고 메타데이터 끝의 짧은 `원문 보기 ↗` 링크로 대표 기사·공시에 연결
- 과거 발송 거래는 숨기고 새로운 거래와 중요한 상태 변화만 다시 표시
- Markdown, HTML, Telegram 텍스트 동시 생성

## 구조

```text
config/
  queries.json       검색어, 섹터 태그, 분류 키워드
  sources.json       소스 계층과 운영 정책
newsclipper/
  cli.py             실행 진입점
  pipeline.py        수집 -> 중복 제거 -> 분류 -> 렌더링
  classifier.py      M&A 관련성, 섹터, 단계, 신뢰도 판정
  taxonomy.py        거래 유형, 지배력, 투자자, 지역, 기사 역할 판정
  dedupe.py          URL/제목 기반 중복 제거
  dart_details.py    DART 원문 거래 당사자·금액 추출
  renderers.py       Markdown/HTML/Telegram 출력
  sources/
    naver.py         네이버 뉴스검색 API
    dart.py          OpenDART 공시검색 API
tests/
  test_pipeline.py   샘플 데이터 기반 기본 검증
```

## 빠른 실행

현재 작업공간에서는 시스템 PATH에 Python이 잡혀 있지 않을 수 있습니다. Codex 번들 Python을 사용할 수 있습니다.

```powershell
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m newsclipper.cli --mode sample --out output
```

실행 후 다음 파일이 생성됩니다.

```text
output/briefing.md
output/briefing.html
output/telegram.txt
output/briefing.json
```

## 라이브 수집 실행

`.env.example`을 참고해 환경변수를 설정합니다.

```powershell
$env:NAVER_CLIENT_ID="..."
$env:NAVER_CLIENT_SECRET="..."
$env:DART_API_KEY="..."
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m newsclipper.cli --mode live --out output
```

또는 `.env.example`을 복사해 `.env`를 만들 수 있습니다. `.env`는 `.gitignore`에 포함되어 있어 배포물에 넣지 않는 것을 원칙으로 합니다.

키를 직접 파일에 붙여넣기 싫으면 설정 스크립트로 입력할 수 있습니다.

```powershell
.\scripts\setup_env.ps1
```

네이버 API만 있어도 뉴스 레이더는 동작합니다. DART 키가 있으면 공시 기반 확정 딜 탐지가 추가됩니다. 라이브 모드는 네이버 또는 DART 키가 하나도 없으면 빈 결과물을 만들지 않고 실패합니다.

투자·IPO 기사는 국내 당사자, 국내 자본시장·기관, 원화 거래 같은 한국 연관성이 확인될 때만 사용자 브리핑에 표시합니다. DART 거래 공시는 접수번호의 원문에서 대상회사와 합병상대회사 등을 보강해 같은 거래의 뉴스와 한 사건으로 묶으며, 상세 조회 실패 시에는 공시 자체를 버리지 않고 `주요 공시`의 단독 카드로 돌아갑니다.

`전략적 투자`라는 표현만으로 별도 거래 유형을 만들지 않습니다. 경영권 이전 여부와 거래 구조를 먼저 판정하고, 구체적인 지분 취득은 `지분투자`에 표시합니다. 경영권이 없다는 근거가 있으면 `비경영권`, 실제 사업 목적이 확인되면 `SI`, 지배력이 불명확하면 `지배력 확인 필요` 태그를 붙입니다. VC·CVC 투자유치와 IPO는 내부 JSON에서 각각 `스타트업 자금조달`, `IPO·자본시장`으로 구분하고 텔레그램에서만 `스타트업·IPO`로 합칩니다.

법·제도 기사는 상법·자본시장법의 국회 통과, 국무회의 의결, 정부안 확정, 공포, 시행처럼 실제 단계가 바뀐 경우만 표시합니다. 단순 발의, 개정 필요론, 전문가 제언, 전망과 칼럼은 제외합니다.

라이브 실행은 기본적으로 `.briefing-state/events-v1.json`을 사용해 이전 발송과 같은 거래를 구분합니다. 기사 URL·매체·기사 수만 달라진 반복 보도는 업데이트로 보지 않고, 계약 체결·공개매수·거래 종결·무산처럼 거래 사실이 바뀐 경우만 다시 표시합니다. 이 원장은 텔레그램 전송 전체가 성공한 뒤에만 갱신됩니다.

텔레그램 본문에는 긴 URL과 언론사명을 별도로 노출하지 않습니다. 제목은 파란 링크가 아닌 일반 텍스트로 두고, 메타데이터 끝의 `원문 보기 ↗`만 대표 기사·공시 링크로 표시합니다. 같은 사건의 유사 보도는 `기사 1`, `기사 2`, 관련 공시는 `공시: 합병 결정`처럼 대표 기사 아래에 모읍니다. M&A 지역은 `국내 M&A`, `한국 연계 크로스보더`, `해외 주요 딜`로 표시합니다. 한국·해외 당사자 근거를 모두 찾지 못한 M&A는 국내로 추정하지 않고 Telegram 대상에서 제외합니다. 순수 해외 거래의 금액 기준과 최대 3건 제한은 발송 이력 평가 전에 적용해, 보내지 않은 거래가 발송 원장에 기록되지 않게 합니다. 내부 JSON에는 국내·인바운드·아웃바운드·해외·미확인 판정과 내부 섹션을 그대로 보존하고 실제 텔레그램 섹션은 `public_section`에 별도로 기록합니다. 메시지가 길어지면 카드와 섹션 문맥을 유지한 채 안전하게 나눕니다.

추측성 기사도 구체적인 거래 당사자와 인수·매각·합병 대상이 확인되면 정보 전달용으로 유지합니다. 다만 `가능성`, `관측`, `거론`, `매각이냐 유지냐` 같은 표현은 내부 `deal_status=rumor`와 낮은 분류 확신도로 저장하고 Telegram 제목에는 `[관측]`을 붙입니다. 공식 절차나 확정 사실이 없는 일반 M&A 전망은 계속 제외합니다. 같은 관측이 다음 날 다른 제목으로 반복돼도 하나의 사건으로 보고, 계약·입찰·거래 종결처럼 중요한 사실이 추가된 경우에만 업데이트로 다시 표시합니다.

분류 단계에서는 무보증사채 발행, 공장 후보지 실사, 투자유치 지원사업, 자사주 매각, 구체 거래가 없는 M&A 동향 기사를 거래 뉴스에서 제외합니다. 거래 상태와 금액은 현재 기사 제목을 우선하며, 검색 요약문에 섞인 과거 계약이나 과거 거래금액만으로 현재 거래를 승격하거나 금액을 표시하지 않습니다.

텔레그램 발송 환경변수가 있으면 다음처럼 보낼 수 있습니다.

```powershell
$env:TELEGRAM_BOT_TOKEN="..."
$env:TELEGRAM_CHAT_ID="..."
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m newsclipper.cli --mode live --out output --send-telegram
```

`TELEGRAM_CHAT_ID`를 모르면 봇에게 먼저 아무 메시지나 보낸 뒤 다음 스크립트를 실행합니다.

```powershell
.\scripts\get_telegram_chat_id.ps1
```

이메일 발송은 SMTP 환경변수가 필요합니다. Gmail을 쓰는 경우 일반 비밀번호가 아니라 앱 비밀번호가 필요할 수 있습니다.

```powershell
$env:EMAIL_SMTP_HOST="smtp.gmail.com"
$env:EMAIL_SMTP_PORT="587"
$env:EMAIL_SMTP_USERNAME="you@example.com"
$env:EMAIL_SMTP_PASSWORD="..."
$env:EMAIL_FROM="you@example.com"
$env:EMAIL_TO="you@example.com"
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m newsclipper.cli --mode live --out output --send-email
```

매일 운영용으로는 날짜별 아카이브를 권장합니다.

```powershell
.\scripts\run_daily.ps1
```

이 스크립트는 `archive/YYYY-MM-DD/` 아래에 결과물을 저장하고, 텔레그램 발송을 시도합니다. 이메일 발송은 사용자가 다시 켜기 전까지 운영 자동화에서 제외합니다.

자동 실행 룰은 다음과 같습니다.

- 월요일 08:00 KST: 최근 72시간 수집
- 화~금 08:00 KST: 최근 24시간 수집
- 토~일: 실행하지 않음

## 운영 원칙

- 유료기사의 제목과 공개 패시지는 내부 탐지 신호로만 사용합니다.
- 외부 배포물에는 원문 문장 2~3줄을 그대로 싣지 않습니다.
- 공시, 공정위, 회사 보도자료로 교차 확인된 건만 `신뢰도 높음`으로 올립니다.
- 단독 보도, 매각설, 출처 1개뿐인 내용은 `확인 필요` 또는 `보도 기반`으로 표시합니다.
- 공개 사이트, 블로그, 뉴스레터로 확장할 경우 뉴스저작권 라이선스를 별도 검토합니다.

## 중간 수정 지점

완성형으로 만들되, 아래 지점은 운영 중 계속 조정합니다.

1. 검색어: 누락/노이즈에 따라 `config/queries.json` 수정
2. 섹터 태그: 실제 딜 분포에 따라 섹터 키워드 보강
3. 중요도 점수: 너무 많은/적은 핵심 3건이 나오면 가중치 조정
4. 배포 포맷: 텔레그램, 블로그, 웹 아카이브 중 우선순위 조정
5. 전문매체 감시: 네이버 API 누락이 확인되는 매체부터 보완

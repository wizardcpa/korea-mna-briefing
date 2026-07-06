# Issue Log

이 문서는 운영 중 확인된 주요 문제, 원인, 수정 내용, 검증 결과, 남은 리스크를 남기기 위한 기록입니다.

## 2026-07-02 - 거래 단위 중복과 DART 주식분할 오묶음

### 상태

- 해결 반영 완료
- 실제 텔레그램 재발송은 하지 않음
- 코드 수정 커밋: `8770681`
- 내부 회귀 테스트 3회 반복 통과 후 GitHub `main` 반영 완료

### 현상

2026-07-02 08:00 KST 텔레그램 브리핑에서 같은 거래 또는 같은 투자유치 이슈가 `핵심 3건`과 본문 섹션에 다시 노출됐다. 일부 DART 공시는 같은 회사라는 이유로 다른 성격의 공시가 유사 보도로 붙었다.

대표 사례:

- `예별손보` 인수전 기사가 핵심 항목과 `진행 중 딜/매각설`, `딜 무산/후속` 성격의 기사로 분산될 수 있었다.
- `트웰브랩스` 투자유치 기사가 `전략적 투자/소수지분`과 `스타트업/VC` 성격으로 갈라질 수 있었다.
- `롯데렌탈 - TPG` 관련 기사가 기업결합, 지분매각 논의, 렌터카 사업 매각 기사로 나뉘어 표시될 수 있었다.
- `한울앤제주`의 `타법인주식및출자증권양수결정` 밑에 M&A와 직접 관련 없는 `주식분할결정` 공시가 유사 보도로 붙었다.
- `KMF2026` 행사 기사와 IPO 리그테이블 기사처럼 실제 투자유치나 딜 이벤트가 아닌 항목이 스타트업/VC 후보로 남을 수 있었다.

### 원인

- 텔레그램 렌더링은 핵심 항목 제외를 클러스터 단위로 처리하도록 개선됐지만, 로컬 작업본이 GitHub 최신본보다 뒤처져 있어 해당 수정이 반영되지 않은 상태였다.
- `예별손보`, `트웰브랩스`, `롯데렌탈 - TPG`에 대한 거래 단위 alias가 없어 제목 표현과 stage가 달라질 때 서로 다른 이슈로 분리될 수 있었다.
- DART 공시에서 `타법인주식및출자증권양수결정`과 `주식분할결정`이 모두 같은 회사명 기반 fallback key로 떨어질 수 있었다. 거래 행위가 다른데도 action이 충분히 구분되지 않았다.
- 행사, 네트워킹, 리그테이블성 기사는 스타트업/VC 키워드를 포함하지만 실제 투자유치나 IPO 이벤트가 아닌 경우가 있었다.

### 수정 내용

- `newsclipper/renderers.py`
  - 텔레그램 출력에서 전체 기사 목록을 먼저 클러스터링하고, 핵심 항목에 포함된 클러스터는 본문 섹션에서 통째로 제외하도록 했다.
  - 클러스터 대표 항목은 뉴스 기사를 DART보다 우선하게 유지했다.
- `newsclipper/pipeline.py`
  - 핵심 3건 선정도 기사 단위가 아니라 이슈 클러스터 대표 단위에서 고르도록 바꿨다.
- `newsclipper/issues.py`
  - `예별손보매각`, `트웰브랩스투자`, `롯데렌탈tpg` alias와 action override를 추가했다.
  - 2026-07-01에 반영된 `위메이드네오펄스매각`, `한화생명애큐온`, `싸이터시리즈a`, `씨아이에스케미칼엘앤에프투자` alias를 로컬 작업본에도 반영했다.
  - `타법인주식및출자증권 양수/취득/양도/처분`은 control-transfer로, `주식분할/액면분할/주식병합/액면병합`은 corporate-action으로 구분했다.
- `newsclipper/classifier.py`
  - 실제 투자유치가 없는 KMF/행사/네트워킹류와 리그테이블성 기사를 제외하는 필터를 추가했다.
- `config/queries.json`
  - DART 제외 키워드에 `주식분할`, `주식분할결정`, `주식병합`, `주식병합결정`, `액면병합`을 추가했다.
- `tests/test_briefing_regressions.py`
  - 오늘 확인된 중복 및 오묶음 사례를 회귀 테스트로 추가했다.

### 검증

실제 텔레그램 재발송은 하지 않았다. 로컬 코드 검증만 반복 수행했다.

- 오늘 중복 및 오묶음 사례 타깃 테스트 8개: 통과
- 전체 unittest: 80개, 3회 통과

검증 명령:

```powershell
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest tests.test_briefing_regressions.BriefingRegressionTest.test_yebyeol_sale_articles_do_not_reappear_after_top_cluster tests.test_briefing_regressions.BriefingRegressionTest.test_twelvelabs_funding_variants_cluster_across_sections tests.test_briefing_regressions.BriefingRegressionTest.test_lotte_rental_tpg_articles_cluster_across_sections tests.test_briefing_regressions.BriefingRegressionTest.test_dart_stock_split_is_not_similar_to_share_acquisition tests.test_briefing_regressions.BriefingRegressionTest.test_startup_event_and_league_table_without_actual_deal_are_not_relevant tests.test_briefing_regressions.BriefingRegressionTest.test_wemade_news_and_dart_are_single_confirmed_cluster tests.test_briefing_regressions.BriefingRegressionTest.test_hanwha_acuon_articles_cluster_across_sections tests.test_briefing_regressions.BriefingRegressionTest.test_funding_and_strategic_investment_variants_are_clustered -v
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -v
```

### 남은 리스크

- alias가 없는 새 거래에서 기사 제목이 극단적으로 다르면 추가 중복이 발생할 수 있다.
- 한 기사에 여러 보험사 매각 건처럼 복수 거래가 같이 들어간 종합 기사는 대표 거래 추론이 완벽하지 않을 수 있다.
- 중복 제거를 더 공격적으로 하면 서로 다른 거래를 하나로 합치는 반대 오류가 커질 수 있으므로, 확인된 거래 신호가 있는 경우부터 좁게 확장한다.

### 운영 영향

오늘 재발송은 하지 않았다. GitHub Actions 또는 외부 cronjobs가 `main` 브랜치를 기준으로 다음 정기 실행을 호출하면 수정된 로직이 적용된다.

## 2026-07-01 - 같은 거래 이슈의 섹션 간 반복 출력

### 상태

- 해결 반영 완료
- 수정 커밋: 이 항목이 포함된 커밋
- 실제 텔레그램 재발송은 하지 않음

### 현상

2026-07-01 08:00 KST 텔레그램 브리핑에서 같은 거래 이슈가 `핵심 3건`, `진행 중 딜/매각설`, `해외 PE/크로스보더`, `전략적 투자/소수지분`, `확정 딜/공시`, `OpenDART 공시` 사이에 반복 출력됐다.

대표 사례:

- `IMM PE - 코오롱인더스트리 반도체 소재 사업부` 기사: 핵심 항목의 유사 보도 링크로 표시된 뒤 아래 섹션에 다시 노출될 수 있었다.
- `위메이드 - 네오펄스` 최대주주 변경/지분 매각 건: 뉴스와 OpenDART 공시가 별도 섹션으로 갈라졌다.
- `한화생명 - 애큐온캐피탈` 인수 우협 건: 진행 중 딜, 해외 PE 맥락, 확인 필요성 표현이 섞이면서 반복될 수 있었다.
- `싸이터` 시리즈A 투자유치 및 `씨아이에스케미칼 - 엘앤에프` 전략적 투자 기사: 제목 표현 차이로 유사 보도로 묶이지 않았다.

### 원인

- 텔레그램 렌더링에서 `핵심 3건`에 포함된 이슈를 아래 섹션에서 제외할 때, 실제 클러스터 전체가 아니라 대표 `issue_key`만 제외했다. fuzzy clustering으로 묶인 보조 기사의 개별 `issue_key`가 대표 key와 다르면 아래 섹션에 다시 출력될 수 있었다.
- 같은 거래라도 뉴스 기사와 DART 공시의 `origin`, `stage`, `display_section`이 달라 별도 클러스터로 남았다.
- 위메이드/네오펄스, 한화생명/애큐온, 싸이터 시리즈A, 씨아이에스케미칼/엘앤에프처럼 오늘 확인된 표현 조합에 대한 명시 alias가 없었다.

### 수정 내용

- `newsclipper/renderers.py`
  - 텔레그램 출력에서 전체 기사 목록을 먼저 클러스터링한 뒤, `핵심 3건`과 섹션 목록이 같은 클러스터 객체를 공유하게 했다.
  - 핵심 항목에 포함된 클러스터는 아래 섹션에서 통째로 제외되도록 바꿨다.
  - 뉴스와 DART 공시가 같은 클러스터에 있을 때는 뉴스 기사를 대표 항목으로 우선 표시하고, DART 공시는 유사 보도 링크로 붙도록 했다.
- `newsclipper/issues.py`
  - `위메이드네오펄스매각`, `한화생명애큐온`, `싸이터시리즈a`, `씨아이에스케미칼엘앤에프투자` alias와 action override를 추가했다.
  - 각 alias는 회사명만으로 묶지 않고, 매각/인수/시리즈A/전략적 투자 같은 거래 신호가 같이 있을 때만 적용되도록 제한했다.
- `tests/test_briefing_regressions.py`
  - 오늘 확인된 네 가지 중복 패턴을 회귀 테스트로 추가했다.

### 검증

실제 텔레그램 재발송은 하지 않았다. 로컬 코드 검증만 반복 수행했다.

- 오늘 중복 사례 타깃 테스트 4개: 3회 통과
- 전체 unittest: 69개, 3회 통과

### 남은 리스크

- 이 수정은 “같은 거래가 여러 섹션에 반복 출력되는 문제”를 줄이는 데 초점을 둔다. 서로 의미만 비슷한 업계 종합 기사까지 모두 자동으로 묶지는 않는다.
- alias가 없는 새로운 거래, 약칭이 크게 다른 거래, 한 기사에 여러 딜이 섞인 종합 기사에서는 추가 중복이 남을 수 있다.
- 유사도 기준을 더 공격적으로 높이면 중복은 더 줄지만, 서로 다른 거래를 하나로 합치는 반대 오류가 커진다. 현재는 확인된 거래 신호 중심으로 보수적으로 유지했다.

### 운영 영향

오늘 재발송은 하지 않는다. GitHub Actions 또는 외부 cronjobs가 `main` 브랜치를 기준으로 다음 정기 실행을 호출하면 수정된 로직이 적용된다. 외부 cronjobs가 특정 커밋 SHA를 고정해 호출하는 설정이라면 별도 확인이 필요하다.

## 2026-06-29 - 군산조선소 유사 보도 중복 출력

### 상태

- 해결 반영 완료
- 수정 커밋: `6e64bab Fix M&A issue clustering for sale variants`
- 실제 발송 테스트는 수행하지 않음

### 현상

2026-06-29 08:00 KST 텔레그램 브리핑에서 군산조선소 매각 관련 보도가 `진행 중 딜/매각설` 섹션에 여러 개의 별도 항목으로 출력됐다.

예시 항목:

- `9년 만에 '새 주인' 맞은 군산조선소...`
- `'군산조선소' 새 주인 맞았다...제이오션중공업, HD현대중공업과 본계약...`
- `군산조선소 새 주인 찾았다...제이오션중공업, HD현대중공업과 본계약 체...`
- `제이오션중공업, 군산조선소 새 주인 된다...HD현대중공업과 7800억 계...`
- `HD현대重, '군산조선소' 7800억원에 매각...제이오션重 새 주인으로`

### 원인

1차 중복 제거는 URL과 거의 동일한 제목만 제거한다. 서로 다른 매체가 같은 딜을 제목만 바꿔 보도한 경우에는 `newsclipper.issues.issue_key()`와 텔레그램 렌더링 단계의 이슈 클러스터링이 같은 사건으로 묶어야 한다.

이번 건은 아래 이유로 같은 이슈로 묶이지 않았다.

- `군산조선소`, `제이오션중공업`, `제이오션重`, `HD현대중공업`, `HD현대重` 표현이 안정적으로 같은 canonical entity로 연결되지 않았다.
- `본계약`, `새 주인`, `매각`, `인수`가 각각 다른 deal action으로 잡혀 같은 사건이 다른 `issue_key`로 갈라졌다.
- 회사명 추출 단계에서 `7800억원`, `건조`, `동사`, `착수한다`, `인수`, `업계`, `이번`, `전환점` 같은 비회사 표현이 회사 후보로 들어가 issue key 품질을 떨어뜨렸다.

### 수정 내용

- `newsclipper/company_extractor.py`
  - 금액 표현과 일반명사/동사형 표현을 회사명 후보에서 제외했다.
- `newsclipper/issues.py`
  - `군산조선소`, `제이오션중공업`, `제이오션重`, `HD현대중공업`, `HD현대重` alias를 추가했다.
  - `acquisition`, `control-transfer`, `sale-process`를 ownership transfer 계열로 묶어 같은 소유권 이전 딜이 표현 차이 때문에 분리되지 않게 했다.
  - `진행 중 딜/매각설`, `확정 딜/공시`에 보수적인 fuzzy clustering을 추가했다. 공통 canonical entity와 거래 action family가 맞을 때만 병합한다.
- `tests/test_briefing_regressions.py`
  - 군산조선소 관련 5개 유사 보도가 텔레그램에서 하나의 이슈와 `유사 보도 4건`으로 묶이는 회귀 테스트를 추가했다.

### 검증

실제 텔레그램 발송은 하지 않았다. 로컬 코드 검증만 수행했다.

- 군산조선소 회귀 테스트: 통과
- 전체 unittest: 63개 통과

검증 명령:

```powershell
& "C:\Users\wizar\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -v
```

### 남은 리스크

- 이번 수정은 군산조선소 건과 유사한 소유권 이전 딜의 중복 출력 가능성을 줄이지만, 모든 매체 표현 차이를 완전히 제거하지는 못한다.
- 새로운 딜에서 약칭, 금액, 자산명, 인수자/매도자 표현이 크게 갈리면 추가 alias 또는 entity extraction 개선이 필요할 수 있다.
- 너무 공격적인 fuzzy clustering은 서로 다른 딜을 하나로 합치는 반대 오류를 만들 수 있으므로, 현재는 공통 canonical entity가 있을 때만 병합하도록 보수적으로 유지했다.

### 운영 영향

GitHub Actions가 `main` 브랜치를 기준으로 실행되면 다음 발송부터 수정된 로직이 적용된다. 외부 cronjobs가 특정 커밋 SHA를 고정해 호출하는 설정이라면 별도 확인이 필요하다.

## 2026-06-30 - 롯데손보/골프존홀딩스 유사 보도 중복 출력

### 상태

- 해결 반영 완료
- 실제 텔레그램 추가 발송은 하지 않음
- 다음 정기 발송부터 반영 예정

### 현상

2026-06-30 08:00 KST 브리핑에서 같은 이슈가 여러 섹션 또는 여러 항목으로 반복 출력됐다.

- `롯데손보` 인수전 관련 기사가 `핵심 3건`, `진행 중 딜/매각설`, `딜 무산/후속`에 나뉘어 표시됐다.
- `골프존홀딩스` 공개매수 및 자진상폐 추진 관련 기사가 `전략적 투자/소수지분`과 `확정 딜/공시`에 여러 항목으로 나뉘어 표시됐다.

### 원인

- `롯데손보` 기사에 `KDB생명`, `예별손보` 등이 함께 언급되면서 기존 `kdb생명` alias가 롯데손보 중심 기사를 잘못 대표했다.
- `롯데손보 매각`, `롯데손보 인수전`, `신한금융 참전`, `한투 후보군` 같은 표현이 하나의 딜 단위로 묶이지 않았다.
- `골프존홀딩스 공개매수`, `자진 상장폐지`, `최대주주 공개매수`, `원앤파트너스`, `에스제이투자홀딩스` 표현이 같은 거래임에도 서로 다른 issue key로 분리됐다.
- `공개매수자`, `잔여`, `보통주`, `참여여부`, `주관사` 같은 비회사 표현이 회사 후보로 들어가 canonical key 품질을 떨어뜨렸다.
- 공개매수/자진상폐 건이 일부는 `전략적 투자/소수지분`, 일부는 `확정 딜/공시`로 갈라졌다.

### 수정 내용

- `newsclipper/issues.py`
  - `롯데손보매각` alias를 추가하고, 롯데손보 기사에 부차적으로 언급된 `kdb생명` alias가 대표 key를 빼앗지 않게 했다.
  - `골프존홀딩스공개매수` alias를 추가해 공개매수, 자진상폐, 상장폐지, 잔여지분, 소수주주, 원앤파트너스, 에스제이투자홀딩스 표현을 같은 이슈로 묶었다.
  - `take-private` action을 추가해 공개매수 기반 자진상폐 건을 일반 지분투자와 구분했다.
  - 회사명 후보에서 잡음으로 쓰인 일반명사/동사형 표현을 추가 제외했다.
- `newsclipper/company_extractor.py`
  - 롯데손보/골프존홀딩스 사례에서 회사명처럼 잡힌 단어들을 stopword에 추가했다.
  - 금액형 표현 필터를 유지해 숫자/금액이 회사명 후보가 되지 않게 했다.
- `newsclipper/classifier.py`
  - 공개매수와 자진상폐/상장폐지 신호가 같이 있는 경우 `전략적 투자/소수지분`보다 `확정 딜/공시`로 먼저 분류되게 했다.
- `tests/test_briefing_regressions.py`
  - 롯데손보 매각 관련 5개 기사와 골프존홀딩스 공개매수 관련 5개 기사에 대한 회귀 테스트를 추가했다.

### 검증

실제 텔레그램 추가 발송은 하지 않았다. 로컬 코드 검증만 수행했다.

- 롯데손보 매각 회귀 테스트: 통과
- 골프존홀딩스 공개매수 회귀 테스트: 통과
- 전체 unittest: 71개 통과

검증 명령:

```powershell
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -v
```

### 남은 리스크

- 롯데손보처럼 한 기사에 여러 보험사 매각 건이 함께 언급되는 종합 기사에서는 대표 딜을 완벽히 추론하기 어렵다. 현재는 제목/본문에 롯데손보가 있고 매각/인수전 신호가 있을 때만 `롯데손보매각`으로 묶는다.
- 공개매수는 일반 지분투자와 자진상폐 목적 공개매수가 섞일 수 있다. 현재는 `공개매수`와 `상장폐지/상폐/잔여지분/소수주주/최대주주` 신호가 같이 있을 때만 `take-private`으로 본다.
- 새 딜에서 약칭이나 투자자명이 크게 다르면 추가 alias가 필요할 수 있다.

### 운영 영향

오늘 추가 발송은 하지 않는다. GitHub Actions 또는 외부 cronjobs가 다음 정기 실행을 호출하면 수정된 로직이 적용된다.

## 2026-07-03 - 비M&A 기사 핵심 노출 및 동일 딜 분산 출력

### 상태

- 해결 반영 완료
- 실제 텔레그램 추가 발송은 하지 않음
- 다음 정기 발송부터 반영 예정

### 현상

2026-07-03 08:00 KST 브리핑에서 거래성이 약하거나 없는 기사가 핵심 또는 주요 섹션에 노출됐고, 일부 동일 딜이 여러 항목으로 분산됐다.

- `디벨로퍼로 진화한 대기업...` 부동산 개발 트렌드 기사가 `핵심 3건`에 포함됐다.
- `이지스운용/이지스자산운용`의 `케이트윈타워/더케이트윈타워` 인수 관련 보도가 같은 이슈로 완전히 묶이지 않았다.
- `리그테이블`, `KDDX 수주`, 스타트업 행사/지원/협약성 기사가 M&A 또는 스타트업/VC 딜처럼 표시됐다.
- `한미 임종훈 지분 매각`, `광진실업 최대주주 변경`처럼 뉴스와 공시 또는 관련 보도가 같은 이슈로 묶이지 않았다.
- OpenDART에서 `투자설명서(집합투자증권)`의 `분할매매` 문구가 `분할` 키워드에 걸려 M&A 공시처럼 표시됐다.

### 원인

- `품었다`, `새 주인`, `투자`, `분할` 같은 단어가 실제 지분/경영권 거래인지 확인하기 전에 강한 거래 신호로 쓰였다.
- 핵심 3건 선정 로직이 본문 후보와 같은 기준을 사용해, 전략투자/스타트업/규제 섹션의 약한 후보가 상단으로 올라올 수 있었다.
- 동일 딜의 자산명/운용사 약칭이 canonical alias에 없어서 `이지스운용`과 `이지스자산운용`, `케이트윈타워`와 `더케이트윈타워`가 갈라졌다.
- DART 공시 필터가 보고서명에 포함된 일반 명사형 `분할`과 회사분할/분할합병을 구분하지 못했다.

### 수정 내용

- `newsclipper/classifier.py`
  - 리그테이블/주관사 순위, KDDX/구축함 수주, 사업자 선정, 디벨로퍼/개발사업 트렌드를 비거래성 후보로 제외했다.
  - 스타트업/VC 섹션에서 행사, 협약, 지원 강화, 창업 페스티벌, 투자유치 지원처럼 실제 투자유치가 아닌 항목을 제외했다.
  - `앤트로픽-삼성 AI칩 생산 협의`, `브랜드 빌더 사업 본격화`처럼 협력/사업확장 기사도 투자유치나 IPO 신호가 없으면 제외하도록 했다.
- `newsclipper/issues.py`
  - `이지스케이트윈타워`, `한미임종훈지분매각`, `태광산업트러스톤`, `광진실업최대주주변경` alias를 추가했다.
  - 운용사/자산명 약칭과 뉴스-DART 간 표현 차이를 같은 이슈로 묶도록 보강했다.
- `newsclipper/pipeline.py`
  - 핵심 3건 후보 기준을 별도로 강화했다.
  - 전략적 투자/스타트업/규제/지배구조 항목은 제목이나 본문에 실제 지분, 주주, 투자유치, 기업결합 등 명확한 신호가 있을 때만 핵심 후보가 되게 했다.
- `newsclipper/sources/dart.py`
  - `투자설명서`, `집합투자증권`, `증권투자신탁`, `분할매매` 공시를 제외했다.
  - `분할` 키워드는 `회사분할`, `분할합병`, `분할결정` 등 거래성 분할일 때만 통과하게 했다.
- `tests/test_briefing_regressions.py`
  - 2026-07-03 오류 사례 회귀 테스트를 추가했다.
  - 비M&A 노이즈 제외, 이지스-케이트윈타워 묶음, 한미/광진실업 뉴스-DART 묶음, DART 펀드 투자설명서 제외를 테스트에 고정했다.

### 검증

실제 텔레그램 추가 발송은 하지 않았다. 로컬 코드 검증만 수행했다.

- 2026-07-03 신규 회귀 테스트 4개: 통과
- 전체 unittest 1회차: 84개 통과
- 전체 unittest 2회차: 84개 통과
- 전체 unittest 3회차: 84개 통과

검증 명령:

```powershell
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -v
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -q
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests -p "test*.py" -q
```

### 남은 리스크

- 새 딜에서 약칭이나 자산명이 전혀 다르게 쓰이면 추가 alias가 필요할 수 있다.
- 필터를 강화했기 때문에 일부 경계선상의 시장동향/정책성 기사 중 실제 거래 단서가 약한 항목은 제외될 수 있다.
- 종합 기사 하나에 여러 딜이 함께 언급되는 경우 대표 딜 판단은 여전히 완벽하지 않다.

### 운영 영향

오늘 추가 발송은 하지 않는다. 다음 정기 실행이 `main`의 최신 코드를 사용하면 수정된 로직이 적용된다.

## 2026-07-06 - 전략적 투자와 VC/스타트업 투자 기준 분리

### 상태

- 로컬 수정 및 내부 테스트 완료
- 실제 텔레그램 추가 발송은 하지 않음
- GitHub `main` 반영 완료: `307893f`

### 현상

2026-07-06 08:00 KST 브리핑에서 소수지분 투자성 기사가 한 섹션에 섞이고, 일부 비딜성 기사와 부인/후속 기사가 잘못된 섹션에 표시됐다.

- `젠큐릭스 "매각 추진 없다"`처럼 매각 부인 성격의 기사가 진행 중 딜로 보일 수 있었다.
- 삼성 엘리먼트 투자처럼 운영회사의 전략적 지분투자와, VC/CVC의 스타트업 투자유치가 같은 기준으로 처리됐다.
- 중국 IPO/보험자금 해설, 창업자 조언, 초기창업패키지 평가, 절세/가업승계 칼럼처럼 실제 딜 이벤트가 아닌 기사가 후보로 남을 수 있었다.
- `최대주주변경을수반하는주식양수도계약체결` 유형이 전략적 투자로 오분류될 수 있었다.
- `종료보고서(자산양수도)` 같은 후속 공시가 같은 회사의 타법인주식 양수 공시와 다른 이슈로 갈라질 수 있었다.

### 원인

- 기존 `전략적 투자/소수지분` 섹션이 최대주주, 1대주주, 투자 확대, 지분투자를 모두 넓게 받아들였다.
- `스타트업/VC` 섹션도 투자유치, IPO, 창업지원, 해설성 기사를 충분히 구분하지 못했다.
- CVC는 운영회사 직접투자와 성격이 다른데도 전략적 투자와 VC 투자 사이의 기준이 코드에 분리돼 있지 않았다.
- DART와 뉴스의 후속 공시 표현이 같은 거래인지 판별하는 canonical key가 일부 부족했다.

### 수정 내용

- `newsclipper/classifier.py`
  - 섹션명을 `전략적 투자`와 `VC/스타트업 투자`로 분리했다.
  - 운영회사가 직접 사업 목적상 소수지분을 취득하는 경우를 `전략적 투자`로 분류한다.
  - VC, CVC, 벤처캐피탈, 투자조합이 참여한 투자유치는 `VC/스타트업 투자`로 분류한다.
  - `최대주주변경`, `주식양수도`, `경영권 양수도`는 전략적 투자가 아니라 `확정 딜/공시`로 우선 분류한다.
  - `추진 없다`, `계획 없다`, `부인`, `사실무근` 등 딜 부인 문맥은 `딜 무산/후속`으로 분류한다.
  - 중국 IPO/보험자금 해설, 창업자 조언, 창업지원 평가, 절세/가업승계 칼럼 등 비딜성 노이즈를 제외했다.
- `newsclipper/renderers.py`
  - 텔레그램 섹션명을 새 기준에 맞춰 바꿨다.
  - CVC를 해외 PE/크로스보더 트리거에서 제외했다.
  - 지배구조 및 VC/스타트업 투자 기사가 해외 단어만으로 크로스보더 섹션으로 이동하지 않도록 했다.
- `newsclipper/pipeline.py`
  - 핵심 3건 선별 기준을 새 섹션명에 맞춰 조정했다.
  - 전략적 투자 핵심 후보에서 `1대 주주` 띄어쓰기 표현을 인식하게 했다.
- `newsclipper/issues.py`
  - `베노티앤알최대주주변경`, `애드바이오텍자산양수도` alias를 추가했다.
  - `종료보고서(자산양수도)`와 자산/출자증권 양수도 후속 공시를 같은 control-transfer 계열로 묶게 했다.
- `config/queries.json`
  - stage keyword의 섹션명을 `전략적 투자`, `VC/스타트업 투자`로 변경했다.
  - 기존 키 이름은 코드에서 호환 처리한다.
- `tests/test_pipeline.py`
  - 전략적 투자와 VC/CVC 투자 분리 테스트를 추가했다.
  - 스타트업/지배구조 해설성 노이즈 제외 테스트를 추가했다.
  - 딜 부인 및 최대주주변경 오분류 방지 테스트를 추가했다.

### 검증

실제 텔레그램 추가 발송은 하지 않았다. 로컬 코드 검증만 수행했다.

- 전체 unittest 1회차: 87개 통과
- 전체 unittest 2회차: 87개 통과
- 전체 unittest 3회차: 87개 통과

검증 명령:

```powershell
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests
& "C:\Users\yhjoo\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -m unittest discover -s tests
```

### 남은 리스크

- 새 투자자명이나 스타트업명이 약칭으로만 보도되면 추가 alias가 필요할 수 있다.
- 외국 스타트업 투자 뉴스와 한국 관련 투자 뉴스를 제목/요약만으로 완벽히 구분하기는 어렵다.
- 필터를 강화했기 때문에 거래 단서가 매우 약한 시장동향성 기사는 제외될 수 있다.

### 운영 영향

오늘 추가 발송은 하지 않았다. 다음 정기 실행부터 수정된 기준이 적용된다.

# Telegram 발송 영수증

성공한 M&A 브리핑 발송의 실제 메시지를 에이전트와 운영자가 다시 확인할 수 있도록 JSON 영수증을 Git에 보존한다.

## 저장 위치

- 개별 영수증: `.delivery-receipts/YYYY-MM-DD/RUN_ID.json`
- 최신 포인터: `.delivery-receipts/latest.json`
- 당일 발송 마커: `.sent-markers/YYYY-MM-DD.txt`의 `receipt_path`

같은 날짜에 강제 재실행하더라도 GitHub Actions 실행 ID별 파일을 사용하므로 이전 영수증을 덮어쓰지 않는다. `latest.json`은 마지막으로 성공한 전체 발송만 가리킨다.

## 에이전트 조회 절차

1. 저장소 기본 브랜치의 `.delivery-receipts/latest.json`을 읽는다.
2. `receipt_path`에 있는 개별 영수증을 읽는다.
3. 개별 파일의 바이트 SHA-256이 `latest.json.receipt_sha256`과 같은지 확인한다.
4. `status`가 `delivered`인지 확인한다.
5. `delivery.messages`를 `sequence` 오름차순으로 읽는다. `text`가 Telegram에 전달된 HTML 메시지 전문이다.
6. 필요하면 각 `text`의 UTF-8 SHA-256을 해당 메시지의 `sha256`과 비교한다.

에이전트가 사용자에게 오늘 메시지를 보여줄 때는 렌더링 전 자료가 아니라 `delivery.messages[].text`를 사용한다. 여러 조각으로 나뉜 발송에는 `[1/N]` 같은 실제 전송 접두사도 포함된다.

영수증 JSON은 Git 속성으로 LF 줄바꿈을 고정한다. 따라서 GitHub 원본 파일과 Windows 체크아웃 모두 같은 파일 바이트 해시를 사용한다.

## 주요 필드

- `receipt_id`: `telegram:BRIEFING_DATE:RUN_ID` 형식의 영수증 식별자
- `briefing_date`, `generated_at`, `sent_at`: 브리핑 기준일, 생성 시각, 발송 확인 시각
- `collection_cutoff_at`: 실제 수집 범위의 기준시각(시간대 포함). 구형 영수증에는 없을 수 있다.
- `workflow_run`: GitHub Actions 실행 ID, 소스 커밋, 워크플로와 실행 URL
- `artifact`: 같은 실행에서 생성한 `telegram.txt`와 `briefing.json`의 아티팩트 경로
- `source_message`: 분할 전 Telegram 본문의 해시와 길이
- `briefing.event_ids`: 실제 발송 카드에 대응하는 사건 ID
- `briefing.delivered_event_facts`: 해당 발송에서 사용자에게 보인 사건 사실
- `delivery.message_count`: 실제 전송 조각 수
- `delivery.message_id_capture`: `captured`, `partial`, `unavailable` 중 하나
- `delivery.messages`: 순서, Telegram 메시지 ID, 전송 시각, 해시, 길이, 메시지 전문

`telegram_message_id`와 `telegram_sent_at`은 Telegram API가 성공 응답으로 준 값만 기록한다. 과거 자료를 사후 복원해 응답을 확인할 수 없으면 값은 `null`이고 `message_id_capture`는 `unavailable`이다.

## 보안 경계

영수증에는 봇 토큰, 환경변수, Telegram API 원문 응답, 비공개 숫자형 채팅 ID를 저장하지 않는다. 공개 채널 사용자명처럼 `@`로 시작하는 목적지만 선택적으로 기록한다. 메시지 본문 자체는 공개 브리핑을 그대로 담으므로 저장소 공개 범위를 바꾸기 전 별도 검토가 필요하다.

## 기록 시점과 실패 처리

영수증은 모든 Telegram 메시지 조각의 API 성공 응답을 받은 뒤 기록하며, 그 다음 이벤트 원장을 갱신한다. 전송이 실패하면 성공 영수증, 최신 포인터, 이벤트 원장을 기록하지 않는다.

운영 실행의 자동 수집 범위는 최신 성공 영수증의 `collection_cutoff_at`까지 확장한다. 이 필드가 없는 구형 영수증은 실제 전송 메시지의 기준시각을 읽고, 기준시각도 없으면 해당 브리핑 날짜의 00:00 KST부터 보수적으로 재수집한다. 발송시각을 수집 기준으로 사용하지 않는다. 영수증 파일의 경로·해시·성공 상태가 맞지 않으면 실행을 중단하므로, 손상된 포인터 때문에 실패한 날짜가 조용히 누락되지 않는다.

Telegram은 여러 메시지를 하나의 원자적 작업으로 보내지 못한다. 여러 조각 중 뒤쪽이 실패하면 앞쪽 일부가 도착했어도 성공 영수증은 생성되지 않는다. 이 경우 Actions 실패 로그를 확인하고 자동 재발송하지 않는다.

## 2026-08-07 백필

실행 `31129504365`의 보관된 Actions 아티팩트 `telegram.txt`, `briefing.json`, 당시 발송 마커를 결합해 `.delivery-receipts/2026-08-07/31129504365.json`을 복원했다. 메시지 전문과 사건 ID는 보존했지만 당시 Telegram API 응답은 저장되지 않았으므로 메시지 ID와 API 기준 발송 시각은 복원하지 않았다. 이 차이는 `provenance=backfill_actions_artifact_and_sent_marker`와 `message_id_capture=unavailable`로 명시한다.

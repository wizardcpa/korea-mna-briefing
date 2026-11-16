# GitHub Actions 외부 실행 설정

현재 로컬 Codex 자동화는 PC가 꺼져 있으면 실행을 보장하기 어렵습니다. 외부 실행은 GitHub Actions로 옮기는 방식이 가장 단순합니다.

## 운영 설정

- 실행 파일: `.github/workflows/daily-briefing.yml`
- 외부 스케줄러가 영업일 08:10 KST에 `workflow_dispatch`로 호출한다. 워크플로 자체에는 `schedule`이 없으며, 코드 업로드는 발송을 시작하지 않는다(`manual-runs/**` 변경은 예외).
- GitHub 실행 환경 대기로 실제 작업 시작이 늦어질 수 있다. 한국 휴일·주말 차단은 워크플로와 CLI에서도 확인한다.
- 실행 내용: 라이브 뉴스 수집, `archive/YYYY-MM-DD` 결과 생성, 텔레그램 발송
- 보관 방식: 생성된 HTML/JSON/Markdown/Telegram 텍스트를 GitHub Actions artifact로 업로드
- 중복 방지: 같은 날짜의 발송 완료 marker가 있으면 뒤 재시도는 자동으로 건너뜀

## GitHub에서 해야 할 일

1. 이 폴더를 GitHub의 private repository에 올립니다.
2. GitHub repository에서 `Settings > Secrets and variables > Actions`로 이동합니다.
3. `Repository secrets`에 아래 값을 추가합니다.

```text
NAVER_CLIENT_ID
NAVER_CLIENT_SECRET
TELEGRAM_BOT_TOKEN
DART_API_KEY
```

`TELEGRAM_CHAT_ID`는 현재 워크플로 환경변수의 채널 값으로 지정한다. 로컬 CLI에서는 환경변수로 설정한다. 운영 워크플로에서는 네이버·DART·텔레그램 키가 모두 필수다.

## 연결 확인과 실패 처리

- 텔레그램 사전 `getChat` 조회는 메시지를 보내지 않는다. 요청별 15초 제한으로 최대 3회 시도하며, 일시 오류에는 기본 2초·4초 간격을 둔다.
- 시간초과·접속 실패·일시 HTTP 오류가 계속되면 경고를 남기고 뉴스 생성 및 실제 발송 단계로 진행한다. 연결 확인을 보류한 것이며 발송 성공으로 간주하지 않는다.
- HTTP 400·401·403·404 또는 명시적인 비일시 API 오류는 중단한다. 토큰과 채널 설정을 확인해야 한다. 오류 본문·토큰 포함 URL은 사전 조회 로그에 출력하지 않는다.
- 응답의 `retry_after`가 10초 이내이면 기다린 후 다시 확인한다. 그보다 긴 대기는 추가 사전 조회 없이 보류하며 실제 전송의 성공 확인은 여전히 필수다.
- 실제 `sendMessage` 응답을 잃으면 이미 전송됐을 가능성이 있으므로 이 조회용 재시도 정책을 적용하지 않는다. 모든 메시지 전송이 성공해야 영수증·발송 이력·날짜 marker를 기록한다. 일부 전송 후 실패했다면 재실행 전에 채널을 확인해야 한다.
- `--since-hours auto`는 마지막 검증된 성공 영수증의 수집 기준 시각까지 범위를 늘려 미발송일을 다시 수집한다. 검색 소스의 결과 상한이나 색인 누락까지 복구를 보장하지는 않는다.

## 첫 실행 확인

1. GitHub repository의 `Actions` 탭으로 이동합니다.
2. `Daily Korean M&A Briefing` workflow를 선택합니다.
3. 먼저 `dry_run=true`로 미리보기만 생성합니다. 이 경우 메시지를 보내거나 발송 이력을 갱신하지 않습니다.
4. 실제 발송이 필요하고 승인된 경우에만 `dry_run=false`로 실행하고 텔레그램 도착을 확인합니다. 실패 실행을 재시도하면 실제 발송이 일어날 수 있습니다.
5. 실행 결과의 `Artifacts`에서 해당 날짜의 `briefing.html`, `briefing.json`, `telegram.txt`를 확인할 수 있습니다.

## 중복 발송 주의

GitHub Actions 안에서는 같은 날짜 marker로 중복 발송을 막습니다. 다만 기존 Codex 로컬 자동화나 다른 외부 스케줄러가 별도로 켜져 있으면 GitHub 바깥에서 한 번 더 보낼 수 있으므로 하나만 운영해야 합니다.

## 웹버전으로 확장할 때

현재 설정은 텔레그램 발송과 비공개 artifact 보관까지입니다. 웹으로 공개하려면 다음 중 하나를 추가로 선택해야 합니다.

- GitHub Pages: 생성된 HTML을 공개 페이지로 배포
- Cloudflare Pages 또는 Vercel: 정적 사이트로 배포
- 개인 블로그: `briefing.md`를 블로그 글 형식으로 변환해 게시

공개 웹버전을 만들 때는 유료 기사 본문, 과도한 원문 인용, 비공개 로컬 경로가 노출되지 않도록 별도 검수가 필요합니다.

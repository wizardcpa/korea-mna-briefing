# GitHub Actions 외부 실행 설정

현재 로컬 Codex 자동화는 PC가 꺼져 있으면 실행을 보장하기 어렵습니다. 외부 실행은 GitHub Actions로 옮기는 방식이 가장 단순합니다.

## 지금 만든 설정

- 실행 파일: `.github/workflows/daily-briefing.yml`
- 실행 시간: 월요일부터 금요일까지 08:05, 08:20, 08:35, 08:50 KST에 재시도
- 실제 cron 기준: 일요일부터 목요일까지 23:05, 23:20, 23:35, 23:50 UTC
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
TELEGRAM_CHAT_ID
```

선택 값:

```text
DART_API_KEY
```

`DART_API_KEY`가 없으면 실행 전 점검에서 실패합니다. DART 공시까지 포함하는 운영 기준이라면 반드시 추가해야 합니다.

## 첫 실행 확인

1. GitHub repository의 `Actions` 탭으로 이동합니다.
2. `Daily Korean M&A Briefing` workflow를 선택합니다.
3. `Run workflow`로 수동 실행합니다.
4. 텔레그램 메시지가 정상 도착하는지 확인합니다.
5. 실행 결과의 `Artifacts`에서 해당 날짜의 `briefing.html`, `briefing.json`, `telegram.txt`를 확인할 수 있습니다.

## 중복 발송 주의

GitHub Actions 안에서는 같은 날짜 marker로 중복 발송을 막습니다. 다만 기존 Codex 로컬 자동화나 다른 외부 스케줄러가 별도로 켜져 있으면 GitHub 바깥에서 한 번 더 보낼 수 있으므로 하나만 운영해야 합니다.

## 웹버전으로 확장할 때

현재 설정은 텔레그램 발송과 비공개 artifact 보관까지입니다. 웹으로 공개하려면 다음 중 하나를 추가로 선택해야 합니다.

- GitHub Pages: 생성된 HTML을 공개 페이지로 배포
- Cloudflare Pages 또는 Vercel: 정적 사이트로 배포
- 개인 블로그: `briefing.md`를 블로그 글 형식으로 변환해 게시

공개 웹버전을 만들 때는 유료 기사 본문, 과도한 원문 인용, 비공개 로컬 경로가 노출되지 않도록 별도 검수가 필요합니다.

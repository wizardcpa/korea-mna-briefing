from __future__ import annotations

from datetime import datetime, timedelta, timezone

from newsclipper.models import NewsItem


def sample_items() -> list[NewsItem]:
    now = datetime.now(timezone.utc)
    return [
        NewsItem(
            title="한빛산업, 물류 자회사 한빛로지스 매각 우선협상대상자에 케이브릿지PE 선정",
            url="https://example.com/deal-1",
            source="example.com",
            published_at=now - timedelta(hours=1),
            raw_snippet="한빛산업이 비핵심 물류 자회사 한빛로지스 매각 절차에서 케이브릿지PE를 우선협상대상자로 선정한 것으로 전해졌다.",
            origin="naver_news",
            metadata={
                "query": "회사 매각",
                "companies": ["한빛산업", "한빛로지스", "케이브릿지PE"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="리브클라우드, 전략적 투자 유치 후 대기업 SI 계열 편입 가능성 부각",
            url="https://example.com/startup-1",
            source="example.com",
            published_at=now - timedelta(hours=2),
            raw_snippet="AI 기반 업무 자동화 소프트웨어 기업 리브클라우드가 신규 투자유치를 마무리했다.",
            origin="naver_news",
            metadata={
                "query": "투자유치 인수",
                "companies": ["리브클라우드"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="공정위, 마켓웨이의 푸드링크 인수 기업결합 조건부 승인",
            url="https://example.com/reg-1",
            source="example.com",
            published_at=now - timedelta(hours=3),
            raw_snippet="공정거래위원회가 온라인 유통사 마켓웨이의 식자재 플랫폼 푸드링크 인수 건을 조건부 승인했다.",
            origin="naver_news",
            metadata={
                "query": "공정위 기업결합",
                "companies": ["마켓웨이", "푸드링크"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="세진테크 - 주요사항보고서(타법인 주식 및 출자증권 양수결정)",
            url="https://dart.fss.or.kr/dsaf001/main.do?rcpNo=00000000000000",
            source="OpenDART",
            published_at=now - timedelta(hours=4),
            raw_snippet="세진테크가 이차전지 장비 업체 에코모듈 지분 양수 결정을 공시했다.",
            origin="dart",
            metadata={
                "companies": ["세진테크", "에코모듈"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="[단독] 메디파이프, 경영권 매각 검토...국내외 제약사 접촉",
            url="https://example.com/rumor-1",
            source="example.com",
            published_at=now - timedelta(hours=5),
            raw_snippet="투자은행 업계에 따르면 바이오 소재 기업 메디파이프의 경영권 매각 가능성이 거론되는 것으로 알려졌다.",
            origin="naver_news",
            metadata={
                "query": "회사 매각",
                "companies": ["메디파이프"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="브랜드온, 뷰티 브랜드 라포레 경영권 매각 검토",
            url="https://example.com/consumer-1",
            source="example.com",
            published_at=now - timedelta(hours=6),
            raw_snippet="소비재 브랜드 운영사 브랜드온이 뷰티 브랜드 라포레의 전략적 투자자 대상 경영권 매각을 검토하고 있다.",
            origin="naver_news",
            metadata={
                "query": "회사 매각",
                "companies": ["브랜드온", "라포레"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="그린그리드, 태양광 운영사 솔라노바 인수금융 협의",
            url="https://example.com/infra-1",
            source="example.com",
            published_at=now - timedelta(hours=7),
            raw_snippet="에너지 인프라 업체 그린그리드가 솔라노바 인수를 위한 인수금융 협의를 진행 중인 것으로 전해졌다.",
            origin="naver_news",
            metadata={
                "query": "인수금융",
                "companies": ["그린그리드", "솔라노바"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="스토리캔버스, 블루스팩7호와 합병 예비심사 청구",
            url="https://example.com/content-1",
            source="example.com",
            published_at=now - timedelta(hours=8),
            raw_snippet="콘텐츠 제작사 스토리캔버스가 블루스팩7호와의 합병을 통한 상장 절차에 착수했다.",
            origin="naver_news",
            metadata={
                "query": "스팩합병",
                "companies": ["스토리캔버스", "블루스팩7호"],
                "geography": "domestic",
            },
        ),
        NewsItem(
            title="페이모아, 데이터 정산 플랫폼 핀테이블 지분 60% 인수 계약 체결",
            url="https://example.com/fintech-1",
            source="example.com",
            published_at=now - timedelta(hours=9),
            raw_snippet="금융 플랫폼 페이모아가 데이터 정산 플랫폼 핀테이블 지분 60% 인수 계약을 체결했다.",
            origin="naver_news",
            metadata={
                "query": "지분 인수",
                "companies": ["페이모아", "핀테이블"],
                "geography": "domestic",
            },
        ),
    ]

from __future__ import annotations

import html
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from newsclipper.company_extractor import clean_company_candidate, extract_companies
from newsclipper.event_history import history_event_id
from newsclipper.issues import IssueCluster, canonical_company_name, issue_debug
from newsclipper.item_quality import representative_sort_key
from newsclipper.models import Briefing, ClassifiedItem
from newsclipper.preflight import canonical_article_url, coalesce_history_event_clusters


CROSS_BORDER_SECTION = "해외 PE/크로스보더"
MA_TRANSACTION_SECTION = "M&A 거래"
STRATEGIC_INVESTMENT_SECTION = "전략적 투자"
STARTUP_VC_SECTION = "VC/스타트업 투자"
REGULATORY_GOVERNANCE_SECTION = "규제·지배구조"
DART_SECTION = "OpenDART 공시"
DEAL_STAGES = {"진행 중 딜/매각설", "확정 딜/공시", "딜 무산/후속"}
REGULATORY_GOVERNANCE_STAGES = {"공정위/규제", "지배구조/승계"}
SECTION_ORDER = [
    MA_TRANSACTION_SECTION,
    STRATEGIC_INVESTMENT_SECTION,
    STARTUP_VC_SECTION,
    REGULATORY_GOVERNANCE_SECTION,
    "확인 필요",
    DART_SECTION,
]
KST = timezone(timedelta(hours=9))
TELEGRAM_SECTION_LIMITS = {
    MA_TRANSACTION_SECTION: 15,
    STRATEGIC_INVESTMENT_SECTION: 5,
    STARTUP_VC_SECTION: 6,
    REGULATORY_GOVERNANCE_SECTION: 4,
    "확인 필요": 3,
    DART_SECTION: 8,
}
TELEGRAM_SIMILAR_LINK_LIMIT = 3
TELEGRAM_RELATED_COMPANY_LIMIT = 2
TELEGRAM_MAX_LINK_URL_LENGTH = 1800
TELEGRAM_SOURCE_LABELS = {
    "yna.co.kr": "연합뉴스",
    "edaily.co.kr": "이데일리",
    "mt.co.kr": "머니투데이",
    "fnnews.com": "파이낸셜뉴스",
    "asiae.co.kr": "아시아경제",
    "view.asiae.co.kr": "아시아경제",
    "bloter.net": "블로터",
    "dealsite.co.kr": "딜사이트",
    "news.dealsitetv.com": "딜사이트경제TV",
    "investchosun.com": "인베스트조선",
    "imaeil.com": "매일신문",
    "thebell.co.kr": "더벨",
    "aitimes.kr": "AI타임스",
    "tokenpost.kr": "토큰포스트",
    "it.donga.com": "IT동아",
    "pinpointnews.co.kr": "핀포인트뉴스",
    "joongang.co.kr": "중앙일보",
    "dt.co.kr": "디지털타임스",
    "kbiznews.co.kr": "중소기업뉴스",
    "hankyung.com": "한국경제",
    "mk.co.kr": "매일경제",
    "sedaily.com": "서울경제",
    "newsis.com": "뉴시스",
    "news1.kr": "뉴스1",
    "newspim.com": "뉴스핌",
    "nocutnews.co.kr": "노컷뉴스",
    "newstomato.com": "뉴스토마토",
    "viva100.com": "브릿지경제",
    "bizwatch.co.kr": "비즈워치",
    "etnews.com": "전자신문",
    "zdnet.co.kr": "지디넷코리아",
    "chosun.com": "조선일보",
    "donga.com": "동아일보",
    "khan.co.kr": "경향신문",
    "hani.co.kr": "한겨레",
    "biz.sbs.co.kr": "SBS Biz",
    "sbs.co.kr": "SBS",
    "seoulfn.com": "서울파이낸스",
    "kookje.co.kr": "국제신문",
    "dailian.co.kr": "데일리안",
    "venturesquare.net": "벤처스퀘어",
    "dailysecu.com": "데일리시큐",
    "bosa.co.kr": "의학신문",
    "sateconomy.co.kr": "SAT경제",
    "dailybrief.co.kr": "데일리브리프",
    "greened.kr": "녹색경제신문",
    "legaltimes.co.kr": "리걸타임즈",
}
TITLE_TOKEN_RE = re.compile(r"[가-힣A-Za-z0-9&]+")
TOPIC_STOPWORDS = {
    "사설",
    "칼럼",
    "기고",
    "오피니언",
    "단독",
    "속보",
    "인수",
    "매각",
    "합병",
    "공개매수",
    "우선협상대상자",
    "우선협상",
    "대상자",
    "선정",
    "완료",
    "추진",
    "검토",
    "본격화",
    "진행",
    "공동",
    "개발",
    "사업",
    "계약",
    "체결",
    "공시",
    "관련",
    "가능성",
    "대상",
    "이번",
    "기업",
    "중소기업",
    "승계",
    "가업",
    "사례",
    "일본",
    "수익성",
    "지원",
    "성장",
    "활성화",
    "IPO",
    "ipo",
    "상장",
    "공모주",
    "스팩",
    "SPAC",
    "spac",
    "청약",
    "흥행",
    "최대",
    "규모",
    "예상",
    "주식",
    "투자자",
}
GENERIC_COMPANY_TOKENS = {"시장", "투자자", "공모", "상장", "증시", "자금", "영향", "예상", "정부", "업계"}
TELEGRAM_COMPANY_NOISE_TOKENS = GENERIC_COMPANY_TOKENS | {
    "관계자",
    "관련 관계자",
    "금리",
    "경향",
    "당국",
    "전망",
    "대표",
    "회장",
    "기자",
    "보도",
    "기사",
    "뉴스",
    "언론",
    "언론사",
    "경향신문",
    "연합뉴스",
    "소식",
    "관련",
    "인수",
    "매각",
    "투자",
    "기업",
    "회사",
    "대상",
    "후보",
    "업체",
    # 문장에서 회사명처럼 잘려 들어온 역할어·서술어·일반명사
    "병행해",
    "나머지",
    "기존",
    "법령상",
    "선정하고",
    "시행사가",
    "본격적인",
    "선정했다",
    "밝혔다",
    "단순한",
    "투자해",
    "참여했다",
    "투자와",
    "대표로",
    "남은",
    "자산",
    "내에",
    "구주",
    "잇달아",
    "부회장",
    "지주사",
    "대표이사",
    "양수인",
    "양도인",
    "매수인",
    "매도인",
    "사업",
    "사업부",
    "부문",
    "소재",
    "계열",
    "투자사",
    "시행사",
    "펀드",
    "법인",
    "신주",
    "기존주주",
    # 실제 dry-run에서 여러 기사에 반복돼 회사로 잘못 승격된 표현
    "글로벌",
    "1분기",
    "방식만으로도",
    "지난",
    "기술기업들도",
    "공개",
    "발송했다",
    "개방형",
    "롤오버",
    "이후에도",
    "지배주주가",
    "양수도주식수",
    "구성과",
    "매각하면서도",
    "내역",
    "상장폐지와",
    "당시",
}
TELEGRAM_COMPANY_HINT_RE = re.compile(
    r"(?:그룹|홀딩스|산업|전자|건설|금융|캐피탈|인베스트먼트|자산운용|벤처스|테크|로지스|"
    r"바이오|제약|화학|에너지|증권|은행|보험|상사|공사|코퍼레이션|엔터테인먼트|"
    r"모빌리티|솔루션|시스템|네트웍스|미디어|파트너스|캐피털|"
    r"inc\.?|ltd\.?|corp\.?|corporation|capital|holdings|partners)$",
    flags=re.IGNORECASE,
)
GLOBAL_INVESTOR_TERMS = {
    "칼라일",
    "carlyle",
    "kkr",
    "블랙스톤",
    "blackstone",
    "베인캐피탈",
    "bain capital",
    "tpg",
    "브룩필드",
    "brookfield",
    "eqt",
    "어피너티",
    "affinity",
    "워버그핀커스",
    "warburg pincus",
    "아폴로",
    "apollo",
    "아레스",
    "ares",
    "오크트리",
    "oaktree",
    "맥쿼리",
    "macquarie",
    "gic",
    "테마섹",
    "temasek",
    "무바달라",
    "mubadala",
    "adia",
    "qia",
    "cppib",
    "mbk",
    "mbk파트너스",
}
FOREIGN_CONTEXT_TERMS = {
    "외국계",
    "해외",
    "미국",
    "美",
    "일본",
    "日",
    "중국",
    "中",
    "영국",
    "英",
    "유럽",
    "독일",
    "프랑스",
    "캐나다",
    "호주",
    "홍콩",
    "싱가포르",
    "베트남",
    "인도",
    "동남아",
    "중동",
    "아프리카",
    "u.a.e",
    "uae",
    "사우디",
}
KOREAN_COUNTERPARTY_TERMS = {
    "국내",
    "한국",
    "韓",
    "K-",
    "코리아",
    "삼성",
    "현대",
    "sk",
    "lg",
    "롯데",
    "한화",
    "cj",
    "gs",
    "두산",
    "포스코",
    "네이버",
    "카카오",
    "쿠팡",
    "db",
    "kb",
    "신한",
    "하나",
    "우리",
    "nh",
    "메리츠",
    "교보",
    "미래에셋",
}
CROSS_BORDER_TRANSACTION_TERMS = {
    "인수",
    "매각",
    "합병",
    "지분",
    "m&a",
    "인수금융",
    "본입찰",
    "예비입찰",
    "우선협상",
    "실사",
    "인수전",
    "품었다",
    "품어",
    "새 주인",
    "새주인",
}
GLOBAL_FUND_INVESTMENT_TERMS = {
    "투자유치",
    "프리ipo",
    "사모대출",
    "크레딧",
    "대출",
    "자금지원",
    "인수금융",
}
GLOBAL_COMPANY_CROSS_BORDER_TERMS = {
    "스타벅스",
    "starbucks",
}


@dataclass(slots=True)
class TelegramCluster:
    representative: ClassifiedItem
    items: list[ClassifiedItem]


def write_outputs(briefing: Briefing, out_dir: Path) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    outputs = {
        "markdown": out_dir / "briefing.md",
        "html": out_dir / "briefing.html",
        "telegram": out_dir / "telegram.txt",
        "json": out_dir / "briefing.json",
    }
    outputs["markdown"].write_text(render_markdown(briefing), encoding="utf-8")
    outputs["html"].write_text(render_html(briefing), encoding="utf-8")
    outputs["json"].write_text(render_json(briefing), encoding="utf-8")
    outputs["telegram"].write_text(render_telegram(briefing), encoding="utf-8")
    return outputs


def render_markdown(briefing: Briefing) -> str:
    lines: list[str] = []
    lines.append("# 오늘의 M&A 브리핑")
    lines.append("")
    lines.append(f"- 생성시각: {_fmt_dt(briefing.generated_at_kst)} KST")
    lines.append(f"- 전체 후보: {len(briefing.items)}건")
    dart_text = _dart_status_text(briefing)
    if dart_text:
        lines.append(f"- {dart_text}")
    lines.append("- 원문 문장 재배포 없이 자체 요약과 링크 중심으로 작성")
    lines.append("")
    lines.append("## 섹터 분포")
    lines.append("")
    for sector, count in _sector_counts(briefing.items):
        lines.append(f"- {sector}: {count}건")
    lines.append("")
    if briefing.top_items:
        lines.append("## 핵심 이슈")
        lines.append("")
        for item in briefing.top_items:
            lines.extend(_markdown_item(item))
    grouped = _group_by_section(_body_representatives(briefing))
    for section in SECTION_ORDER:
        section_items = grouped.get(section, [])
        if not section_items:
            continue
        lines.append(f"## {section}")
        lines.append("")
        for item in section_items:
            lines.extend(_markdown_item(item))
    return "\n".join(lines).strip() + "\n"


def render_telegram(briefing: Briefing) -> str:
    observed_clusters = _briefing_delivery_clusters(briefing)
    all_clusters = _visible_telegram_clusters(briefing, observed_clusters)
    lines: list[str] = []
    lines.append(_tg(f"M&A 브리핑 · {briefing.generated_at_kst.strftime('%Y.%m.%d %H:%M')} 기준"))
    dart_text = _dart_status_text(briefing)
    if dart_text and not _telegram_dart_status_is_normal(briefing):
        lines.append(_tg(dart_text))
    if briefing.display_event_ids is not None and not all_clusters:
        lines.append("")
        lines.append(f"<b>{_tg('오늘 신규·중요 업데이트 없음')}</b>")
        return _compact_telegram_spacing("\n".join(lines))
    selected_clusters, top_clusters, omitted_by_section = _select_telegram_clusters(
        briefing,
        all_clusters,
    )
    if top_clusters:
        lines.append("")
        lines.append(f"<b>{_tg('[핵심 이슈]')}</b>")
        for idx, cluster in enumerate(top_clusters, 1):
            lines.extend(
                _telegram_cluster_lines(
                    cluster,
                    idx=idx,
                    include_stage=True,
                    history_status=briefing.event_statuses.get(history_event_id(cluster)),
                )
            )
        lines.append("")
    top_cluster_ids = {id(cluster) for cluster in top_clusters}
    section_clusters: dict[str, list[IssueCluster]] = defaultdict(list)
    for cluster in selected_clusters:
        if id(cluster) in top_cluster_ids:
            continue
        section_clusters[_display_section(_cluster_primary_item(cluster))].append(cluster)
    for clusters in section_clusters.values():
        clusters.sort(key=_cluster_sort_key, reverse=True)
    for section in SECTION_ORDER:
        clusters = section_clusters.get(section, [])
        if not clusters:
            continue
        lines.append(f"<b>{_tg(f'[{section}]')}</b>")
        for idx, cluster in enumerate(clusters, 1):
            lines.extend(
                _telegram_cluster_lines(
                    cluster,
                    idx=idx,
                    include_stage=True,
                    history_status=briefing.event_statuses.get(history_event_id(cluster)),
                )
            )
        if omitted_by_section.get(section, 0):
            lines.append(_tg(f"... 외 {omitted_by_section[section]}개 이슈"))
        lines.append("")
    return _compact_telegram_spacing("\n".join(lines))


def render_html(briefing: Briefing) -> str:
    grouped = _group_by_section(_body_representatives(briefing))
    body_sections: list[str] = []
    for section in SECTION_ORDER:
        section_items = grouped.get(section, [])
        if not section_items:
            continue
        cards = "\n".join(_html_card(item) for item in section_items)
        body_sections.append(f"<section><h2>{html.escape(section)}</h2><div class=\"grid\">{cards}</div></section>")

    top_cards = "\n".join(_html_card(item) for item in briefing.top_items)
    source_status_html = f"<div class=\"meta\">{html.escape(_dart_status_text(briefing))}</div>" if _dart_status_text(briefing) else ""
    return f"""<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>오늘의 M&A 브리핑</title>
  <style>
    body {{ margin: 0; font-family: Arial, sans-serif; color: #20242a; background: #f7f8fa; }}
    header {{ padding: 32px 24px 18px; background: #ffffff; border-bottom: 1px solid #e5e7eb; }}
    main {{ max-width: 1120px; margin: 0 auto; padding: 24px; }}
    h1 {{ margin: 0 0 8px; font-size: 28px; letter-spacing: 0; }}
    h2 {{ margin: 28px 0 12px; font-size: 20px; letter-spacing: 0; }}
    .meta {{ color: #667085; font-size: 14px; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 12px; }}
    .card {{ background: #ffffff; border: 1px solid #e5e7eb; border-radius: 8px; padding: 16px; }}
    .company {{ color: #175cd3; font-size: 13px; font-weight: 700; margin-bottom: 6px; }}
    .time {{ color: #667085; font-size: 12px; margin-bottom: 8px; }}
    .title {{ font-weight: 700; margin-bottom: 8px; line-height: 1.4; }}
    .summary {{ font-size: 14px; color: #344054; line-height: 1.55; }}
    .tags {{ display: flex; flex-wrap: wrap; gap: 6px; margin: 12px 0; }}
    .tag {{ font-size: 12px; border: 1px solid #d0d5dd; color: #344054; padding: 3px 7px; border-radius: 999px; background: #f9fafb; }}
    a {{ color: #175cd3; text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
  </style>
</head>
<body>
  <header>
    <h1>오늘의 M&A 브리핑</h1>
    <div class="meta">{html.escape(_fmt_dt(briefing.generated_at_kst))} KST / 전체 후보 {len(briefing.items)}건</div>
    {source_status_html}
  </header>
  <main>
    <section>
      <h2>오늘 꼭 봐야 할 3건</h2>
      <div class="grid">{top_cards}</div>
    </section>
    {''.join(body_sections)}
  </main>
</body>
</html>
"""


def render_json(briefing: Briefing) -> str:
    observed_clusters = _briefing_delivery_clusters(briefing)
    eligible_clusters = _visible_telegram_clusters(briefing, observed_clusters)
    delivery_clusters, top_clusters, _omitted = _select_telegram_clusters(
        briefing,
        eligible_clusters,
    )
    top_event_ids = {history_event_id(cluster) for cluster in top_clusters}
    article_rows = [_item_to_dict(item) for item in briefing.items]
    payload = {
        "schema_version": 2,
        "generated_at": briefing.generated_at.isoformat(),
        "generated_at_kst": briefing.generated_at_kst.isoformat(),
        "count": len(briefing.items),
        "article_count": len(article_rows),
        "event_count": len(observed_clusters),
        "eligible_event_count": len(eligible_clusters),
        "delivery_card_count": len(delivery_clusters),
        "source_statuses": briefing.source_statuses,
        "top_items": [_item_to_dict(item) for item in briefing.top_items],
        # ``items`` remains the backward-compatible article list.  New
        # consumers should use articles/events/delivery_cards explicitly.
        "items": article_rows,
        "articles": article_rows,
        "events": [
            _cluster_to_dict(cluster, briefing=briefing)
            for cluster in observed_clusters
        ],
        "eligible_event_ids": [
            history_event_id(cluster)
            for cluster in eligible_clusters
        ],
        "delivery_cards": [
            _cluster_to_dict(
                cluster,
                briefing=briefing,
                is_top=history_event_id(cluster) in top_event_ids,
            )
            for cluster in delivery_clusters
        ],
        "sector_counts": [{"sector": sector, "count": count} for sector, count in _sector_counts(briefing.items)],
    }
    if briefing.display_event_ids is not None:
        payload["event_history"] = {
            "display_event_ids": briefing.display_event_ids,
            "statuses": briefing.event_statuses,
            "facts": briefing.event_facts,
        }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _markdown_item(item: ClassifiedItem) -> list[str]:
    lines = [f"### {item.item.title}"]
    companies = _companies(item)
    if companies:
        lines.append(f"- 관련 회사: {companies}")
    display_section = _display_section(item)
    if display_section != item.stage:
        lines.append(f"- 표시 섹션: {display_section}")
    lines.extend(
        [
            f"- 수집 기준 기사시각: {_fmt_optional_dt(item.item.published_at)}",
            f"- 요약: {item.summary}",
            f"- 구분: {item.stage}",
            f"- 섹터: {item.sector}",
            f"- 출처: {item.item.source}",
            f"- 링크: {item.item.url}",
            "",
        ]
    )
    return lines


def _html_card(item: ClassifiedItem) -> str:
    display_section = _display_section(item)
    tags = [display_section]
    if item.stage in DEAL_STAGES or item.item.origin == "dart":
        tags.append(_transaction_status_label(item))
    elif display_section != item.stage:
        tags.append(item.stage)
    if _is_cross_border_item(item):
        tags.append("크로스보더")
    tags.append(item.sector)
    tag_html = "".join(f"<span class=\"tag\">{html.escape(tag)}</span>" for tag in tags)
    companies = _companies(item)
    company_html = f"<div class=\"company\">{html.escape(companies)}</div>" if companies else ""
    time_html = f"<div class=\"time\">수집 기준 기사시각: {html.escape(_fmt_optional_dt(item.item.published_at))}</div>"
    return f"""<article class="card">
  {company_html}
  {time_html}
  <div class="title">{html.escape(item.item.title)}</div>
  <div class="summary">{html.escape(item.summary)}</div>
  <div class="tags">{tag_html}</div>
  <a href="{html.escape(item.item.url)}" target="_blank" rel="noreferrer">원문 보기</a>
</article>"""


def _telegram_item_lines(
    item: ClassifiedItem,
    idx: int,
    include_stage: bool,
    history_status: str | None = None,
    related_companies: list[str] | None = None,
) -> list[str]:
    meta_parts = _telegram_stage_parts(item)
    amount = _transaction_amount(item)
    if related_companies is None:
        related_companies = _telegram_related_companies(item)
    has_detail = bool(meta_parts or amount or related_companies)
    if item.sector != "기타" or has_detail:
        meta_parts.append(item.sector)
    if amount:
        meta_parts.append(amount)
    if related_companies:
        meta_parts.append(f"관련 {', '.join(related_companies)}")
    title_tags: list[str] = []
    # The history filter already limits delivery to new and updated events.
    # Repeating "신규" on nearly every card adds noise; only changed events
    # need an explicit badge.
    history_label = {"updated": "업데이트"}.get(history_status or "")
    if history_label:
        title_tags.append(history_label)
    if include_stage:
        stage_label = _telegram_title_tag(item)
        if stage_label:
            title_tags.append(stage_label)
    title_tag = "·".join(title_tags)
    clean_title = _telegram_display_title(item.item.title)
    title = f"[{title_tag}] {clean_title}" if title_tag else clean_title
    source_label = _telegram_primary_link_label(item)
    lines = [_tg(f"{idx}. {title}")]
    if meta_parts:
        lines.append(_tg("- " + " | ".join(meta_parts)))
    lines.extend([f"- {_telegram_link(item.item.url, source_label)}", ""])
    return lines


def _telegram_cluster_lines(
    cluster: IssueCluster,
    idx: int,
    include_stage: bool,
    history_status: str | None = None,
) -> list[str]:
    primary = _cluster_primary_item(cluster)
    lines = _telegram_item_lines(
        primary,
        idx=idx,
        include_stage=include_stage,
        history_status=history_status,
        related_companies=_telegram_cluster_related_companies(cluster),
    )
    if len(cluster.items) <= 1:
        return lines

    extras = [item for item in cluster.items if not _same_cluster_item(item, primary)]
    if not extras:
        return lines
    lines = lines[:-1]
    news_extras = [item for item in extras if item.item.origin != "dart"]
    filing_extras = [item for item in extras if item.item.origin == "dart"]
    news_limit, filing_limit = _telegram_related_link_limits(news_extras, filing_extras)
    if news_extras:
        news_links = [
            _telegram_link(extra.item.url, f"후속: {_telegram_source_name(extra)}")
            for extra in sorted(news_extras, key=_cluster_item_sort_key, reverse=True)[:news_limit]
        ]
        coverage_line = _tg(f"- 유사 보도 {len(news_extras)}건")
        if news_links:
            coverage_line += " | " + " · ".join(news_links)
        lines.append(coverage_line)
    if filing_extras:
        filing_links = [
            _telegram_link(extra.item.url, f"공시: {_telegram_filing_label(extra)}")
            for extra in sorted(filing_extras, key=_cluster_item_sort_key, reverse=True)[:filing_limit]
        ]
        filing_line = _tg(f"- 관련 공시 {len(filing_extras)}건")
        if filing_links:
            filing_line += " | " + " · ".join(filing_links)
        lines.append(filing_line)
    lines.append("")
    return lines


def _telegram_related_link_limits(
    news_extras: list[ClassifiedItem],
    filing_extras: list[ClassifiedItem],
) -> tuple[int, int]:
    if news_extras and filing_extras:
        news_limit = min(2, len(news_extras))
        filing_limit = min(TELEGRAM_SIMILAR_LINK_LIMIT - news_limit, len(filing_extras))
        return news_limit, max(1, filing_limit)
    if news_extras:
        return min(TELEGRAM_SIMILAR_LINK_LIMIT, len(news_extras)), 0
    return 0, min(TELEGRAM_SIMILAR_LINK_LIMIT, len(filing_extras))


def _telegram_filing_label(item: ClassifiedItem) -> str:
    title = re.sub(r"\s+", " ", item.item.title).strip()
    title = re.sub(r"^[^-–—]{1,50}\s*[-–—]\s*", "", title)
    title = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title)
    compact_rules = [
        (r"공개매수신고서", "공개매수 신고"),
        (r"공개매수설명서", "공개매수 설명서"),
        (r"최대주주변경을수반하는주식양수도계약체결", "최대주주 변경 계약"),
        (r"회사합병결정", "합병 결정"),
        (r"주식교환[ㆍ·]?이전결정", "주식교환·이전"),
        (r"타법인주식및출자증권(?:양수|취득)결정", "타법인 주식 취득"),
        (r"타법인주식및출자증권(?:양도|처분)결정", "타법인 주식 처분"),
        (r"합병등종료보고서", "합병 종료보고"),
        (r"증권발행실적보고서", "증권발행 실적"),
    ]
    compact_source = re.sub(r"[\s()ㆍ·_-]+", "", title)
    for pattern, label in compact_rules:
        if re.search(pattern, compact_source):
            return label
    title = re.sub(r"^주요사항보고서\s*", "", title)
    return title if len(title) <= 34 else title[:33].rstrip() + "…"


def _cluster_telegram_items(items: list[ClassifiedItem]) -> list[IssueCluster]:
    # Preflight's trusted history identity is the final same-delivery card
    # boundary.  Keep every supporting article/filing inside that one card.
    return coalesce_history_event_clusters(items)


def _briefing_delivery_clusters(briefing: Briefing) -> list[IssueCluster]:
    if briefing.delivery_clusters is not None:
        return briefing.delivery_clusters
    return _cluster_telegram_items(briefing.items)


def _visible_telegram_clusters(
    briefing: Briefing,
    clusters: list[IssueCluster],
) -> list[IssueCluster]:
    """Return only new/updated events and coalesce identical event IDs.

    The persisted history is deliberately a Telegram presentation filter.  The
    Markdown, HTML, and JSON artifacts continue to retain every collected item
    for audit and troubleshooting.
    """

    if briefing.display_event_ids is None:
        return clusters

    visible_ids = set(briefing.display_event_ids)
    grouped: dict[str, list[ClassifiedItem]] = {}
    order: list[str] = []
    for cluster in clusters:
        event_id = history_event_id(cluster)
        if event_id not in visible_ids:
            continue
        if event_id not in grouped:
            grouped[event_id] = []
            order.append(event_id)
        known = {_item_key(item) for item in grouped[event_id]}
        grouped[event_id].extend(item for item in cluster.items if _item_key(item) not in known)

    result: list[IssueCluster] = []
    for event_id in order:
        members = grouped[event_id]
        representative = max(members, key=_cluster_item_sort_key)
        result.append(IssueCluster(key=event_id, representative=representative, items=members))
    return result


def _top_issue_clusters(top_items: list[ClassifiedItem], all_clusters: list[IssueCluster]) -> list[IssueCluster]:
    result: list[IssueCluster] = []
    seen: set[int] = set()
    for item in top_items:
        cluster = _find_cluster_for_item(item, all_clusters)
        if not cluster:
            continue
        cluster_id = id(cluster)
        if cluster_id in seen:
            continue
        result.append(cluster)
        seen.add(cluster_id)
    return result


def _select_telegram_clusters(
    briefing: Briefing,
    all_clusters: list[IssueCluster],
) -> tuple[list[IssueCluster], list[IssueCluster], dict[str, int]]:
    """Return exactly the clusters that the Telegram renderer will display."""

    top_clusters = _top_issue_clusters(briefing.top_items, all_clusters)
    selected = list(top_clusters)
    selected_ids = {id(cluster) for cluster in top_clusters}
    grouped: dict[str, list[IssueCluster]] = defaultdict(list)
    for cluster in all_clusters:
        if id(cluster) in selected_ids:
            continue
        grouped[_display_section(_cluster_primary_item(cluster))].append(cluster)
    for clusters in grouped.values():
        clusters.sort(key=_cluster_sort_key, reverse=True)

    omitted: dict[str, int] = {}
    for section in SECTION_ORDER:
        section_clusters = grouped.get(section, [])
        section_limit = (
            len(section_clusters)
            if briefing.display_event_ids is not None
            else TELEGRAM_SECTION_LIMITS.get(section, 10)
        )
        selected.extend(section_clusters[:section_limit])
        hidden = len(section_clusters) - section_limit
        if hidden > 0:
            omitted[section] = hidden
    return selected, top_clusters, omitted


def _body_representatives(briefing: Briefing) -> list[ClassifiedItem]:
    all_clusters = _briefing_delivery_clusters(briefing)
    top_clusters = _top_issue_clusters(briefing.top_items, all_clusters)
    excluded_cluster_ids = {id(cluster) for cluster in top_clusters}
    return [
        _cluster_primary_item(cluster)
        for cluster in all_clusters
        if id(cluster) not in excluded_cluster_ids
    ]


def _find_cluster_for_item(item: ClassifiedItem, clusters: list[IssueCluster]) -> IssueCluster | None:
    for cluster in clusters:
        if any(_same_cluster_item(member, item) for member in cluster.items):
            return cluster
    return None


def _same_cluster_item(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    return left is right or _item_key(left) == _item_key(right)


def _cluster_primary_item(cluster: IssueCluster) -> ClassifiedItem:
    news_items = [item for item in cluster.items if item.item.origin != "dart"]
    deal_news_items = [item for item in news_items if item.stage in DEAL_STAGES]
    return max(deal_news_items or news_items or cluster.items, key=_cluster_item_sort_key)


def _cluster_sort_key(cluster: IssueCluster) -> tuple[int, bool, int, int, datetime]:
    primary = _cluster_primary_item(cluster)
    stage_priority = {
        "진행 중 딜/매각설": 3,
        "확정 딜/공시": 2,
        "딜 무산/후속": 1,
    }.get(primary.stage, 0)
    return (stage_priority, *_cluster_item_sort_key(primary))


def _cluster_item_sort_key(item: ClassifiedItem) -> tuple[bool, int, int, datetime]:
    return representative_sort_key(item)


def _dart_status_text(briefing: Briefing) -> str:
    status = briefing.source_statuses.get("dart") if briefing.source_statuses else None
    if not isinstance(status, dict):
        return ""
    state = status.get("status")
    count = status.get("count")
    if state == "ok":
        return f"DART: 조회 성공 / M&A 공시 {count}건"
    if state == "not_configured":
        return "DART: API 키 미설정"
    if state == "failed":
        error = _short_status_error(status.get("error"))
        if error:
            return f"DART: 조회 실패 / {error}"
        return "DART: 조회 실패"
    return ""


def _telegram_dart_status_is_normal(briefing: Briefing) -> bool:
    status = briefing.source_statuses.get("dart") if briefing.source_statuses else None
    return isinstance(status, dict) and status.get("status") == "ok"


def _short_status_error(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text)
    return text[:120]


def _is_same_topic(left: ClassifiedItem, right: ClassifiedItem) -> bool:
    if _display_section(left) != _display_section(right):
        return False

    left_companies = set(_companies(left).split(", ")) - {""} - GENERIC_COMPANY_TOKENS
    right_companies = set(_companies(right).split(", ")) - {""} - GENERIC_COMPANY_TOKENS

    left_tokens = _topic_tokens(left.item.title)
    right_tokens = _topic_tokens(right.item.title)
    overlap = left_tokens.intersection(right_tokens)
    token_similarity = 0.0
    if left_tokens and right_tokens:
        token_similarity = len(overlap) / max(len(left_tokens.union(right_tokens)), 1)
    if left_companies and right_companies and left_companies.intersection(right_companies):
        if len(overlap) >= 1 or _shared_deal_signal(left.item.title, right.item.title):
            return True
        return _bigram_similarity(left.item.title, right.item.title) >= 0.42

    if token_similarity >= 0.50 and len(overlap) >= 2:
        return True

    return len(overlap) >= 1 and _bigram_similarity(left.item.title, right.item.title) >= 0.56


def _topic_tokens(text: str) -> set[str]:
    tokens = set()
    for token in TITLE_TOKEN_RE.findall(text):
        token = token.strip()
        if len(token) < 2 or token in TOPIC_STOPWORDS:
            continue
        tokens.add(token.lower())
    return tokens


def _shared_deal_signal(left: str, right: str) -> bool:
    signal_groups = [
        {"인수", "품었다", "품어", "인수전"},
        {"매각", "팔린다", "판다"},
        {"합병", "스팩합병", "합병상장"},
        {"상장", "IPO", "기업공개", "공모주", "스팩"},
        {"우선협상", "본입찰", "예비입찰", "실사"},
        {"승계", "상속", "지배구조", "경영권"},
    ]
    for group in signal_groups:
        left_has = any(term.lower() in left.lower() for term in group)
        right_has = any(term.lower() in right.lower() for term in group)
        if left_has and right_has:
            return True
    return False


def _bigram_similarity(left: str, right: str) -> float:
    left_text = re.sub(r"[^가-힣A-Za-z0-9]", "", left).lower()
    right_text = re.sub(r"[^가-힣A-Za-z0-9]", "", right).lower()
    if len(left_text) < 6 or len(right_text) < 6:
        return 0.0
    left_bigrams = {left_text[index : index + 2] for index in range(len(left_text) - 1)}
    right_bigrams = {right_text[index : index + 2] for index in range(len(right_text) - 1)}
    return len(left_bigrams.intersection(right_bigrams)) / max(len(left_bigrams.union(right_bigrams)), 1)


def _item_key(item: ClassifiedItem) -> str:
    url = item.item.url.strip().lower()
    if url:
        return url
    return re.sub(r"[^가-힣A-Za-z0-9]", "", item.item.title).lower()


def _telegram_stage_parts(item: ClassifiedItem) -> list[str]:
    parts: list[str] = []
    if _is_cross_border_item(item):
        parts.append("크로스보더")
    return parts


def _telegram_title_tag(item: ClassifiedItem) -> str:
    if item.item.origin == "dart" or item.stage in DEAL_STAGES:
        return _transaction_status_label(item)
    if item.stage == "공정위/규제":
        return _regulatory_status_label(item)
    if item.stage == "지배구조/승계":
        return _governance_status_label(item)
    if item.stage == STRATEGIC_INVESTMENT_SECTION:
        return _strategic_investment_label(item)
    if item.stage in {STARTUP_VC_SECTION, "스타트업/VC"}:
        return _startup_investment_label(item)
    return ""


def display_section(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return DART_SECTION
    if item.stage in DEAL_STAGES:
        return MA_TRANSACTION_SECTION
    if item.stage in REGULATORY_GOVERNANCE_STAGES:
        return REGULATORY_GOVERNANCE_SECTION
    return item.stage


def _regulatory_status_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if any(term in title for term in ["불허", "제동", "기각"]):
        return "기업결합 불허"
    if "조건부" in title and "승인" in title:
        return "조건부 승인"
    if any(term in title for term in ["승인", "통과"]):
        return "기업결합 승인"
    return "기업결합 심사"


def _governance_status_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if any(term in title for term in ["행동주의", "주주행동", "캠페인", "주주제안"]):
        return "주주행동"
    if any(term in title for term in ["승계", "후계", "상속", "2세", "3세", "4세"]):
        return "승계"
    if "경영권" in title and any(term in title for term in ["분쟁", "갈등", "다툼"]):
        return "경영권 분쟁"
    return "지배구조"


def _strategic_investment_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    if any(term in title for term in ["추가 투자", "추가투자", "투자 확대"]):
        return "추가 투자"
    if any(term in title for term in ["1대 주주", "1대주주", "최대주주"]):
        return "주요주주"
    return "소수지분"


def _startup_investment_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    text = f"{item.item.title} {item.item.raw_snippet}".lower()

    # 현재 제목의 상태가 과거 거래를 설명하는 스니펫보다 우선한다.
    # 특히 "프리 A2"를 스니펫의 "시리즈 A"로 덮어쓰거나,
    # 상장예심 통과를 일반 투자유치로 표시하지 않도록 한다.
    if re.search(r"상장\s*(?:예비심사|예심)\s*(?:통과|승인)", title):
        return "상장예심 통과"
    if re.search(r"상장\s*(?:예비심사|예심)\s*(?:신청|청구|접수)", title):
        return "상장예심 신청"
    if re.search(r"(?:프리\s*a\s*2|pre[- ]?a\s*2)", title, flags=re.IGNORECASE):
        return "프리 A2"
    if ("스팩" in title or "spac" in title) and "합병" in title:
        return "스팩합병"

    labels = [
        ("시리즈 E", ["시리즈e", "series e"]),
        ("시리즈 D", ["시리즈d", "series d"]),
        ("시리즈 C", ["시리즈c", "series c"]),
        ("시리즈 B", ["시리즈b", "series b"]),
        ("시리즈 A", ["시리즈a", "series a"]),
        ("프리 A", ["프리a", "프리 a", "pre-a"]),
        ("시드", ["시드", "seed"]),
        ("프리IPO", ["프리ipo", "프리 ipo", "pre-ipo"]),
        ("스팩합병", ["스팩합병", "spac 합병"]),
        ("IPO", ["ipo", "기업공개", "상장예비심사"]),
    ]
    for label, terms in labels:
        if any(term in title for term in terms):
            return label
    if ("스팩" in text or "spac" in text) and "합병" in text:
        return "스팩합병"
    for label, terms in labels:
        if any(term in text for term in terms):
            return label
    return "투자유치"


def _transaction_amount(item: ClassifiedItem) -> str:
    text = f"{item.item.title} {item.item.raw_snippet}"
    patterns = [
        (
            r"(?<![\d,])(?P<jo>\d[\d,]*(?:\.\d+)?)\s*조"
            r"(?:(?:\s*(?P<eok>\d[\d,]*)|\s*(?P<eok_korean>\d+\s*천(?:\s*\d+\s*백)?|\d+\s*백))\s*억)?"
            r"(?:\s*원)?(?=\s*(?:에|을|를|으로|규모|투입|인수|매각|거래|평가|$))"
        ),
        (
            r"(?<![\d,])(?P<dollar_eok>\d[\d,]*)\s*억\s*"
            r"(?P<dollar_man>\d[\d,]*)\s*만\s*달러"
        ),
        r"(?<![\d,])(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>억원|억\s*원|만\s*달러|억\s*달러)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            amount = _format_transaction_amount(match)
            context = text[max(0, match.start() - 24) : min(len(text), match.end() + 24)]
            if re.search(r"기업\s*가치|밸류에이션", context, flags=re.IGNORECASE):
                return f"기업가치 {amount}"
            if item.stage in {STRATEGIC_INVESTMENT_SECTION, STARTUP_VC_SECTION, "스타트업/VC"} and re.search(
                r"투자\s*유치|투자금|투자액|시리즈|series|프리\s*ipo",
                text,
                flags=re.IGNORECASE,
            ):
                return f"투자액 {amount}"
            if re.search(r"거래\s*금액|양수도\s*대금|인수\s*대금|매각\s*대금", context):
                return f"거래액 {amount}"
            return amount
    return ""


def _format_transaction_amount(match: re.Match[str]) -> str:
    groups = match.groupdict()
    if groups.get("dollar_eok"):
        eok = _format_amount_number(groups["dollar_eok"])
        man = _format_amount_number(groups.get("dollar_man") or "")
        return f"{eok}억 {man}만 달러"
    if groups.get("jo"):
        jo = _format_amount_number(groups["jo"])
        eok = groups.get("eok")
        if not eok and groups.get("eok_korean"):
            eok = str(_korean_large_number_fragment(groups["eok_korean"]))
        if eok:
            return f"{jo}조 {_format_amount_number(eok)}억 원"
        return f"{jo}조 원"
    number = _format_amount_number(groups.get("number") or "")
    unit = re.sub(r"\s+", "", groups.get("unit") or "")
    normalized_unit = {
        "억원": "억 원",
        "만달러": "만 달러",
        "억달러": "억 달러",
    }.get(unit, unit)
    return f"{number}{normalized_unit}"


def _format_amount_number(value: str) -> str:
    normalized = str(value or "").replace(",", "").strip()
    if not normalized:
        return ""
    if "." in normalized:
        integer, decimal = normalized.split(".", 1)
        return f"{int(integer):,}.{decimal.rstrip('0') or '0'}"
    return f"{int(normalized):,}"


def _korean_large_number_fragment(value: str) -> int:
    normalized = re.sub(r"\s+", "", str(value or ""))
    match = re.fullmatch(r"(?:(\d+)천)?(?:(\d+)백)?", normalized)
    if not match or not any(match.groups()):
        return 0
    return int(match.group(1) or 0) * 1000 + int(match.group(2) or 0) * 100


def _telegram_related_companies(item: ClassifiedItem) -> list[str]:
    cluster = IssueCluster(key="single", representative=item, items=[item])
    return _telegram_cluster_related_companies(cluster)


def _telegram_cluster_related_companies(cluster: IssueCluster) -> list[str]:
    primary = _cluster_primary_item(cluster)
    normalized_primary_title = re.sub(r"[^가-힣a-z0-9]", "", primary.item.title.lower())
    title_aliases = {
        alias
        for token in TITLE_TOKEN_RE.findall(primary.item.title)
        if (alias := _company_alias_key(token))
    }

    families: dict[str, list[str]] = defaultdict(list)
    supporting_items: dict[str, set[int]] = defaultdict(set)
    structured_aliases: set[str] = set()
    seller_aliases: set[str] = set()
    verified_shape_aliases: set[str] = set()
    title_role_aliases: set[str] = set()
    first_seen: dict[str, int] = {}
    position = 0
    for item_index, classified in enumerate(cluster.items):
        structured_parties = classified.item.metadata.get("transaction_parties")
        if not isinstance(structured_parties, list):
            structured_parties = []
        structured_keys = {
            alias
            for candidate in structured_parties
            if (alias := _company_alias_key(str(candidate)))
        }
        party_roles = classified.item.metadata.get("transaction_party_roles")
        if isinstance(party_roles, dict):
            raw_sellers = party_roles.get("seller") or []
            if isinstance(raw_sellers, str):
                raw_sellers = [raw_sellers]
            if isinstance(raw_sellers, list):
                seller_aliases.update(
                    alias
                    for candidate in raw_sellers
                    if (alias := _company_alias_key(str(candidate)))
                )
        candidates = list(extract_companies(classified.item))
        candidates.extend(str(candidate) for candidate in structured_parties)
        for candidate in candidates:
            company = clean_company_candidate(candidate)
            if not company or not _looks_like_company_name(company):
                continue
            alias = _company_alias_key(company)
            normalized_company = re.sub(r"[^가-힣a-z0-9]", "", company.lower())
            if (
                not alias
                or normalized_company in normalized_primary_title
                or alias in title_aliases
                or _is_joined_party_label(company, cluster)
                or (
                    alias in seller_aliases
                    and _looks_like_unlabeled_korean_person(company)
                )
            ):
                continue
            first_seen.setdefault(alias, position)
            position += 1
            families[alias].append(company)
            supporting_items[alias].add(item_index)
            if alias in structured_keys:
                structured_aliases.add(alias)
            if _telegram_company_has_verified_shape(company):
                verified_shape_aliases.add(alias)
            if _has_company_title_role_evidence(classified.item.title, company):
                title_role_aliases.add(alias)

    ranked: list[tuple[int, int, str]] = []
    for alias, values in families.items():
        # 단일 기사에서 한 번 잡힌 일반 한글 토큰은 회사라는 근거가
        # 부족하다. 구조화 당사자, 회사형 이름/검증 별칭, 복수 기사
        # 교차 확인 중 하나가 있을 때만 독자에게 표시한다.
        if not (
            alias in structured_aliases
            or alias in verified_shape_aliases
            or (
                len(supporting_items[alias]) >= 2
                and alias in title_role_aliases
            )
        ):
            continue
        unique_values = list(dict.fromkeys(values))
        representative = max(unique_values, key=_related_company_name_score)
        ranked.append((-len(supporting_items[alias]), first_seen[alias], representative))
    ranked.sort()
    return [representative for _, _, representative in ranked[:TELEGRAM_RELATED_COMPANY_LIMIT]]


def _related_company_name_score(value: str) -> tuple[bool, int]:
    return bool(TELEGRAM_COMPANY_HINT_RE.search(value)), len(value)


def _has_company_title_role_evidence(title: str, company: str) -> bool:
    normalized_title = re.sub(r"\s+", " ", title)
    escaped_company = re.escape(company)
    transaction = (
        r"(?:인수|매각|합병|투자|지분|공개매수|우선협상|본입찰|"
        r"예비입찰|주식양수도|자금조달|투자유치)"
    )
    return bool(
        re.search(
            rf"(?:{escaped_company}.{{0,20}}{transaction}|"
            rf"{transaction}.{{0,20}}{escaped_company})",
            normalized_title,
            flags=re.IGNORECASE,
        )
    )


def _company_alias_key(value: str) -> str:
    raw = str(value).strip()
    normalized = canonical_company_name(raw) or re.sub(r"[^가-힣a-z0-9&]", "", raw.lower())
    normalized = normalized.replace("상호저축은행", "저축은행")
    special_aliases = {
        "맥쿼리": "맥쿼리",
        "맥쿼리운용": "맥쿼리",
        "맥쿼리자산운용": "맥쿼리",
        "맥쿼리pe": "맥쿼리",
        "맥쿼리pef": "맥쿼리",
        "얼라인": "얼라인",
        "얼라인파트너스": "얼라인",
        "mbk": "mbk",
        "mbkpe": "mbk",
        "mbkpef": "mbk",
        "mbk파트너스": "mbk",
        "현대운용": "현대운용",
        "현대자산운용": "현대운용",
    }
    if normalized in special_aliases:
        return special_aliases[normalized]
    if re.search(r"(?:\s|[가-힣])PEF?$", raw):
        normalized = re.sub(r"pef?$", "", normalized)
    return normalized


def _looks_like_company_name(value: str) -> bool:
    name = clean_company_candidate(value)
    if not name:
        return False
    lowered = name.lower()
    if len(name) < 2 or len(name) > 50:
        return False
    if lowered in {token.lower() for token in TELEGRAM_COMPANY_NOISE_TOKENS}:
        return False
    if any(token in lowered.split() for token in {"관계자", "금리", "경향", "전망", "기자", "기사", "보도"}):
        return False
    if re.search(
        r"(?:선정하고|선정했다|밝혔다|참여했다|병행해|투자해|대표로|법령상|"
        r"본격적인|단순한|잇달아)$",
        name,
    ):
        return False
    if re.search(
        r"^[가-힣]+(?:했다|됐다|있다|없다|전했다|설명했다|강조했다)[.!?]",
        name,
    ):
        return False
    if re.fullmatch(r"[\d\s.,%+\-]+", name):
        return False
    if re.fullmatch(r"\d+(?:분기|년|월|일|명|건|개|곳|%)", name):
        return False
    if re.search(
        r"(?:만으로도|하면서도|이후에도|부터|까지|으로도|로도|와도|과도|들이|들도|했다|한다)$",
        name,
    ):
        return False
    if len(name) >= 4 and re.search(r"(?:은|는|이|가|을|를|와|과|에|로)$", name):
        return False
    if TELEGRAM_COMPANY_HINT_RE.search(name):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9&.\-]{1,19}(?:\s+[A-Z][A-Z0-9&.\-]{1,19}){0,2}", name):
        return True
    return bool(re.fullmatch(r"[가-힣A-Za-z0-9][가-힣A-Za-z0-9&+._\-]{1,39}", name))


def _telegram_company_has_verified_shape(value: str) -> bool:
    name = clean_company_candidate(value)
    if not name:
        return False
    if TELEGRAM_COMPANY_HINT_RE.search(name):
        return True
    if re.fullmatch(r"[A-Z][A-Z0-9&.\-]{1,19}(?:\s+[A-Z][A-Z0-9&.\-]{1,19}){0,2}", name):
        return True
    return _company_alias_key(name) in {"맥쿼리", "얼라인", "mbk", "현대운용"}


def _is_joined_party_label(value: str, cluster: IssueCluster) -> bool:
    parts = [
        re.sub(r"[^가-힣a-z0-9]", "", part.lower())
        for part in re.split(r"[-–—/]", value)
        if part.strip()
    ]
    if len(parts) < 2 or any(len(part) < 2 for part in parts):
        return False
    cluster_text = " ".join(item.item.title for item in cluster.items).lower()
    normalized_cluster_text = re.sub(r"[^가-힣a-z0-9]", "", cluster_text)
    return all(part in normalized_cluster_text for part in parts)


def _looks_like_unlabeled_korean_person(value: str) -> bool:
    name = clean_company_candidate(value)
    return bool(
        re.fullmatch(r"[가-힣]{2,4}", name)
        and not _telegram_company_has_verified_shape(name)
    )


def _telegram_primary_link_label(item: ClassifiedItem) -> str:
    if item.item.origin == "dart":
        return "DART 공시"
    return f"출처 {_telegram_source_name(item)} 원문"


def _telegram_source_name(item: ClassifiedItem) -> str:
    source = re.sub(r"\s+", " ", str(item.item.source or "")).strip()
    if item.item.origin == "dart" or source.lower() in {"dart", "opendart"}:
        return "DART"
    if source.startswith(("http://", "https://")):
        source = urlsplit(source).hostname or ""
    if not source:
        source = urlsplit(item.item.url).hostname or "원문"
    hostname = source.lower().split(":", 1)[0].removeprefix("www.")
    for domain, label in TELEGRAM_SOURCE_LABELS.items():
        if hostname == domain or hostname.endswith("." + domain):
            return label
    return source[:80]


def _telegram_display_title(value: str) -> str:
    title = re.sub(r"\s+", " ", str(value or "")).strip()
    # Publisher/editorial badges duplicate our own status label.  Preserve
    # topical brackets such as "[우버 배민 인수]" and roundup labels.
    return re.sub(r"^(?:\[(?:단독|속보|invest|더벨)\]\s*)+", "", title, flags=re.IGNORECASE)


def _compact_telegram_spacing(value: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", value.strip()) + "\n"


def _telegram_link(url: str, label: str) -> str:
    safe_url = _safe_telegram_url(url)
    safe_label = _tg(label)
    if not safe_url:
        return safe_label
    return f'<a href="{html.escape(safe_url, quote=True)}">{safe_label}</a>'


def _safe_telegram_url(url: str) -> str:
    candidate = str(url or "").strip()
    if not candidate or len(candidate) > TELEGRAM_MAX_LINK_URL_LENGTH:
        return ""
    if any(character.isspace() or ord(character) < 32 for character in candidate):
        return ""
    parsed = urlsplit(candidate)
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return candidate


def _transaction_status_label(item: ClassifiedItem) -> str:
    title = item.item.title.lower()
    text = f"{item.item.title} {item.item.raw_snippet}".lower()
    if any(term in title for term in ("정정신고서제출요구", "정정명령부과")):
        return "보완 요구"
    if item.item.origin == "dart" and any(
        term in title for term in ("[기재정정]", "[첨부정정]", "[정정]")
    ):
        return "정정 공시"
    if "거래 소송 판결" in item.tags:
        return "소송 판결"
    if (
        re.search(
            r"(?:합병|인수|매각|거래|공개매수).{0,12}(?:무효소송|취소소송|가처분|소송)",
            title,
        )
        and any(
            term in title
            for term in ("기각", "인용", "각하", "판결", "선고", "승소", "패소")
        )
    ):
        return "소송 판결"
    if any(
        term in title
        for term in (
            "금시초문",
            "사실무근",
            "검토한 바 없다",
            "논의한 바 없다",
            "인수설 부인",
            "매각설 부인",
            "합병설 부인",
        )
    ):
        if "인수" in title:
            return "인수설 부인"
        if "매각" in title:
            return "매각설 부인"
        if "합병" in title:
            return "합병설 부인"
        return "거래설 부인"
    if "매각" in title and any(
        term in title for term in ("저울질", "매각 검토", "매각을 검토")
    ):
        return "매각 검토"
    if "매각설" in title and not any(
        term in title for term in ("추진", "본입찰", "예비입찰", "우선협상")
    ):
        return "매각설"
    if "인수" in title and "밑그림" in title:
        return "인수 검토"
    if "법원" in title and any(term in title for term in ["급제동", "절차 중단", "일시 중단"]):
        return "법원 일시중단"
    if re.search(
        r"지분(?:을|\s)*(?:약\s*)?\d+(?:\.\d+)?%?(?:를|을)?\s*인수",
        text,
    ):
        return "지분 인수"
    if "매각" in title and "수순" in title:
        return "매각 추진"
    status_terms = [
        ("무산·철회", ["무산", "불발", "철회", "취소", "결렬", "중단", "몰취"]),
        ("거래 종결", ["인수 완료", "거래 종결", "잔금 완납", "대금 완납", "클로징"]),
        ("계약 체결", ["본계약", "spa 체결", "인수 계약", "주식양수도계약"]),
        ("공개매수", ["공개매수"]),
        ("우선협상", ["우선협상대상자", "우협"]),
        ("본입찰", ["본입찰"]),
        ("예비입찰", ["예비입찰"]),
        ("실사", ["실사 착수", "실사 돌입", "본실사"]),
        ("매각 MOU", ["매각 mou", "매각 양해각서"]),
        ("회생매각", ["공개 m&a", "공개매각", "스토킹호스"]),
        ("매각 추진", ["매각 추진"]),
        ("인수 추진", ["인수 추진", "인수 검토", "인수전"]),
        ("합병 결정", ["합병 결정", "회사합병결정", "흡수합병"]),
        ("경영권 양수도", ["최대주주변경을수반", "경영권 양수도"]),
        ("지분 인수", ["지분 전량 인수", "타법인주식및출자증권양수", "타법인 주식 및 출자증권 양수", "타법인주식및출자증권취득", "타법인 주식 및 출자증권 취득"]),
        ("지분 매각", ["지분 전량 매각", "타법인주식및출자증권양도", "타법인 주식 및 출자증권 양도", "타법인주식및출자증권처분", "타법인 주식 및 출자증권 처분"]),
    ]
    for label, terms in status_terms:
        if any(term in title for term in terms):
            return label
    for label, terms in status_terms:
        if any(term in text for term in terms):
            return label
    if item.stage == "딜 무산/후속":
        return "무산·철회"
    if item.stage == "진행 중 딜/매각설":
        return "진행 중"
    return "확정"


def _display_section(item: ClassifiedItem) -> str:
    return display_section(item)


def _is_cross_border_item(item: ClassifiedItem) -> bool:
    if item.stage in REGULATORY_GOVERNANCE_STAGES | {STARTUP_VC_SECTION, "스타트업/VC"}:
        return False
    title = item.item.title
    text = f"{title} {item.item.raw_snippet} {_companies(item)}"
    title_has_transaction = _has_cross_border_transaction(title)
    title_has_fund_investment = _contains_any(title, GLOBAL_FUND_INVESTMENT_TERMS)
    if not (title_has_transaction or title_has_fund_investment):
        return False
    if _contains_any(text, GLOBAL_INVESTOR_TERMS):
        return True
    if _contains_any(text, {"외국계", "해외 사모펀드", "해외 pe", "글로벌 운용사", "글로벌 사모펀드"}):
        return True
    if title_has_transaction and _contains_any(text, GLOBAL_COMPANY_CROSS_BORDER_TERMS) and _contains_any(text, FOREIGN_CONTEXT_TERMS):
        return True
    return title_has_transaction and _contains_any(text, FOREIGN_CONTEXT_TERMS) and _contains_any(text, KOREAN_COUNTERPARTY_TERMS)


def _contains_any(text: str, terms: set[str]) -> bool:
    lowered = text.lower()
    return any(term.lower() in lowered for term in terms)


def _has_cross_border_transaction(text: str) -> bool:
    if re.search(r"인수(?!단|위|위원)", text):
        return True
    return _contains_any(text, CROSS_BORDER_TRANSACTION_TERMS - {"인수"})


def _item_to_dict(item: ClassifiedItem) -> dict[str, object]:
    issue = issue_debug(item)
    return {
        "article_id": _article_id(item),
        "title": item.item.title,
        "summary": item.summary,
        "url": item.item.url,
        "source": item.item.source,
        "published_at": item.item.published_at.isoformat() if item.item.published_at else None,
        "published_at_kst": item.item.published_at.astimezone(KST).isoformat() if item.item.published_at else None,
        "origin": item.item.origin,
        "companies": _companies(item).split(", ") if _companies(item) else [],
        "display_section": _display_section(item),
        "stage": item.stage,
        "sector": item.sector,
        "confidence": item.confidence,
        "score": item.score,
        "needs_review": item.needs_review,
        "tags": item.tags,
        "issue_key": issue["key"],
        "issue_action": issue["action"],
        "issue_aliases": issue["aliases"],
        "canonical_entities": issue["canonical_entities"],
    }


def _cluster_to_dict(
    cluster: IssueCluster,
    *,
    briefing: Briefing,
    is_top: bool = False,
) -> dict[str, object]:
    primary = _cluster_primary_item(cluster)
    event_id = history_event_id(cluster)
    primary_issue = issue_debug(primary)
    return {
        "event_id": event_id,
        "representative_article_id": _article_id(primary),
        "article_ids": [_article_id(item) for item in cluster.items],
        "article_count": len(cluster.items),
        "title": _telegram_display_title(primary.item.title),
        "summary": primary.summary,
        "display_section": _display_section(primary),
        "stage": primary.stage,
        "sector": primary.sector,
        "issue_action": primary_issue["action"],
        "transaction_parties": _cluster_transaction_parties(cluster),
        "related_companies": _telegram_cluster_related_companies(cluster),
        "status": briefing.event_statuses.get(event_id, "observed"),
        "material_facts": briefing.event_facts.get(event_id, []),
        "is_top": is_top,
        "source_links": [
            {
                "article_id": _article_id(item),
                "title": item.item.title,
                "url": item.item.url,
                "source": item.item.source,
                "origin": item.item.origin,
            }
            for item in cluster.items
        ],
    }


def _article_id(item: ClassifiedItem) -> str:
    anchor = canonical_article_url(item.item.url)
    if not anchor:
        anchor = re.sub(r"\s+", " ", item.item.title).strip().lower()
    digest = hashlib.sha256(anchor.encode("utf-8")).hexdigest()[:24]
    return f"article:{digest}"


def _cluster_transaction_parties(cluster: IssueCluster) -> list[str]:
    parties: list[str] = []
    seen: set[str] = set()
    primary = _cluster_primary_item(cluster)
    primary_title = re.sub(r"[^가-힣a-z0-9]", "", primary.item.title.lower())
    title_support: Counter[str] = Counter()
    structured_aliases: set[str] = set()
    for item in cluster.items:
        title = re.sub(r"[^가-힣a-z0-9]", "", item.item.title.lower())
        for raw_value in issue_debug(item).get("canonical_entities", []):
            value = str(raw_value).strip()
            normalized = re.sub(r"[^가-힣a-z0-9]", "", value.lower())
            if normalized and normalized in title:
                title_support[_company_alias_key(value)] += 1
        raw_parties = item.item.metadata.get("transaction_parties") or []
        if isinstance(raw_parties, str):
            raw_parties = [raw_parties]
        if isinstance(raw_parties, list):
            structured_aliases.update(
                alias
                for raw_value in raw_parties
                if (alias := _company_alias_key(str(raw_value)))
            )

    for item in cluster.items:
        for raw_value in issue_debug(item).get("canonical_entities", []):
            value = str(raw_value).strip()
            alias = _company_alias_key(value)
            normalized = re.sub(r"[^가-힣a-z0-9]", "", value.lower())
            if (
                not value
                or not alias
                or alias in seen
                or not _looks_like_company_name(value)
                or (
                    alias not in structured_aliases
                    and normalized not in primary_title
                    and title_support[alias] < 2
                )
            ):
                continue
            seen.add(alias)
            parties.append(value)
    return parties


def _companies(item: ClassifiedItem) -> str:
    return ", ".join(extract_companies(item.item))


def _group_by_section(items: list[ClassifiedItem]) -> dict[str, list[ClassifiedItem]]:
    grouped: dict[str, list[ClassifiedItem]] = defaultdict(list)
    for item in items:
        grouped[_display_section(item)].append(item)
    for stage_items in grouped.values():
        stage_items.sort(key=lambda value: value.score, reverse=True)
    return grouped


def _tg(text: str) -> str:
    return html.escape(str(text), quote=False)


def _sector_counts(items: list[ClassifiedItem]) -> list[tuple[str, int]]:
    counter = Counter(item.sector for item in items)
    return counter.most_common()


def _fmt_dt(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M")


def _fmt_optional_dt(value: datetime | None) -> str:
    if value is None:
        return "확인 불가"
    return f"{value.astimezone(KST).strftime('%Y-%m-%d %H:%M')} KST"

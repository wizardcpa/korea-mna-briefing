"""Reconcile fields from a single official filing before extracting an event identity."""
import re
from decimal import Decimal

from newsclipper.models import NewsItem


# Table labels that the form parser has read as party names (12/09 SK시그넷
# target "금액", 카카오 sellers "매출 등" and "채권 잔액").
_FORM_LABEL = re.compile(
    r"(?:(?:취득|처분|양수|양도|거래|합병|교환)?(?:금액|가액|대금)(?:\(원\))?|매출\s*등|매출액|채권\s*잔액|채무\s*잔액"
    r"|자산\s*총액|자본금|지분율|비율|업종|합계|소계|계|해당\s*사항\s*없음|없음|미정|-)"
)


def is_form_label(name: str) -> bool:
    return bool(_FORM_LABEL.fullmatch(str(name or "").strip()))


def _legal_base(name: str) -> str:
    return re.sub(r"주식회사|㈜|\(주\)|\s", "", name)


def filed_merger(filing: NewsItem) -> tuple[str, str, str] | None:
    issuer, _, report = filing.title.partition(" - ")
    meta = filing.metadata
    fields = meta.get("transaction_material_fields") or {}
    if (filing.origin != "dart" or "회사합병결정" not in report or meta.get("transaction_type") != "merger"
            or "정정" in report or "철회" in report or not isinstance(fields, dict)):
        return None
    match = re.fullmatch(r"\s*([^:=]+?)\s*:\s*([^:=]+?)\s*=\s*(\d+(?:\.\d+)?)\s*:\s*"
                         r"(\d+(?:\.\d+)?)\s*(?:\(무증자\s*합병\))?\s*", str(fields.get("merger_ratio", "")))
    if not match or _legal_base(match[1]) != _legal_base(issuer) or Decimal(match[3]) <= 0:
        return None
    target = re.sub(r"^(?:주식회사\s*|㈜|\(주\))\s*|\s*(?:주식회사|㈜|\(주\))$", "", match[2]).strip()
    if not re.fullmatch(r"[가-힣A-Za-z0-9&· -]{2,55}", target) or _legal_base(target) == _legal_base(issuer):
        return None
    roles = meta.get("transaction_party_roles") or {}
    if not isinstance(roles, dict):
        return None
    names = [name for role in ("merger_party", "dissolving_company")
             for name in (roles.get(role) or []) if isinstance(name, str)]
    # The ratio alone does not establish which company survives. The form's
    # named counterparty or dissolving role must identify the same legal entity.
    if not names or any(_legal_base(re.sub(r"\s*\([A-Za-z][A-Za-z0-9 ,.\-&]*\)\s*$", "", name.strip()))
                        != _legal_base(target) for name in names):
        return None
    return issuer, target, f"{match[3]}:{match[4]}"


def normalize_filing_parties(filing: NewsItem) -> None:
    if filing.origin != "dart":
        return
    meta = filing.metadata
    roles = meta.get("transaction_party_roles")
    fields = meta.get("transaction_material_fields")
    if not isinstance(roles, dict) or not isinstance(fields, dict):
        return
    fix = {}
    if merger := filed_merger(filing):
        target = merger[1]
        # In some tables a column heading precedes the actual surviving party.
        survivors = roles.get("surviving_company") or []
        if merger[0] in survivors:
            fix.update({value: "" for value in survivors if is_form_label(value) and value not in merger[:2]})
        for name in [*roles.get("dissolving_company", []), *roles.get("merger_party", [])]:
            if name != target:
                fix[name] = target
        fields["target"] = target
    # Ignore an old extraction of table headings as an optional seller only
    # when the issuer and the actual target have independent named fields.
    target = fields.get("target")
    bound_targets = [*roles.get("target", []), *roles.get("dissolving_company", [])]
    if meta.get("transaction_type") in {"merger", "acquisition"} and target and target in bound_targets:
        for value in roles.get("seller", []):
            label = re.sub(r"[^가-힣a-z]", "", str(value).lower())
            if re.fullmatch(r"기타(?:수익|비용)거래|(?:양수|취득)금액원[a-z]?", label):
                fix[value] = ""
    if not fix:
        return

    def cleaned(values):
        return list(dict.fromkeys(v for old in values if (v := fix.get(old, old))))

    for key, values in list(roles.items()):
        if isinstance(values, list):
            roles[key] = cleaned(values)
            if not roles[key]:
                del roles[key]
    for record, keys in ((meta, ("transaction_parties", "companies")), (fields, ("parties",))):
        for key in keys:
            if isinstance(record.get(key), list):
                record[key] = cleaned(record[key])

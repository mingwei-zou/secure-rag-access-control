"""Small, deterministic retrieval engines for an already authorized set of rows.

The caller owns authorization. No statistics from a prior request are reused.
"""
import math
import re
from collections import Counter

# Synthetic rows extend the four in fixtures.sql. Only the web demo and benchmark
# insert these rows, so the original, smaller CLI experiment remains reproducible.
EXTRA_DOCUMENTS = [
    ("GEN-03", "Remote access guide",
     "Use the company VPN for remote connections.", "staff"),
    ("GEN-04", "Lost badge replacement",
     "Report a missing badge to reception.", "staff"),
    ("GEN-05", "Travel expenses",
     "Submit trip receipts to finance within ten days.", "staff"),
    ("GEN-06", "Equipment returns",
     "Return laptops to the help desk before departure.", "staff"),
    ("GEN-07", "Visitor registration",
     "Register guests with reception before arrival.", "staff"),
    ("GEN-08", "Payroll calendar",
     "Salary deposits arrive on the last business day of each month.", "staff"),
    ("SEC-08", "Audit log retention",
     "The security team retains access logs for 90 days.", "responder"),
    ("SEC-09", "Badge incident queue",
     "Security reviews missing badge reports at the start of every shift.", "responder"),
    ("SEC-10", "Evidence storage",
     "Keep incident artifacts in the restricted archive for one year.", "responder"),
    ("LAW-04", "Vendor contract review",
     "Counsel must approve supplier agreements before signature.", "counsel"),
    ("LAW-05", "Legal hold",
     "Preserve case records until counsel releases the hold.", "counsel"),
    ("LAW-06", "Privacy request deadline",
     "Privacy requests enter the legal queue within two business days.", "counsel"),
]

# Public English vocabulary, fixed independently of the current user's grants.
# Both methods omit the same function words. Only the vector method maps aliases.
_STOP = frozenset("""
    a an and are as at be before by can do does for from have how i in is it me
    must my of on or our should show the this to we what when where which who
    why will with you your please tell about
""".split())
_ALIASES = {
    "offsite": "remote", "connectivity": "connections", "connection": "connections",
    "downtime": "outage", "interruption": "outage", "restored": "online",
    "enrolment": "enrollment", "signup": "enrollment", "close": "closes",
    "badges": "badge", "pass": "badge", "missing": "lost", "replace": "replacement",
    "visitor": "guests", "visitors": "guests", "guest": "guests", "register": "registration",
    "reimbursement": "expenses", "expense": "expenses", "receipt": "receipts",
    "laptop": "laptops", "notebook": "laptops", "returns": "return",
    "paycheck": "salary", "payday": "payroll", "wages": "salary",
    "logs": "log", "records": "record", "retain": "retention", "retains": "retention",
    "archive": "storage", "archiving": "storage", "proof": "evidence",
    "agreements": "contract", "agreement": "contract", "contracts": "contract",
    "supplier": "vendor", "vendors": "vendor", "lawyer": "counsel",
    "notice": "notification", "requests": "request", "reports": "report",
}
_MIN_COSINE = 0.15


def _terms(text, normalize):
    terms = set(re.findall(r"[a-z0-9]+", text.lower())) - _STOP
    return {_ALIASES.get(term, term) for term in terms} if normalize else terms


def _cosine_scores(documents, query):
    """Sparse, binary TF-IDF with a 2x weight for terms found in the title."""
    frequencies = Counter(term for title, body in documents for term in title | body)
    n = len(documents)
    idf = {term: 1 + math.log((1 + n) / (1 + count)) for term, count in frequencies.items()}
    # Ignore unknown query terms as in a vectorizer fitted only on these rows.
    q = {term: idf[term] for term in sorted(query) if term in idf}
    q_norm = math.hypot(*q.values())
    for title, body in documents:
        vector = {t: idf[t] * (2 if t in title else 1) for t in sorted(title | body)}
        norm = math.hypot(*vector.values()) * q_norm
        dot = math.fsum(value * q.get(t, 0) for t, value in vector.items())
        yield dot / norm if norm else 0.0


def rank(candidates, query, k=2, mode="vector"):
    """Return up to k original rows. Lower document IDs break equal-score ties."""
    if type(k) is not int or not 1 <= k <= 20:
        raise ValueError("k must be an integer from 1 to 20")
    if mode not in ("keyword", "vector"):
        raise ValueError("mode must be keyword or vector")
    return _rank(candidates, query, k, normalize=mode == "vector", cosine=mode == "vector")


def normalized_keyword_control(candidates, query, k):
    """Offline ablation. Keep the alias map and remove cosine weighting."""
    return _rank(candidates, query, k, normalize=True, cosine=False)


def _rank(candidates, query, k, *, normalize, cosine):
    rows = list(candidates)
    terms = _terms(query, normalize)
    if not terms or not rows:
        return []
    documents = [(_terms(r["title"], normalize), _terms(r["body"], normalize)) for r in rows]
    if cosine:
        scores = _cosine_scores(documents, terms)
        minimum = _MIN_COSINE
    else:
        scores = (len(terms & (title | body)) for title, body in documents)
        minimum = 1
    scored = [(score, row) for score, row in zip(scores, rows) if score >= minimum]
    scored.sort(key=lambda item: (-item[0], item[1]["doc_id"]))
    return [row for _, row in scored[:k]]

import pytest

from infocabulator.domain.identity import ItemKind
from infocabulator.domain.models import ItemStatus
from infocabulator.domain.query import Scope, SortField, SortSpec, parse_query


def test_full_syntax():
    q = parse_query(
        "rust  #Learn/Rust is:queued is:watching is:open kind:video site:www.YouTube.com p:2 "
        "sort:length async"
    )
    assert q.terms == ("rust", "async")
    assert q.tags == ("learn/rust",)
    assert q.statuses == (ItemStatus.QUEUED, ItemStatus.WATCHING)
    assert q.scope is Scope.ACTIVE
    assert q.kinds == (ItemKind.VIDEO,)
    assert q.sites == ("youtube.com",)
    assert q.min_priority == 2
    assert q.effective_sort == SortSpec(SortField.LENGTH, False)


def test_unknown_operators_are_plain_terms():
    q = parse_query("is:banana c++ http://x # sort:nope site:nodot")
    assert q.terms == ("is:banana", "c++", "http://x", "#", "sort:nope", "site:nodot")


def test_default_sort_depends_on_terms():
    assert parse_query("x").effective_sort.field is SortField.RELEVANCE
    assert parse_query("#a").effective_sort == SortSpec(SortField.SEEN, True)
    assert parse_query("#a sort:relevance").effective_sort.field is SortField.SEEN


@pytest.mark.parametrize(
    ("token", "field", "descending", "canonical"),
    [
        ("added", SortField.ADDED, True, "added"),
        ("-added", SortField.ADDED, True, "added"),
        ("+added", SortField.ADDED, False, "+added"),
        ("oldest", SortField.ADDED, False, "+added"),
        ("recent", SortField.SEEN, True, "seen"),
        ("title", SortField.TITLE, False, "title"),
        ("-title", SortField.TITLE, True, "-title"),
        ("accessed", SortField.ACCESSED, True, "viewed"),
        ("viewed", SortField.ACCESSED, True, "viewed"),
        ("opened", SortField.OPENED, True, "opened"),
        ("+opened", SortField.OPENED, False, "+opened"),
    ],
)
def test_sort_tokens(token, field, descending, canonical):
    spec = SortSpec.parse(token)
    assert (spec.field, spec.descending, spec.token) == (field, descending, canonical)
    assert SortSpec.parse(spec.token) == spec
    assert spec.toggled().toggled() == spec


def test_date_filters():
    from infocabulator.domain.query import DateField, DateFilter

    q = parse_query("added:7d opened:>2w viewed:<30d published:>1y idle:6mo")
    assert q.dates == (
        DateFilter(DateField.ADDED, 7),
        DateFilter(DateField.OPENED, 14, older=True),
        DateFilter(DateField.VIEWED, 30),
        DateFilter(DateField.PUBLISHED, 365, older=True),
        DateFilter(DateField.VIEWED, 180, older=True),
    )
    assert parse_query("added:soon").terms == ("added:soon",)

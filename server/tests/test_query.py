from infocabulator.domain.identity import ItemKind
from infocabulator.domain.models import ItemStatus
from infocabulator.domain.query import Sort, parse_query


def test_full_syntax():
    q = parse_query(
        "rust  #Learn/Rust is:queued is:watching is:open kind:video p:2 sort:length async"
    )
    assert q.terms == ("rust", "async")
    assert q.tags == ("learn/rust",)
    assert q.statuses == (ItemStatus.QUEUED, ItemStatus.WATCHING)
    assert q.is_open is True
    assert q.kinds == (ItemKind.VIDEO,)
    assert q.min_priority == 2
    assert q.effective_sort is Sort.LENGTH


def test_unknown_operators_are_plain_terms():
    q = parse_query("is:banana c++ http://x #")
    assert q.terms == ("is:banana", "c++", "http://x", "#")


def test_default_sort_depends_on_terms():
    assert parse_query("x").effective_sort is Sort.RELEVANCE
    assert parse_query("#a").effective_sort is Sort.RECENT

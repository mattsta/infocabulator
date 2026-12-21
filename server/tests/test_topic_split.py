"""Splitting a topic that mixes unrelated pages, and topic detail."""

import numpy as np
from test_discovery import blobs, topical  # noqa: F401  (fixture)

from infocabulator.services.topics import (
    Params,
    SplitRecord,
    TopicService,
    apply_splits,
    split_candidates,
)
from infocabulator.storage.topics import Topic


def test_two_groups_are_offered_as_the_cleanest_split():
    points, truth = blobs(n_per=8, groups=2)
    options = sorted(split_candidates(points), key=lambda o: -o[1])
    labels, score = options[0]
    assert score > 0.3 and len(set(zip(labels, truth, strict=True))) == 2  # = the true groups


def test_stray_pages_are_left_out_not_forced_into_a_group():
    points, _ = blobs(n_per=8, groups=2)
    stray = np.random.default_rng(7).standard_normal((1, points.shape[1]))
    stray /= np.linalg.norm(stray)
    labels, _ = max(split_candidates(np.vstack([points, stray])), key=lambda o: o[1])
    assert len(set(labels[:16].tolist())) == 2


def test_a_recorded_split_is_reapplied_and_new_pages_join_the_closest_group():
    points, truth = blobs(n_per=8, groups=3)
    keys = [f"k{i}" for i in range(len(points))]
    labels = np.where(truth == 2, 1, 0)  # groups 0 and 1 merged into cluster 0
    group = {t: frozenset(k for k, g in zip(keys, truth, strict=True) if g == t) for t in (0, 1)}
    newcomer = keys[7]  # a page the split never saw: it should join its own group
    record = SplitRecord(group[0] - {newcomer} | group[1], (group[0] - {newcomer}, group[1]))
    new, parent_of = apply_splits(labels, keys, points, [record])
    assert len(set(new.tolist())) == 3 and set(parent_of.values()) == {0}
    assert new[7] == new[0] and new[0] != new[8]
    unchanged, none = apply_splits(labels, keys, points, [])
    assert (unchanged == labels).all() and none == {}


def test_pages_you_left_out_stay_out():
    points, _ = blobs(n_per=8, groups=2)
    keys = [f"k{i}" for i in range(len(points))]
    labels = np.zeros(len(points), dtype=int)
    a = frozenset(keys[1:8])
    b = frozenset(keys[8:])
    new, _ = apply_splits(labels, keys, points, [SplitRecord(frozenset(keys), (a, b))])
    assert new[0] == -1 and new[1] != new[8]


def merged_topic(topical, clock):  # noqa: F811
    service = TopicService(topical, "fake", clock)
    run = service.compute(Params(reducer="pca"))
    pasta = next(t for t in run.topics if "pasta" in t.name)
    rust = next(t for t in run.topics if "rust" in t.name)
    merged = Topic(99, "pasta · rust", "", 0.5, 0.6, pasta.members + rust.members)
    others = [t for t in run.topics if t not in (pasta, rust)]
    topical.topics.save(clock(), "fake", dict(run.params), [*others, merged], [])
    return service, {k for k, _ in pasta.members}, {k for k, _ in rust.members}


def test_options_then_split_survives_a_refresh(topical, clock):  # noqa: F811
    service, pasta, rust = merged_topic(topical, clock)
    topic, options = service.split_options(99)
    assert topic is not None and options
    best = options[0]
    assert {frozenset(g) for _, g in best.groups} == {frozenset(pasta), frozenset(rust)}
    assert any("pasta" in name for name, _ in best.groups)

    message = service.split(99, [list(g) for _, g in best.groups])
    assert message.startswith("Split “pasta · rust” into 2")
    for _ in range(2):  # the split, then a refresh: never one topic with both
        latest = topical.topics.latest()
        for t in latest.topics:
            members = {k for k, _ in t.members}
            assert not (members & pasta and members & rust)
        service.compute(None, topical.topics.run_keys(latest.id))
    assert service.unsplit_all() == 1 and service.splits() == []


def test_split_by_hand(topical, clock):  # noqa: F811
    service, pasta, rust = merged_topic(topical, clock)
    picked = sorted(pasta)[:3]
    assert service.split(99, [picked, sorted((pasta | rust) - set(picked))]).startswith("Split")
    assert service.split(99, [picked]) == "That topic is gone — find topics again"


def test_detail_scales_topic_size(store, clock):
    service = TopicService(store, "fake", clock)
    assert Params().resolved_min_size(600) == 15
    service.set_detail("fine")
    assert service.params().resolved_min_size(600) == 8
    service.set_detail("broad")
    assert service.params().resolved_min_size(600) == 30
    service.set_detail("nonsense")
    assert service.params().detail == "broad"


def test_split_page_and_route(client, container):
    client.cookies.set("infocab_token", container.auth.token)
    assert "That topic is gone" in client.get("/ui/discover/split", params={"cluster": 5}).text
    r = client.post("/ui/discover/split", data={"cluster": 5, "run_id": 1, "option": 0})
    assert "Topics changed" in r.text


def test_the_same_split_is_offered_once():
    """Regression: the same groups, numbered differently, were offered twice."""
    points, _ = blobs(n_per=4, groups=2)
    options = split_candidates(points)
    shapes = [
        frozenset(
            frozenset(np.flatnonzero(labels == g).tolist()) for g in set(labels.tolist()) if g >= 0
        )
        for labels, _ in options
    ]
    assert len(shapes) == len(set(shapes))

"""M8.2 — the meaning model behind the Meaning screens, on data with known answers."""

import numpy as np
import pytest
from conftest import agent, tab, window
from test_discovery import blobs, topical  # noqa: F401 (fixture)

from infocabulator.services.meaning import NO_TOPIC, MeaningService
from infocabulator.services.semantic import SemanticIndex
from infocabulator.services.session_sync import SessionSync
from infocabulator.services.topics import Params, TopicService
from infocabulator.storage.vectors import ChunkVector

GROUP = {0: "packing", 1: "pasta", 2: "rust"}


class PointEmbedder:
    """Answers every query with a fixed vector (to place a query exactly)."""

    profile_name = "fake"

    def __init__(self, vector):
        self.vector = vector

    def query(self, text):
        return self.vector


def key(i, truth):
    return f"url:https://{'docs' if truth[i] == 2 else 'ex'}.example.com/{i}"


@pytest.fixture
def meaning(topical, clock):  # noqa: F811
    topics = TopicService(topical, "fake", clock)
    topics.compute(Params(reducer="pca"))
    return MeaningService(topical, "fake", SemanticIndex(topical, None), topics, clock)


def test_map_covers_open_pages_with_topics_groups_and_labels(meaning, topical):  # noqa: F811
    m = meaning.map()
    assert len(m.points) == 30 and m.open_pages == 30
    assert all(0 <= p.x <= 1 and 0 <= p.y <= 1 for p in m.points)
    assert all(len(p.topics) == 1 for p in m.points)  # separated groups: one topic each
    assert len(m.labels) == 3 and sum(g.count for g in m.groups["topic"]) == 30
    assert {g.id for g in m.groups["site"]} == {"ex.example.com", "docs.example.com"}
    assert {g.id for g in m.groups["tag"]} == {"(untagged)"}
    # points of one topic sit together: their spread is smaller than the whole map's
    by_topic = {}
    for p in m.points:
        by_topic.setdefault(p.topics[0], []).append((p.x, p.y))
    whole = np.std([(p.x, p.y) for p in m.points], axis=0).mean()
    assert all(np.std(xy, axis=0).mean() < whole for xy in by_topic.values())


def test_closed_pages_leave_the_map(meaning, topical, clock):  # noqa: F811
    _, truth = blobs(n_per=10)
    keep = [tab(f"t{i}", key(i, truth).removeprefix("url:"), index=i) for i in range(20)]
    SessionSync(topical, clock).apply_snapshot(agent(clock), [window("w", *keep)])
    assert len(meaning.map().points) == 20


def test_neighbours_come_from_the_same_group(meaning):
    _, truth = blobs(n_per=10)
    detail = meaning.page(key(0, truth))
    assert key(0, truth) not in {n.key for n in detail.neighbours}
    top = [n.key for n in detail.neighbours[:5]]
    assert all(k in {key(i, truth) for i in range(30) if truth[i] == truth[0]} for k in top)
    assert detail.topics[0].via == "core"


def test_outlier_and_bridge(topical, clock):  # noqa: F811
    points, truth = blobs(n_per=10)
    odd = np.random.default_rng(9).standard_normal(64).astype(np.float32)
    odd /= np.linalg.norm(odd)
    between = (points[truth == 0].mean(0) + points[truth == 1].mean(0)).astype(np.float32)
    between /= np.linalg.norm(between)
    urls = ["https://odd.example/x", "https://mid.example/y"]
    sync = SessionSync(topical, clock)
    tabs = [tab(f"t{i}", key(i, truth).removeprefix("url:"), index=i) for i in range(30)]
    tabs += [tab("odd", urls[0], index=30), tab("mid", urls[1], index=31)]
    sync.apply_snapshot(agent(clock), [window("w", *tabs)])
    topical.vectors.replace(f"url:{urls[0]}", "title", "fake", 1, [ChunkVector("title", 0, odd)])
    topical.vectors.replace(
        f"url:{urls[1]}", "title", "fake", 1, [ChunkVector("title", 0, between)]
    )
    topics = TopicService(topical, "fake", clock)
    topics.compute(Params(reducer="pca"))
    meaning = MeaningService(topical, "fake", SemanticIndex(topical, None), topics, clock)
    assert meaning.outliers(3)[0].key == f"url:{urls[0]}"
    bridges = meaning.bridges()
    assert bridges and bridges[0].key == f"url:{urls[1]}"


def test_crosstab_topics_against_sites(meaning):
    table = meaning.crosstab("site")
    assert set(table.columns) == {"ex.example.com", "docs.example.com"}
    assert sum(table.counts.values()) == 30 and table.peak == 10
    rust_row = next(c for c, name in table.rows if "rust" in name)
    assert table.counts[(rust_row, "docs.example.com")] == 10


def test_compare_two_pages_section_by_section(meaning, topical):  # noqa: F811
    _, truth = blobs(n_per=10)
    a, b = key(0, truth), key(1, truth)
    for k in (a, b):
        base = topical.vectors.item_vector(k, "fake")
        other = np.roll(base, 3)
        topical.vectors.replace(
            k,
            "page",
            "fake",
            1,
            [
                ChunkVector("page", 0, base, label="Intro"),
                ChunkVector(
                    "page", 1, (other / np.linalg.norm(other)).astype(np.float32), label="Detail"
                ),
            ],
        )
    c = meaning.compare(a, b)
    assert c.a_sections == ("Intro", "Detail") and len(c.grid) == 2 and len(c.grid[0]) == 2
    assert -1 <= c.overall <= 1


def test_query_lands_among_the_pages_it_matches(topical, clock):  # noqa: F811
    points, truth = blobs(n_per=10)
    centre = points[truth == 1].mean(0).astype(np.float32)
    centre /= np.linalg.norm(centre)
    topics = TopicService(topical, "fake", clock)
    topics.compute(Params(reducer="pca"))
    meaning = MeaningService(
        topical, "fake", SemanticIndex(topical, PointEmbedder(centre)), topics, clock
    )
    placed = meaning.place_query("pasta")
    assert placed.hits and all(truth[int(k.rsplit("/", 1)[1])] == 1 for k, _, _ in placed.hits[:5])
    pasta = [p for p in meaning.map().points if truth[int(p.key.rsplit("/", 1)[1])] == 1]
    cx, cy = np.mean([p.x for p in pasta]), np.mean([p.y for p in pasta])
    assert abs(placed.x - cx) < 0.15 and abs(placed.y - cy) < 0.15


def test_no_topic_run_means_one_no_topic_group(topical, clock):  # noqa: F811
    meaning = MeaningService(
        topical, "fake", SemanticIndex(topical, None), TopicService(topical, "fake", clock), clock
    )
    assert [g.id for g in meaning.map().groups["topic"]] == [NO_TOPIC]


# --- the screens -------------------------------------------------------------------------------


@pytest.fixture
def seeded_app(client, container):
    points, truth = blobs(n_per=10)
    words = ["packing bins", "pasta garlic", "rust threads"]
    tabs = [
        tab(f"t{i}", key(i, truth).removeprefix("url:"), f"{words[truth[i]]} note {i}", index=i)
        for i in range(30)
    ]
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock), [window("w", *tabs)]
    )
    for i, vec in enumerate(points):
        container.store.vectors.replace(
            key(i, truth), "title", "fake", 1, [ChunkVector("title", 0, vec.astype(np.float32))]
        )
    container.topics.compute(Params(reducer="pca"))
    client.cookies.set("infocab_token", container.auth.token)
    return container, truth


@pytest.mark.parametrize(
    "path",
    [
        "/ui/meaning",
        "/ui/meaning/structure",
        "/ui/meaning/structure?by=site",
        "/ui/meaning/compare",
        "/ui/meaning/model",
    ],
)
def test_meaning_screens_render(client, seeded_app, path):
    response = client.get(path)
    assert response.status_code == 200 and "Meaning" in response.text


def test_map_page_embeds_points_and_lists_every_page(client, seeded_app):
    html = client.get("/ui/meaning").text
    assert 'id="meaning-data"' in html and "/static/meaning.js" in html
    assert "All 30 pages on the map" in html and html.count("data-show-key=") >= 30


def test_page_fragment_selection_and_actions(client, seeded_app):
    container, truth = seeded_app
    k0 = key(0, truth)
    fragment = client.get("/ui/meaning/page", params={"key": k0}).text
    assert "Nearest open pages" in fragment and "compare" in fragment and "core member" in fragment
    selection = client.post("/ui/meaning/selection", data={"key": [k0, key(1, truth)]}).text
    assert "2 pages selected" in selection
    done = client.post(
        "/ui/meaning/act", data={"key": [k0, key(1, truth)], "action": "tag", "label": "Picked"}
    )
    assert "Tagged 2 pages" in done.text
    assert container.store.tags.tags_for([k0])[k0] == ("picked",)


def test_query_endpoint_returns_placement_and_fragment(client, seeded_app):
    result = client.get("/ui/meaning/query", params={"q": "packing bins"}).json()
    assert set(result) >= {"x", "y", "hits", "html"}


def test_compare_page_shows_overall_similarity(client, seeded_app):
    _, truth = seeded_app
    html = client.get("/ui/meaning/compare", params={"a": key(0, truth), "b": key(1, truth)}).text
    assert "overall similarity" in html and "Both mention" in html


def test_model_page_shows_coverage_bars_and_rerun(client, seeded_app):
    html = client.get("/ui/meaning/model").text
    assert "Open pages" in html and "Bar" in html and "Find topics with these settings" in html
    r = client.post("/ui/meaning/model/run", data={"reducer": "pca", "min_cluster_size": "5"})
    assert r.status_code == 200


def test_compare_neighbourhoods_work_without_sections(meaning):
    _, truth = blobs(n_per=10)
    same = meaning.compare(key(0, truth), key(1, truth))  # same group
    other = next(i for i in range(30) if truth[i] != truth[0])
    apart = meaning.compare(key(0, truth), key(other, truth))
    assert len(same.near_both) > len(apart.near_both)
    assert len(same.near_a) + len(same.near_both) == 12


def test_query_marker_is_not_pulled_by_weak_matches(topical, clock):  # noqa: F811
    points, truth = blobs(n_per=10)
    target = points[0].astype(np.float32)  # exactly one page, far better than the rest
    topics = TopicService(topical, "fake", clock)
    meaning = MeaningService(
        topical, "fake", SemanticIndex(topical, PointEmbedder(target)), topics, clock
    )
    placed = meaning.place_query("that page")
    p0 = next(p for p in meaning.map().points if p.key == key(0, truth))
    assert placed.hits[0][0] == key(0, truth)
    assert abs(placed.x - p0.x) < 0.05 and abs(placed.y - p0.y) < 0.05


def test_crosstab_against_age_runs_left_to_right(meaning, topical, clock):  # noqa: F811
    table = meaning.crosstab("age")
    assert table.columns and all(
        c in ("today", "≤ 3 days", "≤ a week", "≤ a month", "older", "unknown")
        for c in table.columns
    )
    assert sum(table.counts.values()) == 30

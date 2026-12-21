"""M7.7–7.9 — mechanical discovery, topics by meaning, summaries, local-model labels."""

import json
from datetime import timedelta

import httpx
import numpy as np
import pytest
from conftest import agent, window
from test_content import ARTICLE

from infocabulator.content.policy import Retention
from infocabulator.content.summary import summarize
from infocabulator.domain.models import ObservedTab
from infocabulator.domain.query import parse_query
from infocabulator.services.discovery import Discovery
from infocabulator.services.explore import Dimension, ExploreService
from infocabulator.services.ingest import Capture, Ingestor, Source
from infocabulator.services.llm import LocalLLM
from infocabulator.services.search import SearchService
from infocabulator.services.session_sync import SessionSync
from infocabulator.services.topics import (
    Params,
    TopicService,
    cluster_labels,
    cluster_stability,
    stable_labels,
    topic_terms,
)
from infocabulator.storage.vectors import ChunkVector

# --- the clustering core on synthetic data (audit follow-up) -------------------------------


def blobs(n_per=30, dims=64, groups=3, spread=0.15, seed=1):
    rng = np.random.default_rng(seed)
    centers = rng.standard_normal((groups, dims))
    points = np.concatenate([c + spread * rng.standard_normal((n_per, dims)) for c in centers])
    points /= np.linalg.norm(points, axis=1, keepdims=True)
    return points, np.repeat(np.arange(groups), n_per)


def test_three_separated_groups_become_three_stable_topics():
    points, truth = blobs()
    labels = cluster_labels(points, Params(reducer="pca"))
    found = set(labels.tolist()) - {-1}
    assert len(found) == 3 and (labels == -1).mean() < 0.1
    for c in found:  # each found cluster is (almost) one true group
        members = truth[labels == c]
        assert np.bincount(members).max() / len(members) > 0.95
    stability = cluster_stability(points, labels, Params(reducer="pca"))
    assert all(s > 0.8 for s in stability.values())


def test_random_noise_does_not_become_confident_topics():
    rng = np.random.default_rng(3)
    noise = rng.standard_normal((90, 64))
    noise /= np.linalg.norm(noise, axis=1, keepdims=True)
    raw = cluster_labels(noise, Params(reducer="pca"))
    assert len(set(raw.tolist()) - {-1}) > 2  # HDBSCAN alone finds clumps in noise…
    labels, _ = stable_labels(noise, Params(reducer="pca"))
    assert len(set(labels.tolist()) - {-1}) <= 1  # …the stability filter removes them


def test_real_groups_survive_the_stability_filter():
    points, _ = blobs()
    labels, stability = stable_labels(points, Params(reducer="pca"))
    assert len(set(labels.tolist()) - {-1}) == 3 and len(stability) == 3


def test_topic_terms_name_by_shared_words_and_ignore_noise():
    texts = [
        "bin packing heuristics",
        "bin packing first fit",
        "bin packing lower bounds",
        "garlic pasta recipe",
        "garlic pasta dinner",
        "garlic pasta olive oil",
        "unrelated",
    ]
    labels = np.array([0, 0, 0, 1, 1, 1, -1])
    names = topic_terms(texts, labels)
    assert "bin packing" in names[0] and "garlic pasta" in names[1] and -1 not in names


def test_umap_pipeline_runs_end_to_end():
    points, _ = blobs(n_per=25)
    labels = cluster_labels(points, Params(reducer="umap"))
    assert len(set(labels.tolist()) - {-1}) >= 2


# --- topics service + explore ----------------------------------------------------------------


@pytest.fixture
def topical(store, clock):
    points, truth = blobs(n_per=10)
    words = ["packing bins", "pasta garlic", "rust threads"]
    tabs = []
    for i, group in enumerate(truth):
        url = f"https://{'docs' if group == 2 else 'ex'}.example.com/{i}"
        tabs.append(ObservedTab(f"t{i}", i, url, f"{words[group]} note {i}"))
    SessionSync(store, clock).apply_snapshot(agent(clock), [window("w", *tabs)])
    for i, vec in enumerate(points):
        key = f"url:https://{'docs' if truth[i] == 2 else 'ex'}.example.com/{i}"
        store.vectors.replace(
            key, "title", "fake", 1, [ChunkVector("title", 0, vec.astype(np.float32))]
        )
    return store


def test_compute_persist_explain_and_explore(topical, clock):
    service = TopicService(topical, "fake", clock)
    run = service.compute(Params(reducer="pca"))
    assert run is not None and len(run.topics) == 3 and run.items == 30
    names = sorted(t.name for t in run.topics)
    assert any("packing" in n for n in names) and any("pasta" in n for n in names)
    rust = next(t for t in run.topics if "rust" in t.name)
    baseline = service.site_baseline(run)
    assert service.explain(rust, baseline).single_site  # docs.* is 1/3 of the library → flagged
    pasta = next(t for t in run.topics if "pasta" in t.name)
    assert service.explain(pasta, baseline).single_site is False  # ex.* is most of it → no signal
    tree = ExploreService(SearchService(topical), topical.topics).tree(
        parse_query(""), Dimension.TOPIC
    )
    assert len(tree.root.children) == 3


def test_topic_suggestions_and_decisions(topical, clock):
    TopicService(topical, "fake", clock).compute(Params(reducer="pca"))
    discovery = Discovery(topical, clock)
    topics = discovery.topics()
    assert len(topics) == 3
    discovery.decide(topics[0], "dismissed")
    assert len(discovery.topics()) == 2


# --- mechanical ---------------------------------------------------------------------------


def stamped(uid, n, url, minutes, base):
    return ObservedTab(uid, n, url, url, created_at=base + timedelta(minutes=minutes))


def test_opened_together(store, clock):
    base = clock()
    SessionSync(store, clock).apply_snapshot(
        agent(clock),
        [
            window(
                "w",
                stamped("a", 0, "https://ex.com/a", 0, base),
                stamped("b", 1, "https://ex.com/b", 3, base),
                stamped("c", 2, "https://ex.com/c", 9, base),
                stamped("d", 3, "https://ex.com/d", 90, base),
            )
        ],
    )
    (s,) = Discovery(store, clock).opened_together()
    assert s.keys == ("url:https://ex.com/a", "url:https://ex.com/b", "url:https://ex.com/c")
    assert "within 9 min" in s.why


def test_same_content_exact_and_near(store, clock):
    store.content.set_default_retention(Retention.DIGEST)
    ingest = Ingestor(store, clock)
    ingest.process_now(Capture("https://a.com/post", Source.PAGE, html=ARTICLE))
    ingest.process_now(Capture("https://mirror.org/copy?ref=x", Source.PAGE, html=ARTICLE))
    near = ARTICLE.replace("Zanzibar marmalade appears only here.", "A slightly different line.")
    ingest.process_now(Capture("https://third.net/p", Source.PAGE, html=near))
    ingest.process_now(
        Capture(
            "https://other.com/x",
            Source.PAGE,
            html="<html><body><p>"
            + "Completely different text about gardening. " * 20
            + "</p></body></html>",
        )
    )
    groups = Discovery(store, clock).same_content()
    assert len(groups) == 1 and len(groups[0].keys) == 3
    assert "url:https://other.com/x" not in groups[0].keys


def test_linked_components(store, clock):
    ingest = Ingestor(store, clock)

    def page(link):
        body = "words " * 60
        return f"<html><body><article><p>{body}<a href='{link}'>x</a></p></article></body></html>"

    ingest.process_now(Capture("https://ex.com/1", Source.PAGE, html=page("https://paper.org/2")))
    ingest.process_now(
        Capture("https://paper.org/2", Source.PAGE, html=page("https://elsewhere.org/"))
    )
    (s,) = Discovery(store, clock).linked()
    assert s.keys == ("url:https://ex.com/1", "url:https://paper.org/2")


def test_links_within_one_site_are_navigation_not_suggestions(store, clock):
    """Regression: GitHub's header / X's sidebar tied a site's pages into one group."""
    ingest = Ingestor(store, clock)

    def page(link):
        body = "words " * 60
        return f"<html><body><article><p>{body}<a href='{link}'>x</a></p></article></body></html>"

    ingest.process_now(
        Capture("https://github.com/a/b", Source.PAGE, html=page("https://github.com/"))
    )
    ingest.process_now(
        Capture("https://github.com/", Source.PAGE, html=page("https://github.com/a/b"))
    )
    assert Discovery(store, clock).linked() == []


# --- summaries -------------------------------------------------------------------------------


def test_summary_picks_sentences_covering_key_phrases():
    text = (
        "Intro sentence that is fairly generic and not very useful at all. "
        * 2
        + "Bin packing heuristics like first fit decreasing work well in practice today. "
        "Unrelated filler words appear here for padding the paragraph a little. "
        "Lower bounds for bin packing are discussed in the following section of it."
    )
    summary = summarize(text, ("bin packing", "first fit"), sentences=2)
    assert "first fit decreasing" in summary and "Lower bounds" in summary


@pytest.mark.parametrize(("level", "kept"), [(Retention.FULL, True), (Retention.DIGEST, False)])
def test_summary_is_kept_only_at_full(store, clock, level, kept):
    store.content.set_default_retention(level)
    Ingestor(store, clock).process_now(Capture("https://ex.com/a", Source.PAGE, html=ARTICLE))
    (view,) = store.content.views("url:https://ex.com/a")
    assert bool(view.summary) is kept


# --- local model ------------------------------------------------------------------------------


def test_local_model_labels_are_short_and_failures_are_quiet():
    def handler(request):
        body = json.loads(request.content)
        assert body["temperature"] == 0 and body["response_format"]["type"] == "json_schema"
        content = json.dumps({"label": "  Bin packing algorithms and their many bounds. "})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})

    llm = LocalLLM("http://llm.local/v1", "m", httpx.Client(transport=httpx.MockTransport(handler)))
    assert (
        llm.label_topic("bin · packing", ["Bin packing problem"])
        == "Bin packing algorithms and their"
    )
    broken = LocalLLM(
        "http://llm.local/v1",
        "m",
        httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))),
    )
    assert broken.label_topic("x", ["y"]) == ""


# --- the Discover page --------------------------------------------------------------------------


def test_discover_page_and_actions(client, container):
    base = container.clock()
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock),
        [
            window(
                "w",
                stamped("a", 0, "https://ex.com/a", 0, base),
                stamped("b", 1, "https://ex.com/b", 2, base),
                stamped("c", 2, "https://ex.com/c", 4, base),
            )
        ],
    )
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/discover").text
    assert "Opened together" in html and "3 tabs opened within 4 min" in html
    (s,) = container.discovery.opened_together()
    r = client.post(
        "/ui/discover/act", data={"id": s.id, "action": "tag", "label": "Trip planning"}
    )
    assert "Tagged 3 items #Trip planning" in r.text
    assert container.store.tags.tags_for(["url:https://ex.com/a"])["url:https://ex.com/a"] == (
        "trip-planning",
    )
    assert container.discovery.opened_together() == []  # accepted → not suggested again
    r = client.post("/ui/discover/act", data={"id": "together:nope", "action": "dismiss"})
    assert "already decided" in r.text
    r = client.post("/ui/discover/topics")
    assert "Finding topics" in r.text


def test_names_skip_single_member_words_instead_of_stopping():
    """Regression: a title-boosted word in one member must not end the search for names."""
    texts = ["italian dish olive", "italian dish rice", "italian dish oven"]
    titles = ["Spaghetti aglio e olio", "Risotto", "Neapolitan pizza"]
    names = topic_terms(texts, np.array([0, 0, 0]), titles=titles)
    assert names[0][0] == "italian dish"  # ties prefer the longer phrase


def test_title_words_outweigh_shared_api_words():
    texts = [
        "return timeout object async",
        "return timeout object lock",
        "return timeout object pool",
    ]
    titles = [
        "Coroutines and tasks",
        "threading Thread-based parallelism",
        "multiprocessing Process-based parallelism",
    ]
    assert topic_terms(texts, np.array([0, 0, 0]), titles=titles)[0][0] == "parallelism"


# --- review feedback 2026-12-21: scope, no hidden members, own pages, broad link webs -----


def _closed_and_open(store, clock):
    """Three tabs opened together, then the window closed; three more open now."""
    base = clock()
    sync = SessionSync(store, clock)
    a = agent(clock)
    sync.apply_snapshot(
        a,
        [
            window(
                "old",
                stamped("o1", 0, "https://old.com/1", 0, base),
                stamped("o2", 1, "https://old.com/2", 1, base),
                stamped("o3", 2, "https://old.com/3", 2, base),
            )
        ],
    )
    sync.apply_snapshot(
        a,
        [
            window(
                "new",
                stamped("n1", 0, "https://new.com/1", 0, base),
                stamped("n2", 1, "https://new.com/2", 1, base),
                stamped("n3", 2, "https://new.com/3", 2, base),
            )
        ],
    )


def test_default_scope_is_open_tabs_only(store, clock):
    _closed_and_open(store, clock)
    discovery = Discovery(store, clock)
    assert discovery.scope("open") == {f"url:https://new.com/{i}" for i in (1, 2, 3)}
    assert len(discovery.scope("all")) == 6
    found = discovery.findings()
    assert found.scope == "open" and found.scope_size == 3


def test_topics_are_filtered_to_scope_and_counted_when_outside(topical, clock):
    TopicService(topical, "fake", clock).compute(Params(reducer="pca"))
    discovery = Discovery(topical, clock)
    inside = {k for k in discovery.scope("all") if "docs." in k}  # only the third group
    topics, outside = discovery._topics(inside)
    assert len(topics) == 1 and outside == 2


def test_compute_topics_over_a_scope(topical, clock):
    service = TopicService(topical, "fake", clock)
    scope = {k for k in Discovery(topical, clock).scope("all") if "docs." not in k}
    run = service.compute(Params(reducer="pca"), scope, "open")
    assert run.items == 20 and run.params["scope"] == "open"


def test_broad_link_webs_are_reported_not_suggested(store, clock):
    ingest = Ingestor(store, clock)

    def page(link):
        body = "words " * 60
        return f"<html><body><article><p>{body}<a href='{link}'>x</a></p></article></body></html>"

    for i in range(15):  # a chain of 15 pages, each on its own site
        ingest.process_now(
            Capture(f"https://s{i}.org/p", Source.PAGE, html=page(f"https://s{i + 1}.org/p"))
        )
    ingest.process_now(Capture("https://s15.org/p", Source.PAGE, html=page("https://elsewhere/")))
    found = Discovery(store, clock).findings("all")
    assert found.groups["linked"] == [] and found.broad_webs == (16,)


def test_discover_lists_every_member_and_collapses_same_title_urls(client, container):
    base = container.clock()
    tabs = [
        ObservedTab(
            f"m{i}",
            i,
            f"https://map.example/list/?bbox={i}",
            "Vet Map & List",
            created_at=base + timedelta(minutes=i),
        )
        for i in range(14)
    ]
    tabs += [stamped("x", 14, "https://other.example/a", 15, base)]
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock), [window("w", *tabs)]
    )
    client.cookies.set("infocab_token", container.auth.token)
    html = client.get("/ui/discover").text
    assert "more</li>" not in html and "… " not in html
    assert "14 URLs with this title" in html
    for i in range(14):  # each URL is in the page, inside the expandable row
        assert f"bbox={i}" in html


def test_dashboard_pages_never_reach_discover(client, container):
    base = container.clock()
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock),
        [
            window(
                "w",
                stamped("a", 0, "http://127.0.0.1:8737/ui?q=a", 0, base),
                stamped("b", 1, "http://127.0.0.1:8737/ui/explore", 1, base),
                stamped("c", 2, "http://127.0.0.1:8737/ui/discover", 2, base),
            )
        ],
    )
    assert Discovery(container.store, container.clock).scope("all") == set()


def test_together_explains_how_many_tabs_have_opening_times(client, container):
    base = container.clock()
    SessionSync(container.store, container.clock).apply_snapshot(
        agent(container.clock),
        [
            window(
                "w",
                stamped("a", 0, "https://ex.com/a", 0, base),
                ObservedTab("b", 1, "https://ex.com/b", "B"),
            )
        ],
    )
    assert container.discovery.findings().opening_times == (1, 2)
    client.cookies.set("infocab_token", container.auth.token)
    assert "Uses the 1 of 2 open tabs with a known opening time" in client.get("/ui/discover").text


# --- multi-topic membership (a page can belong to several topics) ---------------------------


def test_overlap_joins_by_best_section_and_respects_each_topics_floor():
    from infocabulator.services.topics import overlapping_members

    a, b = np.eye(4)[0], np.eye(4)[1]
    centroids = {0: a, 1: b}
    core = {0: {"x"}, 1: {"y"}}
    mixed_section = (b + 0.02 * a) / np.linalg.norm(b + 0.02 * a)  # ≈ 0.9998 to topic 1
    candidates = [
        ("x", "", a),  # core of 0
        ("x", "Tokio runtime", mixed_section),  # x's second section is about topic 1
        ("y", "", (b + 0.05 * a) / np.linalg.norm(b + 0.05 * a)),  # core of 1: ≈ 0.9988
        ("z", "", (a + b) / np.sqrt(2)),  # halfway: below both bars
    ]
    out = overlapping_members(centroids, core, candidates, percentile=0)
    assert out == {1: [("x", pytest.approx(1.0, abs=1e-3), "Tokio runtime")]}


def test_page_with_sections_on_two_topics_belongs_to_both(topical, clock):
    # give one "packing" page a body section that is squarely about the "rust" group
    store = topical
    run0 = TopicService(store, "fake", clock).compute(Params(reducer="pca"))
    rust = next(t for t in run0.topics if "rust" in t.name)
    packing = next(t for t in run0.topics if "packing" in t.name)
    page_key = packing.members[0][0]
    rust_vec = np.mean([store.vectors.item_vector(k, "fake") for k, _ in rust.members], axis=0)
    rust_vec /= np.linalg.norm(rust_vec)
    store.vectors.replace(
        page_key,
        "page",
        "fake",
        1,
        [
            ChunkVector("page", 0, store.vectors.item_vector(page_key, "fake")),
            ChunkVector("page", 1, rust_vec.astype(np.float32), label="Threads in Rust"),
        ],
    )
    run = TopicService(store, "fake", clock).compute(Params(reducer="pca"))
    by_name = {t.name: t for t in run.topics}
    rust_t = next(t for n, t in by_name.items() if "rust" in n)
    assert (page_key, "Threads in Rust") in {(k, s) for k, _, s in rust_t.also}
    assert store.topics.topics_of(run.id)[page_key] == [
        next(t.cluster for t in run.topics if page_key in {k for k, _ in t.members}),
        rust_t.cluster,
    ]
    # Explore lists the page under both topics
    tree = ExploreService(SearchService(store), store.topics).tree(parse_query(""), Dimension.TOPIC)
    under = [
        n for n, node in tree.root.children.items() if page_key in {h.item.key for h in node.hits}
    ]
    assert len(under) == 2


def test_single_subject_pages_stay_in_one_topic(topical, clock):
    run = TopicService(topical, "fake", clock).compute(Params(reducer="pca"))
    assert all(not t.also for t in run.topics)  # separated blobs: no overlaps invented

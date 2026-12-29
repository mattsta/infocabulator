"""The synthetic library behind ``make walkthrough``: one invented person's browser.

Seven windows of believable interests, written so the real pipeline has something to work
with — page text for meaning search and topics, YouTube videos with lengths for the planner,
a duplicate tab for Clean-up, a mixed window for Split. Nothing here comes from a real
library; every page text is written for this file.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    lead: str = ""  # the page's own first sentence
    headings: tuple[str, ...] = ()
    minutes: float = 0  # videos: length
    channel: str = ""


@dataclass(frozen=True)
class Topic:
    window: str  # the window's name
    purpose: str
    sentences: tuple[str, ...]  # shared vocabulary for this interest's page texts
    pages: tuple[Page, ...]
    tags: tuple[str, ...] = ()
    extra: dict = field(default_factory=dict)


def yt(video: str, title: str, minutes: float, channel: str) -> Page:
    """A YouTube video; its page text is the description (what a loaded video page shows)."""
    lead = f"{title}. A {round(minutes)}-minute video from {channel}."
    return Page(
        f"https://www.youtube.com/watch?v={video}", title, lead, minutes=minutes, channel=channel
    )


TOPICS: tuple[Topic, ...] = (
    Topic(
        "Kyoto trip",
        "April: 5 days Kyoto, 2 days Osaka",
        (
            "Arrive at the shrine before seven in the morning to walk the torii gates without crowds.",
            "The JR Pass no longer pays off for a Kyoto and Osaka round trip; buy single tickets.",
            "Ryokan stays include a kaiseki dinner, so book the evening meal when you reserve.",
            "Cherry blossom season peaks in early April and hotels fill months ahead.",
            "The Philosopher's Path follows a canal lined with cherry trees for two kilometres.",
            "An ICOCA card works on Kyoto buses, the subway and most convenience stores.",
            "Nishiki Market closes around six; go hungry in the late morning instead.",
            "Day trips to Nara take forty-five minutes on the Kintetsu line from Kyoto Station.",
        ),
        (
            Page(
                "https://en.wikipedia.org/wiki/Fushimi_Inari-taisha",
                "Fushimi Inari-taisha - Wikipedia",
                "Fushimi Inari-taisha is the head shrine of the kami Inari, famous for thousands of vermilion torii gates.",
                ("History", "The torii path"),
            ),
            Page(
                "https://www.japan-guide.com/e/e3900.html",
                "Kyoto Travel Guide - japan-guide.com",
                "Kyoto served as Japan's capital for over a thousand years and keeps more than 1,600 temples.",
                ("Getting around", "Where to stay"),
            ),
            Page(
                "https://www.japan-guide.com/e/e3913.html",
                "Philosopher's Path - Kyoto",
                "The Philosopher's Path is a stone path through the northern Higashiyama area of Kyoto.",
                ("Cherry blossoms", "Access"),
            ),
            Page(
                "https://www.ryokan-collection.example/kyoto/hanami-an",
                "Hanami-an Ryokan — Rooms & Kaiseki",
                "A twelve-room ryokan in Gion with private baths and seasonal kaiseki dinners.",
                ("Rooms", "Dinner", "Reservations"),
            ),
            Page(
                "https://www.jrailpass.example/blog/is-the-jr-pass-worth-it",
                "Is the JR Pass still worth it? (2026 prices)",
                "Since the price increase, the seven-day pass only pays off for long trips across the country.",
                ("Price comparison", "Kyoto–Osaka"),
            ),
            Page(
                "https://en.wikipedia.org/wiki/Nishiki_Market",
                "Nishiki Market - Wikipedia",
                "Nishiki Market is a narrow shopping street of more than a hundred shops and restaurants in central Kyoto.",
                ("Food", "History"),
            ),
            Page(
                "https://www.google.com/maps/dir/Kyoto+Station/Fushimi+Inari",
                "Kyoto Station to Fushimi Inari - Google Maps",
                "Kyoto Station to Fushimi Inari Taisha: 5 min by JR Nara Line.",
            ),
        ),
        tags=("travel/japan",),
    ),
    Topic(
        "Rust async",
        "Learning async Rust for the sync service",
        (
            "An async function returns a future that does nothing until an executor polls it.",
            "Tokio's runtime schedules tasks across worker threads and parks them while they wait on I/O.",
            "Holding a mutex guard across an await point can deadlock; drop it before awaiting.",
            "Pin guarantees a future will not move in memory once it has been polled.",
            "Select races several futures and cancels the ones that lose.",
            "Channels pass messages between tasks; bounded channels apply backpressure.",
            "Cancellation in async Rust happens by dropping the future at its next await point.",
            "Send and Sync bounds decide whether a task can move between threads.",
        ),
        (
            Page(
                "https://tokio.rs/tokio/tutorial/spawning",
                "Spawning | Tokio - An asynchronous Rust runtime",
                "Tokio tasks are asynchronous green threads, created by passing an async block to tokio::spawn.",
                ("Tasks", "Send bound", "'static bound"),
            ),
            Page(
                "https://rust-lang.github.io/async-book/01_getting_started/04_async_await_primer.html",
                "async/.await Primer - Asynchronous Programming in Rust",
                "async/.await is Rust's built-in tool for writing asynchronous functions that look like synchronous code.",
                ("async fn", "Executors"),
            ),
            Page(
                "https://doc.rust-lang.org/std/pin/index.html",
                "std::pin - Rust",
                "Types that pin data to a location in memory, so it can be relied on not to move.",
                ("Pinning", "Drop guarantee"),
            ),
            Page(
                "https://tokio.rs/tokio/tutorial/select",
                "Select | Tokio",
                "The tokio::select! macro waits on multiple concurrent branches and returns when the first completes.",
                ("Cancellation", "Loops"),
            ),
            Page(
                "https://blog.example.dev/holding-a-mutex-across-await",
                "Don't hold a Mutex across .await",
                "Most async deadlocks I have debugged came from a std Mutex guard alive across an await.",
                ("The bug", "The fix"),
            ),
            Page(
                "https://docs.rs/tokio/latest/tokio/sync/mpsc/index.html",
                "tokio::sync::mpsc - Rust",
                "A multi-producer, single-consumer queue for sending values between asynchronous tasks.",
                ("Bounded channels", "Backpressure"),
            ),
            yt(
                "synthRust01",
                "Async Rust in 20 minutes — futures, executors, pinning",
                21,
                "Systems Explained",
            ),
            yt("synthRust02", "Tokio internals: how the scheduler works", 48, "RustConf talks"),
        ),
        tags=("learn/rust",),
    ),
    Topic(
        "Sourdough",
        "Weekend bread",
        (
            "A starter at its peak doubles in size within six hours of feeding.",
            "Seventy-five percent hydration gives an open crumb without a dough that spreads flat.",
            "Stretch and folds every thirty minutes build gluten strength during bulk fermentation.",
            "A cold retard overnight in the fridge deepens the flavour and makes scoring easier.",
            "Bake covered in a preheated Dutch oven for twenty minutes, then uncovered until deep brown.",
            "The float test tells you whether the levain has enough gas to raise the dough.",
            "Whole wheat flour absorbs more water and ferments faster than white bread flour.",
        ),
        (
            Page(
                "https://www.theperfectloaf.example/beginners-sourdough-bread",
                "My Best Sourdough Recipe for Beginners",
                "This is the loaf I recommend to anyone baking their first sourdough.",
                ("Schedule", "Bulk fermentation", "Shaping"),
            ),
            Page(
                "https://www.kingarthurbaking.example/recipes/sourdough-starter",
                "Sourdough Starter: Feeding and Care",
                "Feed your starter equal weights of flour and water once or twice a day.",
                ("Feeding", "Storing"),
            ),
            Page(
                "https://www.seriouseats.example/hydration-explained",
                "Baker's percentages and hydration, explained",
                "Hydration is the weight of water divided by the weight of flour.",
                ("Math", "Examples"),
            ),
            Page(
                "https://en.wikipedia.org/wiki/Sourdough",
                "Sourdough - Wikipedia",
                "Sourdough is bread made by the fermentation of dough using wild lactobacilli and yeast.",
                ("Chemistry", "History"),
            ),
            yt("synthBread1", "Shaping a batard — slow motion, three ways", 12, "Bread Lab"),
            yt("synthBread2", "Why your sourdough is flat (and how to fix it)", 17, "Bread Lab"),
        ),
        tags=("cooking/bread",),
    ),
    Topic(
        "Jazz guitar",
        "Practice list",
        (
            "Drop 2 voicings spread a close chord so it falls easily under the fingers.",
            "Shell voicings use only the root, third and seventh of each chord.",
            "Practise the ii–V–I in every key, slowly, with a metronome on beats two and four.",
            "Guide tones are the thirds and sevenths that move by step through a progression.",
            "Learn the melody of a standard before improvising over its changes.",
        ),
        (
            yt("synthJazz01", "Drop 2 chords — the only lesson you need", 24, "Jazz Guitar Lab"),
            yt("synthJazz02", "Autumn Leaves chord melody (full lesson)", 33, "Jazz Guitar Lab"),
            yt("synthJazz03", "Guide tones: soloing with just two notes", 15, "Fretboard Theory"),
            yt("synthJazz04", "ii–V–I in all 12 keys — practice routine", 19, "Fretboard Theory"),
            yt("synthJazz05", "Wes Montgomery octaves explained", 27, "Jazz Guitar Lab"),
            yt("synthJazz06", "Comping like Freddie Green", 11, "Swing Rhythm"),
            Page(
                "https://en.wikipedia.org/wiki/Autumn_Leaves_(1945_song)",
                "Autumn Leaves (1945 song) - Wikipedia",
                "Autumn Leaves is a jazz standard originally a French song by Joseph Kosma.",
                ("Recordings", "Harmony"),
            ),
        ),
        tags=("music/guitar",),
    ),
    Topic(
        "Papers",
        "Reading group: efficient transformers",
        (
            "Self-attention compares every token with every other token, so its cost grows with the square of sequence length.",
            "Sparse attention patterns keep a fixed number of neighbours per token.",
            "Low-rank approximations project keys and values to a smaller dimension.",
            "FlashAttention reorders the computation to stay in fast on-chip memory.",
            "Rotary position embeddings encode relative position directly in the attention scores.",
            "Mixture-of-experts layers route each token to a few of many feed-forward networks.",
        ),
        (
            Page(
                "https://arxiv.org/abs/1706.03762",
                "[1706.03762] Attention Is All You Need",
                "We propose a new simple network architecture, the Transformer, based solely on attention mechanisms.",
                ("Abstract",),
            ),
            Page(
                "https://arxiv.org/abs/2205.14135",
                "[2205.14135] FlashAttention: Fast and Memory-Efficient Exact Attention",
                "We propose an IO-aware exact attention algorithm that uses tiling to reduce memory reads and writes.",
                ("Abstract",),
            ),
            Page(
                "https://arxiv.org/abs/2104.09864",
                "[2104.09864] RoFormer: Enhanced Transformer with Rotary Position Embedding",
                "We propose a novel method named Rotary Position Embedding to leverage positional information.",
                ("Abstract",),
            ),
            Page(
                "https://arxiv.org/abs/2006.04768",
                "[2006.04768] Linformer: Self-Attention with Linear Complexity",
                "We show that the self-attention mechanism can be approximated by a low-rank matrix.",
                ("Abstract",),
            ),
            Page(
                "https://lilianweng.example/posts/efficient-transformers",
                "The Transformer Family, version 2",
                "A survey of attention variants that make transformers cheaper on long sequences.",
                ("Sparse attention", "Low-rank", "Memory"),
            ),
        ),
        tags=("research/ml",),
    ),
    Topic(
        "Balcony garden",
        "Spring planting",
        (
            "Tomatoes need at least six hours of direct sun and a pot of twenty litres or more.",
            "Self-watering containers keep the soil evenly moist through hot afternoons.",
            "Sow basil indoors four weeks before the last frost.",
            "Companion planting marigolds near tomatoes deters whiteflies.",
            "A balcony facing south gets the most light but dries pots fastest.",
        ),
        (
            Page(
                "https://www.rhs.example/vegetables/tomatoes/grow-your-own",
                "How to grow tomatoes / RHS Gardening",
                "Tomatoes are easy to grow from seed and crop well in pots, grow bags or the ground.",
                ("Sowing", "Feeding"),
            ),
            Page(
                "https://www.balconygardenweb.example/best-vegetables-for-containers",
                "15 Best Vegetables for Container Gardening",
                "These vegetables grow happily in containers on a sunny balcony.",
                ("List",),
            ),
            Page(
                "https://www.gardeners-forum.example/t/self-watering-pots",
                "Self-watering pots — worth it?",
                "I switched my balcony tomatoes to self-watering pots last summer.",
                ("Replies",),
            ),
        ),
        tags=("home/garden",),
    ),
)

# A window that mixes two unrelated errands — what Discover → Split… is for.
MIXED = Topic(
    "Errands",
    "",
    (
        "Book the dentist check-up and the car service before the trip.",
        "Compare prices for a new desk chair with lumbar support.",
    ),
    (
        Page(
            "https://www.dentist-booking.example/riverside-dental",
            "Riverside Dental — Book an appointment",
            "Choose a time for your check-up and cleaning.",
            ("Opening hours",),
        ),
        Page(
            "https://www.chairs.example/ergonomic/model-7",
            "Model 7 Ergonomic Chair — Specs & Reviews",
            "Adjustable lumbar support, armrests and seat depth.",
            ("Reviews",),
        ),
        Page(
            "https://www.chairs.example/compare",
            "Compare ergonomic chairs",
            "Side-by-side comparison of twelve office chairs.",
            ("Table",),
        ),
        Page(
            "https://www.carservice.example/booking",
            "Book a service — City Garage",
            "Annual service, tyre change and inspection.",
            ("Prices",),
        ),
    ),
)

STASHED = "Balcony garden"  # this window is stashed during the walkthrough (Stash page)
DUPLICATE = "https://tokio.rs/tokio/tutorial/select"  # also open in the Papers window
VIEW = ("Videos, shortest first", "kind:video sort:+length")

# The screens of the tour: (file, dashboard path, title, caption, height or None)
SCREENS = (
    (
        "library",
        "/ui",
        "Library",
        "Every open tab, with its real title, site, length and where it is open. Columns, sort and filters are yours; titles open the existing tab instead of a duplicate.",
        None,
    ),
    (
        "search-meaning",
        "/ui?q=how do I cancel a task",
        "Search by meaning",
        "Search finds pages by title, by words inside the pages, and by meaning — here a question matches the Tokio and async pages without sharing their words.",
        None,
    ),
    (
        "sessions",
        "/ui/sessions",
        "Sessions",
        "Windows as you named them, with their purpose; act on a whole window at once.",
        None,
    ),
    (
        "discover",
        "/ui/discover",
        "Discover",
        "Structure found for you, applied only when you accept it: topics by meaning, tabs opened together, identical pages, pages that link to each other.",
        1100,
    ),
    (
        "meaning-map",
        "/ui/meaning",
        "Meaning map",
        "Every open page placed by what it is about; nearby pages are about similar things, colours are topics. Select a region to tag, stash or group it.",
        1750,
    ),
    (
        "plan",
        "/ui/plan",
        "Plan",
        "What fits in the time you have, from video lengths and what's left of half-watched ones.",
        None,
    ),
    (
        "triage",
        "/ui/triage",
        "Triage",
        "One item at a time with single-key decisions — queue, done, drop, tag.",
        None,
    ),
    (
        "cleanup",
        "/ui/cleanup",
        "Clean-up",
        "Tabs open more than once, closed in one go — with Undo.",
        None,
    ),
    (
        "stash",
        "/ui/stash",
        "Stash",
        "Windows and tabs put away with their order, ready to restore.",
        None,
    ),
    ("tags", "/ui/tags", "Tags", "Hierarchical tags; rename or merge a whole branch.", None),
    (
        "content",
        "/ui/content",
        "Content",
        "What has been read from your pages and how much is kept; unloaded tabs are read in the background while you're away.",
        None,
    ),
    (
        "system",
        "/ui/system",
        "System",
        "Health at a glance — the same checks as `make doctor`, each with what to do.",
        None,
    ),
    ("activity", "/ui/activity", "Activity", "Recent actions, each with Undo.", None),
)
SPLIT = (
    "Split a topic",
    "When a topic mixes things, see the ways it separates and choose — or pick pages yourself. Kept when topics refresh.",
)
PALETTE = (
    "Command palette",
    "⌘K / Ctrl-K anywhere: jump to a section, tag or saved view, bring up an open page, or run an action.",
)
THEMES = "Six themes, chosen in the status strip."

SEARCH = "/ui?q=how do I cancel a task"  # the search-by-meaning screen

# More pages per interest, so the map and topics look like a real, busy browser. Titles only:
# each page's text is built from its interest's sentences (walkthrough.page_html). "▶ N "
# marks a YouTube video of N minutes.
MORE: dict[str, tuple[str, ...]] = {
    "Kyoto trip": (
        "Arashiyama Bamboo Grove — best time to visit",
        "Kinkaku-ji (Golden Pavilion) opening hours",
        "Kiyomizu-dera in the rain",
        "Osaka Dotonbori street food map",
        "Gion at night: what to know",
        "Kyoto bus routes for temple hopping",
        "Ryokan etiquette for first-timers",
        "Day trip: Nara deer park and Todai-ji",
        "▶ 14 Kyoto in 4K — cherry blossom walk",
        "▶ 22 Osaka food tour: 10 things to eat",
        "Shinkansen seat reservations explained",
        "Tea ceremony in Uji — booking",
        "Kurama to Kibune hike",
    ),
    "Rust async": (
        "Cancellation safety in Tokio",
        "Graceful shutdown with CancellationToken",
        "Async traits are stable — what changed",
        "Tracing spans across tasks",
        "Backpressure with bounded channels",
        "Why is my future not Send?",
        "Structured concurrency with JoinSet",
        "Timeouts and retries with tower",
        "▶ 35 Async Rust deep dive: wakers from scratch",
        "▶ 18 Building an HTTP server with axum",
        "Pin projections without tears",
        "Testing async code with tokio::test",
    ),
    "Sourdough": (
        "Rye starter conversion",
        "Bulk fermentation temperature chart",
        "Scoring patterns for batards",
        "High-hydration focaccia",
        "Discard pancakes",
        "Overnight cold retard schedule",
        "Whole wheat sourdough sandwich loaf",
        "▶ 9 Lamination for an open crumb",
        "▶ 15 Reading your starter: rise and smell",
        "Dutch oven vs baking steel",
        "Why my crust is too thick",
    ),
    "Jazz guitar": (
        "▶ 13 Blues in F — comping patterns",
        "▶ 21 Rhythm changes for beginners",
        "▶ 26 Chord-scale theory without the jargon",
        "▶ 17 Walking bass lines on guitar",
        "▶ 31 Transcribing a solo: step by step",
        "▶ 12 Minor ii–V licks",
        "All the Things You Are — chord chart",
        "Jazz standards to learn first",
        "▶ 19 Arpeggios over altered dominants",
        "Practising with a backing track",
    ),
    "Papers": (
        "[2309.06180] Efficient Memory Management for LLM Serving with PagedAttention",
        "[2101.03961] Switch Transformers: Scaling to Trillion Parameter Models",
        "[2307.08691] FlashAttention-2: Faster Attention with Better Parallelism",
        "[2112.05682] Self-attention Does Not Need O(n²) Memory",
        "[2004.05150] Longformer: The Long-Document Transformer",
        "[2009.14794] Rethinking Attention with Performers",
        "Notes: KV cache size by sequence length",
        "Reading group schedule — efficient attention",
        "▶ 44 Lecture: efficient transformers survey",
        "Benchmark: attention kernels on one GPU",
    ),
    "Balcony garden": (
        "Cherry tomato varieties for pots",
        "Herbs that survive a hot balcony",
        "Drip irrigation kit for containers",
    ),
    "Errands": (
        "Dentist: what a cleaning includes",
        "Office chair lumbar support guide",
        "Winter tyres — when to change",
        "Standing desk vs sitting chair",
        "Car service checklist before a long trip",
    ),
}


def _expand(topic: Topic) -> Topic:
    """The topic with its MORE pages: on the same sites as its own pages (videos on YouTube,
    from the same channels)."""
    hosts = sorted({p.url.split("/")[2] for p in topic.pages if not p.minutes}) or ["example.org"]
    channels = [p.channel for p in topic.pages if p.channel] or ["Explained"]
    extra = []
    for n, title in enumerate(MORE.get(topic.window, ())):
        if title.startswith("▶ "):
            minutes, name = title[2:].split(" ", 1)
            video = f"syn{zlib.crc32(name.encode()) % 10**8:08d}"
            extra.append(yt(video, name, float(minutes), channels[n % len(channels)]))
        else:
            slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]
            extra.append(
                Page(f"https://{hosts[n % len(hosts)]}/{slug}", title, f"{title}.", ("Overview",))
            )
    return replace(topic, pages=topic.pages + tuple(extra))


ALL: tuple[Topic, ...] = tuple(_expand(t) for t in (*TOPICS, MIXED))  # in window order
MAP_QUERY = "what should I eat in Osaka"
MAP_SEARCH = (
    "Meaning map: a question placed",
    "Place a question on the map: it lands among the pages it is about, and the slider lights "
    "up everything related — here, food in Osaka and Kyoto.",
)

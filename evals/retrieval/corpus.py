"""Synthetic vault and labelled queries for measuring retrieval quality.

Queries come in two halves: tune on DEV, report on TEST. ``relevant`` lists acceptable notes, best
first; an empty list means the vault has no answer and good retrieval returns nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

APP = "github.com/acme/shop"
OTHER = "github.com/acme/billing"


@dataclass(frozen=True)
class Note:
    path: str
    title: str
    summary: str
    body: str
    tags: tuple[str, ...] = ()
    repo: str | None = None  # project-scoped when set
    relations: tuple[tuple[str, str], ...] = ()  # (type, target)


@dataclass(frozen=True)
class Query:
    text: str
    relevant: tuple[str, ...]
    kind: str
    section: str | None = None  # heading that answers the question
    directory: str = ""
    linked: tuple[str, ...] = ()  # notes to return as well because the answer builds on them


# An index note links to everything and answers nothing, so it must not crowd out real answers
_MAPPED = (
    "databases/sqlite-wal.md",
    "databases/postgres-indexes.md",
    "databases/postgres-pooling.md",
    "databases/redis-eviction.md",
    "python/packaging-uv.md",
    "python/asyncio-cancellation.md",
    "typescript/react-effects.md",
    "infra/runbook.md",
    "infra/docker-images.md",
    "security/session-cookies.md",
    "git/rebase-workflow.md",
    "testing/flaky-tests.md",
    "api/idempotency.md",
    "api/pagination.md",
)

NOTES = (
    Note(
        "databases/sqlite-wal.md",
        "SQLite WAL and locking",
        "Set busy_timeout before enabling WAL, and keep write transactions short.",
        "WAL lets readers continue while one writer commits. Without `busy_timeout` a second writer "
        "fails at once with `database is locked`. Use `BEGIN IMMEDIATE` for writes so the lock is "
        "taken up front.\n\nCheckpointing stalls when a reader stays open for hours.",
        ("sqlite", "concurrency"),
    ),
    Note(
        "databases/postgres-indexes.md",
        "Postgres index creation without downtime",
        "Create indexes with CONCURRENTLY and set lock_timeout in migrations.",
        "`CREATE INDEX CONCURRENTLY` cannot run inside a transaction block. A failed build leaves an "
        "INVALID index that must be dropped. Set `lock_timeout = '5s'` so a migration gives up "
        "instead of blocking every query behind it.",
        ("postgres", "migrations"),
        relations=(("depends_on", "infra/runbook.md"),),
    ),
    Note(
        "databases/postgres-pooling.md",
        "PgBouncer transaction pooling",
        "Prepared statements break under transaction pooling unless max_prepared_statements is set.",
        "In transaction mode a client may get a different server connection for each transaction. "
        "Session features such as advisory locks, `SET`, and LISTEN/NOTIFY stop working.",
        ("postgres", "pgbouncer"),
        relations=(("part_of", "infra/runbook.md"),),
    ),
    Note(
        "databases/redis-eviction.md",
        "Redis eviction policy for caches",
        "Use allkeys-lfu for pure caches and noeviction for queues.",
        "With `volatile-lru` and keys that have no expiry, Redis returns OOM errors on writes even "
        "though the data is disposable. Monitor `evicted_keys` after changing `maxmemory-policy`.",
        ("redis", "cache"),
    ),
    Note(
        "python/packaging-uv.md",
        "Python packaging with uv",
        "Use uv for every Python project; never pip install into the system interpreter.",
        "Run tools with `uv run`, add dependencies with `uv add`, and commit `uv.lock`. CI must use "
        "`uv sync --locked` so a stale lockfile fails the build.",
        ("python", "uv", "tooling"),
    ),
    Note(
        "python/asyncio-cancellation.md",
        "asyncio cancellation pitfalls",
        "Never swallow CancelledError; use TaskGroup instead of bare gather.",
        "`except Exception` does not catch `CancelledError`, but `except BaseException` does and "
        "makes a task uncancellable. `asyncio.gather` leaves siblings running after the first "
        "failure, while `TaskGroup` cancels them.",
        ("python", "asyncio"),
        relations=(("depends_on", "python/logging-structured.md"),),
    ),
    Note(
        "python/pydantic-settings.md",
        "Pydantic settings from environment",
        "BaseSettings reads env vars once at import; build it lazily for tests.",
        "Instantiate `AppSettings` inside a cached `get_settings()` function. Tests can then clear "
        "the cache with `get_settings.cache_clear()` after patching variables.",
        ("python", "pydantic", "testing"),
    ),
    Note(
        "python/logging-structured.md",
        "Structured logging conventions",
        "Log JSON with structlog and bind request_id at the middleware.",
        "Never format values into the event name. `log.info('order_paid', order_id=1)` can be "
        "queried, an f-string cannot. Secrets go through the `redact_processor`.",
        ("python", "logging", "observability"),
    ),
    Note(
        "typescript/react-effects.md",
        "React effects are for synchronization",
        "Derive state during render; use useEffect only to sync with external systems.",
        "Fetching in `useEffect` without cleanup causes races when props change quickly. Prefer the "
        "data library's `useQuery`, or abort with `AbortController`. `useLayoutEffect` blocks paint.",
        ("react", "typescript", "frontend"),
        relations=(("depends_on", "typescript/tsconfig-strict.md"),),
    ),
    Note(
        "typescript/tsconfig-strict.md",
        "TypeScript compiler strictness",
        "Enable strict and noUncheckedIndexedAccess in every new package.",
        "`noUncheckedIndexedAccess` adds undefined to index reads and finds real bugs. Turn on "
        "`verbatimModuleSyntax` so type imports are erased predictably.",
        ("typescript", "tooling"),
        relations=(("depends_on", "typescript/vitest-mocks.md"),),
    ),
    Note(
        "typescript/vitest-mocks.md",
        "Vitest module mocks",
        "vi.mock is hoisted; use vi.hoisted for variables it needs.",
        "Call `vi.resetModules()` between tests that import a module with top-level state. "
        "`mockReset` changed in v3 and now restores the original implementation.",
        ("typescript", "testing"),
    ),
    Note(
        "typescript/bundle-size.md",
        "Keeping the web bundle small",
        "Lazy-load charts and the editor; the main chunk must stay under 180 kB gzipped.",
        "Barrel files defeat tree shaking when a package lacks `sideEffects: false`. Check with "
        "`vite-bundle-visualizer` before merging a new dependency.",
        ("frontend", "performance"),
    ),
    Note(
        "infra/kubernetes-probes.md",
        "Kubernetes health probes",
        "Liveness must not check dependencies; readiness may.",
        "A liveness probe that queries the database restarts every pod during a database outage. Use "
        "`startupProbe` for slow boots instead of a long `initialDelaySeconds`.",
        ("kubernetes", "reliability"),
    ),
    Note(
        "infra/terraform-state.md",
        "Terraform state handling",
        "Keep state in S3 with native lockfiles; never edit it by hand.",
        "Use `terraform state mv` or `moved` blocks for refactors. A crashed apply leaves a lock that "
        "needs `terraform force-unlock` after you confirm nobody else is applying.",
        ("terraform", "aws"),
    ),
    Note(
        "infra/docker-images.md",
        "Small and reproducible Docker images",
        "Pin base images by digest and use multi-stage builds.",
        "Copy the lockfile before the source so the dependency layer stays cached. Run as a "
        "non-root user. `--mount=type=cache` speeds up package downloads.",
        ("docker", "ci"),
        relations=(("depends_on", "infra/github-actions.md"),),
    ),
    Note(
        "infra/github-actions.md",
        "GitHub Actions hardening",
        "Pin third-party actions by commit SHA and set permissions to read by default.",
        "`pull_request_target` runs with secrets on untrusted code; do not check out the PR head "
        "there. Use OIDC to get cloud credentials instead of long-lived keys.",
        ("ci", "security"),
    ),
    Note(
        "infra/runbook.md",
        "Production operations runbook",
        "What to do for the most common production incidents.",
        "Start in the incident channel and name one coordinator.\n\n"
        "## Certificate renewal\n\nThe ingress certificate is renewed by cert-manager. If the ACME "
        "challenge fails, delete the `CertificateRequest` and check the DNS zone delegation.\n\n"
        "## Queue backlog\n\nScale the consumers first. When the dead letter queue grows, replay "
        "with `scripts/replay_dlq.py --limit 500` and watch the error rate.\n\n"
        "## Disk full on the metrics node\n\nPrometheus retention is 15 days. Lower "
        "`storage.tsdb.retention.time`, restart, then expand the volume.\n\n"
        "## Failing over the database\n\nPromote the replica with `patronictl switchover`. Clients "
        "reconnect through the virtual address within thirty seconds.\n\n"
        "## Rotating leaked credentials\n\nRevoke first, then issue the new key, then search the "
        "audit log for use of the old one.",
        ("operations", "incident"),
    ),
    Note(
        "security/jwt-validation.md",
        "Validating JSON web tokens",
        "Pin the algorithm, and check issuer, audience and expiry.",
        "Never trust the `alg` header. Fetch signing keys from the JWKS endpoint, cache them, and "
        "refresh once on an unknown `kid`. Allow at most 60 seconds of clock skew.",
        ("security", "auth"),
    ),
    Note(
        "security/session-cookies.md",
        "Session cookie flags",
        "Use __Host- prefix, Secure, HttpOnly and SameSite=Lax.",
        "SameSite does not consider ports, so another local service on localhost still receives the "
        "cookie. State-changing endpoints also need an Origin check.",
        ("security", "auth", "web"),
        relations=(("related", "security/jwt-validation.md"),),
    ),
    Note(
        "security/dependency-updates.md",
        "Dependency update policy",
        "Wait seven days before adopting new releases, except for security fixes.",
        "Most malicious packages are pulled within days. Configure `minimumReleaseAge` in Renovate "
        "and group patch updates weekly.",
        ("security", "tooling", "ci"),
    ),
    Note(
        "git/commit-style.md",
        "Commit message style",
        "Conventional Commits, imperative mood, and explain why in the body.",
        "Keep the subject under 72 characters. Reference the issue in the footer. One logical change "
        "per commit so that a revert is safe.",
        ("git", "preferences"),
    ),
    Note(
        "git/rebase-workflow.md",
        "Rebasing shared branches",
        "Never force-push a branch others use; use --force-with-lease on your own.",
        "`git rerere` remembers conflict resolutions. After a bad rebase, find the old tip in "
        "`git reflog` and reset to it.",
        ("git",),
    ),
    Note(
        "preferences/communication.md",
        "How I like answers",
        "Lead with the conclusion, keep it short, and show the command that was run.",
        "No filler openings. If a check failed, say so with the output. Ask only when the decision is "
        "really mine to make.",
        ("preferences",),
    ),
    Note(
        "preferences/code-review.md",
        "Code review expectations",
        "Block on correctness and security, comment on style only if a linter cannot.",
        "Reviews within one working day. Suggest concrete replacements. Tests that cover the changed "
        "behaviour are required.",
        ("preferences", "review"),
    ),
    Note(
        "testing/flaky-tests.md",
        "Dealing with flaky tests",
        "Quarantine within a day, fix within a week, never add blind retries.",
        "Most flakes come from shared state, real time and network. Freeze the clock with "
        "`time-machine`, and wait on conditions rather than sleeping.",
        ("testing", "ci"),
        relations=(("related", "testing/property-based.md"),),
    ),
    Note(
        "testing/property-based.md",
        "Property-based testing",
        "Use Hypothesis for parsers and serializers; assert the round trip.",
        "Start with `decode(encode(x)) == x`. Commit the failing example as a normal test when a bug "
        "is found.",
        ("testing", "python"),
    ),
    Note(
        "api/pagination.md",
        "API pagination",
        "Use opaque cursors; offsets skip rows when data changes.",
        "Encode the sort key and id in the cursor. Return `next_cursor: null` on the last page. Cap "
        "`limit` at 200.",
        ("api", "design"),
    ),
    Note(
        "api/idempotency.md",
        "Idempotent write endpoints",
        "Require an Idempotency-Key header for payments and store the response for 24 hours.",
        "Insert the key with a unique constraint before doing the work. A duplicate request waits for "
        "the first one, then gets the stored response.",
        ("api", "payments", "reliability"),
        relations=(("depends_on", "api/retries-backoff.md"),),
    ),
    Note(
        "api/retries-backoff.md",
        "Retry policy for outgoing calls",
        "Exponential backoff with full jitter, at most four attempts, only for idempotent calls.",
        "Respect `Retry-After`. Add a circuit breaker when a dependency fails for more than 30 "
        "seconds, otherwise retries amplify the outage.",
        ("api", "reliability"),
    ),
    Note(
        "api/errors.md",
        "Error response format",
        "Return RFC 9457 problem details with a stable type URI.",
        "Clients branch on `type`, never on `detail`. Validation problems list each field under "
        "`errors`.",
        ("api", "design"),
    ),
    Note(
        "languages/cpp-build.md",
        "C++ build setup",
        "Use CMake presets, ccache and sanitizers in debug builds.",
        "Run the test suite once with `-fsanitize=address,undefined`. Mixing sanitizers with "
        "`_FORTIFY_SOURCE` gives false reports.",
        ("c++", "tooling"),
    ),
    Note(
        "languages/csharp-async.md",
        "C# async guidelines",
        "Avoid async void and pass CancellationToken everywhere.",
        "`ConfigureAwait(false)` matters in libraries only. Blocking with `.Result` deadlocks on a "
        "synchronization context.",
        ("c#", "dotnet"),
    ),
    Note(
        "languages/go-errors.md",
        "Go error handling",
        "Wrap with %w, compare with errors.Is, and handle an error once.",
        "Log or return, never both. Sentinel errors belong to the package that produces them.",
        ("go",),
    ),
    Note(
        "ml/embedding-prefixes.md",
        "Embedding model prefixes",
        "nomic-embed-text needs search_query and search_document prefixes.",
        "Without them similarity scores bunch together and recall drops. BGE models want an "
        "instruction on the query side only.",
        ("embeddings", "search"),
    ),
    Note(
        "shop/architecture.md",
        "Shop service architecture",
        "Orders are event-sourced; the read model is rebuilt from the orders stream.",
        "`OrderProjector` consumes the stream and writes to `order_summaries`. Never update that "
        "table by hand.\n\n## Checkout flow\n\nThe cart is priced by `PriceCalculator.quoteCart`, "
        "then reserved in the warehouse service. Reservations expire after ten minutes.\n\n"
        "## Email delivery\n\nReceipts are sent by the outbox worker, never inside the request.",
        ("architecture",),
        repo=APP,
    ),
    Note(
        "shop/deploy.md",
        "Deploying the shop",
        "Run migrations before the rollout and watch the canary for ten minutes.",
        "`make deploy ENV=staging` first. Rollback uses the previous image; schema changes must stay "
        "backwards compatible for one release.",
        ("deploy",),
        repo=APP,
        relations=(("depends_on", "databases/postgres-indexes.md"),),
    ),
    Note(
        "shop/feature-flags.md",
        "Feature flags in the shop",
        "Flags live in flags.yaml and must have an owner and a removal date.",
        "Use `isFlagEnabled(user, 'new-checkout')`. Evaluate once per request to avoid mixed "
        "behaviour on one page.",
        ("flags",),
        repo=APP,
    ),
    Note(
        "shop/local-setup-v1.md",
        "Local setup (old)",
        "Start the shop with docker compose and seed with make seed.",
        "Run `docker compose up`, wait for Postgres, then `make seed` to load demo data.",
        ("setup",),
        repo=APP,
    ),
    Note(
        "shop/local-setup-v2.md",
        "Local setup",
        "Start the shop with Tilt; compose files are gone.",
        "Install Tilt and run `tilt up`. Demo data loads automatically. The dashboard is on port "
        "10350.",
        ("setup",),
        repo=APP,
        relations=(("supersedes", "shop/local-setup-v1.md"),),
    ),
    Note(
        "billing/deploy.md",
        "Deploying billing",
        "Billing deploys only on weekdays and needs finance sign-off.",
        "Run migrations with `billingctl migrate`. The canary takes thirty minutes.",
        ("deploy",),
        repo=OTHER,
    ),
    Note(
        "billing/architecture.md",
        "Billing architecture",
        "Invoices are immutable; corrections are credit notes.",
        "`InvoiceRenderer` creates PDFs in a worker. Ledger entries are double entry.",
        ("architecture",),
        repo=OTHER,
    ),
    Note(
        "billing/local-setup.md",
        "Billing local setup",
        "Use the devcontainer; a real tax API key is not needed.",
        "The fake tax service listens on 9999 and is seeded by `billingctl seed`.",
        ("setup",),
        repo=OTHER,
    ),
    Note(
        "index.md",
        "Knowledge map",
        "Entry points into this vault by topic.",
        "Start here when browsing. Links only, no advice.",
        relations=tuple(("related", path) for path in _MAPPED),
    ),
)

_ALL = (
    # exact identifiers and symbols
    Query("busy_timeout", ("databases/sqlite-wal.md",), "identifier"),
    Query("noUncheckedIndexedAccess", ("typescript/tsconfig-strict.md",), "identifier"),
    Query("CancelledError swallowed", ("python/asyncio-cancellation.md",), "identifier"),
    Query("PriceCalculator", ("shop/architecture.md",), "identifier", section="Checkout flow"),
    Query("maxmemory-policy", ("databases/redis-eviction.md",), "identifier"),
    Query("--force-with-lease", ("git/rebase-workflow.md",), "identifier"),
    Query("C++ sanitizers", ("languages/cpp-build.md",), "identifier"),
    Query("C# deadlock", ("languages/csharp-async.md",), "identifier"),
    Query("get_settings cache_clear", ("python/pydantic-settings.md",), "identifier"),
    Query("pull_request_target", ("infra/github-actions.md",), "identifier"),
    # parts of identifiers
    Query("price calculator", ("shop/architecture.md",), "subtoken", section="Checkout flow"),
    Query("unchecked index access", ("typescript/tsconfig-strict.md",), "subtoken"),
    Query("minimum release age", ("security/dependency-updates.md",), "subtoken"),
    Query("abort controller fetch", ("typescript/react-effects.md",), "subtoken"),
    Query("order projector", ("shop/architecture.md",), "subtoken"),
    Query("startup probe slow boot", ("infra/kubernetes-probes.md",), "subtoken"),
    Query("configure await library", ("languages/csharp-async.md",), "subtoken"),
    Query("is flag enabled", ("shop/feature-flags.md",), "subtoken"),
    # short words that used to become prefixes
    Query("go errors", ("languages/go-errors.md",), "short"),
    Query("uv lock CI", ("python/packaging-uv.md",), "short"),
    Query("go wrap error", ("languages/go-errors.md",), "short"),
    Query("api limit", ("api/pagination.md",), "short"),
    # natural language with overlapping words
    Query("how do I add a postgres index without blocking queries", ("databases/postgres-indexes.md",), "natural"),
    Query("which cookie flags should the session use", ("security/session-cookies.md",), "natural"),
    Query("how should I format commit messages", ("git/commit-style.md",), "natural"),
    Query("how many times should a failed http call be retried", ("api/retries-backoff.md",), "natural"),
    Query("prepared statements with pgbouncer", ("databases/postgres-pooling.md",), "natural"),
    Query("should liveness probe check the database", ("infra/kubernetes-probes.md",), "natural"),
    Query("what is the policy for flaky tests", ("testing/flaky-tests.md",), "natural"),
    Query("deploy the shop", ("shop/deploy.md",), "natural"),
    Query("terraform lock left after crash", ("infra/terraform-state.md",), "natural"),
    Query("how to validate jwt audience", ("security/jwt-validation.md",), "natural"),
    # an answer inside a long note
    Query("replay dead letter queue", ("infra/runbook.md",), "section", section="Queue backlog"),
    Query("prometheus disk full", ("infra/runbook.md",), "section", section="Disk full on the metrics node"),
    Query("acme challenge fails", ("infra/runbook.md",), "section", section="Certificate renewal"),
    Query("promote replica switchover", ("infra/runbook.md",), "section", section="Failing over the database"),
    Query("when do cart reservations expire", ("shop/architecture.md",), "section", section="Checkout flow"),
    Query("who sends receipt emails", ("shop/architecture.md",), "section", section="Email delivery"),
    # paraphrases that share few words (embeddings)
    Query("two processes writing to the same db file at once", ("databases/sqlite-wal.md",), "paraphrase"),
    Query("prevent charging a customer twice", ("api/idempotency.md",), "paraphrase"),
    Query("avoid double submission of payments", ("api/idempotency.md",), "paraphrase"),
    Query("supply chain attack from a fresh npm release", ("security/dependency-updates.md",), "paraphrase"),
    Query("undo a rebase gone wrong", ("git/rebase-workflow.md",), "paraphrase"),
    Query("make the javascript download smaller", ("typescript/bundle-size.md",), "paraphrase"),
    Query("tone and length of replies", ("preferences/communication.md",), "paraphrase"),
    Query("api key was leaked what now", ("infra/runbook.md",), "paraphrase", section="Rotating leaked credentials"),
    # supersession: the current note must win
    Query("shop local setup", ("shop/local-setup-v2.md",), "superseded"),
    Query("docker compose seed demo data", ("shop/local-setup-v2.md",), "superseded"),
    # directory filter
    Query("testing", ("typescript/vitest-mocks.md",), "filter", directory="typescript"),
    Query("tooling", ("typescript/tsconfig-strict.md",), "filter", directory="typescript"),
    # nothing in the vault answers these
    Query("configure nginx gzip compression level", (), "none"),
    Query("swift ui navigation stack", (), "none"),
    Query("kafka partition rebalancing strategy", (), "none"),
    Query("how to center a div with flexbox", (), "none"),
    Query("graphql schema stitching", (), "none"),
    Query("rust borrow checker lifetime error", (), "none"),
    Query("elasticsearch shard allocation", (), "none"),
    Query("webpack module federation", (), "none"),
)

_LINKED = (
    Query("roll back the shop canary", ("shop/deploy.md",), "linked", linked=("databases/postgres-indexes.md",)),
    Query("idempotency key header", ("api/idempotency.md",), "linked", linked=("api/retries-backoff.md",)),
    Query("session cookie flags", ("security/session-cookies.md",), "linked", linked=("security/jwt-validation.md",)),
    Query("docker image layers", ("infra/docker-images.md",), "linked", linked=("infra/github-actions.md",)),
    Query("quarantine flaky tests", ("testing/flaky-tests.md",), "linked", linked=("testing/property-based.md",)),
    Query("task cancellation in asyncio", ("python/asyncio-cancellation.md",), "linked", linked=("python/logging-structured.md",)),
    # two notes on postgres both build on the same third note
    Query("postgres", ("databases/postgres-indexes.md", "databases/postgres-pooling.md"), "linked", linked=("infra/runbook.md",)),
    # the link is two steps away
    Query("abort controller in effects", ("typescript/react-effects.md",), "linked", linked=("typescript/vitest-mocks.md",)),
)

DEV = _ALL[::2] + _LINKED[::2]
TEST = _ALL[1::2] + _LINKED[1::2]

"""Shared fixtures: a mock ERP and a Copilot API wired together in memory."""

import copy
import os

import httpx
import pytest
from fastapi.testclient import TestClient

from copilot.api.app import create_app
from copilot.api.erp_client import ErpClient
from copilot.api.repository import Repository
from copilot.api.security import SecuritySettings, TokenService, hash_password
from copilot.api.webhooks import WebhookDispatcher
from copilot.data import generate_dataset
from mock_erp.app import create_app as create_erp_app

ERP_KEY = "test-erp-key"
ERP_HEADERS = {"X-API-Key": ERP_KEY}  # the mock ERP still uses an API key: it stands in for the customer's own system
JWT_SECRET = "test-jwt-secret-" + "0123456789abcdef" * 3
PASSWORD = "correct horse battery"
# One user per role. "approver" is the default caller in tests, because most existing tests need to commit.
ROLE_USERS = {"viewer": "vic", "planner": "pat", "approver": "ann"}
PUBLIC_HOST = lambda host: ["93.184.216.34"]  # noqa: E731  every webhook host resolves to a public address in tests
_PASSWORD_HASH = hash_password(PASSWORD)  # hashing is slow on purpose, so do it once, not per test


@pytest.fixture(autouse=True)
def _close_repositories(monkeypatch):
    """Every Repository a test opens is closed when the test ends. On PostgreSQL each one holds connections, and the
    role tests build hundreds of apps; without this the server runs out of connections ("too many clients")."""
    opened = []
    original = Repository.__init__

    def tracking(self, *args, **kwargs):
        original(self, *args, **kwargs)
        opened.append(self)

    monkeypatch.setattr(Repository, "__init__", tracking)
    yield
    for repo in opened:
        repo.close()


@pytest.fixture(scope="session")
def dataset():
    return generate_dataset(seed=42)


@pytest.fixture
def erp(dataset):
    return TestClient(create_erp_app(dataset=copy.deepcopy(dataset), api_key=ERP_KEY))


@pytest.fixture
def webhook_calls():
    """Records every webhook the API sends, and answers with whatever `status` says."""
    calls = {"requests": [], "status": 200}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["requests"].append(request)
        return httpx.Response(calls["status"])

    calls["transport"] = httpx.MockTransport(handler)
    return calls


def database_url_for_tests():
    """Set COPILOT_TEST_DATABASE_URL to run the API tests on PostgreSQL (scripts/test_on_postgres.sh does this)."""
    return os.environ.get("COPILOT_TEST_DATABASE_URL")


def fresh_repository():
    """An empty repository: in-memory SQLite, or the PostgreSQL test database wiped clean."""
    url = database_url_for_tests()
    if not url:
        return Repository()
    repo = Repository(url)
    repo.wipe()
    return repo


def restartable_target(tmp_path):
    """Something a test can open twice to simulate a restart: a SQLite file, or the (wiped) PostgreSQL test database."""
    url = database_url_for_tests()
    if not url:
        return str(tmp_path / "copilot.db")
    Repository(url).wipe()
    return url


def seed_users(repo):
    """The three role users (same password), created if the repository does not have them yet."""
    for role, name in ROLE_USERS.items():
        if repo.get_user(name) is None:
            repo.add_user(name, _PASSWORD_HASH, role)


def settings_for_tests(**overrides):
    """Security settings for tests: limits so high they never interfere, unless a test lowers one on purpose."""
    values = dict(jwt_secret=JWT_SECRET, ip_per_minute=100_000, login_per_minute=100_000, chat_per_minute=100_000)
    values.update(overrides)
    return SecuritySettings(**values)


def token_for(username, **kwargs):
    return TokenService(JWT_SECRET, **kwargs).issue(username)


def auth(role_or_name="approver"):
    """Authorization header for a seeded user, given a role name or a username."""
    return {"Authorization": f"Bearer {token_for(ROLE_USERS.get(role_or_name, role_or_name))}"}


@pytest.fixture
def make_api(erp, webhook_calls):
    """Build a Copilot API, logged in as the approver. Pass a Repository to share saved state between 'restarts'.

    `client.app` is the app itself: build TestClient(client.app, headers=auth("viewer")) for another caller."""

    def build(repository=None, llm=None, security=None, role="approver", resolver=None, incident_search=None, incident_llm=None):
        dispatcher = WebhookDispatcher(
            client=httpx.Client(transport=webhook_calls["transport"]), attempts=2, backoff_seconds=0
        )
        repo = repository or fresh_repository()
        seed_users(repo)
        app = create_app(
            erp_client=ErpClient(erp, ERP_KEY),
            repository=repo,
            dispatcher=dispatcher,
            llm=llm,
            security=security or settings_for_tests(),
            resolver=resolver or PUBLIC_HOST,
            incident_search=incident_search,
            incident_llm=incident_llm,
        )
        app.state.repo = repo
        return TestClient(app, headers=auth(role))

    return build


@pytest.fixture
def api(make_api):
    return make_api()


CHENNAI_CLOSURE = {"type": "PortClosure", "port": "Chennai", "start": "2027-01-04", "days": 20}

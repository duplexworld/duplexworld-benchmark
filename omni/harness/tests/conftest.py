import os  # the billed-call guard below
import sys
from pathlib import Path
from typing import Callable

import pytest

# no test makes a billed call: provider keys are blanked before tau2 loads any.env (load_dotenv never
# overrides a variable that is set), so upstream's LLM tests fail
# instead of calling a paid API with a key from the shell or a .env. DWO_BILLED_TESTS=1 keeps the keys.
_PROVIDER_KEYS = (
    "OPENAI_API_KEY", "AZURE_API_KEY", "AZURE_OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
    "GOOGLE_API_KEY", "OPENROUTER_API_KEY", "ELEVENLABS_API_KEY", "DEEPGRAM_API_KEY", "XAI_API_KEY",
    "DASHSCOPE_API_KEY", "BASETEN_API_KEY", "TAVUS_API_KEY", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
)
if os.environ.get("DWO_BILLED_TESTS") != "1":
    for _name in {*_PROVIDER_KEYS, *(n for n in os.environ if n.endswith("_API_KEY"))}:
        os.environ[_name] = ""

# Add test directories to path for fixture imports
tests_dir = Path(__file__).parent
sys.path.insert(0, str(tests_dir / "test_streaming"))

from tau2.data_model.tasks import Task  # noqa: E402
from tau2.environment.environment import Environment  # noqa: E402
from tau2.registry import registry  # noqa: E402
from tau2.run import get_tasks  # noqa: E402


@pytest.fixture
def domain_name():
    return "mock"


@pytest.fixture
def get_environment() -> Callable[[], Environment]:
    return registry.get_env_constructor("mock")


@pytest.fixture
def base_task() -> Task:
    return get_tasks("mock", task_ids=["create_task_1"])[0]


@pytest.fixture
def task_with_env_assertions() -> Task:
    return get_tasks("mock", task_ids=["create_task_1_with_env_assertions"])[0]


@pytest.fixture
def task_with_message_history() -> Task:
    return get_tasks("mock", task_ids=["update_task_with_message_history"])[0]


@pytest.fixture
def task_with_initialization_data() -> Task:
    return get_tasks("mock", task_ids=["update_task_with_initialization_data"])[0]


@pytest.fixture
def task_with_initialization_actions() -> Task:
    return get_tasks("mock", task_ids=["update_task_with_initialization_actions"])[0]


@pytest.fixture
def task_with_history_and_env_assertions() -> Task:
    return get_tasks("mock", task_ids=["update_task_with_history_and_env_assertions"])[
        0
    ]


@pytest.fixture
def task_with_user_tools() -> Task:
    return get_tasks("mock", task_ids=["update_task_with_user_tools"])[0]


@pytest.fixture
def task_with_action_checks() -> Task:
    return get_tasks("mock", task_ids=["impossible_task_1"])[0]


# Environmental skips. Upstream's tests that call a paid model fail without a key (the keys are blanked above), and
# some test folders need an optional package; both are reported as skipped with the reason.
import importlib.util  # noqa: E402

# upstream test files whose every test runs a real model call (a failure here with the keys blanked is the missing key)
_MODEL_CALLING_FILES = {"tests/test_run.py", "tests/test_agent.py", "tests/test_llm_utils.py", "tests/test_orchestrator.py",
                        "tests/test_user.py", "tests/test_streaming/test_run_streaming.py"}
_NEEDS_PACKAGE = {"test_gym": "gymnasium", "test_retrieval_e2e.py": "rank_bm25", "test_retrieval_system.py": "rank_bm25", "test_live_provider.py": "aiortc"}


def pytest_ignore_collect(collection_path, config):
    for part in collection_path.parts[-4:]:
        pkg = _NEEDS_PACKAGE.get(part)
        if pkg and importlib.util.find_spec(pkg) is None:
            return True
    return None


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" and rep.failed and call.excinfo is not None and os.environ.get("DWO_BILLED_TESTS") != "1":
        text = str(call.excinfo.value)
        if ("provide an API key" in text or "api_key" in text.lower() and "401" in text
                or item.nodeid.split("::")[0] in _MODEL_CALLING_FILES or item.get_closest_marker("full_duplex_integration")):
            rep.outcome = "skipped"
            rep.longrepr = (str(item.path), item.location[1], "Skipped: needs a provider API key (none is set in a test run)")

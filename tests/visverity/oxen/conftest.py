import pytest


@pytest.fixture(scope="module")
def oxen_test_user(tmp_path_factory):
    """Give real Oxen processes an isolated, configured user for one module.

    Opt in with ``pytestmark = pytest.mark.usefixtures("oxen_test_user")``, and
    list it explicitly in other module-scoped fixtures that spawn workers. Tests
    that expect a missing user configuration must not use it.
    """
    from oxen.user import config_user

    home = tmp_path_factory.mktemp("oxen_home")
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setenv("HOME", str(home))
        monkeypatch.setenv("USERPROFILE", str(home))
        monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
        config_user("Test User", "test@example.com")
        yield

import pytest


@pytest.fixture(autouse=True)
def _bridge_reset(nc_db):
    from nc.api import bridge as api_bridge
    from nc.bridge import prometheus
    prometheus.reset()
    api_bridge.reset_rate_limit()
    yield
    prometheus.reset()
    api_bridge.reset_rate_limit()


@pytest.fixture()
def set_settings(nc_db):
    from nc.settings import store

    def _set(**kw):
        store.update(kw)
    return _set

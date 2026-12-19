from app.main import app, health_check


def test_health_route_registered() -> None:
    routes = {getattr(route, "path", None) for route in app.routes}
    assert "/health" in routes


def test_health_returns_ok() -> None:
    assert health_check() == {"status": "ok"}

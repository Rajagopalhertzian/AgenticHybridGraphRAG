def test_health_import():
    from app.main import live
    assert live() == {"status": "alive"}

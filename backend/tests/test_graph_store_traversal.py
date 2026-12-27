from app.services import graph_store


class _Result:
    def __init__(self, rows=()):
        self.rows = rows

    def __iter__(self):
        return iter(self.rows)


class _Session:
    def __init__(self):
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, query, **params):
        self.calls.append((query, params))
        return _Result()


class _Driver:
    def __init__(self):
        self.session_obj = _Session()
        self.closed = False

    def session(self):
        return self.session_obj

    def close(self):
        self.closed = True


def test_graph_search_scopes_direct_and_expanded_queries(monkeypatch):
    driver = _Driver()
    monkeypatch.setattr(graph_store.GraphDatabase, "driver", lambda *args, **kwargs: driver)

    result = graph_store.graph_search(
        "workspace-safe", ["Acme", "MATCH (x) DETACH DELETE x"],
        limit=1000, document_ids=["doc-allowed"], depth=3,
    )

    assert result == []
    assert driver.closed is True
    assert len(driver.session_obj.calls) == 2
    direct_query, direct_params = driver.session_obj.calls[0]
    path_query, path_params = driver.session_obj.calls[1]

    assert "c.workspace_id=$ws" in direct_query
    assert "c.document_id IN $doc_ids" in direct_query
    assert direct_params["ws"] == "workspace-safe"
    assert direct_params["doc_ids"] == ["doc-allowed"]
    assert direct_params["limit"] == 50
    assert direct_params["names"] == ["acme", "match (x) detach delete x"]

    assert "*2..6" in path_query
    assert "all(node IN nodes(path) WHERE node.workspace_id=$ws)" in path_query
    assert "c.document_id IN $doc_ids" in path_query
    assert path_params["ws"] == "workspace-safe"
    assert path_params["doc_ids"] == ["doc-allowed"]
    assert path_params["limit"] == 50
    # Untrusted entity text stays in a parameter and cannot alter the query string.
    assert "DETACH DELETE" not in direct_query
    assert "DETACH DELETE" not in path_query


def test_graph_search_returns_empty_for_no_authorized_documents(monkeypatch):
    def unexpected_driver(*args, **kwargs):
        raise AssertionError("Graph DB must not be queried for an empty ACL scope")

    monkeypatch.setattr(graph_store.GraphDatabase, "driver", unexpected_driver)
    assert graph_store.graph_search("workspace-safe", ["Acme"], document_ids=[], depth=2) == []


def test_graph_search_depth_one_does_not_run_expansion(monkeypatch):
    driver = _Driver()
    monkeypatch.setattr(graph_store.GraphDatabase, "driver", lambda *args, **kwargs: driver)

    graph_store.graph_search("workspace-safe", ["Acme"], document_ids=["doc-1"], depth=1)

    assert len(driver.session_obj.calls) == 1
    assert "MATCH path=" not in driver.session_obj.calls[0][0]

"""Live Neo4j integration coverage for graph traversal and ACL boundaries.

CI supplies a disposable Neo4j service. Local runs opt in with
NEO4J_INTEGRATION_TESTS=1 and the standard NEO4J_* settings.
"""
import os
import uuid

import pytest

from app.core.config import settings
from app.services.graph_store import delete_document_claims, graph_search, store_claims

pytestmark = pytest.mark.skipif(
    os.getenv("NEO4J_INTEGRATION_TESTS") != "1",
    reason="requires an explicitly enabled live Neo4j integration database",
)


def test_live_traversal_enforces_workspace_and_document_acl():
    suffix = uuid.uuid4().hex
    workspace_id = f"it-ws-{suffix}"
    other_workspace_id = f"it-other-ws-{suffix}"
    allowed_doc = f"it-allowed-doc-{suffix}"
    restricted_doc = f"it-restricted-doc-{suffix}"
    other_doc = f"it-other-doc-{suffix}"

    assert settings.neo4j_uri.startswith(("bolt://", "neo4j://", "neo4j+s://"))

    from neo4j import GraphDatabase

    cleanup_driver = GraphDatabase.driver(
        settings.neo4j_uri,
        auth=(settings.neo4j_username, settings.neo4j_password),
    )
    try:
        # A two-claim chain is authorized; the third edge is restricted and
        # must not leak through expanded path results.
        assert store_claims(
            workspace_id,
            allowed_doc,
            f"chunk-a-{suffix}",
            [
                {"subject": "Alpha", "predicate": "KNOWS", "object": "Beta"},
                {"subject": "Beta", "predicate": "LEADS_TO", "object": "Gamma"},
            ],
        )[1] == 2
        assert store_claims(
            workspace_id,
            restricted_doc,
            f"chunk-r-{suffix}",
            [{"subject": "Beta", "predicate": "SECRET_LINK", "object": "Delta"}],
        )[1] == 1
        assert store_claims(
            other_workspace_id,
            other_doc,
            f"chunk-o-{suffix}",
            [{"subject": "Alpha", "predicate": "CROSSES_TENANT", "object": "Omega"}],
        )[1] == 1

        results = graph_search(
            workspace_id,
            ["Alpha"],
            document_ids=[allowed_doc],
            depth=3,
            limit=50,
        )

        triples = {
            (row["subject"], row["predicate"], row["object"], row["document_id"])
            for row in results
        }
        assert ("Alpha", "KNOWS", "Beta", allowed_doc) in triples
        assert ("Beta", "LEADS_TO", "Gamma", allowed_doc) in triples
        assert all(row[3] == allowed_doc for row in triples)
        assert not any(row[2] == "Delta" for row in triples)
        assert not any(row[1] == "CROSSES_TENANT" for row in triples)

        # Reusing a document identifier across workspaces must not make cleanup
        # in one workspace delete the other workspace's claims or entities.
        shared_doc = f"it-shared-doc-{suffix}"
        assert store_claims(
            workspace_id, shared_doc, f"chunk-shared-a-{suffix}",
            [{"subject": "Shared", "predicate": "OWNS", "object": "WorkspaceA"}],
        )[1] == 1
        assert store_claims(
            other_workspace_id, shared_doc, f"chunk-shared-b-{suffix}",
            [{"subject": "Shared", "predicate": "OWNS", "object": "WorkspaceB"}],
        )[1] == 1

        delete_document_claims(
            workspace_id, shared_doc, [f"chunk-shared-a-{suffix}"]
        )
        other_workspace_results = graph_search(
            other_workspace_id, ["Shared"], document_ids=[shared_doc], depth=1
        )
        assert any(
            row["object"] == "WorkspaceB" and row["document_id"] == shared_doc
            for row in other_workspace_results
        )
    finally:
        with cleanup_driver.session() as session:
            session.run(
                "MATCH (n) WHERE n.workspace_id IN $workspace_ids DETACH DELETE n",
                workspace_ids=[workspace_id, other_workspace_id],
            )
        cleanup_driver.close()

"""Tests for the did:indy admin routes."""

from unittest.mock import AsyncMock

import pytest
from acapy_agent.protocols.coordinate_mediation.v1_0.route_manager import (
    RouteManager,
)
from acapy_agent.storage.base import StorageNotFoundError
from did_indy.ledger import TaaAcceptance, TAAInfo

from acapy_did_indy import routes
from acapy_did_indy.registrar import IndyRegistrar
from acapy_did_indy.registry import IndyRegistry

TAA = {
    "aml": {"version": "1", "aml": {}, "amlContext": "c"},
    "taa": {"digest": "abc", "text": "terms", "version": "1"},
    "required": True,
}


class DidInfo:
    did = "did:indy:indicio:test:abc"


@pytest.fixture
def deps(profile):
    route_manager = AsyncMock(spec=RouteManager)
    route_manager.mediation_record_if_id.return_value = None
    registrar = AsyncMock(spec=IndyRegistrar)
    registrar.create_new_nym.return_value = DidInfo()
    registrar.from_public_nym.return_value = DidInfo()
    registry = AsyncMock(spec=IndyRegistry)
    for cls, obj in (
        (RouteManager, route_manager),
        (IndyRegistrar, registrar),
        (IndyRegistry, registry),
    ):
        profile.context.injector.bind_instance(cls, obj)
    return route_manager, registrar, registry


@pytest.mark.parametrize(
    ("path", "method"),
    [("/did/indy/new-did", "create_new_nym"), ("/did/indy/from-nym", "from_public_nym")],
)
async def test_create_did(admin_client, deps, path, method):
    route_manager, registrar, _ = deps
    client = await admin_client(routes.register)
    body = {"namespace": "indicio:test"}

    resp = await client.post(path, json=body)
    assert await resp.json() == {"did": DidInfo.did}

    resp = await client.post(path, json={**body, "mediation_id": "m", "didcomm": False})
    assert resp.status == 400

    getattr(registrar, method).side_effect = RuntimeError("fail")
    assert (await client.post(path, json=body)).status == 500

    route_manager.mediation_record_if_id.side_effect = StorageNotFoundError()
    assert (await client.post(path, json=body)).status == 404


async def test_namespaces(admin_client, deps):
    registry = deps[2]
    registry.get_namespaces.return_value = ["indicio:test"]
    client = await admin_client(routes.register)
    resp = await client.get("/did/indy/namespaces")
    assert await resp.json() == {"namespaces": ["indicio:test"]}
    registry.get_namespaces.side_effect = RuntimeError("fail")
    assert (await client.get("/did/indy/namespaces")).status == 500


async def test_taa_flow(admin_client, deps):
    registry = deps[2]
    registry.get_taa.return_value = TAAInfo.model_validate(TAA)
    registry.accept_taa.return_value = TaaAcceptance(
        taaDigest="abc", mechanism="on_file", time=10
    )
    client = await admin_client(routes.register)
    query = {"namespace": "indicio:test"}

    resp = await client.post("/did/indy/taa", json=query)
    assert (await resp.json())["accepted"] is False

    # The accept route reads "namespace" from the body, outside taa_info.
    body = {"taa_info": TAA, "mechanism": "on_file", **query}
    resp = await client.post("/did/indy/taa/accept", json=body)
    # The request schema does not declare "namespace"; the handler still sees it.
    assert resp.status == 200
    assert (await resp.json())["taa_acceptance"]["taaDigest"] == "abc"

    resp = await client.post("/did/indy/taa", json=query)
    assert (await resp.json())["accepted"] is True

    resp = await client.get("/did/indy/taa/acceptances")
    assert (await resp.json())["taa_acceptances"][0]["version"] == "1"


async def test_taa_errors(admin_client, deps, monkeypatch):
    registry = deps[2]
    client = await admin_client(routes.register)
    registry.get_taa.side_effect = RuntimeError("fail")
    resp = await client.post("/did/indy/taa", json={"namespace": "n"})
    assert resp.status == 500

    registry.accept_taa.return_value = None
    resp = await client.post("/did/indy/taa/accept", json={"taa_info": TAA})
    assert resp.status == 500

    monkeypatch.setattr(
        routes, "get_all_taa_acceptances", AsyncMock(side_effect=RuntimeError("x"))
    )
    assert (await client.get("/did/indy/taa/acceptances")).status == 500


@pytest.mark.parametrize("swagger", [{}, {"tags": [{"name": "did"}, {"name": "did-indy"}]}])
def test_post_process_routes(swagger):
    class App:
        _state = {"swagger_dict": swagger}

    routes.post_process_routes(App())
    assert sorted(t["name"] for t in swagger["tags"]) == ["did", "did-indy"]

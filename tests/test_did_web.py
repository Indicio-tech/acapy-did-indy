"""Tests for the did:web plugin and the DID web server."""

from unittest.mock import AsyncMock

import pytest
from acapy_agent.config.injection_context import InjectionContext
from acapy_agent.wallet.base import BaseWallet
from acapy_agent.wallet.did_method import DIDMethods
from aiohttp.test_utils import TestServer
from fastapi.testclient import TestClient

import acapy_did_web
from acapy_did_web import routes
from acapy_did_web.client import DidWebServerClient, DidWebServerClientError
from acapy_did_web.did import WEB
from did_web_server import app, storage


@pytest.fixture(autouse=True)
def clear_storage():
    storage.clear()


def test_server_put_and_get():
    client = TestClient(app)
    doc = {"id": "did:web:example.com:alice"}
    assert client.put("/did/alice", json=doc).status_code == 200
    assert client.get("/alice/did.json").json() == doc
    assert client.get("/bob/did.json").status_code == 404
    assert client.put("/did/alice", json=["not", "a", "dict"]).status_code == 422


async def test_client_put_did_ok_and_error():
    from aiohttp import web

    received = {}

    async def put(request):
        if request.match_info["name"] == "bad":
            return web.Response(status=500, text="boom")
        received.update(await request.json())
        return web.Response()

    server_app = web.Application()
    server_app.add_routes([web.put("/did/{name}", put)])
    async with TestServer(server_app) as server:
        client = DidWebServerClient(str(server.make_url("/")))
        await client.put_did("alice", {"id": "x"})
        assert received == {"id": "x"}
        with pytest.raises(DidWebServerClientError, match="boom"):
            await client.put_did("bad", {})


async def test_setup(monkeypatch):
    monkeypatch.delenv("DID_WEB_SERVER_URL", raising=False)
    context = InjectionContext()
    context.injector.bind_instance(DIDMethods, DIDMethods())
    with pytest.raises(ValueError):
        await acapy_did_web.setup(context)

    context = InjectionContext(
        settings={"plugin_config": {"acapy_did_web": {"server_base_url": "http://s"}}}
    )
    context.injector.bind_instance(DIDMethods, DIDMethods())
    await acapy_did_web.setup(context)
    assert context.inject(DidWebServerClient).base_url == "http://s"
    assert context.inject(DIDMethods).from_method("web") == WEB


@pytest.mark.parametrize(
    ("url", "did"),
    [
        ("example.com", "did:web:example.com"),
        ("https://example.com:8000/a/b/did.json", "did:web:example.com%3A8000:a:b"),
        ("https://example.com/.well-known/did.json", "did:web:example.com"),
    ],
)
def test_url_to_did_web(url, did):
    assert routes.url_to_did_web(url) == did


async def test_create_did_web_routes(profile, admin_client):
    profile.context.injector.inject(DIDMethods).register(WEB)
    fake = AsyncMock(spec=DidWebServerClient)
    fake.base_url = "http://server.example"
    profile.context.injector.bind_instance(DidWebServerClient, fake)
    client = await admin_client(routes.register)

    resp = await client.post("/did/web/create", json={})
    assert resp.status == 400

    resp = await client.post(
        "/did/web/create", json={"name": "alice", "issue": True, "didcomm": True}
    )
    assert resp.status == 200
    did = (await resp.json())["did"]
    assert did == "did:web:server.example:alice"
    name, document = fake.put_did.await_args.args
    assert name == "alice"
    assert document["assertionMethod"] == [f"{did}#key-0"]

    resp = await client.post("/did/web/create", json={"url": "https://other.example"})
    assert (await resp.json())["did"] == "did:web:other.example"
    assert fake.put_did.await_count == 1

    async with profile.session() as session:
        wallet = session.inject(BaseWallet)
        assert (await wallet.get_local_did(did)).method.method_name == "web"


def test_post_process_routes():
    class App:
        _state = {"swagger_dict": {}}

    routes.post_process_routes(App())
    assert App._state["swagger_dict"]["tags"][0]["name"] == "did"

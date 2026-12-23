"""Tests for plugin setup, resolver, author dependencies and TAA storage."""

from unittest.mock import AsyncMock

import pytest
from acapy_agent.anoncreds.registry import AnonCredsRegistry
from acapy_agent.config.injection_context import InjectionContext
from acapy_agent.resolver.base import DIDNotFound, ResolverError
from acapy_agent.resolver.did_resolver import DIDResolver
from acapy_agent.wallet.base import BaseWallet
from acapy_agent.wallet.did_method import DIDMethods
from acapy_agent.wallet.key_type import ED25519
from did_indy.client.client import IndyDriverClient
from did_indy.driver.ledgers import Ledgers, UnknownNamespaceError
from did_indy.ledger import LedgerPool
from indy_vdr import VdrError, VdrErrorCode

import acapy_did_indy
from acapy_did_indy import resolver as resolver_module
from acapy_did_indy.author import AcapyAuthorDeps
from acapy_did_indy.models.taa_acceptance import TAAAcceptance
from acapy_did_indy.registry import IndyRegistry
from acapy_did_indy.resolver import IndyResolver
from acapy_did_indy.taa_storage import (
    get_all_taa_acceptances,
    get_taa_acceptance,
    save_taa_acceptance,
)

NAMESPACES = [
    {"namespace": "indicio:test", "genesis_transaction": "{}", "nym": "n", "did": "d"}
]


def settings(**plugin):
    return {"plugin_config": {"acapy_did_indy": plugin}}


def make_taa(version="1", mechanism="on_file"):
    return TAAAcceptance(
        namespace="indicio:test",
        text="terms",
        version=version,
        digest="abc",
        mechanism=mechanism,
        accepted_at=10,
    )


async def test_get_ledgers_from_driver():
    client = AsyncMock()
    client.get_namespaces.return_value = NAMESPACES
    ledgers = await acapy_did_indy.get_ledgers({}, client)
    assert list(ledgers.ledgers) == ["indicio:test"]


async def test_get_ledgers_driver_down(monkeypatch):
    client = AsyncMock()
    client.get_namespaces.side_effect = RuntimeError("down")
    with pytest.raises(acapy_did_indy.LedgerError):
        await acapy_did_indy.get_ledgers({}, client)
    with pytest.raises(acapy_did_indy.LedgerError):
        await acapy_did_indy.get_ledgers({"ledgers_from_driver": False}, client)

    fetch = AsyncMock(return_value="{}")
    monkeypatch.setattr(acapy_did_indy, "fetch_genesis_transactions", fetch)
    ledgers = await acapy_did_indy.get_ledgers(
        {"ledgers_from_driver": False, "ledgers": {"a": "http://g"}}, client
    )
    assert list(ledgers.ledgers) == ["a"]
    fetch.assert_awaited_once_with("http://g")


async def test_get_ledgers_driver_overrides_plugin():
    client = AsyncMock()
    client.get_namespaces.return_value = NAMESPACES
    ledgers = await acapy_did_indy.get_ledgers(
        {"ledgers_from_driver": False, "ledgers": {"other": "http://g"}}, client
    )
    assert list(ledgers.ledgers) == ["indicio:test"]


async def test_setup_early_returns(monkeypatch):
    await acapy_did_indy.setup(InjectionContext())

    context = InjectionContext()
    context.injector.bind_instance(AnonCredsRegistry, AnonCredsRegistry())
    await acapy_did_indy.setup(context)
    assert context.inject_or(IndyDriverClient) is None

    context = InjectionContext(settings=settings(api_key="k"))
    context.injector.bind_instance(AnonCredsRegistry, AnonCredsRegistry())
    monkeypatch.setattr(
        acapy_did_indy,
        "get_ledgers",
        AsyncMock(side_effect=acapy_did_indy.LedgerError("no")),
    )
    await acapy_did_indy.setup(context)
    assert context.inject_or(Ledgers) is None


async def test_setup_registers(monkeypatch):
    class Default:
        async def supports(self, identifier):
            return True

    anoncreds = AnonCredsRegistry()
    anoncreds.registrars.append(Default())
    anoncreds.resolvers.append(Default())
    context = InjectionContext(settings=settings(api_key="k"))
    context.injector.bind_instance(AnonCredsRegistry, anoncreds)
    context.injector.bind_instance(DIDMethods, DIDMethods())
    context.injector.bind_instance(DIDResolver, DIDResolver())
    monkeypatch.setattr(
        acapy_did_indy, "get_ledgers", AsyncMock(return_value=Ledgers({}))
    )
    monkeypatch.setattr(IndyResolver, "setup", AsyncMock())
    await acapy_did_indy.setup(context)

    assert isinstance(context.inject(IndyRegistry), IndyRegistry)
    assert context.inject(DIDMethods).from_method("indy")
    assert not any(isinstance(r, Default) for r in anoncreds.resolvers)
    assert not any(isinstance(r, Default) for r in anoncreds.registrars)


async def test_resolver_setup(monkeypatch):
    created = []
    monkeypatch.setattr(
        resolver_module, "Resolver", lambda **kw: created.append(kw) or "resolver"
    )
    monkeypatch.setattr(resolver_module, "open_pool", AsyncMock(return_value="pool"))

    context = InjectionContext(settings=settings(auto_ledger=True))
    context.injector.bind_instance(Ledgers, Ledgers({}))
    await IndyResolver().setup(context)
    assert created[-1] == {"autopilot": True}

    pool = LedgerPool(name="a", cache=None, genesis_transactions="{}")
    context = InjectionContext()
    context.injector.bind_instance(Ledgers, Ledgers({"a": pool}))
    resolver = IndyResolver()
    await resolver.setup(context)
    assert created[-1] == {"pool_map": {"a": "pool"}}
    assert resolver.resolver == "resolver"
    assert resolver.supported_did_regex is resolver_module.INDY_DID_PATTERN


async def test_resolver_resolve():
    resolver = IndyResolver()
    resolver._resolver = AsyncMock()
    resolver._resolver.resolve.return_value = {"didDocument": {"id": "d"}}
    assert await resolver._resolve(None, "d") == {"id": "d"}

    resolver._resolver.resolve.side_effect = VdrError(
        VdrErrorCode.RESOLVER, "Object not found"
    )
    with pytest.raises(DIDNotFound):
        await resolver._resolve(None, "d")

    resolver._resolver.resolve.side_effect = VdrError(VdrErrorCode.INPUT, "bad")
    with pytest.raises(ResolverError):
        await resolver._resolve(None, "d")


async def test_taa_storage(profile):
    async with profile.session() as session:
        assert await get_taa_acceptance(session, "indicio:test") is None

    await save_taa_acceptance(profile, make_taa())
    await save_taa_acceptance(profile, make_taa(mechanism="click"))

    async with profile.session() as session:
        record = await get_taa_acceptance(session, "indicio:test", "1")
    assert record.mechanism == "click"
    assert [r.version for r in await get_all_taa_acceptances(profile)] == ["1"]


async def test_author_deps(profile):
    profile.context.injector.bind_instance(DIDMethods, DIDMethods())
    cache_store = {}

    class Cache:
        async def get(self, key):
            return cache_store.get(key)

        async def set(self, key, value, ttl=None):
            cache_store[key] = value

    pool = LedgerPool(name="indicio:test", cache=Cache(), genesis_transactions="{}")
    profile.context.injector.bind_instance(Ledgers, Ledgers({"indicio:test": pool}))

    async with profile.session() as session:
        wallet = session.inject(BaseWallet)
        key = await wallet.create_key(ED25519, kid="did:x#verkey")
        deps = AcapyAuthorDeps(session)

        signer = await deps.get_signer("did:x")
        signature = await signer(b"message")
        assert await wallet.verify_message(b"message", signature, key.verkey, ED25519)

        assert await deps.get_pool("indicio:test") is pool
        with pytest.raises(UnknownNamespaceError):
            await deps.get_pool("missing")

        assert await deps.get_taa("indicio:test") is None
    await save_taa_acceptance(profile, make_taa())
    async with profile.session() as session:
        deps = AcapyAuthorDeps(session)
        assert (await deps.get_taa("indicio:test")).taaDigest == "abc"
        assert (await deps.get_taa("indicio:test")).taaDigest == "abc"  # cached

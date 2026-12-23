"""Tests for the did:indy registrar."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from acapy_agent.ledger.base import BaseLedger
from acapy_agent.protocols.coordinate_mediation.v1_0.route_manager import (
    RouteManager,
)
from acapy_agent.wallet.base import BaseWallet
from acapy_agent.wallet.did_method import SOV, DIDMethods
from acapy_agent.wallet.key_type import ED25519
from did_indy.author.author import Author

from acapy_did_indy.author import AcapyAuthorDeps
from acapy_did_indy.did import INDY
from acapy_did_indy.registrar import IndyRegistrar, IndyRegistrarError


@pytest.fixture
def services(profile):
    profile.context.settings.set_value("default_endpoint", "http://agent")
    route_manager = AsyncMock(spec=RouteManager)
    route_manager.routing_info.return_value = (["rk"], "http://mediator")
    author = MagicMock(spec=Author)
    author.client = MagicMock()
    author.client.create_nym = AsyncMock(
        side_effect=lambda **kw: SimpleNamespace(
            did=f"did:indy:{kw['namespace']}:{kw['nym']}"
        )
    )
    deps = AsyncMock(spec=AcapyAuthorDeps)
    deps.get_taa.return_value = None
    ledger = MagicMock(spec=BaseLedger)
    ledger.txn_submit = AsyncMock()

    ledger.__aenter__ = AsyncMock(return_value=ledger)
    ledger.__aexit__ = AsyncMock(return_value=False)
    for cls, obj in (
        (RouteManager, route_manager),
        (Author, author),
        (AcapyAuthorDeps, deps),
        (BaseLedger, ledger),
    ):
        profile.context.injector.bind_instance(cls, obj)
    return author, ledger


@pytest.mark.parametrize("ldp_vc", [True, False])
async def test_create_new_nym(profile, services, ldp_vc):
    author, _ = services
    profile.context.injector.inject(DIDMethods).register(INDY)
    info = await IndyRegistrar().create_new_nym(
        profile, "indicio:test", ldp_vc=ldp_vc, mediation_records=[object()]
    )
    assert info.did.startswith("did:indy:indicio:test:")
    content = json.loads(author.client.create_nym.await_args.kwargs["diddoc_content"])
    assert content["service"][0]["serviceEndpoint"] == "http://mediator"
    assert ("assertionMethod" in content) is ldp_vc
    async with profile.session() as session:
        stored = await session.inject(BaseWallet).get_local_did(info.did)
    assert stored.method == INDY


@pytest.mark.parametrize("ldp_vc", [True, False])
async def test_from_public_nym(profile, services, ldp_vc):
    _, ledger = services
    profile.context.injector.inject(DIDMethods).register(INDY)
    async with profile.session() as session:
        wallet = session.inject(BaseWallet)
        public = await wallet.create_public_did(SOV, ED25519)
    info = await IndyRegistrar().from_public_nym(
        profile, "indicio:test", None, ldp_vc=ldp_vc
    )
    assert info.did == f"did:indy:indicio:test:{public.did}"
    assert ledger.txn_submit.await_count == 2


async def test_registrar_errors(profile, services):
    registrar = IndyRegistrar()
    with pytest.raises(IndyRegistrarError):
        await registrar.from_public_nym(profile, "n", None)
    with pytest.raises(ValueError):
        await registrar.from_public_nym(
            profile, "n", None, didcomm=False, mediation_records=[object()]
        )
    with pytest.raises(ValueError):
        await registrar.create_new_nym(
            profile, "n", didcomm=False, mediation_records=[object()]
        )

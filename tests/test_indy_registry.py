"""Tests for the did:indy AnonCreds registry."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from acapy_agent.anoncreds.models.credential_definition import (
    CredDef,
    CredDefValue,
    CredDefValuePrimary,
)
from acapy_agent.anoncreds.models.revocation import (
    RevList,
    RevRegDef,
    RevRegDefValue,
)
from acapy_agent.anoncreds.models.schema import AnonCredsSchema
from did_indy.author.author import Author
from did_indy.client.client import IndyDriverClient
from did_indy.ledger import LedgerTransactionError, TAAInfo
from did_indy.resolver import Resolver

from acapy_did_indy.registry import IndyRegistry, IndyRegistryError

ISSUER = "did:indy:indicio:test:As728S9715ppSToDurKnvT"
SCHEMA = AnonCredsSchema(
    issuer_id=ISSUER, attr_names=["name"], name="person", version="1.0"
)
CRED_DEF = CredDef(
    issuer_id=ISSUER,
    schema_id="schema-id",
    type="CL",
    tag="tag",
    value=CredDefValue(primary=CredDefValuePrimary("1", "1", {"name": "1"}, "1", "1")),
)
REV_REG_DEF = RevRegDef(
    issuer_id=ISSUER,
    type="CL_ACCUM",
    cred_def_id="cred-def-id",
    tag="tag",
    value=RevRegDefValue(
        public_keys={"accumKey": {"z": "1"}},
        max_cred_num=10,
        tails_location="http://tails",
        tails_hash="hash",
    ),
)
REV_LIST = RevList(
    issuer_id=ISSUER,
    rev_reg_def_id="rev-reg-id",
    revocation_list=[0, 0],
    current_accumulator="1",
    timestamp=1,
)


def dumped(value):
    """A stand-in for a pydantic model."""
    model = MagicMock()
    model.model_dump.return_value = value
    return model


def deref():
    result = SimpleNamespace(dereferencingMetadata={})
    result.contentMetadata = SimpleNamespace(
        nodeResponse=SimpleNamespace(result=dumped({"seqNo": 7}))
    )
    return result


@pytest.fixture
def services(profile):
    client = AsyncMock(spec=IndyDriverClient)
    resolver = AsyncMock(spec=Resolver)
    author = AsyncMock(spec=Author)
    for cls, obj in (
        (IndyDriverClient, client),
        (Resolver, resolver),
        (Author, author),
    ):
        profile.context.injector.bind_instance(cls, obj)
    return client, resolver, author


async def test_driver_passthrough(profile, services):
    client = services[0]
    registry = IndyRegistry()
    await registry.setup(profile.context)
    assert registry.supported_identifiers_regex.match(ISSUER)

    client.get_namespaces.return_value = ["ns"]
    assert await registry.get_namespaces(profile) == ["ns"]
    client.get_taa.return_value = "taa"
    assert await registry.get_taa(profile, "ns") == "taa"

    client.accept_taa.return_value = "accepted"
    taa = {
        "aml": {"version": "1", "aml": {}, "amlContext": "c"},
        "taa": {"digest": "abc", "text": "t", "version": "1"},
        "required": True,
    }
    assert await registry.accept_taa(profile, taa) == "accepted"
    client.accept_taa.assert_awaited_once_with(TAAInfo.model_validate(taa), "on_file")


async def test_reads(profile, services):
    resolver = services[1]
    registry = IndyRegistry()

    resolver.get_schema.return_value = (dumped(SCHEMA.serialize()), deref())
    assert (await registry.get_schema(profile, "s")).schema.name == "person"
    info = await registry.get_schema_info_by_id(profile, "s")
    assert info.version == "1.0"

    resolver.get_cred_def.return_value = (dumped(CRED_DEF.serialize()), deref())
    result = await registry.get_credential_definition(profile, "c")
    assert result.credential_definition.tag == "tag"

    resolver.get_rev_reg_def.return_value = (dumped(REV_REG_DEF.serialize()), deref())
    result = await registry.get_revocation_registry_definition(profile, "r")
    assert result.revocation_registry.value.max_cred_num == 10

    resolver.get_rev_status_list.return_value = dumped(REV_LIST.serialize())
    result = await registry.get_revocation_list(profile, "r")
    assert result.revocation_list.revocation_list == [0, 0]


@pytest.mark.parametrize(
    ("lookup", "method"),
    [
        ("get_schema", "get_schema"),
        ("get_cred_def", "get_credential_definition"),
        ("get_rev_reg_def", "get_revocation_registry_definition"),
    ],
)
async def test_read_errors(profile, services, lookup, method):
    getattr(services[1], lookup).side_effect = LedgerTransactionError("nope")
    with pytest.raises(IndyRegistryError):
        await getattr(IndyRegistry(), method)(profile, "id")


async def test_register_schema(profile, services):
    author = services[2]
    metadata = dumped({"txn": 1})
    metadata.txn.data.data.name = "person"
    metadata.txn.data.data.version = "1.0"
    metadata.txn.data.data.attr_names = ["name"]
    author.register_schema.return_value = SimpleNamespace(
        schema_id=f"{ISSUER}/anoncreds/v0/SCHEMA/1",
        registration_metadata=metadata,
        schema_metadata=dumped({}),
    )
    result = await IndyRegistry().register_schema(profile, SCHEMA)
    assert result.schema_state.schema_id.endswith("/SCHEMA/1")


async def test_register_cred_def_and_revocation(profile, services, monkeypatch):
    # The fixture accumulator key is not a real curve point, so skip conversion.
    monkeypatch.setattr(RevRegDef, "to_native", lambda self: "native-def")
    monkeypatch.setattr(RevList, "to_native", lambda self: "native-list")
    author = services[2]
    registry = IndyRegistry()
    author.register_cred_def.return_value = SimpleNamespace(
        cred_def_id="cd",
        registration_metadata=dumped({}),
        cred_def_metadata=dumped({}),
    )
    schema = SimpleNamespace(schema_metadata={"seqNo": 7})
    result = await registry.register_credential_definition(profile, schema, CRED_DEF)
    assert result.credential_definition_state.credential_definition_id == "cd"

    author.register_rev_reg_def.return_value = SimpleNamespace(
        rev_reg_def_id="rr",
        registration_metadata=dumped({}),
        rev_reg_def_metadata=dumped({}),
    )
    result = await registry.register_revocation_registry_definition(
        profile, REV_REG_DEF
    )
    state = result.revocation_registry_definition_state
    assert state.revocation_registry_definition_id == "rr"

    listed = SimpleNamespace(
        registration_metadata=dumped({}), rev_status_list_metadata=dumped({})
    )
    author.register_rev_status_list.return_value = listed
    result = await registry.register_revocation_list(profile, REV_REG_DEF, REV_LIST)
    assert result.revocation_list_state.state == "finished"

    author.update_rev_status_list.return_value = listed
    result = await registry.update_revocation_list(
        profile, REV_REG_DEF, REV_LIST, REV_LIST, [1]
    )
    assert result.revocation_list_state.revocation_list is REV_LIST
    assert author.update_rev_status_list.await_args.kwargs["revoked"] == [1]

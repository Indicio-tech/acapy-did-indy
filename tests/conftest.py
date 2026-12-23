"""Shared fixtures."""

import importlib
import sys

import pytest_asyncio
from acapy_agent.utils.testing import create_test_profile
from acapy_agent.wallet.did_method import DIDMethods
from acapy_agent.wallet.key_type import KeyTypes
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from acapy_agent.admin.request_context import AdminRequestContext

# acapy_did_web still imports the pre-rename "aries_cloudagent" package, which is
# not a dependency. Alias the modules it uses to their acapy_agent equivalents.
for _name in (
    "",
    ".admin",
    ".admin.request_context",
    ".config",
    ".config.injection_context",
    ".messaging",
    ".messaging.models",
    ".messaging.models.openapi",
    ".utils",
    ".utils.multiformats",
    ".wallet",
    ".wallet.base",
    ".wallet.did_info",
    ".wallet.did_method",
    ".wallet.key_type",
):
    sys.modules[f"aries_cloudagent{_name}"] = importlib.import_module(
        f"acapy_agent{_name}"
    )


@pytest_asyncio.fixture
async def profile():
    """In-memory askar profile."""
    profile = await create_test_profile(
        settings={
            "wallet.type": "askar-anoncreds",
            "admin.admin_insecure_mode": True,
        }
    )
    profile.context.injector.bind_instance(KeyTypes, KeyTypes())
    profile.context.injector.bind_instance(DIDMethods, DIDMethods())
    yield profile
    await profile.close()


@pytest_asyncio.fixture
async def admin_client(profile):
    """Factory for an aiohttp client with an ACA-Py admin context."""
    clients = []

    async def _make(register):
        @web.middleware
        async def context_middleware(request, handler):
            request["context"] = AdminRequestContext(profile)
            return await handler(request)

        app = web.Application(middlewares=[context_middleware])
        await register(app)
        client = TestClient(TestServer(app))
        await client.start_server()
        clients.append(client)
        return client

    yield _make
    for client in clients:
        await client.close()

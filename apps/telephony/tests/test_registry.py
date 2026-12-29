"""Tests for telephony registry creator maps."""

from __future__ import annotations

import pytest

from apps.telephony.registry import (
    ANSWER_XML_BUILDERS,
    CLIENT_CREATORS,
    FRAME_SERIALIZER_FACTORIES,
    TELEPHONY_CONFIGS,
    build_config,
    create_client,
    defers_call_log_to_stream,
    get_answer_xml_builder,
    get_campaign_hooks,
    get_client_class,
    get_client_creator,
    get_frame_serializer_factory,
    load_frame_serializers,
    load_providers,
    registered_providers,
)
from apps.telephony.providers.go2market.config import Go2MarketConfig
from apps.telephony.providers.go2market import Go2MarketClient
from apps.telephony.providers.plivo.config import PlivoConfig
from apps.telephony.providers.vobiz.config import VobizConfig
from apps.telephony.providers.vi.config import ViConfig
from apps.telephony.providers.vobiz import VobizClient
from apps.telephony.providers.plivo import PlivoClient
from apps.telephony.providers.vi import ViClient

_DNI = "+919876543210"
_FLOW = "test-flow"
_DNI_FLOWS = f'[{{"dni":"{_DNI}","flow_id":"{_FLOW}"}}]'


@pytest.fixture(autouse=True)
def _ensure_providers_loaded() -> None:
    load_providers()


def test_registered_providers_include_vobiz_plivo_vi_and_go2market() -> None:
    assert registered_providers() == frozenset(
        {"vobiz", "plivo", "vi", "go2market"}
    )


@pytest.mark.parametrize("provider", ["vobiz", "plivo", "vi", "go2market"])
def test_each_provider_has_config_client_and_xml(provider: str) -> None:
    assert provider in TELEPHONY_CONFIGS
    assert provider in CLIENT_CREATORS
    assert provider in ANSWER_XML_BUILDERS


@pytest.mark.parametrize("provider", ["vobiz", "plivo", "vi", "go2market"])
def test_each_provider_has_frame_serializer_after_lazy_load(provider: str) -> None:
    load_frame_serializers()
    assert provider in FRAME_SERIALIZER_FACTORIES


def test_get_client_creator_unknown_provider() -> None:
    with pytest.raises(ValueError, match="Unsupported telephony provider"):
        get_client_creator("twilio")


def test_campaign_hooks_are_provider_owned() -> None:
    hooks = get_campaign_hooks("vi")
    assert hooks is not None
    assert hooks.INGEST_PACKET_SIZE == 100_000
    assert get_campaign_hooks("vobiz") is None
    assert get_campaign_hooks("unknown") is None


def test_defers_call_log_to_stream_is_client_capability() -> None:
    assert get_client_class("vi") is ViClient
    assert defers_call_log_to_stream("vi") is True
    assert defers_call_log_to_stream("vobiz") is False
    assert defers_call_log_to_stream("plivo") is False
    assert defers_call_log_to_stream("unknown") is False


def test_get_answer_xml_builder_unknown_provider() -> None:
    with pytest.raises(ValueError, match="Unsupported telephony provider for XML"):
        get_answer_xml_builder("twilio")


def test_get_frame_serializer_factory_unknown_provider() -> None:
    with pytest.raises(ValueError, match="Unsupported telephony provider for serializer"):
        get_frame_serializer_factory("twilio")


def test_create_client_from_registered_creators() -> None:
    vobiz = create_client(VobizConfig(auth_id="id", auth_token="tok"))
    assert isinstance(vobiz, VobizClient)

    plivo = create_client(
        PlivoConfig(
            auth_id="id",
            auth_token="tok",
            base_url="https://api.plivo.com/v1/",
        )
    )
    assert isinstance(plivo, PlivoClient)

    vi = create_client(
        ViConfig(auth_id="user", auth_token="pass", dni_flows=_DNI_FLOWS)
    )
    assert isinstance(vi, ViClient)
    assert vi.dni_flows == [{"dni": _DNI, "flow_id": _FLOW}]

    g2m = create_client(
        Go2MarketConfig(
            obd_profiles=(
                '[{"serviceno":"7971504853","ukey":"ukey","ivrtemplateid":"193"}]'
            ),
        )
    )
    assert isinstance(g2m, Go2MarketClient)
    assert g2m.ivrtemplateid == "193"
    assert g2m.serviceno == "7971504853"


def test_build_config_rejects_empty_provider() -> None:
    with pytest.raises(ValueError, match="provider id is required"):
        build_config("")

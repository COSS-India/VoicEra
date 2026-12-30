"""Tests for telephony provider schema catalog."""

from __future__ import annotations

import pytest

from apps.telephony import (
    Kind,
    PlivoClient,
    ViClient,
    VobizClient,
    all_provider_schemas,
    configuration_telephony,
    create_client,
    provider_schemas,
)
from apps.telephony.providers.plivo.config import PlivoConfig
from apps.telephony.providers.vobiz.config import VobizConfig
from apps.telephony.providers.vi.config import ViConfig
from apps.telephony.schema import DEFAULT_SERVICE_PROVIDERS

_DNI = "+919876543210"
_FLOW = "test-flow"
_DNI_FLOWS = f'[{{"dni":"{_DNI}","flow_id":"{_FLOW}"}}]'


def test_provider_schemas_keys():
    schemas = provider_schemas(Kind.TELEPHONY)
    assert set(schemas) == {"vobiz", "plivo", "vi", "go2market", "xlogix"}


def test_all_provider_schemas_shape():
    schemas = all_provider_schemas()
    assert set(schemas) == {"telephony"}
    assert "vobiz" in schemas["telephony"]
    assert "plivo" in schemas["telephony"]
    assert "vi" in schemas["telephony"]
    assert "go2market" in schemas["telephony"]


def test_vobiz_secrets_and_integration_models():
    schema = provider_schemas()["vobiz"]
    assert schema["provider"] == "vobiz"
    assert schema["name"] == "Vobiz"
    assert set(schema["secrets"]) == {"auth_id", "auth_token"}
    fields = schema["fields"]
    assert fields["auth_id"]["secret"] is True
    assert fields["auth_id"]["integration_model"] == "VobizAuthId"
    assert fields["auth_token"]["integration_model"] == "VobizAuthToken"
    assert "input_mode" not in fields["auth_id"]
    assert fields["base_url"]["default"] == "https://api.vobiz.ai/api/v1"
    assert fields["base_url"]["input_mode"] == "both"
    assert "kind" not in fields
    assert "provider" not in fields
    assert "name" not in fields


def test_plivo_secrets_and_integration_models():
    schema = provider_schemas()["plivo"]
    assert schema["name"] == "Plivo"
    assert set(schema["secrets"]) == {"auth_id", "auth_token"}
    fields = schema["fields"]
    assert fields["auth_id"]["integration_model"] == "PlivoAuthId"
    assert fields["auth_token"]["integration_model"] == "PlivoAuthToken"
    assert fields["base_url"]["default"] == "https://api.plivo.com/v1"


def test_vi_secrets_and_dni_flow_fields():
    schema = provider_schemas()["vi"]
    assert schema["name"] == "Vodafone Idea"
    assert set(schema["secrets"]) == {"auth_id", "auth_token", "dni_flows"}
    fields = schema["fields"]
    assert fields["auth_id"]["integration_model"] == "ViAuthId"
    assert fields["auth_token"]["integration_model"] == "ViAuthToken"
    assert fields["dni_flows"]["secret"] is True
    assert fields["dni_flows"]["integration_model"] == "ViDniFlows"
    assert fields["dni_flows"]["pair_fields"][0]["key"] == "dni"
    assert fields["dni_flows"]["pair_fields"][0]["normalize"] == "e164"
    assert fields["dni_flows"]["pair_fields"][0]["placeholder"] == "+919876543210"
    assert fields["dni_flows"]["pair_fields"][1]["key"] == "flow_id"


def test_catalog_omits_schema_noise():
    for provider, schema in provider_schemas().items():
        assert "$defs" not in schema, provider
        assert "$ref" not in schema, provider
        assert "properties" not in schema, provider
        assert "fields" in schema, provider
        assert "secrets" in schema, provider
        blob = str(schema)
        assert "allow_custom_input" not in blob, provider


def test_go2market_secrets_and_integration_models():
    schema = provider_schemas()["go2market"]
    assert schema["name"] == "Go To Market"
    assert schema["secrets"] == ["obd_profiles"]
    fields = schema["fields"]
    assert fields["obd_profiles"]["secret"] is True
    assert fields["obd_profiles"]["integration_model"] == "Go2MarketObdProfiles"
    assert fields["obd_profiles"]["ui_label"] == "Go To Market profile"
    pair_keys = [f["key"] for f in fields["obd_profiles"]["pair_fields"]]
    assert pair_keys == ["serviceno", "ukey", "ivrtemplateid"]


def test_xlogix_secrets_and_integration_models():
    schema = provider_schemas()["xlogix"]
    assert schema["name"] == "xlogix"
    assert set(schema["secrets"]) == {"auth_id", "auth_token"}
    assert schema["fields"]["auth_id"]["integration_model"] == "XlogixAuthId"
    assert schema["fields"]["auth_token"]["integration_model"] == "XlogixAuthToken"
    assert "base_url" not in schema["required"]


def test_configuration_telephony_envelope():
    defaults = configuration_telephony()
    assert set(defaults["telephony"]) == {"vobiz", "plivo", "vi", "go2market", "xlogix"}
    assert defaults["default_providers"] == DEFAULT_SERVICE_PROVIDERS
    assert DEFAULT_SERVICE_PROVIDERS["telephony"] == "vobiz"


def test_unsupported_kind():
    with pytest.raises(ValueError, match="Unsupported kind"):
        provider_schemas("stt")  # type: ignore[arg-type]


def test_create_client_from_config():
    vobiz = create_client(
        VobizConfig(auth_id="id", auth_token="tok")
    )
    assert isinstance(vobiz, VobizClient)
    assert vobiz.base_url == "https://api.vobiz.ai/api/v1"

    plivo = create_client(
        PlivoConfig(
            auth_id="id",
            auth_token="tok",
            base_url="https://api.plivo.com/v1/",
        )
    )
    assert isinstance(plivo, PlivoClient)
    assert plivo.base_url == "https://api.plivo.com/v1"

    vi = create_client(
        ViConfig(auth_id="user", auth_token="pass", dni_flows=_DNI_FLOWS)
    )
    assert isinstance(vi, ViClient)


def test_list_providers_summary():
    from apps.telephony.schema import list_providers

    listed = list_providers()
    assert set(listed) == {"vobiz", "plivo", "vi", "go2market", "xlogix"}
    assert listed["vobiz"] == {"provider": "vobiz", "name": "Vobiz"}
    assert listed["vi"] == {"provider": "vi", "name": "Vodafone Idea"}
    assert "secrets" not in listed["vobiz"]
    assert "fields" not in listed["vobiz"]


def test_telephony_settings_and_auth_split():
    from apps.telephony.schema import UnknownProviderError, provider_auth, provider_settings

    settings = provider_settings("vobiz")
    assert set(settings["fields"]) == {"base_url"}
    assert "auth_id" not in settings["fields"]
    assert "secrets" not in settings

    auth = provider_auth("vobiz")
    assert set(auth["secrets"]) == {"auth_id", "auth_token"}
    assert set(auth["fields"]) == {"auth_id", "auth_token"}
    assert auth["fields"]["auth_id"]["integration_model"] == "VobizAuthId"

    vi_auth = provider_auth("vi")
    assert set(vi_auth["secrets"]) == {"auth_id", "auth_token", "dni_flows"}
    assert "dni_flows" in vi_auth["fields"]
    assert vi_auth["fields"]["dni_flows"]["pair_fields"][0]["key"] == "dni"

    with pytest.raises(UnknownProviderError):
        provider_auth("twilio")

import pytest

from enterprise_utils import tenancy


def test_parse_tenant_splits_team_and_env():
    t = tenancy.parse_tenant("lion_dev")
    assert (t.team, t.env, t.prefix, t.k8s_name) == ("lion", "dev", "lion_dev_", "lion-dev")


@pytest.mark.parametrize("bad", ["lion", "lion_qa", "Lion_dev", "li_on_dev", "_dev", "lion-dev"])
def test_parse_tenant_rejects_invalid_names(bad):
    with pytest.raises(tenancy.TenancyViolation):
        tenancy.parse_tenant(bad)


def test_prefixed_adds_tenant_prefix():
    assert tenancy.prefixed("dag1", "lion_dev") == "lion_dev_dag1"


def test_prefixed_keeps_already_prefixed_id():
    assert tenancy.prefixed("lion_dev_dag1", "lion_dev") == "lion_dev_dag1"


def test_prefixed_refuses_id_claiming_another_tenant():
    with pytest.raises(tenancy.TenancyViolation, match="claims tenant 'mvis_dev'"):
        tenancy.prefixed("mvis_dev_dag1", "lion_dev")


def test_tenant_of_reads_claimed_owner():
    assert tenancy.tenant_of("mvis_uat_oracle") == "mvis_uat"
    assert tenancy.tenant_of("oracle") is None


def test_require_owned_names_the_other_owner():
    with pytest.raises(tenancy.TenancyViolation, match="belongs to tenant 'mvis_dev'"):
        tenancy.require_owned("mvis_dev_pg", "lion_dev", "conn_id")


def test_load_tenants_reads_runtime_metadata():
    tenants = tenancy.load_tenants()
    assert tenants["mvis_dev"].notifications["email_recipients"] == ["mvis-alerts@company.com"]
    assert tenants["lion_dev"].team_vault_uri == "https://kvb3nlion01.vault.azure.net/"

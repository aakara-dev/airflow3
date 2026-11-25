"""Start/stop/deallocate/restart Azure VMs (e.g. on-demand edge nodes).

The tenant identity needs "Virtual Machine Contributor" on the VM, granted
outside this platform per use case.
"""

from __future__ import annotations

from typing import Any

from airflow.sdk import BaseOperator

from enterprise_utils.azure.identity import get_credential

ACTIONS = ("start", "power_off", "deallocate", "restart")
_ALIASES = {"stop": "power_off"}


def _compute(subscription_id: str):
    from azure.mgmt.compute import ComputeManagementClient

    return ComputeManagementClient(get_credential(), subscription_id)


def set_power_state(subscription_id: str, resource_group: str, vm_name: str, action: str) -> None:
    action = _ALIASES.get(action, action)
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}; expected one of {ACTIONS + tuple(_ALIASES)}")
    poller = getattr(_compute(subscription_id).virtual_machines, f"begin_{action}")(resource_group, vm_name)
    poller.result()


class AzureVmPowerOperator(BaseOperator):
    template_fields = ("resource_group", "vm_name", "action")

    def __init__(self, *, subscription_id: str, resource_group: str, vm_name: str, action: str, **kwargs):
        super().__init__(**kwargs)
        self.subscription_id = subscription_id
        self.resource_group = resource_group
        self.vm_name = vm_name
        self.action = action

    def execute(self, context: Any) -> None:
        set_power_state(self.subscription_id, self.resource_group, self.vm_name, self.action)

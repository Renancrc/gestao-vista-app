"""Testa collect_all com uma Graph simulada, incluindo uma coleta que falha."""

import httpx

from app.graph.client import GraphClient
from app.graph.collectors import collect_all

RESPONSES = {
    "/v1.0/deviceManagement/managedDevices": [{"id": "d1", "complianceState": "compliant"}],
    "/v1.0/deviceManagement/deviceCompliancePolicies": [{"id": "p1", "assignments": []}],
    "/v1.0/deviceManagement/deviceConfigurations": [],
    "/v1.0/users": [{"id": "u1", "accountEnabled": True}],
    "/v1.0/groups": [{"id": "g1"}, {"id": "g2"}],
    "/v1.0/groups/g1/members/microsoft.graph.user": [{"id": "u1"}],
    "/v1.0/groups/g2/members/microsoft.graph.user": [],
    "/v1.0/subscribedSkus": [{"skuId": "s1", "consumedUnits": 1, "prepaidUnits": {"enabled": 5}}],
    "/v1.0/deviceAppManagement/mobileApps": [
        {"id": "app-obrigatorio", "assignments": [{"intent": "required"}]},
        {"id": "app-disponivel", "assignments": [{"intent": "available"}]},
    ],
}

REPORT = {
    "TotalRowCount": 2,
    "Schema": [{"Column": "DeviceId"}, {"Column": "ApplicationId"}, {"Column": "InstallState"}],
    "Values": [["d1", "app-obrigatorio", "Installed"], ["d2", "app-obrigatorio", "Failed"]],
}


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/v1.0/auditLogs/signIns":
        # simula tenant sem Entra ID P1
        return httpx.Response(
            403, json={"error": {"code": "Authentication_RequestFromNonPremiumTenant"}}
        )
    if path == "/beta/deviceManagement/reports/getDeviceInstallStatusReport":
        assert request.method == "POST"
        assert b"app-obrigatorio" in request.content  # filtrou pelo app certo
        return httpx.Response(200, json=REPORT)
    return httpx.Response(200, json={"value": RESPONSES[path]})


def test_collect_all_reune_tudo_e_registra_erros_sem_parar():
    graph = GraphClient("token-falso", transport=httpx.MockTransport(handler))
    snap = collect_all(graph)

    assert len(snap.devices) == 1
    assert len(snap.users) == 1
    assert snap.group_members == {"g1": {"u1"}, "g2": set()}
    assert snap.skus[0]["skuId"] == "s1"
    # só o app com intenção "required" entra; o "available" é opcional para o usuário
    assert [a["id"] for a in snap.required_apps] == ["app-obrigatorio"]
    assert snap.app_install_status[1] == {
        "DeviceId": "d2",
        "ApplicationId": "app-obrigatorio",
        "InstallState": "Failed",
    }
    # a coleta de logins falhou, mas as outras continuaram
    assert list(snap.errors) == ["logins com falha"]
    assert "Authentication_RequestFromNonPremiumTenant" in snap.errors["logins com falha"]

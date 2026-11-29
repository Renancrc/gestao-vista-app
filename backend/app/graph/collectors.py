"""Coletas na Graph: cada função busca um tipo de dado e devolve só os campos usados.

Pedir só os campos necessários ($select) deixa a coleta mais rápida e evita
trazer dados pessoais que o painel não usa (minimização de dados, LGPD).
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.graph.client import GraphClient, GraphError


@dataclass
class Snapshot:
    """Foto do tenant num instante. No modo validação, vive só em memória."""

    collected_at: datetime
    devices: list[dict] = field(default_factory=list)
    compliance_policies: list[dict] = field(default_factory=list)
    configuration_profiles: list[dict] = field(default_factory=list)
    users: list[dict] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)
    group_members: dict[str, set[str]] = field(default_factory=dict)  # grupo -> usuários
    skus: list[dict] = field(default_factory=list)
    required_apps: list[dict] = field(default_factory=list)
    app_install_status: list[dict] = field(default_factory=list)  # 1 linha por app x dispositivo
    failed_signins: list[dict] = field(default_factory=list)
    errors: dict[str, str] = field(default_factory=dict)  # coleta -> erro


def collect_devices(graph: GraphClient) -> list[dict]:
    fields = (
        "id,operatingSystem,osVersion,complianceState,lastSyncDateTime,"
        "isEncrypted,managementAgent,ownerType"
    )
    return list(
        graph.list_all(
            "/v1.0/deviceManagement/managedDevices", {"$select": fields}, name="dispositivos"
        )
    )


def collect_compliance_policies(graph: GraphClient) -> list[dict]:
    return list(
        graph.list_all(
            "/v1.0/deviceManagement/deviceCompliancePolicies",
            {"$select": "id,displayName", "$expand": "assignments"},
            name="políticas de compliance",
        )
    )


def collect_configuration_profiles(graph: GraphClient) -> list[dict]:
    return list(
        graph.list_all(
            "/v1.0/deviceManagement/deviceConfigurations",
            {"$select": "id,displayName", "$expand": "assignments"},
            name="perfis de configuração",
        )
    )


def collect_users(graph: GraphClient) -> list[dict]:
    # signInActivity exige Entra ID P1 e AuditLog.Read.All
    return list(
        graph.list_all(
            "/v1.0/users",
            {"$select": "id,accountEnabled,userType,assignedLicenses,signInActivity"},
            name="usuários",
        )
    )


def collect_groups(graph: GraphClient) -> tuple[list[dict], dict[str, set[str]]]:
    groups = list(
        graph.list_all(
            "/v1.0/groups",
            {"$select": "id,displayName,securityEnabled,mailEnabled,groupTypes"},
            name="grupos",
        )
    )
    # $expand=members traz no máximo 20 membros; por isso uma chamada por grupo
    members: dict[str, set[str]] = {}
    for group in groups:
        members[group["id"]] = {
            m["id"]
            for m in graph.list_all(
                f"/v1.0/groups/{group['id']}/members/microsoft.graph.user",
                {"$select": "id"},
                name="membros dos grupos",
            )
        }
    return groups, members


def collect_skus(graph: GraphClient) -> list[dict]:
    return list(
        graph.list_all(
            "/v1.0/subscribedSkus",
            {"$select": "skuId,skuPartNumber,consumedUnits,prepaidUnits"},
            name="licenças",
        )
    )


def collect_required_apps(graph: GraphClient) -> list[dict]:
    """Apps atribuídos a algum grupo com intenção "required" (instalação obrigatória)."""
    apps = graph.list_all(
        "/v1.0/deviceAppManagement/mobileApps",
        {"$filter": "isAssigned eq true", "$select": "id,displayName", "$expand": "assignments"},
        name="apps atribuídos",
    )
    return [
        app
        for app in apps
        if any(a.get("intent") == "required" for a in app.get("assignments", []))
    ]


def collect_app_install_status(graph: GraphClient, apps: list[dict]) -> list[dict]:
    """Status de instalação de cada app obrigatório em cada dispositivo do grupo atribuído.

    Usa o relatório getDeviceInstallStatusReport (API beta: o endpoint antigo
    mobileApps/{id}/deviceStatuses foi descontinuado). Só as colunas necessárias:
    nada de nome de dispositivo ou de usuário.
    """
    rows: list[dict] = []
    for app in apps:
        rows.extend(
            graph.report_rows(
                "getDeviceInstallStatusReport",
                {
                    "select": ["DeviceId", "ApplicationId", "InstallState", "InstallStateDetail"],
                    "filter": f"(ApplicationId eq '{app['id']}')",
                },
                name="status de instalação",
            )
        )
    return rows


def collect_failed_signins(graph: GraphClient, lookback_days: int) -> list[dict]:
    # auditLogs/signIns exige Entra ID P1
    since = (datetime.now(UTC) - timedelta(days=lookback_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return list(
        graph.list_all(
            "/v1.0/auditLogs/signIns",
            {
                "$filter": f"createdDateTime ge {since} and status/errorCode ne 0",
                "$select": "userId,createdDateTime,status",
            },
            name="logins com falha",
        )
    )


def collect_all(graph: GraphClient, signin_lookback_days: int = 7) -> Snapshot:
    """Roda todas as coletas. Uma coleta que falha não impede as outras:
    o erro fica registrado no snapshot (ex.: 403 por falta de licença P1)."""
    snapshot = Snapshot(collected_at=datetime.now(UTC))

    def run(name: str, fn: Callable[[], object], apply: Callable[[object], None]) -> None:
        try:
            apply(fn())
        except GraphError as exc:
            snapshot.errors[name] = str(exc)

    run("dispositivos", lambda: collect_devices(graph), lambda r: setattr(snapshot, "devices", r))
    run(
        "políticas de compliance",
        lambda: collect_compliance_policies(graph),
        lambda r: setattr(snapshot, "compliance_policies", r),
    )
    run(
        "perfis de configuração",
        lambda: collect_configuration_profiles(graph),
        lambda r: setattr(snapshot, "configuration_profiles", r),
    )
    run("usuários", lambda: collect_users(graph), lambda r: setattr(snapshot, "users", r))

    def apply_groups(result: object) -> None:
        snapshot.groups, snapshot.group_members = result  # type: ignore[misc]

    run("grupos", lambda: collect_groups(graph), apply_groups)
    run("licenças", lambda: collect_skus(graph), lambda r: setattr(snapshot, "skus", r))
    run(
        "apps obrigatórios",
        lambda: collect_required_apps(graph),
        lambda r: setattr(snapshot, "required_apps", r),
    )
    if snapshot.required_apps:
        run(
            "status de instalação",
            lambda: collect_app_install_status(graph, snapshot.required_apps),
            lambda r: setattr(snapshot, "app_install_status", r),
        )
    run(
        "logins com falha",
        lambda: collect_failed_signins(graph, signin_lookback_days),
        lambda r: setattr(snapshot, "failed_signins", r),
    )
    return snapshot

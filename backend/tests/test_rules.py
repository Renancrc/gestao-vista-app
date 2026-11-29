"""Testes do motor de regras com um snapshot inventado (dados sintéticos)."""

from datetime import UTC, datetime

from app.graph.collectors import Snapshot
from app.rules import RuleSettings, evaluate

NOW = datetime(2026, 12, 1, tzinfo=UTC)


def snapshot() -> Snapshot:
    return Snapshot(
        collected_at=NOW,
        devices=[
            {
                "id": "d1",
                "operatingSystem": "Windows",
                "osVersion": "10.0.26100.100",
                "complianceState": "compliant",
                "isEncrypted": True,
                "lastSyncDateTime": "2026-11-30T10:00:00Z",
            },
            {
                "id": "d2",
                "operatingSystem": "Windows",
                "osVersion": "10.0.22631.4000",
                "complianceState": "noncompliant",
                "isEncrypted": False,
                "lastSyncDateTime": "2026-10-01T10:00:00Z",
            },
            {
                "id": "d3",
                "operatingSystem": "iOS",
                "osVersion": "18.1",
                "complianceState": "unknown",
                "isEncrypted": True,
                "lastSyncDateTime": "2026-11-29T10:00:00Z",
            },
        ],
        compliance_policies=[
            {"id": "p1", "assignments": [{"id": "a"}]},
            {"id": "p2", "assignments": []},
        ],
        configuration_profiles=[{"id": "c1", "assignments": []}],
        users=[
            {
                "id": "u1",
                "accountEnabled": True,
                "userType": "Member",
                "assignedLicenses": [{"skuId": "s"}],
            },
            {"id": "u2", "accountEnabled": True, "userType": "Member", "assignedLicenses": []},
            {"id": "u3", "accountEnabled": False, "userType": "Member", "assignedLicenses": []},
            {"id": "guest", "accountEnabled": True, "userType": "Guest", "assignedLicenses": []},
        ],
        groups=[{"id": f"g{i}"} for i in range(1, 5)],
        group_members={"g1": {"u1"}, "g2": {"u1"}, "g3": {"u1"}, "g4": set()},
        skus=[
            {"skuId": "ok", "consumedUnits": 3, "prepaidUnits": {"enabled": 10}},
            {"skuId": "estourada", "consumedUnits": 11, "prepaidUnits": {"enabled": 10}},
        ],
        failed_signins=[{"userId": "u2"}] * 5 + [{"userId": "u1"}] * 2,
        app_install_status=[
            {"DeviceId": "d1", "InstallState": "Installed"},
            {"DeviceId": "d2", "InstallState": "Failed"},
            {"DeviceId": "d2", "InstallState": "Pending install"},
            {"DeviceId": "d3", "InstallState": "Not Installed"},
        ],
    )


def by_key(cfg: RuleSettings | None = None) -> dict:
    return {i.key: i for i in evaluate(snapshot(), cfg or RuleSettings(), NOW)}


def test_indicadores_de_dispositivos():
    r = by_key()
    assert r["devices_total"].value == 3
    assert r["devices_noncompliant"].ids == ["d2"]
    assert r["devices_not_evaluated"].ids == ["d3"]
    assert r["devices_inactive"].ids == ["d2"]
    assert r["devices_not_encrypted"].ids == ["d2"]
    assert r["devices_windows_outdated"].ids == ["d2"]


def test_politicas_sem_atribuicao():
    r = by_key()
    assert r["compliance_policies_unassigned"].ids == ["p2"]
    assert r["configuration_profiles_unassigned"].ids == ["c1"]


def test_indicadores_de_identidade_ignoram_convidados_e_contas_desativadas():
    r = by_key()
    assert r["users_total"].ids == ["u1", "u2"]
    assert r["users_without_license"].ids == ["u2"]
    assert r["users_without_group"].ids == ["u2"]
    assert r["groups_empty"].ids == ["g4"]
    assert r["licenses_over_consumed"].ids == ["estourada"]
    assert r["users_failed_signins"].ids == ["u2"]


def test_parametros_mudam_o_resultado():
    r = by_key(RuleSettings(max_groups_per_user=2, inactive_days=90))
    assert r["users_many_groups"].ids == ["u1"]
    assert r["devices_inactive"].value == 0


def test_apps_obrigatorios_do_grupo():
    r = by_key()
    # d2 falhou em um app; não conta de novo como "não instalado"
    assert r["devices_required_app_failed"].ids == ["d2"]
    assert r["devices_required_app_missing"].ids == ["d3"]

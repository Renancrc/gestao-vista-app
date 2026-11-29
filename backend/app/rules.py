"""Motor de regras: transforma um snapshot nos indicadores do painel.

As regras são funções puras (recebem dados, devolvem números), sem chamar a
Graph nem o banco. Por isso dá para testar cada uma com dados inventados.
"""

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from app.graph.collectors import Snapshot


@dataclass
class Indicator:
    key: str
    category: str  # dispositivos | seguranca | entra_id
    label: str
    value: int
    # ids dos itens que caíram na regra (para a lista clicável do painel).
    # São ids internos da Microsoft, nunca nomes; não aparecem no relatório.
    ids: list[str] = field(default_factory=list, repr=False)


@dataclass
class RuleSettings:
    inactive_days: int = 30
    min_windows_version: str = "10.0.26100"
    max_groups_per_user: int = 5
    failed_signin_threshold: int = 5


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _version_tuple(version: str | None) -> tuple[int, ...]:
    parts = []
    for part in (version or "").split("."):
        if not part.isdigit():
            break
        parts.append(int(part))
    return tuple(parts)


def _indicator(key: str, category: str, label: str, ids: list[str]) -> Indicator:
    return Indicator(key=key, category=category, label=label, value=len(ids), ids=ids)


def device_indicators(s: Snapshot, cfg: RuleSettings, now: datetime) -> list[Indicator]:
    devices = s.devices
    limit = now - timedelta(days=cfg.inactive_days)
    min_win = _version_tuple(cfg.min_windows_version)

    def ids(predicate) -> list[str]:
        return [d["id"] for d in devices if predicate(d)]

    return [
        _indicator(
            "devices_total", "dispositivos", "Dispositivos gerenciados", ids(lambda d: True)
        ),
        _indicator(
            "devices_noncompliant",
            "dispositivos",
            "Fora de compliance",
            ids(lambda d: d.get("complianceState") in ("noncompliant", "inGracePeriod")),
        ),
        _indicator(
            "devices_not_evaluated",
            "dispositivos",
            "Sem avaliação de compliance (sem política ou não reportou)",
            ids(lambda d: d.get("complianceState") in ("unknown", "notApplicable", "error")),
        ),
        _indicator(
            "devices_inactive",
            "dispositivos",
            f"Sem sincronizar há {cfg.inactive_days} dias",
            ids(lambda d: (_parse_dt(d.get("lastSyncDateTime")) or now) < limit),
        ),
        _indicator(
            "devices_not_encrypted",
            "seguranca",
            "Sem criptografia de disco",
            ids(lambda d: d.get("isEncrypted") is False),
        ),
        _indicator(
            "devices_windows_outdated",
            "seguranca",
            f"Windows abaixo de {cfg.min_windows_version}",
            ids(
                lambda d: (
                    (d.get("operatingSystem") or "").lower() == "windows"
                    and _version_tuple(d.get("osVersion")) < min_win
                )
            ),
        ),
    ]


def policy_indicators(s: Snapshot) -> list[Indicator]:
    def unassigned(items: list[dict]) -> list[str]:
        return [p["id"] for p in items if not p.get("assignments")]

    return [
        _indicator(
            "compliance_policies_unassigned",
            "dispositivos",
            "Políticas de compliance sem atribuição",
            unassigned(s.compliance_policies),
        ),
        _indicator(
            "configuration_profiles_unassigned",
            "dispositivos",
            "Perfis de configuração sem atribuição",
            unassigned(s.configuration_profiles),
        ),
    ]


def _install_state(row: dict) -> str:
    """Normaliza o estado do relatório ("Failed", "Not installed", "Pending install"...)."""
    return str(row.get("InstallState", "")).replace(" ", "").lower()


FAILED_STATES = {"failed", "uninstallfailed", "error"}
NOT_INSTALLED_STATES = {"notinstalled", "pendinginstall", "pending", "unknown"}


def app_indicators(s: Snapshot) -> list[Indicator]:
    failed = sorted(
        {r["DeviceId"] for r in s.app_install_status if _install_state(r) in FAILED_STATES}
    )
    missing = sorted(
        {r["DeviceId"] for r in s.app_install_status if _install_state(r) in NOT_INSTALLED_STATES}
        - set(failed)
    )
    return [
        _indicator(
            "devices_required_app_failed",
            "dispositivos",
            "Com falha ao instalar app obrigatório do grupo",
            failed,
        ),
        _indicator(
            "devices_required_app_missing",
            "dispositivos",
            "App obrigatório do grupo ainda não instalado",
            missing,
        ),
    ]


def install_states_seen(s: Snapshot) -> Counter[str]:
    """Quais valores de InstallState o tenant devolveu (para ajustar as regras na validação)."""
    return Counter(str(r.get("InstallState")) for r in s.app_install_status)


def identity_indicators(s: Snapshot, cfg: RuleSettings) -> list[Indicator]:
    members = [u for u in s.users if u.get("userType", "Member") == "Member"]
    enabled = [u for u in members if u.get("accountEnabled", True)]

    groups_per_user: Counter[str] = Counter()
    for user_ids in s.group_members.values():
        groups_per_user.update(user_ids)

    failures: Counter[str] = Counter(f["userId"] for f in s.failed_signins if f.get("userId"))

    sku_over = [
        sku["skuId"]
        for sku in s.skus
        if sku.get("consumedUnits", 0) > (sku.get("prepaidUnits") or {}).get("enabled", 0)
    ]

    return [
        _indicator("users_total", "entra_id", "Usuários ativos", [u["id"] for u in enabled]),
        _indicator(
            "users_without_license",
            "entra_id",
            "Usuários ativos sem licença",
            [u["id"] for u in enabled if not u.get("assignedLicenses")],
        ),
        _indicator(
            "users_without_group",
            "entra_id",
            "Usuários ativos sem nenhum grupo",
            [u["id"] for u in enabled if groups_per_user[u["id"]] == 0],
        ),
        _indicator(
            "users_many_groups",
            "entra_id",
            f"Usuários em mais de {cfg.max_groups_per_user} grupos",
            [u["id"] for u in enabled if groups_per_user[u["id"]] > cfg.max_groups_per_user],
        ),
        _indicator(
            "groups_empty",
            "entra_id",
            "Grupos sem membros",
            [g["id"] for g in s.groups if not s.group_members.get(g["id"])],
        ),
        _indicator(
            "licenses_over_consumed",
            "entra_id",
            "Licenças com consumo acima do contratado",
            sku_over,
        ),
        _indicator(
            "users_failed_signins",
            "seguranca",
            f"Usuários com {cfg.failed_signin_threshold}+ logins com falha",
            [uid for uid, n in failures.items() if n >= cfg.failed_signin_threshold],
        ),
    ]


def evaluate(
    s: Snapshot, cfg: RuleSettings | None = None, now: datetime | None = None
) -> list[Indicator]:
    cfg = cfg or RuleSettings()
    now = now or datetime.now(UTC)
    return (
        device_indicators(s, cfg, now)
        + policy_indicators(s)
        + app_indicators(s)
        + identity_indicators(s, cfg)
    )

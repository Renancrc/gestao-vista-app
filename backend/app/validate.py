"""Validação da integração com um tenant real, sem gravar nenhum dado.

Uso (no terminal do Dev Container, dentro de backend/):
    uv run python -m app.validate

O comando:
1. faz login com a SUA conta (device code, no navegador);
2. roda todas as coletas na Graph;
3. aplica as regras e mostra só CONTAGENS, tempos e erros;
4. termina. Os dados existiam só na memória deste processo e somem com ele.

Nada é gravado em banco, arquivo ou log. Nenhum nome, e-mail ou id é impresso.
"""

import sys
import time

from app.config import get_settings
from app.graph.auth import AuthError, device_code_token
from app.graph.client import GraphClient
from app.graph.collectors import collect_all
from app.rules import RuleSettings, evaluate, install_states_seen


def main() -> int:
    settings = get_settings()
    if not settings.graph_tenant_id or not settings.graph_client_id:
        print("Configure GRAPH_TENANT_ID e GRAPH_CLIENT_ID no arquivo .env.")
        return 2
    if settings.data_mode != "validation":
        print("Este comando só roda com DATA_MODE=validation.")
        return 2

    print("== Login (device code) ==")
    try:
        token = device_code_token(settings.graph_tenant_id, settings.graph_client_id)
    except AuthError as exc:
        print(f"Falha no login: {exc}")
        return 1

    graph = GraphClient(token)
    print("\n== Coletas ==")
    started = time.perf_counter()
    try:
        snapshot = collect_all(graph, settings.signin_lookback_days)
    finally:
        graph.close()
    elapsed = time.perf_counter() - started

    print(f"{'coleta':<28}{'itens':>8}{'páginas':>9}{'chamadas':>10}{'429':>6}")
    for name, st in graph.stats.items():
        print(f"{name:<28}{st.items:>8}{st.pages:>9}{st.requests:>10}{st.throttled:>6}")
    print(f"tempo total: {elapsed:.1f}s")

    if snapshot.errors:
        print("\n== Coletas com erro ==")
        for name, error in snapshot.errors.items():
            print(f"- {name}: {error}")

    cfg = RuleSettings(
        inactive_days=settings.inactive_days,
        min_windows_version=settings.min_windows_version,
        max_groups_per_user=settings.max_groups_per_user,
        failed_signin_threshold=settings.failed_signin_threshold,
    )
    print("\n== Indicadores ==")
    for ind in evaluate(snapshot, cfg):
        print(f"[{ind.category:<12}] {ind.label:<62}{ind.value:>6}")

    states = install_states_seen(snapshot)
    if states:
        print("\n== Estados de instalação devolvidos pelo tenant (para conferir as regras) ==")
        for state, count in states.most_common():
            print(f"{state:<30}{count:>6}")

    print("\nFim. Nenhum dado foi gravado; a memória deste processo é descartada agora.")
    return 1 if snapshot.errors else 0


if __name__ == "__main__":
    sys.exit(main())

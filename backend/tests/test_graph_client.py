"""Testes do cliente da Graph contra uma Graph simulada (httpx.MockTransport).

Nenhum teste acessa a internet nem um tenant real.
"""

import httpx
import pytest

from app.graph.client import GraphClient, GraphError


def make_client(handler, **kwargs) -> GraphClient:
    return GraphClient(
        "token-falso", transport=httpx.MockTransport(handler), sleep=lambda _s: None, **kwargs
    )


def test_paginacao_segue_o_next_link():
    def handler(request: httpx.Request) -> httpx.Response:
        if "skiptoken" in str(request.url):
            return httpx.Response(200, json={"value": [{"id": "3"}]})
        next_link = "https://graph.microsoft.com/v1.0/users?$skiptoken=abc"
        return httpx.Response(
            200, json={"value": [{"id": "1"}, {"id": "2"}], "@odata.nextLink": next_link}
        )

    graph = make_client(handler)
    ids = [item["id"] for item in graph.list_all("/v1.0/users", name="usuarios")]

    assert ids == ["1", "2", "3"]
    assert graph.stats["usuarios"].pages == 2
    assert graph.stats["usuarios"].items == 3


def test_throttling_espera_e_tenta_de_novo():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"value": [{"id": "1"}]})

    graph = make_client(handler)
    assert len(list(graph.list_all("/v1.0/users", name="u"))) == 1
    assert graph.stats["u"].throttled == 1
    assert graph.stats["u"].requests == 2


def test_erro_da_graph_vira_excecao_com_codigo():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403, json={"error": {"code": "Authorization_RequestDenied", "message": "sem permissão"}}
        )

    graph = make_client(handler)
    with pytest.raises(GraphError) as exc:
        list(graph.list_all("/v1.0/auditLogs/signIns"))
    assert exc.value.status == 403
    assert exc.value.code == "Authorization_RequestDenied"


def test_desiste_depois_do_limite_de_tentativas():
    graph = make_client(lambda request: httpx.Response(429), max_retries=2)
    with pytest.raises(GraphError) as exc:
        list(graph.list_all("/v1.0/users"))
    assert exc.value.status == 429


def test_relatorio_do_intune_pagina_com_skip_e_monta_as_linhas():
    import json

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        schema = [{"Column": "DeviceId"}, {"Column": "InstallState"}]
        if body["skip"] == 0:
            return httpx.Response(
                200,
                json={
                    "TotalRowCount": 3,
                    "Schema": schema,
                    "Values": [["d1", "Installed"], ["d2", "Failed"]],
                },
            )
        return httpx.Response(
            200, json={"TotalRowCount": 3, "Schema": schema, "Values": [["d3", "Pending install"]]}
        )

    graph = make_client(handler)
    rows = list(
        graph.report_rows("getDeviceInstallStatusReport", {"filter": "x"}, name="r", page_size=2)
    )

    assert [r["DeviceId"] for r in rows] == ["d1", "d2", "d3"]
    assert rows[2]["InstallState"] == "Pending install"
    assert graph.stats["r"].pages == 2

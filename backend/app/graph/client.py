"""Cliente HTTP mínimo da Microsoft Graph.

Cuida de três coisas que toda integração com a Graph precisa:
- paginação: a Graph devolve no máximo N itens e um link (@odata.nextLink) para o resto;
- throttling: com muitas chamadas, a Graph responde 429 e diz quanto esperar (Retry-After);
- erros: transforma respostas de erro em uma exceção com o código da Graph.
"""

import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import httpx

GRAPH_URL = "https://graph.microsoft.com"


class GraphError(RuntimeError):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code


@dataclass
class CallStats:
    """Números de uma coleta, para o relatório (sem nenhum dado pessoal)."""

    requests: int = 0
    pages: int = 0
    throttled: int = 0
    items: int = 0


@dataclass
class GraphClient:
    token: str
    transport: httpx.BaseTransport | None = None  # os testes trocam por uma Graph simulada
    max_retries: int = 5
    sleep: Callable[[float], None] = time.sleep
    stats: dict[str, CallStats] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._http = httpx.Client(
            base_url=GRAPH_URL,
            headers={
                "Authorization": f"Bearer {self.token}",
                # necessário para filtros avançados ($count, $filter em alguns recursos)
                "ConsistencyLevel": "eventual",
            },
            timeout=60,
            transport=self.transport,
        )

    def close(self) -> None:
        self._http.close()

    def _request(
        self,
        method: str,
        url: str,
        stats: CallStats,
        params: dict | None = None,
        json: dict | None = None,
    ) -> dict:
        for attempt in range(self.max_retries + 1):
            stats.requests += 1
            response = self._http.request(method, url, params=params, json=json)
            if response.status_code == 429 and attempt < self.max_retries:
                stats.throttled += 1
                self.sleep(float(response.headers.get("Retry-After", 2**attempt)))
                continue
            if response.status_code >= 400:
                error = response.json().get("error", {}) if response.content else {}
                raise GraphError(
                    response.status_code,
                    error.get("code", "unknown"),
                    error.get("message", response.reason_phrase),
                )
            return response.json()
        raise GraphError(429, "TooManyRequests", "limite de tentativas atingido")

    def list_all(
        self, path: str, params: dict | None = None, name: str | None = None
    ) -> Iterator[dict]:
        """Percorre todas as páginas de uma coleção da Graph."""
        stats = self.stats.setdefault(name or path, CallStats())
        url: str | None = path
        while url:
            data = self._request("GET", url, stats, params=params)
            stats.pages += 1
            items = data.get("value", [])
            stats.items += len(items)
            yield from items
            # o nextLink já traz todos os parâmetros: não reenviar os originais
            url, params = data.get("@odata.nextLink"), None

    def report_rows(
        self, report: str, body: dict, name: str, page_size: int = 50
    ) -> Iterator[dict]:
        """Lê um relatório do Intune (POST /beta/deviceManagement/reports/...).

        Os relatórios respondem em formato de tabela ({"Schema": [...], "Values": [[...]]})
        e paginam com skip/top em vez de @odata.nextLink.
        """
        stats = self.stats.setdefault(name, CallStats())
        skip = 0
        while True:
            data = self._request(
                "POST",
                f"/beta/deviceManagement/reports/{report}",
                stats,
                json={**body, "skip": skip, "top": page_size},
            )
            stats.pages += 1
            columns = [c["Column"] for c in data.get("Schema", [])]
            rows = data.get("Values", [])
            stats.items += len(rows)
            for row in rows:
                yield dict(zip(columns, row, strict=False))
            skip += len(rows)
            if not rows or skip >= data.get("TotalRowCount", 0):
                break

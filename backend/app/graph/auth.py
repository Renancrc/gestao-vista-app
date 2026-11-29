"""Login na Microsoft com fluxo delegado (device code).

Por que delegado: o sistema usa a SUA conta e só enxerga o que você enxerga.
Não existe client secret nem certificado guardado em arquivo. O token fica só
na memória do processo e some quando o comando termina.
"""

from collections.abc import Callable

import msal

# Permissões somente leitura, pedidas no login (precisam de consentimento de admin)
SCOPES = [
    "https://graph.microsoft.com/DeviceManagementManagedDevices.Read.All",
    "https://graph.microsoft.com/DeviceManagementConfiguration.Read.All",
    "https://graph.microsoft.com/DeviceManagementApps.Read.All",
    "https://graph.microsoft.com/User.Read.All",
    "https://graph.microsoft.com/GroupMember.Read.All",
    "https://graph.microsoft.com/Organization.Read.All",
    "https://graph.microsoft.com/AuditLog.Read.All",
]


class AuthError(RuntimeError):
    """Falha no login (código expirado, consentimento negado, app inexistente...)."""


def device_code_token(
    tenant_id: str,
    client_id: str,
    show: Callable[[str], None] = print,
) -> str:
    """Faz o login por device code e devolve o access token.

    `show` recebe a mensagem com o código e o endereço microsoft.com/devicelogin.
    """
    app = msal.PublicClientApplication(
        client_id,
        authority=f"https://login.microsoftonline.com/{tenant_id}",
    )
    flow = app.initiate_device_flow(scopes=SCOPES)
    if "user_code" not in flow:
        raise AuthError(flow.get("error_description", "não foi possível iniciar o login"))

    show(flow["message"])
    result = app.acquire_token_by_device_flow(flow)  # espera você concluir no navegador

    if "access_token" not in result:
        raise AuthError(result.get("error_description", "login não concluído"))
    return result["access_token"]

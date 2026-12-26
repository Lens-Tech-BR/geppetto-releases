"""Chaves de produto decididas no código (sem variável de ambiente nem chave em `app.json`, de propósito)."""

#: A API remota da empresa (`licensing.api_base()`) está em uso?
#:
#: False (base aberta): o app abre e funciona sem licença e nunca chama a API. Tudo conta como licenciado
#: (`licensing.OpenLicense`; o `license.json` do usuário não é lido nem alterado), os updates vêm só do GitHub
#: (aviso não verificado, com link fixo) e o envio de relatórios de problema fica desligado.
#:
#: True religa os três de uma vez: licença (GEP1/GEPR1 e LicenseGate), updates assinados pela API e envio de
#: relatórios. O código deles continua no lugar e coberto por testes (fixture `remote_api_enabled`).
#: Leia sempre como `features.REMOTE_API_ENABLED` (nunca `from .features import ...`), para os testes trocarem.
REMOTE_API_ENABLED: bool = False

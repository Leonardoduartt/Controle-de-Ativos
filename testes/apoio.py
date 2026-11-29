"""Apoio aos testes: cliente HTTP que se comporta como o navegador e limites por IP folgados.

O site recusa POST sem Origin e sem Referer (como faria com uma chamada forjada); o navegador sempre manda um
dos dois. Este cliente manda Referer do próprio site por padrão; quem passar Origin/Referer explícito vence.
"""
from flask.testing import FlaskClient

import limites


class ClienteDoSite(FlaskClient):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.environ_base["HTTP_REFERER"] = "http://localhost/"


def preparar(app, limites_folgados=True):
    app.test_client_class = ClienteDoSite
    if limites_folgados:  # os testes fazem dezenas de logins seguidos do mesmo "IP"
        for grupo, (_, janela) in list(limites.REGRAS.items()):
            limites.REGRAS[grupo] = (10 ** 6, janela)
    limites.zerar()

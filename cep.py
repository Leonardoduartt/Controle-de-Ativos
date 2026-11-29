"""Consulta de endereço pelo CEP na BrasilAPI (https://brasilapi.com.br/docs#tag/CEP-V2).

GET https://brasilapi.com.br/api/cep/v2/{cep}
  200 -> {"cep", "state", "city", "neighborhood", "street", "service", "location", ...}
  400 -> CEP mal formatado;  404 -> CEP não encontrado em nenhum provedor.
CEPs de cidade com CEP único podem vir sem rua e bairro: a pessoa completa à mão.
"""

import json
import os
import re
import urllib.error
import urllib.request

URL = os.environ.get("BRASILAPI_CEP_URL", "https://brasilapi.com.br/api/cep/v2/{cep}")
_cache = {}  # CEP não muda: evita repetir a consulta enquanto o servidor estiver no ar


class CepNaoEncontrado(LookupError):
    pass


def consultar(cep):
    """Devolve {cep, logradouro, bairro, cidade, uf} ou lança CepNaoEncontrado / RuntimeError."""
    d = re.sub(r"\D", "", cep or "")
    if len(d) != 8:
        raise ValueError("CEP deve ter 8 dígitos.")
    if d in _cache:
        return _cache[d]
    req = urllib.request.Request(URL.format(cep=d), headers={"Accept": "application/json",
                                                             "User-Agent": "termos-empresa/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            dados = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            raise CepNaoEncontrado("CEP não encontrado.") from None
        raise RuntimeError(f"Serviço de CEP respondeu {e.code}.") from None
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        raise RuntimeError(f"Serviço de CEP indisponível: {getattr(e, 'reason', e)}") from None

    resultado = {
        "cep": f"{d[:5]}-{d[5:]}",
        "logradouro": (dados.get("street") or "").strip(),
        "bairro": (dados.get("neighborhood") or "").strip(),
        "cidade": (dados.get("city") or "").strip(),
        "uf": (dados.get("state") or "").strip().upper(),
    }
    _cache[d] = resultado
    return resultado

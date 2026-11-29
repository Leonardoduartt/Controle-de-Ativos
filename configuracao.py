"""Modo de execução (produção x desenvolvimento) e conferência da configuração na subida.

Produção (MODO_PRODUCAO=true, padrão no docker-compose.yml): a aplicação RECUSA subir se faltar algo que deixe
o site inseguro (SECRET_KEY fraca, segredo com permissão aberta, cookie sem Secure, código de login no console).
Desenvolvimento (MODO_PRODUCAO ausente ou false): só avisa, para não atrapalhar o uso local no Windows.

As mensagens citam só NOMES de variáveis e caminhos, nunca valores.
"""
import ipaddress
import os
import stat
from urllib.parse import urlsplit

TAMANHO_MIN_SECRET_KEY = 32
COMO_GERAR_CHAVE = 'python3 -c "import secrets; print(secrets.token_urlsafe(48))"'
_VERDADEIRO = ("true", "1", "sim", "yes", "on")


class ErroConfiguracao(Exception):
    pass


def modo_producao():
    return (os.environ.get("MODO_PRODUCAO") or "").strip().lower() in _VERDADEIRO


def _ligado(nome):
    return (os.environ.get(nome) or "").strip().lower() in _VERDADEIRO


def cookie_seguro():
    """Cookie de sessão com Secure. Produção: true, a menos que COOKIE_SEGURO diga outra coisa (e aí nem sobe)."""
    valor = (os.environ.get("COOKIE_SEGURO") or "").strip().lower()
    if not valor:
        return modo_producao()
    return valor in _VERDADEIRO


def proxy_confiavel():
    """IP do proxy (Caddy) cujo X-Forwarded-For/Proto/Host o Waitress aceita. Vazio = nenhum (acesso direto)."""
    return (os.environ.get("TRUSTED_PROXY") or "").strip()


def opcoes_waitress():
    """Parâmetros extras do waitress.serve(): só confia nos cabeçalhos X-Forwarded-* vindos do TRUSTED_PROXY."""
    proxy = proxy_confiavel()
    if not proxy:
        # sem proxy confiável: os cabeçalhos X-Forwarded-* de quem conecta são descartados
        return {"clear_untrusted_proxy_headers": True}
    return {"trusted_proxy": proxy, "trusted_proxy_count": 1,
            "trusted_proxy_headers": "x-forwarded-for x-forwarded-proto x-forwarded-host",
            "clear_untrusted_proxy_headers": True}


def validar_secret_key(valor):
    """Erro (texto) se a chave não serve para produção; None se serve."""
    valor = (valor or "").strip()
    if not valor:
        return ("SECRET_KEY está vazia. Em produção ela é obrigatória. Gere uma com\n"
                f"    {COMO_GERAR_CHAVE}\n"
                "e grave em secrets/secret_key (permissão 600). Veja SERVIDOR.md.")
    if len(valor) < TAMANHO_MIN_SECRET_KEY:
        return (f"SECRET_KEY tem menos de {TAMANHO_MIN_SECRET_KEY} caracteres. Gere uma nova com\n"
                f"    {COMO_GERAR_CHAVE}\n"
                "e grave em secrets/secret_key (permissão 600). Veja SERVIDOR.md.")
    return None


def permissao_aberta(caminho):
    """Modo octal se o arquivo/pasta pode ser lido ou alterado por grupo/outros (só no Linux); senão None."""
    if os.name == "nt":
        return None  # no Windows quem protege é a DPAPI e a pasta do usuário; não há modo 0600
    try:
        modo = stat.S_IMODE(os.stat(caminho).st_mode)
    except OSError:
        return None
    return oct(modo) if modo & 0o077 else None


def arquivos_de_segredo(base_dir, nomes):
    """.env, arquivos de secrets/ e os apontados por NOME_FILE (os que existirem)."""
    caminhos = []
    env = os.path.join(base_dir, ".env")
    if os.path.isfile(env):
        caminhos.append(env)
    pasta = os.path.join(base_dir, "secrets")
    if os.path.isdir(pasta):
        caminhos += [os.path.join(pasta, n) for n in sorted(os.listdir(pasta))
                     if os.path.isfile(os.path.join(pasta, n))]
    for nome in nomes:
        alvo = (os.environ.get(nome + "_FILE") or "").strip()
        if alvo and os.path.isfile(alvo) and alvo not in caminhos:
            caminhos.append(alvo)
    return caminhos


def verificar_subida(base_dir, nomes_sensiveis):
    """Confere a configuração. Devolve (erros, avisos). Em desenvolvimento tudo vira aviso no máximo."""
    erros, avisos = [], []
    if not modo_producao():
        return erros, avisos
    problema = validar_secret_key(os.environ.get("SECRET_KEY"))
    if problema:
        erros.append(problema)
    for caminho in arquivos_de_segredo(base_dir, nomes_sensiveis):
        modo = permissao_aberta(caminho)
        if modo:
            erros.append(f"{caminho} tem permissão {modo}: outros usuários do servidor podem ler. "
                         f"Corrija com: chmod 600 '{caminho}'")
    if not cookie_seguro():
        erros.append("COOKIE_SEGURO precisa ser true em produção (o site é só HTTPS, pelo Caddy).")
    if _ligado("EMAIL_SIMULADO"):
        erros.append("EMAIL_SIMULADO=true em produção mostraria os códigos de login no console. Use false.")
    url = (os.environ.get("SITE_URL_PUBLICA") or "").strip()
    partes = urlsplit(url)
    if not url:
        erros.append("SITE_URL_PUBLICA está vazia. Em produção ela é obrigatória: os links de convite e de senha "
                     "enviados por e-mail usam este endereço, nunca o cabeçalho Host da requisição. Ex.: "
                     "SITE_URL_PUBLICA=https://termos.interno.empresa.com.br")
    elif partes.scheme != "https" or not partes.netloc or partes.path not in ("", "/") or partes.query:
        erros.append("SITE_URL_PUBLICA precisa ser só o endereço do site, com https:// "
                     "(ex.: https://termos.interno.empresa.com.br).")
    proxy = proxy_confiavel()
    if proxy:
        try:
            ipaddress.ip_address(proxy)
        except ValueError:
            erros.append("TRUSTED_PROXY precisa ser o IP do Caddy (um endereço só, sem * nem faixa).")
    else:
        avisos.append("TRUSTED_PROXY vazio: o IP gravado na auditoria e usado no limite de tentativas será o do "
                      "proxy, não o do computador do usuário.")
    if not (os.environ.get("AUDITORIA_LEITORES") or "").strip():
        avisos.append("AUDITORIA_LEITORES está vazio: só administradores veem a Auditoria. Defina quem pode ver "
                      "(e-mails separados por vírgula; recomendado: governança/DPO, fora do time que opera o sistema).")
    return erros, avisos

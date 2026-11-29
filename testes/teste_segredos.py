"""Testa segredos e chave de sessão: NOME_FILE, dpapi fora do Windows, recusa de SECRET_KEY fraca em produção,
conferência da subida e mascaramento nos logs.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_segredos.py
"""
import io, logging, os, subprocess, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
import acesso, configuracao, segredos


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


def limpar(*nomes):
    for n in nomes:
        os.environ.pop(n, None)
        os.environ.pop(n + "_FILE", None)


tmp = tempfile.mkdtemp()
VALOR = "gsk_" + "Ab3" * 12  # parece chave da Groq, mas é inventado
arq = os.path.join(tmp, "groq_api_key")
with open(arq, "w", encoding="utf-8") as f:
    f.write(VALOR + "\n")

# ---- NOME_FILE
limpar("GROQ_API_KEY")
os.environ["GROQ_API_KEY_FILE"] = arq
erros, avisos = segredos.carregar_segredos_ambiente(("GROQ_API_KEY",))
ok(not erros and os.environ.get("GROQ_API_KEY") == VALOR, "GROQ_API_KEY_FILE: valor lido do arquivo (sem espaço/quebra)")
ok(VALOR not in segredos.mascarar(f"erro da API: chave {VALOR} recusada"), "valor lido de _FILE fica mascarado")

limpar("GROQ_API_KEY")
os.environ["GROQ_API_KEY"] = "outro-valor-no-env-123"
os.environ["GROQ_API_KEY_FILE"] = arq
erros, _ = segredos.carregar_segredos_ambiente(("GROQ_API_KEY",))
ok(len(erros) == 1 and "duas vezes" in erros[0], "valor no .env E em _FILE: erro (qual vale?)")
ok(all(VALOR not in e and "outro-valor" not in e for e in erros), "mensagem de erro não mostra valores")

vazio = os.path.join(tmp, "vazio")
open(vazio, "w").close()
limpar("GROQ_API_KEY")
os.environ["GROQ_API_KEY"] = "valor-antigo-do-env-123"
os.environ["GROQ_API_KEY_FILE"] = vazio
erros, avisos = segredos.carregar_segredos_ambiente(("GROQ_API_KEY",))
ok(not erros and avisos and os.environ["GROQ_API_KEY"] == "valor-antigo-do-env-123",
   "_FILE vazio: usa o .env e avisa para migrar")

limpar("GROQ_API_KEY")
os.environ["GROQ_API_KEY_FILE"] = os.path.join(tmp, "nao-existe")
erros, _ = segredos.carregar_segredos_ambiente(("GROQ_API_KEY",))
ok(len(erros) == 1 and "GROQ_API_KEY_FILE" in erros[0], "_FILE apontando para arquivo inexistente: erro")
limpar("GROQ_API_KEY")

# ---- dpapi: no Linux é erro explícito (simulado trocando os.name)
nome_real = os.name
try:
    os.name = "posix"
    os.environ["GRAPH_CLIENT_SECRET"] = "dpapi:QUJDREVGRw=="
    erros, _ = segredos.carregar_segredos_ambiente(("GRAPH_CLIENT_SECRET",))
    ok(len(erros) == 1 and "DPAPI" in erros[0] and "GRAPH_CLIENT_SECRET_FILE" in erros[0],
       "dpapi: no Linux: erro explicativo (não vira vazio em silêncio)")
    try:
        segredos.abrir_valor("dpapi:QUJD", "X")
        ok(False, "abrir_valor recusa dpapi: no Linux")
    except segredos.ErroDpapiForaDoWindows:
        ok(True, "abrir_valor recusa dpapi: no Linux")
    ok(segredos.abrir_valor("texto-em-claro", "X") == "texto-em-claro", "texto em claro passa direto no Linux")
finally:
    os.name = nome_real
    limpar("GRAPH_CLIENT_SECRET")

# ---- mascaramento no log
segredos.instalar()
buf = io.StringIO()
log = logging.getLogger("teste_segredos")
h = logging.StreamHandler(buf)
log.addHandler(h)
segredos.registrar("chave-registrada-pelo-teste-0123456789")
log.error("falhou com chave-registrada-pelo-teste-0123456789 no corpo")
ok("chave-registrada" not in buf.getvalue() and segredos.OCULTO in buf.getvalue(), "log não mostra o segredo")
log.removeHandler(h)

# ---- chave de sessão
acesso.PASTA = os.path.join(tmp, "acesso")
limpar("SECRET_KEY", "MODO_PRODUCAO")
os.environ["MODO_PRODUCAO"] = "true"
for chave, motivo in (("", "vazia"), ("curta-demais-123", "curta")):
    os.environ["SECRET_KEY"] = chave
    try:
        acesso.chave_sessao()
        ok(False, f"produção recusa SECRET_KEY {motivo}")
    except configuracao.ErroConfiguracao as e:
        ok("secrets.token_urlsafe(48)" in str(e), f"produção recusa SECRET_KEY {motivo}, explicando como gerar")
ok(not os.path.exists(os.path.join(acesso.PASTA, "chave_sessao")), "produção nunca grava chave_sessao em saida/")
boa = "x" * 48
os.environ["SECRET_KEY"] = boa
ok(acesso.chave_sessao() == boa, "produção aceita SECRET_KEY com 32+ caracteres")

limpar("SECRET_KEY", "MODO_PRODUCAO")
k1 = acesso.chave_sessao()
k2 = acesso.chave_sessao()
caminho = os.path.join(acesso.PASTA, "chave_sessao")
ok(k1 == k2 and len(k1) >= 32 and os.path.exists(caminho), "desenvolvimento: chave gerada uma vez e reaproveitada")
if os.name != "nt":
    ok(oct(os.stat(caminho).st_mode & 0o777) == "0o600", "desenvolvimento: chave_sessao com permissão 600")

# ---- conferência da subida
base = os.path.join(tmp, "base")
os.makedirs(base)
os.environ.update(MODO_PRODUCAO="true", SECRET_KEY=boa, COOKIE_SEGURO="true", EMAIL_SIMULADO="false",
                  SITE_URL_PUBLICA="https://termos.exemplo", TRUSTED_PROXY="172.31.250.10",
                  AUDITORIA_LEITORES="governanca@empresa.com.br")
erros, avisos = configuracao.verificar_subida(base, segredos.SENSIVEIS)
ok(not erros and not avisos, "produção bem configurada: sobe sem erro nem aviso")
os.environ["AUDITORIA_LEITORES"] = ""
ok(any("AUDITORIA_LEITORES" in a for a in configuracao.verificar_subida(base, segredos.SENSIVEIS)[1]),
   "produção avisa AUDITORIA_LEITORES vazio")
os.environ["AUDITORIA_LEITORES"] = "governanca@empresa.com.br"
os.environ.pop("COOKIE_SEGURO")
ok(configuracao.cookie_seguro() and not configuracao.verificar_subida(base, segredos.SENSIVEIS)[0],
   "produção sem COOKIE_SEGURO: cookie Secure por padrão")
os.environ.update(COOKIE_SEGURO="false", EMAIL_SIMULADO="true", SITE_URL_PUBLICA="")
erros, avisos = configuracao.verificar_subida(base, segredos.SENSIVEIS)
ok(any("COOKIE_SEGURO" in e for e in erros) and any("EMAIL_SIMULADO" in e for e in erros),
   "produção recusa COOKIE_SEGURO=false e EMAIL_SIMULADO=true")
ok(any("SITE_URL_PUBLICA" in e for e in erros), "produção recusa SITE_URL_PUBLICA vazia")
for url in ("http://termos.exemplo", "https://termos.exemplo/caminho", "termos.exemplo"):
    os.environ["SITE_URL_PUBLICA"] = url
    ok(any("SITE_URL_PUBLICA" in e for e in configuracao.verificar_subida(base, segredos.SENSIVEIS)[0]),
       f"produção recusa SITE_URL_PUBLICA={url}")
os.environ.update(SITE_URL_PUBLICA="https://termos.exemplo", TRUSTED_PROXY="*")
ok(any("TRUSTED_PROXY" in e for e in configuracao.verificar_subida(base, segredos.SENSIVEIS)[0]),
   "TRUSTED_PROXY=* é recusado (confiaria em qualquer um)")
os.environ["TRUSTED_PROXY"] = ""
ok(any("TRUSTED_PROXY" in a for a in configuracao.verificar_subida(base, segredos.SENSIVEIS)[1]),
   "TRUSTED_PROXY vazio em produção: aviso")
os.environ["MODO_PRODUCAO"] = "false"
ok(configuracao.verificar_subida(base, segredos.SENSIVEIS) == ([], []), "desenvolvimento: não recusa nada")
if os.name != "nt":
    os.environ.update(MODO_PRODUCAO="true", COOKIE_SEGURO="true", EMAIL_SIMULADO="false")
    sec = os.path.join(base, "secrets")
    os.makedirs(sec)
    p = os.path.join(sec, "secret_key")
    open(p, "w").close()
    os.chmod(p, 0o644)
    erros, _ = configuracao.verificar_subida(base, segredos.SENSIVEIS)
    ok(any("chmod 600" in e for e in erros), "produção recusa secrets/ com permissão 644")
    os.chmod(p, 0o600)
    erros, _ = configuracao.verificar_subida(base, segredos.SENSIVEIS)
    ok(not erros, "secrets/ com permissão 600 passa")
else:
    print("--  (permissões 600/644 só são testadas no Linux)")

# ---- a aplicação inteira recusa subir em produção sem SECRET_KEY (processo separado)
amb = {k: v for k, v in os.environ.items() if not k.endswith("_FILE")}
amb.update(MODO_PRODUCAO="true", SECRET_KEY="curta-mas-secreta-777", COOKIE_SEGURO="true", EMAIL_SIMULADO="false",
           SITE_URL_PUBLICA="https://termos.exemplo", PYTHONIOENCODING="utf-8")
r = subprocess.run([sys.executable, "-c", "import app"], cwd=proj, env=amb, capture_output=True, text=True,
                   encoding="utf-8", timeout=120)
saida = r.stdout + r.stderr
ok(r.returncode == 1 and "não vai subir" in saida and "SECRET_KEY" in saida, "app não sobe em produção com chave curta")
ok("curta-mas-secreta-777" not in saida, "mensagem de recusa não mostra a chave")

print("Todos os testes de segredos passaram.")

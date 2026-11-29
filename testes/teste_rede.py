"""Testa rede, sessão e força bruta: POST sem origem, limite por IP (429), bloqueio por e-mail+IP, IP real só via
proxy confiável (Waitress de verdade), links de e-mail sem depender do Host, webhook da D4Sign e CSP das fontes.
Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_rede.py
"""
import hashlib, hmac, json, os, sys, tempfile, threading, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
for k in ("MODO_PRODUCAO", "SITE_URL_PUBLICA", "TRUSTED_PROXY", "D4SIGN_WEBHOOK_SEGREDO", "D4SIGN_HMAC_SECRET"):
    os.environ.pop(k, None)
import app as m, acesso, auditoria, configuracao, d4sign, gerador, liberacao, limites
import apoio
from flask.testing import FlaskClient


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


tmp = tempfile.mkdtemp()
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
auditoria.PASTA = os.path.join(tmp, "auditoria")
codigos = []
liberacao.enviar_email = lambda para, assunto, texto: codigos.append(assunto)
acoes = lambda n=30: [r["acao"] for r in auditoria.listar(n)]
U = next(iter(acesso.USUARIOS))
SENHA = "SenhaForte123"
acesso.definir_senha(U, SENHA)
apoio.preparar(m.app, limites_folgados=False)  # limites REAIS neste arquivo
REGRAS_REAIS = dict(limites.REGRAS)


def cliente(ip="10.0.0.1", com_referer=True):
    c = (apoio.ClienteDoSite if com_referer else FlaskClient)(m.app, m.app.response_class, use_cookies=True)
    c.environ_base["REMOTE_ADDR"] = ip
    return c


# ---------------------------------------------------------------- POST sem Origin e sem Referer
cru = cliente(com_referer=False)
r = cru.post("/login", data={"email": U, "senha": SENHA})
ok(r.status_code == 403, "POST sem Origin e sem Referer: 403")
ok(auditoria.listar(1)[0]["acao"] == "origem_recusada", "recusa sem origem fica na auditoria")
ok(cru.post("/login", data={"email": U, "senha": "x"}, headers={"Origin": "http://localhost"}).status_code == 200,
   "POST com Origin do próprio site passa")
ok(cru.post("/login", data={"email": U, "senha": "x"}, headers={"Referer": "http://localhost/login"}).status_code == 200,
   "POST só com Referer do próprio site passa")
ok(cru.post("/login", data={"email": U, "senha": "x"}, headers={"Origin": "null"}).status_code == 403,
   "Origin: null (página sandbox/arquivo) é recusado")
ok(cru.post("/webhook/d4sign/qualquer", data="{}").status_code == 404,
   "webhook não exige Origin (D4Sign não manda): 404 porque está desligado")

# ---------------------------------------------------------------- limite por IP (janela deslizante)
limites.zerar()
a, b = cliente("10.0.0.2"), cliente("10.0.0.3")
maximo = limites.REGRAS["login"][0]
status = [a.post("/login", data={"email": "ninguem@empresa.com.br", "senha": "x"}).status_code for _ in range(maximo)]
ok(all(s == 200 for s in status), f"{maximo} tentativas de login do mesmo IP passam")
r = a.post("/login", data={"email": "ninguem@empresa.com.br", "senha": "x"})
ok(r.status_code == 429 and int(r.headers.get("Retry-After", "0")) > 0, "a seguinte recebe 429 com Retry-After")
ok("Muitas tentativas deste computador" in r.get_data(as_text=True), "mensagem explica o limite")
ok(b.post("/login", data={"email": "ninguem@empresa.com.br", "senha": "x"}).status_code == 200,
   "outro IP não é afetado")
a.post("/login", data={"email": "x@empresa.com.br", "senha": "x"})
ok(acoes().count("limite_excedido") == 1, "auditoria registra o limite uma vez por IP e janela, não a cada tentativa")
ok(a.post("/login/codigo", data={"codigo": "123456"}).status_code in (302, 429), "/login/codigo conta no mesmo limite")

limites.zerar()
limites.REGRAS["senha"] = (3, 900)
c = cliente("10.0.0.4")
st = [c.post("/senha/esqueci", data={"email": "intruso@gmail.com"}).status_code for _ in range(4)]
ok(429 not in st[:3] and st[3] == 429, "/senha/esqueci: limite próprio (429 na 4ª com limite 3)")
limites.REGRAS["senha_link"] = (2, 900)
st = [c.get("/senha/definir/token-inventado").status_code for _ in range(3)]
ok(st == [200, 200, 429], "/senha/definir/<token>: GET também conta (adivinhar link)")
limites.REGRAS.update(REGRAS_REAIS)

# janela deslizante: libera conforme as tentativas antigas saem da janela
limites.zerar()
limites.REGRAS["senha"] = (2, 60)
ok(limites.registrar("senha", "ip", agora=0) == 0 and limites.registrar("senha", "ip", agora=30) == 0, "2 na janela")
ok(limites.registrar("senha", "ip", agora=40) > 0, "3ª dentro dos 60 s: bloqueada")
ok(limites.registrar("senha", "ip", agora=61) == 0, "depois que a 1ª sai da janela, libera uma")
limites.REGRAS.update(REGRAS_REAIS)

# quem já está logado não é contado nas telas de login; o assistente conta para todos
limites.zerar()
logado = cliente("10.0.0.5")
with logado.session_transaction() as s:
    s.update(usuario=U, versao=acesso.versao(U))
limites.REGRAS["login"] = (1, 600)
ok(all(logado.post("/login", data={}).status_code == 302 for _ in range(3)), "logado: /login só redireciona, sem 429")
limites.REGRAS["assistente"] = (1, 600)
os.environ["GROQ_API_KEY"] = ""
logado.post("/api/assistente", json={"mensagens": []})
r = logado.post("/api/assistente", json={"mensagens": []})
ok(r.status_code == 429 and r.is_json and r.get_json()["ok"] is False, "/api/assistente: 429 em JSON")
limites.REGRAS.update(REGRAS_REAIS)
limites.zerar()

# ---------------------------------------------------------------- bloqueio por e-mail + IP
atacante, vitima = cliente("10.9.9.9"), cliente("10.1.1.1")
for _ in range(acesso.MAX_ERROS_SENHA):
    atacante.post("/login", data={"email": U, "senha": "errada0000"})
ok("login_bloqueado" in acoes(), "bloqueio fica na auditoria (login_bloqueado, crítico)")
ok(auditoria.listar(1)[0]["criticidade"] == "critico" and "IP" in json.dumps(auditoria.listar(1)[0], ensure_ascii=False),
   "registro diz que o bloqueio vale só para o IP")
r = atacante.post("/login", data={"email": U, "senha": SENHA})
ok("Muitas tentativas" in r.get_data(as_text=True), "o IP do atacante fica bloqueado para esse e-mail")
r = vitima.post("/login", data={"email": U, "senha": SENHA})
ok(r.status_code == 302 and "/login/codigo" in r.location, "a vítima, de outro IP, continua entrando")
for i in range(acesso.MAX_ERROS_CONTA):
    cliente(f"10.8.{i // 200}.{i % 200}").post("/login", data={"email": U, "senha": "errada0000"})
r = cliente("10.7.7.7").post("/login", data={"email": U, "senha": SENHA})
ok("Muitas tentativas" in r.get_data(as_text=True), f"{acesso.MAX_ERROS_CONTA} erros de IPs diferentes: conta bloqueada")
ok(vitima.get("/login").status_code == 200, "telas continuam abrindo")
with logado.session_transaction() as s:
    s.update(usuario=U, versao=acesso.versao(U))
ok(logado.get("/termos").status_code == 200, "quem já tem sessão válida não é afetado pelo bloqueio")
acesso.definir_senha(U, SENHA)  # redefinir a senha libera
acesso._codigos.clear()  # o login da vítima acabou de mandar um código (reenvio só após 60 s)
ok(cliente("10.7.7.7").post("/login", data={"email": U, "senha": SENHA}).status_code == 302, "redefinir a senha libera")
limites.zerar()

# ---------------------------------------------------------------- IP confiável (Waitress de verdade)
from waitress import create_server


def ip_gravado(opcoes, xff):
    srv = create_server(m.app, host="127.0.0.1", port=0, threads=2, **opcoes)
    porta = srv.effective_port
    t = threading.Thread(target=srv.run, daemon=True)
    t.start()
    try:
        corpo = urllib.parse.urlencode({"email": "ip@empresa.com.br", "senha": "x"}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{porta}/login", data=corpo, headers={
            "X-Forwarded-For": xff, "Referer": f"http://127.0.0.1:{porta}/login"})
        urllib.request.urlopen(req, timeout=10).read()
    finally:
        srv.close()
    r = auditoria.listar(1)[0]
    return r["ip"], r.get("ip_encaminhado", "")


os.environ["TRUSTED_PROXY"] = "127.0.0.1"
ip, cru_ = ip_gravado(configuracao.opcoes_waitress(), "203.0.113.9")
ok(ip == "203.0.113.9" and cru_ == "", "atrás do proxy confiável: grava o IP real do X-Forwarded-For")
os.environ["TRUSTED_PROXY"] = "10.255.255.1"  # o Caddy é outro; quem conecta (127.0.0.1) não é confiável
ip, cru_ = ip_gravado(configuracao.opcoes_waitress(), "203.0.113.9")
ok(ip == "127.0.0.1" and cru_ == "", "X-Forwarded-For de quem não é o proxy: ignorado (sem IP forjado)")
os.environ["TRUSTED_PROXY"] = ""
ip, cru_ = ip_gravado(configuracao.opcoes_waitress(), "198.51.100.7, 203.0.113.9")
ok(ip == "127.0.0.1" and cru_ == "", "sem TRUSTED_PROXY: cabeçalho ignorado e nunca gravado cru")

# ---------------------------------------------------------------- links de e-mail não dependem do Host
os.environ.update(MODO_PRODUCAO="true", SITE_URL_PUBLICA="https://termos.exemplo")
with m.app.test_request_context("/", headers={"Host": "evil.example"}):
    ok(m._url_externa("senha_link", token="abc").startswith("https://termos.exemplo/"),
       "produção: link do e-mail usa SITE_URL_PUBLICA mesmo com Host forjado")
os.environ["SITE_URL_PUBLICA"] = ""
with m.app.test_request_context("/", headers={"Host": "evil.example"}):
    try:
        m._url_externa("senha_link", token="abc")
        ok(False, "produção sem SITE_URL_PUBLICA não monta link pelo Host")
    except RuntimeError:
        ok(True, "produção sem SITE_URL_PUBLICA não monta link pelo Host")
os.environ.pop("MODO_PRODUCAO")

# ---------------------------------------------------------------- webhook D4Sign
SEG, CHAVE, DOC = "segredo-da-url-0123456789", "chave-hmac-0123456789", "doc-0001"
with open(os.path.join(tmp, "Termo_Teste.json"), "w", encoding="utf-8") as f:
    json.dump({"dados": {"colaborador": {"nome": "Fulano Teste"}}, "d4sign": {"uuid_documento": DOC}}, f)
assinatura = "sha256=" + hmac.new(CHAVE.encode(), DOC.encode(), hashlib.sha256).hexdigest()
agora = datetime.now(gerador.FUSO).strftime("%Y-%m-%d %H:%M:%S")
wh = cliente("10.2.2.2", com_referer=False)


def aviso(quando=agora, tipo="4", hmac_=assinatura):
    return wh.post(f"/webhook/d4sign/{SEG}", json={"uuid": DOC, "type_post": tipo, "event_datetime": quando,
                                                    "signer": {"email": "fulano@exemplo.com"}},
                   headers={"Content-Hmac": hmac_})


os.environ.update(D4SIGN_WEBHOOK_SEGREDO=SEG, D4SIGN_HMAC_SECRET="")
ok(aviso().status_code == 404, "só com o segredo da URL (sem HMAC): desligado, 404")
os.environ.update(D4SIGN_WEBHOOK_SEGREDO="", D4SIGN_HMAC_SECRET=CHAVE)
ok(aviso().status_code == 404, "só com HMAC (sem segredo da URL): desligado, 404")
os.environ.update(D4SIGN_WEBHOOK_SEGREDO=SEG, D4SIGN_HMAC_SECRET=CHAVE)
ok(wh.post("/webhook/d4sign/errado", json={}).status_code == 404, "segredo errado na URL: 404")
ok(aviso(hmac_="sha256=" + "0" * 64).status_code == 401, "HMAC errado: 401")
velho = (datetime.now(gerador.FUSO) - timedelta(days=3)).strftime("%Y-%m-%d %H:%M:%S")
ok(aviso(quando=velho).status_code == 400, "evento de 3 dias atrás (reenvio capturado): 400")
futuro = (datetime.now(gerador.FUSO) + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
ok(aviso(quando=futuro).status_code == 400, "evento no futuro: 400")
ok(aviso().status_code == 200, "aviso válido: 200")
ok(aviso().status_code == 200, "mesmo aviso de novo: 200 (para a D4Sign não insistir)")
reg = json.load(open(os.path.join(tmp, "Termo_Teste.json"), encoding="utf-8"))
ok(len(reg["d4sign"]["eventos"]) == 1, "evento repetido não é gravado duas vezes")
tudo = json.dumps(auditoria.listar(200), ensure_ascii=False)
ok(SEG not in tudo and CHAVE not in tudo, "segredo da URL e chave HMAC nunca vão para a auditoria")
ok("/webhook/d4sign/[segredo]" in tudo, "a rota aparece na auditoria com o segredo trocado")

# sem event_datetime legível: recusa (antes era aceito sem conferir o prazo)
for quando, como in (("", "vazio"), ("ontem à tarde", "ilegível")):
    antes = len(auditoria.listar(500))
    ok(aviso(quando=quando).status_code == 400, f"event_datetime {como}: 400")
    ultimo = auditoria.listar(1)[0]
    ok(ultimo["acao"] == "webhook_recusado" and len(auditoria.listar(500)) == antes + 1
       and "event_datetime" in json.dumps(ultimo, ensure_ascii=False), f"  recusa registrada na auditoria ({como})")


# finalizado (type_post 1): confere a situação na API da D4Sign (mock; nada sai para a internet)
def situacao_do_termo():
    return json.load(open(os.path.join(tmp, "Termo_Teste.json"), encoding="utf-8"))["d4sign"].get("status")


consultas = []
status_original = d4sign.status_documento


def falso(resposta):
    def consulta(uuid_doc):
        consultas.append(uuid_doc)
        if isinstance(resposta, Exception):
            raise resposta
        return resposta
    return consulta


d4sign.status_documento = falso(RuntimeError("Não foi possível conectar à D4Sign: tempo esgotado"))
antes = situacao_do_termo()
r = aviso(tipo="1")
ok(r.status_code == 503 and situacao_do_termo() == antes and consultas == [DOC],
   "finalizado com a consulta à D4Sign falhando: 503 e a situação não muda")
ok(auditoria.listar(1)[0]["acao"] == "webhook_recusado"
   and "não foi possível confirmar" in json.dumps(auditoria.listar(1)[0], ensure_ascii=False), "  recusa na auditoria")
d4sign.status_documento = falso({"status_id": "3", "status_nome": "Aguardando assinaturas"})
r = aviso(tipo="1")
ok(r.status_code == 409 and situacao_do_termo() == antes, "finalizado, mas a D4Sign diz 'aguardando': 409 e nada muda")
ok(auditoria.listar(1)[0]["acao"] == "webhook_recusado"
   and "Aguardando assinaturas" in json.dumps(auditoria.listar(1)[0], ensure_ascii=False), "  divergência na auditoria")
reg = json.load(open(os.path.join(tmp, "Termo_Teste.json"), encoding="utf-8"))
ok(all(ev["type_post"] != "1" for ev in reg["d4sign"]["eventos"]), "  aviso recusado não entra nos eventos do termo")
d4sign.status_documento = falso({"status_id": "4", "status_nome": "Finalizado"})
ok(aviso(tipo="1").status_code == 200 and situacao_do_termo() == "finalizado", "finalizado confirmado na D4Sign: gravado")
ok(auditoria.listar(1)[0]["acao"] == "assinatura_atualizada", "  atualização registrada na auditoria")
n = len(consultas)
ok(aviso(tipo="4").status_code == 200 and len(consultas) == n, "outros avisos (assinatura) não consultam a API")
d4sign.status_documento = status_original

# d4sign.status_documento: lê a resposta da API (urlopen trocado por um falso)
import urllib.request as _ur
pedidos = []


class _Resp:
    def __init__(self, corpo): self.corpo = corpo
    def read(self): return self.corpo
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _urlopen(corpo):
    def abrir(req, timeout=None):
        pedidos.append(req)
        return _Resp(corpo)
    return abrir


_urlopen_original = _ur.urlopen
os.environ["D4SIGN_TOKEN_API"] = "token-de-teste-0123456789"
_ur.urlopen = _urlopen(json.dumps([{"uuidDoc": DOC, "statusId": "4", "statusName": "Finalizado"}]).encode())
s = d4sign.status_documento("doc/../x")
ok(s == {"status_id": "4", "status_nome": "Finalizado"} and pedidos[-1].get_method() == "GET"
   and "/documents/doc%2F..%2Fx?" in pedidos[-1].full_url, "status_documento: GET /documents/{uuid} com o uuid escapado")
_ur.urlopen = _urlopen(b"{}")
try:
    d4sign.status_documento(DOC)
    ok(False, "resposta sem statusId deveria falhar")
except RuntimeError:
    ok(True, "status_documento: resposta sem situação levanta erro (o webhook recusa)")
_ur.urlopen = _urlopen_original
os.environ["D4SIGN_TOKEN_API"] = ""
try:
    d4sign.status_documento(DOC)
    ok(False, "sem token deveria falhar")
except RuntimeError:
    ok(True, "status_documento: sem D4SIGN_TOKEN_API levanta erro (o webhook recusa)")
os.environ.pop("D4SIGN_TOKEN_API")

# ---------------------------------------------------------------- fontes locais e CSP
with logado.session_transaction() as s:
    s.update(usuario=U, versao=acesso.versao(U))
r = logado.get("/termos")
csp = r.headers.get("Content-Security-Policy", "")
html = r.get_data(as_text=True)
ok("fonts.googleapis.com" not in csp and "fonts.gstatic.com" not in csp and "font-src 'self'" in csp,
   "CSP sem Google Fonts: font-src 'self'")
ok("fonts.googleapis.com" not in html and "css/fontes.css" in html, "página carrega as fontes do próprio site")
diretivas = {d.split()[0]: d for d in csp.split("; ")}
ok("'unsafe-inline'" not in diretivas["style-src"] and "'unsafe-inline'" not in diretivas["style-src-elem"],
   "<style> injetado bloqueado (sem 'unsafe-inline' em style-src/style-src-elem)")
ok(logado.get("/static/fonts/inter-latin-wght-normal.woff2").status_code == 200, "arquivo da fonte servido localmente")
ok(r.headers.get("Set-Cookie") is None or "HttpOnly" in r.headers.get("Set-Cookie", ""), "cookie HttpOnly")
ok(m.app.config["SESSION_COOKIE_HTTPONLY"] and m.app.config["SESSION_COOKIE_SAMESITE"] == "Lax", "HttpOnly e SameSite=Lax")
print("Todos os testes de rede e força bruta passaram.")

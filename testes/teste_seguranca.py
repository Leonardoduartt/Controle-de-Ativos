"""Testa as proteções do site: origem dos POSTs, cabeçalhos, redirecionamento após login e webhook sem HMAC.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_seguranca.py
"""
import os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, d4sign
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
email = next(iter(acesso.USUARIOS))
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))

r = c.get("/termos")
csp = r.headers.get("Content-Security-Policy", "")
ok(r.status_code == 200 and "script-src 'self' 'nonce-" in csp and "frame-ancestors 'self'" in csp, "CSP na página")
nonce = csp.split("'nonce-")[1].split("'")[0]
ok(f'<script nonce="{nonce}">' in r.get_data(as_text=True), "script inline leva o nonce da CSP")
ok(r.headers.get("X-Content-Type-Options") == "nosniff" and r.headers.get("X-Frame-Options") == "SAMEORIGIN",
   "nosniff e X-Frame-Options")
ok(r.headers.get("Cache-Control") == "no-store", "páginas com dados pessoais não ficam em cache")

ok(c.post("/api/termos/x/reenviar", headers={"Origin": "https://marketing.empresa.com.br"}).status_code == 403,
   "POST de outro subdomínio: 403")
ok(c.post("/api/termos/x/reenviar", headers={"Origin": "http://localhost"}).status_code == 404,
   "POST do próprio site passa (404 = termo não existe)")
ok(c.post("/sair", headers={"Referer": "https://evil.example/x"}).status_code == 403, "Referer de outro site: 403")

for destino in ("/\\evil.example", "//evil.example", "https://evil.example"):
    with m.app.test_request_context():
        ok(m._proximo_seguro(destino) == "/", f"não redireciona para {destino!r}")
with m.app.test_request_context():
    ok(m._proximo_seguro("/termos?x=1") == "/termos?x=1", "redireciona para página do site")

from datetime import date, timedelta
os.environ["GRAPH_SECRET_VENCE"] = "2027-10-13"
ok("vence em" not in c.get("/termos").get_data(as_text=True), "sem aviso quando falta mais de 30 dias")
os.environ["GRAPH_SECRET_VENCE"] = (date.today() + timedelta(days=10)).isoformat()
ok("vence em 10 dia(s)" in c.get("/termos").get_data(as_text=True), "aviso 30 dias antes de vencer o segredo do Graph")
os.environ["GRAPH_SECRET_VENCE"] = "2020-01-01"
ok("venceu" in c.get("/termos").get_data(as_text=True), "aviso depois de vencido")
ok("vence" not in m.app.test_client().get("/login").get_data(as_text=True), "aviso só para quem está logado")

os.environ["D4SIGN_HMAC_SECRET"] = ""
ok(not d4sign.hmac_valido("abc", "sha256=qualquer"), "webhook sem D4SIGN_HMAC_SECRET recusa tudo")
print("Todos os testes passaram.")

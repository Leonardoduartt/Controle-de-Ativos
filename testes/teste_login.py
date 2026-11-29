"""Testa login, primeiro acesso e redefinição de senha. Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_login.py
"""
import os, re, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, liberacao
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
enviados = []
acesso.liberacao.enviar_email = lambda para, assunto, texto: enviados.append((para, re.search(r"\d{6}", assunto).group()))
c = m.app.test_client()

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

r = c.get("/termos"); ok(r.status_code == 302 and "/login" in r.location, "página exige login")
r = c.post("/api/gerar", json={}); ok(r.status_code == 401, "API sem login -> 401")
ok(c.get("/static/css/site.css").status_code == 200, "estáticos abertos")
ok(c.get("/login").status_code == 200, "tela de login abre")

U = "Carlos.Lima@empresa.com.br"
r = c.post("/login", data={"email": U, "senha": "x"}); ok("ainda não tem senha" in r.text, "sem senha -> orienta primeiro acesso")
# e-mail sem acesso: mesma resposta e mesma tela de um e-mail com acesso (não revela quem tem acesso), sem código
fora = m.app.test_client()
r = fora.post("/senha/esqueci", data={"email": "intruso@gmail.com"}); ok(r.status_code == 302 and r.location.endswith("/senha/nova") and not enviados, "e-mail fora da lista: segue para a tela do código, mas não recebe código")
r = fora.get("/senha/nova"); ok("Se o e-mail tiver acesso ao sistema, enviamos um código" in r.text and "in***@gmail.com" in r.text and "não tem acesso" not in r.text, "  mesma mensagem neutra")
r = fora.post("/senha/nova", data={"codigo": "123456", "senha": "SenhaForte123", "confirmacao": "SenhaForte123"}); ok("Código incorreto. Restam 4" in r.text, "  código recusado com a mesma mensagem de um e-mail com acesso")
r = fora.post("/senha/reenviar"); ok("Aguarde" in r.text and not enviados, "  reenvio: mesmo intervalo de 60 s, e nada enviado")
r = fora.post("/senha/esqueci", data={"email": "intruso@gmail.com"}); ok("Aguarde" in r.text, "  pedir de novo: mesmo 'Aguarde' de um e-mail com acesso")
ok(not acesso.permitido("intruso@gmail.com") and "intruso@gmail.com" not in acesso.cadastro(), "  e não vira usuário")
ok(auditoria.listar(1)[0]["acao"] == "senha_pedido_recusado", "  pedido recusado continua na auditoria")
r = fora.post("/senha/esqueci", data={"email": "sem-arroba"}); ok("e-mail válido" in r.text, "e-mail malformado: pede um e-mail válido")
r = c.post("/senha/esqueci", data={"email": U}); ok(r.status_code == 302 and enviados[-1][0] == U.lower(), "código de senha enviado")
ok("Se o e-mail tiver acesso ao sistema, enviamos um código" in c.get("/senha/nova").text, "  com a mesma mensagem neutra")
r = c.post("/senha/esqueci", data={"email": U}); ok("Aguarde" in r.text, "reenvio bloqueado por 60 s")
cod = enviados[-1][1]
r = c.post("/senha/nova", data={"codigo": cod, "senha": "curta1", "confirmacao": "curta1"}); ok("10 caracteres" in r.text, "senha fraca recusada")
r = c.post("/senha/nova", data={"codigo": "000000" if cod != "000000" else "111111", "senha": "SenhaForte123", "confirmacao": "SenhaForte123"}); ok("incorreto" in r.text, "código errado recusado")
r = c.post("/senha/nova", data={"codigo": cod, "senha": "SenhaForte123", "confirmacao": "SenhaForte123"}); ok(r.status_code == 302, "senha criada e entrou")
r = c.get("/termos"); ok(r.status_code == 200 and "Sair" in r.text, "logado vê o site")
c.post("/sair"); ok(c.get("/termos").status_code == 302, "sair encerra a sessão")

r = c.post("/login", data={"email": U, "senha": "errada0000"}); ok("incorretos" in r.text, "senha errada")
r = c.post("/login", data={"email": U, "senha": "SenhaForte123"}); ok(r.status_code == 302 and "/login/codigo" in r.location, "senha certa -> pede código")
ok(c.get("/termos").status_code == 302, "sem código ainda não entra")
r = c.post("/login/codigo", data={"codigo": enviados[-1][1]}); ok(r.status_code == 302, "código certo -> entrou")
ok(c.get("/").status_code == 200, "acessa novo termo")

acesso.definir_senha(U, "OutraSenha456")  # como se a senha fosse trocada em outro navegador
ok(c.get("/termos").status_code == 302, "troca de senha encerra sessões antigas")

c2 = m.app.test_client()
for _ in range(5): c2.post("/login", data={"email": U, "senha": "errada0000"})
r = c2.post("/login", data={"email": U, "senha": "OutraSenha456"}); ok("Muitas tentativas" in r.text, "bloqueio após 5 erros")
c2.get("/login?proximo=//evil.com"); c2.post("/senha/esqueci", data={"email": "diego.santos@empresa.com.br"})
r = c2.post("/senha/nova", data={"codigo": enviados[-1][1], "senha": "SenhaForte123", "confirmacao": "SenhaForte123"})
ok(r.location in ("/", "http://localhost/"), "não redireciona para outro domínio")
print("Todos os testes passaram.")

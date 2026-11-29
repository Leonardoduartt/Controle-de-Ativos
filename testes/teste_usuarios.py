"""Testa a gestão de usuários (incluir, editar, inativar, reativar, link de senha), Minha conta e a troca de senha.
Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_usuarios.py
"""
import json, os, re, sys, tempfile, time
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
os.environ["SITE_URL_PUBLICA"] = ""
import app as m, acesso, auditoria, diretorio, estoque, liberacao
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
auditoria.PASTA = os.path.join(tmp, "auditoria")
emails = []
liberacao.enviar_email = lambda para, assunto, texto: emails.append((para, assunto, texto))
diretorio.listar_todos = lambda atualizar=False: [{"email": e} for e in ("carlos.lima@empresa.com.br", "ana.silva@empresa.com.br",
                                                                        "diego.santos@empresa.com.br", "ana.nova@empresa.com.br")]
H = {"Origin": "http://localhost"}
ADM, PH = "carlos.lima@empresa.com.br", "ana.silva@empresa.com.br"
ultimo = lambda: auditoria.listar(1)[0]
link = lambda: re.search(r"/senha/definir/(\S+)", emails[-1][2]).group(1)


def cliente(email):
    c = m.app.test_client()
    with c.session_transaction() as s:
        s.update(usuario=email, versao=acesso.versao(email))
    return c


# ---------- ponto de partida
ok(set(acesso.USUARIOS) == {"ana.silva@empresa.com.br", ADM, "bruno.costa@empresa.com.br", "diego.santos@empresa.com.br"},
   "os 4 usuários atuais continuam com acesso")
ok(acesso.e_admin(ADM) and not acesso.e_admin(PH), "Carlos é o administrador inicial")
ok(all(acesso.pode_liberar(e) for e in acesso.USUARIOS), "quem já liberava comparativos continua liberando")
acesso.definir_senha(ADM, "SenhaAdmin123")
acesso.definir_senha(PH, "SenhaAnaSilva123")
ok(acesso.nome(ADM) == "Carlos Lima" and acesso.e_admin(ADM), "criar a senha não apaga nome nem perfil")
adm, ph = cliente(ADM), cliente(PH)

# ---------- permissões da tela
ok(ph.get("/usuarios").status_code == 403 and ultimo()["acao"] == "acesso_negado", "usuário comum não abre Usuários (e fica no log)")
ok(ph.post("/api/usuarios", json={"email": "x@empresa.com.br", "nome": "Xis"}, headers=H).status_code == 403, "usuário comum não inclui")
ok("Usuários e acessos" not in ph.get("/").get_data(as_text=True), "menu não mostra Usuários para quem não é administrador")
html = adm.get("/").get_data(as_text=True)
ok("Usuários e acessos" in html and "Minha conta e senha" in html and "Sair" in html, "menu da conta do administrador")
r = adm.get("/usuarios")
ok(r.status_code == 200 and "Usuários e acessos" in r.get_data(as_text=True), "administrador abre Usuários")
lista = {u["email"]: u for u in adm.get("/api/usuarios").json["usuarios"]}
ok(lista[PH]["situacao"] == "ativo" and lista["bruno.costa@empresa.com.br"]["situacao"] == "sem_senha", "situação: ativo x aguardando primeiro acesso")
ok(lista["bruno.costa@empresa.com.br"]["m365"] is False and lista[PH]["m365"] is True, "mostra quem não tem conta ativa no M365")
ok(all("hash" not in u and "versao" not in u for u in lista.values()), "a API não expõe hash nem versão")

# ---------- incluir
ok(adm.post("/api/usuarios", json={"email": "fulano@gmail.com", "nome": "Fulano"}, headers=H).status_code == 400, "só e-mail da empresa")
ok(ultimo()["acao"] == "usuario_incluido" and ultimo()["resultado"] == "falha", "tentativa recusada fica no log")
ok(adm.post("/api/usuarios", json={"email": "ana.nova@empresa.com.br", "nome": "A"}, headers=H).status_code == 400, "nome obrigatório")
r = adm.post("/api/usuarios", json={"email": " Ana.Nova@Empresa.com.br ", "nome": "Ana Nova", "perfil": "usuario",
                                    "libera_comparativo": False, "enviar_convite": True}, headers=H)
ok(r.json["ok"] and "Convite enviado" in r.json["aviso"] and emails[-1][0] == "ana.nova@empresa.com.br", "inclui e envia o convite")
ok("http://localhost/senha/definir/" in emails[-1][2] and "72 horas" in emails[-1][2], "convite com link e validade")
ok([a["acao"] for a in auditoria.listar(2)] == ["senha_link_enviado", "usuario_incluido"], "inclusão e convite na auditoria")
ok(adm.post("/api/usuarios", json={"email": "ana.nova@empresa.com.br", "nome": "Ana Nova"}, headers=H).status_code == 400, "não duplica")
u = acesso.cadastro()["ana.nova@empresa.com.br"]
ok(u["ativo"] and not u["senha"] and u["link_tipo"] == "convite" and not acesso.pode_liberar(u["email"]), "novo usuário ativo, sem senha, com convite")
ok("ana.nova@empresa.com.br" in estoque.destinatarios(), "novo usuário entra nos alertas do estoque")
r = m.app.test_client().post("/login", data={"email": "ana.nova@empresa.com.br", "senha": "qualquer1234"})
ok("ainda não tem senha" in r.get_data(as_text=True), "sem senha: login orienta o primeiro acesso")

# ---------- link de senha
token = link()
anon = m.app.test_client()
r = anon.get(f"/senha/definir/{token}")
ok(r.status_code == 200 and "Ana! Crie sua senha" in r.get_data(as_text=True), "link abre a tela de criar senha")
ok("10 caracteres" in anon.post(f"/senha/definir/{token}", data={"senha": "curta1", "confirmacao": "curta1"}).get_data(as_text=True),
   "senha fraca recusada no link")
r = anon.post(f"/senha/definir/{token}", data={"senha": "SenhaDaAna123", "confirmacao": "SenhaDaAna123"})
ok(r.status_code == 302 and anon.get("/termos").status_code == 200, "senha criada pelo link e já entra")
ok(any(a["acao"] == "senha_definida" and a["por"] == "ana.nova@empresa.com.br" for a in auditoria.listar(5)), "criação da senha na auditoria")
ok("Link inválido" in anon.get(f"/senha/definir/{token}").get_data(as_text=True), "link serve uma vez só")
ok("Link inválido" in m.app.test_client().get("/senha/definir/qualquer-coisa").get_data(as_text=True), "link inventado não funciona")
ok(acesso.autenticar("ana.nova@empresa.com.br", "SenhaDaAna123") == "ana.nova@empresa.com.br", "login com a senha nova")

# ---------- editar
ok(adm.post(f"/api/usuarios/{ADM}", json={"nome": "Carlos Lima", "perfil": "usuario"}, headers=H).status_code == 400,
   "o único administrador não perde o perfil")
r = adm.post("/api/usuarios/ana.nova@empresa.com.br", json={"nome": "Ana Nova Silva", "perfil": "admin", "libera_comparativo": True}, headers=H)
ok(r.json["ok"] and acesso.e_admin("ana.nova@empresa.com.br") and acesso.pode_liberar("ana.nova@empresa.com.br"), "edita perfil e permissão")
a = ultimo()
ok(a["acao"] == "usuario_editado" and "perfil: Usuário → Administrador" in a["detalhes"]["status"]
   and "pode liberar comparativos: Não → Sim" in a["detalhes"]["status"],
   "auditoria mostra o que mudou")
ok(acesso.nome("ana.nova@empresa.com.br") == "Ana Nova Silva" and cliente("ana.nova@empresa.com.br").get("/usuarios").status_code == 200,
   "nome atualizado e novo administrador abre a tela")
ok(adm.post("/api/usuarios/ninguem@empresa.com.br", json={"nome": "Ninguém"}, headers=H).status_code == 400, "editar usuário inexistente")

# ---------- inativar e reativar
ok(adm.post(f"/api/usuarios/{ADM}/ativo", json={"ativo": False, "motivo": "teste teste"}, headers=H).status_code == 400, "não inativa a si mesmo")
ok(adm.post(f"/api/usuarios/{PH}/ativo", json={"ativo": False}, headers=H).status_code == 400, "inativar exige motivo")
r = adm.post(f"/api/usuarios/{PH}/ativo", json={"ativo": False, "motivo": "Desligado da empresa"}, headers=H)
ok(r.json["ok"] and PH not in acesso.USUARIOS and ultimo()["acao"] == "usuario_inativado" and ultimo()["criticidade"] == "critico",
   "inativa (crítico na auditoria)")
ok(ph.get("/termos").status_code == 302 and ph.post("/api/estoque/linhas", json={}, headers=H).status_code == 401, "sessão do inativado cai na hora")
r = m.app.test_client().post("/login", data={"email": PH, "senha": "SenhaAnaSilva123"})
ok("incorretos" in r.get_data(as_text=True), "inativo não entra (sem revelar o motivo)")
ok(PH not in estoque.destinatarios() and not acesso.pode_liberar(PH), "inativo sai dos alertas e da liberação")
ok(acesso.nome(PH) == "Ana Silva", "nome do inativo continua para o histórico")
r = adm.post(f"/api/usuarios/{PH}/ativo", json={"ativo": True}, headers=H)
ok(r.json["ok"] and PH in acesso.USUARIOS and acesso.autenticar(PH, "SenhaAnaSilva123") == PH and ultimo()["acao"] == "usuario_reativado",
   "reativa com a senha antiga")
ok(ph.get("/termos").status_code == 302, "sessão antiga não volta depois de reativar")

# ---------- redefinição pelo administrador
ph = cliente(PH)
emails.clear()
r = adm.post(f"/api/usuarios/{PH}/senha", json={"bloquear": True}, headers=H)
ok(r.json["ok"] and "Redefinição" in emails[-1][1] and "24 horas" in emails[-1][2], "envia link de redefinição")
ok("bloqueada" in ultimo()["detalhes"]["status"], "auditoria registra o bloqueio da senha")
ok(ph.get("/termos").status_code == 302, "bloquear derruba a sessão")
r = m.app.test_client().post("/login", data={"email": PH, "senha": "SenhaAnaSilva123"})
ok("ainda não tem senha" in r.get_data(as_text=True), "senha antiga deixa de valer")
token = link()
r = m.app.test_client().post(f"/senha/definir/{token}", data={"senha": "NovaSenhaPh456", "confirmacao": "NovaSenhaPh456"})
ok(r.status_code == 302 and acesso.autenticar(PH, "NovaSenhaPh456") == PH, "nova senha pelo link")
r = adm.post(f"/api/usuarios/{PH}/senha", json={}, headers=H)
token = link()
ok(acesso.autenticar(PH, "NovaSenhaPh456") == PH, "sem bloquear, a senha atual continua até usar o link")
dados = json.load(open(acesso.ARQ_USUARIOS, encoding="utf-8"))
dados[PH]["reset"]["expira"] = time.time() - 1
json.dump(dados, open(acesso.ARQ_USUARIOS, "w", encoding="utf-8"))
ok("venceu" in m.app.test_client().get(f"/senha/definir/{token}").get_data(as_text=True), "link vencido não serve")
ok(adm.post(f"/api/usuarios/{ADM}/senha", json={"bloquear": True}, headers=H).status_code == 400, "não bloqueia a própria senha por aqui")

# ---------- Minha conta
r = adm.get("/conta")
ok(r.status_code == 200 and "Trocar senha" in r.get_data(as_text=True) and ADM in r.get_data(as_text=True), "Minha conta abre")
outro = cliente(ADM)
r = adm.post("/api/conta/senha", json={"senha_atual": "errada", "senha_nova": "OutraSenha789", "confirmacao": "OutraSenha789"}, headers=H)
ok(r.status_code == 400 and "não confere" in r.json["erro"] and ultimo()["resultado"] == "negado", "senha atual errada é recusada")
ok(adm.post("/api/conta/senha", json={"senha_atual": "SenhaAdmin123", "senha_nova": "SenhaAdmin123", "confirmacao": "SenhaAdmin123"},
            headers=H).status_code == 400, "nova senha igual à atual é recusada")
r = adm.post("/api/conta/senha", json={"senha_atual": "SenhaAdmin123", "senha_nova": "OutraSenha789", "confirmacao": "OutraSenha789"}, headers=H)
ok(r.json["ok"] and adm.get("/conta").status_code == 200, "troca a senha e continua conectado")
ok(outro.get("/conta").status_code == 302, "as outras sessões caem")
ok(acesso.autenticar(ADM, "OutraSenha789") == ADM and [a["acao"] for a in auditoria.listar(2)] == ["sessao_encerrada", "senha_alterada"],
   "senha nova vale; troca e sessão derrubada ficam na auditoria")
log = open(auditoria._segmentos()[-1], encoding="utf-8").read()
ok(not any(s in log for s in ("OutraSenha789", "SenhaAdmin123", "SenhaDaAna123", "NovaSenhaPh456", token)), "nenhuma senha ou link na auditoria")
c = m.app.test_client(); c.post("/login", data={"email": ADM, "senha": "OutraSenha789"})
c.post("/login/codigo", data={"codigo": re.search(r"\d{6}", emails[-1][1]).group()})
ok("Login realizado" in c.get("/conta").get_data(as_text=True) and acesso.cadastro()[ADM]["ultimo_acesso"], "últimos acessos e último login na Minha conta")

print("Todos os testes de usuários passaram.")

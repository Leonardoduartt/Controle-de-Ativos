"""Testa as permissões de dados pessoais (LGPD): PDF de termo, termo anexado, exportações CSV e Auditoria.
403 para quem não tem permissão, 200 para quem tem; cada abertura e cada recusa fica na auditoria.
Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_permissoes.py
"""
import json, os, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
os.environ["AUDITORIA_LEITORES"] = ""
import app as m, acesso, auditoria, diretorio, inventario, liberacao
import apoio; apoio.preparar(m.app)


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


tmp = tempfile.mkdtemp()
m.SAIDA = tmp
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
auditoria.PASTA = os.path.join(tmp, "auditoria")
liberacao.enviar_email = lambda *a, **k: None
ANA = "11111111-1111-1111-1111-111111111111"
contas = [{"id": ANA, "nome": "Ana Souza", "email": "ana@empresa.com.br", "setor": "Financeiro", "cargo": "", "inicio": ""}]
diretorio.listar_todos = lambda atualizar=False: contas

# PDF de termo e termo anexado de teste
PDF = "Termo_Responsabilidade_Ana_Souza_20261113_100000.pdf"
with open(os.path.join(tmp, PDF), "wb") as f:
    f.write(b"%PDF-1.4\n% termo de teste\n")
tipo_anexo = next(t for t in inventario.TIPOS_TERMO if t != "entrega")
inventario.anexar_termo(ANA, "Ana Souza", "ana@empresa.com.br", tipo_anexo, "2026-11-13", "", "assinado.pdf",
                        b"%PDF-1.4\n% anexo\n", "sistema")
ANEXO = inventario.ler()["colaboradores"][ANA]["termos_externos"][0]["id"]

# Registro do termo (lista /termos), comparativo e dados do M365 com CPF, e-mail, telefone e endereço
CPF, CPF_DIGITOS, CPF_MASCARA, EMAIL_COL = "123.456.789-09", "12345678909", "***.456.789-**", "ana.pessoal@exemplo.com"
with open(os.path.join(tmp, PDF[:-4] + ".json"), "w", encoding="utf-8") as f:
    json.dump({"dados": {"colaborador": {"nome": "Ana Souza", "cpf": CPF}, "ativos": [{"tipo": "Notebook", "patrimonio": "PAT-1"}],
                         "acessorios": [], "tipo_termo": "entrega"},
               "email_colaborador": EMAIL_COL, "pdf": PDF, "gerado_em": "2026-11-13T10:00:00-03:00", "d4sign": {}}, f)
COMP = "20261113_100000_Ana_Souza"
os.makedirs(os.path.join(tmp, "comparativos"))
with open(os.path.join(tmp, "comparativos", COMP + ".json"), "w", encoding="utf-8") as f:
    json.dump({"resultado": "Pendente", "colaborador": {"nome": "Ana Souza", "cpf": CPF},
               "contagem": {"pendencia": 0, "atencao": 0, "info": 0}, "gerado_em_br": "13/11/2026 10:00",
               "entrega": {"arquivo": "a.pdf", "data": "2026-01-01"}, "devolucao": {"arquivo": "b.pdf", "data": "2026-11-01"},
               "pontos": [], "ativos": [], "acessorios": []}, f)
TELEFONE, RUA = "(11) 98888-7777", "Rua das Flores"
diretorio.colaborador = lambda id_: {"nome": "Ana Souza", "email": "ana@empresa.com.br", "telefone": TELEFONE,
                                     "cep": "01001-000", "logradouro": RUA, "numero": "10", "complemento": "",
                                     "bairro": "Sé", "cidade": "São Paulo", "uf": "SP", "data_inicio": "2020-01-01"}

ADMIN = "carlos.lima@empresa.com.br"
ANTIGO = "bruno.costa@empresa.com.br"   # já existia antes da permissão (sem o campo no cadastro)
NOVO = "novo.colaborador@empresa.com.br"    # incluído agora pela tela Usuários, sem marcar a permissão
for e in (ADMIN, ANTIGO):
    acesso.definir_senha(e, "SenhaForte123")
acesso.incluir({"email": NOVO, "nome": "Novo Colaborador"}, ADMIN)
acesso.definir_senha(NOVO, "SenhaForte123")


def cliente(email):
    c = m.app.test_client()
    with c.session_transaction() as s:
        s.update(usuario=email, versao=acesso.versao(email))
    return c


ROTAS = {
    "PDF de termo": f"/pdf/{PDF}",
    "PDF para baixar": f"/pdf/{PDF}?download=1",
    "termo anexado": f"/api/inventario/{ANA}/anexos/{ANEXO}",
    "CSV do inventário": "/inventario/exportar.csv",
    "CSV de trocas": "/inventario/exportar.csv?o=trocas",
    "CSV do estoque": "/estoque/exportar.csv",
    "CSV de movimentos do estoque": "/estoque/exportar.csv?o=movimentos",
}

# ---------------------------------------------------------------- padrões de cada perfil
ok(acesso.pode_ver_termos(ADMIN), "administrador sempre vê termos e dados pessoais")
ok(acesso.pode_ver_termos(ANTIGO), "usuário que já existia mantém o acesso (cadastro sem o campo)")
ok(not acesso.pode_ver_termos(NOVO), "usuário novo nasce SEM a permissão")
ok(json.load(open(acesso.ARQ_USUARIOS, encoding="utf-8"))[NOVO]["pode_ver_termos"] is False,
   "a permissão do usuário novo fica gravada explicitamente como não")

# ---------------------------------------------------------------- 403 para quem não pode
sem = cliente(NOVO)
for nome, url in ROTAS.items():
    antes = len(auditoria.listar(500))
    r = sem.get(url)
    ultimo = auditoria.listar(1)[0]
    ok(r.status_code == 403, f"sem permissão: {nome} -> 403")
    ok(ultimo["acao"] == "acesso_negado" and ultimo["resultado"] == "negado" and ultimo["por"] == NOVO
       and len(auditoria.listar(500)) == antes + 1, f"  recusa registrada uma vez na auditoria ({nome})")
ok(sem.get("/pdf/nao_existe.pdf").status_code == 403, "sem permissão não descobre se o PDF existe (403, não 404)")
ok(sem.get("/inventario/modelo.csv").status_code == 200, "modelo de importação em branco continua liberado")
html = sem.get("/controle-ativos").get_data(as_text=True)
ok('class="menu-export" hidden' in html, "menu Exportar escondido para quem não pode")

# ---------------------------------------------------------------- CPF, e-mail, telefone e endereço mascarados
html = sem.get("/termos").get_data(as_text=True)
ok(CPF_MASCARA in html and CPF not in html and CPF_DIGITOS not in html,
   "sem permissão: /termos mostra o CPF mascarado (nem completo, nem só dígitos, nem no data-busca)")
busca = html.split('data-busca="', 1)[1].split('"', 1)[0]
ok("ana souza" in busca and "pat-1" in busca and "456" not in busca, "  busca continua por nome e patrimônio, sem CPF")
ok(EMAIL_COL not in html, "  e-mail do colaborador escondido")
ok(CPF not in sem.get("/comparar").get_data(as_text=True), "sem permissão: /comparar com o CPF mascarado")
for nome, url, tela in (("dados do M365", f"/api/colaboradores/{ANA}", "Dados do colaborador (Microsoft 365)"),
                        ("termo pelo Controle de ativos", f"/api/inventario/{ANA}/termo", "Termo pelo Controle de ativos")):
    antes = len(auditoria.listar(500))
    r = sem.get(url)
    j = r.get_json()
    col = j.get("colaborador", j)  # /api/inventario/<id>/termo traz o colaborador aninhado
    ok(r.status_code == 200 and col.get("dados_ocultos") is True and col.get("nome") == "Ana Souza"
       and TELEFONE not in r.get_data(as_text=True) and RUA not in r.get_data(as_text=True),
       f"sem permissão: {nome} sem telefone e endereço (nome e e-mail continuam)")
    ultimo = auditoria.listar(1)[0]
    ok(ultimo["acao"] == "acesso_negado" and ultimo["resultado"] == "negado" and ultimo["por"] == NOVO
       and len(auditoria.listar(500)) == antes + 1, f"  recusa registrada uma vez na auditoria ({nome})")
    ok(tela in json.dumps(ultimo, ensure_ascii=False), f"  com a tela ({tela})")
antes = len(auditoria.listar(500))
r = sem.get(f"/comparativos/{COMP}")
ok(r.status_code == 200 and CPF_MASCARA in r.text and CPF not in r.text, "sem permissão: comparativo abre com o CPF mascarado")
ultimo = auditoria.listar(1)[0]
ok(ultimo["acao"] == "acesso_negado" and ultimo["por"] == NOVO and len(auditoria.listar(500)) == antes + 1,
   "  recusa registrada uma vez na auditoria (comparativo)")
for email, quem in ((ADMIN, "admin"), (ANTIGO, "usuário com permissão")):
    c = cliente(email)
    html = c.get("/termos").get_data(as_text=True)
    ok(CPF in html and CPF_DIGITOS in html and EMAIL_COL in html, f"{quem}: /termos com CPF completo, busca por CPF e e-mail")
    ok(CPF in c.get("/comparar").get_data(as_text=True), f"{quem}: /comparar com CPF completo")
    r = c.get(f"/api/colaboradores/{ANA}")
    ok(r.get_json().get("telefone") == TELEFONE and r.get_json().get("logradouro") == RUA
       and "dados_ocultos" not in r.get_json(), f"{quem}: dados do M365 com telefone e endereço")
    ok(auditoria.listar(1)[0]["acao"] == "colaborador_m365_consultado", f"  {quem}: consulta registrada como antes")
    j = c.get(f"/api/inventario/{ANA}/termo").get_json()
    ok(j["colaborador"].get("telefone") == TELEFONE, f"{quem}: termo pelo Controle de ativos com telefone e endereço")
    r = c.get(f"/comparativos/{COMP}")
    ok(r.status_code == 200 and CPF in r.text, f"{quem}: comparativo com CPF completo")
    ok(auditoria.listar(1)[0]["acao"] == "comparativo_aberto", f"  {quem}: abertura do comparativo registrada como antes")

# ---------------------------------------------------------------- 200 para quem pode (e a abertura fica no log)
for email, quem in ((ADMIN, "admin"), (ANTIGO, "usuário com permissão")):
    c = cliente(email)
    for nome, url in ROTAS.items():
        r = c.get(url)
        ok(r.status_code == 200, f"{quem}: {nome} -> 200")
        ultimo = auditoria.listar(1)[0]
        esperado = {"PDF de termo": "termo_pdf_aberto", "PDF para baixar": "termo_pdf_aberto",
                    "termo anexado": "anexo_aberto"}.get(nome, "exportacao_csv")
        ok(ultimo["acao"] == esperado and ultimo["por"] == email, f"  {quem}: {nome} registrado ({esperado})")

# ---------------------------------------------------------------- dar e tirar a permissão pela tela Usuários
adm = cliente(ADMIN)
r = adm.post(f"/api/usuarios/{NOVO}", json={"nome": "Novo Colaborador", "perfil": "usuario", "pode_ver_termos": True})
ok(r.status_code == 200 and acesso.pode_ver_termos(NOVO), "admin marca a permissão na tela Usuários")
ok("pode ver termos e dados pessoais: Não → Sim" in json.dumps(auditoria.listar(1)[0], ensure_ascii=False),
   "a mudança de permissão fica na auditoria (de → para)")
ok(cliente(NOVO).get(f"/pdf/{PDF}").status_code == 200, "com a permissão, o novo usuário abre o PDF")
adm.post(f"/api/usuarios/{ANTIGO}", json={"nome": "Bruno Costa", "perfil": "usuario", "pode_ver_termos": False})
ok(cliente(ANTIGO).get(f"/pdf/{PDF}").status_code == 403, "admin tira a permissão de quem já existia: 403")
lista = {u["email"]: u for u in adm.get("/api/usuarios").get_json()["usuarios"]}
ok(lista[NOVO]["pode_ver_termos"] is True and lista[ANTIGO]["pode_ver_termos"] is False,
   "tela Usuários mostra a permissão de cada um")
ok(cliente(NOVO).post("/api/usuarios/" + NOVO, json={"nome": "Novo Colaborador", "pode_ver_termos": True}).status_code == 403,
   "usuário comum não consegue se dar a permissão")

# ---------------------------------------------------------------- Auditoria
os.environ["AUDITORIA_LEITORES"] = ""
ok(cliente(ANTIGO).get("/auditoria").status_code == 403, "AUDITORIA_LEITORES vazio: usuário comum -> 403")
ok("Auditoria</a>" not in cliente(ANTIGO).get("/termos").get_data(as_text=True), "  e o menu Auditoria some")
ok(cliente(ADMIN).get("/auditoria").status_code == 200, "AUDITORIA_LEITORES vazio: administrador -> 200")
for url in ("/api/auditoria", "/auditoria/exportar.csv", "/auditoria/evidencias.zip"):
    ok(cliente(ANTIGO).get(url).status_code == 403, f"usuário comum: {url} -> 403")
os.environ["AUDITORIA_LEITORES"] = ANTIGO
ok(cliente(ANTIGO).get("/auditoria").status_code == 200, "na lista AUDITORIA_LEITORES: usuário comum -> 200")
ok(cliente(ADMIN).get("/auditoria").status_code == 403, "com a lista preenchida, vale só a lista (admin fora -> 403)")
ok(cliente(ANTIGO).get("/auditoria/exportar.csv").status_code == 200, "leitor exporta a auditoria")
ok(auditoria.listar(1)[0]["acao"] == "auditoria_exportada", "exportação da auditoria registrada")
print("Todos os testes de permissões passaram.")

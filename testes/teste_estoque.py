"""Testa o estoque, o descarte e a exclusão de termos com auditoria. Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_estoque.py
"""
import json, os, re, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
os.environ["ESTOQUE_ALERTA_EMAILS"] = ""
import app as m, acesso, auditoria, diretorio, estoque, gerador, inventario, liberacao
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)


def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)


tmp = tempfile.mkdtemp()
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
auditoria.PASTA = os.path.join(tmp, "auditoria")
estoque.ASSINCRONO = False
emails = []
liberacao.enviar_email = lambda para, assunto, texto: emails.append((para, assunto, texto))

ANA = "11111111-1111-1111-1111-111111111111"
EMAIL_ANA = "ana@empresa.com.br"
contas = [{"id": ANA, "nome": "Ana Souza", "email": EMAIL_ANA, "setor": "Financeiro", "cargo": "", "inicio": ""}]
diretorio.listar_todos = lambda atualizar=False: contas

email = next(iter(acesso.USUARIOS))
os.environ["AUDITORIA_LEITORES"] = email  # sem a lista, só administradores veem a Auditoria
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))
post = lambda url, corpo=None: c.post(url, json=corpo or {}, headers={"Origin": "http://localhost"})
visao = lambda: c.get("/api/estoque").json
linha = lambda nome: next(l for l in visao()["linhas"] if nome in l["nome"])
saldo = lambda nome: linha(nome)["saldo"]
alertas = lambda: [e for e in emails if "abaixo do ideal" in e[1]]

NOTE = {"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "estado": "Bom"}

# ---------- cadastro e telas
ok(c.get("/estoque").status_code == 200 and c.get("/auditoria").status_code == 200, "telas abrem")
ok(post("/api/estoque/linhas", {"tipo": "Notebook", "saldo": 5}).json["ok"] is False, "ativo sem modelo é recusado")
ok(post("/api/estoque/linhas", {"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "saldo": 5, "ideal": 4, "local": "TI"}).json["ok"], "cadastra ativo")
ok(post("/api/estoque/linhas", {"tipo": "Notebook", "marca_modelo": "dell g15-5530", "saldo": 1}).json["ok"] is False, "modelo duplicado (escrito diferente) é recusado")
ok(saldo("G15") == 5 and linha("G15")["situacao"] == "ok" and not alertas(), "saldo inicial sem alerta")
L = linha("G15")["id"]
ok(post(f"/api/estoque/linhas/{L}", {"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "ideal": 3, "local": "Sala TI"}).json["ok"]
   and linha("G15")["ideal"] == 3 and linha("G15")["local"] == "Sala TI" and saldo("G15") == 5, "edita sem mexer no saldo")
ok(post(f"/api/estoque/linhas/{L}/movimento", {"tipo": "saida", "quantidade": 99, "motivo": "x"}).json["ok"] is False, "saída maior que o saldo é recusada")
ok(post(f"/api/estoque/linhas/{L}/movimento", {"tipo": "ajuste", "quantidade": 5, "motivo": "contagem"}).json["ok"] is False, "ajuste sem diferença é recusado")
ok(post(f"/api/estoque/linhas/{L}/movimento", {"tipo": "entrada", "quantidade": 1, "motivo": "NF 1"}).json["ok"] and saldo("G15") == 6, "entrada soma")
ok(post(f"/api/estoque/linhas/{L}/movimento", {"tipo": "ajuste", "quantidade": 4, "motivo": "contagem"}).json["ok"] and saldo("G15") == 4, "ajuste define o saldo contado")

# ---------- entrega pelo Controle e alerta
r = post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "P1"})
ok(r.json["ok"] and saldo("G15") == 3, "incluir em posse tira do estoque")
ok(not alertas(), "no ideal ainda não alerta")
ok(c.get("/").status_code == 200, "página com o selo do menu abre")
item2 = post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "P2"})
ok(saldo("G15") == 2 and len(alertas()) == len(acesso.USUARIOS), "abaixo do ideal: e-mail para os usuários")
ok("repor" in json.dumps(visao()) or linha("G15")["sugestao"] >= 1, "sugere reposição")
post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "P3"})
ok(saldo("G15") == 1 and len(alertas()) == len(acesso.USUARIOS), "não repete o alerta enquanto continua baixo")
post(f"/api/estoque/linhas/{L}/movimento", {"tipo": "entrada", "quantidade": 5})
ok(saldo("G15") == 6 and linha("G15")["alerta_em"] == "", "reposição rearma o alerta")
ok(post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "P4", "usar_estoque": False}).json["ok"] and saldo("G15") == 6,
   "item que a pessoa já tinha não sai do estoque")

# ---------- baixa
ana = c.get(f"/api/inventario/{ANA}").json
itens = {i["patrimonio"]: i["id"] for i in ana["itens"]}
ok(post(f"/api/inventario/{ANA}/itens/{itens['P1']}/baixa", {"motivo": "engano", "obs": "lançado errado"}).json["ok"] and saldo("G15") == 7,
   "baixa por engano devolve ao saldo")
ok(post(f"/api/inventario/{ANA}/itens/{itens['P2']}/baixa", {"motivo": "devolvido", "obs": "ok", "destino": "estoque"}).json["ok"] and saldo("G15") == 8,
   "devolução volta ao estoque")
ok(post(f"/api/inventario/{ANA}/itens/{itens['P3']}/baixa", {"motivo": "devolvido", "obs": "tela ruim", "destino": "descarte"}).json["ok"] and saldo("G15") == 8,
   "devolução para descarte não volta ao saldo")
x = visao()["descartes"][0]
ok(x["status"] == "aguardando" and x["patrimonio"] == "P3" and x["colaborador"] == "Ana Souza", "fica aguardando descarte")

# ---------- termo e Controle sem contar duas vezes
ck = lambda s: {"fisico": {"tela": {"status": s}}, "funcional": {}}
termo = lambda tipo, pat, st="ok": {"tipo_termo": tipo, "colaborador": {"nome": "Ana Souza"},
                                    "ativos": [{**NOTE, "patrimonio": pat, "checklist": ck(st)}], "acessorios": []}
posse = lambda: m._posse_por_email(EMAIL_ANA)
estoque.registrar_termo("Termo_A", termo("entrega", "P9"), EMAIL_ANA, posse(), email)
ok(saldo("G15") == 7, "termo de entrega tira do estoque")
r = post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "P9"})
ok(r.json["ok"] and saldo("G15") == 7, "incluir depois do termo não desconta de novo")
estoque.registrar_termo("Termo_B", termo("entrega", "P9"), EMAIL_ANA, posse(), email)
ok(saldo("G15") == 7, "termo de item já em posse não desconta")
estoque.registrar_termo("Termo_C", termo("devolucao", "P9"), EMAIL_ANA, posse(), email)
ok(saldo("G15") == 8, "termo de devolução põe de volta")
i9 = next(i["id"] for i in c.get(f"/api/inventario/{ANA}").json["itens"] if i["patrimonio"] == "P9")
post(f"/api/inventario/{ANA}/itens/{i9}/baixa", {"motivo": "devolvido", "obs": "ok", "destino": "estoque"})
ok(saldo("G15") == 8, "baixa depois do termo de devolução não soma de novo")
estoque.registrar_termo("Termo_D", termo("devolucao", "P8", "avaria"), EMAIL_ANA, posse(), email)
ok(saldo("G15") == 8 and any(mv["tipo"] == "aviso" for mv in visao()["movimentos"]), "devolução com avaria não volta e fica registrada")
antes = os.path.exists(estoque._arquivo())
estoque.registrar_termo("Termo_E", {"tipo_termo": "entrega", "colaborador": {"nome": "X"},
                                    "ativos": [{"tipo": "Desktop", "marca_modelo": "Sem cadastro"}], "acessorios": []}, "x@x", [], email)
ok(antes and saldo("G15") == 8, "item sem cadastro não mexe no estoque")

# ---------- descarte
pad = {"motivo": "depreciado", "quantidade": 2, "linha_id": L, "patrimonio": ""}
ok(post("/api/estoque/descartes", {**pad, "quantidade": 99}).json["ok"] is False, "descarte acima do saldo é recusado")
ok(post("/api/estoque/descartes", pad).json["ok"] and saldo("G15") == 6, "separar para descarte tira do saldo")
d1 = visao()["descartes"][0]
ok(post(f"/api/estoque/descartes/{d1['id']}/cancelar", {"motivo": ""}).json["ok"] is False, "cancelar exige motivo")
ok(post(f"/api/estoque/descartes/{d1['id']}/cancelar", {"motivo": "foi consertado"}).json["ok"] and saldo("G15") == 8, "cancelar devolve ao saldo")
post("/api/estoque/descartes", pad)
d2 = visao()["descartes"][0]
final = {"data_descarte": gerador.hoje().isoformat(), "destino": "reciclagem", "local_descarte": "EcoTech Cidade",
         "documento": "CERT-77", "sanitizacao": "destruido"}
ok(post(f"/api/estoque/descartes/{d2['id']}/concluir", {**final, "destino": ""}).json["ok"] is False, "concluir exige destino")
ok(post(f"/api/estoque/descartes/{d2['id']}/concluir", {**final, "local_descarte": ""}).json["ok"] is False, "concluir exige o local")
ok(post(f"/api/estoque/descartes/{d2['id']}/concluir", {**final, "data_descarte": "2999-01-01"}).json["ok"] is False, "data no futuro é recusada")
ok(post(f"/api/estoque/descartes/{d2['id']}/concluir", final).json["ok"], "conclui com destino final")
d2 = visao()["descartes"][0]
ok(d2["status"] == "descartado" and d2["final"]["local"] == "EcoTech Cidade" and d2["destino_rotulo"].startswith("Reciclagem"), "destino final gravado")
ok(saldo("G15") == 6, "concluir não mexe de novo no saldo")
ok(post(f"/api/estoque/descartes/{d2['id']}/cancelar", {"motivo": "tentativa"}).json["ok"] is False, "descarte concluído não pode ser cancelado")
ok(post(f"/api/estoque/descartes/{d2['id']}/concluir", {**final, "documento": "CERT-78"}).json["ok"]
   and "corrigidos" in visao()["descartes"][0]["historico"][-1]["texto"], "correção fica no histórico")
ok(post("/api/estoque/descartes", {"motivo": "obsoleto", "tipo": "Monitor", "marca_modelo": "AOC velho", "ja_descartado": True, **final}).json["ok"]
   and visao()["descartes"][0]["status"] == "descartado" and saldo("G15") == 6, "descarte avulso já concluído")
ok(auditoria.listar()[0]["acao"] == "ativo_descartado", "descarte vai para a auditoria")
for o in ("", "?o=movimentos", "?o=descartes"):
    ok(c.get("/estoque/exportar.csv" + o).status_code == 200, f"exporta CSV {o or 'saldo'}")

# ---------- exclusão de termo
def criar_termo(base, d4=None):
    with open(os.path.join(tmp, base + ".pdf"), "wb") as f:
        f.write(b"%PDF-teste")
    with open(os.path.join(tmp, base + ".json"), "w", encoding="utf-8") as f:
        json.dump({"gerado_em": "2026-11-01T10:00:00-03:00", "gerado_por": email, "data_preenchimento": "2026-11-01",
                   "email_colaborador": EMAIL_ANA, "pdf": base + ".pdf", "d4sign": d4 or {"modo": "simulacao", "enviado": False},
                   "dados": {"tipo_termo": "entrega", "colaborador": {"nome": "Ana Souza", "cpf": "529.982.247-25"},
                             "ativos": [{**NOTE, "patrimonio": "Z1"}], "acessorios": []}}, f)

BASE = "Termo_Responsabilidade_Ana_Souza_20261101_100000"
existe = lambda b: os.path.exists(os.path.join(tmp, b + ".json")),
existe = lambda b: os.path.exists(os.path.join(tmp, b + ".json")) or os.path.exists(os.path.join(tmp, b + ".pdf"))
codigo = lambda: re.search(r"\d{6}", emails[-1][1]).group()
criar_termo(BASE)
estoque.registrar_termo(BASE, {"tipo_termo": "entrega", "colaborador": {"nome": "Ana Souza"}, "ativos": [{**NOTE, "patrimonio": "Z1"}], "acessorios": []},
                        EMAIL_ANA, posse(), email)
ok(saldo("G15") == 5, "termo a excluir tirou do estoque")
ok(b"excluir" in c.get("/termos").data, "botão de excluir aparece")
url = f"/api/termos/{BASE}/excluir"
ok(post(url + "/codigo", {"motivo": "curto"}).status_code == 400 and not any("EXCLUIR" in e[1] for e in emails), "motivo curto não envia código")
MOTIVO = "Termo gerado com dados de outra pessoa"
r = post(url + "/codigo", {"motivo": MOTIVO})
ok(r.json["ok"] and "EXCLUIR" in emails[-1][1] and emails[-1][0] == email, "código vai para o e-mail de quem está logado")
ok("NÃO poderá ser desfeita" in emails[-1][2] and "Ana Souza" in emails[-1][2], "e-mail avisa que não tem volta e diz qual termo")
cod = codigo()
ok(post(url, {"motivo": MOTIVO, "codigo": cod}).status_code == 400 and existe(BASE), "sem o aceite não exclui")
ok(post(url, {"motivo": MOTIVO, "ciente": True, "codigo": "000000" if cod != "000000" else "111111"}).status_code == 400 and existe(BASE), "código errado não exclui")
ok(auditoria.listar()[0]["acao"] == "exclusao_codigo_invalido", "tentativa errada fica no log")
OUTRO = "Termo_Devolucao_Outro_20261101_100000"
criar_termo(OUTRO)
ok(post(f"/api/termos/{OUTRO}/excluir", {"motivo": MOTIVO, "ciente": True, "codigo": cod}).status_code == 400 and existe(OUTRO), "código de um termo não serve para outro")
r = post(url, {"motivo": MOTIVO, "ciente": True, "codigo": cod})
ok(r.json["ok"] and not existe(BASE), "código certo apaga PDF e registro")
ok(saldo("G15") == 6, "excluir o termo devolve ao estoque")
a = auditoria.listar()[0]
t = a["detalhes"]["termo"]
ok(a["acao"] == "termo_excluido" and a["por"] == email and a["detalhes"]["motivo"] == MOTIVO and a["em"] and a["navegador"] is not None, "log: quem, quando e motivo")
ok(t["colaborador"] == "Ana Souza" and t["cpf_mascarado"] == "***.982.247-**" and len(t["sha256_pdf"]) == 64 and "529.982" not in json.dumps(a), "log: resumo com CPF mascarado e hash do PDF")
ok(post(url, {"motivo": MOTIVO, "ciente": True, "codigo": cod}).status_code == 404, "não exclui duas vezes")
ok(c.get("/auditoria").status_code == 200 and any(r["acao_rotulo"] == "Termo excluído" for r in c.get("/api/auditoria").json["registros"]),
   "aparece na tela de auditoria")
ok(c.get("/auditoria/exportar.csv").status_code == 200, "exporta o log")

ASS = "Termo_Responsabilidade_Assinado_20261101_100000"
criar_termo(ASS, {"enviado": True, "status": "finalizado"})
ok(post(f"/api/termos/{ASS}/excluir/codigo", {"motivo": MOTIVO}).status_code == 409 and existe(ASS), "termo assinado não pode ser excluído")
AND = "Termo_Responsabilidade_EmAndamento_20261101_100000"
criar_termo(AND, {"enviado": True})
ok(post(f"/api/termos/{AND}/excluir/codigo", {"motivo": MOTIVO}).status_code == 409 and existe(AND), "termo em assinatura não pode ser excluído")
ok('disabled title="Termo já assinado' in c.get("/termos").get_data(as_text=True), "botão fica desativado para termo assinado")
ok(c.post("/api/termos/..%2Fsegredo/excluir/codigo", json={"motivo": MOTIVO}).status_code == 404, "não sai da pasta de termos")
ok(post("/api/termos/inventario/excluir/codigo", {"motivo": MOTIVO}).status_code == 404, "só aceita arquivos de termo")
semlogin = m.app.test_client()
ok(semlogin.post(url + "/codigo", json={"motivo": MOTIVO}).status_code == 401, "sem login: 401")

# ---------- categoria, em uso, sem contagem e exclusão de item
ok(post("/api/estoque/linhas", {"tipo": "Outro", "descricao": "Cabo de Rede", "grupo": "Cabos", "saldo_texto": "Muitos", "ideal": 5}).json["ok"], "cadastra item sem contagem exata")
ok(linha("Cabo de Rede")["situacao"] == "sem_contagem" and linha("Cabo de Rede")["grupo"] == "Cabos", "sem contagem não aparece como zerado")
antes_alertas = len(alertas())
CR = linha("Cabo de Rede")["id"]
ok(post(f"/api/estoque/linhas/{CR}/movimento", {"tipo": "saida", "quantidade": 2, "motivo": "uso interno"}).json["ok"] and len(alertas()) == antes_alertas
   and linha("Cabo de Rede")["situacao"] == "sem_contagem", "saída de item sem contagem não trava nem alerta")
ok(post(f"/api/estoque/linhas/{CR}/movimento", {"tipo": "ajuste", "quantidade": 30, "motivo": "contagem"}).json["ok"]
   and saldo("Cabo de Rede") == 30 and not linha("Cabo de Rede")["saldo_texto"] and linha("Cabo de Rede")["situacao"] == "ok", "contagem substitui o texto")
ok(post("/api/estoque/linhas", {"tipo": "HUB USB", "grupo": "Adaptadores", "saldo": 4, "em_uso": 1}).json["ok"] and linha("HUB USB")["em_uso"] == 1, "guarda a quantidade em uso")
H = linha("HUB USB")["id"]
campos = {"tipo": "HUB USB", "grupo": "Periféricos", "em_uso": 2, "ideal": 0, "saldo": 3}
ok(post(f"/api/estoque/linhas/{H}", campos).json["ok"] and saldo("HUB USB") == 3 and linha("HUB USB")["em_uso"] == 2 and linha("HUB USB")["grupo"] == "Periféricos", "editar corrige categoria e quantidades")
ok(any(x["tipo"] == "ajuste" and x["motivo"] == "Quantidade corrigida no cadastro" for x in visao()["movimentos"]), "correção da quantidade vira movimentação")
estoque.entrega_posse({"id": "itemhub", "tipo": "HUB USB", "marca_modelo": "C3TECH HU-230BK", "quantidade": 1}, EMAIL_ANA, "Ana Souza", email)
ok(saldo("HUB USB") == 2 and linha("HUB USB")["em_uso"] == 3, "entrega de outro modelo baixa da linha genérica e soma em uso")
estoque.estornar_item("itemhub", email, "engano")
ok(saldo("HUB USB") == 3 and linha("HUB USB")["em_uso"] == 2, "estorno volta saldo e em uso")

ex = f"/api/estoque/linhas/{H}/excluir"
MOT_ITEM = "Item cadastrado em duplicidade"
ok(post(ex + "/codigo", {"motivo": "curto"}).status_code == 400, "exclusão de item exige motivo")
n_emails = len(emails)
r = post(ex + "/codigo", {"motivo": MOT_ITEM})
ok(r.json["ok"] and len(emails) == n_emails + 1 and "EXCLUIR um item" in emails[-1][1] and "NÃO poderá ser desfeita" in emails[-1][2], "código enviado por e-mail com aviso")
cod_item = codigo()
ok(post(ex, {"motivo": MOT_ITEM, "codigo": cod_item}).status_code == 400 and linha("HUB USB"), "sem ciência não exclui")
errado = "000000" if cod_item != "000000" else "111111"
ok(post(ex, {"motivo": MOT_ITEM, "ciente": True, "codigo": errado}).status_code == 400 and linha("HUB USB"), "código errado não exclui item")
ok(auditoria.listar()[0]["acao"] == "exclusao_item_codigo_invalido", "código errado de item fica no log")
ok(post(f"/api/estoque/linhas/{CR}/excluir", {"motivo": MOT_ITEM, "ciente": True, "codigo": cod_item}).status_code == 400 and linha("Cabo de Rede"), "código de um item não serve para outro")
ok(post(ex, {"motivo": MOT_ITEM, "ciente": True, "codigo": cod_item}).json["ok"] and not any(l["id"] == H for l in visao()["linhas"]), "código certo exclui o item")
a = auditoria.listar()[0]
ok(a["acao"] == "item_estoque_excluido" and a["por"] == email and a["detalhes"]["motivo"] == MOT_ITEM and "HUB USB" in a["detalhes"]["item"], "log registra quem, motivo e item")
ok(any(x["tipo"] == "exclusao" and x["produto"] == "HUB USB" for x in visao()["movimentos"]), "histórico mantém a exclusão")
ok(post(ex + "/codigo", {"motivo": MOT_ITEM}).status_code == 400, "item já excluído não pede código")
ok(post("/api/estoque/linhas", {"tipo": "HUB USB", "saldo": 1}).json["ok"], "item excluído pode ser cadastrado de novo")
CD = linha("Cabo de Rede")["id"]
ok(post("/api/estoque/descartes", {"linha_id": CD, "quantidade": 1, "motivo": "depreciado"}).json["ok"], "separa para descarte")
ok(post(f"/api/estoque/linhas/{CD}/excluir/codigo", {"motivo": MOT_ITEM}).status_code == 400, "item aguardando descarte não pode ser excluído")
ok(c.get("/estoque/exportar.csv").status_code == 200, "exporta saldo com as novas colunas")
ok(semlogin.post(ex + "/codigo", json={"motivo": MOT_ITEM}).status_code == 401, "exclusão de item sem login: 401")

# ---------- integridade do log
ok(auditoria.verificar()["ok"], "encadeamento do log confere")
arq = auditoria._arquivo()
texto = open(arq, encoding="utf-8").read()
open(arq, "w", encoding="utf-8").write(texto.replace(MOTIVO, "Motivo adulterado", 1))
v = auditoria.verificar()
ok(not v["ok"] and v["quebra_em"], "alterar o arquivo do log é detectado")
ok("alterado por fora" in c.get("/auditoria").get_data(as_text=True), "tela avisa da adulteração")

print("Tudo certo.")

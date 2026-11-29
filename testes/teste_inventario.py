"""Testa o Controle de ativos com o Microsoft 365 simulado (não acessa a Microsoft).

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_inventario.py
"""
import os, sys, tempfile
from datetime import timedelta
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, diretorio, gerador, inventario
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

tmp = tempfile.mkdtemp()
inventario.PASTA = os.path.join(tmp, "inventario")
inventario.ARQUIVO = os.path.join(inventario.PASTA, "inventario.json")
m.SAIDA = tmp
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/

ANA = "11111111-1111-1111-1111-111111111111"
BIA = "22222222-2222-2222-2222-222222222222"
contas = [{"id": ANA, "nome": "Ana Souza", "email": "ana@empresa.com.br", "setor": "Financeiro", "cargo": "", "inicio": ""},
          {"id": BIA, "nome": "Bia Lima", "email": "bia@empresa.com.br", "setor": "Vendas", "cargo": "", "inicio": ""}]
diretorio.listar_todos = lambda atualizar=False: contas
diretorio.colaborador = lambda id_: {"nome": "Ana Souza", "email": "ana@empresa.com.br", "cep": "", "cidade": "Cidade"}

ok(m.app.test_client().get("/api/inventario").status_code == 401, "sem login: 401")
email = next(iter(acesso.USUARIOS))
acesso.definir_senha(email, "SenhaForte123")
c = m.app.test_client()
with c.session_transaction() as s:
    s.update(usuario=email, versao=acesso.versao(email))
post = lambda url, corpo: c.post(url, json=corpo, headers={"Origin": "http://localhost"})

ok(c.get("/controle-ativos").status_code == 200, "tela abre")
j = c.get("/api/inventario").json
ana = next(l for l in j["colaboradores"] if l["id"] == ANA)
ok(len(j["colaboradores"]) == 2 and ana["pendencias"][0]["texto"] == "Ativos em posse não informados",
   "todos do M365 aparecem; sem itens = pendente")
ok("Notebook" in j["catalogo"] and "Mouse" in j["catalogo"], "catálogo de modelos por tipo")

# Cadastro de modelos (ativos e acessórios)
r = post("/api/inventario/modelos", {"tipo": "Mouse", "modelo": "  logitech   m720 "})
ok(r.json["ok"] and r.json["modelo"]["modelo"] == "LOGITECH M720", "cadastra acessório já no padrão (MARCA + código)")
r = post("/api/inventario/modelos", {"tipo": "Monitor", "modelo": "samsung 24 pol s24c310"})
ok(r.json["ok"] and r.json["modelo"]["modelo"] == 'SAMSUNG 24" S24C310', 'monitor no padrão MARCA TAMANHO" MODELO')
ok(not post("/api/inventario/modelos", {"tipo": "Monitor", "modelo": "Samsung S24C310"}).json["ok"], "monitor sem tamanho recusado")
ok(not post("/api/inventario/modelos", {"tipo": "Mouse", "modelo": "M720"}).json["ok"], "sem marca recusado")
ok(not post("/api/inventario/modelos", {"tipo": "Mouse", "modelo": "Logitech M720"}).json["ok"], "modelo repetido recusado")
ok(not post("/api/inventario/modelos", {"tipo": "Kit Mouse e Teclado", "modelo": "Logitech MK235"}).json["ok"],
   "modelo que já está na lista padrão recusado")
ok(not post("/api/inventario/modelos", {"tipo": "Outro", "modelo": "X 1"}).json["ok"], "tipo Outro não tem lista")
ok(not post("/api/inventario/modelos", {"tipo": "Mouse", "modelo": ""}).json["ok"], "modelo vazio recusado")
P = inventario.padronizar_modelo
ok(P("Notebook", "dell inspiron 15 3530") == "DELL Inspiron 15 3530" and P("Notebook", "lenovo v15 g5 IRL") == "LENOVO V15 G5 IRL"
   and P("Monitor", "aoc 21.5 pol 22b35hm23/57") == 'AOC 21,5" 22B35HM23/57' and P("Monitor", "LG 27 27ul500") == 'LG 27" 27UL500'
   and P("Mouse", "logitech mx master 3s") == "LOGITECH MX Master 3S", "padronização dos nomes")
ok(all(P(t, m) == m for t, ms in gerador.MODELOS.items() for m in ms), "lista padrão do termo já segue o padrão")
ok(all(P(t, m) == m if " " in m else m == m.upper() for t, ms in inventario.MARCAS_PERIFERICO.items() for m in ms),
   "lista de periféricos já segue o padrão")
jm = c.get("/api/inventario/modelos").json
ok("LOGITECH M720" in jm["catalogo"]["Mouse"] and 'SAMSUNG 24" S24C310' in jm["catalogo"]["Monitor"],
   "cadastrados entram no catálogo do controle")
ok('SAMSUNG 24" S24C310' in inventario.modelos_por_tipo()["Monitor"] and "LOGITECH M720" in inventario.modelos_por_tipo()["Mouse"],
   "cadastrados entram nas listas do termo")
mid = next(x["id"] for x in jm["modelos"] if x["modelo"] == "LOGITECH M720")
ok(post(f"/api/inventario/modelos/{mid}/remover", {}).json["ok"], "remove modelo da lista")
ok("LOGITECH M720" not in c.get("/api/inventario/modelos").json["catalogo"]["Mouse"], "removido sai do catálogo")
ok(post("/api/inventario/modelos", {"tipo": "Mouse", "modelo": "Logitech M720"}).json["ok"], "removido pode ser cadastrado de novo")
ok(c.get("/").status_code == 200, "formulário do termo abre com os modelos cadastrados")

NOTE = {"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "patrimonio": "PAT-001", "estado": "Bom", "desde": "2022-05-10"}
r = post(f"/api/inventario/{ANA}/itens", NOTE)
ok(r.json["ok"], "inclui notebook")
ok(not post(f"/api/inventario/{BIA}/itens", {**NOTE, "patrimonio": "pat 001"}).json["ok"],
   "mesmo patrimônio (escrito diferente) não fica com duas pessoas")
ok(not post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "X", "estado": "Péssimo"}).json["ok"], "estado inválido recusado")
ok(not post(f"/api/inventario/{ANA}/itens", {**NOTE, "patrimonio": "X", "desde": "2999-01-01"}).json["ok"], "data no futuro recusada")
ok(post(f"/api/inventario/{ANA}/itens", {"tipo": "Mouse", "estado": "Bom", "quantidade": 2}).json["ok"], "inclui acessório sem patrimônio")
ok(c.post(f"/api/inventario/{ANA}/itens", json=NOTE, headers={"Origin": "http://outro.site"}).status_code == 403,
   "POST de outro site é recusado")
ok(c.post("/api/inventario/../../x/itens", json=NOTE).status_code in (403, 404), "id inválido")

d = c.get(f"/api/inventario/{ANA}").json
ok([p["texto"] for p in d["pendencias"]] == ["Sem termo de entrega"], "com itens e sem termo: pendente")
note = next(i for i in d["itens"] if i["tipo"] == "Notebook")

# termo gerado com os mesmos itens -> só falta a assinatura
m._salvar_registro(os.path.join(tmp, "T1.json"), {
    "gerado_em": "2026-10-01T10:00:00-03:00", "email_colaborador": "ANA@empresa.com.br", "pdf": "T1.pdf", "d4sign": {},
    "dados": {"tipo_termo": "entrega", "ativos": [{"tipo": "Notebook", "patrimonio": "PAT-001"}],
              "acessorios": [{"tipo": "Mouse", "quantidade": 2}]}})
d = c.get(f"/api/inventario/{ANA}").json
ok([p["nivel"] for p in d["pendencias"]] == ["atencao"] and "não enviado" in d["pendencias"][0]["texto"],
   "termo confere com os itens; só aviso de assinatura")

# troca por mau uso: tira 3 pontos; o novo notebook substitui o antigo
r = post(f"/api/inventario/{ANA}/itens/{note['id']}/troca", {"motivo": "mau_uso", "descricao": "Tela trincada",
         "data": gerador.hoje().isoformat(), "novo": {"tipo": "Notebook", "marca_modelo": "LENOVO V15 G4",
                                                     "patrimonio": "PAT-002", "estado": "Novo (Lacrado)"}})
ok(r.json["ok"], "troca registrada")
ok(not post(f"/api/inventario/{ANA}/itens/{note['id']}/troca", {"motivo": "mau_uso", "descricao": "x",
            "data": gerador.hoje().isoformat(), "novo": NOTE}).json["ok"], "item que já saiu não é trocado de novo")
d = c.get(f"/api/inventario/{ANA}").json
ok(d["nota"]["nota"] == 7.0 and d["nota"]["faixa"] == "Bom", "mau uso: nota 10 → 7")
ok(any(p["texto"] == "Sem termo de entrega para: Notebook LENOVO V15 G4 (patr. PAT-002)" for p in d["pendencias"]),
   "depois da troca o notebook novo fica sem termo")
ok(d["baixados"][0]["patrimonio"] == "PAT-001" and d["trocas"][0]["antigo"]["patrimonio"] == "PAT-001",
   "item antigo vai para o histórico")
ok([e["acao"] for e in d["eventos"]][:2] == ["troca", "inclusao"], "eventos de auditoria")
ok(post(f"/api/inventario/{BIA}/itens", {**NOTE, "patrimonio": "PAT-001"}).json["ok"], "patrimônio trocado pode ir para outra pessoa")

note2 = next(i for i in d["itens"] if i["tipo"] == "Notebook")
post(f"/api/inventario/{ANA}/itens/{note2['id']}/troca", {"motivo": "dano_acidental", "descricao": "Caiu",
     "data": gerador.hoje().isoformat(), "novo": {**NOTE, "patrimonio": "PAT-003"}})
ok(c.get(f"/api/inventario/{ANA}").json["nota"]["nota"] == 4.5, "reincidência no mesmo tipo em 12 meses: −1,5 −1 extra")
antiga = [{"motivo": "perda", "tipo": "Notebook", "data": (gerador.hoje() - timedelta(days=800)).isoformat()}]
ok(inventario.nota(antiga)["nota"] == 10, "trocas com mais de 24 meses não contam")
ok(inventario.nota([{"motivo": "vida_util", "tipo": "Notebook", "data": gerador.hoje().isoformat()}])["nota"] == 10,
   "fim da vida útil não afeta a nota")
ok(not post(f"/api/inventario/{ANA}/itens/{note2['id']}/troca", {"motivo": "xyz"}).json["ok"], "motivo inválido")

# a nota sobe: perda diminui com o tempo e pontos positivos recuperam pontos (sem passar de 10)
dias = lambda n: (gerador.hoje() - timedelta(days=n)).isoformat()
ok(inventario.nota([{"motivo": "mau_uso", "tipo": "Notebook", "data": dias(300)}])["nota"] == 7, "até 12 meses: perda inteira")
ok(inventario.nota([{"motivo": "mau_uso", "tipo": "Notebook", "data": dias(547)}])["nota"] == 8.5, "18 meses: metade da perda")
ok(inventario.nota([{"motivo": "mau_uso", "tipo": "Notebook", "data": dias(10)}],
                   bonus=[{"motivo": "cuidado_exemplar", "data": dias(5)}, {"motivo": "vistoria_ok", "data": dias(3)}])["nota"] == 8.5,
   "pontos positivos fazem a nota subir")
ok(inventario.nota([], bonus=[{"motivo": "cuidado_exemplar", "data": dias(5)}])["nota"] == 10, "nota nunca passa de 10")
ok(inventario.nota([{"motivo": "perda", "tipo": "Notebook", "data": dias(10)}],
                   bonus=[{"motivo": "orientacao", "data": dias(5)}, {"motivo": "orientacao", "data": dias(4)}])["nota"] == 7,
   "limite por ano do mesmo ponto positivo")
ok(inventario.nota([{"motivo": "perda", "tipo": "Notebook", "data": dias(10)}],
                   bonus=[{"motivo": "vistoria_ok", "data": dias(400)}])["nota"] == 6.5, "ponto positivo vale 12 meses")
antes = c.get(f"/api/inventario/{ANA}").json["nota"]["nota"]
hoje_iso = gerador.hoje().isoformat()
ok(not post(f"/api/inventario/{ANA}/bonus", {"motivo": "vistoria_ok", "data": hoje_iso}).json["ok"], "ponto positivo exige descrição")
ok(post(f"/api/inventario/{ANA}/bonus", {"motivo": "vistoria_ok", "data": hoje_iso, "descricao": "Vistoria ok"}).json["ok"],
   "registra ponto positivo")
d = c.get(f"/api/inventario/{ANA}").json
ok(d["nota"]["nota"] == antes + 0.5 and d["bonus"][0]["rotulo"] == "Vistoria aprovada", "nota subiu 0,5")
ok(post(f"/api/inventario/{ANA}/bonus/{d['bonus'][0]['id']}/cancelar", {"motivo": "engano"}).json["ok"]
   and c.get(f"/api/inventario/{ANA}").json["nota"]["nota"] == antes, "ponto positivo cancelado deixa de contar")

mouse = next(i for i in c.get(f"/api/inventario/{ANA}").json["itens"] if i["tipo"] == "Mouse")
ok(not post(f"/api/inventario/{ANA}/itens/{mouse['id']}/baixa", {"motivo": "devolvido"}).json["ok"], "baixa exige descrição")
antes = c.get(f"/api/inventario/{ANA}").json["nota"]["nota"]
ok(post(f"/api/inventario/{ANA}/itens/{mouse['id']}/baixa", {"motivo": "devolvido", "obs": "Devolvido ao TI", "conservado": True}).json["ok"], "baixa")
ok(c.get(f"/api/inventario/{ANA}").json["nota"]["nota"] == antes + 1, "devolução bem conservada: +1 automático")
ok(not post(f"/api/inventario/{ANA}/situacao", {"situacao": "sem_ativos"}).json["ok"], "não marca 'sem ativos' com item em posse")

# exportação com proteção contra fórmula no Excel
post(f"/api/inventario/{BIA}/itens", {"tipo": "Teclado", "estado": "Bom", "obs": "=HYPERLINK(\"x\")"})
csv_txt = c.get("/inventario/exportar.csv").get_data(as_text=True)
ok("'=HYPERLINK" in csv_txt and "Ana Souza" in csv_txt, "CSV exportado neutraliza fórmulas")
ok("Mau uso" in c.get("/inventario/exportar.csv?o=trocas").get_data(as_text=True), "CSV de trocas")

# importação: confere primeiro, grava só ao confirmar
planilha = ("email;tipo;marca_modelo;patrimonio;estado;quantidade;desde\n"
            "bia@empresa.com.br;notebook;DELL Inspiron 15 3520;PAT-900;bom;1;01/03/2024\n"
            "bia@empresa.com.br;Webcam;Logitech C920;;;1;\n"
            "ninguem@empresa.com.br;Mouse;;;Bom;1;\n"
            "bia@empresa.com.br;Monitor;LG;PAT-003;Bom;1;\n").encode("cp1252")
from io import BytesIO
envia = lambda conf: c.post("/api/inventario/importar", data={"arquivo": (BytesIO(planilha), "ativos.csv"), "confirmar": conf},
                            headers={"Origin": "http://localhost"}).json
r = envia("0")
ok([l["status"] for l in r["linhas"]] == ["ok", "aviso", "erro", "erro"], "conferência linha a linha")
ok("PAT-900" not in c.get("/inventario/exportar.csv").get_data(as_text=True), "conferir não grava")
r = envia("1")
bia = c.get(f"/api/inventario/{BIA}").json
ok(any(i["patrimonio"] == "PAT-900" and i["desde"] == "2024-03-01" for i in bia["itens"]), "confirmar grava (data dd/mm/aaaa)")
ok(any(i["tipo"] == "Outro" and i["descricao"] == "Webcam" for i in bia["itens"]), "tipo desconhecido vira 'Outro'")

# termo atualizado: dados para o formulário
t = c.get(f"/api/inventario/{ANA}/termo").json
ok(t["colaborador"]["nome"] == "Ana Souza" and [a["patrimonio"] for a in t["ativos"]] == ["PAT-003"] and not t["acessorios"],
   "termo atualizado leva só o que está em posse")
ok(os.path.isdir(os.path.join(inventario.PASTA, "backups")), "cópia diária criada")

# upgrade de componente (RAM): exige capacidade e tipo; muda a configuração do notebook e não afeta a nota
d = c.get(f"/api/inventario/{ANA}").json
note3, nota_antes = next(i for i in d["itens"] if i["tipo"] == "Notebook"), d["nota"]["nota"]
hoje = gerador.hoje().isoformat()
up = lambda corpo, item=note3["id"]: post(f"/api/inventario/{ANA}/itens/{item}/upgrade", {"data": hoje, **corpo}).json
ok(not up({"upgrade": "ram", "motivo": "funcao", "componente": {"capacidade": "16 GB"}})["ok"], "RAM exige tipo DDR")
ok(not up({"upgrade": "ram", "componente": {"capacidade": "16 GB", "tipo_memoria": "DDR4"}})["ok"], "upgrade exige motivo")
ok(up({"upgrade": "ram", "motivo": "funcao", "componente": {"capacidade": "16 GB", "tipo_memoria": "DDR4", "anterior": "8 GB DDR4"}})["ok"],
   "upgrade de RAM")
ok(not up({"upgrade": "ssd", "motivo": "capacidade", "componente": {}})["ok"], "SSD exige capacidade")
ok(up({"upgrade": "ssd", "motivo": "capacidade", "componente": {"capacidade": "480/512 GB", "interface": "M.2 NVMe"}})["ok"], "upgrade de SSD")
d = c.get(f"/api/inventario/{ANA}").json
note3 = next(i for i in d["itens"] if i["tipo"] == "Notebook")
ok(note3["config"] == {"ram": "16 GB DDR4", "ssd": "SSD 480/512 GB M.2 NVMe"} and d["nota"]["nota"] == nota_antes, "configuração atualizada; nota igual")
ok(next(u for u in d["upgrades"] if u["upgrade"] == "ram")["texto"] == "16 GB DDR4 (antes: 8 GB DDR4)", "histórico de upgrades")
ok("16 GB DDR4" in c.get(f"/api/inventario/{ANA}/termo").json["ativos"][0]["obs"], "configuração vai para o termo")
# upgrade de periférico: monitor novo no lugar do antigo
post(f"/api/inventario/{ANA}/itens", {"tipo": "Monitor", "marca_modelo": "AOC 19", "patrimonio": "MON-1", "estado": "Bom"})
mon = next(i for i in c.get(f"/api/inventario/{ANA}").json["itens"] if i["tipo"] == "Monitor")
ok(not up({"upgrade": "ram", "motivo": "funcao", "componente": {"capacidade": "8 GB", "tipo_memoria": "DDR4"}}, mon["id"])["ok"],
   "RAM só em notebook/desktop")
ok(up({"upgrade": "monitor", "motivo": "ergonomia", "substitui": [mon["id"]],
       "novo": {"tipo": "Monitor", "marca_modelo": 'LG 27"', "patrimonio": "MON-2", "estado": "Novo (Lacrado)"}}, mon["id"])["ok"],
   "upgrade de monitor")
d = c.get(f"/api/inventario/{ANA}").json
ok([i["patrimonio"] for i in d["itens"] if i["tipo"] == "Monitor"] == ["MON-2"] and d["baixados"][0]["baixa_rotulo"] == "Substituído em upgrade",
   "monitor antigo sai da posse")
ok("Ergonomia" in c.get("/inventario/exportar.csv?o=upgrades").get_data(as_text=True), "CSV de upgrades")

# termo assinado fora do sistema: anexar deixa o colaborador em dia
anexa = lambda arq, nome="termo.pdf", **f: c.post(f"/api/inventario/{ANA}/termos", headers={"Origin": "http://localhost"},
                                                   data={"arquivo": (BytesIO(arq), nome), "tipo": "entrega", "data": hoje, **f}).json
ok(not anexa(b"MZ executavel", "termo.exe")["ok"], "anexo só PDF/JPG/PNG")
ok(not anexa(b"%PDF-1.4 x", data="")["ok"], "anexo exige data da assinatura")
ok(anexa(b"%PDF-1.4 termo assinado", "..\\..\\termo assinado.pdf")["ok"], "anexa termo assinado")
d = c.get(f"/api/inventario/{ANA}").json
ext = next(t for t in d["termos"] if t["externo"])
ok(d["pendencias"] == [] and ext["status"] == "Assinado" and ext["nome_original"] == "termo assinado.pdf", "anexado: sem pendências")
linha = next(l for l in c.get("/api/inventario").json["colaboradores"] if l["id"] == ANA)
ok(linha["termo"]["externo"] and not linha["pendencias"], "lista mostra o termo anexado e a situação em dia")
ok(c.get(ext["url"]).get_data() == b"%PDF-1.4 termo assinado", "abre o arquivo anexado")
ok(c.get(f"/api/inventario/{BIA}/anexos/{ext['id']}").status_code == 404, "anexo de outro colaborador não abre")
ok(not post(f"/api/inventario/{ANA}/anexos/{ext['id']}/desconsiderar", {"motivo": ""}).json["ok"], "desconsiderar exige motivo")
ok(post(f"/api/inventario/{ANA}/anexos/{ext['id']}/desconsiderar", {"motivo": "arquivo errado"}).json["ok"], "desconsidera anexo")
d = c.get(f"/api/inventario/{ANA}").json
ok(not any(t["externo"] for t in d["termos"]) and d["termos_desconsiderados"] and d["pendencias"], "desconsiderado deixa de valer")

# assinatura feita fora da D4Sign ligada ao termo gerado aqui (Termo 1 -> Assinatura 1)
import json
from datetime import datetime
def termo_gerado(base, email_, d4sign, dias_atras=1):
    itens = d["itens"]
    reg = {"email_colaborador": email_, "pdf": base + ".pdf", "d4sign": d4sign,
           "gerado_em": (datetime.now() - timedelta(days=dias_atras)).isoformat(timespec="seconds"),
           "dados": {"tipo_termo": "entrega", "colaborador": {"nome": "Ana Souza"},
                     "ativos": [{k: i.get(k, "") for k in ("tipo", "marca_modelo", "patrimonio")} for i in itens if i["categoria"] == "ativo"],
                     "acessorios": [{k: i.get(k, "") for k in ("tipo", "descricao", "marca_modelo", "quantidade")}
                                    for i in itens if i["categoria"] == "acessorio"]}}
    with open(os.path.join(tmp, base + ".json"), "w", encoding="utf-8") as f:
        json.dump(reg, f)
T1, T2 = "Termo_Responsabilidade_Ana_Souza_20261101_100000", "Termo_Responsabilidade_Ana_Souza_20261102_100000"
termo_gerado(T1, "ana@empresa.com.br", {"enviado": True}, dias_atras=2)
termo_gerado(T2, "ana@empresa.com.br", {"enviado": True})
termo_gerado("Termo_Responsabilidade_Ana_Souza_20261103_100000", "ana@empresa.com.br", {"status": "finalizado"})
termo_gerado("Termo_Responsabilidade_Bia_Lima_20261101_100000", "bia@empresa.com.br", {"enviado": True})
d = c.get(f"/api/inventario/{ANA}").json
ok(next(t for t in d["termos"] if t.get("base") == T1)["status"] == "Aguardando", "termo gerado aparece aguardando assinatura")
ok(not anexa(b"%PDF-1.4 a", termo="Termo_Responsabilidade_Bia_Lima_20261101_100000")["ok"], "não liga assinatura a termo de outro colaborador")
ok(not anexa(b"%PDF-1.4 a", termo="Termo_Responsabilidade_Ana_Souza_20261103_100000")["ok"], "termo já assinado na D4Sign recusa anexo")
ok(not anexa(b"%PDF-1.4 a", termo="../../etc")["ok"], "termo inexistente recusado")
antes = (gerador.hoje() - timedelta(days=10)).isoformat()
ok(not anexa(b"%PDF-1.4 a", termo=T1, data=antes)["ok"], "assinatura anterior à geração do termo recusada")
ok(anexa(b"%PDF-1.4 assinatura 1", "assinatura1.pdf", termo=T1)["ok"], "anexa assinatura 1 ao termo 1")
ok(anexa(b"%PDF-1.4 assinatura 2", "assinatura2.pdf", termo=T2)["ok"], "anexa assinatura 2 ao termo 2")
ok(not anexa(b"%PDF-1.4 de novo", termo=T1)["ok"], "termo com assinatura não recebe outra")
d = c.get(f"/api/inventario/{ANA}").json
t1, t2 = (next(t for t in d["termos"] if t.get("base") == b) for b in (T1, T2))
ok(t1["status"] == "Assinado" and t1["assinatura"]["nome_original"] == "assinatura1.pdf"
   and t2["assinatura"]["nome_original"] == "assinatura2.pdf", "cada termo fica com a sua assinatura")
ok(not any(t["externo"] for t in d["termos"]), "assinatura vinculada não vira termo avulso na lista")
ok(c.get(t1["assinatura"]["url"]).get_data() == b"%PDF-1.4 assinatura 1", "abre a assinatura do termo 1")
html = c.get("/termos").get_data(as_text=True)
ok("Assinado fora do sistema (anexo)" in html, "tela de termos mostra o termo assinado fora do sistema")
ok(m._bloqueio_exclusao({"d4sign": {"enviado": True, "status": "cancelado"}}, T1), "termo com assinatura anexada não pode ser excluído")
ok(post(f"/api/inventario/{ANA}/anexos/{t1['assinatura']['id']}/desconsiderar", {"motivo": "assinatura errada"}).json["ok"],
   "desconsidera a assinatura 1")
d = c.get(f"/api/inventario/{ANA}").json
t1 = next(t for t in d["termos"] if t.get("base") == T1)
ok(t1["status"] == "Aguardando" and "assinatura" not in t1 and any(x["termo"] == T1 for x in d["termos_desconsiderados"]),
   "desconsiderada: termo 1 volta a aguardar e a assinatura fica no histórico")
ok(anexa(b"%PDF-1.4 assinatura 1b", "assinatura1b.pdf", termo=T1)["ok"], "depois de desconsiderar, anexa outra assinatura")

# os termos de entrega se somam: devolveu só o desktop e recebeu um notebook em termo à parte
def termo_bia(base, tipo, itens, dias_atras):
    reg = {"email_colaborador": "bia@empresa.com.br", "pdf": base + ".pdf", "d4sign": {"status": "finalizado"},
           "gerado_em": (datetime.now() - timedelta(days=dias_atras)).isoformat(timespec="seconds"),
           "dados": {"tipo_termo": tipo, "colaborador": {"nome": "Bia Lima"},
                     "ativos": [i for i in itens if i["tipo"] in gerador.TIPOS_ATIVO],
                     "acessorios": [i for i in itens if i["tipo"] not in gerador.TIPOS_ATIVO]}}
    with open(os.path.join(tmp, base + ".json"), "w", encoding="utf-8") as f:
        json.dump(reg, f)
pend_bia = lambda: [p["texto"] for p in c.get(f"/api/inventario/{BIA}").json["pendencias"]]
for i in c.get(f"/api/inventario/{BIA}").json["itens"]:  # começa sem nada em posse
    post(f"/api/inventario/{BIA}/itens/{i['id']}/baixa", {"motivo": "devolvido", "obs": "limpeza do teste"})
DESK = {"tipo": "Desktop", "marca_modelo": "VOSTRO", "estado": "Bom"}
MON = {"tipo": "Monitor", "marca_modelo": 'AOC 21,5" 22B35HM23/57', "estado": "Bom"}
HEAD = {"tipo": "Headset", "marca_modelo": "LOGITECH H390", "estado": "Bom", "quantidade": 1}
NB = {"tipo": "Notebook", "marca_modelo": "LENOVO V15 G5 IRL", "estado": "Novo (Lacrado)"}
CARR = {"tipo": "Carregador", "estado": "Novo (Lacrado)", "quantidade": 1}
for it in (DESK, MON, HEAD):
    ok(post(f"/api/inventario/{BIA}/itens", it).json["ok"], f"Bia recebe {it['tipo']}")
termo_bia("Termo_Responsabilidade_Bia_Lima_20261112_115416", "entrega", [DESK, MON, HEAD], dias_atras=14)
ok(pend_bia() == [], "termo 1 cobre desktop, monitor e headset")
desk = next(i for i in c.get(f"/api/inventario/{BIA}").json["itens"] if i["tipo"] == "Desktop")
ok(post(f"/api/inventario/{BIA}/itens/{desk['id']}/baixa", {"motivo": "devolvido", "obs": "devolveu o computador"}).json["ok"],
   "Bia devolve só o desktop")
for it in (NB, CARR):
    post(f"/api/inventario/{BIA}/itens", it)
ok(pend_bia() == ["Sem termo de entrega para: Notebook LENOVO V15 G5 IRL, Carregador"], "notebook novo sem termo é apontado")
termo_bia("Termo_Responsabilidade_Bia_Lima_20261118_111110", "entrega", [NB, CARR], dias_atras=8)
ok(pend_bia() == [], "termo 2 só do notebook não invalida o termo 1 dos outros itens: em dia")
termo_bia("Termo_Devolucao_Bia_Lima_20261120_100000", "devolucao", [MON], dias_atras=6)
ok(pend_bia() == ['Sem termo de entrega para: Monitor AOC 21,5" 22B35HM23/57'],
   "item devolvido em termo de devolução e ainda em posse volta a ficar sem termo")

# colaborador PJ que usa equipamento próprio (pessoal): sem ativos da empresa e sem pendência
situacao_bia = lambda s: post(f"/api/inventario/{BIA}/situacao", {"situacao": s}).json
ok(not situacao_bia("equipamento_proprio")["ok"], "PJ com equipamento próprio recusado enquanto tem itens da empresa")
for i in c.get(f"/api/inventario/{BIA}").json["itens"]:
    post(f"/api/inventario/{BIA}/itens/{i['id']}/baixa", {"motivo": "devolvido", "obs": "virou PJ"})
ok(pend_bia() == ["Ativos em posse não informados"], "sem itens e situação normal: pendente")
ok(situacao_bia("equipamento_proprio")["ok"], "marca como PJ com equipamento próprio")
linha = next(l for l in c.get("/api/inventario").json["colaboradores"] if l["id"] == BIA)
ok(linha["situacao"] == "equipamento_proprio" and linha["pendencias"] == [], "PJ com equipamento próprio fica sem pendência")
ok(m._situacao_linha(linha) == "sem_ativos", "no painel conta junto com quem não usa ativos (fora do % em dia)")
ok(any("PJ – usa equipamento próprio" in e["texto"] for e in c.get(f"/api/inventario/{BIA}").json["eventos"]),
   "mudança fica no histórico de alterações")
ok(post(f"/api/inventario/{BIA}/itens", {"tipo": "Mouse", "estado": "Bom"}).json["ok"]
   and c.get(f"/api/inventario/{BIA}").json["colaborador"]["situacao"] == "normal",
   "se receber um item da empresa, volta a situação normal")

# painel
p = c.get("/api/inventario").json["painel"]
ok(p["kpis"]["trocas_12m"] == 2 and p["kpis"]["culpa_12m"] == 2 and p["menores_notas"][0]["nome"] == "Ana Souza", "dashboard")

# conta que saiu do M365 continua na lista com os ativos
contas.pop(0)
fora = next(l for l in c.get("/api/inventario").json["colaboradores"] if l["id"] == ANA)
ok(fora["fora_m365"] and fora["total"] == 2, "desligado com ativo em posse continua aparecendo")
print("Todos os testes passaram.")

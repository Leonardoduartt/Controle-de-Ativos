"""Testa a auditoria geral: registro automático, login, filtros, integridade, selos, meses e pacote de evidências.
Não envia e-mail nem grava em saida/.

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_auditoria.py
"""
import io, json, os, re, subprocess, sys, tempfile, zipfile
from datetime import datetime, timedelta
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
os.environ["ESTOQUE_ALERTA_EMAILS"] = ""
os.environ["AUDITORIA_SELO_EMAILS"] = "governanca@empresa.com.br"
import app as m, acesso, auditoria, estoque, gerador, inventario, liberacao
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
ultimo = lambda: auditoria.listar(1)[0]
acoes = lambda n=50: [r["acao"] for r in auditoria.listar(n)]

U = next(iter(acesso.USUARIOS))
os.environ["AUDITORIA_LEITORES"] = U  # sem a lista, só administradores veem a Auditoria
acesso.definir_senha(U, "SenhaForte123")
c = m.app.test_client()
H = {"Origin": "http://localhost"}

# ---------- login e tentativas
c.post("/login", data={"email": "intruso@gmail.com", "senha": "x"})
r = ultimo()
ok(r["acao"] == "login_falhou" and r["resultado"] == "negado" and r["por"] == "intruso@gmail.com", "tentativa com e-mail desconhecido fica no log")
ok("senha" not in json.dumps(r["detalhes"]).lower().replace("e-mail ou senha incorretos", ""), "senha digitada não vai para o log")
c.post("/login", data={"email": U, "senha": "SenhaForte123"})
ok(ultimo()["acao"] == "login_senha_ok", "senha certa registrada")
cod = re.search(r"\d{6}", emails[-1][1]).group()
c.post("/login/codigo", data={"codigo": "000000" if cod != "000000" else "111111"})
ok(ultimo()["acao"] == "login_codigo_invalido" and cod not in json.dumps(ultimo()), "código errado registrado (sem o código)")
c.post("/login/codigo", data={"codigo": cod})
r = ultimo()
ok(r["acao"] == "login_concluido" and r["por"] == U and r["contexto"]["sessao"], "login registrado com a sessão")
sessao = r["contexto"]["sessao"]

# ---------- registro automático de alterações
c.post("/api/estoque/linhas", json={"tipo": "Notebook", "marca_modelo": "DELL G15 5530", "saldo": 3, "obs": "CPF 529.982.247-25"}, headers=H)
r = ultimo()
ok(r["acao"] == "estoque_item_cadastrado" and r["categoria"] == "estoque" and r["resultado"] == "sucesso", "cadastro no estoque registrado sozinho")
ok(r["detalhes"]["dados"]["marca_modelo"] == "DELL G15 5530" and "529.982.247-25" not in json.dumps(r), "guarda os dados enviados com CPF mascarado")
ok(r["contexto"]["sessao"] == sessao and r["contexto"]["metodo"] == "POST", "liga o evento à sessão")
L = estoque.ler()["linhas"][0]["id"]
c.post(f"/api/estoque/linhas/{L}/movimento", json={"tipo": "saida", "quantidade": 99, "motivo": "x"}, headers=H)
r = ultimo()
ok(r["acao"] == "estoque_movimentado" and r["resultado"] == "falha" and r["detalhes"]["erro"] and "G15" in r["alvo"], "tentativa recusada fica como falha, com o alvo")
n = len(auditoria.listar(1000))
c.post(f"/api/estoque/linhas/{L}/movimento", json={"tipo": "entrada", "quantidade": 1, "motivo": "NF 1"}, headers=H)
ok(len(auditoria.listar(1000)) == n + 1, "uma ação = um registro (sem duplicar)")

# ---------- leitura de dados e exportação
open(os.path.join(tmp, "Termo_Teste.pdf"), "wb").write(b"%PDF-1.4 teste")
c.get("/pdf/Termo_Teste.pdf")
ok(ultimo()["acao"] == "termo_pdf_aberto" and ultimo()["alvo"] == "Termo_Teste.pdf", "abrir PDF fica registrado")
c.get("/estoque/exportar.csv?o=movimentos")
ok(ultimo()["acao"] == "exportacao_csv" and ultimo()["detalhes"]["filtros"] == {"o": "movimentos"}, "exportação registrada")
n = len(auditoria.listar(1000))
c.get("/api/estoque"); c.get("/estoque")
ok(len(auditoria.listar(1000)) == n, "navegar nas telas não enche o log")

# ---------- segurança
c.post("/api/estoque/linhas", json={"tipo": "Mouse"}, headers={"Origin": "http://site-malicioso.com"})
ok(ultimo()["acao"] == "origem_recusada" and ultimo()["criticidade"] == "critico", "POST de outro site fica como crítico")

# ---------- tela e API
ok(c.get("/auditoria").status_code == 200 and ultimo()["acao"] == "auditoria_consultada", "tela abre e a consulta fica registrada")
ok("Auditoria" in c.get("/estoque").get_data(as_text=True), "link no menu")
j = c.get("/api/auditoria").json
ok(j["ok"] and j["total"] >= 10 and j["registros"][0]["seq"] > j["registros"][-1]["seq"], "API lista do mais novo para o mais antigo")
ok(j["integridade"]["ok"] and j["resumo"]["logins"] == 1 and j["resumo"]["logins_recusados"] >= 2, "indicadores do período")
ok(all(x["categoria"] == "acesso" for x in c.get("/api/auditoria?categoria=acesso").json["registros"]), "filtro por categoria")
ok(all(x["resultado"] != "sucesso" for x in c.get("/api/auditoria?resultado=problema").json["registros"]), "filtro falha ou negado")
ok(c.get("/api/auditoria?q=intruso").json["total"] == 1, "busca por texto")
ok(c.get(f"/api/auditoria?usuario={U}&categoria=estoque").json["total"] == 3, "filtro por pessoa")
amanha = (datetime.now() + timedelta(days=2)).date().isoformat()
ok(c.get(f"/api/auditoria?de={amanha}").json["total"] == 0, "filtro por período")
p = c.get("/api/auditoria?por_pagina=10&pagina=2").json
ok(p["total"] > 10 and len(p["registros"]) == min(10, p["total"] - 10) and p["pagina"] == 2
   and p["registros"][0]["seq"] < c.get("/api/auditoria?por_pagina=10").json["registros"][-1]["seq"], "paginação")
csv = c.get("/auditoria/exportar.csv?categoria=acesso").get_data(as_text=True)
ok("Login realizado" in csv and "Item cadastrado no estoque" not in csv and ultimo()["acao"] == "auditoria_exportada", "CSV respeita os filtros e fica registrado")

# ---------- selos
emails.clear()
s = c.post("/api/auditoria/selar", headers=H).json
ok(s["ok"] and s["novo"] and s["selo"]["seq"] and any("Selo de auditoria" in e[1] for e in emails), "selo emitido e enviado por e-mail")
selo2, novo = auditoria.selar("teste")
ok(novo, "novo selo depois de novos registros")
_, novo = auditoria.selar("teste")
ok(not novo, "sem registro novo, não repete selo")
ok(auditoria.verificar(usar_cache=False)["ok"], "selos conferem com a sequência")

# ---------- virada de mês e arquivo antigo
real = auditoria._agora
auditoria._agora = lambda: real() + timedelta(days=40)
c.post(f"/api/estoque/linhas/{L}/movimento", json={"tipo": "entrada", "quantidade": 1, "motivo": "mês seguinte"}, headers=H)
auditoria._agora = real
segs = auditoria._segmentos()
ok(len(segs) == 2 and all(auditoria.RE_SEGMENTO.match(os.path.basename(x)) for x in segs), "um arquivo por mês")
v = auditoria.verificar(usar_cache=False)
ok(v["ok"] and v["arquivos"] == 2, "encadeamento continua na virada do mês")

legado_dir = os.path.join(tmp, "legado")
os.makedirs(legado_dir)
anterior, linhas = "", []
for i in (1, 2):
    reg = {"seq": i, "em": "2026-10-01T10:00:00-03:00", "acao": "termo_excluido", "por": U, "por_nome": "X", "ip": "", "ip_encaminhado": "",
           "navegador": "", "detalhes": {"motivo": f"antigo {i}"}, "anterior": anterior}
    reg["hash"] = auditoria._hash(reg)
    anterior = reg["hash"]
    linhas.append(json.dumps(reg, ensure_ascii=False))
open(os.path.join(legado_dir, "auditoria.jsonl"), "w", encoding="utf-8").write("\n".join(linhas) + "\n")
pasta_real, auditoria.PASTA = auditoria.PASTA, legado_dir
auditoria.registrar("requisicao", U, "X", "", "", "", {"motivo": "novo"})
v = auditoria.verificar(usar_cache=False)
ok(v["ok"] and v["total"] == 3 and auditoria.listar(1)[0]["anterior"] == anterior, "registros antigos (versão 1) continuam na mesma sequência")
ok(auditoria.normalizar(auditoria.listar(5)[-1])["categoria"] == "exclusao", "registro antigo ganha categoria na tela")
auditoria.PASTA = pasta_real

# ---------- pacote de evidências e verificação independente
r = c.get("/auditoria/evidencias.zip")
ok(r.status_code == 200 and r.mimetype == "application/zip" and ultimo()["acao"] == "auditoria_pacote", "pacote baixado e registrado")
z = zipfile.ZipFile(io.BytesIO(r.data))
nomes = z.namelist()
ok({"MANIFESTO.json", "LEIA-ME.txt", "verificar_auditoria.py", "selos.jsonl"} <= set(nomes) and sum(n.startswith("auditoria-") for n in nomes) == 2, "pacote com arquivos, selos, manifesto e verificador")
destino = tempfile.mkdtemp()
z.extractall(destino)
res = subprocess.run([sys.executable, "-I", os.path.join(destino, "verificar_auditoria.py"), "verificar", destino], capture_output=True, text=True)
ok(res.returncode == 0 and "INTEGRIDADE OK" in res.stdout, "verificador do pacote funciona sem o sistema")

# ---------- adulteração
arq = auditoria._segmentos()[0]
texto = open(arq, encoding="utf-8").read()
open(arq, "w", encoding="utf-8").write(texto.replace("DELL G15 5530", "DELL G15 9999", 1))
v = auditoria.verificar(usar_cache=False)
ok(not v["ok"] and v["quebra_em"] and "alterado" in v["motivo"], "alteração de uma linha é detectada")
emails.clear()
pagina = c.get("/auditoria").get_data(as_text=True)
ok("alterado por fora" in pagina and any("ALERTA" in e[1] for e in emails), "tela avisa e e-mail de alerta sai")
ok(c.post("/api/auditoria/selar", headers=H).status_code == 409, "não sela auditoria adulterada")
ok(any(r["acao"] == "auditoria_integridade_falhou" for r in auditoria.listar(5)), "quebra fica registrada")

# reescrever tudo recalculando os hashes: o selo denuncia
open(arq, "w", encoding="utf-8").write(texto)  # volta ao original
regs = [json.loads(l) for a in auditoria._segmentos() for l in open(a, encoding="utf-8") if l.strip()]
anterior = ""
for reg in regs:
    if reg["acao"] == "login_falhou":
        reg["por"] = "outra-pessoa@empresa.com.br"
    reg["anterior"] = anterior
    reg["hash"] = auditoria._hash(reg)
    anterior = reg["hash"]
por_arquivo = {}
for a in auditoria._segmentos():
    por_arquivo[a] = sum(1 for l in open(a, encoding="utf-8") if l.strip())
i = 0
for a, qtd in por_arquivo.items():
    open(a, "w", encoding="utf-8").write("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in regs[i:i + qtd]))
    i += qtd
v = auditoria.verificar(usar_cache=False)
ok(not v["ok"] and "selo" in v["motivo"], "reescrita completa com hashes recalculados é pega pelo selo")

# ---------- acesso restrito
os.environ["AUDITORIA_LEITORES"] = "outra@empresa.com.br"
ok(c.get("/auditoria").status_code == 403 and c.get("/api/auditoria").status_code == 403, "AUDITORIA_LEITORES restringe a tela e a API")
ok(any(r["acao"] == "acesso_negado" for r in auditoria.listar(3)), "tentativa de acesso negado fica no log")
os.environ["AUDITORIA_LEITORES"] = ""
ok(c.get("/auditoria").status_code == 403, "AUDITORIA_LEITORES vazio: usuário comum não vê a Auditoria")
os.environ["AUDITORIA_LEITORES"] = U

# ---------- logout
c.post("/sair", headers=H)
ok(ultimo()["acao"] == "logout" and ultimo()["por"] == U, "saída registrada")

print("Todos os testes de auditoria passaram.")

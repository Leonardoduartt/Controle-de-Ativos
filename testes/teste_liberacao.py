"""Testa a liberação manual pelo usuário logado, numa cópia temporária de um comparativo (não altera saida/).

Rodar na pasta do projeto:  .venv\\Scripts\\python.exe testes\\teste_liberacao.py
"""
import glob, json, os, shutil, sys, tempfile
proj = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, proj)
os.environ["SECRET_KEY"] = "teste"
import app as m, acesso, liberacao
import apoio; apoio.preparar(m.app)  # cliente com Referer do site (POST sem origem é recusado)

tmp = tempfile.mkdtemp()
acesso.PASTA, acesso.ARQ_USUARIOS = tmp, os.path.join(tmp, "usuarios.json")
import auditoria; auditoria.PASTA = os.path.join(tmp, "auditoria")  # log de teste fora de saida/
pendentes = [p for p in glob.glob(os.path.join(proj, "saida", "comparativos", "*.json"))
             if json.load(open(p, encoding="utf-8")).get("resultado") == "Pendente"]
if not pendentes:
    sys.exit("Gere ao menos um comparativo Pendente antes de rodar este teste.")
ORIGEM = pendentes[0]
ID = os.path.basename(ORIGEM)[:-5]
m.SAIDA = os.path.join(tmp, "saida")
os.makedirs(os.path.join(m.SAIDA, "comparativos"))

def copiar():
    destino = os.path.join(m.SAIDA, "comparativos", ID + ".json")
    r = json.load(open(ORIGEM, encoding="utf-8"))
    r.pop("liberacoes", None)
    json.dump(r, open(destino, "w", encoding="utf-8"))

def ok(cond, msg):
    print(("OK  " if cond else "FALHOU ") + msg)
    if not cond: sys.exit(1)

def logado(email):
    acesso.definir_senha(email, "SenhaForte123")
    c = m.app.test_client()
    with c.session_transaction() as s:
        s.update(usuario=email, versao=acesso.versao(email))
    return c

copiar()
c = logado("bruno.costa@empresa.com.br")
r = c.get(f"/comparativos/{ID}")
ok(r.status_code == 200 and "Bruno Costa" in r.text and "Registrar decisão" in r.text, "formulário mostra o usuário logado")
ok('id="responsavel"' not in r.text and "Enviar código" not in r.text, "sem escolha de responsável nem código")
url = f"/api/comparativos/{ID}/liberacao"
ok(c.post(url, json={"decisao": "sim"}).status_code == 400, "justificativa obrigatória")
ok(c.post(url, json={"justificativa": "x"}).status_code == 400, "Sim/Não obrigatório")
r = c.post(url, json={"decisao": "nao", "justificativa": "Aguardando carregador", "responsavel": "diego"})
ok(r.json["ok"] and r.json["situacao"] == "Pendente", "Não registrado, continua pendente")
r = c.post(url, json={"decisao": "sim", "justificativa": "Avaria já existia na foto"})
ok(r.json["situacao"] == "Liberado manualmente", "Sim libera")
reg = json.load(open(os.path.join(m.SAIDA, "comparativos", ID + ".json"), encoding="utf-8"))
ok(all(l["email"] == "bruno.costa@empresa.com.br" for l in reg["liberacoes"]), "grava o logado, ignora 'responsavel' enviado")
ok(c.post(url, json={"decisao": "sim", "justificativa": "x"}).status_code == 400, "não libera duas vezes")
ok("Bruno Costa" in c.get(f"/comparativos/{ID}").text, "histórico mostra quem liberou")

# usuário com acesso ao site, mas fora de RESPONSAVEIS
acesso.USUARIOS["visitante@empresa.com.br"] = "Visitante Teste"
copiar()
v = logado("visitante@empresa.com.br")
r = v.get(f"/comparativos/{ID}")
ok("Registrar decisão" not in r.text and "não tem permissão" in r.text, "sem permissão não vê o formulário")
ok(v.post(url, json={"decisao": "sim", "justificativa": "x"}).status_code == 400, "sem permissão: API recusa")
ok(m.app.test_client().post(url, json={"decisao": "sim", "justificativa": "x"}).status_code == 401, "sem login: 401")
print("Todos os testes passaram.")
